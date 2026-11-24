"""SkyEmu 适配层（NDS，Gen4/5）—— 占位，尚未实现。

选它的理由：官方提供 REST 式控制接口（读写内存 / 发按键 / 存读档），
Python 这边直接用 http 就能对接，不用再写 Lua 插件。

对照表（将来实现时按这个接）：

    Gen4-5 平台 NDS  首选 SkyEmu（HTTP 控制接口）
    Gen4-5 平台 NDS  备选 DeSmuME（内置 Lua，社区积累最厚）

melonDS 官方版**没有脚本接口**，接不了，别在这条路上浪费时间。
"""
