"""titles.xy —— 宝可梦 X / Y（3DS，Gen6）。

只放「这一作自己的知识」：MT 状态的读法、内存地址、场景取数曲线、
PK6 结构、锚点与标定文件的格式。

    cli.py       命令行与闭环
    stream.py    帧流 Stream / Result / 闪光数学（以前叫 core.py，改名避免和 shinyrng.core 撞）
    generate.py  生成一只宝可梦的通用流程
    kinds.py     按来源分类：gift / static / wild
    search.py    沿帧扫、按 EC/PID 反查
    pokes.py     PK6 解密 / 校验 / 全内存扫描
    anchor.py    锚点持久化（var/anchor/）
    scenes.py    注册到 titles.registry
"""
from __future__ import annotations

GAME = "X"
DISPLAY = "X / Y"
