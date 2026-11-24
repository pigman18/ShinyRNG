"""gen6.scenes — X / Y 的游戏实现。

目前只有「礼物宝可梦」真正跑通（御三家领取，按一次 A 就获取）；
其余六个场景先挂成 ready=False，面板会把它们置灰，避免点了白等。

页签文字与顺序由 gen3 那七个场景定死（framework.registry.CANON），
这里只补「X/Y 这一款游戏怎么跑」，需要时用 hint 覆盖玩法说明 ——
因为 X/Y 的「按一次 A」和火红的「是/否光标」不是一回事。

与 gen3 的差别（写文档时要强调）：
    · adv 不是绝对 advance，而是「相对锚点的帧号」。锚点存在 gen6/.anchor.json，
      所以列点和抓取必须用同一份锚点，否则帧号会漂。
    · hold 单位是**秒**（gen3 是帧）。
    · 进入场景前要 --load 即时存档，因为 X/Y 的种子每次开机都变。
"""
from __future__ import annotations

from ..registry import register_game, register_action, add

GEN = "gen6"
SCRIPT = "shinyrng.titles.xy"


def _num(p: dict, key: str, default: str) -> str:
    v = p.get(key)
    return str(v) if v not in (None, "") else default


def _gift_args(action: str, p: dict) -> list:
    load = _num(p, "load", "1")         # 默认读 slot 1：每次从同一状态起算，帧号才稳
    frames = _num(p, "frames", "20000")
    settle = _num(p, "settle", "6")
    base = ["--settle", settle, "--gender-ratio",
            _num(p, "gender_ratio", "31")]
    if load:
        base = ["--load", load] + base
    adv = (p.get("adv") or "").strip()
    if action == "list" or not adv:
        return ["list", "gift", "--frames", frames] + base
    return ["hunt", "gift", adv] + base


register_game(GEN, "Gen6 X/Y", note="3DS · 礼物 / 定点 已接", default_script=SCRIPT)

# X/Y 没有 .sav 可以离线解析：读存档 / 同步 / 试玩这三条都是火红那边的工具，
# 这里不登记 —— 面板上点了会被明确拦住，而不是白跑一次然后报错。
# 「读宝可梦」目前只做到内存扫描（species/PID/个体/闪光），还拼不出面板
# 要的等级、HP、中文名，所以先置灰，等界面数据补齐再打开。
register_action(GEN, "play", ["play"])
register_action(GEN, "pokes", ["pokes"], ready=False,
                note="X/Y 的「宝可梦」页签还没接入：内存里能读到 PID/个体，"
                     "但等级、HP、中文名还没有来源，先不给半截数据。")

add("gift", GEN, name="② 礼物宝可梦", script=SCRIPT,
    hint=("停在能「按一次 A 就领取」的那一屏（比如火狐狸选择界面），存好即时存档。"
          "列点和抓取共用同一份锚点，帧号才对得上。"
          "性别比例按御三家的 87.5% 雄（31）算；别的宝可梦按它的比例字节改。"),
    list_fields=(("frames", "搜索范围", "20000"),
                 ("load", "即时存档槽", "1"),
                 ("settle", "读档后等几秒", "3"),
                 ("gender_ratio", "雌性比例", "31",
                  "31=87.5%雄 127=1:1 255=固定雄")),
    get_fields=(),
    to_args=_gift_args)

add("press", GEN, script=SCRIPT, ready=False,
    note="X/Y 的定点传说还没接入：生成那一帧的内存入口还没确认。")

add("talk", GEN, script=SCRIPT, ready=False,
    note="X/Y 的对话遇敌还没接入：触发路径与礼物不同，尚未验证。")

add("wild", GEN, script=SCRIPT, ready=False, cols="wild",
    note="X/Y 的野生遇敌还没接入：取数路径和礼物宝可梦不同，尚未验证。")

add("fossil", GEN, script=SCRIPT, ready=False,
    note="X/Y 的化石复活还没接入。")

add("rock", GEN, script=SCRIPT, ready=False, cols="wild",
    note="X/Y 的碎岩还没接入。")

add("egg", GEN, script=SCRIPT, ready=False,
    note="X/Y 孵蛋还没接入：父母个体传递与蛋位消耗属于复杂场景。")
