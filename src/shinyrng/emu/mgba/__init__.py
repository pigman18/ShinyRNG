"""mGBA 适配层。

    client.py   和 server.lua 对话的 TCP 客户端
    launch.py   配置隔离拷贝、起进程、等就绪、关进程
    window.py   整数缩放与窗口尺寸（ctypes + config.ini）
    server.lua  mGBA 内部跑的服务端（读内存 / 发按键 / 存读档 / 截图）
"""
from . import client, launch, window  # noqa: F401
from .client import Client  # noqa: F401
