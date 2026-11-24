"""mGBA 启动与配置隔离。

两件事：
  1. **配置隔离**：mGBA 带 `portable.ini` 时把 `config.ini` / `qt.ini` 写在 exe 旁边。
     刷闪要改 fpsTarget / 窗口尺寸，改的是 `emulators/mgba_run/` 这份副本，
     否则用户手动玩的那份配置也会被带跑（实测 fpsTarget 被改成 240 之后，
     RNG 每秒走 1800 步，按键窗口窄到抓不住）。
  2. **启动顺序**：先清旧实例 → 拷副本 → 钉配置 → 起进程 → 等 Lua 报 listening → 摆窗口。

`server.lua` 靠 `RNG_LOG` 指向的临时文件回一句 `listening`，Python 侧轮询它判就绪。
这条约定比读 stdout 稳（mGBA 是 GUI 程序，stdout 在 Windows 上不可靠）。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from ... import paths
from . import window as win

SCALE = int(os.environ.get("RNG_SCALE", "2"))
SHOW_FPS = os.environ.get("RNG_SHOWFPS") == "1"
FPS_TARGET = int(os.environ.get("RNG_FPS", "300"))
PORT = int(os.environ.get("RNG_PORT", "23450"))


def save_counter(path: Path) -> int | None:
    """读存档扇区 0 里的「存档次数」，用来判断两份存档哪份更新。"""
    import struct
    try:
        d = path.read_bytes()
    except OSError:
        return None
    best = None
    for s in range(0, min(len(d), 0x20000) - 0x1000 + 1, 0x1000):
        sec = d[s:s + 0x1000]
        sid, _ = struct.unpack("<HH", sec[0xFF4:0xFF8])
        sig, cnt = struct.unpack("<II", sec[0xFF8:0x1000])
        if sig == 0x08012025 and sid == 0:
            best = cnt if best is None else max(best, cnt)
    return best


def same_bytes(a: Path, b: Path) -> bool:
    """两个文件内容是否完全一样（用于决定「旧副本要不要迁回去」）。"""
    try:
        if a.stat().st_size != b.stat().st_size:
            return False
        return a.read_bytes() == b.read_bytes()
    except OSError:
        return False


def sync_portable(mgba_exe: Path | None = None,
                  run_dir: Path | None = None) -> Path:
    """把 mGBA 整目录（含 `portable.ini`）拷一份到隔离目录，返回副本的 exe。

    ★ `portable.ini` 是 0 字节，但它决定配置写到哪。少了它，mGBA 会去读写
      `%APPDATA%\\mGBA`，下面的 pin_* 全部失效。
    """
    src_exe = mgba_exe or paths.mgba_exe()
    target = run_dir or paths.mgba_portable_dir()
    dst_exe = target / "mGBA.exe"
    need = (not dst_exe.is_file()
            or not src_exe.is_file()
            or dst_exe.stat().st_size != src_exe.stat().st_size)
    if need:
        if target.exists():
            shutil.rmtree(target, ignore_errors=True)
        shutil.copytree(src_exe.parent, target)
    if not (target / "portable.ini").is_file() and (src_exe.parent / "portable.ini").is_file():
        shutil.copy2(src_exe.parent / "portable.ini", target / "portable.ini")
    return dst_exe


def prepare(game: str = "FireRed") -> tuple[Path, Path, Path | None]:
    """准备 mGBA 与游戏文件 —— 全部直接用 roms/<Game>/ 里的原文件。

    ★ 不生成任何 ASCII 别名文件。实测 mGBA 命令行 `-t` 和 server.lua 的
      `loadStateFile` / `saveStateFile` 都能处理中文原文件名；
      当初拦路的只是 Lua 标准库 io.open 的 ANSI CRT，已由 `RNG_UNICODE_PATH` 绕过。
      因此游戏内保存、Shift+F1 存即时存档，落到的就是这几个原文件本身。
    """
    paths.shots_dir()
    exe = sync_portable()
    rom = paths.rom_for(game)
    ss = paths.state_for(game, 1)
    if not rom.is_file():
        raise SystemExit(f"[x] 找不到 ROM {rom}")
    ss = ss if ss.is_file() else None
    print(f"  [file] 直接读写 roms/{game} 原文件：{rom.name}"
          + (f" / {ss.name}" if ss else "（还没有即时存档）"))
    return exe, rom, ss


def launch(game: str = "FireRed", use_state: bool = True,
           state: str | None = None,
           kill_existing: bool = True) -> subprocess.Popen:
    """启动模拟器（前台可见）。

    state：直接以某个即时存档开局（蛋流程用它避免「先显示屋内、再突然跳走」）。
    kill_existing=False：不按进程名清场，用户手动玩的窗口不会被误杀。
    """
    # 上一轮留下的实例会占着端口和 .sav，先清掉。
    # ★ 并行 worker（RNG_WORKER 已设）不能清：那会把兄弟实例一起杀掉。
    if kill_existing and not os.environ.get("RNG_WORKER"):
        subprocess.run(["taskkill", "/F", "/IM", "mGBA.exe"], capture_output=True)
        time.sleep(0.8)

    exe, rom, ss = prepare(game)
    run_dir = paths.mgba_portable_dir()
    script = paths.lua_script()
    shots = paths.shots_dir()

    logfile = Path(tempfile.gettempdir()) / f"shinyrng_mgba_{os.getpid()}.log"
    try:
        with open(logfile, "w", encoding="utf-8"):   # 不删，直接清空（unlink 会被 safe-delete 拦）
            pass
    except OSError:
        pass

    win.pin_fps(run_dir, FPS_TARGET)
    win.pin_window(run_dir, SCALE)          # 启动尺寸，避免先 1x 再跳档
    win.pin_showfps(run_dir)

    cmd = [str(exe), "--script", str(script),
           "-C", "mute=1", "-C", "volume=0", "-C", "audioSync=0",
           "-C", f"fpsTarget={FPS_TARGET}",
           "-C", f"scaleMultiplier={SCALE}"]
    boot = None
    if state:
        cand = Path(state) if Path(state).is_absolute() else ss.parent / state
        if cand.is_file():
            boot = cand
    if ss and use_state:
        cmd += ["-t", str(boot or ss)]
    cmd.append(str(rom))

    env = os.environ.copy()
    env["RNG_PORT"] = str(PORT)
    env["RNG_OUT"] = str(shots)
    env["RNG_LOG"] = str(logfile)          # lua 的 "listening" 写这里，两边要对上
    env["RNG_LOAD"] = str(paths.game_dir(game))   # 存档基准 = ROM 所在目录
    env["RNG_UNICODE_PATH"] = "1"         # lua 跳过 io.open 检查，中文名走 mGBA

    # 前台可见启动：不加 STARTUPINFO 隐藏
    proc = subprocess.Popen(cmd, cwd=str(paths.game_dir(game)), env=env)

    for _ in range(160):
        if logfile.is_file():
            text = logfile.read_text(encoding="utf-8", errors="replace")
            if "listening" in text:
                time.sleep(0.6)      # 等窗口建好再摆正
                win.fit_window(SCALE)
                # mGBA 加载完 ROM 之后还会自己 resize 一次（把窗口顶回 1x），
                # 所以延后连补几刀，否则会看到「先 2x 再跳回 1x」。
                win.fit_window_later(SCALE)
                return proc
            if "bind failed" in text:
                raise SystemExit(f"[x] 端口 {PORT} 被占用，关掉上一个实例或设 RNG_PORT")
        if proc.poll() is not None:
            raise SystemExit(f"[x] mGBA 退出了（code={proc.returncode}），看 {logfile}")
        time.sleep(0.25)
    raise SystemExit(f"[x] 启动超时，看 {logfile}")


def close(proc, args=None) -> None:
    """结束一个模拟器进程。

    ★ 只 terminate() 在 Windows 上经常杀不掉 mGBA（它有自己的退出流程），
      表现就是「跑完了、日志也不动了，但窗口还开着」。
      改成 terminate → 等 1.5 秒 → 还活着就 taskkill /F。
      只杀自己的 pid，按 /IM 会把手动窗口一起带走。
    """
    if proc is None:
        return
    try:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=1.5)
                return
            except subprocess.TimeoutExpired:
                pass
            subprocess.run(["taskkill", "/F", "/PID", str(proc.pid)],
                           capture_output=True)
    except Exception:                       # noqa: BLE001
        pass


def maybe_close(proc, args) -> None:
    """`--close` 时结束模拟器，不让它留在桌面上。"""
    if proc is None or args is None or not getattr(args, "close", False):
        return
    close(proc)
