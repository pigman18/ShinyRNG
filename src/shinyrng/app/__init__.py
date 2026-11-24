"""app —— pywebview 面板后端。

    api.py    配置读写、子进程管理、命令行翻译（js_api 的 8 个方法）
    main.py   开窗口、起 WebView

前端在 `shinyrng/web/index.html`，资源在 `shinyrng/web/assets/`。
"""
from .api import Api  # noqa: F401
