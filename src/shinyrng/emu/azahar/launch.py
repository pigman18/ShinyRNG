"""launcher.py — 自己拉起 Azahar，并把它的配置调好。

gen3 那边 `gen3/cli.py: launch()` 做三件事，这里一一对应：

    gen3                                   gen6（本文件）
    ───────────────────────────────────    ──────────────────────────────────
    1. taskkill 掉旧 mGBA，免得占端口      1. RPC 已经在跑就复用，不重复开会话
    2. 把 fps / scale / showFps 写进       2. 把 [Debugging] enable_rpc_server
       mGBA 的 config.ini                     写进 Azahar 的 qt-config.ini
    3. Popen 起进程，等 lua 报 listening   3. Popen 起 azahar.exe，等 RPC 回声
                                             + 主 RNG 读得到非零

调用方只需要 `ensure()`：能用就直接用，不能用就开一个，开不起来就抛
SystemExit（和 gen3 的 launch() 一样，调用方不用自己判断）。
"""
from __future__ import annotations

import json
import os
import socket
import struct
import subprocess
import sys
import time
from pathlib import Path

from ... import paths

RPC_PORT = 45987
RPC_RNG = 0x08C52848                             # 主 RNG（MT19937）状态
READY_TIMEOUT = int(os.environ.get("RNG_BOOT_TIMEOUT", "240"))

# 工程里的模拟器（自编译，带 SaveState / LoadState / SetInput）
EMU = paths.azahar_exe()
TITLE_ID_FILE = "0004000000055D00"               # Pokémon X


# ── RPC 探活 ──────────────────────────────────────────────────
def call(ptype: int, payload: bytes = b"", timeout: float = 1.0) -> bytes:
    """协议 v2：UDP 一包一问一回。返回响应体，连不上返回 b""。"""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(timeout)
    try:
        s.sendto(struct.pack("<IIII", 2, 1, ptype, len(payload)) + payload,
                 ("127.0.0.1", RPC_PORT))
        raw, _ = s.recvfrom(64 * 1024)
    except OSError:
        return b""
    finally:
        s.close()
    if len(raw) < 16:
        return b""
    size = struct.unpack("<I", raw[12:16])[0]
    return raw[16:16 + size]


def alive(timeout: float = 0.6) -> bool:
    """模拟器在不在：ProcessList 有回包就算在。"""
    return bool(call(3, struct.pack("<II", 0, 0x7FFFFFFF), timeout))


def game_ready(timeout: float = 0.6) -> bool:
    """游戏起来没有：主 RNG 状态读得到非零值才算（标题画面前那块内存还没分配）。"""
    d = call(1, struct.pack("<II", RPC_RNG, 4), timeout)
    return len(d) >= 4 and any(d[:4])


def steady(timeout: float = 0.6) -> bool:
    """读两次主 RNG，值在变 = 游戏真的在跑。

    ★ 光看「能读到非零」不够：3DS 刚开机时 FCRAM 里是随机垃圾，读出来也非零，
      于是会误判成「游戏已经起来」，接着 load_state 就失败。主 RNG 每帧都在动，
      比对两次最可靠。
    """
    a = call(1, struct.pack("<II", RPC_RNG, 4), timeout)
    if len(a) < 4:
        return False
    time.sleep(0.35)
    b = call(1, struct.pack("<II", RPC_RNG, 4), timeout)
    return len(b) >= 4 and a != b


def ready() -> bool:
    return game_ready() and steady()


# ── 配置 ──────────────────────────────────────────────────────
def ini_path() -> Path:
    """Azahar 的 qt-config.ini（%APPDATA%/Azahar/config/）。"""
    appdata = os.environ.get("APPDATA")
    base = Path(appdata) if appdata else Path.home() / "AppData" / "Roaming"
    return base / "Azahar" / "config" / "qt-config.ini"


def _set_key(lines: list, key: str, value: str) -> bool:
    """把 `key=value` 写进去（同时把 key\\default 置 false，否则会被默认值盖掉）。

    Azahar 的 ini 是 `key\\default=true` + `key=实际值` 成对出现，只改后者没用。
    """
    changed = False
    out, have = [], False
    for ln in lines:
        if ln.startswith(key + "\\default="):
            ln = key + "\\default=false"
            changed = True
        elif ln.startswith(key + "="):
            if ln != f"{key}={value}":
                ln = f"{key}={value}"
                changed = True
            have = True
        out.append(ln)
    if not have:
        out.append(f"{key}={value}")
        out.append(f"{key}\\default=false")
        changed = True
    lines[:] = out
    return changed


def ensure_rpc_config(quiet: bool = True) -> bool:
    """把 RPC 服务器打开。Azahar 默认是关的，关了面板就永远连不上。"""
    p = ini_path()
    try:
        raw = p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    crlf = "\r\n" in raw                     # Qt 在 Windows 上写 CRLF，别给它换成 LF
    lines = raw.replace("\r\n", "\n").split("\n")
    changed = _set_key(lines, "enable_rpc_server", "true")
    if changed:
        text = "\n".join(lines)
        try:
            p.write_text(text.replace("\n", "\r\n") if crlf else text,
                         encoding="utf-8", newline="")
        except OSError:
            return False
        if not quiet:
            print("  [emu] 已把 enable_rpc_server 打开（%s）" % p)
    return True


def rom_path() -> Path | None:
    """X/Y 的 ROM：环境变量 → var/config.json → roms/Gen6-X 里的唯一 .3ds。"""
    env = os.environ.get("RNG_ROM")
    if env and Path(env).is_file():
        return Path(env)
    cfg = _cfg_rom()
    if cfg and Path(cfg).is_file():
        return Path(cfg)
    for game in ("Gen6-X", "Gen6-Y"):
        p = paths.rom_for(game)
        if p.is_file():
            return p
    return None


def _cfg_rom() -> str:
    """面板的 var/config.json 里记着上一次用的文件。"""
    try:
        cfg = json.loads(paths.config_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    roms = cfg.get("roms") or {}
    return cfg.get("rom") if str(cfg.get("rom", "")).lower().endswith((".3ds", ".cci")) \
        else roms.get("gen6", "")


# ── 启动 / 关闭 ───────────────────────────────────────────────
_OWN: subprocess.Popen | None = None      # 自己拉起来的那个实例


def _spawn(rom: Path) -> subprocess.Popen:
    """前台可见地起 azahar.exe。DETACHED 是为了面板关掉后模拟器不跟着死。"""
    global _OWN
    flags = 0
    for name in ("CREATE_NEW_PROCESS_GROUP",):
        flags |= getattr(subprocess, name, 0)
    proc = subprocess.Popen([str(EMU), str(rom)], cwd=str(EMU.parent),
                            creationflags=flags, close_fds=True,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    _OWN = proc
    return proc


def close(quiet: bool = False) -> bool:
    """关掉模拟器 —— 面板勾了「跑完关模拟器」时收尾用（对应 gen3 的 _close_proc）。

    先收自己拉起来的那个进程树（/T，含它的子进程），再兜一次按镜像名，
    因为「模拟器已经在跑就直接复用」的那条路上，进程不是我们起的。
    整个过程不抛异常：关不掉只影响桌面整洁，不该让任务变成失败。
    """
    if not alive(0.4):
        return False
    if not quiet:
        print("[emu] 关闭模拟器 …")
        sys.stdout.flush()
    global _OWN
    try:
        if _OWN is not None and _OWN.poll() is None:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(_OWN.pid)],
                           capture_output=True, timeout=8)
        else:
            subprocess.run(["taskkill", "/F", "/IM", EMU.name],
                           capture_output=True, timeout=8)
    except (OSError, subprocess.SubprocessError):
        pass
    _OWN = None
    for _ in range(20):                    # 等它真的退出，最多 4 秒
        if not alive(0.25):
            return True
        time.sleep(0.2)
    return False


def ensure(rom: Path | None = None, quiet: bool = False,
           on_wait=None) -> subprocess.Popen | None:
    """保证「模拟器开着且游戏能读」——已经能读就直接返回 None，不重开。

    和 gen3 的 launch() 一样：起不来就 SystemExit，调用方不用兜。
    on_wait(已等秒数) 是给面板推进度用的回调：启动模拟器可能要十几秒，
    没有反馈的话用户会以为点了没反应（然后连点，被「先等当前任务结束」挡住）。
    """
    if ready():
        return None                                   # 已经在跑，直接用

    if not EMU.is_file():
        raise SystemExit(
            "[x] 找不到模拟器：%s\n"
            "    设 RNG_EMU 指向 azahar.exe，或者把工程里的构建放回这个位置。" % EMU)

    ensure_rpc_config(quiet=quiet)

    proc = None
    if not alive():
        rom = rom or rom_path()
        if rom is None:
            raise SystemExit("[x] 找不到游戏文件。设 RNG_ROM 指向 .3ds，"
                             "或者在面板里选一次游戏文件。")
        if not quiet:
            print("[emu] 模拟器没开，正在启动 %s …" % rom.name)
            sys.stdout.flush()
        proc = _spawn(rom)

    t0 = time.time()
    booted = False
    while time.time() - t0 < READY_TIMEOUT:
        if proc is not None and proc.poll() is not None:
            raise SystemExit("[x] azahar 退出了（code=%s）" % proc.returncode)
        if alive(0.5):
            booted = True
            break
        if on_wait:
            on_wait(time.time() - t0)
        time.sleep(1.0)
    if not booted:
        raise SystemExit("[x] 模拟器 %d 秒内没响应（RPC %d）。"
                         "检查 qt-config.ini 的 [Debugging] enable_rpc_server"
                         % (READY_TIMEOUT, RPC_PORT))

    if not quiet:
        print("[emu] 模拟器已响应，等游戏起来 …")
        sys.stdout.flush()
    while time.time() - t0 < READY_TIMEOUT:
        if proc is not None and proc.poll() is not None:
            raise SystemExit("[x] azahar 退出了（code=%s）" % proc.returncode)
        if steady():
            if not quiet:
                print("[emu] 就绪（%.0f 秒）" % (time.time() - t0))
                sys.stdout.flush()
            return proc
        if on_wait:
            on_wait(time.time() - t0)
        time.sleep(0.8)
    raise SystemExit("[x] 模拟器开着但游戏没进入运行状态（读不到主 RNG）。"
                     "确认卡带已载入、进到游戏画面。")


if __name__ == "__main__":
    # 单独试：python launcher.py
    p = ensure()
    print("ok" if p is None else "started pid=%d" % p.pid)
