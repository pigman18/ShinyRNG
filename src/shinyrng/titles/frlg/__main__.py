"""`python -m shinyrng.titles.frlg` → 火红 / 叶绿 的命令行。

参数和以前 `python rng.py ...` 完全一样，只是入口换成了包模块。
"""
from __future__ import annotations

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
