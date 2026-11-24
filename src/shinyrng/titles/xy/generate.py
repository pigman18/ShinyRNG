"""
generate.py - Gen6 生成一只宝可梦的通用流程（所有类型共用）。

对齐 3DSRNGTool `Gen6/Stationary6.cs` 的 Generate()：

    [Advance(60)]   ← 不走「必定同步」时，先空转 60 帧
    EC              ← 加密常数
    PID             ← 摇 1 次（有护符、非必同步、非锁闪时最多 3 次）
    IV              ← 先保底 3 项 31，剩下随手摇
    Ability
    Nature
    Gender

定点 / 礼物 / 野生在 Gen6 里**只有外围不同**（同步判定、保底个体、特性取法），
核心这段完全一样，所以只写一份，差异交给 kinds.py 的参数。

⚠ 这里只算「主 RNG」这一段。野外「遇到哪只」由第二颗 TinyMT（际遇槽）决定，
   不在本文件的职责范围内。
"""

from .stream import Result, psv, prv

# 不走同步时，游戏照样空转这么多帧才生成
SYNC_STEPS = 60


def generate(stream, tsv_, trv_, *, always_sync=False, sync_nature=None,
             iv3=True, shiny_charm=False, gender_ratio=254,
             fixed_ability=0, fixed_gender=0, shiny_locked=False,
             ability_mode="normal"):
    """按 Stationary6.Generate() 的顺序生成一只宝可梦。

    参数：
      stream        已经定位到「按下 A 那一帧」的帧流
      tsv_/trv_     训练家 TSV / TRV（由 TID、SID 算）
      always_sync   True = 这只必定同步（礼物 / 剧情），不空转 60 帧
      sync_nature   同步性格 0..24，None = 没带同步
      iv3           True = 3 项个体保底 31（神兽、御三家等）
      shiny_charm   有闪耀护符 → PID 最多重摇 3 次
      gender_ratio  0..254，254 = 无性别 / 固定性别
      fixed_ability 0 = 随机（1/2），1/2 = 指定
      fixed_gender  0 = 按比例摇，1/2 = 指定
      shiny_locked  True = 禁止闪光（Xerneas 等）
      ability_mode  "normal" = 定点取法，"ha" = 野生带隐藏特性判定
    """
    start = stream.frame
    rt = Result()
    rt.sync = always_sync or (sync_nature is not None)

    # 60 帧同步判定：不走同步时，游戏照样空转 60 帧
    if not always_sync:
        stream.skip(SYNC_STEPS)

    rt.ec = stream.nxt()

    rolls = 3 if (shiny_charm and not shiny_locked and not always_sync) else 1
    for _ in range(rolls):
        rt.pid = stream.nxt()
        if psv(rt.pid) == tsv_:
            if shiny_locked:
                rt.pid ^= 0x10000000
            else:
                rt.shiny = True
                rt.square = prv(rt.pid) == trv_
                break

    # 个体：先摇保底，剩下的随机 0..31
    ivs = [-1] * 6
    perfect = 3 if iv3 else 0
    got = 0
    guard = 0
    while got < perfect and guard < 200:
        guard += 1
        idx = stream.rand(6)
        if ivs[idx] < 0:
            got += 1
            ivs[idx] = 31
    for i in range(6):
        if ivs[i] < 0:
            ivs[i] = stream.nxt() >> 27
    rt.ivs = ivs

    # 特性
    #   定点 / 礼物：Ability = (getrand >> 31) + 1
    #   野生（带隐藏特性判定）：Ability = rand(3) + 1 → 1 / 2 / 隐藏
    if fixed_ability:
        rt.ability = fixed_ability
    elif ability_mode == "ha":
        rt.ability = stream.rand(3) + 1
    else:
        rt.ability = (stream.nxt() >> 31) + 1

    # 性格
    if rt.sync and sync_nature is not None and sync_nature < 25:
        rt.nature = sync_nature
    else:
        rt.nature = stream.rand(25)

    # 性别
    if fixed_gender:
        rt.gender = fixed_gender
    else:
        rt.gender = 1 if stream.rand(252) >= gender_ratio else 2

    rt.frame = start          # 「按下 A」那一帧（不是生成结束的帧）
    rt.frames_used = stream.frame - start
    return rt
