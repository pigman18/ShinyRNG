"""
anchor.py - 锚点：记住「这次是从哪一帧开始算的」。

Gen6 的种子每开一次游戏就换一次，所以帧号只能是**相对于某次读数**的。
`list` 时把当时的主 RNG 状态存下来，`hunt` 拿它当起点，两次命令的帧号才对得上。

存的是完整的 MT19937 状态（下标 + 624 个 u32，约 5KB 十六进制），
所以载入之后连 seed 都不需要知道，直接往后推就行。

存成 var/anchor/xy.json（运行态，不进 git；方便直接 cat 看）。
"""

import json
import os
import time

from ... import paths
from ...core.mt import MT

DEFAULT_PATH = str(paths.var("anchor", "xy.json"))


def save(state, tid, sid, kind_key, frame=0, path=None):
    data = dict(mt=state.to_mem().hex(), index=state.i, frame=frame,
                tid=tid, sid=sid, kind=kind_key,
                ts=time.time(), at=time.strftime("%Y-%m-%d %H:%M:%S"))
    with open(path or DEFAULT_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    return data


def load(path=None):
    p = path or DEFAULT_PATH
    if not os.path.exists(p):
        return None
    try:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
    except Exception:
        return None
    if "mt" not in d:
        return None                       # 旧版 TinyMT 锚点，直接作废
    d["state"] = MT.from_mem(bytes.fromhex(d["mt"]))
    # 旧版本存的是 mode=，统一成 kind=
    if "kind" not in d and "mode" in d:
        d["kind"] = d["mode"]
    d.setdefault("frame", 0)
    return d


def clear(path=None):
    p = path or DEFAULT_PATH
    if os.path.exists(p):
        os.remove(p)
        return True
    return False


def describe(d):
    if not d:
        return "（没有锚点）"
    return "MT idx=%d  TID/SID %d/%d  类型 %s  基准帧 %d  %s" % (
        d["state"].i, d["tid"], d["sid"],
        d.get("kind", "?"), d.get("frame", 0), d.get("at", ""))


def set_meta(key, value, path=None):
    """往锚点文件里补一条元信息（可达帧奇偶等），不动 MT 状态。"""
    p = path or DEFAULT_PATH
    if not os.path.exists(p):
        return
    try:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
    except Exception:
        return
    d[key] = value
    with open(p, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)
