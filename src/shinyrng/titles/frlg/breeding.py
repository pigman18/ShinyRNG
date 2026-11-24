"""breeding.py — 从 ROM 读种族信息，算性别 / 蛋组 / 相性。

为什么要它：火红叶绿里**性别不存盘**，是「PID 低字节 < 性别阈值」算出来的，
蛋群和相性也都在种族表里。想推荐配对、给不兼容的组合置灰，都得先读这张表。

种族表结构（pokefirered include/pokemon.h 的 struct SpeciesInfo，每只 28 字节）：
    0x00-0x05  六项种族值（HP/攻/防/速/特攻/特防）
    0x06-0x07  属性
    0x08       捕获率
    0x10       性别阈值（0=全公 0xFE=全母 0xFF=无性别，其余 PID&0xFF < 阈值 → 母）
    0x14-0x15  两个蛋组
    0x16-0x17  两个特性

表的位置不写死：用妙蛙种子/妙蛙草/妙蛙花 三连的种族值当签名在 ROM 里找，
找到一次就缓存 —— 汉化版改了别的数据也不影响。
"""
from __future__ import annotations

from pathlib import Path

# 蛋组编号（pokefirered include/constants/pokemon.h）
EGG_MONSTER, EGG_WATER1, EGG_BUG, EGG_FLYING, EGG_FIELD = 1, 2, 3, 4, 5
EGG_FAIRY, EGG_GRASS, EGG_HUMANLIKE, EGG_WATER3, EGG_MINERAL = 6, 7, 8, 9, 10
EGG_AMORPHOUS, EGG_WATER2, EGG_DITTO, EGG_DRAGON = 11, 12, 13, 14
EGG_UNDISCOVERED = 15

EGG_GROUP_NAMES = {
    1: "怪兽", 2: "水中1", 3: "虫", 4: "飞行", 5: "陆上", 6: "妖精", 7: "植物",
    8: "人形", 9: "水中3", 10: "矿物", 11: "不定形", 12: "水中2", 13: "百变怪",
    14: "龙", 15: "未发现",
}

MALE, FEMALE, GENDERLESS = 0, 1, 2
GENDER_MARK = {MALE: "♂", FEMALE: "♀", GENDERLESS: "—"}

# 相性（pokefirered src/daycare.c 的四档）
COMPAT_INCOMPATIBLE, COMPAT_LOW, COMPAT_MED, COMPAT_MAX = 0, 20, 50, 70

_SIGNATURE = bytes([45, 49, 49, 45, 65, 65, 12, 3])      # 妙蛙种子 45/49/49/45/65/65 草/毒
_SIGNATURE2 = bytes([60, 62, 63, 60, 80, 80, 12, 3])     # 妙蛙草
_SIGNATURE3 = bytes([80, 82, 83, 80, 100, 100, 12, 3])   # 妙蛙花
_ENTRY = 28
_cache: dict[str, tuple[bytes, int]] = {}


def _find_table(rom: Path) -> tuple[bytes, int]:
    key = str(rom)
    if key in _cache:
        return _cache[key]
    data = rom.read_bytes()
    at = data.find(_SIGNATURE)
    while at != -1:
        if (data[at + _ENTRY:at + _ENTRY + 8] == _SIGNATURE2
                and data[at + 2 * _ENTRY:at + 2 * _ENTRY + 8] == _SIGNATURE3):
            _cache[key] = (data, at)
            return data, at
        at = data.find(_SIGNATURE, at + 1)
    raise ValueError("ROM 里找不到种族表（不是火红叶绿？）")


def species_info(rom: Path, species: int) -> dict:
    """返回一只的种族信息；编号越界返回空 dict。"""
    if species < 1:
        return {}
    data, base = _find_table(rom)
    off = base + (species - 1) * _ENTRY
    e = data[off:off + _ENTRY]
    if len(e) < _ENTRY:
        return {}
    return {
        "species": species,
        "stats": list(e[0:6]),
        "types": [e[6], e[7]],
        "gender_ratio": e[0x10],
        "growth_rate": e[0x13],
        "egg_groups": [e[0x14], e[0x15]],
        "abilities": [e[0x16], e[0x17]],
    }


def gender(rom: Path, species: int, pid: int) -> int:
    """性别：0 ♂ / 1 ♀ / 2 无性别。阈值 0xFE 全母、0xFF 无性别。"""
    info = species_info(rom, species)
    if not info:
        return GENDERLESS
    ratio = info["gender_ratio"]
    if ratio == 0xFF:
        return GENDERLESS
    if ratio == 0xFE:
        return FEMALE
    if ratio == 0:
        return MALE
    return FEMALE if (pid & 0xFF) < ratio else MALE


def egg_group_names(rom: Path, species: int) -> list[str]:
    info = species_info(rom, species)
    if not info:
        return []
    return [EGG_GROUP_NAMES.get(g, str(g)) for g in info["egg_groups"] if g]


def compatible(rom: Path, sp_a: int, gd_a: int, sp_b: int, gd_b: int,
               same_trainer: bool = True) -> int:
    """相性分：0 / 20 / 50 / 70。规则照抄 daycare.c 的 GetDaycareCompatibilityScore。"""
    a, b = species_info(rom, sp_a), species_info(rom, sp_b)
    if not a or not b:
        return COMPAT_INCOMPATIBLE
    if EGG_UNDISCOVERED in a["egg_groups"] or EGG_UNDISCOVERED in b["egg_groups"]:
        return COMPAT_INCOMPATIBLE
    if a["egg_groups"][0] == EGG_DITTO and b["egg_groups"][0] == EGG_DITTO:
        return COMPAT_INCOMPATIBLE
    if a["egg_groups"][0] == EGG_DITTO or b["egg_groups"][0] == EGG_DITTO:
        return COMPAT_LOW if same_trainer else COMPAT_MED
    if gd_a == gd_b or GENDERLESS in (gd_a, gd_b):
        return COMPAT_INCOMPATIBLE
    # 第二蛋组常是 0（占位），不能算作交集，否则不同蛋群也会误判成可配
    ga = {g for g in a["egg_groups"] if g}
    gb = {g for g in b["egg_groups"] if g}
    if not ga & gb:
        return COMPAT_INCOMPATIBLE
    if sp_a == sp_b:
        return COMPAT_MED if same_trainer else COMPAT_MAX
    return COMPAT_LOW if same_trainer else COMPAT_MED


def check(rom: Path, sp_a: int, gd_a: int, sp_b: int, gd_b: int) -> str:
    """给人看的一句话结论。"""
    score = compatible(rom, sp_a, gd_a, sp_b, gd_b)
    if score == 0:
        return "不能生蛋"
    return f"相性 {score}%（{'同种' if sp_a == sp_b else '不同种'}同 ID）"


# ── 后代物种：谁生的、生出来是什么 ───────────────────────────
# 由 pret/pokefirered 的 include/constants/species.h（编号）
# + src/data/pokemon/evolution.h（gEvolutionTable）生成。
# 沿「前置进化」回溯到链首：双弹瓦斯 #110 → 瓦斯弹 #109，
# 哈克龙 #148 → 迷你龙 #147，喷火龙 #006 → 小火龙 #004。
# 386 只里有 172 只有前置进化，其余 BABY_OF[n] == n。
BABY_OF = [
    0, 1, 1, 1, 4, 4, 4, 7, 7, 7, 10, 10, 10, 13, 13, 13,
    16, 16, 16, 19, 19, 21, 21, 23, 23, 172, 172, 27, 27, 29, 29, 29,
    32, 32, 32, 173, 173, 37, 37, 174, 174, 41, 41, 43, 43, 43, 46, 46,
    48, 48, 50, 50, 52, 52, 54, 54, 56, 56, 58, 58, 60, 60, 60, 63,
    63, 63, 66, 66, 66, 69, 69, 69, 72, 72, 74, 74, 74, 77, 77, 79,
    79, 81, 81, 83, 84, 84, 86, 86, 88, 88, 90, 90, 92, 92, 92, 95,
    96, 96, 98, 98, 100, 100, 102, 102, 104, 104, 106, 236, 108, 109, 109, 111,
    111, 113, 114, 115, 116, 116, 118, 118, 120, 120, 122, 123, 238, 239, 240, 127,
    128, 129, 129, 131, 132, 133, 134, 133, 136, 137, 138, 138, 140, 140, 142, 143,
    144, 145, 146, 147, 147, 147, 150, 151, 152, 152, 152, 155, 155, 155, 158, 158,
    158, 161, 161, 163, 163, 165, 165, 167, 167, 41, 170, 170, 172, 173, 174, 175,
    175, 177, 177, 179, 179, 179, 182, 350, 350, 185, 186, 187, 187, 187, 190, 191,
    191, 193, 194, 194, 196, 197, 198, 199, 200, 201, 360, 203, 204, 204, 206, 207,
    95, 209, 209, 211, 123, 213, 214, 215, 216, 216, 218, 218, 220, 220, 222, 223,
    223, 225, 226, 227, 228, 228, 116, 231, 231, 137, 234, 235, 236, 237, 238, 239,
    240, 241, 113, 243, 244, 245, 246, 246, 246, 249, 250, 251, 252, 253, 254, 255,
    256, 257, 258, 259, 260, 261, 262, 263, 264, 265, 266, 267, 268, 269, 270, 271,
    272, 273, 274, 275, 276, 277, 277, 277, 280, 280, 280, 283, 283, 283, 286, 286,
    288, 288, 290, 290, 290, 293, 293, 295, 295, 295, 298, 298, 298, 301, 301, 303,
    304, 304, 306, 306, 308, 309, 309, 311, 311, 313, 313, 315, 315, 317, 318, 318,
    320, 321, 322, 323, 323, 325, 326, 326, 328, 328, 330, 330, 332, 332, 332, 335,
    335, 337, 337, 339, 339, 341, 341, 341, 344, 344, 346, 346, 348, 349, 350, 351,
    351, 353, 354, 355, 356, 356, 358, 358, 360, 361, 361, 363, 364, 364, 364, 367,
    367, 369, 370, 370, 370, 373, 373, 375, 376, 377, 377, 379, 380, 381, 382, 382,
    382, 385, 386,
]

DITTO = 132


def baby_species(species: int) -> int:
    """进化链的基础形态（孵出来的是它）。"""
    return BABY_OF[species] if 1 <= species < len(BABY_OF) else species


def offspring_species(rom: Path, sp_a: int, gd_a: int,
                      sp_b: int, gd_b: int) -> tuple[int, str]:
    """返回 (后代图鉴编号, 一句话说明)；不能生蛋返回 (0, 原因)。

    Gen3 规则（pokefirered src/daycare.c 的 GetEggSpecies）：
      · 有百变怪 → 后代随另一方
      · 否则      → 后代随母方
      · 双方都要不是「未发现」蛋组、性别互补、蛋群有交集（compatible 已判）
      · 最后取基础形态
    """
    if compatible(rom, sp_a, gd_a, sp_b, gd_b) == COMPAT_INCOMPATIBLE:
        return 0, "不能生蛋"
    if sp_a == DITTO:
        base, note = sp_b, "随百变怪的另一方"
    elif sp_b == DITTO:
        base, note = sp_a, "随百变怪的另一方"
    elif gd_a == FEMALE:
        base, note = sp_a, "随母方"
    elif gd_b == FEMALE:
        base, note = sp_b, "随母方"
    else:
        return 0, "需要一只雌性，或换成百变怪"
    baby = baby_species(base)
    extra = "；尼多兰家族可能孵出 ♀ 或 ♂" if baby in (29, 32) else ""
    if baby != base:
        note += f"（{species_label(base)} 退回基础形态）"
    return baby, note + extra


def species_label(species: int) -> str:
    """给原型/日志用的占位名；正式显示走 rng.species_name()。"""
    return f"#{species:03d}"

# ── 经验 → 等级 / 最大 HP（PC 里的 BoxPokemon 不存等级和当前 HP）──────
# gExperienceTables 是 6 张 101 项 u32 表，按 growthRate 0..5 排列。
# 用 Medium Fast 表头（0,1,8,27,64,125,216,343）当签名在 ROM 里定位，不写死偏移。
_EXP_SIG = b"".join((n ** 3).to_bytes(4, "little") for n in range(8))
_EXP_ROW = 101 * 4
_exp_cache: dict[str, int] = {}


def _exp_base(rom: Path) -> int:
    key = str(rom)
    if key in _exp_cache:
        return _exp_cache[key]
    data, _ = _find_table(rom)
    at = data.find(_EXP_SIG)
    if at < 0:
        raise ValueError("ROM 里找不到经验表")
    _exp_cache[key] = at
    return at


def level_from_exp(rom: Path, species: int, exp: int) -> int:
    """经验反推等级；查不到成长率时按 Medium Fast 兜底。"""
    info = species_info(rom, species)
    growth = info.get("growth_rate", 0)
    if not 0 <= growth < 6:
        growth = 0
    data, _ = _find_table(rom)
    base = _exp_base(rom) + growth * _EXP_ROW
    for lv in range(1, 101):
        if int.from_bytes(data[base + lv * 4:base + lv * 4 + 4], "little") > exp:
            return lv - 1
    return 100


def max_hp(rom: Path, species: int, level: int, iv_hp: int, ev_hp: int) -> int:
    """Gen3 最大 HP = (2*种族HP + 个体 + 努力/4) * 等级 / 100 + 等级 + 10。"""
    info = species_info(rom, species)
    base_hp = info.get("stats", [1])[0] if info else 1
    return ((2 * base_hp + iv_hp + ev_hp // 4) * level) // 100 + level + 10
