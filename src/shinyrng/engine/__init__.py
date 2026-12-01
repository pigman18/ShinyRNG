"""engine —— 闭环：算 → 落 → 读回核对。

两代原本各写一份，现在按「真的重复」的程度分开放：

    session.py   进度条、秒数、人话排版            —— 纯输出，零风险
    report.py    协议行发出 + 「已拥有」快照        —— 策略共用，读法各代注入
    plan.py      分块扫描骨架                      —— 骨架共用，取数各代给
    locate.py    锚点定位与三态决策                —— 算法共用
    offset.py    偏移重算与邻值顺延                —— **唯一真正共用的精度算法**
    presser.py   定帧按键的适配层                  —— 接口统一，实现各自保留

## 两条设计红线

**1. 只有真的重复才合并。**
`press_abs`（mGBA 靠 `loadarmseed` 在模拟器内部数步数，帧级精确）和
`_wait_and_press`（Azahar 粗等+细等两段轮询，剩 ±1 帧抖动靠顺延兜）是
两套不同机制，失效模式也不同。合成一份等于把两条已验证的路径都推翻重写。
所以只统一接口（`Presser`），实现各留各的。

**2. 场景知识不进通用层。**
踩过两次：
  · `_attempt` 的 steps 是「相对载入点」的，不是绝对 advance —— 传错会跑到
    三万多步、读回一只完全无关的宝可梦，而且 PID 看着很正常，不报错。
  · 野生的按键点要减 `WILD_OFFSET`(258)、载入后要加 `WILD_WARM`(150) 预热；
    收敛基准还得用「反推出来的判定起点 judge」而不是 PID 落点。
这些都是「这一作这个场景怎么数步」的知识，留在 `titles/`。

## 还没收的

三处 frlg 主循环（礼物 / 化石 / 野生）的「命中后要做什么」差别很大
（化石要截图、野生要读物种+记槽位、礼物要写入库信息），强行收成一个骨架
会把差异全变成回调参数，反而更难读。等第三作接入、能看出真正的共性时再收。
"""
from . import locate, offset, plan, presser, report, session  # noqa: F401
from .offset import Recomputer  # noqa: F401
from .presser import AzaharPresser, MgbPresser, Presser  # noqa: F401
from .report import Reporter  # noqa: F401

__all__ = [
    "session", "report", "plan", "locate", "offset", "presser",
    "Reporter", "Recomputer", "Presser", "MgbPresser", "AzaharPresser",
]
