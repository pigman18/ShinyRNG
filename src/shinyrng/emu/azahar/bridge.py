"""
bridge.py - 让 Gen6 乱数和模拟器对上话（纯内部接口，走 Azahar RPC / UDP 45987）。

不开窗口菜单、不注入键盘，所以窗口被挡、被最小化都不影响。

内存地址来自 3DSRNGTool `Util/NTRSeedAPI.cs` 的 X/Y 表：

    BPOffset   = 0x1254F8   RNG 初始化函数（调用时 r0=状态区地址、r1=seed）
    MTOffset   = 0x8C52848  ★ 主 RNG：u16 下标 + 624 个 u32（2500 字节）
    TinyOffset = 0x08C52808 旁路 TinyMT（新档生成 TID/SID 用），**不是**生成宝可梦那颗
    IDOffset   = 0x08C79C3C 3DSRNGTool 写的是这里，实测不对，见 Emu.tid_sid

（ORAS 是 0x08C59E04 / 0x08C81340 / BP 0x125EC8，跑红蓝宝石时改 ADDR_* 即可。）

⚠ 上一版把 0x08C52808 那颗 TinyMT 当成主 RNG，结果一路错到底：

   · 它在对话 / 菜单 / 选择界面几乎不前进（0.6~1.3 步/秒）→ 「等帧」永远等不到，
     硬等 12 分钟还在原地；
   · 用它往后推 2 万步反查真实 EC / PID，全空。

真正的 RNG 在 0x8C52848，它就是游戏「取一次随机数」的那颗，约 60 步/秒在走。
「帧」= 这颗 RNG 产出一次随机数，和画面帧无关（画面 60fps 只是碰巧接近）。
"""

import os
import struct
import sys
import time

from ...core.mt import MEM_SIZE, MT
from .rpc import BTN, RPC

# ---- X/Y 内存地址 ----
ADDR_MT = 0x08C52848        # ★ 主 RNG：u16 下标 + 624×u32
ADDR_TINY = 0x08C52808      # 旁路 TinyMT（4×u32），生成宝可梦不用它
ADDR_ID = 0x08C79C2C        # 训练家卡片：u16 TID + u16 SID
ADDR_ID_LEGACY = 0x08C79C3C # 3DSRNGTool 表里写的是这里，实测读到的是另一段数据
GAME = "X/Y"


class Emu:
    """模拟器的薄封装：读内存、读档、按键、截图，全部走 RPC。"""

    def __init__(self, host="127.0.0.1", port=45987, timeout=3.0, retry=6):
        self.rpc = RPC(host=host, port=port, timeout=timeout)
        self.retry = retry

    # ---------- 基础 ----------
    def alive(self):
        try:
            self.rpc.process_list()
            return True
        except Exception:
            return False

    def process_name(self):
        try:
            procs = self.rpc.process_list()
        except Exception:
            return None
        for _pid, (_tid, name) in procs.items():
            if name.startswith("kujira") or name.startswith("sango"):
                return name
        return next((v[1] for v in procs.values()), None)

    def read(self, addr, n):
        """读内存，带重试（读档瞬间模拟器会忙几百毫秒）。"""
        last = None
        for _ in range(self.retry):
            try:
                d = self.rpc.read_mem(addr, n)
                if len(d) == n:
                    return d
                last = "只读到 %d/%d 字节" % (len(d), n)
            except Exception as exc:
                last = exc
            time.sleep(0.08)
        raise RuntimeError("读内存失败 %08X: %s" % (addr, last))

    # ---------- 状态 ----------
    def mt_state(self):
        """主 RNG 的完整状态（2500 字节）。这就是「种子 + 步数」的全部信息。"""
        return MT.from_mem(self.read(ADDR_MT, MEM_SIZE))

    def rng_index(self):
        """主 RNG 当前下标 0..623（一次只读 2 字节，够快，适合高频轮询）。"""
        raw = self.read(ADDR_MT, 2)
        return struct.unpack("<H", raw)[0]

    def tiny_state(self):
        """旁路 TinyMT 的 4 个字。只看不用于预测，留给人对表。"""
        raw = self.read(ADDR_TINY, 16)
        return struct.unpack("<4I", raw)

    def tid_sid(self):
        """训练家 TID/SID。

        ⚠ 别用 0x08C79C3C：那段读出来是 26474/2815，但这只火狐狸的 OT 明明是
        43210/セレナ。真正的 TID/SID 在 0x08C79C2C，和 PK6 里的 OT ID 完全对得上。
        用错地址会让每一项闪光判定都反过来。
        """
        tid, sid = struct.unpack("<HH", self.read(ADDR_ID, 4))
        return tid, sid

    # ---------- 操作 ----------
    def load_state(self, slot=1):
        return self.rpc.load_state(slot)

    def save_state(self, slot):
        return self.rpc.save_state(slot)

    def shot(self, path="shot.png"):
        return self.rpc.shot(path)

    def press(self, name, seconds=0.08):
        return self.rpc.press(name, seconds)

    def hold(self, name):
        """按住不放（值是按钮位掩码，见 azaharrpc.BTN）。"""
        mask = BTN.get(name, name) if isinstance(name, str) else name
        return self.rpc.set_input(mask)

    def release(self):
        return self.rpc.release()


# ---------------------------------------------------------------- 帧追踪

class Tracker:
    """把「内存里的实时状态」换算成「从锚点走了多少步」。

    MT 每步只就地改一个字，所以先用下标筛、再比整张表，
    5000 步里真正整表比对只有 8 次左右，够快。

    状态只能往前走（原地 twist 不回退），所以这里不回溯：
    每次从上一位置往后找，找到就更新，找不到就认为断了（冲过头 / 重载了）。
    """

    def __init__(self, mt_state, frame=0):
        self.rng = mt_state.clone() if isinstance(mt_state, MT) else MT.from_seed(mt_state)
        self.frame = frame
        self.lost = 0

    def reset(self, mt_state, frame=0):
        self.rng = mt_state.clone()
        self.frame = frame

    def advance_to(self, live, limit=20000):
        """推进到 live，返回当前步数；找不到返回 None（并自动重置锚点）。"""
        if self.rng.same(live):
            return self.frame
        for n in range(1, limit + 1):
            self.rng.next_uint()
            if self.rng.i == live.i and self.rng.mt == live.mt:
                self.frame += n
                return self.frame
        self.lost += 1
        self.reset(live)
        return None


def locate_offset(ref, live, span=50000):
    """把 live 定位成「相对参考状态 ref 的帧偏移」，可以是负数。

    这是整个 Gen6 定位的基石：载入同一份即时存档后，RNG 一定落在同一条
    序列上（存档里存着 RNG 状态），所以 ref 和 live 必然同源，差别只在
    「谁在前」。读状态的时刻会抖 ±十几帧，靠时间戳根本对不准，但靠状态
    本身比对是精确整数帧。

      · 先假设 live 在后：从 ref 往后找 live，得正偏移；
      · 找不到再假设 live 在前：从 live 往后找 ref，得负偏移。

    两个方向都找不到才算断链（换过存档 / 跑太远）。
    """
    if ref.same(live):
        return 0
    cur = ref.clone()
    for n in range(1, span + 1):
        cur.next_uint()
        if cur.same(live):
            return n
    cur = live.clone()
    for n in range(1, span + 1):
        cur.next_uint()
        if cur.same(ref):
            return -n
    return None


def advance(state, n):
    cur = state.clone()
    cur.advance(n)
    return cur


def rate(emu, seconds=1.5, interval=0.02):
    """量当前场景的推进速度，返回 (rng 步/秒, 世界帧/秒, 比值)。

    注意「世界帧」现在就是 RNG 自己：Gen6 里能自由走动时世界每帧消耗一次
    随机数，两者 1:1，所以比值恒为 1；在菜单里 RNG 会慢下来，比值不再是重点，
    看 rng 步/秒就够了。
    """
    s0 = emu.mt_state()
    idx0 = s0.i
    tr = Tracker(s0)
    t0 = time.time()
    n = 0
    while True:
        dt = time.time() - t0
        if dt >= seconds:
            break
        time.sleep(interval)
        got = tr.advance_to(emu.mt_state(), limit=20000)
        if got is not None:
            n = got
    dt = time.time() - t0
    idx1 = emu.rng_index()
    steps = n if n else ((idx1 - idx0) % 624)
    rng_rate = steps / dt if dt else 0.0
    return rng_rate, rng_rate, 1.0 if steps else 0.0


def track_speed(emu, seconds=1.5):
    rng_rate, _w, _r = rate(emu, seconds)
    return rng_rate, None


def fmt_state(state):
    if isinstance(state, MT):
        return "MT idx=%-3d mt[0]=%08X mt[i]=%08X" % (
            state.i, state.mt[0], state.mt[state.i])
    return " ".join("%08X" % x for x in state)


def state_str(emu):
    tid, sid = emu.tid_sid()
    st = emu.mt_state()
    return "主RNG %s\nTID/SID %d/%d  TSV %d" % (
        fmt_state(st), tid, sid, ((tid ^ sid) >> 4))


# ---------------------------------------------------------------- 画面回执
#
# 为什么留着重画面：RNG 只能告诉你「游戏取了几次随机数」，告诉不了你
# 「这次按键到底被谁吃掉了」。每次按键之后抓一张图，和按之前比，变没变一眼看出。
# 但**判定是不是闪光只认内存里的 PK6**（pokes.py），不靠截图。

def grab(emu, retry=3):
    """取一帧画面，返回 PIL.Image（失败返回 None）。"""
    for _ in range(retry):
        try:
            data, w, h = emu.rpc.screenshot()
        except Exception:
            data = None
        if data:
            try:
                import io

                from PIL import Image
                return Image.open(io.BytesIO(data)).convert("RGB")
            except Exception:
                return None
    return None


def screen_diff(a, b, threshold=32):
    """两张图的差异比例（0~1）。尺寸不一致直接算 1.0（= 换屏了）。"""
    if a is None or b is None:
        return 0.0
    if a.size != b.size:
        return 1.0
    try:
        from PIL import ImageChops
    except Exception:
        return 0.0
    d = ImageChops.difference(a, b).convert("L")
    hist = d.histogram()
    changed = sum(hist[threshold:])
    total = a.size[0] * a.size[1]
    return changed / float(total) if total else 0.0


def region_diff(a, b, box=None, threshold=32):
    """只在某个矩形区域里比（例如下屏对话框）。box=(l,t,r,b)。"""
    if a is None or b is None:
        return 0.0
    if box:
        a, b = a.crop(box), b.crop(box)
    return screen_diff(a, b, threshold)


def change_text(ratio):
    """把差异比例翻成一句人话。"""
    if ratio >= 0.25:
        return "整屏变了"
    if ratio >= 0.05:
        return "明显变化"
    if ratio >= 0.005:
        return "略有变化"
    return "几乎没变"
