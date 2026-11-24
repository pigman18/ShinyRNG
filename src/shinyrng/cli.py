"""统一命令行入口（Stage 2 会接管所有场景的参数翻译）。

现在只做两件事：
    shinyrng panel           开面板（等同 python run.py）
    shinyrng --version

各世代自己的命令仍然是：
    python -m shinyrng.titles.frlg  <args>      # 火红 / 叶绿
    python -m shinyrng.titles.xy    <args>      # X / Y
"""
from __future__ import annotations

import sys


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)

    if not argv or argv[0] in ("panel", "ui", "gui"):
        from .app.main import main as run_panel
        return run_panel()

    if argv[0] in ("-V", "--version", "version"):
        from . import __version__
        print(f"ShinyRNG {__version__}")
        return 0

    if argv[0] in ("-h", "--help", "help"):
        print(__doc__)
        return 0

    print(f"未知命令 {argv[0]!r}，用 `shinyrng --help` 看用法。", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
