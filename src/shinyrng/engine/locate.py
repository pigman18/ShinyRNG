"""locate.py — 锚点定位：把「现在」换算成「相对锚点第几帧」。

两代的定位机制完全不同，所以这里只收**共用的那部分**：

    locate_offset(ref, live)   —— 纯状态比对，双向找偏移，可为负。
                                  这是 Gen6 的基石；Gen3 的 advance 是绝对量
                                  （种子 0x02020000 起算），不需要锚点，
                                  但它反查「这个 PID 在第几步」用的是同一个思路。

    resolve_anchor(...)        —— 锚点「沿用 / 重建 / 报错」三态决策。
                                  这是**策略**，两代都该遵守同一条规矩：
                                  锚点一旦建好就绝不偷偷重建。

★ 为什么锚点不能重建：帧号是相对于锚点的，重建一次整张表就全变
  （同一份即时存档会列出完全不同的闪光点）。读档后立刻读到的 MT 下标
  本身会抖 ±20 步，拿「这次读到的瞬间」当新锚点就是漂移的源头。
"""
from __future__ import annotations

from typing import Callable


def locate_offset(ref, live, span: int = 50000) -> int | None:
    """把 live 定位成「相对参考状态 ref 的帧偏移」，可以是负数。

    载入同一份即时存档后，RNG 一定落在同一条序列上（存档里存着 RNG 状态），
    所以 ref 和 live 必然同源，差别只在「谁在前」。读状态的时刻会抖 ±十几帧，
    靠时间戳根本对不准，但靠状态本身比对是精确整数帧。

      · 先假设 live 在后：从 ref 往后找 live，得正偏移；
      · 找不到再假设 live 在前：从 live 往后找 ref，得负偏移。

    两个方向都找不到才算断链（换过存档 / 跑太远）。
    """
    if ref.same(live):
        return 0
    cur = ref.clone()
    for n in range(1, span + 1):
        cur.next_uint()
        if cur.same(live):
            return n
    cur = live.clone()
    for n in range(1, span + 1):
        cur.next_uint()
        if cur.same(ref):
            return -n
    return None


# 三态决策的返回值
REUSE = "reuse"
NEW = "new"
REBUILT = "rebuilt"


def resolve_anchor(*, anchor, live, reanchor: bool = False,
                   search: int = 50000, tolerance: int = 200000,
                   save: Callable | None = None,
                   locate: Callable = locate_offset) -> tuple:
    """决定这次用哪个锚点。

    参数：
        anchor     旧的锚点 dict（`{"state": MT, "tid": .., "sid": .., ...}`）或 None
        live       这次读到的现场状态
        reanchor   用户显式要求重建（`--reanchor`）
        search     状态比对的搜索范围（默认 5 万帧，超出就当断链）
        tolerance  容忍的最大偏移（默认 20 万帧）；**超出就报错而不是重建**
        save       重建时怎么落盘（`save(state, tid, sid, ...)`），None 表示不落盘
        locate     定位函数，默认本模块的 locate_offset

    ★ search 与 tolerance 是两个量，别混：
      `search` 决定「能不能在同一条序列上找到」，找不到 = 断链（换存档/跑太远）→ 重建；
      `tolerance` 决定「找到了但差太远」，这时**必须报错让人确认**，
      因为「能找到」说明还是同一份序列，重建会把整张表换掉。

    返回 `(base, cur, action, off)`：
        base    要用的锚点状态
        cur     当前帧号（相对 base）
        action  REUSE / NEW / REBUILT
        off     定位到的偏移（NEW 时为 None）
    """
    off = locate(anchor["state"], live, search) if anchor is not None else None

    if anchor is not None and off is not None and abs(off) <= tolerance:
        return anchor["state"], off, REUSE, off

    if reanchor or anchor is None or off is None:
        action = NEW if anchor is None else REBUILT
        return live, 0, action, off

    raise SystemExit(
        "对不上锚点（差 %d 帧）。为了不让闪光点乱变，脚本不会偷偷重建。\n"
        "    确认还是同一份即时存档后，加 --reanchor 明确重建。" % off)
