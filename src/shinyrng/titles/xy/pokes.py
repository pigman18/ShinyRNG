"""Gen6（X/Y/ORAS）内存里的宝可梦结构：解密、校验、解析。

为什么不能像 gen3 那样直接搜 PID：
Gen6 的 PK6 在内存里是**加密**的（0x08 之后 224 字节），而且从 Gen6 起
加密种子从 checksum 改成了文件开头的 **EC**（Encryption Constant）。
拿 checksum 当种子解出来的全是乱码 —— 这个坑踩过。

PK6，232 字节 = 0xE8（队伍里占 260 字节，后面 28 字节是战斗数值，同样加密）
    0x00  EC            u32   明文，加密种子
    0x04  Sanity        u16   明文，正常为 0
    0x06  Checksum      u16   明文，解密后 224 字节按 u16 求和取低 16 位
    0x08..0xE7          224 字节密文 = 4 个 56 字节的块，按 EC%24 打乱存放

四个块（这里是**解乱后**的线性偏移）
    A 0x08  物种/持有物/TID/SID/EXP/特性/PID/性格/EV/缎带
    B 0x40  昵称/招式/PP/个体值(0x74)
    C 0x78  最近 Handler、地理位置、NotOT 友好度
    D 0xB0  OT 名、相遇地点、球种、语言

打乱表不照抄 —— 抄来抄去最容易抄反（我抄反过一次，PID 读出 0）。
这里改成**按内容认块**：A 块有合法物种+合法性格，B 块有合法招式号+PP，
剩下的按名字是不是可打印 UTF-16 分出 D 块。
"""

BLOCK = 56
ENC_OFF = 0x08
ENC_LEN = 224
SIZE = 232          # 盒子里的 PK6
PARTY_SIZE = 260    # 队伍里的一格

MAX_SPECIES = 1025
MAX_MOVE = 1025
MAX_EXP = 3000000
MAX_NATURE = 24


def u16(b, o):
    return b[o] | (b[o + 1] << 8)


def u32(b, o):
    return b[o] | (b[o + 1] << 8) | (b[o + 2] << 16) | (b[o + 3] << 24)


def _xor_key(seed):
    """112 个 u16 密钥流：sv = sv*0x41C64E6D + 0x6073，取高 16 位。"""
    sv = seed
    out = []
    for _ in range(ENC_LEN // 2):
        sv = (sv * 0x41C64E6D + 0x6073) & 0xFFFFFFFF
        out.append(sv >> 16)
    return out


def decrypt(raw):
    """只做 XOR，不解乱。返回 232 字节（前 8 字节明文 + 224 字节已解密的块）。"""
    buf = bytearray(raw[:SIZE])
    for i, k in enumerate(_xor_key(u32(buf, 0))):
        o = ENC_OFF + i * 2
        buf[o] ^= k & 0xFF
        buf[o + 1] ^= (k >> 8) & 0xFF
    return bytes(buf)


def checksum_ok(raw):
    """checksum 是 224 字节按 u16 求和，与块顺序无关，所以不用解乱。"""
    ck = u16(raw, 0x06)
    if ck == 0:
        return False
    d = decrypt(raw)
    s = 0
    for i in range(ENC_OFF, ENC_OFF + ENC_LEN, 2):
        s += u16(d, i)
    return (s & 0xFFFF) == ck


def _slots(d):
    return [d[ENC_OFF + k * BLOCK:ENC_OFF + (k + 1) * BLOCK] for k in range(4)]


def _is_block_a(blk):
    sp = u16(blk, 0)
    if not (1 <= sp <= MAX_SPECIES):
        return False
    if blk[0x14] > MAX_NATURE:
        return False
    if u32(blk, 0x08) >= MAX_EXP:
        return False
    return True


def _is_block_b(blk):
    """招式号 + PP 都像话。B 块 +0x1A 是 4 个招式，+0x22 是 4 个 PP。"""
    if not any(blk):
        return False
    moves = [u16(blk, 0x1A + 2 * i) for i in range(4)]
    if any(m > MAX_MOVE for m in moves):
        return False
    pps = list(blk[0x22:0x26])
    if any(p > 40 for p in pps):
        return False
    # 有招式就该有 PP（不然是空招式）
    if not all((m == 0) or (p > 0) for m, p in zip(moves, pps)):
        return False
    # 新拿到的宝可梦一定带招式，或者至少带昵称
    return any(moves) or _name_ok(blk)


def _name_ok(blk):
    raw = blk[0:32]
    try:
        s = raw.decode("utf-16-le")
    except UnicodeDecodeError:
        return False
    s = s.split("\x00")[0]
    return all(0x20 <= ord(c) <= 0xFFFF and c not in "\ufffd" for c in s)


def parse(raw):
    """解密 + 按内容认块 + 取出我们关心的字段。"""
    d = decrypt(raw)
    slots = _slots(d)

    slot_a = next((k for k, s in enumerate(slots) if _is_block_a(s)), None)
    if slot_a is None:
        return None
    a = slots[slot_a]

    rest = [k for k in range(4) if k != slot_a]
    slot_b = next((k for k in rest if _is_block_b(slots[k])), None)
    b = slots[slot_b] if slot_b is not None else None

    return {
        "ec": u32(raw, 0x00),
        "ck": u16(raw, 0x06),
        "slot_a": slot_a,
        "species": u16(a, 0x00),
        "item": u16(a, 0x02),
        "tid": u16(a, 0x04),
        "sid": u16(a, 0x06),
        "exp": u32(a, 0x08),
        "ability": a[0x0C],
        "ability_num": a[0x0D],
        "pid": u32(a, 0x10),
        "nature": a[0x14],
        "gender": (a[0x15] >> 1) & 3,
        "ivs": _ivs(b),
        "moves": [u16(b, 0x1A + 2 * i) for i in range(4)] if b else None,
        "nickname": _nickname(b) if b else None,
        "ot_name": _ot_name(slots),
        "slot_b": slot_b,
    }


def _ivs(b):
    """个体值 u32 的位序是 HP/攻/防/**速**/特攻/特防，返回按 HP,攻,防,特攻,特防,速 排。

    这个位序踩过一次：按常识排成 攻/防/特攻/特防/速 会让特攻和特防、速度整体错位，
    反推出来的六项数值和游戏截图对不上。
    """
    if b is None:
        return None
    v = u32(b, 0x34)
    raw = [(v >> (5 * i)) & 0x1F for i in range(6)]   # HP, Atk, Def, Spe, SpA, SpD
    return [raw[0], raw[1], raw[2], raw[4], raw[5], raw[3]]


def _nickname(b):
    s = b[0:32].decode("utf-16-le", "replace").split("\x00")[0]
    return s or None


def _ot_name(slots):
    for blk in slots:
        if blk[0:2] == b"\x00\x00":
            continue
        if _is_block_a(blk) or _is_block_b(blk):
            continue
        raw = blk[0:32]
        try:
            s = raw.decode("utf-16-le").split("\x00")[0]
        except UnicodeDecodeError:
            continue
        if s and all(0x20 <= ord(c) for c in s):
            return s
    return None


def shiny_of(pid, tid, sid):
    """Gen6 闪光判定：PSV == TSV。"""
    psv = ((pid >> 16) ^ (pid & 0xFFFF)) >> 4
    tsv = ((tid ^ sid) >> 4) & 0xFFF
    return psv == tsv


def psv_of(pid):
    return ((pid >> 16) ^ (pid & 0xFFFF)) >> 4


def tsv_of(tid, sid):
    return ((tid ^ sid) >> 4) & 0xFFF


def looks_like_pk6(buf, o, tid=None):
    """判断 buf[o:o+232] 是不是一个 PK6。tid 给了就要求 A 块 OT ID 对得上。"""
    if o + SIZE > len(buf):
        return None
    if not checksum_ok(buf[o:o + SIZE]):
        return None
    p = parse(buf[o:o + SIZE])
    if p is None:
        return None
    if tid is not None and p["tid"] != tid:
        return None
    return p


# ---------------------------------------------------------------- 从内存里读
#
# 这就是「获取那一瞬间」的入口：按下确定之后，游戏立刻把这 232 字节写进
# 0x08CE1CE8（另有一份副本在 0x0838DE00）。读出来解一下，PID 是不是闪光
# 当场就能判定，不需要等任何对话/演出。

SCAN_LO = 0x08C00000
SCAN_HI = 0x08E00000
SCAN_CHUNK = 0x40000

# 拿到手的那只礼物宝可梦就落在这里（副本在 0x0838DE00）。
# 先直读这一个点，几百毫秒就够；读不到再退回全内存扫。
ADDR_GIFT = 0x08CE1CE8


def read_at(emu, addr):
    """直读某一个地址上的 PK6；不是一个合法 PK6 就返回 None。"""
    try:
        raw = emu.read(addr, SIZE)
    except Exception:
        return None
    if len(raw) < SIZE or not checksum_ok(raw):
        return None
    p = parse(raw)
    if not p or not (1 <= p["species"] <= MAX_SPECIES):
        return None
    p["addr"] = addr
    return p


def scan(emu, lo=SCAN_LO, hi=SCAN_HI):
    """扫一段内存，返回所有 checksum 通过的 PK6（同一个可能有多份副本）。"""
    out = []
    seen = set()
    a = lo
    while a < hi:
        d = emu.rpc.read_mem(a, SCAN_CHUNK)
        n = len(d) - SIZE
        o = 0
        while o < n:
            if (d[o] or d[o + 1]) and (d[o + 6] or d[o + 7]):
                raw = d[o:o + SIZE]
                if checksum_ok(raw):
                    p = parse(raw)
                    if p and 1 <= p["species"] <= MAX_SPECIES:
                        key = (p["ec"], p["pid"])
                        if key not in seen:
                            seen.add(key)
                            p["addr"] = a + o
                            out.append(p)
            o += 4
        a += SCAN_CHUNK
    return out


def newest(before, after):
    """挑出「按之前没有、按之后才有」的 PK6 —— 就是你刚拿到的那只。"""
    old = {(p["ec"], p["pid"]) for p in before}
    return [p for p in after if (p["ec"], p["pid"]) not in old]

