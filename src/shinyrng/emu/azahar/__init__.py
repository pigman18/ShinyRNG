"""Azahar 适配层（3DS，Gen6/7）。

    rpc.py       RPC 客户端（UDP 45987，协议 v2）
    launch.py    写 enable_rpc_server、起进程、等就绪、关进程
    bridge.py    Emu 封装（读内存 / 读档 / 按键 / 截图）+ 帧追踪

★ 这个 azahar 是**自编译带 RPC 补丁**的版本，官方发行版没有
  SaveState / LoadState / SetInput 这三组命令，用来跑自动化会直接失败。
  所以 `emulators/azahar/` 必须整目录保留（33 个 dll + plugins/ + qt.conf）。
"""
from . import bridge, rpc  # noqa: F401
from . import launch as launcher  # noqa: F401
from .bridge import Emu  # noqa: F401
from .rpc import BTN, RPC  # noqa: F401
