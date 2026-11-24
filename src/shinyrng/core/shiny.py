"""闪光判定与个体 / 性格换算 —— 全世代共用。

三代起，闪光只有一个判定式：

    TSV = TID ^ SID                    训练家的「闪值」
    PSV = PID_hi ^ PID_lo              宝可梦的「闪值」
    TSV == PSV           → 方块闪（Gen3 里是「闪点全 0」，最稀）
    (TSV ^ PSV) < 8      → 星闪

按 PID % 25 取性格，按 PID & 1 取特性。个体值的取法各世代不同
（Method 1/2/4、RSFRLGBred…），所以这里只放**通用**的那几件，
各世代的个体取法留在 `titles/<game>/` 里。

六项个体的顺序全项目统一：**HP / 攻 / 防 / 特攻 / 特防 / 速**。
（不是游戏内存里的 HP/攻/防/速/特攻/特防，注意别搞反。）
"""
from __future__ import annotations

# 25 种性格，索引 = PID % 25
NATURES = ["勤奋", "怕寂寞", "勇敢", "固执", "顽皮", "大胆", "坦率", "悠闲", "淘气", "乐天",
           "胆小", "急躁", "认真", "爽朗", "天真", "内敛", "慢吞吞", "冷静", "害羞", "马虎",
           "温和", "温顺", "狂妄", "慎重", "浮躁"]

# 界面上的标记：0 普通 / 1 星闪 / 2 方块闪
SHINY_MARK = {0: "-", 1: "★", 2: "■"}


def shiny_of(pid: int, tid: int, sid: int) -> int:
    """0 非闪 / 1 星闪 / 2 方块闪。"""
    tsv = tid ^ sid
    psv = (pid >> 16) ^ (pid & 0xFFFF)
    if tsv == psv:
        return 2
    return 1 if (tsv ^ psv) < 8 else 0


def tsv(tid: int, sid: int) -> int:
    return tid ^ sid


def psv(pid: int) -> int:
    return (pid >> 16) ^ (pid & 0xFFFF)


def trv(pid: int) -> int:
    """「闪值差」：0 是方块闪，1..7 是星闪，>=8 不是闪。"""
    return psv(pid)


def nature_of(pid: int) -> str:
    return NATURES[pid % 25]


def gender_of(pid: int, ratio: int) -> int:
    """按种族性别比算性别：0 ♂ / 1 ♀ / 2 无性别。

    ratio 是种族表里那个字节：
      0x00    全公
      0xFE    全母（254）
      0xFF    无性别
      其余    PID 低字节 < ratio → 母
    """
    if ratio == 0xFF:
        return 2
    if ratio == 0xFE:
        return 1
    if ratio == 0x00:
        return 0
    return 1 if (pid & 0xFF) < ratio else 0


GENDER_MARK = {0: "♂", 1: "♀", 2: "—"}
GENDER_NAME = {0: "公", 1: "母", 2: "无性别"}


def ivs_from_u32(iv1: int, iv2: int) -> tuple[int, int, int, int, int, int]:
    """把两个 32 位字里的 6 个 5bit 个体展开成 (HP, 攻, 防, 特攻, 特防, 速)。

    三代的摆法是 PokeFinder `StaticGenerator3` 那一套：
        iv1 低 10 位 = HP / 攻 / 防，iv2 低 10 位 = 速 / 特防，iv2 高 10 位 = 特攻
    """
    return (iv1 & 31, (iv1 >> 5) & 31, (iv1 >> 10) & 31,
            (iv2 >> 10) & 31, iv2 & 31, (iv2 >> 5) & 31)
