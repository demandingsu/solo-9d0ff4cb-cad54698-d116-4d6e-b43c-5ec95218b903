"""求解器单元测试：坏点/星点匹配、最小覆盖枚举、投票与约束冲突。"""

from astro.solver import (
    MAX_SPOTS,
    Spot,
    dead_key,
    solve,
    star_key,
)


def make_spots(spec):
    """spec: [(photo_seq, name, dx, dy, x, y), ...]"""
    return [
        Spot(index=i, photo_seq=p[0], photo_name=p[1], dx=p[2], dy=p[3],
             x=p[4], y=p[5])
        for i, p in enumerate(spec)
    ]


RICH_SPEC = [
    (0, "首张", 0, 0, 120, 80),    # 坏点 D(120,80) + 星 S(120,80)
    (0, "首张", 0, 0, 300, 200),   # 星点 S(300,200) 首批
    (1, "重拍2", 10, -5, 120, 80), # 同一坏点（像素坐标不变）
    (1, "重拍2", 10, -5, 310, 195),# 同一星 S=(300,200)
    (1, "重拍2", 10, -5, 500, 500),# 孤立歧义点 D(500,500)/S(500,500)
    (2, "重拍3", -4, 2, 120, 80),  # 同一坏点
    (2, "重拍3", -4, 2, 296, 202), # 同一星 S=(300,200)
]


def test_rich_dataset_dead_recommended_and_ambiguous_pending():
    r = solve(make_spots(RICH_SPEC))
    assert r.feasible
    assert r.n_spots == 7
    assert r.min_sources == 3          # D(120,80)、S(300,200)、歧义边二选一
    assert r.n_explanations == 2     # 歧义边 {D500} 或 {S500}

    rec = [(s.x, s.y) for s in r.dead_recommended()]
    pend = [(s.x, s.y) for s in r.dead_pending()]
    assert rec == [(120, 80)]
    assert pend == [(500, 500)]

    d120 = r.sources[dead_key(120, 80)]
    assert (d120.votes, d120.total_covers, d120.status) == (2, 2, "recommended")
    assert set(d120.spot_indices) == {0, 2, 5}

    d500 = r.sources[dead_key(500, 500)]
    assert (d500.votes, d500.total_covers) == (1, 2)
    assert d500.status == "pending"

    s300 = r.sources[star_key(300, 200, 0, 0)]
    assert s300.status == "universal"
    assert set(s300.spot_indices) == {1, 3, 6}

    # 两套最简解释恰好是歧义分量的两种选择
    covers = [set(c) for c in r.covers]
    assert frozenset([dead_key(120, 80), star_key(300, 200, 0, 0), dead_key(500, 500)]) in covers
    assert frozenset([dead_key(120, 80), star_key(300, 200, 0, 0), star_key(500, 500, 10, -5)]) in covers


def test_single_spot_is_ambiguous_and_pending():
    spots = make_spots([(0, "首张", 0, 0, 100, 100)])
    r = solve(spots)
    assert r.min_sources == 1
    assert r.n_explanations == 2
    d = r.sources[dead_key(100, 100)]
    s = r.sources[star_key(100, 100, 0, 0)]
    assert d.status == "pending" and d.votes == 1
    assert s.status == "partial" and s.votes == 1


def test_require_pending_dead_makes_it_recommended():
    spots = make_spots([(0, "首张", 0, 0, 100, 100)])
    r = solve(spots, {dead_key(100, 100): "required"})
    assert r.feasible
    assert r.n_explanations == 1
    assert r.covers[0] == frozenset({dead_key(100, 100)})
    rec = r.dead_recommended()
    assert len(rec) == 1 and (rec[0].x, rec[0].y) == (100, 100)


def test_exclude_dead_forces_star():
    spots = make_spots([(0, "首张", 0, 0, 200, 200)])
    r = solve(spots, {dead_key(200, 200): "excluded"})
    assert r.feasible and r.min_sources == 1
    assert r.covers[0] == frozenset({star_key(200, 200, 0, 0)})
    assert r.sources[dead_key(200, 200)].status == "unused"


def test_exclude_star_in_shared_component_forces_both_dead():
    # 两颗亮斑共享同一个星点 S(10,10)，但坏点坐标不同
    spec = [
        (0, "首张", 0, 0, 10, 10),
        (1, "重拍", 5, 0, 15, 10),   # S=(15-5,10)=(10,10)
    ]
    r = solve(make_spots(spec))
    assert r.min_sources == 1
    assert r.covers[0] == frozenset({star_key(10, 10, 0, 0)})

    r2 = solve(make_spots(spec), {star_key(10, 10, 0, 0): "excluded"})
    assert r2.feasible and r2.min_sources == 2
    assert set(r2.covers[0]) == {dead_key(10, 10), dead_key(15, 10)}
    assert {(s.x, s.y) for s in r2.dead_recommended()} == {(10, 10), (15, 10)}


def test_both_endpoints_excluded_is_conflict():
    spots = make_spots([(0, "首张", 0, 0, 100, 100)])
    r = solve(spots, {
        dead_key(100, 100): "excluded",
        star_key(100, 100, 0, 0): "excluded",
    })
    assert not r.feasible
    assert r.conflict is not None
    assert r.conflict.spot_index == 0
    assert "失去全部解释" in r.conflict.message
    assert set(r.conflict.excluded_keys) == {
        dead_key(100, 100), star_key(100, 100, 0, 0)
    }


def test_sixteen_disjoint_spots_enumerates_all_choices():
    # 16 个互不相关的亮斑：每个都有 D/S 两种等优选择 => 2^16 套最简解释
    spec = [(0, "首张", 0, 0, 10 + i, 20 + i) for i in range(MAX_SPOTS)]
    r = solve(make_spots(spec))
    assert r.feasible
    assert r.min_sources == MAX_SPOTS
    assert r.n_explanations == 2 ** MAX_SPOTS
    for i in range(MAX_SPOTS):
        d = r.sources[dead_key(10 + i, 20 + i)]
        assert d.status == "pending"
        assert d.votes == 2 ** (MAX_SPOTS - 1)


def test_empty_spots_is_trivial():
    r = solve([])
    assert r.feasible and r.min_sources == 0 and r.n_explanations == 1
