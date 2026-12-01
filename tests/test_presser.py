"""engine.presser 的接口形状与两个踩过的坑。

这里不连模拟器，只钉住「适配层的职责边界」—— 因为真机上踩到的两个错
都不是逻辑错，而是**把场景知识塞进了通用层**：

    1. `_attempt` 的 steps 是「相对载入点」的步数，不是绝对 advance。
       直接传绝对量会一路跑到三万多步，读回一只完全无关的宝可梦，
       而且 PID 看起来是个正常的八位十六进制，不报错。

    2. 野生场景的按键点还要减 WILD_OFFSET（258），载入后还要加 WILD_WARM（150）
       预热。这些是「这一作这个场景怎么数步」的知识，必须在调用方。
"""
from __future__ import annotations

import pytest

from shinyrng.engine.presser import AzaharPresser, MgbPresser, Presser, make_presser


INITIAL = 0x02020000


class FakeClient:
    """记录收到的命令。

    `base` 是「载入点相对初始种子走了多少步」，`loadarmseed` 回的 seed0
    由它反推（用真的 LCG step，这样 distance() 能算出正好等于 base）。
    """

    def __init__(self, base: int = 5605):
        from shinyrng.core.lcg import step
        self.cmds: list[str] = []
        self.base = base
        self._seed0 = step(INITIAL, base)

    def cmd(self, line: str) -> str:
        self.cmds.append(line)
        if line.startswith("loadarmseed"):
            return "OK seed0=%08X" % self._seed0
        return "OK"

    def state(self) -> dict:
        """`_attempt` 轮询时会调它；给一份「已经走完」的状态让它立刻返回。"""
        return {"seed": "%08X" % self._seed0, "pressed": "1", "missed": "0"}

    def pid(self) -> dict:
        """`_attempt` 按键后读 PID 用。给空表示「没进战斗」。"""
        return {}


class FakeEmu:
    def __init__(self):
        self.calls: list = []

    def load_state(self, slot=1):
        self.calls.append(("load_state", slot))
        return True

    def release(self):
        self.calls.append(("release",))


# ---------------------------------------------------------------- 工厂

def test_make_presser_dispatches_by_game():
    assert isinstance(make_presser(FakeClient(), "gen3", state="s", hold=3,
                                   initial=INITIAL, tid=1, sid=2), MgbPresser)
    assert isinstance(make_presser(FakeEmu(), "gen6", start=None, start_frame=0),
                      AzaharPresser)


def test_make_presser_rejects_unknown_game():
    with pytest.raises(ValueError):
        make_presser(None, "gen9")


# ---------------------------------------------------------------- Mgb

def test_mgb_baseline_reads_last_base():
    c = FakeClient(base=5605)
    p = MgbPresser(c, state="x.ss1", hold=3, initial=INITIAL, tid=1, sid=2)
    assert p.baseline() == 5605


def test_mgb_steps_are_relative_to_baseline(monkeypatch):
    """★ 坑 1：绝对 advance 必须先减去载入点，再减场景偏移。"""
    c = FakeClient(base=5605)
    p = MgbPresser(c, state="x.ss1", hold=3, initial=INITIAL, tid=1, sid=2, k=3)

    seen: dict = {}

    def fake_attempt(client, initial, tid, sid, state, steps, hold, **kw):
        seen["steps"] = steps
        return 0xF7AB6A13, 24800, 25058

    monkeypatch.setattr("shinyrng.titles.frlg.cli._attempt", fake_attempt)

    p.arm_at(25058, offset=258)
    # 25058 - 258 - 5605 = 19195（和真机日志里的 steps=19195 一致）
    assert seen["steps"] == 19195


def test_mgb_warm_adds_to_steps(monkeypatch):
    c = FakeClient(base=5605)
    p = MgbPresser(c, state="x.ss1", hold=3, initial=INITIAL, tid=1, sid=2, k=3)
    seen: dict = {}

    def fake_attempt(client, initial, tid, sid, state, steps, hold, **kw):
        seen["steps"] = steps
        return 1, 2, 3

    monkeypatch.setattr("shinyrng.titles.frlg.cli._attempt", fake_attempt)
    p.arm_at(25058, offset=258, warm=150)
    assert seen["steps"] == 19195 + 150


def test_mgb_read_mon_is_none_before_press():
    p = MgbPresser(FakeClient(), state="s", hold=3, initial=INITIAL, tid=1, sid=2)
    assert p.read_mon() is None


def test_mgb_read_mon_reports_pid_after_press(monkeypatch):
    p = MgbPresser(FakeClient(), state="s", hold=3, initial=INITIAL, tid=1, sid=2)

    monkeypatch.setattr(
        "shinyrng.titles.frlg.cli._attempt",
        lambda *a, **k: (0xF7AB6A13, 24800, 25058))
    p.arm_at(25058, offset=258)
    mon = p.read_mon()
    assert mon["pid"] == 0xF7AB6A13
    assert mon["pid_adv"] == 25058


# ---------------------------------------------------------------- Azahar

def test_azahar_load_delegates_to_emu():
    e = FakeEmu()
    p = AzaharPresser(e, start=None, start_frame=0)
    p.load(2)
    assert ("load_state", 2) in e.calls


def test_azahar_release_is_safe():
    e = FakeEmu()
    AzaharPresser(e, start=None, start_frame=0).release()
    assert ("release",) in e.calls


def test_azahar_carries_start_context():
    """帧号是相对锚点的，所以必须带着起始状态与起始帧。"""
    p = AzaharPresser(FakeEmu(), start="MT", start_frame=1234)
    assert p.start == "MT"
    assert p.start_frame == 1234


# ---------------------------------------------------------------- 协议

def test_both_implement_presser_protocol():
    """结构性子类型：两个实现都该满足 Presser 要求的四个方法。"""
    for cls in (MgbPresser, AzaharPresser):
        for m in ("load", "arm_at", "read_mon", "release"):
            assert hasattr(cls, m), f"{cls.__name__} 缺 {m}"
