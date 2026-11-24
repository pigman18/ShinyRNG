"""面板与后端之间的唯一约定。

任何世代、任何场景，都只往 stdout 写这几种前缀的行，面板只认这几种。
这样加一代新游戏时，面板一行都不用改。

    @@P      <pct>|<note>        进度（pct 0-100，note 可省）
    @@POINT  {row}               新增一个闪光点（边扫边发）
    @@POINTS [{row}, ...]        整张表（扫描结束后的权威数据）
    @@GOT    {adv, got?, trying?} 这一帧已经抓到 / 正在打
    @@POKES  {json}              队伍与 PC（可选，面板的「宝可梦」页签用）
    @@ZONE   {json}              当前地图遇敌表（可选，面板第 1 步那排槽用）

一行 = 一只宝可梦的候选结果，字段固定（用不到的给 None，面板按列名取）：

    adv           int     RNG 步数 / 帧号。★ 必须跨命令稳定，否则列出来的点抓不到
    pid           str     8 位大写十六进制
    ivs           list6   HP / 攻 / 防 / 特攻 / 特防 / 速
    nature        str     性格名（本地化显示用）
    gender        int     0 ♂ / 1 ♀ / 2 无性别（不知道给 None）
    shiny         int     0 普通 / 1 星闪 / 2 方块闪
    owned         bool    图鉴或队伍里是否已经有（不知道就 None）
    slot          int     野生槽位（定点 / 礼物给 None）
    level         int
    species       int
    species_name  str
    got / trying  bool    面板本地维护，后端不用发

为什么 adv 必须是「绝对量」：
    gen3 用种子 0x02020000 起算的绝对 advance；gen6 用固定锚点起算的帧号。
    只要同一个世代内部口径一致，面板就能把「列出来的 adv」原样喂回给「抓」。
    口径不稳定的典型症状：列点显示第 2210 帧闪，抓的时候却是另一只。

★ UI_MODE 用函数读，不在 import 时求值。
  以前 `UI_MODE = os.environ.get("RNG_UI") == "1"` 写死在模块级，谁先 import
  protocol，谁就把当时的快照定死了 —— 面板里 import 之后再设环境变量是无效的。
"""
from __future__ import annotations

import json
import os
import sys

FIELDS = ("adv", "pid", "ivs", "nature", "gender", "shiny", "owned",
          "slot", "level", "species", "species_name")


def ui_mode() -> bool:
    """面板拉起子进程时会置 RNG_UI=1；命令行手跑时不发协议行，免得污染终端。"""
    return os.environ.get("RNG_UI") == "1"


# 兼容旧写法：`from ..protocol import UI_MODE` 的地方按布尔用即可，
# 但新代码请调 ui_mode()，它每次都会重新读环境变量。
class _UiMode:
    def __bool__(self) -> bool:
        return ui_mode()

    def __repr__(self) -> str:
        return "UI_MODE=%r" % ui_mode()


UI_MODE = _UiMode()


def make_row(adv, pid, ivs, nature, shiny=False, owned=None,
             slot=None, level=None, species=None, species_name="",
             gender=None, **extra):
    """统一构造一行。pid 收 int 或 str，ivs 收 tuple/list。

    gender 的编码全世代统一：0 ♂ / 1 ♀ / 2 无性别，不知道就给 None。
    （gen3 的 breeding.gender 就是这个口径；gen6 内部是 1♂/2♀，要在自己那边换过来。）
    """
    if isinstance(pid, int):
        pid = "%08X" % pid
    row = {
        "adv": int(adv),
        "pid": str(pid).upper().lstrip("0X").rjust(8, "0"),
        "ivs": [int(v) for v in ivs][:6],
        "nature": nature,
        "gender": gender,
        "shiny": int(shiny) if not isinstance(shiny, bool) else (1 if shiny else 0),
        "owned": owned,
        "slot": slot,
        "level": level,
        "species": species,
        "species_name": species_name or "",
    }
    row.update(extra)
    return row


def _emit(prefix: str, payload) -> None:
    if not ui_mode():
        return
    sys.stdout.write(prefix + " " + json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def emit_progress(pct: float, note: str = "") -> None:
    """进度条。pct 0-100。"""
    if not ui_mode():
        return
    sys.stdout.write(("@@P %.1f|%s\n" % (pct, note)) if note
                     else ("@@P %.1f\n" % pct))
    sys.stdout.flush()


def emit_point(row: dict) -> None:
    """扫到一个点就发一个，面板即时进表。

    以前只在整轮扫完后发一次 @@POINTS，扫描期间表格一直是空的，
    日志却已经在打印了 —— 看起来就是「表格不更新」。
    """
    _emit("@@POINT", row)


def emit_points(rows: list) -> None:
    """整表补发。面板以这一份为准（会保留本地的 got/trying 标记）。"""
    _emit("@@POINTS", rows)


def emit_got(adv, got=None, trying=None, row=None) -> None:
    """标记某一帧：trying=True 是正在打，got=True 是已经抓到。

    给了 row 就把整行一起带上（面板可以直接把新行插进表或更新已有序）。
    """
    if row is not None:
        payload = dict(row)
        payload["adv"] = int(adv)
    else:
        payload = {"adv": int(adv)}
    if got is not None:
        payload["got"] = bool(got)
    if trying is not None:
        payload["trying"] = bool(trying)
    _emit("@@GOT", payload)


def emit_pokes(payload: dict) -> None:
    """队伍 / PC 的解析结果（面板「宝可梦」页签）。"""
    _emit("@@POKES", payload)


def emit_zone(place, zone, terrain: str = "land",
              name_of=lambda n: "") -> None:
    """当前地图的遇敌表（面板第 1 步只读显示那 12 个槽）。

    place = (map_group, map_num) 或 None
    zone  = (encounterRate, [(species, minLv, maxLv), ...]) 或 None
    name_of(species) → 中文名，由各世代传进来（三代有 386 项表，别的代没有）。
    """
    if not ui_mode():
        return
    mons = []
    if zone:
        for sp, lo, hi in zone[1]:
            mons.append([int(sp), int(lo), int(hi), name_of(sp)])
    payload = {
        "map": [int(place[0]), int(place[1])] if place else None,
        "rate": int(zone[0]) if zone else 0,
        "mons": mons,
        "terrain": terrain,
    }
    _emit("@@ZONE", payload)
