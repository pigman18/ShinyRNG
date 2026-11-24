"""读写队伍 / PC 里的宝可梦（只读）。

数据来源是游戏内存里的 Pokemon 结构，不是存档解析 —— 所以随时能看当前状态。

结构（Gen3，每只 100 字节；PC 里是 80 字节的 BoxPokemon）
  0x00 PID        u32
  0x04 OTID       u32
  0x08 昵称       10 字节（游戏字符集）
  0x12 语言       u8
  0x13 flags
  0x1C checksum   u16
  0x20 加密区     48 字节（4 个 12 字节的子结构）

★ 这个汉化版的加密 key 是 **PID ^ OTID**（实测 checksum 验证通过）。
  官方 FRLG 用 PID，所以这里不能照抄；两个 key 都试，哪个 checksum 对就用哪个。

★ 子结构顺序查 sSubstructOrder[PID % 24]，但真实语义是
  `表[0]` 直接给出 **Growth 块**的位置（6 只实测样本全部吻合）。
  Growth 的 offset 0 是物种 u16。
"""
from __future__ import annotations

import sys

ORDERS = [
    (0,1,2,3),(0,1,3,2),(0,2,1,3),(0,3,1,2),(0,2,3,1),(0,3,2,1),
    (1,0,2,3),(1,0,3,2),(2,0,1,3),(3,0,1,2),(2,0,3,1),(3,0,2,1),
    (1,2,0,3),(1,3,0,2),(2,1,0,3),(3,1,0,2),(2,3,0,1),(3,2,0,1),
    (1,2,3,0),(1,3,2,0),(2,1,3,0),(3,1,2,0),(2,3,1,0),(3,2,1,0),
]


def parse_pokemon(buf: bytes, tid: int, sid: int, party: bool = True) -> dict | None:
    """解析一只。buf 至少 80 字节（队伍传 100，PC 传 80）。"""
    if len(buf) < 80:
        return None
    pid = int.from_bytes(buf[0:4], "little")
    oid = int.from_bytes(buf[4:8], "little")
    if pid == 0:
        return None

    want = int.from_bytes(buf[0x1C:0x1E], "little")
    dec = None
    for key in (pid ^ oid, pid):
        cand = bytearray(buf[0x20:0x50])
        for i in range(12):
            v = int.from_bytes(cand[i * 4:i * 4 + 4], "little") ^ key
            cand[i * 4:i * 4 + 4] = v.to_bytes(4, "little")
        got = sum(int.from_bytes(cand[i:i + 2], "little")
                  for i in range(0, 48, 2)) & 0xFFFF
        if got == want:
            dec = bytes(cand)
            break
    if dec is None:
        return None                            # checksum 全不对，不是有效数据

    order = ORDERS[pid % 24]
    # ★ 表的语义是 order[i] = substruct i 放在第几块（不是"第 i 块放什么"）。
    #   所以 Growth(0) 的块号就是 order[0]，Misc(3) 的块号是 order[3]。
    #   6 只实测样本 + PID%25==性格 双重验证过。
    gpos = order[0] * 12                       # Growth 块
    species = int.from_bytes(dec[gpos:gpos + 2], "little")
    if not 1 <= species <= 386:
        return None

    mpos = order[3] * 12                       # Misc：个体 + 性格
    ivword = int.from_bytes(dec[mpos + 4:mpos + 8], "little")
    ivs = [(ivword >> (5 * i)) & 0x1F for i in range(6)]

    # Growth 块：+0 物种(u16)、+2 携带道具(u16)
    # Misc 块： +0 宝可病毒(u8)、+4 个体/性格(u32)
    # 队伍 Pokemon 与 PC BoxPokemon 的这 48 字节加密区完全同构，两边都能读。
    held_item = int.from_bytes(dec[gpos + 2:gpos + 4], "little")
    exp = int.from_bytes(dec[gpos + 4:gpos + 8], "little")
    hp_ev = dec[order[2] * 12]                # EVs 块首字节 = HP 努力值
    pokerus = dec[mpos]

    out = {
        "pid": pid, "oid": oid, "species": species,
        "item": held_item, "pokerus": pokerus,
        "exp": exp, "hp_ev": hp_ev,
        "nature": ivword % 25,
        "ivs": ivs,
        "shiny": shiny_of(pid, tid, sid),
        "level": buf[0x54] if party else 0,
        "hp": int.from_bytes(buf[0x56:0x58], "little") if party else 0,
        "maxhp": int.from_bytes(buf[0x58:0x5A], "little") if party else 0,
    }
    if not party:
        # PC 里没有等级，用经验值反推太麻烦；先给 0，界面上显示「在盒子」
        out["level"] = 0
    return out


def shiny_of(pid: int, tid: int, sid: int) -> int:
    """0 非闪 / 1 闪光 / 2 方框闪（和 rng.shiny_of 完全一致）。"""
    tsv = tid ^ sid
    psv = (pid >> 16) ^ (pid & 0xFFFF)
    if tsv == psv:
        return 2
    return 1 if (tsv ^ psv) < 8 else 0


# ── 内存地址 ─────────────────────────────────────────────────────────
# 这个汉化版的实测地址（团队 6 只全部解析成功、和截图一一对应）：
PARTY = 0x020241E4          # 队伍 6 只，每只 100 字节
STORAGE_PTR = 0x03005050    # gPokemonStorage 指针
BOX_SLOTS = 30              # 每个盒子 30 格
BOX_SIZE = 80               # PC 里每只是 80 字节的 BoxPokemon
BOX_COUNT = 14


def _read(client, addr: int, n: int) -> bytes:
    out = bytearray()
    while n > len(out):
        k = min(512, n - len(out))
        line = client.cmd(f"read {addr + len(out):08X} {k}")
        if not line.startswith("OK"):
            break
        out += bytes(int(x, 16) for x in line[3:].split())
    return bytes(out)


def read_party(client, tid: int, sid: int) -> list:
    """读队伍（最多 6 只）。返回 [{slot, species, level, hp, maxhp, ...}]。"""
    out = []
    for i in range(6):
        p = parse_pokemon(_read(client, PARTY + i * 100, 100), tid, sid, party=True)
        if p:
            p["slot"] = i + 1
            out.append(p)
    return out


def read_pc(client, tid: int, sid: int, box: int | None = None) -> dict:
    """读 PC 盒子。box=None 读全部，否则只读指定盒（0 起）。

    返回 {"current": 当前盒号(0起), "boxes": [{"index":i, "mons":[...]}, ...]}
    """
    ptr = _read(client, STORAGE_PTR, 4)
    storage = int.from_bytes(ptr, "little") if len(ptr) == 4 else 0
    if not 0x02000000 <= storage < 0x02040000:
        return {"current": 0, "boxes": []}

    current = _read(client, storage, 1)[0] if _read(client, storage, 1) else 0
    base = storage + 4
    idxs = range(BOX_COUNT) if box is None else [box]
    boxes = []
    for b in idxs:
        start = base + b * BOX_SLOTS * BOX_SIZE
        buf = _read(client, start, BOX_SLOTS * BOX_SIZE)
        mons = []
        for s in range(BOX_SLOTS):
            p = parse_pokemon(buf[s * BOX_SIZE:(s + 1) * BOX_SIZE],
                              tid, sid, party=False)
            if p:
                p["slot"] = s + 1
                mons.append(p)
        boxes.append({"index": b, "mons": mons})
    return {"current": current, "boxes": boxes}
