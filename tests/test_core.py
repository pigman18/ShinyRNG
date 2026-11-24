"""core.lcg / core.method 的向量测试。

基准值是用旧版 `gen3/cli.py` 的 method1 跑出来的（同一份实现），
所以这组断言的作用是「搬迁过程没有把算术改坏」，不是「算法正确」。
算法本身靠和 PokeFinder 对表。
"""
from __future__ import annotations

import pytest

from shinyrng.core.lcg import distance, step
from shinyrng.core.method import method1
from shinyrng.core.shiny import ivs_from_u32, shiny_of

TID, SID = 43210, 54321
ORIGIN = 0x02020000

# adv, pid, ivs(HP/攻/防/特攻/特防/速), nature, shiny —— 旧实现跑出来的
VECTORS = [
    (0,      0xF05076DA, [27, 14, 13, 20, 18, 14], 21, 0),
    (1,      0x35DBF050, [18, 14, 20, 6, 28, 5],    2, 0),
    (2,      0x51D235DB, [28, 5, 6, 1, 30, 5],     18, 0),
    (100,    0xF99BF0A8, [29, 4, 17, 25, 8, 5],    22, 0),
    (1000,   0x8ED994CF, [6, 14, 21, 12, 11, 27],   4, 0),
    (5000,   0x156C7403, [0, 24, 15, 29, 3, 3],    23, 0),
    (12345,  0x75DE2734, [12, 23, 14, 12, 12, 24],  0, 0),
    (60000,  0xCE9B8646, [6, 12, 25, 5, 18, 17],    0, 0),
    (100000, 0x52EA60C3, [25, 26, 18, 19, 20, 19],  7, 0),
]


@pytest.mark.parametrize("adv,pid,ivs,nature,shiny", VECTORS)
def test_method1_vectors(adv, pid, ivs, nature, shiny):
    r = method1(ORIGIN, adv, TID, SID)
    assert r["pid"] == pid
    assert list(r["ivs"]) == ivs
    assert r["nature"] == nature
    assert r["shiny"] == shiny


def test_step_matches_naive():
    seed = 0x02020000
    naive = seed
    for n in (1, 2, 3, 17, 100, 999):
        naive = seed
        for _ in range(n):
            naive = (naive * 0x41C64E6D + 0x6073) & 0xFFFFFFFF
        assert step(seed, n) == naive


def test_distance_inverts_step():
    seed = 0x02020000
    for n in (0, 1, 7, 1234, 65536):
        assert distance(seed, step(seed, n)) == n


def test_shiny_thresholds():
    # TSV == PSV → 方块闪
    assert shiny_of(0x00000000, 0, 0) == 2
    # 差 1..7 → 星闪
    assert shiny_of(0x00010000, 0, 0) == 1
    assert shiny_of(0x00070000, 0, 0) == 1
    # 差 8 就不是闪
    assert shiny_of(0x00080000, 0, 0) == 0


def test_ivs_layout_order():
    # iv1 低 15 位 = HP/攻/防 三项各 31；iv2 低 16 位 = 速/特防 + 特攻
    assert ivs_from_u32(0x7FFF, 0xFFFF) == (31, 31, 31, 31, 31, 31)
    # 只置 iv1 最低 5 位 → 只有 HP 是 31
    assert ivs_from_u32(0x1F, 0x0000) == (31, 0, 0, 0, 0, 0)
