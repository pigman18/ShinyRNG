"""离线读 Gen3 .sav —— 队伍 / PC / TID·SID，完全不启动模拟器。

为什么需要：队伍和 PC 本来就存在 .sav 里，为了看一眼宝可梦去开 mGBA 既慢，
又会在「宝可梦」页签上误触发进度条/停止按钮。这里直接解析文件。

格式（pokefirered src/save.c、include/save.h、include/global.h）：
    .sav = 32 个 4096 字节 sector = 131072 字节
    每个 sector：前 3968 字节数据 + 128 字节页脚（只用最后 12 字节）
        0xFF4  u16 sector id        0..13，两个 slot 共用同一套 id
        0xFF6  u16 checksum
        0xFF8  u32 signature        固定 0x08012025
        0xFFC  u32 save counter     越大越新
    slot 1 = sector 0..13，slot 2 = sector 14..27，28..31 是殿堂/训练家塔
    ★ 每次保存 sector 会轮换磨损，物理位置不等于 id，必须按页脚的 id 归位。

    重建：
        SaveBlock2      = id 0                  （TID/SID 在 0x0A / 0x0C）
        SaveBlock1      = id 1..4 顺序拼接     （队伍在 0x34 数量 / 0x38 起 6×100B）
        PokemonStorage  = id 5..13 顺序拼接   （currentBox @0，boxes @+4，14×30×80B）

宝可梦本体沿用 pokes.parse_pokemon：它会校验内部 checksum，
所以盒子起点若猜错，这里会解析出 0 只而不是给出一堆乱码。
"""
from __future__ import annotations

from pathlib import Path

from . import pokes

SECTOR_SIZE = 4096
DATA_SIZE = 3968
FOOTER = SECTOR_SIZE - 12                 # 0xFF4
SIGNATURE = 0x08012025
SECTORS_PER_SLOT = 14
SAVE_SLOTS = 2

SB2_TID = 0x0A
SB2_SID = 0x0C
SB1_PARTY_COUNT = 0x34
SB1_PARTY = 0x38
PARTY_ENTRY = 100
PARTY_SLOTS = 6

STORAGE_CURRENT_BOX = 0
STORAGE_BOXES = 4
BOX_COUNT = 14
BOX_SLOTS = 30
BOX_ENTRY = 80


def _sector(blob: bytes, n: int) -> tuple[int, int, bytes] | None:
    """返回 (id, counter, data)；signature 不对或 id 越界返回 None。"""
    raw = blob[n * SECTOR_SIZE:(n + 1) * SECTOR_SIZE]
    if len(raw) < SECTOR_SIZE:
        return None
    if int.from_bytes(raw[FOOTER + 4:FOOTER + 8], "little") != SIGNATURE:
        return None
    sid = int.from_bytes(raw[FOOTER:FOOTER + 2], "little")
    if sid >= SECTORS_PER_SLOT:
        return None
    counter = int.from_bytes(raw[FOOTER + 8:FOOTER + 12], "little")
    return sid, counter, raw[:DATA_SIZE]


def _active_slot(blob: bytes) -> tuple[int, dict[int, bytes]]:
    """挑出 counter 最大、且 14 个 id 齐全的那个 save slot。"""
    best: tuple[int, dict[int, bytes]] | None = None
    for slot in range(SAVE_SLOTS):
        found: dict[int, tuple[int, bytes]] = {}
        counter = 0
        for i in range(SECTORS_PER_SLOT):
            sec = _sector(blob, slot * SECTORS_PER_SLOT + i)
            if sec is None:
                continue
            sid, cnt, payload = sec
            counter = max(counter, cnt)
            # 同一 id 出现多次（轮换残留）时取最新的
            if sid not in found or cnt > found[sid][0]:
                found[sid] = (cnt, payload)
        if len(found) != SECTORS_PER_SLOT:
            continue
        secs = {k: v[1] for k, v in found.items()}
        if best is None or counter > best[0]:
            best = (counter, secs)
    if best is None:
        raise ValueError("找不到完整的存档分区（.sav 是空的或已损坏）")
    return best


def read_save(path: Path, box: int | None = None,
              party_only: bool = False) -> dict:
    """解析 .sav，返回与 cmd_pokes 相同形状的原始数据。

    {"tid", "sid", "party":[...], "pc": {"current", "boxes":[...]} | None,
     "counter", "source": path.name}
    宝可梦条目是 pokes.parse_pokemon 的 dict（含 species / pid / ivs / shiny / level…）。
    """
    blob = Path(path).read_bytes()
    if len(blob) < SECTOR_SIZE * SECTORS_PER_SLOT * SAVE_SLOTS:
        raise ValueError(f"存档太小（{len(blob)} 字节），不是完整的 128KB .sav")
    counter, secs = _active_slot(blob)

    sb2 = secs[0]
    tid = int.from_bytes(sb2[SB2_TID:SB2_TID + 2], "little")
    sid = int.from_bytes(sb2[SB2_SID:SB2_SID + 2], "little")

    sb1 = b"".join(secs[i] for i in range(1, 5))
    party = []
    n = min(sb1[SB1_PARTY_COUNT], PARTY_SLOTS)
    for i in range(n):
        at = SB1_PARTY + i * PARTY_ENTRY
        p = pokes.parse_pokemon(sb1[at:at + PARTY_ENTRY], tid, sid, party=True)
        if p:
            p["slot"] = i + 1
            party.append(p)

    pc = None
    if not party_only:
        storage = b"".join(secs[i] for i in range(5, 14))
        current = storage[STORAGE_CURRENT_BOX]
        idxs = range(BOX_COUNT) if box is None else [box]
        boxes = []
        for b in idxs:
            base = STORAGE_BOXES + b * BOX_SLOTS * BOX_ENTRY
            mons = []
            for s in range(BOX_SLOTS):
                at = base + s * BOX_ENTRY
                m = pokes.parse_pokemon(storage[at:at + BOX_ENTRY], tid, sid,
                                        party=False)
                if m:
                    m["slot"] = s + 1
                    mons.append(m)
            boxes.append({"index": b, "mons": mons})
        pc = {"current": current, "boxes": boxes}

    return {"tid": tid, "sid": sid, "party": party, "pc": pc,
            "counter": counter, "source": Path(path).name}
