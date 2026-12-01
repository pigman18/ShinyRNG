"""report.py — 协议行的发出与「已拥有」快照。

这一层收的是两代**真正重复**的部分，不是各自的行构造：

    · `emit_*`  —— 转发到 `shinyrng.protocol`。两代都调同一个前缀，合并零风险。
    · `bind_owned` —— 「读一次队伍 / PC，记下已有的闪光图鉴编号」的策略。
      两代的读法不同（Gen3 扫 386 项图鉴表，Gen6 读 PK6），所以用**回调**注入，
      策略本身只在这里一份。

★ 各代自己的 `row_of` **不合并**。Gen3 从 `wild_state` 的 dict 构造（性别查种族表、
  槽位 +1），Gen6 从 `Result` 对象构造（性别 1/2 → 0/1 编码换算）。数据形状不同，
  强行合成一个签名会把两边都改坏。行构造留在各 title，只把发出交给这里。
"""
from __future__ import annotations

from ..protocol import emit_got, emit_point, emit_points, emit_pokes, emit_zone


class Reporter:
    """协议行的统一发出口 + 已拥有快照。

    `read_mons` 由各世代注入，签名 `(ctx, tid, sid) -> list[dict]`，
    返回的每条至少带 `species` 和 `shiny`。`ctx` 就是调用方手里的模拟器句柄
    （Gen3 传 `Client`，Gen6 传 `Emu`）—— 怎么读是各代的事，读几次、
    读挂了怎么办由这里统一管。
    """

    def __init__(self, read_mons=None, name_of=None):
        self._read_mons = read_mons
        self._name_of = name_of or (lambda n: "")
        self.owned_species: set[int] | None = None   # None = 还没读

    # -------------------------------------------------------------- 已拥有

    def bind_owned(self, ctx, tid: int, sid: int) -> None:
        """读一次队伍 / PC，记下「已经有的闪光」的图鉴编号 —— 表格「已拥有」列靠它。

        判定只有一条：**图鉴编号一样、而且是闪** 就算有（不区分个体）。
        普通的同种个体不算 —— 那不算「已拥有这只闪光」。

        ★ 只读一次（每个进程一份快照）：列点时要对比上千个候选，不可能每行都去读内存。
          读不到就当空集合处理，绝不能因为这一列把整轮扫描搞挂。
        """
        if self._read_mons is None or self.owned_species is not None:
            return
        seen: set[int] = set()

        def take(mons) -> None:
            for m in mons or []:
                if m.get("shiny"):
                    seen.add(int(m["species"]))

        try:
            take(self._read_mons(ctx, tid, sid))
        except Exception as e:               # noqa: BLE001
            print(f"  [i] 读不到队伍/PC（{e.__class__.__name__}），「已拥有」列留空")
            self.owned_species = set()
            return
        self.owned_species = seen
        print(f"  已有 {len(seen)} 种闪光（队伍 + PC），表格「已拥有」列据此标记")

    def owned_flag(self, species: int) -> bool | None:
        """同图鉴编号的闪光在队伍 / PC 里出现过就算有；还没读内存返回 None。"""
        if self.owned_species is None:
            return None
        return bool(species) and species in self.owned_species

    # -------------------------------------------------------------- 发出

    def points(self, rows: list) -> None:
        """整张闪光点表（面板以这份为准，保留本地 got 标记）。"""
        emit_points(rows)

    def point(self, row: dict) -> None:
        """扫到一个点就发一个，面板即时进表。"""
        emit_point(row)

    def pokes(self, payload: dict) -> None:
        """队伍 / PC 的解析结果。"""
        emit_pokes(payload)

    def zone(self, place, zone, terrain: str = "land") -> None:
        """当前地图的遇敌表（面板第 1 步那 12 个槽）。

        name_of 由各世代传进来（Gen3 有 386 项中文表，别的代没有），
        `protocol` 不维护物种表。
        """
        emit_zone(place, zone, terrain, name_of=self._name_of)

    def got(self, adv, got=None, trying=None, row: dict | None = None) -> None:
        """标记某一帧：trying=True 正在打，got=True 已经抓到。"""
        emit_got(adv, got=got, trying=trying, row=row)
