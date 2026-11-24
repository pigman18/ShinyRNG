"""wild_table.py — 从 ROM 解析野生遇敌表，把「地图 + advance」直接算成物种。

以前说「物种只能靠实战学习」是错的：数据就在 ROM 里。

结构（FRLG，pokefirered）：
  WildPokemonHeader  20 字节/条
      +0x00 mapGroup(u8)  +0x01 mapNum(u8)  +0x02 pad(2)
      +0x04 landInfo*     +0x08 waterInfo*  +0x0C rockInfo*  +0x10 fishInfo*
  WildPokemonInfo     8 字节
      +0x00 encounterRate(u8)  +0x01 pad(3)  +0x04 wildPokemon*
  WildPokemon         4 字节/条
      +0x00 minLevel(u8)  +0x01 maxLevel(u8)  +0x02 species(u16)

表尾是哨兵（mapGroup=0xFF, mapNum=0xFF，其余全 0）。表的起始偏移不写死，
靠「哨兵 + 往前按 20 字节回溯」自动定位，所以火红/叶绿、汉化版都能用。

槽位概率（累计百分比，和 ROM 表里的顺序一一对应）：
  land {20,20,10,10,10,10,5,5,4,4,1,1}   water/rock {60,30,5,4,1}
"""
from __future__ import annotations

import struct
from pathlib import Path

BASE = 0x08000000
HDR = 20
SLOTS = {"land": 12, "water": 5, "rock": 5, "fish": 10}
CHANCE = {
    "land": (20, 20, 10, 10, 10, 10, 5, 5, 4, 4, 1, 1),
    "water": (60, 30, 5, 4, 1),
    "rock": (60, 30, 5, 4, 1),      # 源码里碎岩和水面共用 ChooseWildMonIndex_WaterRock
}
TERRAINS = ("land", "water", "rock", "fish")


def slot_index(roll: int, terrain: str = "land") -> int:
    """槽位掷骰值（0-99）→ 槽位下标。"""
    table = CHANCE.get(terrain, CHANCE["land"])
    acc = 0
    for i, c in enumerate(table):
        acc += c
        if roll < acc:
            return i
    return len(table) - 1


class WildTable:
    """一张 ROM 的野生遇敌表。构造时解析一次，之后直接查。"""

    def __init__(self, rom_path: str | Path):
        self.path = Path(rom_path)
        self.rom = self.path.read_bytes()
        self.n = len(self.rom)
        self.maps: dict[tuple[int, int], dict] = {}
        self.base = 0
        self.count = 0
        self._load()

    # ── 底层读 ────────────────────────────────────────────────
    def _u32(self, off: int) -> int:
        return struct.unpack_from("<I", self.rom, off)[0]

    def _in_rom(self, addr: int) -> bool:
        return BASE <= addr < BASE + self.n

    def _entry(self, addr: int):
        """读一条 header 的骨架；不合法返回 None。"""
        o = addr - BASE
        if o < 0 or o + HDR > self.n:
            return None
        g, m = self.rom[o], self.rom[o + 1]
        if g > 60 or m > 200 or (g == 0 and m == 0):
            return None
        ptrs = [self._u32(o + 4), self._u32(o + 8),
                self._u32(o + 12), self._u32(o + 16)]
        if not all(p == 0 or self._in_rom(p) for p in ptrs):
            return None
        if not any(ptrs):
            return None
        return g, m, ptrs

    def _mons(self, info_addr: int, terrain: str):
        """info → (rate, [(species, minLv, maxLv), ...])；非法返回 None。"""
        if not self._in_rom(info_addr):
            return None
        o = info_addr - BASE
        if o + 8 > self.n:
            return None
        rate = self.rom[o]
        if not (1 <= rate <= 100):
            return None
        arr = self._u32(o + 4)
        if not self._in_rom(arr):
            return None
        cnt = SLOTS.get(terrain, 12)
        ao = arr - BASE
        if ao + cnt * 4 > self.n:
            return None
        out = []
        for i in range(cnt):
            b = ao + i * 4
            lo, hi = self.rom[b], self.rom[b + 1]
            sp = self.rom[b + 2] | (self.rom[b + 3] << 8)
            if not (1 <= lo <= hi <= 100 and 1 <= sp <= 386):
                return None
            out.append((sp, lo, hi))
        return rate, out

    # ── 定位整张表 ────────────────────────────────────────────
    def _locate(self) -> tuple[int, int]:
        """返回 (起始地址, 条数)。靠哨兵往前回溯，取最长的一段。"""
        pat = b"\xff\xff" + b"\x00" * 18
        best_cnt, best_start = 0, 0
        i = self.rom.find(pat)
        while i >= 0:
            end = BASE + i
            addr, cnt = end, 0
            while cnt < 400:
                if self._entry(addr - HDR) is None:
                    break
                addr -= HDR
                cnt += 1
            if cnt > best_cnt:
                best_cnt, best_start = cnt, addr
            i = self.rom.find(pat, i + 1)
        return best_start, best_cnt

    def _load(self) -> None:
        start, cnt = self._locate()
        self.base, self.count = start, cnt
        for k in range(cnt):
            e = self._entry(start + k * HDR)
            if e is None:
                continue
            g, m, ptrs = e
            info = {}
            for terrain, ptr in zip(TERRAINS, ptrs):
                if not ptr:
                    continue
                got = self._mons(ptr, terrain)
                if got:
                    info[terrain] = got
            if info and (g, m) not in self.maps:      # 重复条目取第一条
                self.maps[(g, m)] = info

    # ── 对外接口 ──────────────────────────────────────────────
    def get(self, group: int, num: int, terrain: str = "land"):
        """→ (encounterRate, [(species, minLv, maxLv), ...]) 或 None。"""
        return self.maps.get((group, num), {}).get(terrain)

    def terrains(self, group: int, num: int) -> list[str]:
        return list(self.maps.get((group, num), {}))

    def __len__(self) -> int:
        return len(self.maps)


_cache: dict[str, WildTable] = {}


def load(rom_path: str | Path) -> WildTable:
    """按 ROM 路径缓存（解析一次约 0.2 秒）。"""
    key = str(Path(rom_path).resolve())
    if key not in _cache:
        _cache[key] = WildTable(rom_path)
    return _cache[key]


if __name__ == "__main__":
    import sys

    from ... import paths

    t = load(sys.argv[1] if len(sys.argv) > 1 else paths.rom_for("FireRed"))
    print(f"表起始 {t.base:08X}，{t.count} 条，可用地图 {len(t)} 个")
    for key in ((3, 19), (3, 45), (3, 21)):
        got = t.get(*key)
        if not got:
            print(f"  {key[0]}.{key[1]}  无 land 数据")
            continue
        rate, mons = got
        print(f"  {key[0]}.{key[1]}  rate {rate}  " +
              " ".join(f"#{s}(L{a}-{b})" for s, a, b in mons))
