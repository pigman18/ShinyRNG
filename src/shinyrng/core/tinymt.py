"""
tinymt.py - TinyMT32，Gen 6（XY / ORAS）用来生成宝可梦的那颗 RNG。

逐行对齐 3DSRNGTool `RNG/TinyMT.cs`：
    init(seed)  -> status = [seed, mat1, mat2, tmat] 再 loop 8 次 PRE_LOOP
    nextState() -> 一次状态推进（游戏里 = 推进一帧）
    temper()    -> 从当前状态取一个 32bit 输出（不推进）

区别只有一处：这里额外提供「从内存里的 4 个 u32 直接构造」和
「按状态回放匹配」的能力——因为我们是直接读游戏内存的种子，
不需要知道它是从哪个 seed 初始化来的。

⚠ 一个容易踩的点：C# 的 Nextuint() 是「先推进、再 temper」。
   所以内存里读到的状态 S，对应的是「还没产出下一个数」的位置；
   S 产出的第一个数 = temper(nextState(S))。
"""

MASK32 = 0xFFFFFFFF

MAT1 = 0x8F7011EE
MAT2 = 0xFC78FF1F
TMAT = 0x3793FDFF

TINYMT32_MASK = 0x7FFFFFFF
SH0 = 1
SH1 = 10
SH8 = 8
MIN_LOOP = 8
PRE_LOOP = 8


class TinyMT:
    """TinyMT32。status 是 4 个 u32 的列表，和游戏内存里的 4 个字一一对应。"""

    __slots__ = ("status",)

    def __init__(self, seed_or_state):
        if isinstance(seed_or_state, (list, tuple)):
            self.status = [x & MASK32 for x in seed_or_state]
        else:
            self.status = [0, 0, 0, 0]
            self.init(seed_or_state & MASK32)

    # ---------- 与 C# 完全一致的部分 ----------
    def init(self, seed):
        s = [seed & MASK32, MAT1, MAT2, TMAT]
        for i in range(1, MIN_LOOP):
            prev = s[(i - 1) & 3]
            s[i & 3] ^= (i + 1812433253 * (prev ^ (prev >> 30))) & MASK32
        self.status = s
        self._period_certification()
        for _ in range(PRE_LOOP):
            self.next_state()

    def _period_certification(self):
        s = self.status
        if (s[0] & TINYMT32_MASK) == 0 and s[1] == 0 and s[2] == 0 and s[3] == 0:
            self.status = [ord("T"), ord("I"), ord("N"), ord("Y")]

    def next_state(self):
        s = self.status
        y = s[3]
        x = (s[0] & TINYMT32_MASK) ^ s[1] ^ s[2]
        x ^= (x << SH0) & MASK32
        y ^= (y >> SH0) ^ x
        s[0] = s[1]
        s[1] = s[2]
        s[2] = (x ^ (y << SH1)) & MASK32
        s[3] = y & MASK32
        if y & 1:
            s[1] ^= MAT1
            s[2] ^= MAT2
        return self

    def temper(self):
        s = self.status
        t0 = s[3]
        t1 = (s[0] + (s[2] >> SH8)) & MASK32
        t0 ^= t1
        if t1 & 1:
            t0 ^= TMAT
        return t0 & MASK32

    # ---------- 我们自己的便捷接口 ----------
    def next_uint(self):
        """等价 C# Nextuint()：先推进，再 temper。"""
        self.next_state()
        return self.temper()

    def copy(self):
        return TinyMT(self.status)

    def state_tuple(self):
        return tuple(self.status)

    def __repr__(self):
        return "TinyMT(" + ", ".join("0x%08X" % x for x in self.status) + ")"


def temper_of(state):
    """给一个状态元组，直接算它产出的数（不推进）。"""
    s = state
    t0 = s[3]
    t1 = (s[0] + (s[2] >> SH8)) & MASK32
    t0 ^= t1
    if t1 & 1:
        t0 ^= TMAT
    return t0 & MASK32


def step(state):
    """纯函数版推进，比建对象快得多，搜索成千上万帧时用它。"""
    s0, s1, s2, s3 = state
    y = s3
    x = (s0 & TINYMT32_MASK) ^ s1 ^ s2
    x ^= (x << SH0) & MASK32
    y ^= (y >> SH0) ^ x
    ns2 = (x ^ (y << SH1)) & MASK32
    if y & 1:
        ns1 = s2 ^ MAT1
        ns2 ^= MAT2
    else:
        ns1 = s2
    return (s1, ns1, ns2, y & MASK32)


def run(state, n):
    """从 state 往后走 n 步，返回第 n 步之后的状态（纯函数，搜索时用）。"""
    for _ in range(n):
        state = step(state)
    return state


# ---------------- 自测 ----------------
def _selftest():
    a = TinyMT(1)
    seq1 = [a.next_uint() for _ in range(8)]
    b = TinyMT(1)
    seq2 = [b.next_uint() for _ in range(8)]
    assert seq1 == seq2, "同种子必须复现"

    # 纯函数版与类版一致
    t = TinyMT(0xCAFEBABE)
    st = t.state_tuple()
    for _ in range(200):
        st = step(st)
        t.next_state()
        assert st == t.state_tuple(), "step 与 next_state 不一致"

    # temper_of 与类版一致
    t = TinyMT(0xDEADBEEF)
    st = t.state_tuple()
    nxt = step(st)
    assert temper_of(nxt) == t.copy().next_uint(), "temper_of 与 next_uint 不一致"

    print("tinymt selftest ok")
    print("seed=1 前 8 个输出:", " ".join("%08X" % x for x in seq1))


if __name__ == "__main__":
    _selftest()
