#!/usr/bin/env python3
"""新规则端到端实测（仅标准库）：48/16 上限、分组因子计数、待查点两套完整
解释对照（含 2^48 与「16 边连通组 × 32 孤立组」的大量组合）、标记生效后
对照口径更新、冲突退回时服务端清单不变。

用法: python3 scripts/verify_compare.py [BASE_URL]

与 verify_demo.py 互补：后者覆盖原有 24 项链路；本脚本覆盖本轮新增能力。
"""

import json
import sys
import time
import urllib.error
import urllib.request
from urllib.parse import urlencode

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"

CHECKS = []


def check(name, condition, detail=""):
    CHECKS.append((name, bool(condition), detail))
    print(f"[{'PASS' if condition else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))


def request(method, path, payload=None, form=None, accept_json=True, timeout=30):
    url = BASE + path
    headers = {}
    data = None
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
        if accept_json:
            headers["Accept"] = "application/json"
    elif form is not None:
        data = urlencode(form).encode("utf-8")
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            ctype = resp.headers.get("Content-Type", "")
            body = json.loads(raw) if "application/json" in ctype else raw
            return resp.status, body
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            body = json.loads(raw)
        except json.JSONDecodeError:
            body = raw
        return exc.code, body


def wait_health():
    for _ in range(40):
        try:
            status, body = request("GET", "/healthz")
            if status == 200 and isinstance(body, dict) and body.get("status") == "ok":
                return True
        except Exception:
            pass
        time.sleep(0.5)
    return False


# ---------------------------------------------------------------------------
# 测试夹具生成
# ---------------------------------------------------------------------------

def disjoint_payload(n, y0=7000):
    """n 个互不相干亮斑（首张照片、平移 0、坐标互不相同）=> n 个单斑组。"""
    return {"title": f"{n} 个互斥亮斑", "photos": [
        {"name": "首张", "dx": 0, "dy": 0,
         "spots": [{"x": i, "y": y0 + i} for i in range(n)]}]}


def tree_payload(seed=90, tree_edges=16, extra_disjoint=32):
    """生成一个 16 边连通树组（每边独占一张照片以任意对齐 D/S 坐标），
    再加 extra_disjoint 个首张孤立亮斑；总数 = 16 + extra_disjoint（<=48）。

    树拓扑生成与 astro.solver 的随机树实验同构（固定种子 => 单组 56 套本地
    最简解释、最少 8 来源）。
    """
    import random
    rnd = random.Random(seed)
    verts = [("D", 0)]
    edges = []
    for i in range(tree_edges):
        parent = rnd.randrange(len(verts))
        kind = "S" if verts[parent][0] == "D" else "D"
        child = len(verts)
        verts.append((kind, i + 1))
        edges.append((parent, child))
    coord = {}
    counters = {"D": 0, "S": 0}
    for vi, (kind, _id) in enumerate(verts):
        counters[kind] += 1
        coord[vi] = (8000 + counters[kind] * 7, 9000 + counters[kind] * 13)

    photos = []
    for i, (u, v) in enumerate(edges):
        if verts[u][0] == "S":
            u, v = v, u
        d = coord[u]
        s = coord[v]
        # 把该边放到自己的照片：像素=D 坐标，平移 = D-S，则扣平移星点=S 坐标。
        photos.append({"name": f"树边照片{i+1}", "dx": d[0] - s[0], "dy": d[1] - s[1],
                      "spots": [{"x": d[0], "y": d[1]}]})
    if extra_disjoint:
        photos.append({"name": "首张孤立组", "dx": 0, "dy": 0,
                       "spots": [{"x": 6000 + i, "y": 6100 + i} for i in range(extra_disjoint)]})
    return {"title": f"树组16 + 孤立{extra_disjoint} = {tree_edges + extra_disjoint} 亮斑",
            "photos": photos}, edges, coord, verts


RICH = {
    "title": "对照实测：移取景重拍 3 张",
    "photos": [
        {"name": "首张", "dx": 0, "dy": 0,
         "spots": [{"x": 120, "y": 80}, {"x": 300, "y": 200}]},
        {"name": "重拍02", "dx": 10, "dy": -5,
         "spots": [{"x": 120, "y": 80}, {"x": 310, "y": 195}, {"x": 500, "y": 500}]},
        {"name": "重拍03", "dx": -4, "dy": 2,
         "spots": [{"x": 120, "y": 80}, {"x": 296, "y": 202}]},
    ],
}

AMBIG = {"title": "对照更新：单斑 (200,200)",
         "photos": [{"name": "首张", "dx": 0, "dy": 0,
                     "spots": [{"x": 200, "y": 200}]}]}


def edge_keys_from_payload(payload):
    """从创建载荷还原每条亮斑边的 (D key, S key)，顺序即全局编号。"""
    edges = []
    idx = 0
    for p in payload["photos"]:
        dx, dy = int(p.get("dx", 0)), int(p.get("dy", 0))
        for sp in p["spots"]:
            x, y = int(sp["x"]), int(sp["y"])
            edges.append((idx, ("D", x, y), ("S", x - dx, y - dy)))
            idx += 1
    return edges


def cover_key_set(cover_sources):
    return {tuple(s["key"]) for s in cover_sources}


def validate_cover_covers_edges(edges, keys, label):
    for idx, dk, sk in edges:
        if dk not in keys and sk not in keys:
            return False, f"{label} 亮斑#{idx+1} 两端 {dk}/{sk} 均不在解释中"
    return True, ""


def main():
    print(f"=== 新功能端到端实测 @ {BASE} ===")
    if not wait_health():
        print("服务未就绪，终止。")
        return 2

    # 页面文案
    s, new_page = request("GET", "/new", accept_json=False)
    check("新建页写明总数 48 与每组 16", s == 200 and "48" in new_page and "每组" in new_page and "16" in new_page,
          f"status={s}")
    s, home = request("GET", "/", accept_json=False)
    check("首页 200", s == 200)

    s, listing_before = request("GET", "/api/analyses")
    count_before = len(listing_before.get("analyses", []))

    # ---------- 1) 总数超限：报个数、不入库 ----------
    print("\n--- 1) 总数 49 > 48 ---")
    payload49 = disjoint_payload(49, y0=8000)
    s, body = request("POST", "/api/analyses", payload=payload49)
    check("49 亮斑创建返回 400", s == 400, f"status={s}")
    check("错误信息报出 49 与上限 48", isinstance(body, dict) and "49" in body.get("error", "") and "48" in body.get("error", ""),
          body.get("error", "")[:120] if isinstance(body, dict) else "")
    check("结构化 limit 细节 code=limit_exceeded",
          isinstance(body, dict) and body.get("code") == "limit_exceeded"
          and body.get("limit", {}).get("total_spots") == 49
          and body["limit"].get("max_total_spots") == 48)
    s, listing_after = request("GET", "/api/analyses")
    check("超限整份分析未入库（记录数不变）",
          len(listing_after.get("analyses", [])) == count_before,
          f"{count_before} -> {len(listing_after.get('analyses', []))}")

    # 扁平表单路径同样被拒（HTML 400 回显新建页）
    form = {"title": "扁平49", "photo_0_name": "首张", "photo_0_dx": "0", "photo_0_dy": "0"}
    for i in range(49):
        form[f"spot_0_{i}_x"] = str(i)
        form[f"spot_0_{i}_y"] = str(9000 + i)
    s, html = request("POST", "/analyses", form=form, accept_json=False)
    check("扁平表单 49 亮斑返回 400 且页面含个数提示",
          s == 400 and "49" in html and "48" in html, f"status={s}")

    # ---------- 2) 组超限：指出要拆的组、不入库 ----------
    print("\n--- 2) 单组 17 个相同坐标亮斑 > 每组 16 ---")
    payload17 = {"title": "组17超限", "photos": [
        {"name": "首张", "dx": 0, "dy": 0,
         "spots": [{"x": 300, "y": 200} for _ in range(17)]}]}
    s, body = request("POST", "/api/analyses", payload=payload17)
    check("17 亮斑同组返回 400", s == 400, f"status={s}")
    msg = body.get("error", "") if isinstance(body, dict) else ""
    check("错误指出第 1 组、17 个、上限 16 与拆分建议",
          "第 1 组" in msg and "17" in msg and "16" in msg and "拆" in msg, msg[:160])
    og = body.get("limit", {}).get("oversized_groups", []) if isinstance(body, dict) else []
    check("结构化 oversized_groups 含 gid=1/spot_count=17 与共用来源",
          len(og) == 1 and og[0]["gid"] == 1 and og[0]["spot_count"] == 17
          and any(sh["x"] == 300 and sh["y"] == 200 for sh in og[0].get("shared_sources", [])))
    s, listing_after2 = request("GET", "/api/analyses")
    check("组超限分析未入库", len(listing_after2.get("analyses", [])) == count_before)

    # ---------- 3) 边界 48 个互斥亮斑：汇总 JSON + 2^48 精确计数 + 对照 ----------
    print("\n--- 3) 48 互斥亮斑：2^48 组合，只返回汇总，对照不展开乘积 ---")
    payload48 = disjoint_payload(48)
    edges48 = edge_keys_from_payload(payload48)
    t0 = time.time()
    s, body = request("POST", "/api/analyses", payload=payload48)
    check("48 亮斑（恰好上限）创建返回 201", s == 201 and body.get("ok"), f"status={s}")
    aid48 = body["id"]

    s, detail48 = request("GET", f"/api/analyses/{aid48}")
    res48 = detail48["result"]
    T48 = 2 ** 48
    check("大分析结果为汇总：无 covers 键、factorized=true、48 个组",
          "covers" not in res48 and res48.get("factorized") is True and len(res48["groups"]) == 48)
    check("精确最少来源=48、解释总数=2^48",
          res48["min_sources"] == 48 and res48["n_explanations"] == T48,
          f"T={res48['n_explanations']}")
    check("分组计数乘积等于总数（黑盒因子校验）",
          __import__("math").prod(g["n_explanations"] for g in res48["groups"]) == T48)
    d0 = next(x for x in res48["pending_dead"] if (x["x"], x["y"]) == (0, 7000))
    check("D@(0,7000) 全局精确票数=2^47 / 2^48",
          d0["votes"] == 2 ** 47 and d0["total_covers"] == T48,
          f"{d0['votes']}/{d0['total_covers']}")

    t0 = time.time()
    s, cmp48 = request("GET", f"/api/analyses/{aid48}/compare?kind=D&x=0&y=7000")
    dt = time.time() - t0
    check("48 组合下对照接口 200 且 <2s（实际 %.3fs）" % dt, s == 200 and cmp48.get("pending") is True and dt < 2.0,
          f"status={s} {dt:.3f}s")
    aw = cover_key_set(cmp48["with"]["sources"])
    bw = cover_key_set(cmp48["without"]["sources"])
    check("对照 A 用该点 / B 不用该点",
          ("D", 0, 7000) in aw and ("D", 0, 7000) not in bw
          and ("S", 0, 7000) not in aw and ("S", 0, 7000) in bw)
    ok_a, err_a = validate_cover_covers_edges(edges48, aw, "A")
    ok_b, err_b = validate_cover_covers_edges(edges48, bw, "B")
    check("两套都是覆盖全部 48 亮斑的完整解释", ok_a and ok_b, err_a or err_b)
    check("组外 47 个来源两套完全一致（对称差恰为该边两端）",
          len(aw & bw) == 47 and aw ^ bw == {("D", 0, 7000), ("S", 0, 7000)},
          f"intersection={len(aw & bw)} xor={sorted(aw ^ bw)}")
    check("对照载荷给出组外一致来源 47 个", len(cmp48["outside_shared"]) == 47)

    # 大分析详情页可渲染且含千分位精确总数
    s, page48 = request("GET", f"/analyses/{aid48}", accept_json=False)
    check("48 亮斑详情页 200 且显示 2^48 千分位总数与分组清单",
          s == 200 and "281,474,976,710,656" in page48 and "最简解释清单" in page48, f"status={s}")

    # ---------- 4) 丰富样例：待查点对照与深链面板 ----------
    print("\n--- 4) 丰富样例 D@(500,500) 两套对照 ---")
    s, body = request("POST", "/api/analyses", payload=RICH)
    check("丰富样例创建 201", s == 201, f"status={s}")
    aid_rich = body["id"]
    edges_rich = edge_keys_from_payload(RICH)
    s, cmp_r = request("GET", f"/api/analyses/{aid_rich}/compare?kind=D&x=500&y=500")
    check("对照接口 200 pending", s == 200 and cmp_r.get("pending") is True)
    ar = cover_key_set(cmp_r["with"]["sources"])
    br = cover_key_set(cmp_r["without"]["sources"])
    check("A 含 D@(500,500)、B 含 S@(490,505)",
          ("D", 500, 500) in ar and ("S", 490, 505) in br and ("D", 500, 500) not in br)
    oka, ea = validate_cover_covers_edges(edges_rich, ar, "A")
    okb, eb = validate_cover_covers_edges(edges_rich, br, "B")
    check("两套均覆盖 7 个亮斑且各 3 来源（=最少来源）",
          oka and okb and cmp_r["with"]["size"] == 3 and cmp_r["without"]["size"] == 3, ea or eb)
    check("组外一致来源恰为 D@(120,80) 与 S@(300,200)",
          {tuple(x["key"]) for x in cmp_r["outside_shared"]} == {("D", 120, 80), ("S", 300, 200)})
    check("差异明细 only_with/only_without 正确",
          {tuple(x["key"]) for x in cmp_r["only_with"]} == {("D", 500, 500)}
          and {tuple(x["key"]) for x in cmp_r["only_without"]} == {("S", 490, 505)})
    s, deep = request("GET", f"/analyses/{aid_rich}?kind=D&x=500&y=500", accept_json=False)
    check("深链详情页服务端渲染对照面板（方案 A/B、选定点）",
          s == 200 and 'id="compare-panel"' in deep and "方案 A" in deep and "方案 B" in deep
          and "选定点" in deep, f"status={s}")
    s, plain = request("GET", f"/analyses/{aid_rich}", accept_json=False)
    check("普通详情页有待查对照按钮且默认无面板",
          s == 200 and 'data-compare-key' in plain and 'id="compare-panel"' not in plain)

    # ---------- 5) 大量组合：16 边连通树组(56 本地套) + 32 孤立组 => 48 斑 ----------
    print("\n--- 5) 树组 16 斑 × 32 孤立组：跨组乘积巨大，对照仍瞬时正确 ---")
    mega, _tree_edges, _coord, _verts = tree_payload()
    edges_mega = edge_keys_from_payload(mega)
    check("Mega 夹具亮斑总数=48", len(edges_mega) == 48, f"n={len(edges_mega)}")
    t0 = time.time()
    s, body = request("POST", "/api/analyses", payload=mega, timeout=60)
    check("Mega 分析创建 201（树组 16 + 孤立 32）", s == 201 and body.get("ok"), f"status={s} {body if s!=201 else ''}")
    aid_mega = body["id"]
    s, dm = request("GET", f"/api/analyses/{aid_mega}")
    rm = dm["result"]
    local_product = __import__("math").prod(g["n_explanations"] for g in rm["groups"])
    print(f"  Mega：最少来源={rm['min_sources']}，全局解释={rm['n_explanations']}，"
          f"组数={len(rm['groups'])}，组计数乘积={local_product}")
    check("Mega 汇总无 covers，组数=33（1 树组 + 32 单斑组）",
          "covers" not in rm and len(rm["groups"]) == 33)
    check("全局总数=各组本地套数之积", rm["n_explanations"] == local_product and rm["n_explanations"] > 10 ** 11,
          f"T={rm['n_explanations']}")

    # 选一个树组内的待查坏点：树组坏点坐标都在 8000+ 区间（孤立组在 6000 段）
    tree_pending = [x for x in rm["pending_dead"] if x["x"] >= 8000]
    check("树组内存在多个待查坏点（本地 56 套组合产生部分票）", len(tree_pending) >= 1,
          f"tree pending={[(x['x'],x['y'],x['votes'],x['total_covers']) for x in tree_pending][:5]}")
    if tree_pending:
        tp = tree_pending[0]
        t0 = time.time()
        s, cmp_t = request("GET", f"/api/analyses/{aid_mega}/compare?kind=D&x={tp['x']}&y={tp['y']}", timeout=30)
        dt = time.time() - t0
        check(f"树组待查 D@({tp['x']},{tp['y']}) 对照 200 且 <2s（{dt:.3f}s）",
              s == 200 and cmp_t.get("pending") is True and dt < 2.0, f"status={s}")
        at = cover_key_set(cmp_t["with"]["sources"])
        bt = cover_key_set(cmp_t["without"]["sources"])
        oka, ea = validate_cover_covers_edges(edges_mega, at, "tree-A")
        okb, eb = validate_cover_covers_edges(edges_mega, bt, "tree-B")
        check("树组对照两套均完整覆盖 48 亮斑", oka and okb, ea or eb)
        check("树组对照中选定点 A 用 B 不用",
              ("D", tp["x"], tp["y"]) in at and ("D", tp["x"], tp["y"]) not in bt)
        # 对称差必须全部落在第 1 组顶点内；组外（32 孤立组）选择一致
        tree_group_keys = set()
        # 从对照载荷 group 信息拿不到全部顶点，用载荷边重建第 1 组：
        # 第 1 组对应前 16 条边（树边照片在前）。
        for _idx, dk, sk in edges_mega[:16]:
            tree_group_keys.add(dk); tree_group_keys.add(sk)
        check("对称差只落在树组内（32 个孤立组来源保持一致）",
              (at ^ bt) <= tree_group_keys, f"xor={sorted(at ^ bt)[:6]}")
        outside = {tuple(x["key"]) for x in cmp_t["outside_shared"]}
        check("组外一致来源数 = 32 个孤立组各 1 个 + 树组未选差异外的共享（≥32）",
              len(outside) >= 32 and outside <= at and outside <= bt, f"outside={len(outside)}")

    # 选一个孤立组待查点做对照（对称差应恰为该边两端）
    sp = next(x for x in rm["pending_dead"] if x["x"] == 6000 and x["y"] == 6100)
    s, cmp_s = request("GET", f"/api/analyses/{aid_mega}/compare?kind=D&x=6000&y=6100")
    as_ = cover_key_set(cmp_s["with"]["sources"])
    bs = cover_key_set(cmp_s["without"]["sources"])
    check("Mega 孤立点对照：两套完整、对称差恰为该边两端、组外 39 来源一致",
          s == 200 and cmp_s.get("pending") is True
          and validate_cover_covers_edges(edges_mega, as_, "sA")[0]
          and validate_cover_covers_edges(edges_mega, bs, "sB")[0]
          and as_ ^ bs == {("D", 6000, 6100), ("S", 6000, 6100)}
          and len(cmp_s["outside_shared"]) == 39,
          f"xor={sorted(as_ ^ bs)} outside={len(cmp_s['outside_shared'])}")

    # ---------- 6) 标记生效后对照口径更新；冲突退回保留清单 ----------
    print("\n--- 6) 改标记后的对照更新与冲突退回 ---")
    # 6a) 丰富样例：D500 必用 -> 对照变为 pending=false / recommended
    d_before = request("GET", f"/api/analyses/{aid_rich}/compare?kind=D&x=500&y=500")[1]
    check("标记前对照 pending", d_before.get("pending") is True)
    s, m = request("POST", f"/api/analyses/{aid_rich}/markings", payload={
        "source_kind": "D", "source_x": 500, "source_y": 500,
        "decision": "required", "evidence": "dark"})
    check("D500 必用标记 200", s == 200 and m.get("ok"), f"status={s}")
    d_after = request("GET", f"/api/analyses/{aid_rich}/compare?kind=D&x=500&y=500")[1]
    check("标记后该点对照返回 pending=false 且新判定 recommended",
          d_after.get("pending") is False and d_after.get("status") == "recommended"
          and d_after.get("votes") == 1 and d_after.get("total_covers") == 1,
          f"pending={d_after.get('pending')} status={d_after.get('status')}")
    detail_r = request("GET", f"/api/analyses/{aid_rich}")[1]["result"]
    check("清单同步：待查为空、D500 进入建议遮蔽、总数收敛为 1",
          detail_r["pending_dead"] == []
          and any((x["x"], x["y"]) == (500, 500) for x in detail_r["recommended_dead"])
          and detail_r["n_explanations"] == 1)

    # 6b) 单斑冲突链路：排除 D 成功 -> 排除 S 冲突 409；冲突响应携带退回前清单
    s, body = request("POST", "/api/analyses", payload=AMBIG)
    aid_amb = body["id"]
    cmp0 = request("GET", f"/api/analyses/{aid_amb}/compare?kind=D&x=200&y=200")[1]
    check("单斑初始对照 pending（1/2）", cmp0.get("pending") is True and cmp0.get("total_covers") == 2)
    s, _ = request("POST", f"/api/analyses/{aid_amb}/markings", payload={
        "source_kind": "D", "source_x": 200, "source_y": 200, "decision": "excluded"})
    check("排除 D200 成功", s == 200, f"status={s}")
    s, conflict = request("POST", f"/api/analyses/{aid_amb}/markings", payload={
        "source_kind": "S", "source_x": 200, "source_y": 200, "decision": "excluded"})
    check("再排除 S200 返回 409 conflict", s == 409 and conflict.get("error") == "conflict")
    cur = conflict.get("current_result", {})
    check("冲突载荷保留退回前清单：唯一解释为 S@(200,200)",
          cur.get("feasible") is True and cur.get("n_explanations") == 1
          and cur["covers"][0][0]["kind"] == "S")
    d_amb = request("GET", f"/api/analyses/{aid_amb}")[1]
    check("被退回标记未入库（仅 D 排除一条）",
          len(d_amb["markings"]) == 1 and d_amb["markings"][0]["source_kind"] == "D"
          and d_amb["markings"][0]["decision"] == "excluded")
    cmp_amb = request("GET", f"/api/analyses/{aid_amb}/compare?kind=D&x=200&y=200")[1]
    check("服务端口径：D200 在 D 排除后为 unused（前端 409 时不刷新，原对照 DOM 保留）",
          cmp_amb.get("pending") is False and cmp_amb.get("status") == "unused")
    # HTML 表单冲突整页 409 且文案要求保留对照语义
    s, html409 = request("POST", f"/analyses/{aid_amb}/markings", form={
        "source_kind": "S", "source_x": "200", "source_y": "200",
        "decision": "excluded", "evidence": "starmap"}, accept_json=False)
    check("HTML 冲突页 409 且提示退回/未写入",
          s == 409 and "标记已退回，原清单保留" in html409 and "没有写入数据库" in html409)

    # ---------- 汇总 ----------
    print("\n=== 新功能实测汇总 ===")
    passed = sum(1 for _, ok, _ in CHECKS if ok)
    for name, ok, detail_txt in CHECKS:
        if not ok:
            print(f"  未通过: {name} {detail_txt}")
    print(f"{passed}/{len(CHECKS)} 项断言通过")
    return 0 if passed == len(CHECKS) else 1


if __name__ == "__main__":
    sys.exit(main())
