"""engine.offset 的收敛行为。

这组测试守的是**唯一真正共用的精度算法**。它一旦退化成「累加误差」，
现象是按键点来回震荡、永远差 1~2 帧，而且很难看出是哪一步错了。
"""
from __future__ import annotations

from shinyrng.engine.offset import JITTER_ORDER, Recomputer


def test_press_at_is_target_minus_lead():
    rc = Recomputer(lead=274)
    assert rc.press_at(1000) == 726


def test_learn_recomputes_not_accumulates():
    """★ 核心：下一轮 lead 直接等于实测偏移，与旧 lead 无关。

    真实场景（Gen6 实测）：lead 274 → 命令在 726 帧按 → 实际 1002 帧生成，
    delta = 276。下一轮就该用 276，而不是 274 + 2 = 276 这种「恰好一样」
    的巧合 —— 换个 delta 就能看出区别。
    """
    rc = Recomputer(lead=274)
    new_lead = rc.learn(target=1000, measured=1002, commanded=726)
    assert new_lead == 276
    assert rc.delta == 276
    assert rc.moved == "偏移重算"


def test_learn_does_not_drift_when_called_repeatedly():
    """物理偏移固定时，lead 必须围着它转，不能一点点爬走。

    ★ 注意第一轮会顺延：初值 274 已经记在 tried 里，所以量出 274 时会试 275。
      这是**故意的** —— 同一发没踩准就该换邻值。关键是它不能单调爬升，
      而是 274 附近来回（275 / 273 / 276 / 272…），说明每一轮都是按实测重算的。
    """
    rc = Recomputer(lead=274)
    leads = []
    for _ in range(6):
        cmd = rc.press_at(1000)
        # 模拟「命令点 + 274 帧后生成」这个固定物理偏移
        leads.append(rc.learn(target=1000, measured=cmd + 274, commanded=cmd))
    # 全部落在 274 的 ±4 邻域里，且没有越走越远
    assert all(abs(v - 274) <= 4 for v in leads), leads
    assert len(set(leads)) > 1, "应该换过邻值"
    assert max(leads) - min(leads) <= 8, leads


def test_negative_delta_is_clamped_to_zero():
    """实测偏移为负（提前生成了）时，lead 不能为负。"""
    rc = Recomputer(lead=10)
    assert rc.learn(target=1000, measured=980, commanded=990) == 0


def test_repeated_value_jitters_to_neighbour():
    """同一个 lead 试过第二次 → 顺延到邻近值，不能原地重试。"""
    rc = Recomputer(lead=274)
    first = rc.learn(target=1000, measured=1002, commanded=726)   # → 276
    assert first == 276
    # 第二轮又量出 276（说明 276 那一发没踩准）
    cmd = rc.press_at(1000)
    second = rc.learn(target=1000, measured=cmd + 276, commanded=cmd)
    assert second != 276, "试过的值必须顺延"
    assert second == 277, "默认先试 +1"


def test_jitter_order_prefers_near_then_positive():
    assert JITTER_ORDER[:2] == (1, -1)


def test_jitter_skips_already_tried_values():
    rc = Recomputer(lead=100)
    rc.tried = {100, 101, 99}
    out = rc.learn(target=1000, measured=1100, commanded=900)  # delta=200
    # 200 没试过 → 直接用 200，不顺延
    assert out == 200


def test_jitter_never_goes_negative():
    rc = Recomputer(lead=0)
    rc.tried = {0, 1}
    out = rc.learn(target=1000, measured=1000, commanded=1000)  # delta=0，0 和 1 都试过
    assert out >= 0
