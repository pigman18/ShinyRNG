"""gen3.scenes — 火红 / 叶绿 的七种刷闪场景。

页签只有一套（顺序见 titles.registry.CANON），这里只负责给这七个场景
各挂一份「火红实现」：入口脚本是 rng.py，参数翻译沿用原来的写法。

以前这段逻辑写死在 webui.build_args 里，一页一个 if；搬到注册表之后，
面板不再关心「火红那个页签该拼哪几个参数」，新世代也不用改面板。
"""
from __future__ import annotations

from ..registry import register_game, register_action, add

GEN = "gen3"
# 入口模块名：面板会用 `python -m <SCRIPT>` 拉起子进程
SCRIPT = "shinyrng.titles.frlg"


def _num(p: dict, key: str, default: str) -> str:
    v = p.get(key)
    return str(v) if v not in (None, "") else default


def _adv(p: dict) -> str:
    return (p.get("adv") or "").strip()


# ── ① 定点 ────────────────────────────────────────────────
def _press_args(action: str, p: dict) -> list:
    frames, hold = _num(p, "frames", "100000"), _num(p, "hold", "3")
    if action == "list":
        return ["--frames", frames, "--hold", hold]
    adv = _adv(p)
    return (["press", adv, "--hold", hold] if adv
            else ["auto", "--frames", frames, "--hold", hold])


# ── ② 礼物 ────────────────────────────────────────────────
def _gift_args(action: str, p: dict) -> list:
    frames = _num(p, "frames", "30000")
    base = ["--hold", _num(p, "hold", "3"), "--repeat", _num(p, "repeat", "2")]
    if action == "list":
        return ["gift", "--plan", "--frames", frames] + base
    adv = _adv(p)
    return (["gift", adv] + base if adv
            else ["gift", "--frames", frames] + base)


# ── ③ 对话遇敌 ────────────────────────────────────────────
def _talk_args(action: str, p: dict) -> list:
    frames = _num(p, "frames", "30000")
    base = ["--hold", _num(p, "hold", "3")]
    if action == "list":
        return ["talk", "--plan", "--frames", frames] + base
    adv = _adv(p)
    return (["talk", adv] + base if adv
            else ["talk", "--frames", frames] + base)


# ── ④ 野生 / ⑥ 碎岩（同一套遇敌表）────────────────────────
def _wild_args(action: str, p: dict):
    def run(terrain: str | None):
        base = ["--hold", _num(p, "hold", "3"),
                "--jobs", _num(p, "jobs", "1"),
                "--scan", _num(p, "scan", "20"),
                "--frames", _num(p, "frames", "200000")]
        spe = (p.get("species") or "").strip()
        if spe:
            base += ["--species", spe]
        if terrain:
            base += ["--terrain", terrain]
        if action == "list":
            return ["wild", "--plan"] + base
        adv = _adv(p)
        return (["wild", adv] + base if adv else ["wild"] + base)
    return run


# ── ⑤ 化石 ────────────────────────────────────────────────
def _fossil_args(action: str, p: dict) -> list:
    frames, hold, gap = (_num(p, "frames", "30000"),
                         _num(p, "hold", "3"), _num(p, "gap", "900"))
    if action == "list":
        return ["fossil", "--plan", "--hold", hold, "--gap", gap, "--frames", frames]
    adv = _adv(p)
    return (["fossil", adv, "--hold", hold, "--gap", gap] if adv
            else ["fossil", "--hold", hold, "--gap", gap, "--frames", frames])


# ── ⑦ 培育屋的蛋 ──────────────────────────────────────────
def _egg_args(action: str, p: dict) -> list:
    frames = _num(p, "frames", "200000")
    if action == "list":
        return ["eggplan", "--frames", frames]
    adv = _adv(p)
    if action == "probe":
        return ["eggprobe", "--points", adv, "--frames", frames]
    return ["eggget", adv] if adv else ["egglist", "--frames", frames]


def _wild_factory(terrain: str | None):
    def to_args(action: str, p: dict) -> list:
        return _wild_args(action, p)(terrain)
    return to_args


register_game(GEN, "Gen3 火红/叶绿", note="GBA · 甜甜气息 / 定点 / 培育屋",
              default_script=SCRIPT)

# 不属于七种场景的四个按钮：读存档 / 同步存档 / 试玩 / 读宝可梦。
# 火红这边全部走 .sav，纯 CPU，不用开模拟器。
for _a in ("sav", "sync", "play", "pokes"):
    register_action(GEN, _a, [_a])

add("press", GEN, name="① 定点宝可梦", script=SCRIPT,
    hint="停在神兽 / 定点面前，按 A 之前存即时存档。advance 就是按 A 的时机。",
    list_fields=(("frames", "搜索范围", "100000"),),
    get_fields=(("hold", "按住帧数", "3"),),
    to_args=_press_args)

add("gift", GEN, name="② 礼物宝可梦", script=SCRIPT,
    hint="停在「要 XX 可以吗」的是/否，光标在「是」上，存即时存档。",
    list_fields=(("frames", "搜索范围", "30000"),),
    get_fields=(("hold", "按住帧数", "3"), ("repeat", "领取按键数", "2")),
    to_args=_gift_args)

add("talk", GEN, name="③ 对话遇敌", script=SCRIPT,
    hint="停在触发对话前一按，存即时存档。",
    list_fields=(("frames", "搜索范围", "30000"),),
    get_fields=(("hold", "按住帧数", "3"),),
    to_args=_talk_args)

add("wild", GEN, name="④ 野生遇敌", script=SCRIPT, cols="wild",
    hint="站在草丛里用甜甜香气触发遇敌，存档停在按 A 之前。同槽值永远是同一只。",
    list_fields=(("frames", "搜索范围", "200000"),
                 ("jobs", "并行实例", "1"),
                 ("species", "物种编号", "", "全部")),
    get_fields=(("hold", "按住帧数", "3"), ("scan", "每点最多试", "20")),
    to_args=_wild_factory(None))

add("fossil", GEN, name="⑤ 化石复活", script=SCRIPT,
    hint="交完化石走出研究所再进来，停在「化石已经复活好了」这一屏。",
    list_fields=(("frames", "搜索范围", "30000"),),
    get_fields=(("hold", "按住帧数", "3"), ("gap", "按键间隔", "900")),
    to_args=_fossil_args)

add("rock", GEN, name="⑥ 碎岩", script=SCRIPT, cols="wild",
    hint="站在石头前（面朝石头），按 A 之前存即时存档。碎岩有遇敌率，没遇到就重来一次。",
    list_fields=(("frames", "搜索范围", "100000"),
                 ("jobs", "并行实例", "1"),
                 ("species", "物种编号", "", "全部")),
    get_fields=(("hold", "按住帧数", "3"), ("scan", "每点最多试", "20")),
    to_args=_wild_factory("rock"))

add("egg", GEN, name="⑦ 培育屋的蛋", script=SCRIPT,
    hint=("四岛培育屋放好父母后，跟老爷爷对话到「请好好照顾它」之前，"
          "按 Shift+F1 覆盖即时存档，本页就直接用这一帧列点，画面不会跳。"
          "存档停在屋里 FE 时，工具也会自动出蛋并走过去。"),
    list_fields=(("frames", "搜索范围", "200000"),),
    get_fields=(),
    to_args=_egg_args)
