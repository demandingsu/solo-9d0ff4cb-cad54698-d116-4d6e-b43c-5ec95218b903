"""亮斑来源甄别的核心求解器（纯标准库，无 Web 依赖）。

判定规则（题目约定）
-------------------
每张照片 k 相对首张有整数平移 ``t_k = (dx, dy)``，约定同一星点满足
``本照片像素坐标 - t_k = 首张参考坐标``。

* 坏点（D，dead pixel）位于传感器上，传感器坐标不变，因此它在每张照片里的
  像素坐标相同：坏点来源键为 ``D@(x, y)``（即录入的像素坐标）。
* 星点（S，star）在扣除平移后坐标不变：星点来源键为
  ``S@(x - dx, y - dy)``。

每个亮斑就是一条边，连接它仅有的两个候选来源顶点：
``D@(x, y)`` 与 ``S@(x-dx, y-dy)``。

* 选择一个来源 = 选择一个顶点；解释全部亮斑 = 覆盖所有边 = 顶点覆盖。
* 用最少的不同来源解释全部亮斑 ⇔ 求二分图最小顶点覆盖。
* 对每个坏点来源投票：

  - 出现在全部最简解释中 → ``recommended``（建议遮蔽）；
  - 只出现在部分最简解释中 → ``pending``（待查）；
  - 不出现在任何最简解释中 → ``unused``。

分组（连通分量）与组合计数
--------------------------
沿「共同候选来源」把亮斑边连成若干个互不相交的**组**（二分图连通分量）。
不同组之间没有共享来源，因此全局最简解释 = 各组本地最简解释的笛卡尔积：

* 最少来源数 = 各组最小覆盖大小之和；
* 解释总数   = 各组本地最简解释套数之积（可能是 2^48 量级的大整数，精确计数）；
* 某来源在全局的票数 = 它在本组的本地票数 × 其余各组套数之积。

这样**统计与对照都不需要展开跨组的全部组合**：每组亮斑 ≤
:data:`MAX_GROUP_SPOTS`（16），组内 DFS 枚举上限为 2^16；对照只需在
选定点所在组各取一套含/不含该点的本地解释，其余每组固定取同一套即可。
只有亮斑总数 ≤ :data:`FULL_RESULT_MAX_SPOTS`（16）时才物化全部全局覆盖，
以保持原有 JSON 完整结果不变；更大的分析只保留汇总与分组数据。

外部标记
--------
``markings`` 把来源键映射到 ``required``（必用，强制选入）或
``excluded``（排除，强制剔除）。若某条边的两个端点都被排除，该亮斑便失去
全部解释，求解器返回 :class:`Conflict`，由 Web 层退回本次标记、不落库。
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from itertools import product
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

#: 原有单分析亮斑上限，同时是「JSON 仍返回全部解释」的完整结果阈值（向后兼容）。
MAX_SPOTS = 16
#: 新建一份分析允许录入的亮斑总数上限（新规则）。
MAX_TOTAL_SPOTS = 48
#: 沿共同候选来源连成的每个组允许的亮斑数上限（新规则）。
MAX_GROUP_SPOTS = 16
#: JSON/页面物化全部全局最简解释的亮斑数阈值（保持原有完整结果）。
FULL_RESULT_MAX_SPOTS = 16
#: 页面上每组本地解释最多直接展开的套数（其余仅给计数）。
GROUP_COVER_PAGE_CAP = 100

#: 坏点来源种类
DEAD = "D"
#: 星点来源种类
STAR = "S"

Decision = str  # "required" | "excluded"
SourceKey = Tuple[str, int, int]  # (kind, x, y)


def dead_key(x: int, y: int) -> SourceKey:
    """坏点的传感器坐标键（= 照片内像素坐标）。"""
    return (DEAD, int(x), int(y))


def star_key(x: int, y: int, dx: int, dy: int) -> SourceKey:
    """星点扣除照片平移后的参考坐标键。"""
    return (STAR, int(x) - int(dx), int(y) - int(dy))


def source_label(key: SourceKey) -> str:
    return ("坏点" if key[0] == DEAD else "星点") + f"@({key[1]},{key[2]})"


@dataclass(frozen=True)
class Spot:
    """一个亮斑观测（某张照片上的一个像素点）。"""

    index: int
    photo_seq: int
    photo_name: str
    dx: int
    dy: int
    x: int
    y: int

    @property
    def dkey(self) -> SourceKey:
        return dead_key(self.x, self.y)

    @property
    def skey(self) -> SourceKey:
        return star_key(self.x, self.y, self.dx, self.dy)

    def label(self) -> str:
        return f"#{self.index + 1} 照片{self.photo_seq + 1}「{self.photo_name}」像素({self.x},{self.y})"


def spots_from_photo_records(
    photos: Sequence[Mapping[str, Any]],
) -> List[Spot]:
    """把 forms 解析出的照片记录 ``[{"name","dx","dy","spots":[{x,y}]}]``
    转换成 :class:`Spot` 列表（全局编号按照片与行顺序）。"""
    spots: List[Spot] = []
    index = 0
    for p_seq, photo in enumerate(photos):
        name = str(photo.get("name", "") or f"照片{p_seq + 1}")
        dx = int(photo.get("dx", 0) or 0)
        dy = int(photo.get("dy", 0) or 0)
        if p_seq == 0:  # 首张是相对基准，平移恒为 0
            dx = dy = 0
        for raw in photo.get("spots", []):
            spots.append(
                Spot(
                    index=index,
                    photo_seq=p_seq,
                    photo_name=name,
                    dx=dx,
                    dy=dy,
                    x=int(raw["x"]),
                    y=int(raw["y"]),
                )
            )
            index += 1
    return spots


@dataclass
class SourceView:
    """一个候选来源在当前最简解释集合中的投票情况。

    ``votes`` / ``total_covers`` 是**全局**精确票数与全局解释总数
    （按分组乘积折算，可能是很大的整数）；状态判定仍沿用全票/部分票/零票。
    """

    key: SourceKey
    kind: str
    x: int
    y: int
    spot_indices: List[int] = field(default_factory=list)
    votes: int = 0
    total_covers: int = 0
    status: str = "unused"  # recommended | pending | universal | partial | unused

    @property
    def is_dead(self) -> bool:
        return self.kind == DEAD

    def to_dict(self) -> dict:
        return {
            "kind": self.kind,
            "kind_label": "坏点" if self.is_dead else "星点",
            "x": self.x,
            "y": self.y,
            "key": [self.kind, self.x, self.y],
            "label": source_label(self.key),
            "spot_indices": list(self.spot_indices),
            "votes": self.votes,
            "total_covers": self.total_covers,
            "status": self.status,
            "status_label": STATUS_LABELS[self.status],
        }


STATUS_LABELS = {
    "recommended": "建议遮蔽（每套最简解释都需要）",
    "pending": "待查（仅部分最简解释使用）",
    "universal": "每套最简解释都包含",
    "partial": "仅部分最简解释包含",
    "unused": "不进入任何最简解释",
}


@dataclass
class Conflict:
    """标记导致某个亮斑失去全部解释。"""

    spot_index: int
    spot_label: str
    dead_key: SourceKey
    star_key: SourceKey
    excluded_keys: List[SourceKey]

    @property
    def message(self) -> str:
        return (
            f"亮斑 {self.spot_label} 的两个候选来源 "
            f"坏点 D@({self.dead_key[1]},{self.dead_key[2]}) 与 "
            f"星点 S@({self.star_key[1]},{self.star_key[2]}) "
            f"均不可用，该亮斑失去全部解释。"
        )

    def to_dict(self) -> dict:
        return {
            "spot_index": self.spot_index,
            "spot_label": self.spot_label,
            "dead_key": list(self.dead_key),
            "star_key": list(self.star_key),
            "excluded_keys": [list(k) for k in self.excluded_keys],
            "message": self.message,
        }


@dataclass
class GroupInfo:
    """一个沿共同候选来源连成的亮斑组（二分图连通分量）的元信息。"""

    gid: int  # 1-based 展示编号（按组内最小亮斑全局序号排序）
    spot_indices: List[int]
    vertex_keys: List[SourceKey]
    edge_count: int
    #: 被组内 >=2 条亮斑边共用的候选来源（组的连接枢纽），按共用次数排序
    shared_keys: List[SourceKey]
    #: 每个顶点在本组亮斑边中的出现次数（供描述/序列化指出枢纽）
    incidence_map: Dict[SourceKey, int] = field(default_factory=dict)

    @property
    def spot_count(self) -> int:
        return len(self.spot_indices)

    def spot_numbers(self) -> str:
        return "、".join(f"#{i + 1}" for i in self.spot_indices)

    def describe(self) -> str:
        hubs = "；".join(
            f"{source_label(k)} 被 {self.incidence_map.get(k, 2)} 个亮斑共用"
            for k in self.shared_keys[:3]
        )
        text = f"第 {self.gid} 组含 {self.spot_count} 个亮斑（{self.spot_numbers()}）"
        if hubs:
            text += f"，共同候选来源如：{hubs}"
        return text

    def to_dict(self) -> dict:
        return {
            "gid": self.gid,
            "spot_count": self.spot_count,
            "spot_indices": list(self.spot_indices),
            "spot_numbers": [i + 1 for i in self.spot_indices],
            "edge_count": self.edge_count,
            "vertex_count": len(self.vertex_keys),
            "shared_sources": [
                {
                    "kind": k[0], "x": k[1], "y": k[2],
                    "key": [k[0], k[1], k[2]],
                    "label": source_label(k),
                    "spot_count": self.incidence_map.get(k, 2),
                }
                for k in self.shared_keys
            ],
            "description": self.describe(),
        }


@dataclass
class GroupSolution:
    """单个组在当前标记下的全部本地最简解释（组内 ≤16 亮斑，可直接枚举）。"""

    info: GroupInfo
    min_sources: int
    n_explanations: int
    covers: List[frozenset]  # 每个元素是 frozenset[SourceKey]（组内本地覆盖）
    votes: Dict[SourceKey, int]

    def to_summary_dict(self) -> dict:
        return {
            **self.info.to_dict(),
            "min_sources": self.min_sources,
            "n_explanations": self.n_explanations,
        }


@dataclass
class LimitViolation:
    """新建分析的条数/分组上限违规。"""

    total_spots: int
    max_total: int
    over_total: bool
    oversized_groups: List[GroupInfo]

    @property
    def ok(self) -> bool:
        return not self.over_total and not self.oversized_groups

    def messages(self) -> List[str]:
        msgs: List[str] = []
        if self.over_total:
            msgs.append(
                f"全部照片的亮斑总数为 {self.total_spots} 个，超过整份分析上限 "
                f"{self.max_total} 个（最多录入 {self.max_total} 个亮斑）；"
                "请删减亮斑后再提交。"
            )
        for g in self.oversized_groups:
            msgs.append(
                f"按共同候选来源（相同坏点 D@坐标，或扣除平移后相同的星点 S@坐标）"
                f"连成的{g.describe()}，超过每组 {MAX_GROUP_SPOTS} 个亮斑的上限；"
                "请把该组拆成若干更小的组（让部分亮斑不再共用同一候选来源，"
                "例如调整坐标或重新安排照片平移）后再提交。"
            )
        msgs.append("本次提交的整份分析未写入数据库。")
        return msgs

    @property
    def message(self) -> str:
        return " ".join(self.messages())

    def to_dict(self) -> dict:
        return {
            "type": "limit_exceeded",
            "total_spots": self.total_spots,
            "max_total_spots": self.max_total,
            "over_total": self.over_total,
            "max_group_spots": MAX_GROUP_SPOTS,
            "oversized_groups": [g.to_dict() for g in self.oversized_groups],
            "message": self.message,
        }


@dataclass
class SolveResult:
    feasible: bool
    n_spots: int
    min_sources: Optional[int]
    n_explanations: int
    covers: List[frozenset]  # 全局覆盖；仅 n_spots <= 16 时物化，否则为空
    sources: Dict[SourceKey, SourceView]
    conflict: Optional[Conflict] = None
    #: 分组求解结果（按 gid 顺序）
    groups: List[GroupSolution] = field(default_factory=list)
    #: 来源键 -> 所在组下标（groups 列表下标）
    key_group: Dict[SourceKey, int] = field(default_factory=dict)
    #: 全局解释是否按分组乘积精确计数（大分析不展开全局组合）
    factorized: bool = False

    def dead_by_status(self, status: str) -> List[SourceView]:
        return [s for s in self.sources.values() if s.is_dead and s.status == status]

    def dead_recommended(self) -> List[SourceView]:
        return sorted(
            self.dead_by_status("recommended"), key=lambda s: (s.x, s.y)
        )

    def dead_pending(self) -> List[SourceView]:
        return sorted(
            self.dead_by_status("pending"), key=lambda s: (s.x, s.y)
        )

    def star_sources(self) -> List[SourceView]:
        return sorted(
            (s for s in self.sources.values() if not s.is_dead),
            key=lambda s: (s.status != "universal", s.x, s.y),
        )

    def to_dict(
        self,
        include_covers: Optional[bool] = None,
        include_groups: bool = False,
    ) -> dict:
        """序列化为 JSON 友好结构。

        ``include_covers=None`` 时按亮斑数自动决定：≤16 返回原有完整覆盖列表；
        更大的分析只返回汇总（``covers`` 键省略）。
        """
        if include_covers is None:
            include_covers = self.feasible and self.n_spots <= FULL_RESULT_MAX_SPOTS
        data = {
            "feasible": self.feasible,
            "n_spots": self.n_spots,
            "min_sources": self.min_sources,
            "n_explanations": self.n_explanations,
            "factorized": self.factorized,
            "recommended_dead": [s.to_dict() for s in self.dead_recommended()],
            "pending_dead": [s.to_dict() for s in self.dead_pending()],
            "dead_sources": [
                s.to_dict()
                for s in sorted(
                    (s for s in self.sources.values() if s.is_dead),
                    key=lambda s: (s.status, s.x, s.y),
                )
            ],
            "star_sources": [s.to_dict() for s in self.star_sources()],
            "conflict": self.conflict.to_dict() if self.conflict else None,
        }
        if include_covers:
            data["covers"] = [
                [
                    {
                        "kind": k[0], "x": k[1], "y": k[2],
                        "label": ("坏点" if k[0] == DEAD else "星点")
                                 + f"@({k[1]},{k[2]})",
                    }
                    for k in sorted(cover, key=lambda k: (k[0], k[1], k[2]))
                ]
                for cover in self.covers
            ]
        if include_groups:
            data["groups"] = [g.to_summary_dict() for g in self.groups]
        return data


def _normalise_markings(
    markings: Optional[Mapping[SourceKey, Decision]],
) -> Dict[SourceKey, Decision]:
    out: Dict[SourceKey, Decision] = {}
    if not markings:
        return out
    for key, decision in markings.items():
        if isinstance(key, tuple) and len(key) == 3:
            kind, x, y = key
            norm = (kind, int(x), int(y))
        else:  # pragma: no cover - 防御性分支
            raise ValueError(f"非法来源键: {key!r}")
        if decision not in ("required", "excluded"):
            raise ValueError(f"非法标记决定: {decision!r}")
        out[norm] = decision
    return out


# ---------------------------------------------------------------------------
# 建图与分组
# ---------------------------------------------------------------------------

def build_graph(
    spots: Sequence[Spot],
) -> Tuple[List[SourceKey], Dict[SourceKey, int], List[Tuple[int, int, int]]]:
    """建立二分图：返回顶点键列表、键->下标、边 ``(死点下标, 星点下标, 亮斑序号)``。"""
    vertex_index: Dict[SourceKey, int] = {}
    vertices: List[SourceKey] = []
    edges: List[Tuple[int, int, int]] = []

    for sp in spots:
        dk, sk = sp.dkey, sp.skey
        for key in (dk, sk):
            if key not in vertex_index:
                vertex_index[key] = len(vertices)
                vertices.append(key)
        edges.append((vertex_index[dk], vertex_index[sk], sp.index))
    return vertices, vertex_index, edges


def build_groups(
    spots: Sequence[Spot],
    vertices: Sequence[SourceKey],
    edges: Sequence[Tuple[int, int, int]],
) -> List[GroupInfo]:
    """用并查集按边把顶点分成连通组，按组内最小亮斑序号稳定编号。"""
    parent = list(range(len(vertices)))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    for u, v, _ in edges:
        union(u, v)

    members: Dict[int, List[int]] = {}
    for i in range(len(vertices)):
        members.setdefault(find(i), []).append(i)

    edges_by_root: Dict[int, List[Tuple[int, int, int]]] = {}
    for edge in edges:
        edges_by_root.setdefault(find(edge[0]), []).append(edge)

    raw_groups = []
    for root, member_ids in members.items():
        group_edges = edges_by_root.get(root, [])
        if not group_edges:  # 所有顶点都来自边，理论上不会发生
            continue
        min_spot = min(e[2] for e in group_edges)
        raw_groups.append((min_spot, member_ids, group_edges))
    raw_groups.sort(key=lambda item: item[0])

    infos: List[GroupInfo] = []
    for gid, (_min_spot, member_ids, group_edges) in enumerate(raw_groups, start=1):
        spot_indices = sorted({e[2] for e in group_edges})
        keys = [vertices[i] for i in sorted(member_ids)]
        incidence: Counter[SourceKey] = Counter()
        for u, v, _si in group_edges:
            incidence[vertices[u]] += 1
            incidence[vertices[v]] += 1
        shared = [k for k, c in incidence.items() if c >= 2]
        shared.sort(key=lambda k: (-incidence[k], k[0], k[1], k[2]))
        info = GroupInfo(
            gid=gid,
            spot_indices=spot_indices,
            vertex_keys=keys,
            edge_count=len(group_edges),
            shared_keys=shared,
            incidence_map=dict(incidence),
        )
        infos.append(info)
    return infos


def check_limits(spots: Sequence[Spot]) -> Optional[LimitViolation]:
    """按新规则校验总数 ≤48、每组 ≤16；无违规返回 None。"""
    total = len(spots)
    if spots:
        vertices, _index, edges = build_graph(spots)
        infos = build_groups(spots, vertices, edges)
    else:
        infos = []
    over_total = total > MAX_TOTAL_SPOTS
    oversized = [g for g in infos if g.spot_count > MAX_GROUP_SPOTS]
    if not over_total and not oversized:
        return None
    return LimitViolation(
        total_spots=total,
        max_total=MAX_TOTAL_SPOTS,
        over_total=over_total,
        oversized_groups=oversized,
    )


# ---------------------------------------------------------------------------
# 组内最小覆盖枚举（DFS + 位掩码 + 剪枝去重）
# ---------------------------------------------------------------------------

def enumerate_group_covers(
    keys: Sequence[SourceKey],
    edges: Sequence[Tuple[int, int, int]],
    required: Mapping[SourceKey, Decision],
    excluded: Mapping[SourceKey, Decision],
) -> Tuple[int, List[frozenset]]:
    """枚举单个组在标记约束下的全部最小顶点覆盖。

    :param keys: 本组顶点键（下标即位号）。
    :param edges: 本组边，端点为 ``keys`` 的下标。
    :returns: ``(最小覆盖大小, 覆盖列表)``；调用方需先做双端排除冲突预检。
    """
    key_to_i = {k: i for i, k in enumerate(keys)}
    forced_in = {key_to_i[k] for k, d in required.items() if d == "required" and k in key_to_i}
    forced_out = {key_to_i[k] for k, d in excluded.items() if d == "excluded" and k in key_to_i}

    start_mask = 0
    for idx in forced_in:
        start_mask |= 1 << idx

    best_size: Optional[int] = None
    best_masks: set[int] = set()

    def dfs(mask: int) -> None:
        nonlocal best_size
        uncovered = None
        for u, v, _e in edges:
            if not (mask & (1 << u)) and not (mask & (1 << v)):
                uncovered = (u, v)
                break

        if uncovered is None:
            size = mask.bit_count()
            if best_size is None or size < best_size:
                best_size = size
                best_masks.clear()
                best_masks.add(mask)
            elif size == best_size:
                best_masks.add(mask)
            return

        u, v = uncovered
        current_size = mask.bit_count()
        # 尚有未覆盖边且当前已达到已知最优：再选顶点只会更大，剪枝安全。
        if best_size is not None and current_size >= best_size:
            return

        candidates = []
        if u not in forced_out:
            candidates.append(u)
        if v not in forced_out and v != u:
            candidates.append(v)
        # 预检已保证至少一个端点可选。
        for vertex in candidates:
            dfs(mask | (1 << vertex))

    dfs(start_mask)

    covers = [
        frozenset(keys[i] for i in range(len(keys)) if mask & (1 << i))
        for mask in sorted(best_masks)
    ]
    assert best_size is not None
    return best_size, covers


# ---------------------------------------------------------------------------
# 主求解
# ---------------------------------------------------------------------------

def solve(
    spots: Sequence[Spot],
    markings: Optional[Dict[SourceKey, Decision]] = None,
) -> SolveResult:
    """分组求解约束下的全部最小顶点覆盖并完成精确投票。

    :param spots: 该分析的全部亮斑（顺序即全局编号）。
    :param markings: 来源键 -> ``required``/``excluded`` 的当前标记。
    :returns: :class:`SolveResult`；不可行时 ``feasible=False`` 并带 conflict。
    """
    marks = _normalise_markings(markings)

    if not spots:
        empty_cover: frozenset = frozenset()
        return SolveResult(
            feasible=True,
            n_spots=0,
            min_sources=0,
            n_explanations=1,
            covers=[empty_cover],
            sources={},
            groups=[],
            key_group={},
            factorized=False,
        )

    vertices, vertex_index, edges = build_graph(spots)
    groups_info = build_groups(spots, vertices, edges)

    required_keys = {k for k, d in marks.items() if d == "required"}
    excluded_keys = {k for k, d in marks.items() if d == "excluded"}

    # 2) 可行性预检（按组顺序）：一条边两端都被排除 => 失去全部解释。
    edges_by_spot: Dict[int, List[Tuple[int, int, int]]] = {}
    for edge in edges:
        edges_by_spot.setdefault(edge[2], []).append(edge)
    for info in groups_info:
        for spot_idx in info.spot_indices:
            for u, v, _si in edges_by_spot.get(spot_idx, []):
                if vertices[u] in excluded_keys and vertices[v] in excluded_keys:
                    sp = spots[spot_idx]
                    excluded = [vertices[i] for i in (u, v) if vertices[i] in excluded_keys]
                    return SolveResult(
                        feasible=False,
                        n_spots=len(spots),
                        min_sources=None,
                        n_explanations=0,
                        covers=[],
                        sources={},
                        conflict=Conflict(
                            spot_index=spot_idx,
                            spot_label=sp.label(),
                            dead_key=sp.dkey,
                            star_key=sp.skey,
                            excluded_keys=excluded,
                        ),
                        groups=[],
                        key_group={},
                        factorized=True,
                    )

    # 3) 逐组枚举本地最简覆盖。
    group_solutions: List[GroupSolution] = []
    key_group: Dict[SourceKey, int] = {}
    total_explanations = 1
    total_min_sources = 0

    for gi, info in enumerate(groups_info):
        group_key_set = set(info.vertex_keys)
        local_index = {k: i for i, k in enumerate(info.vertex_keys)}
        local_edges: List[Tuple[int, int, int]] = []
        group_spot_set = set(info.spot_indices)
        for u, v, spot_idx in edges:
            if spot_idx in group_spot_set:
                local_edges.append((
                    local_index[vertices[u]],
                    local_index[vertices[v]],
                    spot_idx,
                ))

        group_required = {k: "required" for k in required_keys if k in group_key_set}
        group_excluded = {k: "excluded" for k in excluded_keys if k in group_key_set}
        min_size, local_covers = enumerate_group_covers(
            info.vertex_keys, local_edges, group_required, group_excluded
        )
        local_votes: Counter[SourceKey] = Counter()
        for cover in local_covers:
            for key in cover:
                local_votes[key] += 1

        group_solutions.append(
            GroupSolution(
                info=info,
                min_sources=min_size,
                n_explanations=len(local_covers),
                covers=local_covers,
                votes=dict(local_votes),
            )
        )
        total_explanations *= len(local_covers)
        total_min_sources += min_size
        for key in info.vertex_keys:
            key_group[key] = gi

    # 4) 按乘积折算每个来源的全局精确票数（不展开全局组合）。
    global_votes: Dict[SourceKey, int] = {k: 0 for k in vertices}
    for gi, gs in enumerate(group_solutions):
        other_groups_product = total_explanations // gs.n_explanations
        for key, local_count in gs.votes.items():
            global_votes[key] = local_count * other_groups_product

    # 5) 组装来源投票视图；遮蔽/待查判定沿用全票/部分票/零票规则。
    sources: Dict[SourceKey, SourceView] = {}
    for i, key in enumerate(vertices):
        explained = sorted({
            spot_idx for u, v, spot_idx in edges if u == i or v == i
        })
        count = global_votes[key]
        if key[0] == DEAD:
            if total_explanations and count == total_explanations:
                status = "recommended"
            elif count > 0:
                status = "pending"
            else:
                status = "unused"
        else:
            if total_explanations and count == total_explanations:
                status = "universal"
            elif count > 0:
                status = "partial"
            else:
                status = "unused"
        sources[key] = SourceView(
            key=key, kind=key[0], x=key[1], y=key[2],
            spot_indices=explained, votes=count,
            total_covers=total_explanations, status=status,
        )

    # 6) 仅在小分析（≤16 亮斑）物化全部全局覆盖，保持原有完整结果。
    if len(spots) <= FULL_RESULT_MAX_SPOTS:
        global_covers = [
            frozenset().union(*combo)
            for combo in product(*[gs.covers for gs in group_solutions])
        ]
        factorized = False
    else:
        global_covers = []
        factorized = True

    return SolveResult(
        feasible=True,
        n_spots=len(spots),
        min_sources=total_min_sources,
        n_explanations=total_explanations,
        covers=global_covers,
        sources=sources,
        conflict=None,
        groups=group_solutions,
        key_group=key_group,
        factorized=factorized,
    )


# ---------------------------------------------------------------------------
# 待查坏点的两套完整解释对照（因子化选取，不展开跨组组合）
# ---------------------------------------------------------------------------

@dataclass
class Comparison:
    """某待查坏点「用该点 / 不用该点」的两套完整最简解释对照。"""

    point: SourceKey
    group_index: int
    group: GroupSolution
    with_cover: frozenset
    without_cover: frozenset
    #: 其余各组固定选用的本地解释之并（两套对照完全相同的组外来源）
    outside_cover: frozenset
    pending: bool
    status: str
    votes: int
    total_covers: int
    min_sources: int
    n_explanations: int
    n_spots: int = 0

    @property
    def gid(self) -> int:
        return self.group.info.gid

    def to_dict(self, spot_labels: Optional[Mapping[int, str]] = None) -> dict:
        point = self.point
        group_keys = set(self.group.info.vertex_keys)
        with_keys = set(self.with_cover)
        without_keys = set(self.without_cover)
        only_a = with_keys - without_keys
        only_b = without_keys - with_keys

        def source_dicts(cover: frozenset) -> List[dict]:
            out = []
            for k in sorted(cover, key=lambda k: (k[0], k[1], k[2])):
                if k in only_a:
                    diff = "only_a"
                elif k in only_b:
                    diff = "only_b"
                else:
                    diff = None
                out.append({
                    "kind": k[0], "x": k[1], "y": k[2],
                    "key": [k[0], k[1], k[2]],
                    "label": source_label(k),
                    "in_selected_group": k in group_keys,
                    "is_point": k == point,
                    "diff": diff,
                })
            return out

        with_set = set(self.with_cover)
        without_set = set(self.without_cover)
        outside = set(self.outside_cover)
        inside_shared = (with_set & without_set) - outside
        return {
            "ok": True,
            "pending": self.pending,
            "point": {
                "kind": point[0], "x": point[1], "y": point[2],
                "key": [point[0], point[1], point[2]],
                "label": source_label(point),
            },
            "status": self.status,
            "status_label": STATUS_LABELS.get(self.status, self.status),
            "votes": self.votes,
            "total_covers": self.total_covers,
            "min_sources": self.min_sources,
            "n_explanations": self.n_explanations,
            "n_spots": self.n_spots,
            "group": {
                **self.group.info.to_dict(),
                "local_min_sources": self.group.min_sources,
                "local_explanations": self.group.n_explanations,
                "spot_labels": [
                    spot_labels[i] if spot_labels and i in spot_labels
                    else f"#{i + 1}"
                    for i in self.group.info.spot_indices
                ],
            },
            "with": {
                "uses_point": True,
                "size": len(with_set),
                "sources": source_dicts(self.with_cover),
            },
            "without": {
                "uses_point": False,
                "size": len(without_set),
                "sources": source_dicts(self.without_cover),
            },
            "outside_shared": [
                {
                    "kind": k[0], "x": k[1], "y": k[2],
                    "key": [k[0], k[1], k[2]], "label": source_label(k),
                }
                for k in sorted(outside, key=lambda k: (k[0], k[1], k[2]))
            ],
            "inside_shared": [
                {
                    "kind": k[0], "x": k[1], "y": k[2],
                    "key": [k[0], k[1], k[2]], "label": source_label(k),
                }
                for k in sorted(inside_shared, key=lambda k: (k[0], k[1], k[2]))
            ],
            "only_with": [
                {
                    "kind": k[0], "x": k[1], "y": k[2],
                    "key": [k[0], k[1], k[2]], "label": source_label(k),
                }
                for k in sorted(with_set - without_set, key=lambda k: (k[0], k[1], k[2]))
            ],
            "only_without": [
                {
                    "kind": k[0], "x": k[1], "y": k[2],
                    "key": [k[0], k[1], k[2]], "label": source_label(k),
                }
                for k in sorted(without_set - with_set, key=lambda k: (k[0], k[1], k[2]))
            ],
        }


def build_comparison(
    result: SolveResult,
    key: SourceKey,
) -> Optional[Comparison]:
    """为候选来源 ``key`` 构造两套完整最简解释对照。

    若该来源在当前约束下已不是部分票（不再待查/部分入选），仍返回一个
    ``pending=False`` 的 :class:`Comparison`（两套选取无意义），供前端收起面板；
    若 ``key`` 根本不是本分析的候选来源，返回 ``None``。
    """
    view = result.sources.get(key)
    gi = result.key_group.get(key)
    if view is None or gi is None or not result.groups:
        return None

    gs = result.groups[gi]
    is_partial = 0 < view.votes < view.total_covers
    pending = key[0] == DEAD and view.status == "pending" and is_partial

    if pending:
        cover_in = next((c for c in gs.covers if key in c), None)
        cover_out = next((c for c in gs.covers if key not in c), None)
        if cover_in is None or cover_out is None:  # 理论不可达
            pending = False
        else:
            outside: frozenset = frozenset()
            for h, other in enumerate(result.groups):
                if h == gi:
                    continue
                # 其余每组固定取第一套本地最简解释；两组对照共用同一选择。
                outside = outside.union(other.covers[0])
            with_cover = cover_in.union(outside)
            without_cover = cover_out.union(outside)
            return Comparison(
                point=key, group_index=gi, group=gs,
                with_cover=with_cover, without_cover=without_cover,
                outside_cover=outside, pending=True,
                status=view.status, votes=view.votes,
                total_covers=view.total_covers,
                min_sources=result.min_sources or 0,
                n_explanations=result.n_explanations,
                n_spots=result.n_spots,
            )

    # 不再待查：回传当前判定，前端据此收起对照并展示新判定。
    return Comparison(
        point=key, group_index=gi, group=gs,
        with_cover=frozenset(), without_cover=frozenset(),
        outside_cover=frozenset(), pending=False,
        status=view.status, votes=view.votes,
        total_covers=view.total_covers,
        min_sources=result.min_sources or 0,
        n_explanations=result.n_explanations,
        n_spots=result.n_spots,
    )
