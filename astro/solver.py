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
* 枚举全部最小顶点覆盖（n_亮斑 ≤ 16，边数 ≤ 16，可直接 DFS 去重枚举），
  对每个坏点来源投票：

  - 出现在全部最简解释中 → ``recommended``（建议遮蔽）；
  - 只出现在部分最简解释中 → ``pending``（待查）；
  - 不出现在任何最简解释中 → ``unused``。

外部标记
--------
``markings`` 把来源键映射到 ``required``（必用，强制选入）或
``excluded``（排除，强制剔除）。若某条边的两个端点都被排除，该亮斑便失去
全部解释，求解器返回 :class:`Conflict`，由 Web 层退回本次标记、不落库。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

#: 坏点来源种类
DEAD = "D"
#: 星点来源种类
STAR = "S"

#: 单份分析允许的亮斑（亮斑记录）总数上限
MAX_SPOTS = 16

Decision = str  # "required" | "excluded"
SourceKey = Tuple[str, int, int]  # (kind, x, y)


def dead_key(x: int, y: int) -> SourceKey:
    """坏点的传感器坐标键（= 照片内像素坐标）。"""
    return (DEAD, int(x), int(y))


def star_key(x: int, y: int, dx: int, dy: int) -> SourceKey:
    """星点扣除照片平移后的参考坐标键。"""
    return (STAR, int(x) - int(dx), int(y) - int(dy))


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


@dataclass
class SourceView:
    """一个候选来源在当前最简解释集合中的投票情况。"""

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
class SolveResult:
    feasible: bool
    n_spots: int
    min_sources: Optional[int]
    n_explanations: int
    covers: List[frozenset]  # 每个元素是 frozenset[SourceKey]
    sources: Dict[SourceKey, SourceView]
    conflict: Optional[Conflict] = None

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

    def to_dict(self, include_covers: bool = True) -> dict:
        data = {
            "feasible": self.feasible,
            "n_spots": self.n_spots,
            "min_sources": self.min_sources,
            "n_explanations": self.n_explanations,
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
                    {"kind": k[0], "x": k[1], "y": k[2],
                     "label": ("坏点" if k[0] == DEAD else "星点")
                              + f"@({k[1]},{k[2]})"}
                    for k in sorted(cover, key=lambda k: (k[0], k[1], k[2]))
                ]
                for cover in self.covers
            ]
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


def solve(
    spots: Sequence[Spot],
    markings: Optional[Dict[SourceKey, Decision]] = None,
) -> SolveResult:
    """枚举约束下的全部最小顶点覆盖并完成坏点投票。

    :param spots: 该分析的全部亮斑（顺序即全局编号）。
    :param markings: 来源键 -> ``required``/``excluded`` 的当前标记。
    :returns: :class:`SolveResult`；不可行时 ``feasible=False`` 并带 conflict。
    """
    marks = _normalise_markings(markings)

    # 1) 建立二分图顶点（来源）与边（亮斑）。
    vertex_index: Dict[SourceKey, int] = {}
    vertices: List[SourceKey] = []
    edges: List[Tuple[int, int, int]] = []  # (dead_idx, star_idx, spot_index)

    for sp in spots:
        dk, sk = sp.dkey, sp.skey
        for key in (dk, sk):
            if key not in vertex_index:
                vertex_index[key] = len(vertices)
                vertices.append(key)
        edges.append((vertex_index[dk], vertex_index[sk], sp.index))

    forced_in = {
        vertex_index[k]
        for k, decision in marks.items()
        if decision == "required" and k in vertex_index
    }
    forced_out = {
        vertex_index[k]
        for k, decision in marks.items()
        if decision == "excluded" and k in vertex_index
    }

    # 2) 可行性预检：一条亮斑边的两个候选来源都被排除 => 失去全部解释。
    for u, v, spot_idx in edges:
        if u in forced_out and v in forced_out:
            sp = spots[spot_idx]
            excluded = [
                vertices[i] for i in (u, v) if i in forced_out
            ]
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
            )

    # 3) DFS 枚举全部（受约束的）最小顶点覆盖，位掩码去重。
    start_mask = 0
    for idx in forced_in:
        start_mask |= 1 << idx

    best_size: Optional[int] = None
    best_masks: set[int] = set()

    def dfs(mask: int) -> None:
        nonlocal best_size
        uncovered = None
        for edge in edges:
            u, v, _ = edge
            if not (mask & (1 << u)) and not (mask & (1 << v)):
                uncovered = edge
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

        u, v, _ = uncovered
        current_size = mask.bit_count()
        # 尚有未覆盖边且当前已达到已知最优：再选顶点只会更大，不可能产生
        # 更优或同优的完整覆盖，剪枝安全。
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

    if best_size is None:  # 理论上不可达（预检已覆盖唯一不可行情形）
        return SolveResult(
            feasible=False, n_spots=len(spots), min_sources=None,
            n_explanations=0, covers=[], sources={},
            conflict=Conflict(0, "未知亮斑", dead_key=dead_key(0, 0),
                              star_key=star_key(0, 0, 0, 0), excluded_keys=[]),
        )

    # 4) 统计每个来源在多少套最简解释中出现。
    masks = sorted(best_masks)
    total = len(masks)
    votes = [0] * len(vertices)
    for mask in masks:
        for i in range(len(vertices)):
            if mask & (1 << i):
                votes[i] += 1

    sources: Dict[SourceKey, SourceView] = {}
    for i, key in enumerate(vertices):
        explained = sorted({
            spot_idx for u, v, spot_idx in edges if u == i or v == i
        })
        count = votes[i]
        if key[0] == DEAD:
            if total and count == total:
                status = "recommended"
            elif count > 0:
                status = "pending"
            else:
                status = "unused"
        else:
            if total and count == total:
                status = "universal"
            elif count > 0:
                status = "partial"
            else:
                status = "unused"
        sources[key] = SourceView(
            key=key, kind=key[0], x=key[1], y=key[2],
            spot_indices=explained, votes=count, total_covers=total,
            status=status,
        )

    covers = [
        frozenset(vertices[i] for i in range(len(vertices)) if mask & (1 << i))
        for mask in masks
    ]

    return SolveResult(
        feasible=True,
        n_spots=len(spots),
        min_sources=best_size,
        n_explanations=total,
        covers=covers,
        sources=sources,
        conflict=None,
    )
