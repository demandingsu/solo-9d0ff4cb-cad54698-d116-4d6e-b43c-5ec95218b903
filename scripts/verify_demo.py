#!/usr/bin/env python3
"""对正在运行的 Flask 服务做端到端实测（仅用标准库）。

用法: python3 scripts/verify_demo.py [BASE_URL]

两条必测链路：
  A. 丰富样例：待查坏点 D@(500,500) 经暗场照定为必用后，重算变为「建议遮蔽」；
  B. 最小样例：先排除坏点 D@(200,200)，再试图排除其星点端点 S@(200,200)，
     服务必须返回 409 冲突、拒绝写入，并保留退回前清单。
另核对首页/新建页/结果页 HTML 可渲染。
"""

import json
import sys
import time
import urllib.error
import urllib.request
from urllib.parse import urlencode

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"

RICH = {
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
AMBIG = {
    "title": "冲突退回样例：单张单斑 (200,200)",
    "photos": [
        {"name": "首张", "dx": 0, "dy": 0,
         "spots": [{"x": 200, "y": 200}]},
    ],
}

CHECKS = []


def check(name, condition, detail=""):
    CHECKS.append((name, bool(condition), detail))
    mark = "PASS" if condition else "FAIL"
    print(f"[{mark}] {name}" + (f" — {detail}" if detail else ""))


def request(method, path, payload=None, form=None, accept_json=True):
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
        with urllib.request.urlopen(req, timeout=10) as resp:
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
                print(f"服务已就绪: {BASE}/healthz -> {body}")
                return True
        except Exception:
            pass
        time.sleep(0.5)
    return False


def coords(sources):
    return sorted((s["x"], s["y"]) for s in sources)


def main():
    print(f"=== 亮斑甄别台端到端实测 @ {BASE} ===")
    if not wait_health():
        print("服务未就绪，终止。")
        return 2

    # 页面冒烟
    s, home = request("GET", "/", accept_json=False)
    check("首页 HTML 200 且含记录列表标题", s == 200 and "亮斑来源甄别记录" in home,
          f"status={s}")
    s, new = request("GET", "/new", accept_json=False)
    check("新建页 HTML 200 且含示例按钮与 16 上限说明",
          s == 200 and "填入示例数据" in new and "16" in new, f"status={s}")

    # ---------- 链路 A：待查 -> 建议遮蔽 ----------
    print("\n--- 链路 A：待查点 D@(500,500) 经暗场照定为必用 ---")
    s, body = request("POST", "/api/analyses", payload=RICH)
    check("创建丰富样例返回 201", s == 201 and body.get("ok"), f"status={s}")
    aid_a = body["id"]

    s, detail = request("GET", f"/api/analyses/{aid_a}")
    res = detail["result"]
    print(f"  初始：最少来源={res['min_sources']}，最简解释={res['n_explanations']} 套")
    print(f"  初始建议遮蔽坏点={coords(res['recommended_dead'])}")
    pending_votes = [
        f"D@({x['x']},{x['y']}) {x['votes']}/{x['total_covers']}"
        for x in res["pending_dead"]
    ]
    print(f"  初始待查坏点={coords(res['pending_dead'])}（投票：{pending_votes}）")
    check("初始最少来源=3", res["min_sources"] == 3)
    check("初始最简解释=2 套", res["n_explanations"] == 2)
    check("初始建议遮蔽仅 D@(120,80)", coords(res["recommended_dead"]) == [(120, 80)])
    check("初始待查为 D@(500,500) 且 1/2 票",
          coords(res["pending_dead"]) == [(500, 500)]
          and res["pending_dead"][0]["votes"] == 1
          and res["pending_dead"][0]["total_covers"] == 2)

    s, body = request("POST", f"/api/analyses/{aid_a}/markings", payload={
        "source_kind": "D", "source_x": 500, "source_y": 500,
        "decision": "required", "evidence": "dark",
    })
    check("暗场确认 D@(500,500) 必用返回 200", s == 200 and body.get("ok"), f"status={s}")

    s, detail = request("GET", f"/api/analyses/{aid_a}")
    res = detail["result"]
    print(f"  重算：最简解释={res['n_explanations']} 套；"
          f"建议遮蔽={coords(res['recommended_dead'])}；待查={coords(res['pending_dead'])}")
    check("重算后最简解释收敛为 1 套", res["n_explanations"] == 1)
    check("D@(500,500) 已转入建议遮蔽",
          (500, 500) in coords(res["recommended_dead"])
          and res["pending_dead"] == [])
    check("原有 D@(120,80) 仍为建议遮蔽", (120, 80) in coords(res["recommended_dead"]))
    check("标记已持久化（dark/required）",
          len(detail["markings"]) == 1
          and detail["markings"][0]["decision"] == "required"
          and detail["markings"][0]["evidence"] == "dark")

    s, page = request("GET", f"/analyses/{aid_a}", accept_json=False)
    check("结果页 HTML 含「建议遮蔽」与暗场必用徽标",
          s == 200 and "建议遮蔽" in page and "已凭「暗场照」定为<strong>必用</strong>" in page,
          f"status={s}")

    # ---------- 链路 B：冲突退回 ----------
    print("\n--- 链路 B：双重排除导致亮斑失去全部解释 -> 退回标记 ---")
    s, body = request("POST", "/api/analyses", payload=AMBIG)
    check("创建最小歧义样例返回 201", s == 201 and body.get("ok"), f"status={s}")
    aid_b = body["id"]

    s, body = request("POST", f"/api/analyses/{aid_b}/markings", payload={
        "source_kind": "D", "source_x": 200, "source_y": 200,
        "decision": "excluded", "evidence": "dark",
    })
    check("第一步排除坏点 D@(200,200) 成功", s == 200 and body.get("ok"), f"status={s}")
    s, detail = request("GET", f"/api/analyses/{aid_b}")
    only_cover = detail["result"]["covers"][0]
    check("排除坏点后唯一解释为星点 S@(200,200)",
          detail["result"]["n_explanations"] == 1 and only_cover[0]["kind"] == "S",
          f"cover={only_cover}")

    s, body = request("POST", f"/api/analyses/{aid_b}/markings", payload={
        "source_kind": "S", "source_x": 200, "source_y": 200,
        "decision": "excluded", "evidence": "starmap",
    })
    print(f"  冲突请求响应 status={s}")
    print(f"  冲突说明: {body.get('message') if isinstance(body, dict) else body}")
    check("第二步排除星点返回 409", s == 409 and isinstance(body, dict)
          and body.get("error") == "conflict")
    check("冲突定位到亮斑 #1 且提示失去全部解释",
          isinstance(body, dict) and body["conflict"]["spot_index"] == 0
          and "失去全部解释" in body["conflict"]["message"])

    s, detail = request("GET", f"/api/analyses/{aid_b}")
    marks = detail["markings"]
    check("被退回的 S 排除未入库（仍只有 D 排除一条标记）",
          len(marks) == 1 and marks[0]["source_kind"] == "D"
          and marks[0]["decision"] == "excluded",
          f"markings={[(m['source_kind'], m['decision']) for m in marks]}")
    check("原清单保留：唯一解释仍是 S@(200,200)",
          detail["result"]["feasible"] is True
          and detail["result"]["covers"][0][0]["kind"] == "S")

    # 无 JS 表单路径的 409 整页
    s, html = request("POST", f"/analyses/{aid_b}/markings", form={
        "source_kind": "S", "source_x": "200", "source_y": "200",
        "decision": "excluded", "evidence": "starmap",
    }, accept_json=False)
    check("HTML 表单冲突返回 409 且页面提示退回/未写入",
          s == 409 and "标记已退回，原清单保留" in html and "没有写入数据库" in html,
          f"status={s}")

    s, detail = request("GET", f"/api/analyses/{aid_b}")
    check("HTML 冲突后数据库仍未新增标记", len(detail["markings"]) == 1)

    # 撤销保留的 D 排除，应恢复原始待查清单
    mid = detail["markings"][0]["id"]
    s, _ = request("DELETE", f"/api/analyses/{aid_b}/markings/{mid}")
    check("撤销 D 排除标记返回 200", s == 200, f"status={s}")
    s, detail = request("GET", f"/api/analyses/{aid_b}")
    check("撤销后恢复原始 2 套解释与 D@(200,200) 待查",
          detail["markings"] == [] and detail["result"]["n_explanations"] == 2
          and coords(detail["result"]["pending_dead"]) == [(200, 200)])

    print("\n=== 实测汇总 ===")
    passed = sum(1 for _, ok, _ in CHECKS if ok)
    for name, ok, detail_txt in CHECKS:
        if not ok:
            print(f"  未通过: {name} {detail_txt}")
    print(f"{passed}/{len(CHECKS)} 项断言通过")
    return 0 if passed == len(CHECKS) else 1


if __name__ == "__main__":
    sys.exit(main())
