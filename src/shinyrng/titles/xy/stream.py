"""
core.py - Gen6 乱数的公共底子：帧流、结果结构、闪光判定。

这一层不关心「这只宝可梦从哪来」，只提供三样东西：

    Stream  从某个 MT19937 状态开始，一帧一帧往下取数
    Result  一只宝可梦算出来的样子（帧 / PID / 个体 / 性格 / 特性 / 性别 / 闪光）
    闪光数学 TSV、TRV、PSV、PRV

「一帧」= 主 RNG 产出一次随机数（mt.MT.next_uint），不是画面帧。
对齐 3DSRNGTool：
    Core/RNGPool.cs     Nextuint() / rand(n)
    Core/RNGResult.cs   闪光判定
"""

from ...core.mt import MT  # noqa: F401

# ---------------------------------------------------------------- 基础数据

NATURES = [
    "勤奋", "怕寂寞", "勇敢", "固执", "顽皮",
    "大胆", "坦率", "悠闲", "淘气", "乐天",
    "胆小", "急躁", "认真", "爽朗", "天真",
    "内敛", "慢吞吞", "冷静", "害羞", "马虎",
    "温和", "温顺", "沉着", "慎重", "浮躁",
]

MASK32 = 0xFFFFFFFF


# ---------------------------------------------------------------- 闪光数学
#
# Gen6 的闪光只看 PID 的高低 16 位与训练家 ID 的异或：
#     xor = (PID >> 16) ^ (PID & 0xFFFF)
#     PSV = xor >> 4      TSV = (TID ^ SID) >> 4     PSV == TSV 即闪
#     PRV = xor & 0xF     TRV = (TID ^ SID) & 0xF    再相等则是「方块闪」

def tsv(tid, sid):
    return ((tid ^ sid) >> 4) & 0xFFFF


def trv(tid, sid):
    return (tid ^ sid) & 0xF


def psv(pid):
    return ((pid >> 16) ^ (pid & 0xFFFF)) >> 4 & 0xFFFF


def prv(pid):
    return ((pid >> 16) ^ (pid & 0xFFFF)) & 0xF


def is_shiny(pid, tsv_):
    return psv(pid) == tsv_


# ---------------------------------------------------------------- 帧流

class Stream:
    """从某个 MT19937 状态开始，一帧一帧往下取数。

    每次 nxt() = 推进一帧 + 取一个输出，与 C# 的 Nextuint() 一致。
    Gen6 没有「一次走一大步」的 advance，搜索时一帧就是一步。

    mt_state 传 mt.MT 对象（会被 clone，不会动到调用方的状态）。
    """

    __slots__ = ("rng", "frame")

    def __init__(self, mt_state, frame=0):
        self.rng = mt_state.clone() if isinstance(mt_state, MT) else MT.from_seed(mt_state)
        self.frame = frame

    def nxt(self):
        self.frame += 1
        return self.rng.next_uint()

    def rand(self, n):
        """等价 C# 的 rand(n)：取高位而不是取模。"""
        return (self.nxt() * n) >> 32

    def skip(self, n):
        for _ in range(n):
            self.rng.next_uint()
            self.frame += 1

    def clone(self):
        return Stream(self.rng, self.frame)


# ---------------------------------------------------------------- 结果

class Result:
    """一只宝可梦的算出来的全部信息。

    frame 是「按下 A 那一帧」，不是生成完成的帧——这样列出来的帧号
    可以直接喂给 hunt。frames_used 才是这条流程实际吃掉的步数。
    """

    __slots__ = ("frame", "ec", "pid", "ivs", "nature", "ability", "gender",
                 "shiny", "square", "sync", "hidden_power", "frames_used")

    def __init__(self):
        self.frame = self.ec = self.pid = 0
        self.ivs = [0] * 6
        self.nature = 0
        self.ability = 1
        self.gender = 0
        self.shiny = self.square = self.sync = False
        self.hidden_power = "?"
        self.frames_used = 0

    @property
    def iv_sum(self):
        return sum(self.ivs)

    @property
    def iv_text(self):
        return "/".join("%2d" % v for v in self.ivs)

    def __repr__(self):
        return ("帧%d PID=%08X 个体=%s 性格=%s 特性%d 性别%d %s"
                % (self.frame, self.pid, self.iv_text,
                   NATURES[self.nature], self.ability, self.gender,
                   "★" if self.shiny else ""))
