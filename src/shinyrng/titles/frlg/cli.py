"""rng.py — 火红定点乱数：只有两个功能

    1) 列闪光点        python -m shinyrng.titles.frlg    # 从当前 advance 往后搜 100000 步
                       python -m shinyrng.titles.frlg --frames 30000
    2) 指定 advance 按 A
                       python -m shinyrng.titles.frlg press 14320        # 绝对 advance（与 PokeFinder 同口径）
                       python -m shinyrng.titles.frlg press 6300 --rel   # 相对：再走 6300 步
    一条龙验证          python -m shinyrng.titles.frlg auto --frames 20000

模拟器是**前台可见**的，能直接看画面。只读内存，不改存档。

────────────────────────────────────────────────────────────────
关于「帧」这个词 —— 这是最容易对不上的地方，务必分清三个量：

  * RNG 步（advance）  每次 RNG 调用走一步。列表和 press 用的都是它。
  * 画面帧             模拟器每渲染一帧。实测这块区域 **1.11 步/帧**，
                       所以 6268 步只走了 5700 帧，两者不是 1:1。
  * 被跳过的步          游戏在某些帧一次走多步（3/5/7/9 步），
                       中间那些步永远不是"帧落点"，落在上面的目标按不到
                       （实测约 10% 的步被跳过）。脚本会检测到并自动换下一个点。

所以：列表里的 advance 是**绝对量**（以初始种子 0x02020000 为 0），
跨会话稳定，可以直接喂给 press；而"距当前"那一列只是参考，每次重启都会变
（从读档到脚本连上之间跑了几十帧，起点 advance 每次都不太一样）。

原理：定点宝可梦的 PID 完全由按下 A 那一刻的 RNG 状态决定。
    按下 A 处   -> advance = target - k
    生成 PID 处 -> advance = target        （k 实测 = 3）
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from ... import paths
from ...core.lcg import distance, step
from ...core.method import method1
from ...core.shiny import NATURES, SHINY_MARK as SHINY, shiny_of
from ...emu.mgba.client import Client
from ...emu.mgba.launch import (
    FPS_TARGET,
    SCALE,
    SHOW_FPS,
    same_bytes as _same_bytes,
    save_counter as _save_counter,
)
from ...engine.offset import Recomputer
from ...engine.plan import scan_chunks
from ...engine.report import Reporter
from ...protocol import ui_mode
from . import breeding, items, pokes, savefile, species as species_mod, wild_table
from .species import SPECIES_NAMES, species_name  # noqa: F401  表格与 --species 都要用

# 游戏标识（roms/ 下的目录名）。三代只接了火红；叶绿共用同一套内存布局。
GAME_NAME = "FireRed"

# FRLG 的 gSaveBlock1Ptr（实测 0x03005008 是空的，这里是 0x03005048）
SAVEBLOCK1_PTR = 0x03005048

# 运行目录 = ROM 所在目录：mGBA 的 cwd 设这里，.sav 就落在 ROM 旁边
RUNDIR = paths.game_dir(GAME_NAME)
SHOTS = paths.shots_dir()
SCRIPT = paths.lua_script()
EMU = paths.mgba_portable_dir()
MGBA = paths.mgba_exe()
ROM = paths.rom_for(GAME_NAME)
SAV = paths.sav_for(GAME_NAME)
SS = paths.state_for(GAME_NAME, 1)
PORT = int(os.environ.get("RNG_PORT", "23450"))

# 模拟器相关的实现在 shinyrng.emu.mgba，这里保留旧名字，
# 免得把几十个调用点全改一遍（Stage 2 抽 engine 时再统一收口）。
from ...emu.mgba.launch import (        # noqa: E402
    close as _close_proc_impl,
    maybe_close as _maybe_close_impl,
    prepare as _mgba_prepare,
    launch as _mgba_launch,
)
from ...emu.mgba.window import (         # noqa: E402
    fit_window as _fit_window,
    fit_window_later as _fit_window_later,
    pin_fps as _pin_emu_fps,
    pin_showfps as _pin_emu_showfps,
    pin_window as _pin_emu_window,
)


def launch(use_state: bool = True, state: str | None = None,
           kill_existing: bool = True):
    """起 mGBA（本作的 ROM / 存档路径已经由 paths 定好）。"""
    return _mgba_launch(GAME_NAME, use_state=use_state, state=state,
                        kill_existing=kill_existing)


def prepare():
    """准备 mGBA 副本与游戏文件，返回 (exe, rom, ss|None)。"""
    return _mgba_prepare(GAME_NAME)


def _close_proc(proc) -> None:
    _close_proc_impl(proc)


def _maybe_close(proc, args) -> None:
    _maybe_close_impl(proc, args)


# ★ 输出被管道接走时（面板、并行 worker），默认会用系统代码页（GBK），
#   调用方按 UTF-8 解码就变成「◆◆◆」乱码。这里强制 UTF-8。
#   直接跑在控制台时 isatty 为真，不动它（控制台自己有正确的代码页）。
if not sys.stdout.isatty():
    for _s in (sys.stdout, sys.stderr):
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

def _env_path(key: str, default: Path) -> Path:
    """可以用环境变量换游戏文件（GUI 就是这么传的）。"""
    v = os.environ.get(key)
    return Path(v) if v else default


K_DEFAULT = 3          # 按 A -> 生成 PID 之间的 RNG 步数（实测）

BATTLE_PID = 0x02023F8C   # 战斗中的敌方 PID（野生 / 剧情战）
GIFT_PID = 0x020243D8     # 礼物宝可梦入队后的 PID（游戏城兑换等，实测稳定）
GIFT_K = 2                # 礼物：按键 -> 生成 PID 的步数，实测恒为 2 且严格 1:1
FLASH = 131072

# RNG 内核（step / distance / method1 / shiny_of）在 shinyrng.core，
# 图鉴中文名在 .species。这里只留各场景自己的取数和打印。

# ---------------------------------------------------------------- 两个功能

def show_info(st: dict):
    seed, initial = int(st["seed"], 16), int(st["initial"], 16)
    tid, sid = int(st["tid"]), int(st["sid"])
    print(f"  当前帧号 {st.get('vframe', '?')}")
    print(f"  初始种子 0x{initial:04X}   当前种子 0x{seed:08X}   "
          f"advance {distance(initial, seed)}")
    print(f"  TID/SID  {tid}/{sid}")
    return seed, initial, tid, sid


def next_shiny_adv(initial: int, tid: int, sid: int, start: int, horizon: int = 100000):
    """从 start 开始找下一个闪光点，返回其 advance（生成 PID 的位置）。"""
    for adv in range(start, start + horizon):
        if method1(initial, adv, tid, sid)["shiny"]:
            return adv
    return None


def list_frames(initial: int, tid: int, sid: int, adv0: int,
                limit: int, k: int, max_steps: int) -> list:
    """功能 1：列闪光点。返回 [(adv, pid)]。

    adv 是「生成 PID 的 advance」，与 PokeFinder 的 advance 完全同口径；
    真正按下 A 的位置是 adv - k。
    """
    print(f"  {'advance':<9s}{'距当前':<8s}{'PID':<10s}  "
          f"个体(HP/攻/防/特攻/特防/速)   性格   闪光")
    span = max(1, max_steps)
    hits: list = []
    rows: list = []

    def each(n, start):
        """这一块里会出闪的那些 (adv, sp)，以及要打印的行。"""
        out = []
        for adv in range(adv0 + k + 1 + start, adv0 + k + 1 + start + n):
            sp = method1(initial, adv, tid, sid)
            if sp["shiny"]:
                out.append((adv, sp))
        return out

    def on_row(item):
        adv, sp = item
        hits.append((adv, sp["pid"]))
        row = _row_of(adv - k, sp)            # 表格里显示「按下 A 的 advance」
        rows.append(row)
        _emit_point(row)                      # 边扫边入表
        iv = sp["ivs"]
        print(f"  {adv:<9d}{adv - k - adv0:<8d}{sp['pid']:08X}  "
              f"{iv[0]:2d}/{iv[1]:2d}/{iv[2]:2d}/{iv[3]:2d}/{iv[4]:2d}/{iv[5]:2d}   "
              f"{NATURES[sp['nature']]:<5s}  {SHINY[sp['shiny']]}")

    def on_progress(done, total):
        _progress(done / total, f"扫描闪光点 已看 {done} / {total} 步")

    scan_chunks(max_steps, each, on_row=on_row, on_progress=on_progress,
                limit=limit)

    _progress(1.0)
    _emit_points(rows)
    return hits


# 进度条 / 秒数 / 人话：实现在 engine.session（两代共用）。
# 这里留旧名字当薄壳，免得把三十多个调用点全改一遍。
from ...engine.session import (      # noqa: E402
    BAR_W,
    EMPTY,
    FORCE_PROGRESS,
    FULL,
    bar as _bar,
    fmt_sec as _fmt_sec,
    supports_block as _supports_block,
    wait_note as _wait_note,
    progress as _session_progress,
)


def _read_all_mons(client, tid: int, sid: int) -> list:
    """读队伍 + PC 里的全部宝可梦（「已拥有」列的数据源）。

    这是「火红怎么读内存」的知识，所以留在本作；读几次、读挂了怎么办
    由 engine.report.Reporter 统一管。
    """
    mons = list(pokes.read_party(client, tid, sid))
    pc = pokes.read_pc(client, tid, sid, None)
    for box in (pc or {}).get("boxes", []):
        mons.extend(box["mons"])
    return mons


# 协议行的发出与「已拥有」快照：实现在 engine.report（两代共用）。
# 这里留旧名字当薄壳，免得把三十个调用点全改一遍。
_REPORTER = Reporter(read_mons=_read_all_mons, name_of=species_name)


def bind_owned(client, tid: int, sid: int) -> None:
    """读一次队伍 / PC，记下已有的闪光图鉴编号（每个进程只读一次）。"""
    _REPORTER.bind_owned(client, tid, sid)


def _owned_flag(species: int) -> bool | None:
    """同图鉴编号的闪光在队伍 / PC 里出现过就算有；还没读内存返回 None。"""
    return _REPORTER.owned_flag(species)


def _row_of(adv: int, sp: dict, species: int = 0) -> dict:
    """把一条闪光点转成表格行（面板直接拿去渲染）。

    物种优先用传进来的，其次用 wild_state 从 ROM 表算出来的那个；
    两者都没有才留空（以前只能靠实战学习，现在有表就能直接算）。
    """
    sp_id = species or sp.get("species") or 0
    # 性别：0 ♂ / 1 ♀ / 2 无性别（面板那一列的口径，和 breeding 一致）。
    # 个体值算完了就能定，不用等抓到 —— 种族性别比 + PID 低字节。
    gd = sp.get("gender")
    if gd is None and sp_id:
        try:
            gd = breeding.gender(ROM, sp_id, sp["pid"])
        except (OSError, ValueError, KeyError):
            gd = None
    # 槽位对外的编号统一成 1 起（和面板第 1 步那 12 个 chip 一致）。
    # 游戏内部是 0-11，差 1 会让「chip 写 1 烈雀、表格写 0 烈雀」看着对不上。
    idx = sp.get("slot_index")
    return {
        "adv": adv,
        "pid": f"{sp['pid']:08X}",
        "ivs": sp["ivs"],
        "nature": NATURES[sp["nature"]],
        "gender": gd,
        "shiny": sp["shiny"],
        # 图鉴编号已有 → True；没有 → False；还没读内存 → None
        "owned": _owned_flag(sp_id),
        "slot": (idx + 1) if isinstance(idx, int) else sp.get("slot"),
        "slot_roll": sp.get("slot"),                    # 0-99 原始掷骰值
        "level": sp.get("level", 0),
        "species": sp_id,
        "species_name": species_name(sp_id) if sp_id else "",
    }


def _emit_points(rows: list) -> None:
    """整张闪光点表发给面板。"""
    _REPORTER.points(rows)


def _emit_point(row: dict) -> None:
    """每扫到一个闪光点就立刻发给面板（增量一行）。"""
    _REPORTER.point(row)


def _emit_pokes(payload: dict) -> None:
    """把队伍 / PC 的解析结果发给面板。"""
    _REPORTER.pokes(payload)


def _emit_zone(place, zone, terrain: str = "land") -> None:
    """当前地图的遇敌表（面板第 1 步那 12 个槽）。

    物种中文名由本作的 species_name 提供（三代有 386 项表，别的代没有），
    所以名字走 Reporter 构造时注入的 name_of，protocol 不维护物种表。
    """
    _REPORTER.zone(place, zone, terrain)


def _emit_got(adv: int, sp: dict, pid: int | None = None,
              species: int = 0, trying: bool = False) -> None:
    """报告「正在打 / 已经打到」这一个点。"""
    row = _row_of(adv, sp, species)
    if pid is not None:
        row["pid"] = f"{pid:08X}"
    _REPORTER.got(adv, got=None if trying else True,
                  trying=True if trying else None, row=row)


def _slot_species(slot) -> int:
    """槽值 → 物种（从实战中学习到的，没有就返回 0）。"""
    if slot is None:
        return 0
    data = _load_wilds()
    try:
        return int(data.get("_slots", {}).get(str(slot), 0))
    except (TypeError, ValueError):
        return 0


def _learn_slot(slot, species: int) -> None:
    """命中后把「这个槽值是这只」记下来，以后列点就能直接显示物种名。"""
    if slot is None or not species:
        return
    data = _load_wilds()
    slots = data.setdefault("_slots", {})
    if slots.get(str(slot)) != species:
        slots[str(slot)] = species
        try:
            WILDS_JSON.write_text(json.dumps(data, ensure_ascii=False, indent=2,
                                             sort_keys=True), encoding="utf-8")
        except OSError:
            pass


def _progress(frac: float, note: str = "") -> None:
    """给面板发进度信号（0~1 + 一行备注）。

    只有面板启动时才发（RNG_UI=1），命令行下完全不出现。
    面板会把这行从日志里摘掉，只用来推进度条和右侧那行说明。
    备注里要带**具体数字**和**预计剩余时间**，不然用户不知道还要等多久。
    """
    _session_progress(frac, note)


def press_abs(client: Client, initial: int, tid: int, sid: int,
              k: int, target_adv: int, hold: int, max_try: int = 6):
    """功能 2：让 target_adv 处生成 PID（按下 A 的时机是 target_adv - k）。

    游戏在某些帧会一次推进多步（实测约每 10 步有 1 步被跳过），
    落在被跳过的那一步上就永远命中不了 —— 这时自动换下一个闪光点。
    等待期间在控制台打一条进度条：当前帧 / 预计目标帧 / advance / 百分比。
    """
    tty = sys.stdout.isatty()
    force = FORCE_PROGRESS
    for _ in range(max_try):
        st = client.state()
        cur_seed = int(st["seed"], 16)
        cur_adv = distance(initial, cur_seed)
        press_adv = target_adv - k
        delta = press_adv - cur_adv

        if delta < 0:
            print(f"  跳过 advance {target_adv}（已经过去 {abs(delta)} 步了）")
            nxt = next_shiny_adv(initial, tid, sid, max(cur_adv + k + 1, target_adv + 1))
            if nxt is None:
                raise SystemExit("  后面 10 万步内没有闪光点了")
            target_adv = nxt
            continue

        vf0 = int(st["vframe"])
        sp = method1(initial, target_adv, tid, sid)
        print(f"  目标 advance {target_adv}（按下 A 时 advance {press_adv}，还需 {delta} 步）")
        print(f"  预期 PID {sp['pid']:08X}  {SHINY[sp['shiny']]}")
        print("  " + client.arm(step(cur_seed, delta), hold))

        rate = 1.11          # 步/帧 初始估计，运行时用实测值平滑修正
        last_pct = -1
        last_len = 0
        t_start = time.time()
        deadline = t_start + max(30.0, delta / 40.0 + 30.0)
        hit = False

        while time.time() < deadline:
            st = client.state()
            now_vf = int(st["vframe"])
            now_adv = distance(initial, int(st["seed"], 16))
            done = max(0, now_adv - cur_adv)
            frac = min(1.0, done / delta) if delta else 1.0
            _progress(frac, _wait_note(done, delta, time.time() - t_start, "距按键"))

            df = now_vf - vf0
            if df >= 8 and done >= 8:
                inst = done / df
                if 0.5 < inst < 4.0:                 # 过滤掉暂停/瞬移造成的异常值
                    rate = rate * 0.7 + inst * 0.3
            est_vf = vf0 + int(round(delta / rate))

            # 先判按下/跳过，再画进度条：state 有 ~0.1s 采样延迟，
            # 否则会先打一条已经过冲的 100% 进度行
            if st["pressed"] == "1":
                actual = int(st["press_frame"])
                done_line = (f"  帧 {actual}（按下时）   "
                             f"advance {press_adv} / {press_adv}   "
                             f"100.0% {_bar(1.0)}")
                if tty:
                    pad = max(0, last_len - len(done_line)) + 6
                    sys.stdout.write("\r" + done_line + " " * pad + "\n")
                    sys.stdout.flush()
                else:
                    print(done_line)
                print(f"  OK 已按下 A：画面第 {actual} 帧（+{actual - vf0} 帧，"
                      f"实测 {delta / max(1, actual - vf0):.2f} 步/帧），RNG +{delta} 步")
                return target_adv, actual

            if st.get("missed") == "1":
                if tty:
                    sys.stdout.write("\r" + " " * (last_len + 8) + "\r")
                    sys.stdout.flush()
                print(f"  advance {press_adv} 落在被跳过的步上（这一帧 RNG 一次走了多步），换下一个闪光点")
                nxt = next_shiny_adv(initial, tid, sid, target_adv + 1)
                if nxt is None:
                    raise SystemExit("  后面 10 万步内没有闪光点了")
                target_adv = nxt
                hit = True
                break

            text = (f"  帧 {now_vf} / ≈{est_vf}   "
                    f"advance {now_adv} / {press_adv}   "
                    f"{frac * 100:5.1f}% {_bar(frac)}")

            if tty:
                pad = max(0, last_len - len(text)) + 4   # 中文占两列，多补几个空格防残留
                sys.stdout.write("\r" + text + " " * pad)
                sys.stdout.flush()
                last_len = len(text)
            elif force:
                print(text)
            else:
                pct = int(frac * 10)
                if pct > last_pct:
                    last_pct = pct
                    print(text)
            time.sleep(0.1)
        if hit:
            continue
        raise SystemExit("  [x] 等按键超时")
    raise SystemExit("  [x] 连续多个闪光点都被跳过，换个位置再试")


def cmd_sav() -> int:
    """看一眼原档状态：存档次数、游戏时间、文件时间。"""
    p = SAV
    if not p.is_file():
        print(f"  {p.name}  （不存在）")
        return 0
    st = p.stat()
    play = ""
    try:
        d = p.read_bytes()
        for off in range(0, min(len(d), 0x20000) - 0x1000 + 1, 0x1000):
            sec = d[off:off + 0x1000]
            sid, _ = struct.unpack("<HH", sec[0xFF4:0xFF8])
            sig, _ = struct.unpack("<II", sec[0xFF8:0x1000])
            if sig == 0x08012025 and sid == 0:
                h, m, se = struct.unpack("<HBB", sec[0x0E:0x12])
                play = f"{h}:{m:02d}:{se:02d}"
                break
    except OSError:
        pass
    t = time.strftime("%m-%d %H:%M:%S", time.localtime(st.st_mtime))
    print(f"  原档  {p.name}")
    print(f"        存档次数 {_save_counter(p)}   游戏时间 {play or '?'}   "
          f"文件时间 {t}   {st.st_size} 字节")
    print("  → mGBA 直接读写这个原文件，没有别名 / 副本，也不需要同步。")
    return 0


def cmd_sync() -> int:
    """兼容入口：现在直接读写原文件，已经不需要同步了。"""
    print("  mGBA 直接读写游戏目录里的原 .sav / .ss1，不需要同步。")
    if SAV.is_file():
        print(f"  当前原档存档次数 {_save_counter(SAV)}。")
    return 0


def _find_adv(initial: int, tid: int, sid: int, pid: int, lo: int, hi: int):
    for adv in range(lo, hi):
        if method1(initial, adv, tid, sid)["pid"] == pid:
            return adv
    return None


# 礼物宝可梦入队后 PID 所在的区域（EWRAM 队伍数据）。
# ★ 不要写死单个地址：0x020243D8 只在换迷你龙时恰好有值，
#   换成凯西就落到别处了，所以这里扫一段，用 RNG 序列反查来认。
# 赠予类（游戏城兑换 / 化石复活）的 PID 落点。实测不同场景地址不一样：
# 游戏城兑换在 0x02024xxx，化石复活在 0x020312D0（临时缓冲），
# 所以先扫常规队伍区，扫不到再兜底扫整段 EWRAM（128KB，约 0.3 秒）。
GIFT_SCAN = (0x02024000, 0x02025000)
GIFT_SCAN_WIDE = (0x02020000, 0x02040000)

# 甜香/野生：载入后先走过这么多步再按键（避开画面过渡期，那段时间按键会被吞）
WILD_WARM = 150
# 从「按键」到「遇敌判定起点」的步数（甜香动画）。实测 251~260，取中位。
WILD_OFFSET = 258


def _scan_gift_pid(client: Client, initial: int, tid: int, sid: int, a0: int):
    """在队伍区找「能在 [a0-40, a0+1600] 的 RNG 序列里对上」的 PID。

    只认这个窗口内的值，队伍里的老成员（adv 差几万步）自然不会误判。
    返回 (pid, adv, 地址) 或 (None, None, None)。
    """
    lo, hi = max(0, a0 - 40), a0 + 1600
    want = {method1(initial, adv, tid, sid)["pid"]: adv for adv in range(lo, hi)}
    for start, end in (GIFT_SCAN, GIFT_SCAN_WIDE):
        buf = bytearray()
        while start + len(buf) < end:
            n = min(512, end - start - len(buf))
            raw = client.cmd(f"read {start + len(buf):08X} {n}")
            if not raw.startswith("OK"):
                break
            try:
                buf += bytes(int(x, 16) for x in raw[3:].split())
            except ValueError:
                break
        for off in range(0, len(buf) - 3, 4):
            val = struct.unpack("<I", buf[off:off + 4])[0]
            if val in want:
                return val, want[val], start + off
    return None, None, None


def _wait_battle(client: Client, initial: int, tid: int, sid: int,
                 press_adv: int, wait: float = 8.0):
    """等战斗数据出现并回读敌方 PID，返回 (pid, 生成它的 advance)。

    只认「能在 RNG 序列里对上」的值，避免读到存档里上一场战斗的残留。
    """
    t0 = time.time()
    while time.time() - t0 < wait:
        pid = client.pid().get(0x02023F8C)
        if pid:
            adv = _find_adv(initial, tid, sid, pid, press_adv - 40, press_adv + 800)
            if adv is not None:
                return pid, adv
        time.sleep(0.1)
    return None, None


def _attempt(client: Client, initial: int, tid: int, sid: int,
             state: str, steps: int, hold: int, wait: float = 8.0, mask: int = 1,
             pid_addr: int = BATTLE_PID, extra_press: int = 0,
             gift_scan: bool = False):
    """载入即时存档 → 等 RNG 恰好走过 steps 步时按键 → 读 PID。

    返回 (pid, 按键时的 advance, 生成 PID 的 advance)。

    ★ 为什么按种子而不是按帧：这块地形每帧走 1~9 步不等，等 N 帧对不准 advance，
      实测同一帧数两次能差 80 步；改成「种子精确命中」后两次完全一致。
    ★ pid_addr：野生/剧情战读 BATTLE_PID；礼物宝可梦（游戏城兑换）读 GIFT_PID，
      因为礼物不进战斗，战斗区永远是 0。
    """
    line = client.cmd(f"loadarmseed {state} {steps} {hold} {mask}")
    if line.startswith("ERR"):
        raise SystemExit(f"  [x] 载入存档失败：{line}")

    seed0 = None
    for part in line.split():
        if part.startswith("seed0="):
            seed0 = int(part.split("=")[1], 16)
    base_adv = distance(initial, seed0) if seed0 is not None else 0
    client.last_base = base_adv          # 载入点的 advance（精确，用于算偏移）

    tty = (sys.stdout.isatty() or os.environ.get("RNG_PROGRESS") == "1") and steps > 400
    t0 = time.time()
    limit = max(25.0, steps / 60.0 + 20.0)
    a0 = None
    while time.time() - t0 < limit:
        st = client.state()
        if st["pressed"] == "1":
            a0 = distance(initial, int(st["seed"], 16))
            break
        if st.get("missed") == "1":
            return None, None, None
        got = distance(initial, int(st["seed"], 16)) - base_adv   # 从载入点起走了多少
        frac = min(1.0, max(0.0, got / steps)) if steps else 1.0
        if steps:
            _progress(frac, _wait_note(got, steps, time.time() - t0))
        if tty and steps:
            sys.stdout.write(f"\r    等 {steps} 步后按键：已走 {frac * 100:5.1f}% {_bar(frac)}")
            sys.stdout.flush()
        time.sleep(0.05)
    if tty:
        sys.stdout.write("\r" + " " * 60 + "\r")
        sys.stdout.flush()
    if a0 is None:
        return None, None, None

    for _ in range(extra_press):        # 礼物要先选「是」、再拒绝昵称，把流程走完
        client.hold(1, hold)
        time.sleep(0.9)

    t1 = time.time()
    while time.time() - t1 < wait:
        if gift_scan:
            pid, adv, addr = _scan_gift_pid(client, initial, tid, sid, a0)
            if pid:
                return pid, a0, adv
            time.sleep(0.25)             # 扫描一次要读 4KB，别打太密
            continue
        pid = client.pid().get(pid_addr)
        if pid:
            adv = _find_adv(initial, tid, sid, pid, a0 - 40, a0 + 1600)
            if adv is not None:          # 能对上 RNG 才算新的，否则是存档里的残留
                return pid, a0, adv
        time.sleep(0.1)
    return None, a0, None


def _retarget(client: Client, initial: int, tid: int, sid: int,
              state: str, hold: int, target_adv: int, mask: int = 1):
    """从即时存档重来，用闭环把 PID 打到 target_adv。返回 (pid, adv) 或 (None, None)。

    按键时机按 RNG 步数控制（1:1 换成 advance），所以差额直接补给 steps 即可。

    ★ 收敛算法与 Gen6 共用（engine.offset.Recomputer）：每轮按**实测量出的偏移
      重算** steps，而不是 `steps += 误差`。累加会把轮询延迟和按键抖动一起叠进去，
      在两个值之间来回震荡。
    """
    _, _, base = _attempt(client, initial, tid, sid, state, 0, hold, mask=mask)
    if base is None:
        return None, None

    # 这里「命令点」就是 steps，「实测点」是 adv，两者都在同一套 advance 口径上，
    # 所以 delta = adv - (base + steps) 就是纯物理偏移。
    rc = Recomputer(lead=0)
    steps = max(0, target_adv - base)
    for _ in range(4):
        pid, _, adv = _attempt(client, initial, tid, sid, state, steps, hold, mask=mask)
        if adv is None:
            steps += 4
            continue
        if adv == target_adv:
            return pid, adv
        steps = max(0, int(rc.learn(target=target_adv,
                                    measured=adv, commanded=base + steps)))
        if steps < 0:
            break
    return None, None


FOSSIL_GAP = 900        # 第一次 A → 第二次 A 的步数（要大于第一段文本打完的时间）
FOSSIL_OFFSET = 2       # 第二次 A → 生成 PID 的步数（实测 +2）


def _fossil_attempt(client, initial, tid, sid, state, steps1, hold,
                    gap: int = FOSSIL_GAP):
    """化石复活的一次尝试：两次**精确** A。

    ★ 为什么必须要两次、而且两次都得按种子触发：
      存档停在「化石已经复活好了！」这句。第一次 A 关掉它、接上下一段文本，
      第二次 A 关掉下一段，游戏才真正把宝可梦发给你 —— 生成点在**第二次 A + 2 步**。
      如果第二次用墙钟延时按，生成点会跟着模拟器速度乱漂（实测偏移 3~1087 乱跳）；
      两次都按种子触发后 100% 复现（实测两次都是 +2）。

    返回 (pid, a1, a2, pid_adv, base_adv)；base_adv 是这次载入点。
    """
    line = client.cmd(f"loadarmseed {state} {steps1} {hold} 1")
    if line.startswith("ERR"):
        return None, None, None, None, None
    seed0 = None
    for part in line.split():
        if part.startswith("seed0="):
            seed0 = int(part.split("=")[1], 16)
    base = distance(initial, seed0) if seed0 is not None else 0

    def wait_pressed(target: int, label: str):
        """等到按键真正按下；同时按「已走 / 总共」推进度条。

        ★ 超时不能写死 25 秒：steps 上万时要等几十秒，写死会误判成失败。
        """
        span = max(1, target - base)
        t0 = time.time()
        budget = max(40.0, span / 120.0 + 30.0)
        while time.time() - t0 < budget:
            st = client.state()
            if st["pressed"] == "1":
                return distance(initial, int(st["seed"], 16))
            if st.get("missed") == "1":
                return None
            cur = distance(initial, int(st["seed"], 16))
            _progress(min(1.0, max(0.0, (cur - base) / span)),
                      _wait_note(cur - base, span, time.time() - t0, label))
            time.sleep(0.02)
        return None

    a1 = wait_pressed(base + steps1, "等第一次 A")
    if a1 is None:
        return None, None, None, None, base

    client.arm(step(initial, a1 + gap), hold)
    a2 = wait_pressed(a1 + gap, "等第二次 A")
    if a2 is None:
        return None, a1, None, None, base

    for _ in range(60):                      # PID 在 +2，但要等内存写进去
        pid, adv, _addr = _scan_gift_pid(client, initial, tid, sid, a2)
        if pid:
            return pid, a1, a2, adv, base
        time.sleep(0.2)
    return None, a1, a2, None, base


def cmd_fossil(args) -> int:
    """化石复活（红莲研究所）：两次精确 A，精算打闪。

    机制上是赠予类（Method 1），和礼物同一套；区别只在流程 ——
    「交出化石」不决定闪光，「领取」才决定，所以存档要停在这句
    「化石已经复活好了！」还没被按掉的时候。
    """
    proc = launch()
    client = Client()
    try:
        st = client.state()
        print("[mGBA] 已启动（前台可见）")
        seed, initial, tid, sid = show_info(st)
        bind_owned(client, tid, sid)      # 表格「已拥有」列的快照
        print(f"  存档      {args.state}（停在「化石已经复活好了」那一屏，还没按 A）")
        print()

        print("  标定：按两次 A，量出「第二次 A → 生成 PID」的偏移")
        pid0, a10, a20, adv0, base0 = _fossil_attempt(
            client, initial, tid, sid, args.state, 120, args.hold, args.gap)
        if adv0 is None:
            print("  [x] 标定失败：按两次 A 之后没读到 PID。检查：")
            print("      1) 存档停在「化石已经复活好了！」这句、还没按过 A")
            print(f"      2) 若第一段文本更长，加大 --gap（现在 {args.gap}）")
            return 1
        offset = adv0 - a20
        print(f"  载入 adv {base0} → 第一次 A {a10} → 第二次 A {a20} → PID adv {adv0}")
        print(f"  偏移：第二次 A + {offset} 步")
        print()

        targets = []
        if args.adv:
            targets.append((args.adv, method1(initial, args.adv, tid, sid)))
        else:
            span = max(1, args.frames)
            report = max(1, span // 60)
            for i, adv in enumerate(range(adv0 + 1, adv0 + args.frames)):
                if i % report == 0:
                    _progress(i / span, f"扫描闪光点 已看 {i} / {span} 步")
                sp = method1(initial, adv, tid, sid)
                if sp["shiny"]:
                    if args.square and sp["shiny"] != 2:
                        continue
                    targets.append((adv, sp))
                    _emit_point(_row_of(adv, sp))   # 边扫边入表
                    if args.limit and len(targets) >= args.limit:
                        break
            _progress(1.0)
        if not args.adv:               # 单点打点不动表格，别把列出来的点清掉
            _emit_points([_row_of(T, sp)
                          for T, sp in targets])
        if not targets:
            print(f"  {args.frames} 步内没有闪光点，加大 --frames")
            return 0

        if args.plan:
            print(f"  共 {len(targets)} 个闪光点（基准 advance {adv0}）")
            print(f"  {'advance':<10s}{'PID':<10s}  "
                  f"个体(HP/攻/防/特攻/特防/速)   性格     闪光")
            for T, sp in targets:
                iv = sp["ivs"]
                print(f"  {T:<10d}{sp['pid']:08X}  "
                      f"{iv[0]:2d}/{iv[1]:2d}/{iv[2]:2d}/{iv[3]:2d}/{iv[4]:2d}/{iv[5]:2d}   "
                      f"{NATURES[sp['nature']]:<6s} {SHINY[sp['shiny']]}")
            print()
            print("  想直接打某个点：python -m shinyrng.titles.frlg fossil <advance>")
            return 0

        print(f"  找到 {len(targets)} 个闪光点，开始逐个打")
        for idx, (T, sp) in enumerate(targets, 1):
            iv = sp["ivs"]
            print()
            print(f"  [{idx}/{len(targets)}] 目标 advance {T}   PID {sp['pid']:08X}  "
                  f"{SHINY[sp['shiny']]}  个体 "
                  f"{iv[0]:2d}/{iv[1]:2d}/{iv[2]:2d}/{iv[3]:2d}/{iv[4]:2d}/{iv[5]:2d}  "
                  f"{NATURES[sp['nature']]}")
            # ★ steps1 和 PID advance 不是严格单调：按键落在文本动画不同位置时，
            #   脚本多吃几步 RNG，实测 ±8 步来回跳。所以像野生那样排队搜索 ——
            #   先按差额补，再把邻近几步一起排进队列，谁先中谁算。
            first = max(0, T - offset - args.gap - base0)
            queue = [first]
            tried = set()
            ok = False
            for k in range(max(6, args.scan)):
                while queue and queue[0] in tried:
                    queue.pop(0)
                if not queue:
                    break
                steps1 = queue.pop(0)
                tried.add(steps1)
                pid2, a12, a22, adv2, base2 = _fossil_attempt(
                    client, initial, tid, sid, args.state, steps1, args.hold, args.gap)
                if adv2 is None:
                    print(f"    [{k + 1}] steps={steps1}：没读到 PID")
                    continue
                diff = T - adv2
                print(f"    [{k + 1}] steps={steps1:<6d} → PID adv {adv2}，"
                      + ("正中目标" if diff == 0 else
                         (f"超出 {abs(diff)} 步" if diff < 0 else f"还差 {diff} 步")))
                if diff == 0:
                    print(f"  ✔ 命中：PID {pid2:08X}  advance {T}  {SHINY[sp['shiny']]}")
                    _emit_got(T, sp, pid2)
                    time.sleep(1.6)
                    print("  截图 " + str(_shot_ready(client, f"fossil_{T}")))
                    ok = True
                    break
                for cand in (steps1 + diff, steps1 + diff + 1, steps1 + diff - 1,
                             steps1 + diff + 2, steps1 + diff - 2):
                    if cand >= 0 and cand not in tried and cand not in queue:
                        queue.append(cand)
                queue.sort(key=lambda x: abs(x - (steps1 + diff)))
            if ok:
                return 0
            print("    这个点没打中，换下一个")
        print("  [x] 候选都试完了，加大 --frames 再来")
        return 1
    finally:
        client.close()
        _maybe_close(locals().get("proc"), locals().get("args"))


def cmd_gift(args) -> int:
    """礼物宝可梦（游戏城兑换 / NPC 赠送）：定点式，精确打闪。

    ★ 与 press 的关键区别：礼物**不进战斗**，PID 直接写进队伍缓冲 GIFT_PID，
      战斗区 0x02023F8C 永远是 0 —— 所以 talk/press 会一直报「没抓到」。
    ★ 实测偏移恒为 2 步，而且和按键步数严格 1:1（steps 0/100/300/600 →
      PID adv 2518/2618/2818/3118），所以能像定点一样精算，不用扫描。
    """
    proc = launch()
    client = Client()
    try:
        st = client.state()
        print("[mGBA] 已启动（前台可见）")
        seed, initial, tid, sid = show_info(st)
        bind_owned(client, tid, sid)      # 表格「已拥有」列的快照
        print(f"  存档      {args.state}（停在「按 A 就给宝可梦」的那一屏）")
        print()

        print("  标定：按一次 A 选「是」，看礼物 PID 落在哪个 advance")
        pid, a0, base = _attempt(client, initial, tid, sid, args.state, 0, args.hold,
                                 extra_press=args.repeat, gift_scan=True)
        if base is None:
            print("  [x] 没读到 PID。检查两点：")
            print("      1) 存档停在「按 A 就给宝可梦」的那一屏：")
            print("         礼物 = 「要 XX 可以吗」的是/否（光标在「是」）")
            print("         化石 = 站在红莲研究所博士面前、提示框还没弹出")
            print(f"      2) 若对话更长，加 --repeat（现在按 {args.repeat} 次）")
            return 1
        print(f"  基准：PID adv {base}（连续按 {args.repeat} 次 A 走完领取流程）")

        # 验证是不是严格 1:1，不是就按实测斜率换算
        slope = 1.0
        pid2, _, adv2 = _attempt(client, initial, tid, sid, args.state, 200, args.hold,
                                 extra_press=args.repeat, gift_scan=True)
        if adv2 is not None:
            delta = adv2 - base
            print(f"  斜率：+200 步 → PID adv +{delta}")
            if abs(delta - 200) <= 2:
                print("        严格 1:1，可以精算")
            elif delta > 100:
                slope = delta / 200.0
                print(f"        不是 1:1（{slope:.3f} adv/步），按实测斜率换算")
            else:
                print(f"  [x] 斜率异常（{delta}），这个场景可能不适用 gift 模式")
                return 1
        else:
            print("  [!] 斜率验证没读到 PID，按 1:1 继续")

        targets = []
        if args.adv:                       # 直接给 advance 就打这个点
            targets.append((args.adv, method1(initial, args.adv, tid, sid)))
        else:
            span = max(1, args.frames)
            report = max(1, span // 60)
            for i, adv in enumerate(range(base + 1, base + args.frames)):
                if i % report == 0:
                    _progress(i / span, f"扫描闪光点 已看 {i} / {span} 步")
                sp = method1(initial, adv, tid, sid)
                if sp["shiny"]:
                    if args.square and sp["shiny"] != 2:
                        continue
                    targets.append((adv, sp))
                    _emit_point(_row_of(adv, sp))   # 边扫边入表
                    if args.limit and len(targets) >= args.limit:
                        break
            _progress(1.0)
        if not args.adv:               # 单点打点不动表格，别把列出来的点清掉
            _emit_points([_row_of(T, sp)
                          for T, sp in targets])
        if not targets:
            print(f"  {args.frames} 步内没有闪光点，加大 --frames")
            return 0

        print()
        if args.plan:
            print(f"  共 {len(targets)} 个闪光点（PID 基准 advance {base}，按下 A 的步数 = advance - {base}）")
            print(f"  {'advance':<10s}{'按下步数':<10s}{'PID':<10s}  "
                  f"个体(HP/攻/防/特攻/特防/速)   性格     闪光")
            for T, sp in targets:
                iv = sp["ivs"]
                print(f"  {T:<10d}{max(0, int(round((T - base) / slope))):<10d}"
                      f"{sp['pid']:08X}  "
                      f"{iv[0]:2d}/{iv[1]:2d}/{iv[2]:2d}/{iv[3]:2d}/{iv[4]:2d}/{iv[5]:2d}   "
                      f"{NATURES[sp['nature']]:<6s} {SHINY[sp['shiny']]}")
            print()
            print(f"  想直接打某个点：python -m shinyrng.titles.frlg gift <advance>")
            return 0

        print(f"  找到 {len(targets)} 个闪光点，开始逐个打")
        for idx, (T, sp) in enumerate(targets, 1):
            iv = sp["ivs"]
            print()
            print(f"  [{idx}/{len(targets)}] 目标 advance {T}   PID {sp['pid']:08X}  "
                  f"{SHINY[sp['shiny']]}  个体 "
                  f"{iv[0]:2d}/{iv[1]:2d}/{iv[2]:2d}/{iv[3]:2d}/{iv[4]:2d}/{iv[5]:2d}  "
                  f"{NATURES[sp['nature']]}")
            steps = max(0, int(round((T - base) / slope)))
            ok = False
            for attempt in range(5):
                try:
                    pid3, a03, adv3 = _attempt(client, initial, tid, sid, args.state, steps,
                                               args.hold, extra_press=args.repeat,
                                               gift_scan=True)
                except (ConnectionResetError, OSError):
                    client = _reconnect(client)
                    continue
                if adv3 is None:
                    print(f"    第 {attempt + 1} 次 steps={steps}：没读到 PID，挪 2 步再试")
                    steps += 2
                    continue
                gap = T - adv3
                print(f"    第 {attempt + 1} 次 steps={steps}：PID adv {adv3}，"
                      + ("正中目标" if gap == 0 else (f"超出 {abs(gap)} 步" if gap < 0 else f"还差 {gap} 步")))
                if gap == 0:
                    print(f"  ✔ 命中：PID {pid3:08X}  advance {T}  {SHINY[sp['shiny']]}")
                    _emit_got(T, sp, pid3)
                    # 昵称界面留着不按（空昵称游戏不让完成），截个图看精灵颜色
                    time.sleep(1.4)
                    time.sleep(1.0)
                    print("  截图 " + str(_shot_ready(client, f"gift_{T}")))
                    ok = True
                    break
                steps += int(round(gap / slope))
                if steps < 0:
                    break
            if ok:
                return 0
            print("    这个点没打中（多半落在被跳过的步上），换下一个")
        print("  [x] 候选都试完了，加大 --frames 再来")
        return 1
    finally:
        client.close()
        _maybe_close(locals().get("proc"), locals().get("args"))


def cmd_talk(args) -> int:
    """对话 / 甜香 / 剧情后触发遇敌：找闪光点并打中。

    与定点的区别：按键之后还有一段流程才生成 PID（对话约 85 步、甜香约 520 步），
    这段时间完全由 RNG 决定，所以坐标用 advance、入口用「RNG 刚好走过 N 步」。
    实测该偏移能稳定复现，闭环一般 1~2 次就收敛。
    """
    proc = launch()
    client = Client()
    try:
        st = client.state()
        print("[mGBA] 已启动（前台可见）")
        seed, initial, tid, sid = show_info(st)
        bind_owned(client, tid, sid)      # 表格「已拥有」列的快照
        print(f"  存档      {args.state}（停在触发前一按）")
        print()

        print("  标定：跑一次，量出「按键 → 生成 PID」的偏移")
        pid, a0, base = _attempt(client, initial, tid, sid, args.state, 0, args.hold)
        if base is None:
            print("  [x] 标定失败：按键之后没抓到战斗。")
            print("      确认存档停在触发前，按一次按键就能进入战斗")
            return 1
        print(f"  基准：按键 adv {a0} → PID adv {base}（偏移 {base - a0} 步）")

        targets = []
        if args.adv:                       # 直接给 advance 就打这一个点
            targets.append((args.adv, method1(initial, args.adv, tid, sid)))
        else:
            span = max(1, args.frames)
            report = max(1, span // 60)
            for i, adv in enumerate(range(base + 1, base + args.frames)):
                if i % report == 0:
                    _progress(i / span, f"扫描闪光点 已看 {i} / {span} 步")
                sp = method1(initial, adv, tid, sid)
                if sp["shiny"]:
                    targets.append((adv, sp))
                    _emit_point(_row_of(adv, sp))   # 边扫边入表
                    if args.limit and len(targets) >= args.limit:
                        break
            _progress(1.0)
        if not args.adv:               # 单点打点不动表格，别把列出来的点清掉
            _emit_points([_row_of(T, sp)
                          for T, sp in targets])
        if not targets:
            print(f"  {args.frames} 步内没有闪光点，加大 --frames")
            return 0

        if args.plan:
            print(f"  共 {len(targets)} 个闪光点（PID 基准 advance {base}，按下步数 = advance - {base}）")
            print(f"  {'advance':<10s}{'按下步数':<10s}{'PID':<10s}  "
                  f"个体(HP/攻/防/特攻/特防/速)   性格     闪光")
            for T, sp in targets:
                iv = sp["ivs"]
                print(f"  {T:<10d}{max(0, T - base):<10d}{sp['pid']:08X}  "
                      f"{iv[0]:2d}/{iv[1]:2d}/{iv[2]:2d}/{iv[3]:2d}/{iv[4]:2d}/{iv[5]:2d}   "
                      f"{NATURES[sp['nature']]:<6s} {SHINY[sp['shiny']]}")
            print()
            print("  去掉 --plan 就会逐个尝试。")
            return 0

        print(f"  找到 {len(targets)} 个闪光点，开始逐个尝试")
        for T, sp in targets:
            iv = sp["ivs"]
            print()
            print(f"  目标 advance {T}   PID {sp['pid']:08X}  {SHINY[sp['shiny']]}  "
                  f"个体 {iv[0]:2d}/{iv[1]:2d}/{iv[2]:2d}/{iv[3]:2d}/{iv[4]:2d}/{iv[5]:2d}  "
                  f"{NATURES[sp['nature']]}")
            steps = max(0, T - base)
            hit = False
            for k in range(5):
                pid2, a02, adv2 = _attempt(client, initial, tid, sid,
                                           args.state, steps, args.hold)
                if adv2 is None:
                    print(f"    第 {k + 1} 次 steps={steps}：没抓到战斗（种子被跳过？），挪 4 步再试")
                    steps += 4
                    continue
                print(f"    第 {k + 1} 次 steps={steps}：按键 adv {a02} → PID adv {adv2}，"
                      f"差 {T - adv2}")
                if adv2 == T:
                    print(f"  ✔ 命中：PID {pid2:08X} 与预测一致，闪 {SHINY[sp['shiny']]}")
                    _emit_got(T, sp, pid2)
                    time.sleep(2.2)
                    print("  截图 " + str(_shot_ready(client, f"shiny_{T}")))
                    return 0
                steps += T - adv2
                if steps < 0:
                    print("    这个点要往回走，做不到，换下一个")
                    hit = True
                    break
            if not hit:
                print("    这个点没打中（多半落在被跳过的步上），换下一个")
        print("  [x] 候选都试完了，加大 --frames 再来")
        return 1
    finally:
        client.close()
        _maybe_close(locals().get("proc"), locals().get("args"))


def _game_id() -> str:
    """从 ROM 头拿标识：0xA0 标题(12B)、0xAC 游戏码(4B)、0xB0 厂商码(2B)。"""
    try:
        d = ROM.read_bytes()[:0xC0]
        title = d[0xA0:0xAC].decode("ascii", "ignore").strip().replace(" ", "_")
        code = d[0xAC:0xB2].decode("ascii", "ignore").strip()
        return f"{title}_{code}" if title else (code or "UNKNOWN")
    except OSError:
        return "UNKNOWN"


WILD_DIR = paths.var("wilds", _game_id())
WILDS_JSON = WILD_DIR / "wilds.json"


def _load_wilds() -> dict:
    try:
        return json.loads(WILDS_JSON.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _record_wild(species: int, adv: int, shiny: bool = False) -> None:
    """把遇到的物种记到 {游戏标识}/wilds.json。"""
    if not species:
        return
    data = _load_wilds()
    key = str(species)
    rec = data.setdefault(key, {"count": 0, "first_adv": adv, "last_adv": adv,
                                "shiny": 0})
    rec["count"] += 1
    rec["last_adv"] = adv
    if shiny:
        rec["shiny"] = rec.get("shiny", 0) + 1
    try:
        WILD_DIR.mkdir(parents=True, exist_ok=True)
        WILDS_JSON.write_text(json.dumps(data, ensure_ascii=False, indent=2,
                                         sort_keys=True), encoding="utf-8")
    except OSError:
        pass


def _shot_ready(client: Client, name: str, tries: int = 3):
    """截图；如果拍到黑屏（文件很小）就等一会儿重拍。

    命中那一刻正好赶上场景过渡（淡入/切屏）会拍到全黑图，
    看起来像"没抓到"，其实是拍早了。
    """
    last = None
    for i in range(tries):
        last = client.shot(name)
        try:
            if last.stat().st_size >= 1200:
                return last
        except OSError:
            pass
        if i < tries - 1:
            time.sleep(1.2)
    return last


def _enemy_species(client):
    """读敌方 BattleMon 的物种编号，返回 (species, level)。

    地址来自实测：gBattleMons 里敌方那只的结构头在 0x02023B9C
    （PID 在 +0x48，即 0x02023BE4），species 在 +0x00、level 在 +0x14。
    注意刚按键时这里还是 0，要等战斗画面出来才填上。
    """
    sp = lvl = 0
    for _ in range(8):                    # 偶发读到 0：字段还没填上，多等几轮
        try:
            line = client.cmd("species")
        except (ConnectionResetError, OSError):
            return 0, 0
        for part in line.split():
            if part.startswith("species="):
                sp = int(part.split("=")[1])
            elif part.startswith("level="):
                lvl = int(part.split("=")[1])
        if sp:
            return sp, lvl
        time.sleep(0.3)
    return sp, lvl


def _reconnect(client):
    """关掉旧连接、重开模拟器并连上。mGBA 连续 loadState 二十多次会自己退出。"""
    try:
        client.close()
    except Exception:
        pass
    time.sleep(0.6)
    launch()
    return Client()


def _wild_once(client, initial, tid, sid, state, steps, hold, mask):
    """一次尝试：等 steps 步 → 按键 → 返回 (pid, pid_adv)。

    ★ 要多等 WILD_WARM 步：刚载入的那一秒画面还在过渡，直接按会被吞掉
      （列物种一直"没进战斗"就是这个原因）。
    ★ 还要先做一次普通载入再 loadarmseed：连续 loadStateFile 同一份存档时，
      第二次开始游戏根本不收按键（输入通道没被重置），中转一次就恢复。
    """
    try:
        client.cmd(f"load {state}")
    except (ConnectionResetError, OSError):
        raise
    pid, a0, adv = _attempt(client, initial, tid, sid, state, steps + WILD_WARM,
                            hold, wait=4.0, mask=mask)
    if adv is None:
        return None, None
    return pid, adv


def cmd_wild_list(args) -> int:
    """持续遇敌，打印每一步遇到的物种编号，直到 Ctrl+C。"""
    proc = launch()
    client = Client()
    try:
        st = client.state()
        print("[mGBA] 已启动（前台可见）")
        show_info(st)
        print("  持续遇敌中，按 Ctrl+C 结束。物种编号就是图鉴编号。")
        print()
        initial = int(st["initial"], 16)
        tid, sid = int(st["tid"]), int(st["sid"])
        steps = max(0, args.from_steps)
        iv = 0
        used = 0
        while True:
            iv += 1
            try:
                pid, adv = _wild_once(client, initial, tid, sid,
                                      args.state, steps, args.hold, args.mask)
            except (ConnectionResetError, OSError) as e:
                print(f"  [i] 模拟器断开（{e.__class__.__name__}），重启后继续")
                client = _reconnect(client)
                used = 0
                continue
            used += 1
            if used >= 15:
                client = _reconnect(client)
                used = 0
            if adv is None:
                steps += 2
                continue
            time.sleep(1.2)
            sp, _ = _enemy_species(client)
            _record_wild(sp, adv)
            print(f"  [{iv:3d}] steps={steps:<7d} PID adv={adv:<7d} 物种 {sp}"
                  if sp else f"  [{iv:3d}] steps={steps:<7d} PID adv={adv:<7d} 物种读取失败")
            steps += 2
    except KeyboardInterrupt:
        print("\n  结束")
        return 0
    finally:
        client.close()
        _maybe_close(locals().get("proc"), locals().get("args"))


def _wild_parallel(args) -> int:
    """把闪光点分给多个模拟器同时扫（每个 worker 一套 stage + 端口）。

    单实例每次尝试要等约 596 步（5 秒），一个点扫 20 次就是 2 分钟；
    分 4 份并行，等效快 4 倍。
    """
    jobs = max(1, args.jobs)
    print(f"[并行] 启动 {jobs} 个模拟器分头扫，谁先命中就停")
    prepare()                                   # 先把 _emu 和主 stage 建好
    procs = []
    lock = threading.Lock()

    hits = []
    zone_seen = []                             # 12 个 worker 读同一张图，只转第一条

    def pump(proc, tag: str) -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            if line.startswith("@@HIT "):
                hits.append(line.strip())      # 原样收着，最后统一往上面报
                continue                       # 这行是给面板的，别混进日志
            if line.startswith("@@GOT "):
                with lock:                     # 命中/开始打：直接转给面板
                    sys.stdout.write(line)
                    sys.stdout.flush()
                continue
            if line.startswith("@@POINTS "):
                continue                       # worker 发的是分片，转发会互相覆盖表格
            if line.startswith("@@ZONE "):
                with lock:
                    if not zone_seen:
                        zone_seen.append(1)
                        sys.stdout.write(line)
                        sys.stdout.flush()
                continue
            with lock:
                sys.stdout.write(f"[{tag}] {line}")
                sys.stdout.flush()

    try:
        for i in range(jobs):
            env = os.environ.copy()
            env["PYTHONIOENCODING"] = "utf-8"   # 不设的话 worker 用 GBK 输出，主进程解码成乱码
            env["PYTHONUTF8"] = "1"
            env["RNG_WORKER"] = "1"      # 不再各建一个 _stage_wN，共用游戏目录那套 run.*
            env["RNG_PORT"] = str(PORT + 1 + i)
            env["RNG_UI"] = "1"          # 不设的话 worker 的 @@GOT 发不出来
            cmd = [sys.executable, "-u", str(Path(__file__).resolve()), "wild",
                   "--shard", f"{i}/{jobs}",
                   "--frames", str(args.frames),
                   "--scan", str(args.scan),
                   "--hold", str(args.hold),
                   "--state", args.state,
                   "--mask", str(args.mask),
                   "--close"]
            if args.keep_going:
                cmd.append("--keep-going")
            if args.species:
                cmd += ["--species", str(args.species)]
            if args.square:
                cmd.append("--square")
            p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                 text=True, encoding="utf-8", errors="replace",
                                 bufsize=1, env=env)
            procs.append(p)
            threading.Thread(target=pump, args=(p, f"w{i}"), daemon=True).start()

        any_hit = False
        while procs:
            for p in list(procs):
                if p.poll() is None:
                    continue
                if p.returncode == 0:
                    any_hit = True
                    if not args.keep_going:
                        print("\n[并行] 有一个 worker 命中了，收工")
                        return 0
                    print(f"[并行] 一个 worker 跑完了（命中过），剩 {len(procs) - 1} 个继续")
                else:
                    print(f"[并行] worker 结束（退出码 {p.returncode}），剩 {len(procs) - 1} 个")
                procs.remove(p)
            time.sleep(0.5)
        for line in hits:
            sys.stdout.write(line + "\n")
        sys.stdout.flush()
        if any_hit:
            print("[并行] 结束（出闪过，--keep-going 模式下全部跑完）")
            return 0
        print("[并行] 都没中，加大 --frames 再来")
        return 1
    finally:
        for q in procs:
            if q.poll() is None:
                try:
                    q.terminate()
                except Exception:               # noqa: BLE001
                    pass
        subprocess.run(["taskkill", "/F", "/IM", "mGBA.exe"], capture_output=True)


def _wild_attempt(client: Client, initial: int, tid: int, sid: int, state: str,
                  steps: int, hold: int, mask: int = 1, warm: float = 1.5):
    """野生/甜香专用：载入 → 等菜单静止 → 从静止那一刻起算 steps → 按键 → 读 PID。

    ★ 不能直接用 loadarmseed。载入存档后的头一秒，菜单/进场动画在快进 RNG
      （实测 13.5 步/帧，正常只有 1~2 步/帧），目标种子正好落在动画里，
      按键会被游戏吞掉 —— 表现是 pressed=1，但 PID 一直是上一场的残留值。
    ★ 所以先用 1.5 秒等画面静止，再以当时的种子为基准算目标。
    """
    client.cmd(f"load {state}")
    client.hold(0, 1)                      # ★ 清掉残留按键：loadState 不会自己松开 A，
    time.sleep(warm)                       #   否则载入后立刻用甜香进战斗，RNG 21 步/帧狂走
    st = client.state()
    cur_seed = int(st["seed"], 16)         # ★ 这里要的是种子，不是 advance
    cur = distance(initial, cur_seed)
    client.last_base = cur                 # 静止后的基准，算偏移用它
    client.arm(step(cur_seed, steps), hold)

    a0 = None
    t0 = time.time()
    limit = max(20.0, steps / 300.0 + 12.0)
    while time.time() - t0 < limit:
        s = client.state()
        if s["pressed"] == "1":
            a0 = distance(initial, int(s["seed"], 16))
            break
        if s.get("missed") == "1":
            return None, None, None
        time.sleep(0.03)
    if a0 is None:
        return None, None, None

    time.sleep(1.2)                        # 等战斗数据填好（早读会拿到上一场残留）
    t1 = time.time()
    while time.time() - t1 < 8:
        pid = client.pid().get(0x02023F8C)
        if pid:
            adv = _find_adv(initial, tid, sid, pid, max(0, cur - 200), cur + steps + 2500)
            if adv is not None:
                return pid, a0, adv
        time.sleep(0.15)
    return None, a0, None


def _seek_base(client: Client, initial: int, state: str, steps: int,
               name: str = "base.ss1", tries: int = 8) -> bool:
    """载入 → 精确走到 steps 步后的位置（不按键）→ 存成 name。

    目标帧可能正好被跳过（missed），那就挪 1 步重试。
    有了这个「前进基地」，之后每次尝试只要再等几百步，
    而不是每次都从存档点跑一万多步（实测 158 秒/次）。
    """
    for i in range(tries):
        n = max(0, steps + i)
        client.cmd(f"seek {state} {n}")
        t0 = time.time()
        limit = max(25.0, n / 250.0 + 15.0)
        hit = False
        while time.time() - t0 < limit:
            st = client.state()
            if st["pressed"] == "1":
                hit = True
                break
            if st.get("missed") == "1":
                break
            time.sleep(0.05)
        if hit:
            client.cmd(f"save {name}")
            return True
    return False


def _read_mem(client, addr: int, n: int) -> bytes:
    """读一小段内存（read 命令每次最多 256 字节）。"""
    out = bytearray()
    while len(out) < n:
        k = min(256, n - len(out))
        line = client.cmd(f"read {addr + len(out):08X} {k}")
        if not line.startswith("OK"):
            break
        try:
            out += bytes(int(x, 16) for x in line[3:].split())
        except ValueError:
            break
    return bytes(out)


def _saveblock1(client) -> int:
    """读 gSaveBlock1Ptr，返回 SaveBlock1 的运行时地址；读不到返回 0。"""
    raw = _read_mem(client, SAVEBLOCK1_PTR, 4)
    if len(raw) < 4:
        return 0
    addr = int.from_bytes(raw, "little")
    return addr if 0x02000000 <= addr < 0x02040000 else 0


def current_zone(client, terrain: str = "land"):
    """读当前所在地图，并从 ROM 表里取出这个地点的遇敌槽。

    SaveBlock1 + 0x04 是 WarpData.location：第 0 字节 mapGroup，第 1 字节 mapNum。
    返回 ((group, num), zone, table)；地图读不到时 zone 为 None。
    zone = (encounterRate, [(species, minLv, maxLv), ...])
    """
    ptr = _read_mem(client, SAVEBLOCK1_PTR, 4)
    if len(ptr) < 4:
        return None, None, None
    sb1 = int.from_bytes(ptr, "little")
    if not (0x02000000 <= sb1 < 0x02040000):
        return None, None, None
    head = _read_mem(client, sb1 + 4, 2)
    if len(head) < 2:
        return None, None, None
    group, num = head[0], head[1]
    try:
        table = wild_table.load(ROM)
    except (OSError, ValueError):
        return (group, num), None, None
    return (group, num), table.get(group, num, terrain), table


def wild_state(initial: int, adv: int, tid: int, sid: int,
               zone=None, terrain: str = "land") -> dict | None:
    """算出 adv 处「遇敌判定」会生成的宝可梦（物种、等级、PID、个体）。

    ★ 随机数顺序（已对 pokefirered 源码逐行核对）：
        ChooseWildMonIndex_Land → Random() % 100        ① 槽位 → 物种
        ChooseWildMonLevel      → Random() % (hi-lo+1)  ② 等级
        GenerateWildMon 参数    → Random() % 25         ③ 性格
        CreateMonWithNature     → 循环 Random32() 直到 PID % 25 == 性格
        CreateMon               → 2 次 Random() 出 6 个个体

      src/random.c 里 `Random()` 返回的是**高 16 位**（`return gRngValue >> 16`），
      所以每一步都取 `(种子 >> 16) % n`。

    ★ 以前漏掉了「等级」这一次随机数，性格和 PID 因此整体错位一格；
      而等级要知道物种的等级区间才算得出来 —— 所以「物种」和「PID」
      本来就是同一件事，必须先有 ROM 遇敌表（zone）才能算准。

    zone = (encounterRate, [(species, minLv, maxLv), ...])，来自 wild_table。
    """
    p = step(initial, adv)
    p = step(p, 1)
    slot_roll = (p >> 16) % 100                      # ① 槽位
    mons = zone[1] if zone else None
    idx = wild_table.slot_index(slot_roll, terrain) if mons else 0
    species = level = 0

    p = step(p, 1)                                   # ② 等级（没表也要消耗掉）
    if mons and idx < len(mons):
        species, lo, hi = mons[idx]
        level = lo + (p >> 16) % max(1, hi - lo + 1)

    p = step(p, 1)                                   # ③ 性格
    nature = (p >> 16) % 25

    pid = None
    for _ in range(300):
        lo_seed = step(p, 1)
        low = (lo_seed >> 16) & 0xFFFF
        hi_seed = step(lo_seed, 1)
        high = (hi_seed >> 16) & 0xFFFF
        p = hi_seed
        cand = (high << 16) | low
        if cand % 25 == nature:
            pid = cand
            break
    if pid is None:
        return None

    iv1_seed = step(p, 1)
    iv1 = (iv1_seed >> 16) & 0xFFFF
    iv2_seed = step(iv1_seed, 1)
    iv2 = (iv2_seed >> 16) & 0xFFFF
    ivs = [iv1 & 31, (iv1 >> 5) & 31, (iv1 >> 10) & 31,
           iv2 & 31, (iv2 >> 5) & 31, (iv2 >> 10) & 31]
    return {"pid": pid, "ivs": ivs, "nature": nature, "slot": slot_roll,
            "species": species, "level": level, "slot_index": idx,
            "shiny": shiny_of(pid, tid, sid)}


def list_wild(initial: int, tid: int, sid: int, adv0: int,
              limit: int, max_steps: int, skip_pids: set | None = None,
              zone=None, want_species: int = 0,
              terrain: str = "land") -> list:
    """按野生算法列闪光点。adv 是判定起点，和 PokeFinder 同口径。

    ★ 同一个 PID 会在**多个**判定起点被掷出来（实测 8515 和 8527 出同一只），
      所以「继续」不能只靠 advance，还要把已经拿到手的 PID 传进 skip_pids。
    """
    hits = []
    skip_pids = skip_pids or set()
    seen_pid = set(skip_pids)   # 同一个 PID 可能在多个判定起点都被掷出来，只留第一个
    print(f"  {'判定advance':<12s}{'PID':<10s}  "
          f"个体(HP/攻/防/特攻/特防/速)   性格   闪光   槽  物种")
    def each(n, start):
        """这一块里会出闪的 (adv, sp)。

        过滤（物种 / 重复 PID）在这里做完，骨架只管累计。
        ★ 重复 PID 的去重必须跨块生效，所以 seen_pid 在外层闭包里。
        """
        out = []
        for adv in range(adv0 + 1 + start, adv0 + 1 + start + n):
            sp = wild_state(initial, adv, tid, sid, zone, terrain)
            if not sp or not sp["shiny"]:
                continue
            if want_species and sp.get("species") != want_species:
                continue                  # 填了物种编号就只留这一只
            if sp["pid"] in seen_pid:
                continue
            seen_pid.add(sp["pid"])
            out.append((adv, sp))
        return out

    def on_row(item):
        adv, sp = item
        hits.append((adv, sp))
        _emit_point(_row_of(adv, sp))      # 边扫边入表
        iv = sp["ivs"]
        who = (f"{sp['species']:03d} {species_name(sp['species'])}"
               f" Lv{sp['level']}" if sp.get("species") else "—")
        print(f"  {adv:<12d}{sp['pid']:08X}    "
              f"{iv[0]:2d}/{iv[1]:2d}/{iv[2]:2d}/{iv[3]:2d}/{iv[4]:2d}/{iv[5]:2d}   "
              f"{NATURES[sp['nature']]:<5s}  {SHINY[sp['shiny']]}   "
              f"{sp.get('slot', 0):2d}  {who}")

    def on_progress(done, total):
        _progress(done / total, f"扫描闪光点 已看 {done} / {total} 步")

    scan_chunks(max_steps, each, on_row=on_row, on_progress=on_progress,
                limit=limit)

    _progress(1.0)
    return hits


def _port_open(port: int) -> bool:
    """端口上有没有 lua 服务在听。

    ★ 不能拿 Client() 来试探：它连不上时抛的是 SystemExit（不是 OSError），
      以前这里 `except OSError` 接不住，于是「没有模拟器在跑」时整个进程直接退出，
      「宝可梦」页签永远是空的。这里只做一次裸连接，快且不会抛。
    """
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.35):
            return True
    except OSError:
        return False


def _open_reader():
    """连已经开着的窗口（手动窗口 PORT+100 优先，其次刷闪窗口），都没有就临时开一个。

    返回 (client, own)；own 不为 None 时表示模拟器是我们自己开的，用完要关。
    """
    for port in (PORT + 100, PORT):
        if not _port_open(port):
            continue
        try:
            return Client(port=port, timeout=5.0), None
        except (OSError, SystemExit):
            continue
    proc = launch()
    return Client(), proc


def _pokes_live(args) -> dict | None:
    """--live：连模拟器读实时内存（看「刚抓到、还没存档」的状态才用得上）。"""
    client = None
    own = None
    for port in (PORT + 100, PORT):
        if not _port_open(port):
            continue
        try:
            client = Client(port=port, timeout=5.0)
            break
        except (OSError, SystemExit):
            client = None
    if client is None:
        own = launch()
        client = Client()
    try:
        st = client.state()
        tid, sid = int(st["tid"]), int(st["sid"])
        snap = {"tid": tid, "sid": sid,
                "party": pokes.read_party(client, tid, sid), "pc": None}
        if not args.party_only:
            snap["pc"] = pokes.read_pc(client, tid, sid,
                                       None if args.box is None else args.box)
        return snap
    finally:
        client.close()
        if own is not None:
            # 自己临时开的阅读器读完就关，别在桌面上越点越多
            _close_proc(own)


def cmd_pokes(args) -> int:
    """读队伍 / PC 里的宝可梦。

    ★ 默认直接解析游戏目录里的 .sav —— 纯 CPU，不启动模拟器。
      队伍和 PC 本来就存在存档里，没必要为了看一眼去开 mGBA。
      只有 --live 才连模拟器读实时内存（看还没落盘的变化时用）。
    """
    if getattr(args, "live", False):
        snap = _pokes_live(args)
        if snap is None:
            return 1
        print("  [i] --live：读的是模拟器实时内存")
    else:
        try:
            snap = savefile.read_save(SAV, box=args.box,
                                      party_only=args.party_only)
        except (OSError, ValueError) as e:
            print(f"  [x] 读 {SAV.name} 失败：{e}")
            return 1
        if not ui_mode():
            print(f"  [i] 直接读 {SAV.name}（save counter {snap['counter']}），未启动模拟器")

    tid, sid = int(snap["tid"]), int(snap["sid"])
    party, pc = snap["party"], snap["pc"]

    def row(p):
        # 培育模式要用的三个字段：性别不存盘（PID 低字节 × 种族阈值算出来）、
        # 蛋群在 ROM 种族表里、基础形态是进化链回溯的结果。
        sp = p["species"]
        baby = breeding.baby_species(sp)
        # BoxPokemon 不存等级和当前 HP：用经验反推等级、再按种族值/个体/努力算最大 HP。
        # 这样 PC 卡能和队伍卡用同一个 "Lv.. · HP/HPmax" 格式。
        if p["level"]:
            level, hp, maxhp = p["level"], p["hp"], p["maxhp"]
        else:
            level = breeding.level_from_exp(ROM, sp, p.get("exp", 0))
            maxhp = breeding.max_hp(ROM, sp, level, p["ivs"][0],
                                    p.get("hp_ev", 0))
            hp = maxhp                        # PC 不存当前 HP，按满血显示
        return {
            "slot": p["slot"],
            "species": sp,
            "name": species_name(sp),
            "level": level,
            "hp": hp,
            "maxhp": maxhp,
            "pid": f"{p['pid']:08X}",
            "nature": NATURES[p["nature"]],
            "ivs": p["ivs"],
            "shiny": p["shiny"],
            "gender": breeding.gender(ROM, sp, p["pid"]),
            "egg_groups": breeding.species_info(ROM, sp).get("egg_groups", []),
            "baby": baby,
            "baby_name": species_name(baby),
            "item": items.item_name(p.get("item", 0)),
            "item_icon": items.item_icon(p.get("item", 0)),
            "virus": items.pokerus_label(p.get("pokerus", 0)),
            "has_virus": bool(p.get("pokerus", 0)),
        }

    payload = {
        "tid": tid, "sid": sid,
        "party": [row(p) for p in party],
        "pc": None if pc is None else {
            "current": pc["current"],
            "boxes": [{"index": b["index"],
                       "mons": [row(m) for m in b["mons"]]}
                      for b in pc["boxes"]],
        },
    }
    _emit_pokes(payload)

    if not ui_mode():
        print(f"  TID/SID {tid}/{sid}")
        print(f"  队伍 {len(party)} 只：")
        for p in party:
            iv = p["ivs"]
            print(f"    [{p['slot']}] {p['species']:03d} {species_name(p['species']):<8}"
                  f"Lv{p['level']:<3} {p['hp']:>3}/{p['maxhp']:<3} "
                  f"{p['pid']:08X} {NATURES[p['nature']]:<5} "
                  f"{iv[0]:2d}/{iv[1]:2d}/{iv[2]:2d}/{iv[3]:2d}/{iv[4]:2d}/{iv[5]:2d} "
                  f"{SHINY[p['shiny']]}")
        if pc:
            total = sum(len(b["mons"]) for b in pc["boxes"])
            shiny = sum(1 for b in pc["boxes"] for m in b["mons"] if m["shiny"])
            print(f"  PC 共 {total} 只（闪光 {shiny}），当前盒 {pc['current'] + 1}")
            for b in pc["boxes"]:
                if not b["mons"]:
                    continue
                names = "、".join(f"{m['species']:03d}{species_name(m['species'])}"
                                  + ("★" if m["shiny"] else "")
                                  for m in b["mons"])
                print(f"    盒{b['index'] + 1:>2}（{len(b['mons'])}）: {names}")
    return 0


# ── 培育屋（四岛）──────────────────────────────────────────
# 偏移全部来自 pokefirered：include/global.h 里 struct SaveBlock1 的
# /*0x2F80*/ struct DayCare daycare;  DaycareMon = 80B BoxPokemon + 56B mail + u32 steps
DAYCARE_OFF = 0x2F80
DAYCARE_MON = 140
DAYCARE_STEPS_AT = 136
DAYCARE_EGG_PID_AT = 280          # u16 offspringPersonality = 蛋的低 16 位 PID
DAYCARE_HATCH_AT = 282            # u8 stepCounter（孵蛋用，和产蛋无关）


def cmd_daycare(args) -> int:
    """打印培育屋状态：两只父母、步数计数、有没有待领的蛋。

    产蛋判定（pokefirered src/daycare.c）：
        if (!offspringPersonality && 两只都在 && (mons[1].steps & 0xFF) == 0xFF)
            if (相性 > Random() * 100 / 0xFFFF)
                offspringPersonality = Random() % 0xFFFE + 1;

    ★ 所以「第二只父母步数低字节 = FE」那一刻存即时存档，下一步就是能控的生成帧。
      mons[1] 指的是**后放进去的那一只**，不是队伍顺序里的第二只。
    """
    client, own = _open_reader()
    try:
        st = client.state()
        tid, sid = int(st["tid"]), int(st["sid"])
        base = _saveblock1(client)
        if not base:
            print("  [x] 读不到 SaveBlock1 指针")
            return 1
        blk = _read_mem(client, base + DAYCARE_OFF, 0x11C)
        if len(blk) < 0x11C:
            print(f"  [x] 只读到 {len(blk)} 字节，模拟器可能卡住了")
            return 1

        print(f"  培育屋（四岛）  SaveBlock1 {base:08X} + {DAYCARE_OFF:04X}")
        names = ("第一只（先放的）", "第二只（后放的）")
        for i in range(2):
            raw = blk[i * DAYCARE_MON: i * DAYCARE_MON + 80]
            mon = pokes.parse_pokemon(raw, tid, sid, party=False)
            steps = int.from_bytes(
                blk[i * DAYCARE_MON + DAYCARE_STEPS_AT:
                    i * DAYCARE_MON + DAYCARE_STEPS_AT + 4], "little")
            if not mon:
                print(f"  {names[i]}  —（空）")
                continue
            iv = "/".join(f"{v:02d}" for v in mon["ivs"])
            print(f"  {names[i]}  #{mon['species']:03d} {species_name(mon['species'])}"
                  f"  PID {mon['pid']:08X}  个体 {iv}  步数 {steps} (0x{steps & 0xFF:02X})")

        low = blk[DAYCARE_MON + DAYCARE_STEPS_AT]        # mons[1].steps 低字节
        egg = int.from_bytes(blk[DAYCARE_EGG_PID_AT:DAYCARE_EGG_PID_AT + 2], "little")
        print()
        print(f"  产蛋判定用  第二只步数低字节 0x{low:02X}（{low}）"
              + ("  ← 就是现在，下一步会判一次" if low == 0xFF else
                 f"  还差 {0xFF - low} 步到 FF"))
        print(f"  孵蛋计步器  0x{blk[DAYCARE_HATCH_AT]:02X}（这个只是孵蛋进度，和产蛋无关）")
        if egg:
            print(f"  待领的蛋    有，低 16 位 PID = 0x{egg:04X}"
                  "（老爷爷手里已经有蛋，先领掉再重新放父母）")
        else:
            print("  待领的蛋    没有")
        if low == 0xFE:
            print()
            print("  ★ 正好停在 FE：现在存即时存档，下一步就是可控制的「生成帧」。")
    finally:
        client.close()
        if own is not None:
            _close_proc(own)
    return 0


# ── 培育屋：自动开机 / 走步数 / 存基准 ──────────────────────
BTN = {"A": 1, "B": 2, "RIGHT": 16, "LEFT": 32, "UP": 64, "DOWN": 128}
# ★ 全流程只认游戏目录里那一份 .ss1 原文件（中文名，直接用）。
#   要「重放到固定帧」时就地更新它，不造任何副本或别名。
SS1 = SS.name


def _party_count(client) -> int:
    """队伍里有几只（在标题画面时是 0），用来判断「进游戏了没有」。"""
    sb1 = _saveblock1(client)
    if not sb1:
        return 0
    raw = _read_mem(client, sb1 + 0x34, 1)
    return raw[0] if raw else 0


def _egg_low(client, sb1: int) -> int:
    """第二只父母的步数低字节（产蛋判定看它）。"""
    raw = _read_mem(client, sb1 + DAYCARE_OFF + DAYCARE_MON + DAYCARE_STEPS_AT, 1)
    return raw[0] if raw else 0


def _save_ss1(client) -> bool:
    """把当前这一帧就地写回唯一的 .ss1 原文件（lua 用 O_TRUNC 覆盖，硬链接不破）。

    这是全流程唯一的写盘点，取代以前的「存到 shots/ 再 move 成各种副本」：
      · 走步数时每步留的退路
      · 出蛋后、人在屋里的状态
      · 最后停在「请好好照顾它」的可开刷领取帧
    都覆盖到同一个文件上。列点结束时 .ss1 原文件 本身就是可以开刷的那一帧，
    下次「获取」直接 load 它即可。
    """
    f = SS                               # 就是游戏目录里那份原文件
    before = f.stat().st_mtime_ns if f.is_file() else 0
    reply = client.cmd(f"savestate {SS1}")
    if not reply.startswith("OK"):
        print(f"  [x] 写 {SS1} 失败：{reply}")
        return False
    for _ in range(25):
        if f.is_file() and f.stat().st_size > 0 and f.stat().st_mtime_ns != before:
            return True
        time.sleep(0.08)
    print(f"  [x] 写 {SS1} 后文件没更新")
    return False


def _mash_into_game(client, limit: int = 240) -> bool:
    """狂按 A 过标题 / 继续，进到游戏里（队伍数量 > 0）。"""
    for i in range(limit):
        client.cmd(f"hold {BTN['A']} 3")
        time.sleep(0.05)
        if i % 5 == 0 and _party_count(client) > 0:
            time.sleep(0.6)                 # 等进场动画放完
            return True
    return _party_count(client) > 0


def _pos(client, sb1: int) -> tuple[int, int]:
    raw = _read_mem(client, sb1, 4)
    x = int.from_bytes(raw[0:2], "little", signed=True)
    y = int.from_bytes(raw[2:4], "little", signed=True)
    return x, y


def _walk_to_fe(client, low: int, target: int = 0xFE) -> int:
    """在培育屋屋里左右折返走，把第二只父母的步数低字节走到 target（默认 FE）。

    ★ 两个坑：
      · SaveBlock1 的地址会随地图切换而变（出门一次 02025494 → 020254D4），
        所以每走一步都要重新读指针，不能缓存。
      · 往下走就是门口，会直接出门，所以只用左右。

    步数只增不减：粗走一次 3 格左右，剩 24 步以内收手，最后一格一格走，
    每步之前存退路，走成两格就回退重来。
    """
    LEFT, RIGHT = BTN["LEFT"], BTN["RIGHT"]
    d = LEFT
    frames = 48
    _save_ss1(client)                            # 退路 = 就地更新 .ss1 原文件

    def read():
        return _egg_low(client, _saveblock1(client))

    def remaining(v):
        return (target - v) & 0xFF

    # ── 粗走 ──
    for _ in range(300):
        if remaining(low) <= 24:
            break
        before = low
        client.cmd(f"hold {d} {frames}")
        time.sleep(0.12 + frames / 1200.0)
        low = read()
        delta = (low - before) & 0xFF
        if delta == 0:
            d = RIGHT if d == LEFT else LEFT   # 撞墙，换边
        elif delta >= remaining(before):
            client.cmd(f"load {SS1}")   # 冲过头，回退
            time.sleep(0.4)
            low = read()
            frames = max(16, frames - 8)
            d = RIGHT if d == LEFT else LEFT
    print(f"    粗走完成，低字节 0x{low:02X}（还差 {remaining(low)}）")

    # ── 细走：一格一格 ──
    frames = 16
    for _ in range(80):
        if low == target:
            break
        _save_ss1(client)
        sb1 = _saveblock1(client)
        before_pos, before = _pos(client, sb1), low
        client.cmd(f"hold {d} {frames}")
        time.sleep(0.08 + frames / 1000.0)
        after_pos = _pos(client, _saveblock1(client))
        low = read()
        delta = (low - before) & 0xFF
        if delta == 0:
            if after_pos == before_pos:
                d = RIGHT if d == LEFT else LEFT
        elif delta > 1:
            client.cmd(f"load {SS1}")
            time.sleep(0.35)
            low = read()
            d = RIGHT if d == LEFT else LEFT
            frames = max(10, frames - 2)
    return low


EGG_STATE = paths.var("eggstate.json")
EGG_IVS = paths.var("eggivs.json")


def _egg_read(client, sb1: int | None = None) -> dict:
    """读培育屋一行：两只父母个体 / 步数 / 蛋的低 16 位 PID。"""
    sb1 = sb1 or _saveblock1(client)
    blk = _read_mem(client, sb1 + DAYCARE_OFF, 0x11C)
    if len(blk) < 0x11C:
        return {}
    tid = sid = 0
    try:
        st = client.state()
        tid, sid = int(st["tid"]), int(st["sid"])
    except (ValueError, KeyError):
        pass
    parents = []
    sp_ids = []
    for i in range(2):
        m = pokes.parse_pokemon(blk[i * DAYCARE_MON:i * DAYCARE_MON + 80], tid, sid, party=False)
        parents.append(list(m["ivs"]) if m else [0] * 6)
        sp_ids.append(int(m["species"]) if m else 0)
    return {
        "parents": parents,
        # 物种必须解密后读；直接读 0x20 是密文，会算出一堆乱码编号
        "species": sp_ids,
        "steps": [int.from_bytes(blk[i * DAYCARE_MON + DAYCARE_STEPS_AT:
                                     i * DAYCARE_MON + DAYCARE_STEPS_AT + 4], "little")
                  for i in range(2)],
        "low": int.from_bytes(blk[DAYCARE_EGG_PID_AT:DAYCARE_EGG_PID_AT + 2], "little"),
        "tid": tid, "sid": sid,
    }


def _anchor_stamp() -> str:
    """唯一即时存档 .ss1 原文件 的指纹；被谁重写过，靠它一眼看出来。"""
    f = SS
    if not f.is_file():
        return ""
    st = f.stat()
    return f"{st.st_size}:{st.st_mtime_ns}"


def _check_anchor(d: dict) -> bool:
    """列表/打点前确认：算点用的种子，和当前这份 .ss1 原文件 是同一份。

    用户随时可能手动 Shift+F1 覆盖 .ss1 原文件；那样原来的领取帧就没了，
    旧表格里的 advance 全部作废。这里做成硬校验，不静默打出非闪。
    """
    stamp = _anchor_stamp()
    if not stamp:
        print(f"  [x] 没有 {SS1}，先点一次「列闪光点」")
        return False
    if d.get("anchor") and d["anchor"] != stamp:
        print(f"  [x] {SS1} 被改过（和列点时不是同一帧）。")
        print("      重新点一次「列闪光点」即可，别用旧表格里的 advance。")
        return False
    return True


def _save_egg_state(d: dict) -> None:
    try:
        EGG_STATE.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass


def _load_egg_state() -> dict:
    try:
        return json.loads(EGG_STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _load_egg_ivs() -> dict:
    try:
        return json.loads(EGG_IVS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_egg_ivs(cache: dict) -> None:
    try:
        EGG_IVS.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass


def _egg_make(client, args) -> int:
    """从 .ss1 原文件（步数 FE）走一格，掷相性骰；出蛋就把这一帧写回 .ss1 原文件。"""
    for i in range(30):
        print(f"  [{i+1:>2}] 重载 {args.state}", end="", flush=True)
        client.cmd(f"load {args.state}")
        time.sleep(0.55)
        # 交替方向，避免每次都撞同一面墙；也顺手换掉 RNG 相位
        d = BTN["LEFT"] if i % 2 == 0 else BTN["RIGHT"]
        client.cmd(f"hold {d} 24")
        time.sleep(0.45)
        info = _egg_read(client)
        if not info:
            print("  读不到培育屋")
            continue
        print(f"  步数 0x{info['steps'][1] & 0xFF:02X}  蛋低半 {info['low']:04X}"
              + ("  ← 出蛋了" if info["low"] else ""))
        if info["low"]:
            if not _save_ss1(client):
                print(f"  [x] 写 {SS1} 失败")
                return 1
            # 后代物种：同种父母就是该物种；不同种时先取「后放进去的那只」
            # 的编号作近似（母方通常就是未进化形态），别再写死成鬼斯。
            baby = info["species"][1] or info["species"][0] or 92
            _save_egg_state({"low": info["low"], "parents": info["parents"],
                             "tid": info["tid"], "sid": info["sid"],
                             "species": baby})
            print(f"  已把出蛋帧写回 {SS1}，蛋的低 16 位 PID = 0x{info['low']:04X}")
            return 0
    print("  [x] 30 次都没出蛋（相性是不是 0？问一句老爷爷）")
    return 1


def _egg_pick(client, args, reload_held: bool = True) -> int:
    """从 .ss1 原文件（蛋已生成、人在屋内）出门，逐句按 A，停在「请好好照顾它」之前。

    ★ 每按一次 A 之前都把当前帧就地写回 .ss1 原文件；队伍一多，说明上一次 A
      就是领取帧，此时 .ss1 原文件 里存的正好就是那一帧 —— 不再另造锚点文件。

    屋内：门口在左下角，必须先走到 x<=4 再往下才能出门（实测从 x=9 往下是墙）。
    屋外：出门落在 (12,14)，老爷爷就在右边 (16,14) 附近，往右走到 x=15 面朝右即可。

    脚本顺序（FourIsland/scripts.inc 的 DaycareReceivedEgg）：
        A 交谈 → A 选「是」 → A 关「收到了蛋」 → A 关「请好好照顾它」
      最后那个 A 之后才 special GiveEggFromDaycare（队伍 +1）。
      ⇒ 队伍数量变多之前那一次 A 之前的存档，就是可控制的领取帧。
    """
    if reload_held:
        print(f"  重载 {SS1}")
        client.cmd(f"load {SS1}")
        time.sleep(0.7)
    # ★ 别用 _party_count（SaveBlock1 的队伍数只有存档才更新），
    #   实时队伍在 0x020241E4，读它才知道蛋有没有到手。
    base_party = len(pokes.read_party(client, 38600, 2928))

    # 屋内：先挪到门口那一列
    for _ in range(14):
        x, _ = _pos(client, _saveblock1(client))
        if x <= 4:
            break
        client.cmd(f"hold {BTN['LEFT']} 20")
        time.sleep(0.24)
    print(f"  屋里 pos={_pos(client, _saveblock1(client))}")

    client.cmd(f"hold {BTN['DOWN']} 96")
    time.sleep(0.9)
    print(f"  出门 pos={_pos(client, _saveblock1(client))}")

    # 屋外：往右贴到老爷爷
    for _ in range(10):
        x, _ = _pos(client, _saveblock1(client))
        if x >= 15:
            break
        client.cmd(f"hold {BTN['RIGHT']} 20")
        time.sleep(0.24)
    client.cmd(f"hold {BTN['RIGHT']} 4")            # 面朝右
    time.sleep(0.15)
    print(f"  老爷爷旁 pos={_pos(client, _saveblock1(client))}")

    found = False
    for j in range(10):
        _save_ss1(client)
        client.cmd(f"hold {BTN['A']} 3")
        time.sleep(0.60)
        n = len(pokes.read_party(client, 38600, 2928))
        print(f"    A{j+1:>2}: 队伍 {base_party} → {n}")
        if n > base_party:
            found = True
            break
    if not found:
        print("  [x] 没找到老爷爷：当前即时存档里角色不在培育屋门口。")
        print(f"      请在游戏里走到老爷爷面前、对话到「请好好照顾它」之前，")
        print(f"      按 Shift+F1 覆盖 {SS1}，再点「列闪光点」——")
        print("      那样工具会直接用这一帧算，不再走动角色。")
        return 1

    # .ss1 原文件 里已经是「按 A 领蛋之前」那一帧，回退到它即可，不必再写一次
    client.cmd(f"load {SS1}")
    time.sleep(0.6)
    st = client.state()
    d = _load_egg_state()
    d["pickup_seed"] = st["seed"]
    _save_egg_state(d)
    print(f"  已把领取帧写回 {SS1}，基准种子 {st['seed']}")
    return 0


def _egg_wait_press(client, limit: float = 30.0) -> bool:
    t0 = time.time()
    while time.time() - t0 < limit:
        st = client.state()
        if st.get("pressed") == "1":
            return True
        if st.get("missed") == "1":
            return False
        time.sleep(0.05)
    return False


def _egg_last_mon(client, d: dict) -> dict | None:
    """读队伍最后一只（刚领到的蛋）。"""
    party = pokes.read_party(client, d.get("tid", 38600), d.get("sid", 2928))
    return party[-1] if party else None


def _egg_is_pickup_frame(client) -> bool:
    """实测：当前 .ss1 原文件 是不是「按一下 A 就能把蛋领到手」的那一帧。

    判定信号直接读培育屋的 offspringPersonality：领蛋后游戏会把它清零。
    用户把角色停在「请好好照顾它」之前存一次即时存档，就能走这条捷径 ——
    列点时角色一步不动、不加载别的存档、不生成任何中间文件。
    """
    client.cmd(f"load {SS1}")
    time.sleep(0.6)

    def egg_low():
        sb1 = _saveblock1(client)
        raw = _read_mem(client, sb1 + DAYCARE_OFF + DAYCARE_EGG_PID_AT, 2)
        return int.from_bytes(raw, "little") if len(raw) >= 2 else 0

    if not egg_low():                      # 还没出蛋，谈不上领取帧
        return False
    client.cmd(f"hold {BTN['A']} 3")
    time.sleep(0.7)
    return egg_low() == 0                  # 蛋被领走了 → 这一帧就是领取帧


def _egg_cal(client, args) -> int:
    """标定：按 A 之后隔多少次 Random() 才生成高 16 位 PID。

    loadarmseed 的回包带 seed0（载入那一刻的精确 32 位种子）。按完 A 后读队伍
    最后一只蛋的 PID，反查高半是 seed0 之后第几次 Random()，差值就是 delay。
    """
    import eggcalc
    d = _load_egg_state()
    steps = max(1, int(args.adv or 20))
    reply = client.cmd(f"loadarmseed {SS1} {steps} 3 {BTN['A']}")
    print(" ", reply)
    m = re.search(r"seed0=([0-9A-Fa-f]{8})", reply)
    if not m:
        print("  [x] loadarmseed 没回 seed0")
        return 1
    seed0 = int(m.group(1), 16)
    if not _egg_wait_press(client):
        print("  [x] 没等到按键命中")
        return 1
    time.sleep(0.8)
    mon = _egg_last_mon(client, d)
    if not mon:
        print("  [x] 队伍里没读到蛋")
        return 1
    high = (mon["pid"] >> 16) & 0xFFFF
    print(f"  蛋 PID {mon['pid']:08X}  高半 {high:04X}  低半 {mon['pid'] & 0xFFFF:04X}"
          f"  个体 {mon['ivs']}")
    delay = None
    for adv in range(max(0, steps - 20), steps + 120):
        if eggcalc.rand_at(seed0, adv) == high:
            delay = adv - steps
            break
    if delay is None:
        print("  [x] 反查不到 delay（按键与 PID 生成之间的随机次数不稳定）")
        return 1
    st = client.state()
    d["low"] = mon["pid"] & 0xFFFF         # 以实测蛋为准，别用上一枚的旧值
    d["tid"], d["sid"] = int(st["tid"]), int(st["sid"])
    d["species"] = int(mon.get("species", d.get("species", 92)))
    d.setdefault("parents", [[0] * 6, [0] * 6])
    d.update({"pickup_seed": f"{seed0:08X}", "delay": delay,
              "cal_pid": f"{mon['pid']:08X}", "anchor": _anchor_stamp()})
    _save_egg_state(d)
    print(f"  ★ delay = {delay}（按 A 之后再走 {delay} 次 Random() 生成高半）")
    return 0


def _egg_list(args) -> int:
    """列闪光点：只扫领取帧，用闪光条件挑出能凑成闪的 high。"""
    import eggcalc
    d = _load_egg_state()
    if not d.get("pickup_seed") or "delay" not in d:
        print("  [x] 还没标定，先点一次「列闪光点」")
        return 1
    if not _check_anchor(d):
        return 1
    seed0 = int(d["pickup_seed"], 16)
    delay = int(d["delay"])
    low = int(d["low"])
    tid, sid = int(d["tid"]), int(d["sid"])
    frames = int(args.frames or 200000)
    rows = eggcalc.find_shiny(seed0, low, tid, sid, frames + delay,
                              d.get("parents"), NATURES)
    out = []
    for r in rows:
        press_adv = r["adv"] - delay
        if press_adv < 0:
            continue
        out.append({
            # 个体只能实测：eggprobe 打过的点从这里取真实值，没打过的留空
            "adv": press_adv, "pid": r["pid"],
            "ivs": _load_egg_ivs().get(str(press_adv), {}).get("ivs", []),
            "nature": r["nature"],
            "shiny": shiny_of(int(r["pid"], 16), tid, sid),
            "species": d.get("species", 92),
            "species_name": species_name(d.get("species", 92)),
        })
    print(f"  蛋低半 0x{low:04X}  TID/SID {tid}/{sid}  基准种子 {seed0:08X}"
          f"  delay {delay}  搜索 {frames} 步")
    done = sum(1 for r in out if r["ivs"])
    print(f"  [i] 个体值需实测（eggprobe --points ...）；已实测 {done}/{len(out)} 个。"
          "PID / 性格 / 闪光是算出来的，个体是读出来的")
    print(f"  共 {len(out)} 个闪光点：")
    print("  advance    PID        性格   闪   个体")
    for r in out[:20]:
        print(f"  {r['adv']:>8}  {r['pid']}  {r['nature']:<5} "
              f" {SHINY[r['shiny']]}  "
              + "/".join(f"{v:02d}" for v in r["ivs"]))
    if ui_mode():
        _emit_points(out)
    return 0


def _egg_get(client, args) -> int:
    """按指定 advance 领取，读队伍最后一只蛋核对 PID。"""
    import eggcalc
    d = _load_egg_state()
    if not _check_anchor(d):
        return 1
    adv = int(args.adv or 0)
    reply = client.cmd(f"loadarmseed {SS1} {adv} 3 {BTN['A']}")
    print(" ", reply)
    m = re.search(r"seed0=([0-9A-Fa-f]{8})", reply)
    if not m:
        return 1
    seed0 = int(m.group(1), 16)
    if not _egg_wait_press(client):
        print("  [x] 没等到按键命中")
        return 1
    time.sleep(1.0)
    mon = _egg_last_mon(client, d)
    if not mon:
        print("  [x] 没读到蛋")
        return 1
    pid = mon["pid"]
    kind = shiny_of(pid, int(d["tid"]), int(d["sid"]))
    print(f"  蛋 PID {pid:08X}  性格 {NATURES[pid % 25]}  "
          f"个体 {'/'.join(f'{v:02d}' for v in mon['ivs'])}  "
          f"{SHINY[kind] + ' 闪' if kind else '非闪'}")
    if ui_mode():
        _emit_got(adv, {"pid": pid, "ivs": mon["ivs"], "nature": pid % 25,
                        "shiny": kind, "species": d.get("species", 92)})
    return 0


def _egg_probe(client, args) -> int:
    """实测个体值：把指定的领取帧逐个打一遍，从队伍里读出真实 6 项个体。

    ★ 为什么不能纯算：pokefirered 的 InheritIVs 是「先连掷 3 次选 stat，再连掷 3 次选
      parent」，而且高半 → CreateMon → 遗传之间夹着不固定次数的额外 Random()（同一批
      的两个点用同一套偏移都对不上）。所以只认实测，不认预测。
      实测结果按 advance 缓存到 eggivs.json，egglist 下次直接填进表格。
    """
    d = _load_egg_state()
    if not _check_anchor(d):
        return 1
    pts = [int(x) for x in str(getattr(args, "points", "") or "").replace(",", " ").split() if x.strip().isdigit()]
    if not pts:
        print("  [x] 没给 advance。用法：eggprobe --points 181,3274,3491")
        return 1
    cache = _load_egg_ivs()
    for i, adv in enumerate(pts, 1):
        reply = client.cmd(f"loadarmseed {SS1} {adv} 3 {BTN['A']}")
        if not reply.startswith("OK"):
            print(f"  [{i}/{len(pts)}] adv {adv}: {reply}")
            continue
        # 大 advance 要等 RNG 自然走过去，超时按步数放宽
        if not _egg_wait_press(client, limit=max(60.0, adv / 250.0 + 40.0)):
            print(f"  [{i}/{len(pts)}] adv {adv}: 没等到按键命中，跳过")
            continue
        time.sleep(0.8)
        mon = _egg_last_mon(client, d)
        if not mon:
            print(f"  [{i}/{len(pts)}] adv {adv}: 没读到蛋")
            continue
        cache[str(adv)] = {
            "ivs": mon["ivs"],
            "pid": f"{mon['pid']:08X}",
            "nature": NATURES[mon["pid"] % 25],
        }
        _save_egg_ivs(cache)
        print(f"  [{i}/{len(pts)}] adv {adv}: PID {mon['pid']:08X}  "
              + "/".join(f"{v:02d}" for v in mon["ivs"]))
        _progress(i / len(pts), f"实测个体 {i}/{len(pts)} · advance {adv}")
    return _egg_list(args)


def _egg_plan(client, args) -> int:
    """面板「列闪光点」：全程只用 .ss1 原文件 一份，就地更新，不造任何副本。

    起点永远是用户当前那份 .ss1 原文件（而不是某个历史快照）：
      · 若它已经是上次列点写下的领取帧 → 直接重新标定 + 重扫，不重新出蛋；
      · 否则从当前状态走到 FE → 出蛋 → 走到老爷爷 → 把「请好好照顾它」
        这一帧写回 .ss1 原文件 → 标定 → 扫点。
    结束时 .ss1 原文件 本身就是可以开刷的那一帧，「获取」直接 load 它。
    """
    args.state = SS1
    if _egg_is_pickup_frame(client):
        print(f"  {SS1} 已停在领取帧 → 直接标定并扫点（角色不动、不跳画面）")
    else:
        print(f"  {SS1} 不是领取帧，从当前状态走完整流程")
        print(f"  以当前 {SS1} 为起点")
        print(" ", client.cmd(f"load {SS1}"))
        time.sleep(0.6)
        for _ in range(3):                    # 关掉可能开着的对话 / 菜单
            client.cmd(f"hold {BTN['B']} 4")
            time.sleep(0.12)
        sb1 = _saveblock1(client)
        if not sb1:
            print("  [x] 读不到 SaveBlock1")
            return 1
        low = _egg_low(client, sb1)
        print(f"  第二只步数低字节 0x{low:02X}")
        if low != 0xFE:
            low = _walk_to_fe(client, low)
            if low != 0xFE:
                print(f"  [x] 没停在 FE（当前 0x{low:02X}）。")
                print("      请在培育屋屋里走到 FE 再存一次即时存档，或先跑 eggwalk。")
                return 1
            if not _save_ss1(client):
                return 1
            print(f"  已把 FE 帧写回 {SS1}")
        # 重新出蛋 = 低 16 位变了，上一批实测的个体全部作废
        try:
            EGG_IVS.unlink()
        except OSError:
            pass
        _progress(0.15, "准备：生成蛋")
        if _egg_make(client, args) != 0:
            return 1
        _progress(0.40, "准备：走到老爷爷、停在领取帧")
        if _egg_pick(client, args, reload_held=False) != 0:
            return 1

    _progress(0.70, "准备：标定按键延迟")
    if _egg_cal(client, args) != 0:
        return 1
    _progress(0.85, "扫描领取帧")
    r = _egg_list(args)
    _progress(1.0, "完成")
    return r


def cmd_egg(args) -> int:
    """培育屋：boot / walk / status / make / pick / cal / list / get / plan。"""
    mode = args.action
    if mode == "egglist":                     # 纯 CPU，别为了列个点开模拟器
        return _egg_list(args)
    if not SS.is_file():
        print(f"  [x] 没有 {SS1}，先在游戏里存一次即时存档")
        return 1
    proc = None
    client = None

    # 所有动作都以同一份 .ss1 原文件 开局。列点时用当前状态，打点时它就是列点
    # 写下的领取帧 —— 不再按动作切换不同的 .ss1 副本，也不会跳回旧状态。

    # 优先复用已经开着的工具窗口（PORT），别碰手动玩的窗口（PORT+100）
    if _port_open(PORT):
        try:
            client = Client(port=PORT, timeout=3.0)
            print(f"  复用已开着的窗口（端口 {PORT}）")
        except (OSError, SystemExit):
            client = None
    if client is None:
        if mode == "eggboot":
            print("  没有开着的窗口，正常开机（从 .sav 读档）")
            proc = launch(use_state=False, kill_existing=False)
            client = Client()
            if not _mash_into_game(client):
                print("  [x] 按了半天 A 也没进到游戏里")
                return 1
            print("  已进到游戏里")
        else:
            print(f"  以 {SS1} 开局")
            # kill_existing=False：不误杀用户手动玩的窗口
            proc = launch(use_state=True, state=str(SS), kill_existing=False)
            client = Client()

    try:
        if mode == "eggboot":
            return cmd_daycare(args)

        if mode == "eggmake":
            return _egg_make(client, args)

        if mode == "eggpick":
            return _egg_pick(client, args)

        if mode == "eggcal":
            return _egg_cal(client, args)

        if mode == "eggget":
            return _egg_get(client, args)

        if mode == "egglist":
            return _egg_list(args)

        if mode == "eggplan":
            return _egg_plan(client, args)

        if mode == "eggprobe":
            return _egg_probe(client, args)

        if mode == "eggwalk":
            print(f"  重载 {args.state}（保证从固定起点开始）")
            print(" ", client.cmd(f"load {args.state}"))
            time.sleep(0.6)
            for _ in range(3):                   # 关掉可能开着的对话 / 菜单
                client.cmd(f"hold {BTN['B']} 4")
                time.sleep(0.12)
            sb1 = _saveblock1(client)
            if not sb1:
                print("  [x] 读不到 SaveBlock1")
                return 1
            low = _egg_low(client, sb1)
            print(f"  起始 第二只步数低字节 0x{low:02X}，还需要 {((0xFE - low) & 0xFF)} 步")
            if low != 0xFE:
                low = _walk_to_fe(client, low)
            print(f"  到达 0x{low:02X}")
            if low != 0xFE:
                print("  [x] 没停在 FE，重跑一次（起点会重载）")
                return 1
            if _save_ss1(client):
                print(f"  已把 FE 帧写回 {SS1}")
            else:
                print(f"  [x] 写 {SS1} 失败")
                return 1
            return cmd_daycare(args)

        return cmd_daycare(args)
    finally:
        if client is not None:
            client.close()
        # ★ 尊重「跑完关模拟器」那个勾选；默认留着窗口，下次「获取」直接复用，
        #   不会再出现「启动→跳存档→拿蛋→突然关掉」这一串。
        if proc is not None and getattr(args, "close", False):
            _close_proc(proc)


def cmd_wild(args) -> int:
    """甜香 / 野外遇敌：按 PokeFinder 的野生算法精算，打出指定闪光。

    关键认知（以前搞错的）：
      · advance 指的是「遇敌**判定起点**」，不是 PID 所在位置
      · 判定起点上，游戏先取 slot、再抽性格、再反复掷 PID 直到性格匹配
        （见 WildGenerator3.cpp）
      · 所以同一个 advance 上 PID 的位置取决于掷了几次，不是一个固定偏移
    以前用 method1 把 advance 当成 PID 位置来列，参照物就错了。
    """
    # ★ --plan 只列表不按键，纯 CPU 计算，并行反而要开 N 个模拟器各标定一次，
    #   更慢；而且 worker 的命令行里没有 --plan，会真的开始打点。
    if args.jobs > 1 and not args.shard and not args.plan:
        return _wild_parallel(args)

    proc = launch()
    client = Client()
    try:
        st = client.state()
        print("[mGBA] 已启动（前台可见）")
        seed, initial, tid, sid = show_info(st)
        bind_owned(client, tid, sid)      # 表格「已拥有」列的快照
        print(f"  存档      {args.state}（停在甜香 / 遇敌前一按）")
        if args.species:
            print(f"  目标物种  {args.species}")

        terrain = getattr(args, "terrain", "land") or "land"
        place, zone, table = current_zone(client, terrain)
        if terrain != "land":
            print(f"  遇敌类型  {'碎岩' if terrain == 'rock' else terrain}")
        _emit_zone(place, zone, terrain)   # 面板第 1 步那排槽靠它
        print(f"  搜索范围  {args.frames} 步")   # 和面板第 2 步填的对一下
        if place:
            print(f"  当前地图  {place[0]}.{place[1]}")
        if zone:
            rate, mons = zone
            kinds = "  ".join(
                f"#{sp:03d}{species_name(sp)}(Lv{lo}-{hi})" for sp, lo, hi in mons)
            label = {"land": "陆地", "rock": "碎岩", "water": "水面",
                     "fish": "钓鱼"}.get(terrain, terrain)
            print(f"  {label}遇敌率 {rate}%  {len(mons)} 个槽：")
            print(f"    {kinds}")
        else:
            print("  [i] 这张地图没有陆地遇敌数据（室内 / 只有水面或钓鱼）")
            print("      物种算不出来，但闪光点仍然可列（个体/性格照常）")
        print()

        print("  标定：跑一次，量出「按键 → 判定起点」的偏移")
        pid0, a00, adv0 = _attempt(client, initial, tid, sid, args.state, WILD_WARM,
                                   args.hold, mask=args.mask)
        base = getattr(client, "last_base", None)
        if adv0 is None or base is None:
            print("  [x] 标定失败：按键之后没抓到战斗")
            print("      确认存档停在能触发遇敌的地方（甜香菜单 / 草丛边）")
            return 1
        judge0 = base + WILD_WARM + WILD_OFFSET
        print(f"  载入 adv {base} → PID adv {adv0}（PID 偏移 {adv0 - base} 步）")
        print(f"  判定起点按「按键 + {WILD_OFFSET} 步」估")

        # ★ 填了 advance 就打这一个点，不再从头列点。
        #   以前这里完全没读 args.adv：填了 advance 也会重新扫描一遍，
        #   然后打列表【第一个】点 —— 表现就是「填了大嘴雀的 advance，
        #   实际遇到的是列表第一个烈雀」。
        single = None
        if args.adv and not args.plan:
            sp = wild_state(initial, args.adv, tid, sid, zone, terrain)
            if not sp:
                print(f"  [x] advance {args.adv} 算不出宝可梦（检查存档 / 地图）")
                return 1
            single = (args.adv, sp)
            print(f"  直接打 advance {args.adv}（跳过列点）")
            print(f"  预期  {sp['species']:03d} {species_name(sp['species'])} "
                  f"Lv{sp['level']}  PID {sp['pid']:08X}  {SHINY[sp['shiny']]}")
            # ★ 不发 @@POINTS：那会把表格重建成只有这一行，用户辛苦列出来的点全没了。
            #   改成发 @@GOT(trying)：只把这一行放进去/更新，命中后再发一次 got。
            _emit_got(args.adv, sp, trying=True)

        targets = [single] if single else []
        if not single:
            start_adv = judge0
            if args.from_adv and args.from_adv > start_adv:
                start_adv = args.from_adv      # 「继续」：跳到上次命中之后
                print(f"  从 advance {start_adv} 之后接着找（继续）")
            skip = set()
            for x in (args.skip_pid or []):
                try:
                    skip.add(int(x, 16))
                except ValueError:
                    pass
            if skip:
                print(f"  跳过已拿到的 {len(skip)} 只（{', '.join(format(v, '08X') for v in skip)}）")
            want_sp = 0
            if args.species:
                try:
                    want_sp = int(args.species)
                except (TypeError, ValueError):
                    want_sp = 0
            targets = list_wild(initial, tid, sid, start_adv, args.limit, args.frames,
                                skip_pids=skip, zone=zone, want_species=want_sp,
                                terrain=terrain)
            if args.shard:
                i, n = (int(x) for x in args.shard.split("/"))
                targets = targets[i::n]
                print(f"  分片 {i}/{n}：本实例负责 {len(targets)} 个点")
            _emit_points([_row_of(T, sp)
                          for T, sp in targets])
            if not targets:
                print(f"  {args.frames} 步内没有闪光点，加大 --frames")
                return 0

        got = []                     # 本次已经打到的（T, PID, 物种）
        print()
        if args.plan:
            print(f"  共 {len(targets)} 个闪光点（基准 advance {adv0}）")
            print("  双击表格里的行会自动填到「获取」那边")
            return 0

        if single:
            print("  按判定起点精算，打这一个点")
        else:
            print(f"  找到 {len(targets)} 个闪光点，按判定起点精算")
        for idx, (T, sp) in enumerate(targets, 1):
            iv = sp["ivs"]
            print()
            print(f"  [{idx}/{len(targets)}] 判定 advance {T}   PID {sp['pid']:08X}  "
                  f"{SHINY[sp['shiny']]}  个体 "
                  f"{iv[0]:2d}/{iv[1]:2d}/{iv[2]:2d}/{iv[3]:2d}/{iv[4]:2d}/{iv[5]:2d}  "
                  f"{NATURES[sp['nature']]}")

            steps = max(0, T - WILD_OFFSET - base)
            for k in range(max(3, args.scan)):
                try:
                    pid2, a02, adv2 = _attempt(client, initial, tid, sid, args.state,
                                               steps, args.hold, mask=args.mask)
                except (ConnectionResetError, OSError) as e:
                    print(f"    [i] 模拟器断开（{e.__class__.__name__}），重连后继续")
                    client = _reconnect(client)
                    continue
                if pid2 is None:
                    if terrain == "rock":
                        # 碎岩先掷一次遇敌率（独立 RNG，不消耗 advance），
                        # 没中就重来；挪步数没用，因为下一次还是同样的判定序列。
                        print(f"    [{k + 1}] 这次碎岩没遇敌"
                              f"（遇敌率 {zone[0] if zone else '?'}%），重新加载再试")
                        continue
                    print(f"    [{k + 1}] steps={steps}：没进战斗，挪 1 步")
                    steps += 1
                    continue
                if pid2 == sp["pid"]:
                    time.sleep(1.2)
                    sp2, _ = _enemy_species(client)
                    _record_wild(sp2, T, shiny=True)
                    _learn_slot(sp.get("slot"), sp2)
                    if args.species and sp2 != args.species:
                        print(f"      PID 对了，但物种是 {sp2}（不是 {args.species}），换下一个点")
                        break
                    print(f"  ✔ 命中：steps={steps}  PID {pid2:08X}  判定 advance {T}  "
                          f"{SHINY[sp['shiny']]}  物种 {sp2}")
                    _emit_got(T, sp, pid2, sp2)
                    print("  截图 " + str(_shot_ready(client, f"wild_{T}")))
                    got.append((T, pid2, sp2))
                    if not args.keep_going:
                        return 0
                    print("  → 继续下一个点（--keep-going）")
                    break

                # 对不上：用 wild 自己的算法反推「这个 PID 是哪个判定起点生成的」。
                # 注意不能用 method1 的 _find_adv —— 字段拼接方式不同，位置会错。
                judge = None
                for cand in range(max(0, adv2 - 800), adv2 + 60):
                    # ★ 必须带 zone 和 terrain：不带的话物种/等级算不出来，
                    #   后面几步的随机数就错位了，PID 永远对不上。
                    chk = wild_state(initial, cand, tid, sid, zone, terrain)
                    if chk and chk["pid"] == pid2:
                        judge = cand
                        break
                if judge is None:
                    print(f"    [{k + 1}] steps={steps:<7d} PID {pid2:08X}（判定起点反推失败）")
                    steps += 1
                    continue
                gap = T - judge
                print(f"    [{k + 1}] steps={steps:<7d} PID {pid2:08X}  "
                      f"判定起点≈{judge}（{gap:+d}）")
                if gap:
                    steps += gap
                else:
                    steps += 1
                if steps < 0:
                    break

        if got:
            print()
            print(f"  本次共命中 {len(got)} 只：")
            for T, pid, sp in got:
                print(f"    advance {T:<8d} PID {pid:08X}  物种 {sp}")
            if not args.keep_going:
                print("  [i] 想出闪后自动继续，勾上「出闪后继续」或加 --keep-going")
            return 0
        print("  [x] 候选都试完了，加大 --frames 再来")
        return 1
    finally:
        client.close()
        _maybe_close(locals().get("proc"), locals().get("args"))


def cmd_play() -> int:
    """打开一个可以手动操作的窗口，用来「重做刷闪入口」。

    刷闪用的那个 mGBA 是脚本在控制的：自动按键、静音，你插不上手。
    这个函数开的是普通实例 —— 能按键、有声音、窗口大小和刷闪窗口一致。

    和刷闪窗口的区别只有两点：
      · 不静音（能听见声音）
      · **正常开机**（从原档 .sav 读档进游戏），不自动加载即时存档

    在窗口里走到想要的位置后按 Shift+F1 存即时存档（直接覆盖游戏目录那份），
    关掉窗口即可，下次刷闪就从那个位置开始 —— 所以它等于**重做刷闪入口**。

    ★ 存档就是原文件：mGBA 直接读写游戏目录里的 .sav / .ss1，
      游戏内存档、Shift+F1 存即时存档都落到原文件，没有任何同步步骤。
    """
    exe, rom, ss = prepare()
    # 也接上 lua：这样手动窗口同样能读内存（队伍 / PC）和实时帧率，
    # 而且速度参数和刷闪窗口走同一套，不会出现「这个快那个慢」。
    logfile = Path(tempfile.gettempdir()) / f"rng_play_{os.getpid()}.log"
    args = [str(exe), "--script", str(SCRIPT), str(rom)]
    _pin_emu_fps(EMU, FPS_TARGET)
    _pin_emu_window(EMU, SCALE)           # 启动尺寸，避免先 1x 再跳档
    _pin_emu_showfps(EMU)
    args += ["-C", "mute=0", "-C", f"fpsTarget={FPS_TARGET}",
             "-C", f"scaleMultiplier={SCALE}"]

    env = os.environ.copy()
    env["RNG_PORT"] = str(PORT + 100)     # 和刷闪窗口分开，能同时开
    env["RNG_OUT"] = str(SHOTS)
    env["RNG_LOG"] = str(logfile)
    env["RNG_LOAD"] = str(SS.parent)       # 存档基准 = 原 .ss1 所在目录
    env["RNG_UNICODE_PATH"] = "1"

    proc = subprocess.Popen(args, cwd=str(RUNDIR), env=env)
    time.sleep(1.2)
    _fit_window(SCALE)                    # 和刷闪窗口同一个缩放
    _fit_window_later(SCALE)              # mGBA 加载完会自己 resize，再补几刀
    print(f"[play] 已打开游戏窗口（pid {proc.pid}）")
    print("       正常开机：从原档 .sav 读档进游戏（不加载即时存档）")
    print(f"       存档直接写在 {SAV.name}（没有副本，游戏内存档立刻生效）")
    print("       按 Shift+F1 存即时存档，直接覆盖游戏目录里的 .ss1；关窗即可")
    sys.stdout.flush()

    proc.wait()                            # 等用户关掉窗口
    print("[play] 已关闭。即时存档就在游戏目录里，不需要同步")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="火红定点乱数：列闪光点 / 指定 advance 按 A")
    ap.add_argument("action", nargs="?", default="frames",
                    choices=["frames", "press", "auto", "sync", "talk", "wild", "gift",
                             "fossil", "pokes", "daycare", "eggboot", "eggwalk", "eggstatus", "eggmake", "eggpick",
                             "egglist", "eggcal", "eggget", "eggplan", "eggprobe",
                             "sav", "play"])
    ap.add_argument("adv", nargs="?", type=int,
                    help="press 时的 advance（生成 PID 的位置，与 PokeFinder 同口径）")
    ap.add_argument("--rel", action="store_true",
                    help="把 press 的数字当作「还要走多少步」，而不是绝对 advance")
    ap.add_argument("--frames", type=int, default=100000, help="从当前 advance 往后搜多少步")
    ap.add_argument("--points", default="",
                    help="eggprobe：要实测个体的领取帧 advance，逗号分隔")
    ap.add_argument("--limit", type=int, default=100,
                    help="最多列几条（0 = 不限，只由 --frames 决定）")
    ap.add_argument("--k", type=int, default=K_DEFAULT, help="按下 A 到生成 PID 的 RNG 步数")
    ap.add_argument("--hold", type=int, default=3, help="A 按住帧数")
    ap.add_argument("--plan", action="store_true",
                    help="gift：只列闪光点（算出每个点要按在第几帧），不按键")
    ap.add_argument("--gap", type=int, default=FOSSIL_GAP,
                    help="fossil：第一次 A 到第二次 A 的步数（默认 900，文本更长就加大）")
    ap.add_argument("--repeat", type=int, default=2,
                    help="gift：按完第一次 A 后再按几次把领取流程走完（默认 2）")
    ap.add_argument("--species", type=int, default=None,
                    help="wild：只要这个物种的闪光（图鉴编号，如 52）")
    ap.add_argument("--live", action="store_true",
                    help="pokes 改为连模拟器读实时内存（默认直接解析 .sav）")
    ap.add_argument("--party-only", action="store_true",
                    help="pokes：只读队伍，不读 PC（快很多）")
    ap.add_argument("--box", type=int, default=None,
                    help="pokes：只读某个盒子（0 起）")
    ap.add_argument("--terrain", default="land",
                    choices=["land", "rock", "water"],
                    help="wild：遇敌类型。land=草地/甜香（默认），rock=碎岩")
    ap.add_argument("--keep-going", action="store_true",
                    help="wild：出闪后不退出，连续打下去（命令行用；面板用的是「继续」按钮）")
    ap.add_argument("--from-adv", type=int, default=None,
                    help="wild：从指定的判定 advance 之后开始列点（「继续」按钮靠它接上）")
    ap.add_argument("--skip-pid", action="append", default=None,
                    help="wild：跳过这些 PID（十六进制，可重复）。同一只在多个判定起点会出现，"
                         "「继续」时靠它避免重复")
    ap.add_argument("--list", action="store_true",
                    help="wild --list：持续遇敌，打印物种指纹，直到 Ctrl+C")
    ap.add_argument("--square", action="store_true", help="只要方块闪")
    ap.add_argument("--from-steps", type=int, default=0,
                    help="wild --list 从多少步开始扫（默认 0）")
    ap.add_argument("--scan", type=int, default=20,
                    help="每个闪光点最多试几次（wild / fossil 通用，默认 20）")
    ap.add_argument("--mask", type=int, default=1, help="按键掩码（1=A，走路用 16/32/64/128）")
    ap.add_argument("--fps", type=int, default=None,
                    help="模拟器速度（默认 300）。调低更稳，调高更快但容易错过按键帧")
    ap.add_argument("--jobs", type=int, default=1,
                    help="wild：同时开几个模拟器分头扫（默认 1；4 个约快 4 倍）")
    ap.add_argument("--shard", default=None,
                    help="内部用：只打第 i 份闪光点，格式 i/n")
    ap.add_argument("--state", default=SS.name,
                    help="即时存档名（游戏目录里的原文件，默认就是当前 .ss1）")
    ap.add_argument("--close", action="store_true", help="结束后关掉模拟器")
    args = ap.parse_args()
    if getattr(args, "fps", None):
        global FPS_TARGET
        FPS_TARGET = args.fps

    if args.action == "press" and args.adv is None:
        ap.error("press 需要 advance，例如：python -m shinyrng.titles.frlg press 14320")

    if args.action == "sav":
        return cmd_sav()
    if args.action == "play":
        return cmd_play()

    if args.action == "sync":
        return cmd_sync()

    if args.action == "gift":
        return cmd_gift(args)

    if args.action == "fossil":
        return cmd_fossil(args)

    if args.action == "pokes":
        return cmd_pokes(args)

    if args.action == "daycare":
        return cmd_daycare(args)

    if args.action in ("eggboot", "eggwalk", "eggstatus", "eggmake", "eggpick",
                       "egglist", "eggcal", "eggget", "eggplan", "eggprobe"):
        return cmd_egg(args)

    if args.action == "talk":
        return cmd_talk(args)

    if args.action == "wild":
        if args.list:
            return cmd_wild_list(args)
        return cmd_wild(args)

    proc = launch()
    client = Client()
    try:
        st = client.state()
        print("[mGBA] 已启动（前台可见）")
        seed, initial, tid, sid = show_info(st)
        bind_owned(client, tid, sid)      # 表格「已拥有」列的快照
        adv0 = distance(initial, seed)
        print()

        hits = []
        if args.action in ("frames", "auto"):
            hits = list_frames(initial, tid, sid, adv0, args.limit, args.k, args.frames)
            print()
            if not hits:
                print(f"  往后 {args.frames} 步内没有闪光，加大 --frames")
                return 0
            print(f"  共 {len(hits)} 条。按 A： python -m shinyrng.titles.frlg press {hits[0][0]}")
            if args.action == "frames":
                return 0
            target = hits[0][0]
            print()
            print(f"  [auto] 直接按第一条：advance {target}（预期 PID {hits[0][1]:08X}）")
        elif args.rel:
            target = adv0 + args.adv + args.k
        else:
            target = args.adv

        adv_hit, actual = press_abs(client, initial, tid, sid, args.k, target, args.hold)
        press_adv = adv_hit - args.k

        # 回读敌方 PID：必须能在 RNG 序列里对上，否则只是存档残留
        pid, real_adv = _wait_battle(client, initial, tid, sid, press_adv)
        time.sleep(1.6)
        client.shot(f"press_{adv_hit}")

        if pid is None:
            print("  按 A 之后没等到战斗数据（可能这个位置按 A 不会遇敌）")
        else:
            exp = method1(initial, adv_hit, tid, sid)
            got = method1(initial, real_adv, tid, sid)
            print(f"  敌方 PID 0x{pid:08X}  由 advance {real_adv} 生成"
                  f"（预期 {adv_hit}，差 {real_adv - adv_hit} 步）")
            print(f"  预期 PID 0x{exp['pid']:08X} -> {'一致' if pid == exp['pid'] else '不一致'}"
                  f"   该点闪 {SHINY[got['shiny']]}")
            if real_adv != adv_hit:
                need = real_adv - press_adv
                print()
                print(f"  按 A 之后还要走 {need} 步才生成 PID —— 这不是「按 A 瞬间生成」的定点，")
                print(f"  而是对话/剧情触发的遭遇（press 默认按 k={args.k} 算，这里实际是 {need}）。")
                if 0 < need < 800 and args.action != "frames":
                    print(f"  自动改道：从即时存档重来，按 k={need} 的节奏闭环重打……")
                    pid2, adv2 = _retarget(client, initial, tid, sid,
                                           args.state, args.hold, adv_hit)
                    if adv2 == adv_hit:
                        got2 = method1(initial, adv_hit, tid, sid)
                        print(f"  ✔ 命中：PID {pid2:08X}  由 advance {adv_hit} 生成  "
                              f"{SHINY[got2['shiny']]}")
                        _emit_got(adv_hit, got2, pid2)
                        time.sleep(2.2)
                        client.shot(f"press_{adv_hit}")
                    else:
                        print(f"  自动改道没打中（最后落在 advance {adv2}），"
                              f"可以手动试 python -m shinyrng.titles.frlg press {adv_hit} --k {need}")
        print(f"  截图 {SHOTS / ('press_%d.png' % adv_hit)}")

        print()
        if args.close:
            proc.terminate()
        else:
            print("  模拟器保持运行，可以直接看画面。")
            print("  提示：游戏里的「保存」只写模拟器那份存档（stage\\原 .sav），"
                  "要写回游戏目录跑 python -m shinyrng.titles.frlg sync")
        return 0
    finally:
        client.close()
        _maybe_close(locals().get("proc"), locals().get("args"))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\n已中断")
        sys.exit(1)
