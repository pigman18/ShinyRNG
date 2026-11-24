"""framework.registry — 场景 × 游戏 注册表。

页签只有一套，顺序全局统一（不随游戏变）：

    ① 定点宝可梦   ② 礼物宝可梦   ③ 对话遇敌   ④ 野生遇敌
    ⑤ 化石复活     ⑥ 碎岩        ⑦ 培育屋的蛋

「哪款游戏」和「哪种场景」是两件事：

    · 页签 = 场景（法定七种，顺序固定）
    · 当前游戏 = 底部下拉（火红 / X）—— 决定右下角那行只读信息，
      也决定这个场景到底跑哪个入口脚本、拼哪些参数

所以注册表是「场景 × 游戏」的二维表：每个场景下面挂若干条实现（Impl），
一条实现对应一款游戏。某款游戏没实现某个场景 → 该页签在这款游戏下置灰。

新增一代游戏 = 新写 xxx/scenes.py，调 register_game + add，面板自动多一款可选。

约定：
    · 场景 key 用 CANON 里的固定值，别再带世代前缀（老的 g6_gift 已废弃）。
    · adv 的口径必须在本世代内部自洽：列出来的 adv 要能原样喂回抓取。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Optional

# 页签的法定顺序。新增场景就往后加，别插队 —— 各家面板靠下标记忆。
CANON = ("press", "gift", "talk", "wild", "fossil", "rock", "egg")


@dataclass
class Impl:
    """某款游戏对某个场景的实现。"""

    gen: str
    ready: bool = True                  # False = 面板置灰
    script: str = ""                    # 入口模块名（`python -m <script>`）
    hint: str = ""                      # 覆盖场景的通用提示（玩法差异大时才填）
    note: str = ""                      # 置灰时告诉用户为什么
    list_fields: tuple = ()             # ((k, 标签, 默认值[, 占位]), ...)
    get_fields: tuple = ()
    to_args: Optional[Callable[[str, dict], list]] = None   # (action, params) -> argv


@dataclass
class Scene:
    key: str
    name: str
    hint: str = ""                      # 通用说明（各代都能用）
    cols: str = "common"                # common | wild（wild 多一块遇敌表）
    impls: dict = field(default_factory=dict)

    def impl(self, gen: str) -> Optional[Impl]:
        return self.impls.get(gen)

    def ready(self, gen: str) -> bool:
        it = self.impls.get(gen)
        return bool(it and it.ready)


_SCENES: dict[str, Scene] = {}
_GAMES: dict[str, dict] = {}
_GLOBAL: dict[str, dict] = {}      # gen -> {动作: {...}}，不属于任何场景的按钮


# ── 注册 ──────────────────────────────────────────────────────
def register_game(gen: str, name: str, note: str = "",
                  default_script: str = "") -> None:
    """登记一款游戏（底部「当前游戏」下拉里的一项）。重复调用无副作用。"""
    _GAMES.setdefault(gen, {"id": gen, "name": name, "note": note,
                            "default_script": default_script})


def register_action(gen: str, action: str, argv=None, ready: bool = True,
                    note: str = "") -> None:
    """登记一个「全局动作」：读档 / 同步 / 试玩 / 读宝可梦。

    这些不属于七种场景，但同样得按游戏分派 —— gen3 有 .sav 可以离线读，
    gen6 只有内存里那一条路。没登记的动作在这款游戏下点了要被拦住。
    """
    _GLOBAL.setdefault(gen, {})[action] = {
        "argv": list(argv or [action]),
        "ready": bool(ready),
        "note": note,
    }


def actions(gen: str) -> dict:
    """这款游戏支持的全局动作（action -> {argv, ready, note}）。"""
    return dict(_GLOBAL.get(gen, {}))


def add(key: str, gen: str, *, name: str = "", hint: str = "",
        cols: str = "common", ready: bool = True, script: str = "",
        note: str = "", list_fields: tuple = (), get_fields: tuple = (),
        to_args: Optional[Callable[[str, dict], list]] = None) -> Scene:
    """给某个场景挂上某款游戏的实现。

    场景本体（名字 / 通用提示）在第一次出现时定型，后面各代只补实现，
    这样七种场景的文字与顺序在所有游戏下完全一致。
    """
    sc = _SCENES.get(key)
    if sc is None:
        if not name:
            raise ValueError("场景 %s 第一次注册必须给 name" % key)
        sc = Scene(key=key, name=name, hint=hint, cols=cols)
        _SCENES[key] = sc
    else:
        if name and name != sc.name:
            raise ValueError("场景 %s 的名字已被定为「%s」，%s 又想叫「%s」"
                             % (key, sc.name, gen, name))
        # cols 以第一次注册为准（后面各代不重复声明，声明了也不改）
    sc.impls[gen] = Impl(gen=gen, ready=ready, script=script, hint=hint,
                         note=note, list_fields=tuple(list_fields),
                         get_fields=tuple(get_fields), to_args=to_args)
    return sc


# ── 查询 ──────────────────────────────────────────────────────
def get(key: str) -> Scene:
    if key not in _SCENES:
        raise KeyError("没有注册这个场景：%s（是不是忘了 import 对应的 scenes.py？）" % key)
    return _SCENES[key]


def impl(key: str, gen: str) -> Impl:
    sc = get(key)
    it = sc.impls.get(gen)
    if it is None:
        raise KeyError("场景 %s 在 %s 下没有实现" % (key, gen))
    return it


def games() -> list:
    """有场景实现的游戏，按登记顺序。"""
    return [g for g in _GAMES if any(g in s.impls for s in _SCENES.values())]


def default_game() -> str:
    gs = games()
    return gs[0] if gs else "gen3"


def game_name(gen: str) -> str:
    return _GAMES.get(gen, {}).get("name", gen)


def default_script(gen: str) -> str:
    """不挂在任何场景上的动作（读档 / 读宝可梦）该跑哪个脚本。"""
    return _GAMES.get(gen, {}).get("default_script", "")


def build_args(key: str, action: str, params: dict, gen: str) -> list:
    it = impl(key, gen)
    if not it.ready or it.to_args is None:
        sc = get(key)
        raise ValueError("「%s」在%s下还没接入%s"
                         % (sc.name, _GAMES.get(gen, {}).get("name", gen),
                            ("：" + it.note) if it.note else "。"))
    return list(it.to_args(action, params or {}))


def script(key: str, gen: str) -> str:
    """这个场景在这款游戏下该跑哪个入口脚本。"""
    it = _SCENES.get(key).impls.get(gen) if key in _SCENES else None
    if it and it.script:
        return it.script
    return _GAMES.get(gen, {}).get("default_script", "")


def _order() -> list:
    """按 CANON 排序；不在 CANON 里的（以后新加的）排后面，按注册顺序。"""
    keys = list(_SCENES)
    head = [k for k in CANON if k in _SCENES]
    return head + [k for k in keys if k not in CANON]


def snapshot() -> dict:
    """给面板用：游戏列表 + 七种场景在每款游戏下的可用性 / 表单。"""
    out = []
    for key in _order():
        sc = _SCENES[key]
        per = {}
        for g, it in sc.impls.items():
            per[g] = {
                "ready": it.ready,
                "note": it.note,
                "hint": it.hint,
                "listFields": [list(f) for f in it.list_fields],
                "getFields": [list(f) for f in it.get_fields],
            }
        out.append({"id": sc.key, "name": sc.name, "hint": sc.hint,
                    "cols": sc.cols, "per_game": per})
    return {"games": [dict(_GAMES[g]) for g in games()],
            "default_game": default_game(),
            "global": {g: actions(g) for g in games()},
            "scenes": out}


def load_builtin() -> None:
    """把内置世代的场景登记进来（重复调用无副作用）。"""
    from . import frlg  # noqa: F401
    from . import xy  # noqa: F401
    from .frlg import scenes as _s1  # noqa: F401  导入即注册
    from .xy import scenes as _s2    # noqa: F401
    _ = (_s1, _s2)
