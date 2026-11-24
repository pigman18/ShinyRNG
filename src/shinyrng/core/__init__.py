"""core —— 世代无关的纯算术。

这一层不做 I/O、不碰模拟器、不读文件，所以可以拿官方测试向量直接自检
（`tests/` 里就是这么干的）。任何「算出来的值和游戏里读到的对不上」的问题，
先在这里用向量排掉，再去怀疑内存地址和按键时序。

    lcg.py      Gen3 的 LCG（火红 / 叶绿 / 宝石）
    mt.py       MT19937（Gen6 主 RNG）
    tinymt.py   TinyMT32（Gen6 旁路，生成 TID/SID 用）
    shiny.py    闪光判定、性格、性别、个体展开
    method.py   Method 1 取数曲线
"""
from . import lcg, method, mt, shiny, tinymt  # noqa: F401

__all__ = ["lcg", "mt", "tinymt", "shiny", "method"]
