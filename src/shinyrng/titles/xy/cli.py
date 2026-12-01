"""
cli.py - Gen6（X/Y）乱数命令行。入口仍然是 `python -m shinyrng.titles.xy ...`。

流程和 gen3（rng.py）一模一样，两条路都能走：

    python -m shinyrng.titles.xy gift                 # 列闪光点（gen3 风格）
    python -m shinyrng.titles.xy gift 1234            # 抓第 1234 帧那只
    python -m shinyrng.titles.xy list gift --frames 5000
    python -m shinyrng.titles.xy hunt gift 1234

「帧」= 主 RNG 产出一次随机数。所有帧号都相对于**本次读到的现场状态**，
因为 Gen6 的种子每开一次游戏就换一次。

    state      当前主 RNG 下标 / TID-SID / 推进速度（能不能等帧）
    list       从当前帧往后扫，列闪光点（并把起点存成锚点）
    hunt       等帧 → 按键 → 读内存里的 PK6 → 反查 EC 报误差
    dump       只看某一帧会出什么
    pokes      把内存里的宝可梦全解出来（判定闪光的唯一可信来源）
    probe      按键探查：每按一下报「RNG 走几步 / 画面变没变」
    watch      实时看帧号
    types      列出所有类型

离线（不开模拟器）：
    python -m shinyrng.titles.xy list gift --frames 5000 --seed 1A2B3C4D --tid 43210 --sid 3031
"""

import argparse
import functools
import json
import os
import subprocess
import sys
import time

from ... import paths, protocol as proto
from ...core import mt
from ...core.mt import MT as _MT  # noqa: F401  bridge/anchor 会用
from ...emu.azahar import bridge
from ...emu.azahar import launch as launcher
from . import anchor, kinds, pokes, search
from .stream import NATURES, tsv, trv

MODES = kinds.names()
CALIB = str(paths.var("calib", "xy.json"))

# 「帧」=主 RNG 走一步。每帧都可能是生成帧（实测按下时机能精确到单步），
# 所以默认逐帧扫描；--step 只留给离线研究用。
STEP = 1

# 粗等 → 细等的分界：离按键点还剩这么多帧时，切成「只读 2 字节下标」死盯。
# 读整份 MT 状态要几毫秒，靠它按不准那一帧；下标一次只要 ~1ms。
GUARD = 140
ANCHOR_BACK = 8      # 容忍的负偏移（帧）：再往回就是锚点建错了位置，重建


# ---------------------------------------------------------------- 小工具

# 进度条、秒数、人话：engine.session 两代共用（Gen3 那边还有 _bar/_fmt_sec/_wait_note）。
# xy 的口径是 0~100 的百分数，所以用 progress_pct。
from ...engine.plan import scan_chunks
from ...engine.report import Reporter  # noqa: E402
from ...engine.session import progress_pct as _progress  # noqa: E402

# 协议行统一从 Reporter 发。X/Y 目前不显示「已拥有」列（species 一直是 None），
# 所以不注入 read_mons。
_REPORTER = Reporter()


def _row_of(r):
    # gen6 内部 1=♂ / 2=♀；协议统一成 0=♂ / 1=♀ / 2=无性别（和 gen3 一致）
    return proto.make_row(adv=r.frame, pid=r.pid, ivs=r.ivs,
                          nature=NATURES[r.nature],
                          gender={1: 0, 2: 1}.get(getattr(r, "gender", 0), 2),
                          shiny=(2 if r.square else 1) if r.shiny else 0,
                          level=None, species=None)


def _align(frame, step=STEP):
    """把帧号对齐到「游戏真的会停的帧」上（见 STEP 的说明）。"""
    if step <= 1:
        return frame
    return ((frame + step - 1) // step) * step


def _scan_points(kind, base, frames, start, tsv_, trv_, opts, limit,
                 lo=20.0, hi=95.0, fstep=STEP, offset=0, parity=None):
    """从 start 帧往后扫 frames 帧，边扫边发 @@POINT + @@P。

    分块是为了进度条真的会走：gen6 一扫两万帧只要零点几秒，
    一口气算完再发进度，面板上就是「点了没反应 → 突然全是结果」。
    块大小按「最多报 60 次」算（和 gen3 的 span // 60 一个口径），
    块太碎反而拖慢扫描。

    fstep：游戏的 RNG 每画面帧固定走 `STEP` 步，奇数帧游戏永远取不到，
    实时扫描必须按 STEP 跳（见 search._walk 的说明）。
    """
    def each(n, done):
        """这一块里会出闪的那些 Result。

        奇偶帧过滤和显示用帧号偏移在这里做完 —— 这两件都是「这一代怎么数帧」
        的知识，骨架不该知道。
        """
        out = []
        part = kind.shinies(base, n, tsv_, trv_, opts,
                            start_frame=start + done, step=fstep)
        for r in part:
            if parity is not None and r.frame % 2 != parity:
                continue          # 游戏取不到的帧，别列出来害人
            if offset:
                r.frame += offset      # 显示用的帧号口径（锚点保留旧编号）
            out.append(r)
        return out

    def on_row(r):
        _REPORTER.point(_row_of(r))   # 命中即入表，别攒到最后

    def on_progress(done, total):
        _progress(lo + (hi - lo) * done / max(1, total),
                  "扫描闪光点 已看 %d / %d 帧（到第 %d 帧）"
                  % (done, total, start + done))

    return scan_chunks(frames, each, on_row=on_row, on_progress=on_progress,
                       limit=limit, chunk_size=max(1000, frames // 60))

def parse_seed(text):
    """离线种子：一个 32bit 十六进制数（MT19937 的 seed）。"""
    parts = [p for p in text.replace(",", " ").split() if p]
    if len(parts) != 1:
        raise SystemExit(
            "--seed 要给一个 32bit 十六进制数（MT19937 的 seed，例如 1A2B3C4D）。\n"
            "     （以前那种 4 个 u32 是 TinyMT 的格式，已经从主 RNG 上撤掉了。）")
    return int(parts[0], 16) & 0xFFFFFFFF


def connect(auto_launch: bool = True):
    """连上模拟器；没开就自己拉起来（和 gen3 的 launch() 一个思路）。

    gen3 每次 `launch()` 都会 taskkill 旧 mGBA 再重开；gen6 这边留着用户的
    会话更划算 —— 模拟器已经在跑就直接用，只有真的连不上才启动。
    """
    if auto_launch and not launcher.ready():
        _progress(3, "启动模拟器，等游戏起来 …")
        # 启动过程可能十几秒，一路把等待时间推给面板，别让它停在 3%
        launcher.ensure(on_wait=lambda t: _progress(
            3 + min(9.0, t / 2.0), "启动模拟器 … 已等 %.0f 秒" % t))
        _progress(12, "模拟器就绪")
    emu = bridge.Emu()
    if not emu.alive():
        raise SystemExit(
            "连不上模拟器（UDP %d）。\n"
            "    模拟器在 %s\n"
            "    起不来就把 RNG_EMU 指向 azahar.exe，或者手动开一次游戏。" %
            (launcher.RPC_PORT, launcher.EMU))
    return emu


def fmt_state(state):
    return bridge.fmt_state(state)


def build_options(args):
    """把命令行参数收成一个 kinds.Options。"""
    return kinds.Options(
        shiny_charm=args.charm,
        sync_nature=args.sync,
        gender_ratio=args.gender_ratio,
        fixed_ability=args.ability,
        ha=args.ha,
        iv3=False if args.no_iv3 else None,   # None = 听类型默认
    )


def fmt_row(r):
    return ("  %-7d %08X  %s  %-4s  %d  %s  %s"
            % (r.frame, r.pid, r.iv_text, NATURES[r.nature],
               r.ability, "♀" if r.gender == 2 else ("♂" if r.gender == 1 else "-"),
               "★" if r.shiny else "-"))


def resolve_context(args, need_kind=None):
    """把 --seed/--tid/--sid 补齐：缺的从模拟器实时读。返回 (emu, state, tid, sid)。"""
    state = mt.MT.from_seed(parse_seed(args.seed)) if args.seed else None
    tid, sid = args.tid, args.sid
    emu = None
    if state is None or tid is None or sid is None:
        emu = connect()
        if state is None:
            state = emu.mt_state()
        if tid is None or sid is None:
            tid, sid = emu.tid_sid()
    return emu, state, tid, sid


# ---------------------------------------------------------------- 标定

def load_calib():
    try:
        with open(CALIB, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_calib(data):
    try:
        with open(CALIB, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


# ---------------------------------------------------------------- 子命令

def cmd_play(args):
    """只把模拟器和游戏窗口拉起来，不读档、不按键、不关掉。"""
    _progress(2, "启动游戏窗口")
    emu = connect()
    print("[emu] 游戏窗口已就绪：%s" % (emu.process_name() or "?"))
    print("[emu] 留在前台，关掉请自己关窗口。")
    return 0


def cmd_state(args):
    emu = connect()
    kind = kinds.get(args.mode) if args.mode else kinds.get(MODES[0])
    tid, sid = emu.tid_sid()
    st = emu.mt_state()
    print("进程      %s" % emu.process_name())
    print("主 RNG    %s" % fmt_state(st))
    print("旁路Tiny  %s  （不参与生成，只对表用）"
          % " ".join("%08X" % x for x in emu.tiny_state()))
    print("TID/SID   %d/%d   TSV %d  TRV %d"
          % (tid, sid, tsv(tid, sid), trv(tid, sid)))
    print("类型      %s（%s）" % (kind.key, kind.label))

    rng_rate, _w, _r = bridge.rate(emu, 1.5)
    print("推进速度  %.1f 帧/秒（1 帧 = RNG 取一次随机数）" % rng_rate)
    if rng_rate < 20:
        print("\n⚠ 这个场景 RNG 走得很慢（对话 / 过场 / 菜单）：")
        print("  还能算，但等帧会很慢；要挑远处的帧请换到能自由走动的场景。")
    else:
        print("\n✓ RNG 在正常推进，可以按帧定位（60 帧 ≈ 1 秒）。")
    c = load_calib().get(kind.key)
    if c:
        print("标定      lead=%d 帧  keys=%s" % (c.get("lead", 0), c.get("keys", "-")))
    return 0


def cmd_watch(args):
    emu = connect()
    base = emu.mt_state()
    tr = bridge.Tracker(base)
    t0 = time.time()
    last = 0.0
    try:
        while True:
            tr.advance_to(emu.mt_state(), limit=5000)
            now = time.time()
            if now - last > 0.2:
                last = now
                print("\r帧 %-9d 下标 %-4d %5.1fs  %.1f 帧/秒   "
                      % (tr.frame, tr.rng.i, now - t0,
                         tr.frame / max(0.001, now - t0)), end="")
                sys.stdout.flush()
            time.sleep(0.01)
    except KeyboardInterrupt:
        print("\n停在第 %d 帧" % tr.frame)
    return 0


def cmd_pokes(args):
    """把内存里的宝可梦全部解出来 —— 判定闪光的唯一可信来源。"""
    emu = connect()
    print("扫描 0x%08X - 0x%08X …" % (pokes.SCAN_LO, pokes.SCAN_HI))
    t0 = time.time()
    got = pokes.scan(emu, args.lo, args.hi)
    print("找到 %d 只（%.1fs）" % (len(got), time.time() - t0))
    if not got:
        print("一只都没有。先确认游戏里已经拿到宝可梦，或者把范围放大：")
        print("  --lo 0x08000000 --hi 0x08E00000")
        return 1
    print()
    print("  %-10s %-5s %-9s %-20s %-6s %-8s %s"
          % ("地址", "物种", "PID", "个体(HP/攻/防/特攻/特防/速)", "性格", "OT", "闪光"))
    for p in got:
        print("  0x%08X %-5d %08X %-20s %-6s %-8s %s"
              % (p["addr"], p["species"], p["pid"],
                 "/".join("%2d" % v for v in p["ivs"]),
                 NATURES[p["nature"]],
                 "%d/%d" % (p["tid"], p["sid"]),
                 "★" if pokes.shiny_of(p["pid"], p["tid"], p["sid"]) else "-"))
    return 0


def cmd_types(args):
    print("  %-8s %-12s %s" % ("类型", "名称", "说明"))
    for key, label, note in kinds.table():
        print("  %-8s %-12s %s" % (key, label, note))
    return 0


def cmd_list(args):
    kind = kinds.get(args.mode)
    # 连模拟器可能要十几秒（没开就得先拉起来），先把进度和话说出去，
    # 别让面板上「点了没反应」——上一版就是因为这个被当成卡死。
    _progress(2, "连接模拟器")
    emu, base, tid, sid = resolve_context(args)

    if emu is not None and args.load is not None:
        _progress(6, "加载即时存档 %d" % args.load)
        print("加载存档  slot %d → %s" % (args.load, emu.load_state(args.load)))
        time.sleep(args.settle)

    # 帧号必须挂在「同一份锚点」上，不能挂在「这次读状态的瞬间」——
    # 后者每次抖十几帧，list 列出来的第 2210 帧和 hunt 要抓的第 2210 帧
    # 就会变成两只完全不同的宝可梦。
    cur = 0
    rng_rate = None
    if emu is not None:
        _progress(12, "对齐锚点")
        live = emu.mt_state()
        # ★ 锚点一旦建好就不要再重建：帧号是相对于锚点的，重建一次整张表就
        # 全变（同一份即时存档会列出完全不同的闪光点）。读档后立刻读到的
        # MT 下标本身会抖 ±20 步，拿「这次读到的瞬间」当新锚点就是漂移源头。
        # 现在只有两种情况下才换锚点：没有锚点，或者完全对不上（换了存档/游戏）。
        a = anchor.load()
        off = bridge.locate_offset(a["state"], live) if a is not None else None
        if a is not None and off is not None and abs(off) <= 200000:
            base, cur = a["state"], off
            tid, sid = a["tid"], a["sid"]
            print("锚点      沿用（帧号与上一次列点一致；当前 %d 帧）" % cur)
        elif getattr(args, "reanchor", False) or a is None or off is None:
            base, cur = live, 0
            anchor.save(base, tid, sid, kind.key)
            print("锚点      新建（帧号从 0 起）" if a is None
                  else "锚点      重建（和旧锚点对不上，多半换了存档）")
        else:
            raise SystemExit(
                "对不上锚点（差 %d 帧）。为了不让闪光点乱变，脚本不会偷偷重建。\n"
                "    确认还是同一份即时存档后，加 --reanchor 明确重建。" % off)
        _progress(18, "测推进速度")
        rng_rate, _w, _r = bridge.rate(emu, 0.8)

    tsv_, trv_ = tsv(tid, sid), trv(tid, sid)
    opts = build_options(args)

    print("主 RNG    %s" % fmt_state(base))
    print("TID/SID   %d/%d   TSV %d  TRV %d" % (tid, sid, tsv_, trv_))
    print("类型      %s%s" % (kind.key, ("  同步性格=%s" % NATURES[args.sync])
                              if args.sync is not None else ""))
    if emu is not None:
        print("当前帧    %d%s" % (cur + (anchor.load() or {}).get("frame_offset", 0),
                                  ("   推进 %.1f 帧/秒" % rng_rate)
                                  if rng_rate is not None else ""))
    print()

    t0 = time.time()
    rows = _scan_points(kind, base, args.frames, _align(max(0, cur)),
                        tsv_, trv_, opts, args.limit, fstep=getattr(args, "step", STEP),
                        offset=(anchor.load() or {}).get("frame_offset", 0),
                        parity=(anchor.load() or {}).get("reach_parity"))
    dt = time.time() - t0
    _progress(98, "整理结果")

    if not rows:
        print("  从第 %d 帧往后 %d 帧内没有闪光点。" % (cur, args.frames))
        print("  加大 --frames，或者重启游戏换个种子。")
        return 0

    print("  帧      PID       个体(HP/攻/防/特攻/特防/速)   性格  特性 性别 闪")
    for r in rows[: args.limit]:
        print(fmt_row(r))
    print()
    print("  共 %d 条（扫 %d 帧用了 %.2fs）" % (len(rows), args.frames, dt))

    # 面板要的那一份（字段名与 gen3 完全一致，面板不用改）
    _REPORTER.points([_row_of(r) for r in rows[: args.limit]])

    first = rows[0].frame
    print("  抓第一个：python -m shinyrng.titles.xy hunt %s %d" % (kind.key, first))
    if emu is not None and rng_rate:
        print("  　　　　　（约等 %.0f 秒）" % ((first - cur - (anchor.load() or {}).get('frame_offset', 0)) / max(rng_rate, 0.1)))
    return 0


def cmd_dump(args):
    kind = kinds.get(args.mode)
    _emu, base, tid, sid = resolve_context(args)
    if args.adv is None:
        raise SystemExit("dump 要给帧号：python -m shinyrng.titles.xy dump %s <帧>" % kind.key)
    r = kind.at(base, args.adv, tsv(tid, sid), trv(tid, sid), build_options(args))
    print("帧 %d  PID %08X  EC %08X  %s"
          % (r.frame, r.pid, r.ec, "★闪光" if r.shiny else "普通"))
    print("个体 %s  性格 %s  特性 %d  性别 %d"
          % ("/".join(map(str, r.ivs)), NATURES[r.nature], r.ability, r.gender))
    print("流程 从按下 A 到成型共 %d 步" % r.frames_used)
    return 0


def cmd_probe(args):
    """交互探查：载入 → 逐键按 → 每步报「RNG 走几步 / 画面变没变」。

    进场景第一件该做的事，成本几秒，能省掉几十分钟的瞎等。
    """
    emu = connect()
    outdir = args.dir or str(paths.var("xy_shots"))
    os.makedirs(outdir, exist_ok=True)

    print("进程      %s" % emu.process_name())
    tid, sid = emu.tid_sid()
    print("TID/SID   %d/%d   TSV %d" % (tid, sid, tsv(tid, sid)))

    if args.load is not None:
        print("加载存档  slot %d …" % args.load)
        print("  返回 %s（1 = 接受）" % emu.load_state(args.load))
        time.sleep(args.settle)

    prev = bridge.grab(emu)
    s_prev = emu.mt_state()
    base_path = os.path.join(outdir, "probe_0.png")
    if prev is not None:
        prev.save(base_path)
    print("\n基准      %s" % fmt_state(s_prev))
    print("          画面   %s" % base_path)

    rng_rate, _w, _r = bridge.rate(emu, args.rate_time)
    print("空转速度  %.1f 帧/秒" % rng_rate)

    print("\n  步  按键   RNG 增量   画面变化              截图")
    keylist = [k.strip().upper() for k in args.keys.split(",") if k.strip()]
    for i, keys in enumerate(keylist, 1):
        tr = bridge.Tracker(s_prev)
        emu.press(keys, args.hold)
        time.sleep(args.wait)
        s_now = emu.mt_state()
        n = tr.advance_to(s_now, limit=300000)
        now = bridge.grab(emu)
        path = os.path.join(outdir, "probe_%d.png" % i)
        if now is not None:
            now.save(path)
        d = bridge.screen_diff(prev, now)
        print("  %-3d %-6s %-10s %-21s %s"
              % (i, keys, ("+%d" % n) if n is not None else "接不上",
                 "%.1f%% %s" % (d * 100.0, bridge.change_text(d)), path))
        prev, s_prev = now, s_now

    print("\n「几乎没变」= 按键没被吃掉，别拿它去等帧。")
    return 0


def _wait_to(emu, start, start_frame, target, timeout, lo=15.0, hi=85.0):
    """从 start（帧号 start_frame）等到 target 帧。

    起点必须传「刚读到的实时状态」而不是锚点：锚点可能在 live 之前，
    也可能在 live 之后（读状态的时刻会抖），拿锚点当起点会白白多推进几百帧。
    """
    tr = bridge.Tracker(start, start_frame)
    t0 = time.time()
    last = 0.0
    last_pct = -1.0
    last_eta_t = t0
    last_eta_f = start_frame
    eta = None
    span = max(1, target - start_frame)
    while True:
        live = emu.mt_state()
        f = tr.advance_to(live, limit=20000)
        if f is not None:
            pct = 100.0 * max(0, min(span, f - start_frame)) / span
            if pct - last_pct >= 1.0:      # 别每 4ms 就发一行，管道会爆
                last_pct = pct
                # 剩余时间用「刚刚这段真实推进速度」估，不用开局那 0.4 秒的
                # 瞬时值 —— 那玩意能差一倍（面板提示 162 秒、实际 90 秒）。
                now = time.time()
                dt = now - last_eta_t
                if dt > 0.3 and f > last_eta_f:
                    rate_now = (f - last_eta_f) / dt
                    if rate_now > 1:
                        eta = (target - f) / rate_now
                    last_eta_t, last_eta_f = now, f
                note = "等待第 %d 帧 · 已到 %d（%d%%）" % (target, f, int(pct))
                if eta is not None and eta >= 0:
                    note += " · 还需约 %d 秒" % int(eta + 0.5)
                _progress(lo + (hi - lo) * pct / 100.0, note)
            if f >= target:
                return f, tr
        now = time.time()
        if now - last > 5:
            last = now
            if f is not None:
                print("  …第 %d / %d 帧（%d%%）"
                      % (f, target, int(max(0, min(100, pct)))), flush=True)
        if now - t0 > timeout:
            return None, tr
        time.sleep(0.004)


def _wait_and_press(emu, start, start_frame, press_frame, timeout,
                    keys, hold, gap, wait, lo=15.0, hi=92.0):
    """等到第 press_frame 帧再按键。返回 (是否等到, 按下时所在帧号)。

    分两段，等价于 gen3 那边 `loadarmseed`（在模拟器内部数步数再按）：

      粗等：每轮读整份 MT 状态（2500 字节）比对，把帧号推准，等到按键点前
            GUARD 帧；
      细等：只读 2 字节下标（一次 ~1ms），死盯「第 press_frame 帧对应的下标」，
            命中就立刻按下。

    只靠粗等不行：读一次完整状态要好几毫秒，等它报「到了」时早就过了那一帧，
    按下去自然晚 1~3 帧 —— 生成帧跟着偏，怎么调 lead 都差一点。
    """
    tr = bridge.Tracker(start, start_frame)
    coarse_to = press_frame - GUARD
    if coarse_to > start_frame:
        f, tr = _wait_to(emu, start, start_frame, coarse_to, timeout, lo, hi)
        if f is None:
            return False, tr.frame

    # 预测第 press_frame 帧时 MT 的下标（每取一次随机数下标 +1，624 一轮）。
    # tr.rng.i 是 tr.frame 那一帧的下标，往后推 (press_frame - tr.frame) 步。
    want = (tr.rng.i + (press_frame - tr.frame)) % 624
    _progress(hi, "最后 %d 帧：盯 RNG 下标，准备按键" % max(0, press_frame - tr.frame))

    t0 = time.time()
    while True:
        try:
            idx = emu.rng_index()
        except Exception:
            idx = None
            time.sleep(0.002)
        if idx is not None:
            back = (idx - want) % 624      # 0 = 正好，小的正数 = 刚刚越过
            if back == 0 or back < 120:
                break
        # 兜底：下标要是真的对不上（理论上不会），6 秒后也按下去，
        # 别把一整轮卡死在等帧上 —— 按错了下一轮会自己修。
        if time.time() - t0 > 6.0:
            break
        time.sleep(0.0005)

    for i, key in enumerate(keys, 1):
        emu.press(key, hold)
        time.sleep(gap if i < len(keys) else wait)
    return True, press_frame


def cmd_hunt(args):
    """载入 → 读现场状态 → 等帧 → 按键 → 读内存 PK6 → 反查 EC 报误差（闭环）。

    和 gen3 的 `_attempt()` / `_retarget()` 一个思路：

      · 按键时机按 RNG 帧数控制，不按秒；
      · 按完拿真实 EC 回 RNG 序列里对，对上了才知道「实际是第几帧出的」；
      · 差多少就修多少按键提前量 lead，重载再来一轮。

    ★ 重载即时存档会把 RNG 打回存档里那一刻，所以每轮都要重新读基准、
      重新挑「最近的闪光点」——不能拿上一轮的绝对帧号硬等。
    """
    kind = kinds.get(args.mode)
    _progress(2, "连接模拟器")
    emu = connect()
    opts = build_options(args)
    params = kind.params(opts)
    calib = load_calib().get(kind.key, {})
    # 274 是实测出来的常量：按键那一帧 → 礼物生成那一帧，固定差 274 步
    # （= 137 个画面帧，每帧 RNG 走 2 步）。别再从 0 摸起。
    lead = args.lead if args.lead is not None else calib.get("lead", 274)
    # hold 用短的：0.12 秒会跨十帧，游戏在哪一帧认下这次按键变得不确定；
    # 0.05 秒只压两三帧，触发帧稳定得多（实测 0.12 抖 ±4 帧，0.05 命中 0 误差）。
    hold = args.hold if args.hold is not None else calib.get("hold", 0.05)
    if args.keys:
        keys = [k.strip().upper() for k in args.keys.split(",") if k.strip()]
    else:
        keys = [k.strip().upper()
                for k in calib.get("keys", "A").split(",") if k.strip()]

    tid, sid = emu.tid_sid()
    tsv_, trv_ = tsv(tid, sid), trv(tid, sid)
    print("TID/SID   %d/%d   TSV %d  TRV %d" % (tid, sid, tsv_, trv_))
    print("键位      %s   lead=%d 帧" % (" → ".join(keys), lead))

    tries = max(1, args.tries)
    off = (anchor.load() or {}).get("frame_offset", 0)
    # 用户填的是「列点表里看到的帧号」，内部一律换算回锚点口径。
    target = args.adv - off if args.adv is not None else None
    def T(t):
        return t + off
    tried_leads = {lead}          # 已经试过的按键提前量（见下面的回补逻辑）

    for attempt in range(1, tries + 1):
        # ---- 1. 现场定位：一律对齐到同一份锚点，绝不重写它 ----
        #
        # 载入存档后读 RNG 的时刻会抖十几帧，所以「用读到的瞬间当帧 0」
        # 每次都会得到不同的基准 —— 上一轮 list 列出来的第 2210 帧，
        # 这一轮就变成另一只了。锚点存的是完整 MT 状态，只能靠状态比对
        # 把当前实时状态换算成「相对锚点的第几帧」，帧号才跨轮次有效。
        a = anchor.load()
        _progress(8, "第 %d 轮：读现场" % attempt)
        if args.load is not None:
            emu.load_state(args.load)
            time.sleep(args.settle)
        live = emu.mt_state()

        cur = None
        if a is not None:
            base = a["state"]
            tid, sid = a["tid"], a["sid"]
            tsv_, trv_ = tsv(tid, sid), trv(tid, sid)
            cur = bridge.locate_offset(base, live)
        if cur is None:
            raise SystemExit(
                "接不上锚点。帧号是以列点那一刻为 0 的，偷偷重建会让刚列的点全失效。\n"
                "    先重新点一次「列闪光点」，再点「获取」。")
        if target is not None and cur > target:
            print("⚠ 当前已在第 %d 帧，超过目标 %d，重新挑最近的一个闪点。"
                  % (cur + off, T(target)))
            target = None

        # ---- 2. 定目标帧 ----
        if target is None:
            hit = kind.first_shiny(base, args.frames, tsv_, trv_, opts,
                                   start_frame=_align(cur + args.gap_frames),
                                   step=getattr(args, "step", STEP))
            if hit is None:
                print("从第 %d 帧往后 %d 帧内没有闪光点。加大 --frames。"
                      % (cur, args.frames))
                return 1
            target = hit.frame
            print("  目标改为     第 %d 帧（可达帧里的第一个闪光点）" % T(target))
        expect = kind.at(base, target, tsv_, trv_, opts)

        # 读档之后 RNG 一直在走，如果 settle 太久，还没等到按键点就已经越过去了。
        # 这时候硬按只会白费一轮，直接说清楚（gen3 那边是重新挑点，但面板点的是
        # 指定的那只，偷偷换点更糟）。
        # 按键点本身也要对齐到偶数帧：RNG 只会停在偶数帧上，命令在奇数帧
        # 等于把自己往 +1 帧推，永远差一点。
        wait_at = target - lead
        if cur > wait_at:
            print("⚠ 读档后在 %d 帧，已经越过按键点（目标 %d − lead %d = %d）。"
                  % (cur + off, T(target), lead, wait_at + off))
            print("  把「读档后等几秒」调小（例如 2～3），或者重新列一次点。")
            return 1

        rng_rate, _w, _r = bridge.rate(emu, 0.4)
        print("\n[第 %d/%d 轮] 当前 %d 帧  目标 %d 帧  在 %d 帧按键"
              % (attempt, tries, cur + off, T(target), wait_at + off))
        print("  应该出     PID %08X EC %08X 个体 %s %s %s"
              % (expect.pid, expect.ec, "/".join(map(str, expect.ivs)),
                 NATURES[expect.nature], "★闪光" if expect.shiny else "普通"))
        if rng_rate and wait_at > cur:
            print("  预计等     %.0f 秒（%.1f 帧/秒）"
                  % ((wait_at - cur) / rng_rate, rng_rate))

        # ---- 3. 按之前那只（只认「按完新出现的」）----
        before = pokes.read_at(emu, args.addr)
        before_key = (before["ec"], before["pid"]) if before else None

        _REPORTER.got(T(target), trying=True)

        # ---- 4. 等到那一帧再按键 ----
        ok, press_frame = _wait_and_press(emu, live, cur, wait_at, args.timeout,
                                          keys, hold, args.gap, args.wait)
        if not ok:
            print("⚠ 等帧超时（停在第 %d 帧）。场景太慢就加 --timeout。" % press_frame)
            return 1

        # ---- 5. 读内存里的 PK6（不靠截图）----
        _progress(88, "读内存里的 PK6")
        got = None
        t0 = time.time()
        while time.time() - t0 < args.wait_pkm:
            p = pokes.read_at(emu, args.addr)
            if p and (p["ec"], p["pid"]) != before_key:
                got = p
                break
            time.sleep(0.15)
        if got is None:
            print("\n⚠ 没读到新的 PK6（0x%08X 还是老样子）。" % args.addr)
            print("  多半是最后一下 A 没被接受，先跑 probe 看看按键有没有被吃掉：")
            print("  python -m shinyrng.titles.xy probe --load %s"
                  % (args.load if args.load is not None else "?"))
            return 1

        shiny = pokes.shiny_of(got["pid"], got["tid"], got["sid"])
        print("\n  拿到       0x%08X  %s" % (got["addr"], got.get("nickname") or ""))
        print("  EC/PID     %08X / %08X" % (got["ec"], got["pid"]))
        print("  个体       %s   性格 %s"
              % ("/".join(map(str, got["ivs"])), NATURES[got["nature"]]))
        print("  OT         %s  %d/%d  (PSV %d / TSV %d)"
              % (got["ot_name"], got["tid"], got["sid"],
                 pokes.psv_of(got["pid"]), tsv_))
        print("  判定       %s" % ("★ 闪光" if shiny else "普通"))
        _REPORTER.got(T(target), got=bool(shiny))

        # ---- 6. 反查 EC：它到底是第几帧出的 ----
        found = search.locate(base, max(0, press_frame - 60), args.window,
                              params, tsv_, trv_, ec=got["ec"])
        if found is None:
            print("\n⚠ 这个 EC 在按键前后 %d 帧里都对不上（本轮作废，继续下一轮）。"
                  % args.window)
            print("  EC 是按下之后第一个从 RNG 取的数，对不上就说明这颗 RNG 还不是它。")
            continue

        anchor.set_meta("reach_parity", found.frame % 2)
        err = found.frame - target
        # 这一轮实测出来的「命令在第 X 帧按键 → 第 Y 帧生成」的偏移。
        # gen3 的 `steps += T - adv3` 等价于这个：不累加误差，直接按量出来的
        # 偏移重算按键点。累加（lead + err）会把轮询延迟和主机侧按键抖动一起
        # 叠进去，274 → 276 → 274 来回跳，永远收敛不了。
        # 参照点用 wait_at 而不是 press_frame：下一轮我们下的还是 wait_at，
        # 轮询晚读到的那一两帧本来就该算进偏移里。
        delta = found.frame - wait_at
        print("\n  反查       实际第 %d 帧（目标 %d，误差 %+d）"
              % (T(found.frame), T(target), err))
        print("  实测偏移   命令 %d 帧按 → 实读 %d 帧 → 生成 %d 帧（%+d 帧）"
              % (T(wait_at), T(press_frame), T(found.frame), delta))
        if err == 0:
            save_calib({**load_calib(),
                        kind.key: {"lead": lead, "keys": ",".join(keys),
                                   "hold": hold}})
            if shiny:
                print("\n★ 命中目标帧，而且是闪光。收工。")
                return 0
            print("\n  帧号对了但不闪 —— 检查 --tid/--sid 和闪光判定参数。")
            return 1

        # 把下一个按键点放到「目标 − 实测偏移」上。
        # 已经试过的值就顺延到邻近的 ±1…±4：主机侧那次 UDP 按下到底落在哪一帧
        # 本身就有 ±1 帧的抖动，把窗口扫一遍总有一发能踩准。
        want = max(0, delta)
        if want in tried_leads:
            for d in (1, -1, 2, -2, 3, -3, 4, -4):
                if want + d >= 0 and (want + d) not in tried_leads:
                    want += d
                    break
        tried_leads.add(want)
        moved = "偏移重算" if abs(want - delta) < 1e-9 else "窗口顺延 %+d" % (want - delta)
        print("  → 下一轮按键点 %d 帧（lead %d → %d，%s），重来"
              % (T(target - want), lead, want, moved))
        lead = want
        save_calib({**load_calib(),
                    kind.key: {"lead": lead, "keys": ",".join(keys),
                               "hold": hold}})

    print("\n试了 %d 轮还是没命中（最后一轮 lead=%d）。" % (tries, lead))
    print("  说明：每一轮都读了存档、等到了目标帧前 %d 帧才按 A，" % lead)
    print("  但主机侧按下到底落在哪一帧有 ±1 帧抖动，还没踩准。")
    print("  可以：加 --tries 多扫几轮，或 --hold 0.05 让按键只压一两帧。")
    return 1


# ---------------------------------------------------------------- main

def _gen3_style(argv):
    """允许 gen3 那种写法：`rng6.py gift` / `rng6.py gift 1234`。

    把 `gift` 翻成 `list gift`，`gift 1234` 翻成 `hunt gift 1234`，
    这样两代工具的肌肉记忆是一致的。
    """
    a = list(argv)
    i = 0
    while i < len(a) and a[i].startswith("-"):
        i += 2 if a[i] in ("--seed", "--tid", "--sid") else 1
    if i < len(a) and a[i] in MODES:
        head, rest = a[:i], a[i + 1:]
        num = None
        if rest and not rest[0].startswith("-"):
            try:
                num = int(rest[0])
                rest = rest[1:]
            except ValueError:
                num = None
        cmd = "hunt" if num is not None else "list"
        return head + [cmd, a[i]] + ([str(num)] if num is not None else []) + rest
    return argv


def build_parser():
    # --seed/--tid/--sid 写在子命令前后都认。
    # 子命令用 parents 拿一份；主层用 *_top 的 dest，避免 argparse 在子命令
    # 解析时把主层已解析的值冲成 None（3.13 的 namespace 合并就是这么干的）。
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--seed", default=argparse.SUPPRESS,
                        help="离线种子：一个 32bit 十六进制数（MT19937 seed）")
    common.add_argument("--tid", type=int, default=argparse.SUPPRESS)
    common.add_argument("--sid", type=int, default=argparse.SUPPRESS)

    p = argparse.ArgumentParser(description="Gen6（X/Y）乱数工具")
    p.add_argument("--seed", dest="seed_top", metavar="SEED", default=None,
                   help="离线种子：一个 32bit 十六进制数")
    p.add_argument("--tid", dest="tid_top", type=int, metavar="TID", default=None)
    p.add_argument("--sid", dest="sid_top", type=int, metavar="SID", default=None)
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("state", parents=[common], help="当前 RNG / TID-SID / 推进速度")
    sp.add_argument("--mode", choices=MODES, default=None, help="顺带看这个类型的默认参数")

    sub.add_parser("watch", help="实时看帧号")
    sub.add_parser("types", help="列出所有类型")
    sub.add_parser("play", help="只启动模拟器和游戏窗口，不读档不按键")

    sp = sub.add_parser("pokes", help="把内存里的宝可梦解出来（判定闪光的唯一可信来源）")
    sp.add_argument("--lo", type=lambda s: int(s, 0), default=pokes.SCAN_LO)
    sp.add_argument("--hi", type=lambda s: int(s, 0), default=pokes.SCAN_HI)

    sp = sub.add_parser("probe", help="按键探查：报 RNG 增量 + 画面变化（进场景先跑）")
    sp.add_argument("--load", type=int, default=None, help="先加载即时存档 slot")
    sp.add_argument("--close", action="store_true", help="跑完关掉模拟器")
    sp.add_argument("--settle", type=float, default=2.0, help="载入后等画面稳定几秒")
    sp.add_argument("--keys", default="A", help="要试的按键，逗号分隔，如 A,B,RIGHT")
    sp.add_argument("--hold", type=float, default=0.12, help="每次按住多久")
    sp.add_argument("--wait", type=float, default=1.2, help="每次按键后等几秒再取样")
    sp.add_argument("--rate-time", type=float, default=1.5, help="空转测速采样时长")
    sp.add_argument("--dir", default=None, help="截图目录（默认 _shots）")

    for name in ("list", "dump", "hunt"):
        sp = sub.add_parser(name, parents=[common])
        sp.add_argument("mode", choices=MODES)
        if name in ("dump", "hunt"):
            sp.add_argument("adv", type=int, nargs="?",
                            help="目标帧；hunt 省略时取最近的闪光点")
        sp.add_argument("--frames", type=int, default=5000, help="往后扫多少帧")
        sp.add_argument("--limit", type=int, default=30, help="最多列几条")
        sp.add_argument("--step", type=int, default=STEP,
                        help="帧步长（默认 1 = 逐帧；只用于离线研究，"
                             "抓取时不要调大）")
        if name == "list":
            sp.add_argument("--reanchor", action="store_true",
                            help="强制重建锚点（换存档/换游戏后才需要；"
                                 "平时重建会让闪光点全变）")
        sp.add_argument("--no-iv3", action="store_true", help="定点也不要 3 项保底")
        sp.add_argument("--charm", action="store_true", help="有闪耀护符（PID 最多摇 3 次）")
        sp.add_argument("--sync", type=int, default=None, help="同步性格 0-24")
        sp.add_argument("--ha", action="store_true", help="野生：带隐藏特性判定")
        # X/Y 的礼物大多是御三家 / 赠品，87.5% 雄（比例字节 31 = 12.5% 雌）。
        # 原来的 254 是「无性别 / 固定」，会把所有礼物都算成雌的。
        sp.add_argument("--gender-ratio", type=int, default=31,
                        help="雌性比例字节：31=87.5%%雄（御三家默认），"
                             "127=1:1，255=固定雄，0=固定雌，254=无性别")
        sp.add_argument("--ability", type=int, default=0)
        sp.add_argument("--close", action="store_true",
                        help="跑完关掉模拟器（面板勾「跑完关模拟器」时用）")
        if name == "list":
            sp.add_argument("--load", type=int, default=None,
                            help="先加载即时存档 slot，再列点")
            sp.add_argument("--settle", type=float, default=2.0)
        if name == "hunt":
            sp.add_argument("--load", type=int, default=None,
                            help="先加载即时存档 slot（正式备战时用）")
            sp.add_argument("--settle", type=float, default=2.0)
            sp.add_argument("--keys", default=None,
                            help="到帧后依次按的键，逗号分隔（确认框那种用 A,A）")
            sp.add_argument("--gap", type=float, default=0.6, help="两下按键之间隔多久")
            sp.add_argument("--wait", type=float, default=1.5, help="最后一下按完等多久")
            sp.add_argument("--wait-pkm", type=float, default=8.0,
                            help="按完最多等多久读 PK6")
            sp.add_argument("--lead", type=int, default=None,
                            help="按键提前量（默认读 .calib.json，首次 0）")
            sp.add_argument("--window", type=int, default=1600,
                            help="反查 EC 的窗口（帧）")
            sp.add_argument("--tries", type=int, default=10,
                            help="对不上时最多重试几轮（gen3 是每个点 5 次，"
                                 "gen6 一轮更慢，默认 10 轮把 ±4 帧窗口扫完）")
            sp.add_argument("--gap-frames", type=int, default=250,
                            help="重载后至少隔多少帧才挑目标（留出反应时间）")
            sp.add_argument("--addr", type=lambda s: int(s, 0), default=pokes.ADDR_GIFT,
                            help="读 PK6 的地址（默认那只礼物存放点）")
            sp.add_argument("--force", action="store_true", help="（兼容旧参数，无用）")
            sp.add_argument("--hold", type=float, default=None,
                            help="按住多久（默认读 .calib.json，首次 0.05）")
            sp.add_argument("--timeout", type=float, default=600.0)
            sp.add_argument("--shot", default=None)
    return p


# ── 单任务锁 ──────────────────────────────────────────────────
# 锚点和标定写在同一个 .anchor.json / .calib.json 里，两个任务同时跑会互相
# 覆盖（一边 list 重建锚点、一边 hunt 改 lead），帧号全乱。面板本来就是一次
# 一个任务，这里再加一道保险。
RUN_LOCK = str(paths.var("xy.run.lock"))


def _pid_alive(pid):
    try:
        out = subprocess.run(["tasklist", "/FI", "PID eq %d" % pid],
                             capture_output=True, text=True, timeout=5).stdout
        return str(pid) in out
    except Exception:
        return False


class _RunLock:
    def acquire(self):
        for _ in range(2):
            try:
                with open(RUN_LOCK, encoding="utf-8") as f:
                    pid = int(f.read().strip())
            except (OSError, ValueError):
                pid = 0
            if not pid or not _pid_alive(pid):
                try:
                    os.remove(RUN_LOCK)
                except OSError:
                    pass
                break
            raise SystemExit(
                "已有另一个任务在跑（PID %d）。锚点/标定是共用的，"
                "并发会互相踩坏。\n"
                "    等它结束再点；如果它已经退出了，删掉 gen6/.run.lock。" % pid)
        fd = os.open(RUN_LOCK, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        os.write(fd, str(os.getpid()).encode("ascii"))
        os.close(fd)
        self.own = True

    def release(self):
        if getattr(self, "own", False):
            try:
                os.remove(RUN_LOCK)
            except OSError:
                pass


def _single_task(fn):
    @functools.wraps(fn)
    def wrap(args):
        lock = _RunLock()
        lock.acquire()
        try:
            return fn(args)
        finally:
            lock.release()
    return wrap


cmd_list = _single_task(cmd_list)
cmd_hunt = _single_task(cmd_hunt)


def main(argv=None):
    if argv is None:
        argv = sys.argv[1:]
    args = build_parser().parse_args(_gen3_style(argv))
    # 把主层（写在子命令前面）的 --seed/--tid/--sid 合到子命令那份上
    for name in ("seed", "tid", "sid"):
        if getattr(args, name, None) is None:
            top = getattr(args, name + "_top", None)
            if top is not None:
                setattr(args, name, top)
        if not hasattr(args, name):
            setattr(args, name, None)
    fn = {
        "state": cmd_state,
        "play": cmd_play,
        "watch": cmd_watch,
        "types": cmd_types,
        "pokes": cmd_pokes,
        "probe": cmd_probe,
        "list": cmd_list,
        "dump": cmd_dump,
        "hunt": cmd_hunt,
    }[args.cmd]
    try:
        return fn(args)
    finally:
        # 收尾顺序：先关模拟器（面板勾了才关），最后把进度条推满，
        # 免得用户以为「进度停在 90% 是卡住了」。
        if getattr(args, "close", False):
            launcher.close()
        _progress(100, "完成")