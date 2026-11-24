"""面板进程入口：开窗口、起 WebView。

`webview.start(http_server=True)` 不能去掉 —— WebView2 下 `file://` 加载
子目录里的图片会直接失败（精灵图全空白）。所以界面走本地 http 提供，
`index.html` 里所有资源路径都是相对它的（`assets/spr/…`）。
"""
from __future__ import annotations

import os
import sys

from .. import paths
from .api import Api


def fit_size() -> tuple[int, int]:
    """按屏幕工作区算窗口大小，别顶到任务栏外面去。"""
    try:
        import ctypes
        from ctypes import wintypes
        r = wintypes.RECT()
        ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(r), 0)
        aw, ah = r.right - r.left, r.bottom - r.top
    except Exception:                            # noqa: BLE001
        aw, ah = 1920, 1040
    w = min(1320, aw - 120)
    h = min(920, ah - 90)
    return max(1000, w), max(620, h)


def main() -> int:
    import webview

    paths.ensure_dirs()
    api = Api()
    w, h = fit_size()

    # 调试：RNG_WEB_DEBUG=端口 时开 CDP（可以外部连进来跑 JS 查界面状态）
    dbg = os.environ.get("RNG_WEB_DEBUG", "")
    if dbg:
        try:
            webview.settings["REMOTE_DEBUGGING_PORT"] = int(dbg)
        except ValueError:
            webview.settings["REMOTE_DEBUGGING_PORT"] = 9222
        webview.settings["OPEN_DEVTOOLS_IN_DEBUG"] = False

    webview.create_window(
        "乱数抓闪 ShinyRNG",
        str(paths.WEB / "index.html"),
        js_api=api,
        width=w, height=h, x=40, y=24,
        min_size=(1080, 720),
        background_color="#15171c",
    )
    webview.start(http_server=True, debug=bool(dbg))
    return 0


if __name__ == "__main__":
    sys.exit(main())
