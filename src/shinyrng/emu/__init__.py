"""emu —— 模拟器适配层，与「哪一代」无关。

    base.py     公共约定（各后端要实现的那几个方法）
    mgba/       GBA / GB / GBC（Lua + TCP）
    azahar/     3DS（RPC + UDP）
    skyemu/     NDS（占位，HTTP 接口）

分层理由：读内存、发按键、存读档这三件事和「火红还是 XY」没有关系。
放在各世代包里的结果是加一代就要复制一份，两边的按键精度会各自漂移。
"""
