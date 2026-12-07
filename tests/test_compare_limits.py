"""新规则与对照功能测试：48/16 上限、分组因子计数、两套解释对照、
标记更新后对照语义、JSON 大分析汇总。"""

import pytest

from astro.solver import (
    MAX_GROUP_SPOTS,
    MAX_TOTAL_SPOTS,
    Spot,
    build_comparison,
    check_limits,
    solve,
)


def make_spots(spec):
    return [
        Spot(index=i, photo_seq=p[0], photo_name=p[1], dx=p[2], dy=p[3],
             x=p[4], y=p[5])
        for i, p in enumerate(spec)
    ]


RICH_SPEC = [
    (0, "首张", 0, 0, 120, 80),
    (0, "首张", 0, 0, 300, 200),
    (1, "重拍2", 10, -5, 120, 80),
    (1, "重拍2", 10, -5, 310, 195),
    (1, "重拍2", 10, -5, 500, 500),
    (2, "重拍3", -4, 2, 120, 80),
    (2, "重拍3", -4, 2, 296, 202),
]


# ---------------------------------------------------------------------------
# 上限与分组
# ---------------------------------------------------------------------------

def test_constants_match_spec():
    assert MAX_TOTAL_SPOTS == 48
    assert MAX_GROUP_SPOTS == 16


def test_48_disjoint_spots_are_48_single_spot_groups():
    spec = [(0, "首张", 0, 0, i, 3000 + i) for i in range(48)]
    spots = make_spots(spec)
    violation = check_limits(spots)
    assert violation is None
    r = solve(spots)
    assert r.feasible and r.n_spots == 48
    assert len(r.groups) == 48
    assert r.min_sources == 48
    assert r.n_explanations == 2 ** 48
    assert r.covers == []  # 大分析不物化全局组合
    assert r.factorized is True


def test_49_total_violation_reports_count():
    spec = [(0, "首张", 0, 0, i, 4000 + i) for i in range(49)]
    v = check_limits(make_spots(spec))
    assert v is not None and v.over_total
    assert v.total_spots == 49 and v.max_total == 48
    msg = v.message
    assert "49" in msg and "48" in msg and "未写入数据库" in msg


def test_17_parallel_spots_form_one_oversized_group():
    spec = [(0, "首张", 0, 0, 300, 200) for _ in range(17)]
    v = check_limits(make_spots(spec))
    assert v is not None and not v.over_total
    assert len(v.oversized_groups) == 1
    g = v.oversized_groups[0]
    assert g.gid == 1 and g.spot_count == 17
    assert any(k[0] == "S" and k[1] == 300 and k[2] == 200 for k in g.shared_keys)
    assert "第 1 组" in v.message and "17" in v.message


def test_group_of_16_is_allowed():
    # 16 个亮斑全部共享同一星点 S@(300,200)（用不同平移把各自星点键对齐）。
    spec = []
    for i in range(16):
        x, y = 1000 + i, 2000 + i
        dx, dy = x - 300, y - 200  # S = (x-dx, y-dy) = (300,200)
        spec.append((i % 5, f"照片{i}", dx, dy, x, y))
    v = check_limits(make_spots(spec))
    assert v is None


def test_group_numbering_follows_first_spot_order():
    # 组 A 含亮斑 #1、#3（共享 D@(10,10)）；组 B 是 #2 的孤立歧义边。
    spec = [
        (0, "p", 0, 0, 10, 10),    # #1 D(10,10)-S(10,10)
        (0, "p", 0, 0, 20, 20),    # #2 孤立
        (1, "p", 5, 0, 15, 10),    # #3 D(15,10)-S(10,10) 与 #1 的 S 共享? 否
    ]
    # 让 #3 与 #1 共享 D@(10,10)：同一像素坐标 (10,10) 出现在另一照片
    spec[2] = (1, "p", 5, 0, 10, 10)  # D(10,10); S=(5,10)
    r = solve(make_spots(spec))
    gids = [(g.info.gid, g.info.spot_indices) for g in r.groups]
    assert gids == [(1, [0, 2]), (2, [1])]


# ---------------------------------------------------------------------------
# 因子计数与投票等价性
# ---------------------------------------------------------------------------

def test_rich_sample_factorized_counts_unchanged():
    r = solve(make_spots(RICH_SPEC))
    assert r.min_sources == 3 and r.n_explanations == 2
    d500 = r.sources[("D", 500, 500)]
    assert d500.votes == 1 and d500.total_covers == 2 and d500.status == "pending"
    d120 = r.sources[("D", 120, 80)]
    assert d120.votes == 2 and d120.status == "recommended"


def test_global_votes_product_across_groups():
    # 两个独立歧义组，每组 2 套 => 全局 4 套；每个待查点 2 票。
    spec = [
        (0, "p", 0, 0, 1, 1),
        (0, "p", 0, 0, 2, 2),
    ]
    r = solve(make_spots(spec))
    assert r.n_explanations == 4 and r.min_sources == 2
    for key in (("D", 1, 1), ("D", 2, 2)):
        sv = r.sources[key]
        assert sv.votes == 2 and sv.total_covers == 4 and sv.status == "pending"


def test_factorized_votes_match_materialized_covers_for_small():
    import random
    from collections import Counter
    random.seed(2026)
    for _ in range(25):
        n = random.randint(1, 14)
        spec = []
        for i in range(n):
            x = random.choice([10, 20, 30, 40]) + (i if random.random() < 0.3 else 0)
            y = random.choice([100, 200, 300]) + i
            dx = random.choice([0, 0, 4, -2])
            dy = random.choice([0, 3, -3])
            spec.append((random.randint(0, 3), "p", dx, dy, x, y))
        r = solve(make_spots(spec))
        cnt = Counter()
        for cover in r.covers:
            for k in cover:
                cnt[k] += 1
        assert r.n_explanations == len(r.covers)
        for k, sv in r.sources.items():
            assert sv.votes == cnt[k]
            assert sv.total_covers == len(r.covers)


# ---------------------------------------------------------------------------
# 两套解释对照
# ---------------------------------------------------------------------------

def test_comparison_rich_pending_point_two_complete_covers():
    r = solve(make_spots(RICH_SPEC))
    comp = build_comparison(r, ("D", 500, 500))
    assert comp is not None and comp.pending is True
    d = comp.to_dict()
    assert d["pending"] is True
    aw = {tuple(s["key"]) for s in d["with"]["sources"]}
    bw = {tuple(s["key"]) for s in d["without"]["sources"]}
    assert ("D", 500, 500) in aw and ("D", 500, 500) not in bw
    assert ("S", 490, 505) not in aw and ("S", 490, 505) in bw
    # 两套都是完整覆盖
    for sp in make_spots(RICH_SPEC):
        assert sp.dkey in aw or sp.skey in aw
        assert sp.dkey in bw or sp.skey in bw
    # 组外来源完全一致，对称差只落在选定点所在组
    sel = set(r.groups[comp.group_index].info.vertex_keys)
    assert (aw ^ bw) <= sel
    outside = {tuple(s["key"]) for s in d["outside_shared"]}
    assert outside == {("D", 120, 80), ("S", 300, 200)}
    assert outside <= aw and outside <= bw
    assert d["with"]["size"] == d["without"]["size"] == 3


def test_comparison_honors_current_markings():
    # 已排除 D@(500,500) 后该点不再待查 -> pending=False
    r = solve(make_spots(RICH_SPEC), {("D", 500, 500): "excluded"})
    d = build_comparison(r, ("D", 500, 500)).to_dict()
    assert d["pending"] is False and d["status"] == "unused"
    # 对另一个仍待查的点（构造双组场景）：强制标记必须同时出现在两套中
    spec = [(0, "p", 0, 0, 1, 1), (0, "p", 0, 0, 2, 2)]
    spots = make_spots(spec)
    r2 = solve(spots, {("D", 1, 1): "required"})
    d2 = build_comparison(r2, ("D", 2, 2)).to_dict()
    assert d2["pending"] is True
    for side in ("with", "without"):
        keys = {tuple(s["key"]) for s in d2[side]["sources"]}
        assert ("D", 1, 1) in keys  # 标记在两套完整解释中都被遵守
    # 被必用的点本身对照时不再待查
    d3 = build_comparison(r2, ("D", 1, 1)).to_dict()
    assert d3["pending"] is False and d3["status"] == "recommended"


def test_comparison_unknown_key_returns_none():
    r = solve(make_spots(RICH_SPEC))
    assert build_comparison(r, ("D", 999, 999)) is None


def test_comparison_48_disjoint_no_global_expansion():
    import time
    spec = [(0, "首张", 0, 0, i, 5000 + i) for i in range(48)]
    r = solve(make_spots(spec))
    t0 = time.time()
    d = build_comparison(r, ("D", 0, 5000)).to_dict()
    elapsed = time.time() - t0
    assert elapsed < 1.0
    aw = {tuple(s["key"]) for s in d["with"]["sources"]}
    bw = {tuple(s["key"]) for s in d["without"]["sources"]}
    assert len(aw) == 48 and len(bw) == 48
    assert len(aw & bw) == 47  # 其余 47 组选择完全一致
    assert aw ^ bw == {("D", 0, 5000), ("S", 0, 5000)}


def test_comparison_connected_tree_group_many_local_covers():
    # 16 条边的随机树（单组），种子 90 实测 56 套本地最简解释。
    import random
    rnd = random.Random(90)
    verts = [("D", 0)]
    edges = []
    for i in range(16):
        parent = rnd.randrange(len(verts))
        kind = "S" if verts[parent][0] == "D" else "D"
        verts.append((kind, i + 1))
        edges.append((parent, len(verts) - 1))
    coord = {}
    counters = {"D": 0, "S": 0}
    for vi, (kind, _id) in enumerate(verts):
        counters[kind] += 1
        coord[vi] = (8000 + counters[kind] * 7, 9000 + counters[kind] * 13)
    spec = []
    for i, (u, v) in enumerate(edges):
        if verts[u][0] == "S":
            u, v = v, u
        d = coord[u]; s = coord[v]
        spec.append((i % 4, "p", d[0] - s[0], d[1] - s[1], d[0], d[1]))
    spots = make_spots(spec)
    r = solve(spots)
    assert len(r.groups) == 1
    assert r.groups[0].n_explanations >= 20  # 大量本地组合
    # 找一个部分票坏点做对照
    pend = r.dead_pending()
    assert pend
    target = pend[0].key
    d = build_comparison(r, target).to_dict()
    assert d["pending"] is True
    aw = {tuple(s["key"]) for s in d["with"]["sources"]}
    bw = {tuple(s["key"]) for s in d["without"]["sources"]}
    assert target in aw and target not in bw
    for sp in spots:
        assert sp.dkey in aw or sp.skey in aw
        assert sp.dkey in bw or sp.skey in bw
    # 单组时没有组外来源
    assert d["outside_shared"] == []


# ---------------------------------------------------------------------------
# Web / API
# ---------------------------------------------------------------------------

def test_api_compare_endpoint_rich(client):
    aid = client.post("/api/analyses", json={"title": "rich", "photos": [
        {"name": "首张", "dx": 0, "dy": 0,
         "spots": [{"x": 120, "y": 80}, {"x": 300, "y": 200}]},
        {"name": "p2", "dx": 10, "dy": -5,
         "spots": [{"x": 120, "y": 80}, {"x": 310, "y": 195}, {"x": 500, "y": 500}]},
        {"name": "p3", "dx": -4, "dy": 2,
         "spots": [{"x": 120, "y": 80}, {"x": 296, "y": 202}]},
    ]}).get_json()["id"]

    resp = client.get(f"/api/analyses/{aid}/compare?kind=D&x=500&y=500")
    assert resp.status_code == 200
    d = resp.get_json()
    assert d["ok"] is True and d["pending"] is True
    assert d["point"]["label"] == "坏点@(500,500)"
    assert len(d["with"]["sources"]) == 3 and len(d["without"]["sources"]) == 3
    assert len(d["outside_shared"]) == 2

    # 非法参数 / 未知来源
    assert client.get(f"/api/analyses/{aid}/compare?kind=X&x=1&y=2").status_code == 400
    assert client.get(f"/api/analyses/{aid}/compare?kind=D&x=999&y=999").status_code == 400

    # 兼容参数形式与 POST
    r_alias = client.get(f"/api/analyses/{aid}/compare?source=D@(500,500)")
    assert r_alias.status_code == 200 and r_alias.get_json()["pending"] is True
    r_post = client.post(f"/api/analyses/{aid}/compare", json={
        "kind": "D", "x": 500, "y": 500})
    assert r_post.status_code == 200 and r_post.get_json()["point"]["x"] == 500
    r_form = client.post(f"/api/analyses/{aid}/compare", data={
        "source": "坏点@(500,500)"})
    assert r_form.status_code == 200 and r_form.get_json()["pending"] is True


def test_api_compare_updates_after_marking(client):
    payload = {"title": "cmp-update", "photos": [
        {"name": "首张", "dx": 0, "dy": 0, "spots": [{"x": 200, "y": 200}]}]}
    aid = client.post("/api/analyses", json=payload).get_json()["id"]

    d0 = client.get(f"/api/analyses/{aid}/compare?kind=D&x=200&y=200").get_json()
    assert d0["pending"] is True and d0["votes"] == 1 and d0["total_covers"] == 2

    # 暗场必用 -> 该点转为建议遮蔽；对照接口返回 pending=false 与新判定
    r = client.post(f"/api/analyses/{aid}/markings", json={
        "source_kind": "D", "source_x": 200, "source_y": 200,
        "decision": "required", "evidence": "dark"})
    assert r.status_code == 200
    d1 = client.get(f"/api/analyses/{aid}/compare?kind=D&x=200&y=200").get_json()
    assert d1["pending"] is False
    assert d1["status"] == "recommended"
    assert d1["votes"] == 1 and d1["total_covers"] == 1

    # 撤销后恢复待查
    mid = client.get(f"/api/analyses/{aid}").get_json()["markings"][0]["id"]
    assert client.delete(f"/api/analyses/{aid}/markings/{mid}").status_code == 200
    d2 = client.get(f"/api/analyses/{aid}/compare?kind=D&x=200&y=200").get_json()
    assert d2["pending"] is True and d2["total_covers"] == 2


def test_conflict_rollback_keeps_compare_state_server_side(client):
    payload = {"title": "conflict-cmp", "photos": [
        {"name": "首张", "dx": 0, "dy": 0, "spots": [{"x": 200, "y": 200}]}]}
    aid = client.post("/api/analyses", json=payload).get_json()["id"]
    # 先排除 D（合法），唯一解释为 S
    r1 = client.post(f"/api/analyses/{aid}/markings", json={
        "source_kind": "D", "source_x": 200, "source_y": 200,
        "decision": "excluded"})
    assert r1.status_code == 200
    # 再排除 S -> 409；响应携带退回前 current_result（唯一 S 解释）
    r2 = client.post(f"/api/analyses/{aid}/markings", json={
        "source_kind": "S", "source_x": 200, "source_y": 200,
        "decision": "excluded"})
    assert r2.status_code == 409
    body = r2.get_json()
    assert body["error"] == "conflict"
    cur = body["current_result"]
    assert cur["feasible"] is True and cur["n_explanations"] == 1
    assert cur["covers"][0][0]["kind"] == "S"
    # 数据库与对照口径仍是 D 排除后的状态
    detail = client.get(f"/api/analyses/{aid}").get_json()
    assert len(detail["markings"]) == 1
    cmp_d = client.get(f"/api/analyses/{aid}/compare?kind=D&x=200&y=200").get_json()
    assert cmp_d["pending"] is False and cmp_d["status"] == "unused"


def test_detail_page_renders_compare_panel_with_query(client):
    payload = {"title": "deep-link", "photos": [
        {"name": "首张", "dx": 0, "dy": 0, "spots": [{"x": 500, "y": 500}]}]}
    aid = client.post("/api/analyses", json=payload).get_json()["id"]
    page = client.get(f"/analyses/{aid}?kind=D&x=500&y=500")
    assert page.status_code == 200
    text = page.get_data(as_text=True)
    assert 'id="compare-panel"' in text
    assert "两套完整最简解释对照" in text
    assert "方案 A" in text and "方案 B" in text
    # 普通详情页默认不含面板，但有待查对照按钮
    plain = client.get(f"/analyses/{aid}").get_data(as_text=True)
    assert 'data-compare-key' in plain and "对照两套完整解释" in plain

    # 该点被必用后，旧深链不再渲染空面板，而是提示新判定
    client.post(f"/api/analyses/{aid}/markings", json={
        "source_kind": "D", "source_x": 500, "source_y": 500,
        "decision": "required", "evidence": "dark"})
    stale = client.get(f"/analyses/{aid}?kind=D&x=500&y=500")
    assert stale.status_code == 200
    stale_text = stale.get_data(as_text=True)
    assert 'id="compare-panel"' not in stale_text
    assert "已不再是待查坏点" in stale_text and "建议遮蔽" in stale_text


def test_large_analysis_api_summary_and_page_group_list(client):
    payload = {"title": "large", "photos": [
        {"name": "首张", "dx": 0, "dy": 0,
         "spots": [{"x": i, "y": 6000 + i} for i in range(48)]}]}
    aid = client.post("/api/analyses", json=payload).get_json()["id"]
    detail = client.get(f"/api/analyses/{aid}").get_json()
    assert "covers" not in detail["result"]
    assert "covers" not in detail["baseline"]
    assert len(detail["result"]["groups"]) == 48
    assert detail["limits"]["max_total_spots"] == 48
    page = client.get(f"/analyses/{aid}")
    assert page.status_code == 200
    text = page.get_data(as_text=True)
    assert "最简解释清单" in text and "第 1 组" in text
    assert "281,474,976,710,656" in text  # 2^48 千分位精确总数
