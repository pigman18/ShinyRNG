"""engine.locate 的锚点三态与偏移定位。

这组测试钉的是 Gen6 最容易出事的那条规矩：**锚点绝不偷偷重建**。
一旦哪天有人「顺手」在定位失败时自动重建，同一份即时存档就会列出
完全不同的闪光点，而且现象很隐蔽（表变了但没人报错）。
"""
from __future__ import annotations

import pytest

from shinyrng.core.mt import MT
from shinyrng.engine import locate


def _state_after(seed: int, steps: int) -> MT:
    s = MT.from_seed(seed)
    for _ in range(steps):
        s.next_uint()
    return s


# ---------------------------------------------------------------- locate_offset

def test_locate_offset_zero_for_same_state():
    s = _state_after(1234, 0)
    assert locate.locate_offset(s, s) == 0


def test_locate_offset_positive_and_negative():
    a = _state_after(1234, 0)
    b = _state_after(1234, 77)
    assert locate.locate_offset(a, b) == 77
    assert locate.locate_offset(b, a) == -77


def test_locate_offset_none_when_disjoint():
    a = _state_after(1234, 0)
    b = _state_after(4321, 0)          # 不同种子 → 不同序列
    assert locate.locate_offset(a, b, span=50) is None


# ---------------------------------------------------------------- resolve_anchor

def test_no_anchor_is_new():
    live = _state_after(0xCAFE, 0)
    base, cur, action, off = locate.resolve_anchor(anchor=None, live=live)
    assert action == locate.NEW
    assert cur == 0
    assert off is None


def test_reachable_anchor_is_reused():
    live = _state_after(0xCAFE, 0)
    old = _state_after(0xCAFE, 150)
    a = {"state": old, "tid": 1, "sid": 2}
    base, cur, action, off = locate.resolve_anchor(anchor=a, live=live)
    assert action == locate.REUSE
    assert cur == -150                 # 现场在锚点之前，负偏移
    assert base is old


def test_unreachable_anchor_rebuilds():
    """定位不到（换存档 / 跑太远）→ 重建，这是原代码的行为。"""
    live = _state_after(0xBEEF, 0)
    a = {"state": _state_after(0xCAFE, 0), "tid": 1, "sid": 2}
    base, cur, action, off = locate.resolve_anchor(anchor=a, live=live, search=50)
    assert action == locate.REBUILT
    assert cur == 0


def test_offset_beyond_tolerance_refuses_to_rebuild():
    """★ 能找到、但偏移超出容忍范围 → 必须报错，不能重建。

    这是唯一会 SystemExit 的分支：说明多半换了存档，得人来确认。
    """
    live = _state_after(0xCAFE, 500)
    a = {"state": _state_after(0xCAFE, 0), "tid": 1, "sid": 2}
    with pytest.raises(SystemExit) as ei:
        locate.resolve_anchor(anchor=a, live=live, search=1000, tolerance=100)
    assert "reanchor" in str(ei.value)


def test_reanchor_flag_overrides_refusal():
    live = _state_after(0xCAFE, 500)
    a = {"state": _state_after(0xCAFE, 0), "tid": 1, "sid": 2}
    base, cur, action, off = locate.resolve_anchor(
        anchor=a, live=live, search=1000, tolerance=100, reanchor=True)
    assert action == locate.REBUILT
    assert cur == 0
    assert base is live


# ---------------------------------------------------------------- bridge 转发

def test_bridge_still_exports_locate_offset():
    """老调用点 `bridge.locate_offset(...)` 必须还能用。"""
    from shinyrng.emu.azahar import bridge
    a = _state_after(1234, 0)
    b = _state_after(1234, 42)
    assert bridge.locate_offset(a, b) == 42
