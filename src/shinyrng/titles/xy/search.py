"""
search.py - 沿着帧流往后扫，找闪光点 / 反查某一帧。

参数 params 是 generate.generate() 的实参（由 kinds.Kind.params() 生成），
所以这里不认识「类型」，只认识「用哪套参数算」。

「帧」= 主 RNG 产出一次随机数。因为 MT19937 每步只就地改一个字，
顺序扫的时候让主状态一路往前走、每帧只 clone 一份给 generate() 用，
比「每帧从头 advance(i)」快得多（那样是 O(n²)）。
"""

from .stream import Stream
from .generate import generate


def _walk(state, start_frame, step=1):
    """从 start_frame 开始，每隔 step 帧产出 (帧号, 状态)。

    ★ step 不是性能优化，是**可达性**：游戏的 RNG 每「画面帧」固定走 2 步，
      所以主 RNG 只会停在偶数帧上（读内存读到的永远是偶数帧，按键也只会在
      画面帧边界生效）。奇数帧算出来的宝可梦在游戏里永远抓不到，
      实时扫描必须 step=2，否则表里一半的点是幽灵。
    """
    cur = state.clone()
    if start_frame:
        cur.advance(start_frame)
    i = start_frame
    while True:
        yield i, cur
        cur.advance(step) if step > 1 else cur.next_uint()
        i += step


def at(state, frame, params, tsv_, trv_):
    """只看第 frame 帧（相对 state）会出什么。"""
    cur = state.clone()
    if frame:
        cur.advance(frame)
    return generate(Stream(cur, frame), tsv_, trv_, **params)


def scan(state, frames, params, tsv_, trv_, start_frame=0):
    """逐帧扫 frames 次，返回全部结果（含非闪）。"""
    out = []
    for i, cur in _walk(state, start_frame):
        if i >= start_frame + frames:
            break
        out.append(generate(Stream(cur, i), tsv_, trv_, **params))
    return out


def shinies(state, frames, params, tsv_, trv_, start_frame=0, step=1):
    """每隔 step 帧扫一次 steps 跨度的窗口，只留闪光点。"""
    out = []
    for i, cur in _walk(state, start_frame, step):
        if i >= start_frame + frames:
            break
        rt = generate(Stream(cur, i), tsv_, trv_, **params)
        if rt.shiny:
            out.append(rt)
    return out


def first_shiny(state, frames, params, tsv_, trv_, start_frame=0, step=1):
    """找到第一个闪光点就停，找不到返回 None。"""
    for i, cur in _walk(state, start_frame, step):
        if i >= start_frame + frames:
            break
        rt = generate(Stream(cur, i), tsv_, trv_, **params)
        if rt.shiny:
            return rt
    return None


def locate(state, start_frame, frames, params, tsv_, trv_, ec=None, pid=None):
    """反查：从 start_frame 起 frames 帧内，哪一帧会生成这个 EC / PID。

    这就是 gen3 的 `_find_adv`：按完之后拿真实 EC/PID 回来对，对得上说明
    「这一帧确实是我按出来的」，顺便得到误差（实际帧 vs 目标帧）。
    优先按 EC —— EC 是按下之后第一个从 RNG 取的数，最干净。
    """
    start_frame = max(0, start_frame)
    for i, cur in _walk(state, start_frame):
        if i >= start_frame + frames:
            break
        rt = generate(Stream(cur, i), tsv_, trv_, **params)
        if ec is not None and rt.ec == ec:
            return rt
        if ec is None and pid is not None and rt.pid == pid:
            return rt
    return None
