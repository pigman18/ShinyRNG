"""presser.py — 定帧按键的适配层。

**这里不合并两代的定帧算法**，只把它们套进同一个接口。理由很实在：

    mGBA 走 Lua，`loadarmseed` 让模拟器**在内部数步数**，按键落在哪一步是
    模拟器自己保证的 —— 帧级精确，误差恒为 0。

    Azahar 没有等价原语，只能「粗等（比对整份 MT 状态）→ 细等（只读 2 字节下标
    高频轮询）→ 到了立刻按」。精度靠轮询速度撑着，剩 ±1 帧抖动靠邻值顺延兜。

这两套机制的失效模式完全不同（前者怕端口/进程，后者怕轮询跟不上），
合成一份等于把两条已经验证过的路径都推翻重写，收益只是少一个文件。

所以：**接口统一，实现各自保留。**

★ 现状：Stage 2 只落接口与两个可用的实现，**主循环仍留在各 title 的 cli.py**。
  三处 frlg 主循环（礼物 / 化石 / 野生）的「命中后要做什么」差别很大
  （化石要截图、野生要读物种+记槽位、礼物要写入库信息），强行收成一个骨架
  会把差异全变成回调参数，反而更难读。等第三作接入、能看出真正的共性时再收。

★★ 一条实测出来的经验：**收敛基准因场景而异，不要统一。**

     野生：基准是「反推出来的判定起点 judge」—— `wild_state` 沿着候选
           advance 反查哪个起点会掷出这个 PID，`gap = T - judge`。
           用 PID 落点当基准会一路跑偏（实测差 14 → 72 → 86，不收敛）。

     礼物 / 化石：基准是生成 PID 的那个 advance 本身。

   `Recomputer` 只提供「按量出的偏移重算」这个机制，**基准由场景给**。
   把基准硬塞进适配层，就会得到「每轮都差十几步」这种看似抖动、实则指错了
   参照物的现象。
"""
from __future__ import annotations

from typing import Protocol


class Presser(Protocol):
    """定帧按键的最小接口。

    一个实现要能回答三个问题：怎么从存档重来、怎么精确落到第 N 帧按下去、
    按完读到了什么。
    """

    name: str

    def load(self, slot: int) -> None:
        """载入即时存档（每次尝试都从同一份状态重来）。"""
        ...

    def arm_at(self, frame: int):
        """精确推进到第 frame 帧并在那一刻按键。返回值由各后端定义。"""
        ...

    def read_mon(self) -> dict | None:
        """读回刚生成的宝可梦（至少含 pid），读不到返回 None。"""
        ...

    def release(self) -> None:
        """松开所有按住的键（异常路径也要调）。"""
        ...


class MgbPresser:
    """mGBA：靠 Lua 的 `loadarmseed` 在模拟器内部数步数。

    帧级精确，不需要轮询补偿 —— 这也是 Gen3 命中率是「要么中要么不中」、
    而不是「差 1~2 帧」的原因。

    包的是 `titles/frlg/cli.py` 的 `_attempt`（载入存档 → 按种子精确按键 → 读 PID
    一次做完）。**不是** `press_abs` —— 那个只按键、不读回，返回的是
    `(目标步, 实际落点)`，拿它当 PID 用会得到一个看起来合理但其实无关的数字。
    """

    name = "mgba"

    def __init__(self, client, *, state: str, hold: int, initial: int,
                 tid: int, sid: int, k: int = 3, mask: int = 1,
                 pid_addr: int | None = None, gift_scan: bool = False):
        self.client = client
        self.state = state
        self.hold = hold
        self.initial = initial
        self.tid = tid
        self.sid = sid
        self.k = k
        self.mask = mask
        self.pid_addr = pid_addr
        self.gift_scan = gift_scan
        self._last = None
        self._base: int | None = None    # 载入点（绝对 advance），第一次 arm_at 时量

    def load(self, slot: int = 1) -> None:
        self.client.cmd(f"load {slot}")

    def baseline(self) -> int:
        """量出「这份即时存档停在第几步」—— 之后的 steps 都是相对它的。

        `_attempt` 的 steps 参数是**相对载入点**的步数，不是绝对 advance。
        以前直接传绝对量，结果一路跑到 30668 步，读回一只完全无关的宝可梦。

        ★ 只载存档 + 读一次种子，不按键：`steps=0` 的 `_attempt` 会真的按下 A
          并等战斗，慢且会消耗一次机会。这里用 `loadarmseed` 的 seed0 就够。
        """
        from ..titles.frlg.cli import distance

        self.load(1)
        line = self.client.cmd(
            f"loadarmseed {self.state} 0 {self.hold} {self.mask}")
        seed0 = None
        for part in line.split():
            if part.startswith("seed0="):
                seed0 = int(part.split("=")[1], 16)
        if seed0 is None:
            raise RuntimeError("量不到载入点：loadarmseed 没有回 seed0")
        self._base = distance(self.initial, seed0)
        return self._base

    def _attempt(self, steps: int):
        from ..titles.frlg.cli import BATTLE_PID, _attempt
        return _attempt(
            self.client, self.initial, self.tid, self.sid, self.state,
            steps, self.hold, mask=self.mask,
            pid_addr=self.pid_addr if self.pid_addr is not None else BATTLE_PID,
            gift_scan=self.gift_scan)

    def arm_at(self, frame: int, *, warm: int = 0, offset: int = 0):
        """让第 frame 步生成 PID 并读回。返回 (pid, 按键步, 生成步)。

        frame 是**绝对 advance**（和表格、PokeFinder 同口径）。
        换算成「从载入点起走多少步」：

            steps = frame - offset - base + warm

        `offset` / `warm` 是**场景专有的**，由调用方给：
            · 野生：offset=WILD_OFFSET(258)，warm=WILD_WARM(150)
              —— 判定起点比按键点晚 258 步，且载入后要预热才不吞按键；
            · 礼物 / 化石：都是 0（各自的偏移在 _attempt / _fossil_attempt 里）。

        ★ 这两个参数刻意留在调用方：它们是「这一作这个场景怎么数步」的知识，
          不该进通用适配层。之前把 WILD_OFFSET 写死进来，结果差 4 步。
        """
        if self._base is None:
            self.baseline()
        steps = max(0, frame - offset - self._base) + warm
        pid, a1, a2 = self._attempt(steps)
        self._last = (pid, a1, a2)
        return self._last

    def read_mon(self) -> dict | None:
        """读回的那一只。没打过返回 None。"""
        if self._last is None or self._last[0] is None:
            return None
        pid, a1, a2 = self._last
        return {"pid": pid, "press_adv": a1, "pid_adv": a2}

    def release(self) -> None:
        try:
            self.client.cmd("hold 0 1")
        except Exception:                    # noqa: BLE001
            pass


class AzaharPresser:
    """Azahar：粗等（整份 MT 状态比对）+ 细等（只读 2 字节下标）两段。

    精度靠轮询速度（实测 0.68ms ≈ 1500Hz），剩 ±1 帧抖动交给
    `engine.offset.Recomputer` 的邻值顺延兜。

    包的是 `titles/xy/cli.py` 的 `_wait_and_press`：它的语义是「等到第
    press_frame 帧再按键」。**必须带起始状态与起始帧**，因为帧号是相对锚点的。
    """

    name = "azahar"

    def __init__(self, emu, *, start, start_frame: int,
                 keys=("A",), hold: float = 0.05, gap: float = 0.05,
                 wait: float = 0.2, timeout: float = 60.0):
        self.emu = emu
        self.start = start              # 起始 MT 状态（锚点对齐后的现场）
        self.start_frame = start_frame  # 起始状态对应的帧号
        self.keys = keys
        self.hold = hold
        self.gap = gap
        self.wait = wait
        self.timeout = timeout
        self._last = None

    def load(self, slot: int = 1) -> None:
        self.emu.load_state(slot)

    def arm_at(self, frame: int):
        """等到第 frame 帧再按。返回 (是否等到, 按下时所在帧号)。"""
        from ..titles.xy.cli import _wait_and_press
        self._last = _wait_and_press(
            self.emu, self.start, self.start_frame, frame, self.timeout,
            list(self.keys), self.hold, self.gap, self.wait)
        return self._last

    def read_mon(self) -> dict | None:
        return self._last

    def release(self) -> None:
        try:
            self.emu.release()
        except Exception:                    # noqa: BLE001
            pass


def make_presser(emu_or_client, game: str, **kw) -> Presser:
    """按游戏名造一个 Presser。给将来的统一入口用。"""
    if game in ("gen3", "frlg"):
        return MgbPresser(emu_or_client, **kw)
    if game in ("gen6", "xy"):
        return AzaharPresser(emu_or_client, **kw)
    raise ValueError(f"没有这个世代的 Presser：{game!r}")
