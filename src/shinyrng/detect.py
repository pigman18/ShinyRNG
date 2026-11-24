"""framework.detect — 从游戏文件本身认出这是哪一款。

面板顶部的「游戏文件」不是摆设：选中一个 ROM/镜像，就按文件内容反推这
是哪一代的哪一作，再决定七种场景该跑哪套实现、右下角「当前游戏」显示什么。

两种文件各有各的身份证：

    GBA (.gba)   0x0A0 起 12 字节标题 + 0x0AC 起 4 字节游戏代码（BPRJ / BPGJ）
    3DS (.3ds)   NCSD 头 → 第 0 分区 NCCH 头 0x114 处的 Program ID（TitleID）

认不出来（魔改过头的 ROM、.sav、模拟器存档）就老实说认不出来，不瞎猜 ——
面板会退回「手动选游戏」。

注意：这里只负责「这是什么游戏」，不管「能不能刷」。
火红/叶绿之外的口袋妖怪也认得出名字，但 gen 返回 None（本工具没接）。
"""
from __future__ import annotations

import re
from pathlib import Path

# GBA 游戏代码前三位（第 4 位是语言）→ (gen, 名字)。gen=None 表示认得出但没接。
GBA_CODE = {
    "BPR": ("gen3", "Pokémon FireRed"),      # 火红
    "BPG": ("gen3", "Pokémon LeafGreen"),    # 叶绿
    "AXV": (None, "Pokémon Ruby"),
    "AXP": (None, "Pokémon Sapphire"),
    "BPE": (None, "Pokémon Emerald"),
    "UPR": (None, "Pokémon FireRed (VC)"),
}

GBA_TITLE = {"POKEMON FIRE": "BPR", "POKEMON LEAF": "BPG",
             "POKEMON RUBY": "AXV", "POKEMON SAPP": "AXP",
             "POKEMON EMER": "BPE"}

# 3DS TitleID。只列常见的几作；X/Y 是唯一接通的。
TITLE_ID = {
    "0004000000055D00": ("gen6", "Pokémon X"),
    "0004000000055E00": ("gen6", "Pokémon Y"),
    "000400000011C400": (None, "Pokémon Omega Ruby"),
    "000400000011C500": (None, "Pokémon Alpha Sapphire"),
    "0004000000164800": (None, "Pokémon Sun"),
    "0004000000175E00": (None, "Pokémon Moon"),
    "00040000001B5000": (None, "Pokémon Ultra Sun"),
    "00040000001B5100": (None, "Pokémon Ultra Moon"),
}

GBA_EXT = {".gba", ".agb"}
CTR_EXT = {".3ds", ".cci", ".cxi", ".app", ".cia", ".ncch", ".3dsx"}


def _result(gen, title, code, via, note=""):
    return {"gen": gen, "title": title or "未知", "code": code or "",
            "via": via, "note": note}


def _read(path: Path, off: int, size: int) -> bytes:
    try:
        with open(path, "rb") as f:
            f.seek(off)
            return f.read(size)
    except OSError:
        return b""


def _from_gba(path: Path):
    hdr = _read(path, 0xA0, 16)
    if len(hdr) < 16:
        return None
    title = hdr[:12].split(b"\x00")[0].decode("latin-1", "").strip()
    code = hdr[12:16].decode("latin-1", "").strip()
    key = code[:3].upper()
    if key not in GBA_CODE:                      # 汉化版常把代码改花，标题还在
        key = GBA_TITLE.get(title.upper(), "")
    if not key:
        return None
    gen, name = GBA_CODE[key]
    return _result(gen, name, code or key, "GBA 头",
                   "" if gen else "这款还没接入（目前只接了火红 / 叶绿）")


def _from_ctr(path: Path):
    """NCSD(.3ds/.cci) → 第 0 分区的 NCCH 头；.cxi/.app 直接就是 NCCH 头。"""
    tid = ""
    head = _read(path, 0, 0x200)
    if len(head) >= 0x200:
        magic = head[0x100:0x104]
        if magic == b"NCSD":
            part_off = int.from_bytes(head[0x120:0x124], "little") * 0x200
            ncch = _read(path, part_off, 0x200)
            if len(ncch) >= 0x11C and ncch[0x100:0x104] == b"NCCH":
                tid = "%016X" % int.from_bytes(ncch[0x114:0x11C], "little")
        elif magic == b"NCCH":
            tid = "%016X" % int.from_bytes(head[0x114:0x11C], "little")
    if tid not in TITLE_ID:                      # 头里读不到就翻文件名
        m = re.search(r"([0-9A-Fa-f]{16})", path.stem)
        if m:
            tid = m.group(1).upper()
    if tid not in TITLE_ID:
        return None
    gen, name = TITLE_ID[tid]
    return _result(gen, name, tid, "3DS TitleID",
                   "" if gen else "这款还没接入（目前只接了 X / Y）")


def _from_name(path: Path):
    """最后一道：文件名的关键词。汉化版 / 改过头的镜像只剩名字可信。"""
    n = path.stem.upper()
    if "FIRE" in n or "火红" in path.stem:
        return _result("gen3", "Pokémon FireRed", "", "文件名")
    if "LEAF" in n or "叶绿" in path.stem:
        return _result("gen3", "Pokémon LeafGreen", "", "文件名")
    if re.search(r"(POKEMON|宝可梦|口袋妖怪).*(\bX\b|X版|_X_)", n) or "POKEMON X" in n:
        return _result("gen6", "Pokémon X", "", "文件名")
    if re.search(r"(POKEMON|宝可梦|口袋妖怪).*(\bY\b|Y版|_Y_)", n) or "POKEMON Y" in n:
        return _result("gen6", "Pokémon Y", "", "文件名")
    return None


def detect(path) -> dict | None:
    """认游戏。返回 {gen, title, code, via, note}；认不出返回 None。

    gen 为 None 表示「认得出是哪一作，但本工具没接这一代」。
    """
    if not path:
        return None
    p = Path(str(path))
    if not p.is_file():
        return None
    ext = p.suffix.lower()
    if ext in GBA_EXT:
        return _from_gba(p) or _from_name(p)
    if ext in CTR_EXT:
        return _from_ctr(p) or _from_name(p)
    return _from_name(p)
