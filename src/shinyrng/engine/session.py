"""session.py — 进度输出与人话排版。

两代原本各写一份：Gen3 有 `_bar` / `_fmt_sec` / `_wait_note` 三件，
Gen6 只有 `_progress`（连秒数都写成原始小数）。合并后 Gen6 直接拿到更好的排版。

这一层**只管输出**，不碰模拟器、不碰算术，所以抽它的风险最低。
所有函数都是「给面板发进度 + 给人看一行」，出错也不该影响任务本身。
"""
from __future__ import annotations

import os
import sys

from ..protocol import emit_progress

# 面板拉起子进程时才发协议行；命令行手跑不必污染终端
ENV_PROGRESS = "RNG_PROGRESS"
FORCE_PROGRESS = os.environ.get(ENV_PROGRESS) == "1"


# ---------------------------------------------------------------- 进度条字符

def supports_block() -> bool:
    """终端能不能显示 █░（GBK 控制台不行）。"""
    try:
        "█░".encode(sys.stdout.encoding or "utf-8")
        return True
    except Exception:                       # noqa: BLE001
        return False


FULL, EMPTY = ("█", "░") if supports_block() else ("#", "-")
BAR_W = 24


def bar(frac: float) -> str:
    """0~1 → 24 格的进度条字符串。"""
    n = int(max(0.0, min(1.0, frac)) * BAR_W)
    return FULL * n + EMPTY * (BAR_W - n)


def fmt_sec(sec: float) -> str:
    """把秒数写成 1:42 / 45s。"""
    sec = int(max(0.0, sec) + 0.5)
    return f"{sec // 60}:{sec % 60:02d}" if sec >= 60 else f"{sec}s"


# ---------------------------------------------------------------- 协议进度

def progress(frac: float, note: str = "") -> None:
    """给面板发进度信号（0~1 + 一行备注）。

    只有面板启动时才发（RNG_UI=1），命令行下完全不出现。
    面板会把这行从日志里摘掉，只用来推进度条和右侧那行说明。
    备注里要带**具体数字**和**预计剩余时间**，不然用户不知道还要等多久。
    """
    emit_progress(max(0.0, min(1.0, frac)) * 100, note)


def progress_pct(pct: float, note: str = "") -> None:
    """给已经算好百分数的调用方用（Gen6 的 `_progress` 是 0~100 口径）。"""
    emit_progress(max(0.0, min(100.0, float(pct))), note)


# ---------------------------------------------------------------- 人话

def wait_note(done: int, total: int, elapsed: float,
              what: str = "等待", unit: str = "步") -> str:
    """「等待 28717 步 · 已走 8234（29%）· 剩 1:42」这种。

    Gen3 的单位是「步」，Gen6 是「帧」，所以 unit 可换。
    """
    total = max(1, total)
    done = max(0, min(total, done))
    pct = done * 100 // total
    eta = ""
    if done > 30 and elapsed > 0.6:          # 太早估不准，白跳数字
        eta = f" · 剩 {fmt_sec(elapsed * (total - done) / done)}"
    return f"{what} {total} {unit} · 已走 {done}（{pct}%）{eta}"


def should_print_bar() -> bool:
    """手跑且开了 RNG_PROGRESS 时才在控制台画条（面板自己有进度条）。"""
    return sys.stdout.isatty() or os.environ.get(ENV_PROGRESS) == "1"
