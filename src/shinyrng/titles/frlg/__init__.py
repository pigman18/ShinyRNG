"""titles.frlg —— 火红 / 叶绿（GBA，Gen3）。

只放「这一作自己的知识」：内存布局、宝可梦结构、存档解析、种族表、
遇敌表、七个场景的参数翻译。跨代通用的东西都在 `shinyrng.core`、
`shinyrng.emu`、`shinyrng.engine`，这里不复制。

    cli.py          命令行与各场景的闭环（最大的那个文件，Stage 2 会瘦身）
    scenes.py       把七个场景注册进 titles.registry
    species.py      386 项中文名
    items.py        道具 ID → 中文名 + 图标
    pokes.py        队伍 / PC 的内存解析
    savefile.py     离线 .sav 解析
    breeding.py     从 ROM 读种族表（性别 / 蛋组 / 相性）
    eggcalc.py      培育屋领取帧的闪光点计算
    wild_table.py   从 ROM 读遇敌表
"""
from __future__ import annotations

GAME = "FireRed"
DISPLAY = "火红 / 叶绿"
