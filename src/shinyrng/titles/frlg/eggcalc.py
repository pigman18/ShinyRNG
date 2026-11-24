"""eggcalc.py — 火红/叶绿培育屋：领取帧的闪光点搜索。

机制（pokefirered src/daycare.c / FourIsland scripts.inc，逐行核对过）：
    生成帧  offspringPersonality = Random()%0xFFFE+1        → PID 低 16 位
    领取帧  personality = offspringPersonality | (Random()<<16)  → PID 高 16 位
    然后 CreateMon(..., USE_RANDOM_IVS, ...) 出个体值（3 项遗传自父母）

所以只要手里已经有一枚蛋（低 16 位固定），闪光完全由「领取帧那一次 Random()」
决定：high ^ low ^ SID ^ TID < 8 ⇒ high 只有 8 个可能值。
这就是为什么列闪光点只需要扫领取帧，不需要碰生成帧。

注意：PID 高半与闪光与 method 无关；个体值受 method 影响（Normal/Split/...），
本模块按 PokeFinder 的 RSFRLGBred(Normal) 算，列出个体仅供参考，落地时要校准。
"""
from __future__ import annotations

MASK = 0xFFFFFFFF
MULT, ADD = 0x41C64E6D, 0x6073


def step(seed: int, n: int = 1) -> int:
    for _ in range(n):
        seed = (seed * MULT + ADD) & MASK
    return seed


def ushort(seed: int) -> int:
    """一次 Random()：先推进 LCG，再取高 16 位。"""
    return (step(seed, 1) >> 16) & 0xFFFF


def rand_at(seed0: int, adv: int) -> int:
    """从 seed0 往前 adv 次后那一次 Random() 的返回值。"""
    return (step(seed0, adv + 1) >> 16) & 0xFFFF


def shiny_highs(low: int, tid: int, sid: int) -> set[int]:
    """能和这个 low 组成闪光的 8 个 high（16 位）。"""
    base = (tid ^ sid ^ low) & 0xFFFF
    return {(base ^ r) & 0xFFFF for r in range(8)}


def shiny_value(pid: int, tid: int, sid: int) -> int:
    return ((pid >> 16) ^ (pid & 0xFFFF) ^ sid ^ tid) & 0xFFFF


def shiny_kind(pid: int, tid: int, sid: int) -> int:
    """0 非闪 / 1 ★ 普通闪 / 2 ■ 方块闪（和 rng.shiny_of 完全一致）。"""
    v = shiny_value(pid, tid, sid)
    return 2 if v == 0 else (1 if v < 8 else 0)


NATURES = [
    "勤奋", "怕寂寞", "勇敢", "固执", "顽皮", "大胆", "坦率", "悠闲", "淘气", "乐天",
    "慎重", "浮躁", "认真", "内向", "害羞", "温顺", "冷静", "温和", "害羞", "马虎",
    "安静", "狂妄", "懒散", "爽朗", "天真", "保守", "稳重", "胆小", "急躁", "开朗",
]
# 第三代性格表（PID%25）；按 rng.py 的 NATURES 为准，这里只在没传时兜底

# PokeFinder RSFRLGBred(Normal)：高半之后跳 1 次取 iv1，再跳 0 次取 iv2，
# 再跳 1 次开始 inh(6/5/4) 与 par(2/2/2)。
IV1_SKIP, IV2_SKIP, INH_SKIP = 1, 0, 1
# 个体顺序统一按游戏自然序（也和 pokes.py 一致）：HP/攻/防/速/特攻/特防
# 注意 PokeFinder 内部数组是 HP/攻/防/特攻/特防/速，所以它要一张 order 表转换；
# 我们直接用自然序，遗传时就不需要那张表了。


def pickup_ivs(seed0: int, adv: int, parents: list[list[int]] | None = None) -> tuple[list[int], list[int]]:
    """从领取帧算 6 项个体 + 每项来自哪个父母（0=随机，1/2=父/母）。

    FRLG 的遗传是「删值不删索引」：依次从 [0..5] 里挑 6/5/4，取走后把后面的往前挪。
    """
    s = step(seed0, adv + 1)                 # 高半那次 Random() 之后
    s = step(s, IV1_SKIP + 1)
    iv1 = (s >> 16) & 0xFFFF
    s = step(s, IV2_SKIP + 1)
    iv2 = (s >> 16) & 0xFFFF
    ivs = [iv1 & 31, (iv1 >> 5) & 31, (iv1 >> 10) & 31,
           iv2 & 31, (iv2 >> 5) & 31, (iv2 >> 10) & 31]
    inh_from = [0] * 6

    s = step(s, INH_SKIP)
    available = list(range(6))
    for k, (choices, parent_skip) in enumerate(((6, 0), (5, 0), (4, 0))):
        s = step(s, 1)
        pick = ((s >> 16) & 0xFFFF) % choices
        stat = available.pop(pick)
        s = step(s, 1)
        par = ((s >> 16) & 0xFFFF) % 2
        if parents:
            ivs[stat] = parents[par][stat]
            inh_from[stat] = par + 1
    return ivs, inh_from


def pickup_ivs_from(after_high: int, parents: list[list[int]] | None = None) -> tuple[list[int], list[int]]:
    """after_high = 高半那次 Random() 之后的 32 位种子。"""
    s = step(after_high, IV1_SKIP + 1)
    iv1 = (s >> 16) & 0xFFFF
    s = step(s, IV2_SKIP + 1)
    iv2 = (s >> 16) & 0xFFFF
    ivs = [iv1 & 31, (iv1 >> 5) & 31, (iv1 >> 10) & 31,
           iv2 & 31, (iv2 >> 5) & 31, (iv2 >> 10) & 31]
    inh_from = [0] * 6
    s = step(s, INH_SKIP)
    available = list(range(6))
    for choices in (6, 5, 4):
        s = step(s, 1)
        pick = ((s >> 16) & 0xFFFF) % choices
        stat = available.pop(pick)
        s = step(s, 1)
        par = ((s >> 16) & 0xFFFF) % 2
        if parents:
            ivs[stat] = parents[par][stat]
            inh_from[stat] = par + 1
    return ivs, inh_from


def find_shiny(seed0: int, low: int, tid: int, sid: int, max_adv: int,
               parents: list[list[int]] | None = None,
               natures: list[str] | None = None) -> list[dict]:
    """扫 [0, max_adv] 的领取帧，列出能组成闪光的那些。

    seed0 = 停在「请好好照顾它」那一刻的 32 位种子。
    adv   = 从这一刻起再走多少次 LCG 后按 A（loadarmseed 用的就是这个数）。
    """
    want = shiny_highs(low, tid, sid)
    out = []
    # ★ 必须增量推进 LCG。每帧都从 seed0 重算 step(seed0, adv) 是 O(N^2)，
    #   20 万帧要跑几分钟；增量是 O(N)，0.2 秒。
    s = seed0
    for adv in range(max_adv + 1):
        s = step(s, 1)
        high = (s >> 16) & 0xFFFF
        if high not in want:
            continue
        pid = (high << 16) | low
        ivs, inh = pickup_ivs_from(s, parents)
        name = (natures or NATURES)[pid % 25]
        out.append({
            "adv": adv,
            "pid": f"{pid:08X}",
            "nature": name,
            "shiny": shiny_kind(pid, tid, sid),
            "ivs": ivs,
            "inh": inh,
            "low": low,
            "high": high,
        })
    return out


if __name__ == "__main__":
    import json
    # 自检：随机给个种子，验证所有列出的帧都真的闪光
    s0, low, tid, sid = 0x12345678, 0x42D9, 38600, 2928
    rows = find_shiny(s0, low, tid, sid, 200000)
    print("候选", len(rows))
    for r in rows[:4]:
        print(" ", r["adv"], r["pid"], r["nature"], r["ivs"],
              shiny_value(int(r["pid"], 16), tid, sid))
    assert all(shiny_value(int(r["pid"], 16), tid, sid) < 8 for r in rows)
    print("自检通过")
