"""
mt.py - MT19937，Gen6（X / Y）真正用来生成宝可梦的那颗 RNG。

这条是回头看 3DSRNGTool `Util/NTRSeedAPI.cs` 才定下来的：

    case 0: case 1:   // X / Y
        BPOffset  = 0x1254F8;    // RNG 初始化函数（r1 = seed）
        MTOffset  = 0x8c52848;   // ★ 主 RNG：u16 下标 + 624 个 u32
        TinyOffset= 0x08c52808;  // 旁路 TinyMT，不是生成用的那颗
        IDOffset  = 0x08C79C3C;

以前把 0x08C52808 那颗 TinyMT 当成主 RNG，于是：
  · 它在对话 / 选择界面几乎不推进（实测 0.6~1.3 步/秒）——所以「等帧」永远等不到；
  · 用它往后推 2 万步反查真实 EC / PID，一个都对不上。
真正的主 RNG 在 0x8C52848，它每产出一次随机数就动一次，约 60 步/秒。

内存布局（和 `RNG/MT.cs` 的 copy 构造函数一模一样，共 2500 字节）：

    +0x00  int16  index        当前下标 0..623
    +0x02  u16    (padding)
    +0x04  u32×624             状态数组

推进方式是 Cokus 的「原地 twist」：每次只就地改写 _mt[index]，
所以内存里那 624 个字**就是**当前状态，读到就能往后接着算，不需要知道 seed。

对齐 3DSRNGTool：
    RNG/MT.cs               Generateuint() / init()
    Core/RNGPool.cs         Nextuint() / rand(n)
"""

MASK32 = 0xFFFFFFFF
N = 624
M = 397
MATRIX_A = 0x9908B0DF
UPPER_MASK = 0x80000000
LOWER_MASK = 0x7FFFFFFF
TEMPER_B = 0x9D2C5680
TEMPER_C = 0xEFC60000

MEM_SIZE = 4 + N * 4          # 2500 字节


# ---------------------------------------------------------------- 内核

class MT:
    """MT19937。i 是下标，mt 是 624 个 u32 的列表（会被就地改写）。

    这个类是可变的、单向前进的，和游戏内存里的东西一一对应：
        MT.from_mem(raw)  →  MT(i, mt)
        mt.next_uint()    →  产出游戏「取一次随机数」的那个值
    """

    __slots__ = ("i", "mt")

    def __init__(self, i=0, mt=None):
        self.i = i & 0xFFFF
        self.mt = list(mt) if mt is not None else [0] * N

    # ---------- 构造 ----------
    @classmethod
    def from_mem(cls, raw):
        """从内存原样 2500 字节构造（u16 下标 + 624 个 u32）。"""
        if len(raw) < MEM_SIZE:
            raise ValueError("MT 状态要 %d 字节，只读到 %d" % (MEM_SIZE, len(raw)))
        i = raw[0] | (raw[1] << 8)
        mt = [int.from_bytes(raw[4 + 4 * k:8 + 4 * k], "little") for k in range(N)]
        return cls(i, mt)

    def to_mem(self):
        """还原成内存布局（存锚点 / 写回去都用它）。"""
        b = bytearray(MEM_SIZE)
        b[0] = self.i & 0xFF
        b[1] = (self.i >> 8) & 0xFF
        for k, v in enumerate(self.mt):
            b[4 + 4 * k:8 + 4 * k] = (v & MASK32).to_bytes(4, "little")
        return bytes(b)

    @classmethod
    def from_seed(cls, seed):
        """等价 C# 的 `new MersenneTwister(seed)` → init(seed)，下标归 0。"""
        seed &= MASK32
        mt = [0] * N
        mt[0] = seed
        for k in range(1, N):
            prev = mt[k - 1]
            mt[k] = (1812433253 * (prev ^ (prev >> 30)) + k) & MASK32
        return cls(0, mt)

    # ---------- 推进 ----------
    def next_uint(self):
        """等价 C# Generateuint()：先就地 twist 出一个字，再 temper 输出。"""
        i = self.i
        mt = self.mt
        kk = i + 1 if i < N - 1 else 0
        jj = i + M if i < N - M else i + M - N
        y = (mt[i] & UPPER_MASK) | (mt[kk] & LOWER_MASK)
        v = mt[jj] ^ (y >> 1)
        if y & 1:
            v ^= MATRIX_A
        v &= MASK32
        mt[i] = v

        y = v
        y ^= y >> 11
        y ^= (y << 7) & TEMPER_B
        y ^= (y << 15) & TEMPER_C
        y ^= y >> 18

        self.i = kk
        return y & MASK32

    def rand(self, n):
        """等价 C# 的 rand(n)：取乘积高位，不是取模。"""
        return (self.next_uint() * n) >> 32

    def advance(self, n):
        for _ in range(n):
            self.next_uint()
        return self

    # ---------- 比较 / 复制 ----------
    def clone(self):
        return MT(self.i, self.mt)

    def same(self, other):
        return self.i == other.i and self.mt == other.mt

    def __eq__(self, other):
        return isinstance(other, MT) and self.same(other)

    def __repr__(self):
        return "MT(i=%d, mt[0]=%08X, mt[i]=%08X)" % (
            self.i, self.mt[0], self.mt[self.i])


# ---------------------------------------------------------------- 便捷函数

def from_seed(seed):
    return MT.from_seed(seed)


def dist(a, b, limit=20000):
    """从状态 a 走到 b 需要多少步（走不到返回 None）。

    MT 每步只改一个字，所以先用「下标对上」做筛，再比整张表，
    比逐字比较快得多（5000 步里只真正比对 8 次左右）。
    """
    if a.same(b):
        return 0
    cur = a.clone()
    for n in range(1, limit + 1):
        cur.next_uint()
        if cur.i == b.i and cur.mt == b.mt:
            return n
    return None


# ---------------------------------------------------------------- 自测

def _selftest():
    # mt19937ar 官方测试向量：seed = 5489，前 4 个输出
    want = [0xD091BB5C, 0x22AE9EF6, 0xE7E1FAEE, 0xD5C31F79]
    r = MT.from_seed(5489)
    got = [r.next_uint() for _ in range(4)]
    assert got == want, "seed=5489 输出不对：%s" % [hex(x) for x in got]

    # 内存往返
    s = MT.from_seed(123456789)
    s.advance(777)
    back = MT.from_mem(s.to_mem())
    assert back.same(s), "to_mem / from_mem 不一致"
    assert back.next_uint() == s.next_uint(), "往返之后输出不一致"

    # 位置还原
    t = MT.from_seed(0xCAFE)
    t.advance(1500)
    assert dist(MT.from_seed(0xCAFE), t, limit=2000) == 1500

    print("mt selftest ok（seed=5489 前 4 个：%s）"
          % " ".join("%08X" % x for x in got))


if __name__ == "__main__":
    _selftest()
