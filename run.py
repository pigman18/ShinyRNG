#!/usr/bin/env python
"""乱数抓闪 / ShinyRNG 的启动器。

    python run.py               # 开面板
    python run.py --debug 9222  # 开 CDP，方便从外部连进来查界面

src 布局没装包时，得先把 src 塞进 sys.path，否则 `import shinyrng` 找不到。
装过 `pip install -e .` 之后这行也无害。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


def main() -> int:
    args = sys.argv[1:]
    if args and args[0] in ("-d", "--debug"):
        port = args[1] if len(args) > 1 else "9222"
        os.environ["RNG_WEB_DEBUG"] = port

    from shinyrng.app.main import main as run_panel
    return run_panel()


if __name__ == "__main__":
    raise SystemExit(main())
