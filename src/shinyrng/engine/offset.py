"""offset.py — 按键偏移的重算与邻值顺延。

**这是两代唯一真正共用的精度算法，也是整个项目最容易写错的一处。**

一轮打完，量出「命令在第 X 帧按下 → 实际第 Y 帧生成」，偏差 delta = Y - X。
下一轮该把命令点放到哪？

    ✗ 错：lead += delta          （累加误差）
       会把「轮询延迟 + 主机侧按键抖动」一起叠进去，于是
       274 → 276 → 274 → 276 … 来回跳，永远收敛不了。

    ✓ 对：lead = target - delta  （按量出来的偏移重算）
       一轮就把常量部分扣干净，剩 ±1 帧抖动再靠邻值顺延兜住。

Gen3 的 `steps += target_adv - adv` 与 Gen6 的 `wait_at = target - delta`
是同一个式子（steps 与 wait_at 都是「命令点」，adv 与 found.frame 都是「实测点」），
所以合并成一份。参照点必须用**命令帧**而不是「轮询读到的那一帧」：
下一轮下的还是命令帧，晚读到的一两帧本来就该算进偏移里。
"""
from __future__ import annotations

# 顺延顺序：先近后远、先正后负。±1 帧是主机侧按下抖动的量级，
# ±4 是兜底（`hold` 偏长时会跨好几帧）。
JITTER_ORDER = (1, -1, 2, -2, 3, -3, 4, -4)


class Recomputer:
    """一轮一轮地逼近目标帧。

    用法：

        rc = Recomputer(lead=274)
        while rc.attempts_left(tries):
            press_at = rc.press_at(target)     # 这一轮该在哪一帧下命令
            ...按键、读回、反查...
            if found.frame == target: break
            rc.learn(target=target, measured=found.frame, commanded=press_at)

    每次 `learn()` 之后 `lead` 就是下一轮该用的值。
    """

    def __init__(self, lead: float, jitter_order: tuple = JITTER_ORDER):
        self.lead = lead
        self.tried: set[float] = {lead}
        self.jitter_order = jitter_order
        self.delta: float | None = None      # 最近一轮量到的偏移
        self.moved: str = ""                 # 「偏移重算」/「窗口顺延 +2」

    def press_at(self, target: float) -> float:
        """这一轮的命令点 = 目标 − 当前 lead。"""
        return target - self.lead

    def learn(self, *, target: float, measured: float, commanded: float) -> float:
        """用这一轮的实测量重算下一轮的 lead，返回新 lead。

        参数：
            target     目标帧
            measured   实际生成的那一帧（反查出来的）
            commanded  这一轮下命令的那一帧（**不是**轮询读到的那一帧）

        delta = measured - commanded 是「命令 → 生成」的实测偏移，
        下一轮直接 lead = delta 即可，不做任何累加。
        """
        delta = measured - commanded
        self.delta = delta
        want = max(0.0, delta)

        if want in self.tried:
            # 这个值试过了：顺延到邻近的 ±1…±4。
            # 主机侧那次按下到底落在哪一帧本身就有 ±1 帧抖动，扫一遍总有一发踩准。
            for d in self.jitter_order:
                cand = want + d
                if cand >= 0 and cand not in self.tried:
                    want = cand
                    break

        self.moved = ("偏移重算" if abs(want - delta) < 1e-9
                      else "窗口顺延 %+d" % (want - delta))
        self.tried.add(want)
        self.lead = want
        return want

    def describe(self, target: float) -> str:
        """给下一轮打印一行「按键点 / lead 变化 / 是重算还是顺延」。"""
        return ("下一轮按键点 %d 帧（lead %s → %s，%s）"
                % (target - self.lead, _fmt(self.lead), _fmt(self.lead), self.moved))

    @staticmethod
    def attempts_left(tries: int, done: int) -> bool:
        return done < tries


def _fmt(v: float) -> str:
    """lead 可能是 0.05 这种小秒数，也可能是 274 这种整帧数。"""
    return str(int(v)) if float(v).is_integer() else ("%.2f" % v)
