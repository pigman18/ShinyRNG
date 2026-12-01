"""plan.py — 分块扫描骨架。

两代的扫描循环形状一模一样：

    分块 → 每块取数 → 逐条过滤 / 偏移 → 累计 + 发点 → 每块报一次进度 → 够了就停

差别只在**取数**（Gen3 是 `method1` / `wild_state`，Gen6 是 `kind.shinies`）
和**进度范围**（Gen3 是 0~100%，Gen6 是 20~95%），这两样都由调用方传进来。

为什么要分块：一扫两万帧只要零点几秒，一口气算完再发进度，
面板上就是「点了没反应 → 突然全是结果」。块大小按「最多报 60 次」算，
块太碎反而拖慢扫描。
"""
from __future__ import annotations

from typing import Callable, Iterable, TypeVar

T = TypeVar("T")


def scan_chunks(total: int,
                each_chunk: Callable[[int, int], Iterable[T]],
                *,
                on_row: Callable[[T], None] | None = None,
                on_progress: Callable[[int, int], None] | None = None,
                limit: int = 0,
                chunk_size: int | None = None) -> list[T]:
    """从 0 扫到 total，按块回调。

    参数：
        total        总共扫多少（Gen3 是「步」，Gen6 是「帧」）
        each_chunk   `(n, start) -> 这一块的结果`。**过滤和偏移在回调里做完**，
                     骨架只管累计和发点。
        on_row       每收一条调一次（发 `@@POINT`、打印、记 hits 都在这里）
        on_progress  `(done, total)`，每块结束调一次；开头还会补一次 `(0, total)`
        limit        累计到多少条就停（0 = 不限）
        chunk_size   不给就按 `total // 60`（最多报 60 次），至少 1

    返回累计到的结果（不含被 limit 截掉的部分）。
    """
    total = max(0, int(total))
    if total == 0:
        return []
    rows: list[T] = []
    done = 0
    chunk = chunk_size or max(1, total // 60)

    if on_progress:
        on_progress(0, total)          # 先报 0%，面板上才看得出「开始了」

    while done < total:
        n = min(chunk, total - done)
        for item in each_chunk(n, done):
            if limit and len(rows) >= limit:
                return rows            # 够了就不扫了（和原来的 break 同义）
            rows.append(item)
            if on_row:
                on_row(item)
        done += n
        if on_progress:
            on_progress(done, total)

    return rows
