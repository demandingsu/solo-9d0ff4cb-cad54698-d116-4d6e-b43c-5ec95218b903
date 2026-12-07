"""Flask 网页 / API 全流程测试：创建、投票、待查转遮蔽、冲突退回、持久化。"""

import json

RICH_PAYLOAD = {
    "title": "实测样例：移取景重拍 3 张",
    "photos": [
        {"name": "首张", "dx": 0, "dy": 0,
         "spots": [{"x": 120, "y": 80}, {"x": 300, "y": 200}]},
        {"name": "重拍02", "dx": 10, "dy": -5,
         "spots": [{"x": 120, "y": 80}, {"x": 310, "y": 195}, {"x": 500, "y": 500}]},
        {"name": "重拍03", "dx": -4, "dy": 2,
         "spots": [{"x": 120, "y": 80}, {"x": 296, "y": 202}]},
    ],
}

AMBIG_PAYLOAD = {
    "title": "最小歧义样例：单张单斑",
    "photos": [
        {"name": "首张", "dx": 0, "dy": 0,
         "spots": [{"x": 200, "y": 200}]},
    ],
}


def mark(client, aid, kind, x, y, decision, evidence="manual", fmt="/api"):
    url = f"{fmt}/analyses/{aid}/markings" if fmt == "/api" else f"/analyses/{aid}/markings"
    if fmt == "/api":
        return client.post(url, json={
            "source_kind": kind, "source_x": x, "source_y": y,
            "decision": decision, "evidence": evidence,
        })
    return client.post(url, data={
        "source_kind": kind, "source_x": x, "source_y": y,
        "decision": decision, "evidence": evidence,
    })


# ---------------------------------------------------------------------------
# 基础页面与健康检查
# ---------------------------------------------------------------------------

def test_healthz(client):
    resp = client.get("/healthz")
    assert resp.status_code == 200
    assert resp.get_json() == {"status": "ok"}


def test_pages_render(client):
    assert client.get("/").status_code == 200
    new_page = client.get("/new")
    assert new_page.status_code == 200
    assert "填入示例数据".encode() in new_page.data


def test_404_page(client):
    resp = client.get("/analyses/999")
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# 创建与初始甄别
# ---------------------------------------------------------------------------

def test_create_rich_analysis_and_initial_classification(client):
    resp = client.post("/api/analyses", json=RICH_PAYLOAD)
    assert resp.status_code == 201, resp.get_data(as_text=True)
    aid = resp.get_json()["id"]

    detail = client.get(f"/api/analyses/{aid}").get_json()
    assert detail["ok"] is True
    res = detail["result"]
    assert res["n_spots"] == 7
    assert res["min_sources"] == 3
    assert res["n_explanations"] == 2

    rec = {(s["x"], s["y"]) for s in res["recommended_dead"]}
    pend = {(s["x"], s["y"]) for s in res["pending_dead"]}
    assert rec == {(120, 80)}
    assert pend == {(500, 500)}

    # 录入核对表中的 D/S 坐标
    page = client.get(f"/analyses/{aid}")
    assert page.status_code == 200
    text = page.get_data(as_text=True)
    assert "建议遮蔽" in text and "待查" in text
    assert "D@(120, 80)" in text
    assert "S@(300, 200)" in text
    assert "实测样例：移取景重拍 3 张" in text


def test_list_api_contains_record(client):
    aid = client.post("/api/analyses", json=AMBIG_PAYLOAD).get_json()["id"]
    listing = client.get("/api/analyses").get_json()["analyses"]
    assert any(row["id"] == aid and row["spot_count"] == 1 for row in listing)


# ---------------------------------------------------------------------------
# 核心实测一：待查点 -> 定为必用 -> 转为建议遮蔽
# ---------------------------------------------------------------------------

def test_pending_point_becomes_recommended_after_required_mark(client):
    aid = client.post("/api/analyses", json=RICH_PAYLOAD).get_json()["id"]

    before = client.get(f"/api/analyses/{aid}").get_json()["result"]
    assert {(s["x"], s["y"]) for s in before["pending_dead"]} == {(500, 500)}
    assert len(before["recommended_dead"]) == 1

    resp = mark(client, aid, "D", 500, 500, "required", evidence="dark")
    assert resp.status_code == 200, resp.get_data(as_text=True)
    body = resp.get_json()
    assert body["ok"] is True

    after = client.get(f"/api/analyses/{aid}").get_json()
    markings = after["markings"]
    assert len(markings) == 1
    m = markings[0]
    assert (m["source_kind"], m["source_x"], m["source_y"],
            m["decision"], m["evidence"]) == ("D", 500, 500, "required", "dark")

    res = after["result"]
    assert res["n_explanations"] == 1  # 歧义分量被强制选择
    rec = {(s["x"], s["y"]): s["votes"] for s in res["recommended_dead"]}
    assert set(rec) == {(120, 80), (500, 500)}
    assert all(v == 1 for v in rec.values())
    assert res["pending_dead"] == []

    # 页面上该卡片出现在建议遮蔽区且带已生效标记
    page = client.get(f"/analyses/{aid}").get_data(as_text=True)
    assert "已凭「暗场照」定为<strong>必用</strong>" in page


def test_chinese_aliases_accepted(client):
    aid = client.post("/api/analyses", json=AMBIG_PAYLOAD).get_json()["id"]
    resp = client.post(f"/api/analyses/{aid}/markings", json={
        "source_kind": "坏点", "source_x": 200, "source_y": 200,
        "decision": "必用", "evidence": "暗场",
    })
    assert resp.status_code == 200, resp.get_data(as_text=True)
    res = client.get(f"/api/analyses/{aid}").get_json()["result"]
    assert {(s["x"], s["y"]) for s in res["recommended_dead"]} == {(200, 200)}


# ---------------------------------------------------------------------------
# 核心实测二：冲突标记被退回，原清单与数据库保持不变
# ---------------------------------------------------------------------------

def test_conflicting_mark_is_rolled_back_and_not_persisted(client):
    aid = client.post("/api/analyses", json=AMBIG_PAYLOAD).get_json()["id"]

    # 第一步：排除坏点 D@(200,200) —— 合法，唯一解释改为星点 S@(200,200)
    r1 = mark(client, aid, "D", 200, 200, "excluded", evidence="dark")
    assert r1.status_code == 200, r1.get_data(as_text=True)
    d1 = client.get(f"/api/analyses/{aid}").get_json()
    assert len(d1["markings"]) == 1
    assert d1["result"]["min_sources"] == 1
    assert d1["result"]["covers"][0][0]["kind"] == "S"

    # 第二步：再排除同一亮斑的星点端点 -> 该亮斑失去全部解释 -> 409 退回
    r2 = mark(client, aid, "S", 200, 200, "excluded", evidence="starmap")
    assert r2.status_code == 409
    conflict_body = r2.get_json()
    assert conflict_body["ok"] is False
    assert conflict_body["error"] == "conflict"
    conflict = conflict_body["conflict"]
    assert conflict["spot_index"] == 0
    assert "失去全部解释" in conflict["message"]
    assert {"kind": "D", "x": 200, "y": 200} in [
        {"kind": k[0], "x": k[1], "y": k[2]} for k in conflict["excluded_keys"]
    ]

    # 数据库中只有第一步的标记；被退回的 S 排除没有落库
    d2 = client.get(f"/api/analyses/{aid}").get_json()
    assert len(d2["markings"]) == 1
    kept = d2["markings"][0]
    assert (kept["source_kind"], kept["decision"]) == ("D", "excluded")
    # 清单仍是退回前的状态：唯一解释为星点
    assert d2["result"]["feasible"] is True
    assert d2["result"]["covers"][0][0] == {
        "kind": "S", "x": 200, "y": 200,
        "label": "星点@(200,200)",
    }


def test_html_form_conflict_renders_rollback_page(client):
    aid = client.post("/api/analyses", json=AMBIG_PAYLOAD).get_json()["id"]
    mark(client, aid, "D", 200, 200, "excluded", evidence="dark")

    # 无 Accept: json 的表单提交 -> 整页 409，显示退回说明
    resp = mark(client, aid, "S", 200, 200, "excluded",
                evidence="starmap", fmt="html")
    assert resp.status_code == 409
    text = resp.get_data(as_text=True)
    assert "标记已退回，原清单保留" in text
    assert "没有写入数据库" in text

    markings = client.get(f"/api/analyses/{aid}").get_json()["markings"]
    assert len(markings) == 1 and markings[0]["source_kind"] == "D"


def test_undo_marking_restores_original_pending_list(client):
    aid = client.post("/api/analyses", json=AMBIG_PAYLOAD).get_json()["id"]
    mark(client, aid, "D", 200, 200, "required", evidence="dark")
    mid = client.get(f"/api/analyses/{aid}").get_json()["markings"][0]["id"]

    resp = client.delete(f"/api/analyses/{aid}/markings/{mid}")
    assert resp.status_code == 200
    detail = client.get(f"/api/analyses/{aid}").get_json()
    assert detail["markings"] == []
    assert detail["result"]["n_explanations"] == 2
    assert {(s["x"], s["y"]) for s in detail["result"]["pending_dead"]} == {(200, 200)}


def test_clear_all_markings_via_html_form(client):
    aid = client.post("/api/analyses", json=RICH_PAYLOAD).get_json()["id"]
    mark(client, aid, "D", 500, 500, "required", evidence="dark")
    resp = client.post(f"/analyses/{aid}/markings/clear")
    assert resp.status_code == 303
    detail = client.get(f"/api/analyses/{aid}").get_json()
    assert detail["markings"] == []
    assert detail["result"]["n_explanations"] == 2


# ---------------------------------------------------------------------------
# 表单解析与输入校验
# ---------------------------------------------------------------------------

def test_flat_form_create_redirects_and_renders(client):
    resp = client.post("/analyses", data={
        "title": "扁平表单测试",
        "photo_0_name": "首张", "photo_0_dx": "0", "photo_0_dy": "0",
        "spot_0_0_x": "10", "spot_0_0_y": "20",
        "spot_0_1_x": "10", "spot_0_1_y": "20",
        "photo_1_name": "重拍", "photo_1_dx": "3", "photo_1_dy": "0",
        "spot_1_0_x": "13", "spot_1_0_y": "20",
    })
    assert resp.status_code == 303
    location = resp.headers["Location"]
    assert location.startswith("/analyses/")
    page = client.get(location)
    assert page.status_code == 200
    text = page.get_data(as_text=True)
    assert "扁平表单测试" in text
    assert "S@(10, 20)" in text  # (13-3, 20-0)


def test_json_data_hidden_field_create(client):
    payload = json.dumps(AMBIG_PAYLOAD, ensure_ascii=False)
    resp = client.post("/analyses", data={"data": payload})
    assert resp.status_code == 303
    aid = int(resp.headers["Location"].rsplit("/", 1)[-1])
    detail = client.get(f"/api/analyses/{aid}").get_json()
    assert detail["title"] == "最小歧义样例：单张单斑"


def test_too_many_spots_rejected(client):
    # 新规则：总数上限 48；49 个互不相干亮斑（各自成组）仍因总数超限被拒。
    payload = {"title": "总数超限", "photos": [
        {"name": "首张", "dx": 0, "dy": 0,
         "spots": [{"x": i, "y": 1000 + i} for i in range(49)]}
    ]}
    resp = client.post("/api/analyses", json=payload)
    assert resp.status_code == 400
    body = resp.get_json()
    assert "49" in body["error"] and "48" in body["error"]
    assert body.get("code") == "limit_exceeded"
    # 整份分析未入库
    assert client.get("/api/analyses").get_json()["analyses"] == []


def test_group_over_sixteen_rejected_and_not_persisted(client):
    # 17 个完全相同坐标的亮斑共享同一对候选来源 => 同一个组含 17 个亮斑。
    payload = {"title": "组超限", "photos": [
        {"name": "首张", "dx": 0, "dy": 0,
         "spots": [{"x": 300, "y": 200} for _ in range(17)]}
    ]}
    resp = client.post("/api/analyses", json=payload)
    assert resp.status_code == 400
    body = resp.get_json()
    assert body.get("code") == "limit_exceeded"
    msg = body["error"]
    assert "第 1 组" in msg and "17" in msg and "16" in msg
    assert body["limit"]["oversized_groups"][0]["spot_count"] == 17
    assert client.get("/api/analyses").get_json()["analyses"] == []


def test_forty_eight_disjoint_spots_accepted_as_summary(client):
    payload = {"title": "48 个互斥亮斑", "photos": [
        {"name": "首张", "dx": 0, "dy": 0,
         "spots": [{"x": i, "y": 2000 + i} for i in range(48)]}
    ]}
    resp = client.post("/api/analyses", json=payload)
    assert resp.status_code == 201, resp.get_data(as_text=True)
    aid = resp.get_json()["id"]
    detail = client.get(f"/api/analyses/{aid}").get_json()
    res = detail["result"]
    assert res["n_spots"] == 48
    assert res["min_sources"] == 48
    assert res["n_explanations"] == 2 ** 48
    assert "covers" not in res  # 大分析只返回汇总
    assert len(res["groups"]) == 48
    d0 = next(s for s in res["pending_dead"] if (s["x"], s["y"]) == (0, 2000))
    assert d0["votes"] == 2 ** 47 and d0["total_covers"] == 2 ** 48


def test_non_integer_coordinate_rejected(client):
    payload = {"title": "坏坐标", "photos": [
        {"name": "首张", "dx": 0, "dy": 0,
         "spots": [{"x": "12.5", "y": 3}]}
    ]}
    resp = client.post("/api/analyses", json=payload)
    assert resp.status_code == 400
    assert "整数" in resp.get_json()["error"]


def test_empty_spots_rejected(client):
    payload = {"title": "无亮斑", "photos": [
        {"name": "首张", "dx": 0, "dy": 0, "spots": []}
    ]}
    resp = client.post("/api/analyses", json=payload)
    assert resp.status_code == 400


def test_marking_unknown_source_rejected(client):
    aid = client.post("/api/analyses", json=AMBIG_PAYLOAD).get_json()["id"]
    resp = mark(client, aid, "D", 999, 999, "required")
    assert resp.status_code == 400
    assert "候选来源" in resp.get_json()["error"]


def test_delete_analysis(client):
    aid = client.post("/api/analyses", json=AMBIG_PAYLOAD).get_json()["id"]
    resp = client.post(f"/analyses/{aid}/delete")
    assert resp.status_code == 303
    assert client.get(f"/analyses/{aid}").status_code == 404
