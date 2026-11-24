"""Gen3 LCG —— 火红 / 叶绿 / 宝石一代的乱数内核。

每次 RNG 调用走一步：`seed = seed * 0x41C64E6D + 0x6073 (mod 2^32)`，
取高 16 位作为这一次的随机数。

`step` 用 32 个「跳转项」做二进制幂，跳 n 步是 O(log n)；`distance` 反过来，
给两个种子求相差多少步 —— 反查「这个 PID 在第几步」就是靠它。

口径：`adv` 是**步**，不是画面帧。这块地图实测 1.11 步/帧，另有约 10% 的步
永远不是帧落点（那几帧一次走 3/5/7/9 步）。别把两者混为一谈。
"""
from __future__ import annotations

MULT, ADD, MASK = 0x41C64E6D, 0x6073, 0xFFFFFFFF

# 跳转表：_JT[i] = (MULT^(2^i), ADD·(MULT^(2^i)-1)/(MULT-1))
_JT: list[tuple[int, int]] = [(MULT, ADD)]
for _ in range(31):
    _m, _a = _JT[-1]
    _JT.append(((_m * _m) & MASK, (_m * _a + _a) & MASK))
del _m, _a


def step(seed: int, n: int = 1) -> int:
    """把种子往后推 n 步。"""
    i = 0
    while n:
        if n & 1:
            m, a = _JT[i]
            seed = (seed * m + a) & MASK
        n >>= 1
        i += 1
    return seed


def distance(a: int, b: int) -> int:
    """从 a 走多少步能到 b（假设 b 在 a 的下游）。"""
    dist = 0
    for i in range(32):
        if (a ^ b) & (1 << i):
            m, ad = _JT[i]
            a = (a * m + ad) & MASK
            dist |= 1 << i
    return dist


def ushort(seed: int) -> int:
    """一次 Random()：先推进，再取高 16 位。"""
    return (step(seed, 1) >> 16) & 0xFFFF
