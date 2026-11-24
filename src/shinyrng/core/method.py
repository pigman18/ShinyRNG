"""Method 1：定点 / 礼物 / 野生最常用的取数曲线。

从「按下 A 之前的种子」往后推 adv 步，在 adv 处依次取 4 个随机数：

    s1 → PID 高 16 位
    s2 → PID 低 16 位
    s3, s4 → 6 项个体（见 core.shiny.ivs_from_u32）

这是 PokeFinder `StaticGenerator3` 的等价实现，和 PokeFinder 对表时
`adv` 可以直接照抄。

野生遇敌多一层：判定起点上先掷槽位、再抽性格、再反复掷 PID 直到性格匹配
（`WildGenerator3.cpp`），所以野生不能用本函数直接算 —— 那部分在
`titles/frlg/wildgen.py`。
"""
from __future__ import annotations

from .lcg import step
from .shiny import ivs_from_u32, shiny_of


def method1(origin: int, adv: int, tid: int, sid: int) -> dict:
    """origin 走 adv 步后按 Method 1 生成一只。

    返回 {pid, ivs, nature, ability, shiny}；ivs 顺序是 HP/攻/防/特攻/特防/速。
    """
    s = step(origin, adv)
    s1, s2, s3, s4 = step(s, 1), step(s, 2), step(s, 3), step(s, 4)
    pid = (s1 >> 16) | ((s2 >> 16) << 16)
    iv1, iv2 = s3 >> 16, s4 >> 16
    return {
        "pid": pid,
        "ivs": ivs_from_u32(iv1, iv2),
        "nature": pid % 25,
        "ability": pid & 1,
        "shiny": shiny_of(pid, tid, sid),
    }
