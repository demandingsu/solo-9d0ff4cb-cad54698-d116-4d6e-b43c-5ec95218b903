"""Flask 网页与 JSON API。

页面流程
--------
* ``GET  /``                 分析记录列表
* ``GET  /new``             新建分析表单（动态照片/亮斑行）
* ``POST /analyses``        创建分析（表单 / JSON）
* ``GET  /analyses/<id>``   甄别结果页（建议遮蔽 / 待查 / 来源与解释）
* ``POST /analyses/<id>/markings``
        对某个来源标记 required/excluded 并重算；冲突时 409 且不落库
* ``POST /analyses/<id>/markings/<mid>/delete``  撤销一条标记
* ``POST /analyses/<id>/markings/clear``         清除全部标记
* ``POST /analyses/<id>/delete``                 删除分析
* ``GET  /healthz``         容器健康检查

``/api/...`` 提供等价 JSON 接口，便于脚本与测试实测。
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from flask import (
    Flask, abort, flash, jsonify, redirect, render_template, request, url_for,
)

from .forms import (
    FormError,
    parse_compare_request,
    parse_create_request,
    parse_marking_request,
)
from .solver import (
    FULL_RESULT_MAX_SPOTS,
    GROUP_COVER_PAGE_CAP,
    MAX_GROUP_SPOTS,
    MAX_TOTAL_SPOTS,
    STATUS_LABELS,
    Conflict,
    Spot,
    build_comparison,
    solve,
)
from .storage import Storage

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB = PROJECT_ROOT / "data" / "astro.db"

DECISION_LABELS = {"required": "必用", "excluded": "排除"}
EVIDENCE_LABELS = {"dark": "暗场照", "starmap": "星图", "manual": "人工判断"}

LIMITS_INFO = {
    "max_total_spots": MAX_TOTAL_SPOTS,
    "max_group_spots": MAX_GROUP_SPOTS,
    "full_result_max_spots": FULL_RESULT_MAX_SPOTS,
    "group_cover_page_cap": GROUP_COVER_PAGE_CAP,
}


def create_app(db_path: Optional[str] = None) -> Flask:
    """应用工厂。``db_path`` 仅测试时显式传入；否则读 ``ASTRO_DB``。"""
    app = Flask(
        __name__,
        template_folder="templates",
        static_folder="static",
    )
    app.config["DB_PATH"] = db_path or os.environ.get("ASTRO_DB") or str(DEFAULT_DB)
    app.config["SECRET_KEY"] = os.environ.get("FLASK_SECRET_KEY", "astro-deadpixel-dev-key")
    app.json.ensure_ascii = False

    storage = Storage(app.config["DB_PATH"])
    storage.init_db()
    app.extensions["astro_storage"] = storage

    app.jinja_env.globals["DECISION_LABELS"] = DECISION_LABELS
    app.jinja_env.globals["EVIDENCE_LABELS"] = EVIDENCE_LABELS
    app.jinja_env.globals["STATUS_LABELS"] = STATUS_LABELS
    app.jinja_env.globals["LIMITS_INFO"] = LIMITS_INFO
    app.jinja_env.globals["GROUP_COVER_PAGE_CAP"] = GROUP_COVER_PAGE_CAP

    @app.template_filter("intcomma")
    def _intcomma(value: Any) -> str:
        """大整数千分位（解释总数/票数可能达到 2^48 量级）。"""
        try:
            return f"{int(value):,}"
        except (TypeError, ValueError):
            return str(value)

    _register_routes(app)
    return app


def storage_of(app: Flask) -> Storage:
    return app.extensions["astro_storage"]


# ---------------------------------------------------------------------------
# 视图辅助
# ---------------------------------------------------------------------------

def build_spots(data: Dict[str, Any]) -> list[Spot]:
    """把存储的照片/亮斑行转换为求解器输入，全局编号按照片顺序。"""
    spots: list[Spot] = []
    index = 0
    for photo in sorted(data["photos"], key=lambda p: (p["seq"], p["id"])):
        name = photo.get("name") or f"照片{photo['seq'] + 1}"
        for sp in sorted(photo["spots"], key=lambda s: (s["seq"], s["id"])):
            spots.append(
                Spot(
                    index=index,
                    photo_seq=photo["seq"],
                    photo_name=name,
                    dx=int(photo["dx"]),
                    dy=int(photo["dy"]),
                    x=int(sp["x"]),
                    y=int(sp["y"]),
                )
            )
            index += 1
    return spots


def markings_map(rows: list[Dict[str, Any]]) -> Dict[Tuple[str, int, int], str]:
    return {
        (m["source_kind"], int(m["source_x"]), int(m["source_y"])): m["decision"]
        for m in rows
    }


def wants_json() -> bool:
    if request.is_json:
        return True
    accept = request.headers.get("Accept", "")
    if "application/json" in accept and "text/html" not in accept:
        return True
    if request.form.get("format") == "json":
        return True
    return False


def form_error_payload(err: FormError) -> Dict[str, Any]:
    """把 FormError 转成 JSON 载荷；条数/分组违规附带结构化 details。"""
    payload: Dict[str, Any] = {"ok": False, "error": err.message}
    violation = getattr(err, "limit_violation", None)
    if violation:
        payload["code"] = "limit_exceeded"
        payload["limit"] = violation
    return payload


def load_or_404(storage: Storage, aid: int) -> Dict[str, Any]:
    data = storage.get_analysis(aid)
    if data is None:
        abort(404, description=f"分析 #{aid} 不存在")
    return data


def detail_context(data: Dict[str, Any]) -> Dict[str, Any]:
    """构建结果页公共上下文（使用数据库中已生效的标记重算）。"""
    spots = build_spots(data)
    marks = markings_map(data["markings"])
    result = solve(spots, marks)
    baseline = solve(spots, {})
    spot_labels = {sp.index: sp.label() for sp in spots}
    marking_by_key = {
        (m["source_kind"], int(m["source_x"]), int(m["source_y"])): m
        for m in data["markings"]
    }
    return {
        "a": data,
        "spots": spots,
        "spot_labels": spot_labels,
        "result": result,
        "baseline": baseline,
        "marks": marks,
        "marking_by_key": marking_by_key,
    }


def render_detail_page(
    data: Dict[str, Any],
    *,
    conflict: Optional[Conflict] = None,
    attempted: Optional[Dict[str, Any]] = None,
    status: int = 200,
    compare: Optional[Dict[str, Any]] = None,
) -> Tuple[str, int]:
    ctx = detail_context(data)
    ctx["conflict"] = conflict
    ctx["attempted"] = attempted
    ctx["compare"] = compare
    return render_template("detail.html", **ctx), status


def result_json(result: Any) -> Dict[str, Any]:
    """≤16 亮斑返回原有完整结果（含全部全局覆盖）；更大的分析只返回汇总
    （含分组计数，不物化跨组组合与全部覆盖）。"""
    full = result.n_spots <= FULL_RESULT_MAX_SPOTS
    return result.to_dict(include_covers=full, include_groups=not full)


def build_compare_payload(
    result: Any, spot_labels: Dict[int, str], kind: str, x: int, y: int
) -> Optional[Dict[str, Any]]:
    comparison = build_comparison(result, (kind, int(x), int(y)))
    if comparison is None:
        return None
    return comparison.to_dict(spot_labels=spot_labels)


def json_detail(data: Dict[str, Any]) -> Dict[str, Any]:
    ctx = detail_context(data)
    return {
        "id": data["id"],
        "title": data["title"],
        "created_at": data["created_at"],
        "limits": LIMITS_INFO,
        "photos": [
            {
                "seq": p["seq"],
                "name": p["name"],
                "dx": p["dx"],
                "dy": p["dy"],
                "spots": [{"x": s["x"], "y": s["y"]} for s in p["spots"]],
            }
            for p in data["photos"]
        ],
        "markings": data["markings"],
        "result": result_json(ctx["result"]),
        "baseline": result_json(ctx["baseline"]),
    }


def apply_marking(storage: Storage, aid: int, parsed: Dict[str, Any]):
    """执行一次标记事务：先在「现有标记 + 新标记」上重算，冲突则不落库。

    返回 ``(http_status, json_payload_or_None, html_response_or_None)``；
    由路由按请求类型选择响应形态。
    """
    data = load_or_404(storage, aid)
    spots = build_spots(data)
    candidate_keys = {sp.dkey for sp in spots} | {sp.skey for sp in spots}
    key = (parsed["source_kind"], parsed["source_x"], parsed["source_y"])
    if key not in candidate_keys:
        err = FormError(
            f"来源 {key[0]}@({key[1]},{key[2]}) 不是本分析亮斑对应的候选来源，"
            "不能标记。"
        )
        return 400, {"ok": False, "error": err.message}, None

    current_marks = markings_map(data["markings"])
    effective = dict(current_marks)
    effective[key] = parsed["decision"]

    proposed = solve(spots, effective)
    current = solve(spots, current_marks)

    if not proposed.feasible:
        assert proposed.conflict is not None
        payload = {
            "ok": False,
            "error": "conflict",
            "message": proposed.conflict.message,
            "conflict": proposed.conflict.to_dict(),
            "attempted": parsed,
            "current_result": result_json(current),
        }
        html = None
        if not wants_json():
            html, status = render_detail_page(
                data, conflict=proposed.conflict, attempted=parsed, status=409
            )
            return 409, payload, (html, status)
        return 409, payload, None

    storage.upsert_marking(
        aid,
        parsed["source_kind"],
        parsed["source_x"],
        parsed["source_y"],
        parsed["decision"],
        parsed["evidence"],
        parsed.get("note", ""),
    )
    data = storage.get_analysis(aid)  # 刷新
    payload = {
        "ok": True,
        "id": aid,
        "result": result_json(detail_context(data)["result"]),
    }
    if wants_json():
        return 200, payload, None
    return 303, payload, ("redirect", url_for("detail", aid=aid))


# ---------------------------------------------------------------------------
# 路由注册
# ---------------------------------------------------------------------------

def _register_routes(app: Flask) -> None:
    storage = storage_of(app)

    @app.errorhandler(404)
    def not_found(_err):
        if wants_json():
            return jsonify({"ok": False, "error": "not_found"}), 404
        return render_template("404.html"), 404

    @app.errorhandler(FormError)
    def form_error(err: FormError):
        if wants_json():
            return jsonify(form_error_payload(err)), 400
        return render_template("new.html", error=err.message, form_values={}), 400

    @app.get("/healthz")
    def healthz():
        return jsonify({"status": "ok"})

    # ---------------- 页面 ----------------

    @app.get("/")
    def index():
        analyses = storage.list_analyses()
        rows = []
        for row in analyses:
            data = storage.get_analysis(row["id"])
            ctx = detail_context(data)
            rows.append({
                **row,
                "recommended_count": len(ctx["result"].dead_recommended()),
                "pending_count": len(ctx["result"].dead_pending()),
                "min_sources": ctx["result"].min_sources,
                "n_explanations": ctx["result"].n_explanations,
            })
        return render_template("index.html", analyses=rows)

    @app.get("/new")
    def new_page():
        return render_template("new.html", error=None, form_values={})

    @app.post("/analyses")
    def create_analysis():
        try:
            title, photos = parse_create_request(request)
        except FormError as err:
            if wants_json():
                return jsonify(form_error_payload(err)), 400
            return render_template("new.html", error=err.message, form_values={}), 400
        aid = storage.create_analysis(title, photos)
        if wants_json():
            return jsonify({"ok": True, "id": aid,
                            "url": url_for("detail", aid=aid)}), 201
        return redirect(url_for("detail", aid=aid), code=303)

    @app.get("/analyses/<int:aid>")
    def detail(aid: int):
        data = load_or_404(storage, aid)
        compare_payload = None
        # 无 JS 时对照按钮是带查询参数的普通链接；JS 拦截后走 /api 对照接口。
        if request.args.get("kind") is not None:
            try:
                kind, cx, cy = parse_compare_request(request.args)
                ctx = detail_context(data)
                compare_payload = build_compare_payload(
                    ctx["result"], ctx["spot_labels"], kind, cx, cy
                )
                if compare_payload is None:
                    abort(400, description=f"来源 {kind}@({cx},{cy}) 不是本分析的候选来源")
                if compare_payload.get("pending") is False:
                    # 深链打开时该点已不是待查（例如标记后收藏的旧链接）：
                    # 不渲染空对照，改为提示新判定（与前端自动收起语义一致）。
                    flash(
                        f"{compare_payload['point']['label']} 当前判定为「"
                        f"{compare_payload.get('status_label', compare_payload.get('status'))}」"
                        f"（{compare_payload.get('votes')}/"
                        f"{compare_payload.get('total_covers')}），已不再是待查坏点，未展开对照。",
                        "ok",
                    )
                    compare_payload = None
            except FormError as err:
                flash(err.message, "error")
        html, status = render_detail_page(data, compare=compare_payload)
        return html, status

    @app.post("/analyses/<int:aid>/markings")
    def add_marking(aid: int):
        try:
            parsed = parse_marking_request(request)
        except FormError as err:
            if wants_json():
                return jsonify({"ok": False, "error": err.message}), 400
            data = load_or_404(storage, aid)
            return render_template(
                "detail.html", **detail_context(data),
                form_error=err.message, conflict=None, attempted=None,
            ), 400

        status, payload, html_response = apply_marking(storage, aid, parsed)
        if html_response is not None:
            if html_response[0] == "redirect":
                flash("标记已生效，已按新约束重新计算。", "ok")
                return redirect(html_response[1], code=status)
            return html_response
        return jsonify(payload), status

    @app.post("/analyses/<int:aid>/markings/<int:mid>/delete")
    def delete_marking(aid: int, mid: int):
        load_or_404(storage, aid)
        storage.delete_marking(aid, mid)
        flash("已撤销该标记，清单已按剩余标记重算。", "ok")
        return redirect(url_for("detail", aid=aid), code=303)

    @app.post("/analyses/<int:aid>/markings/clear")
    def clear_markings(aid: int):
        load_or_404(storage, aid)
        storage.clear_markings(aid)
        flash("已清除全部标记，恢复为无约束的最简解释清单。", "ok")
        return redirect(url_for("detail", aid=aid), code=303)

    @app.post("/analyses/<int:aid>/delete")
    def delete_analysis(aid: int):
        storage.delete_analysis(aid)
        flash("分析记录已删除。", "ok")
        return redirect(url_for("index"), code=303)

    # ---------------- JSON API ----------------

    @app.get("/api/analyses")
    def api_list():
        return jsonify({"ok": True, "analyses": storage.list_analyses()})

    @app.post("/api/analyses")
    def api_create():
        try:
            title, photos = parse_create_request(request)
        except FormError as err:
            return jsonify(form_error_payload(err)), 400
        aid = storage.create_analysis(title, photos)
        return jsonify({"ok": True, "id": aid}), 201

    @app.get("/api/analyses/<int:aid>")
    def api_detail(aid: int):
        data = load_or_404(storage, aid)
        return jsonify({"ok": True, **json_detail(data)})

    @app.route("/api/analyses/<int:aid>/compare", methods=["GET", "POST"])
    def api_compare(aid: int):
        """待查坏点的两套完整最简解释对照（因子化选取，不展开跨组组合）。

        参数：``kind=D|S``、``x``、``y``（GET 查询串；POST 也接受 JSON/表单），
        或兼容形式 ``source=D@(x,y)``。当该点在当前标记下已不再待查时，
        返回 ``pending: false`` 与最新判定，前端据此收起对照。
        """
        data = load_or_404(storage, aid)
        if request.method == "POST":
            if request.is_json:
                raw = request.get_json(silent=True) or {}
                compare_args = {k: raw.get(k) for k in
                                ("kind", "x", "y", "source", "key")
                                if isinstance(raw, dict) and raw.get(k) is not None}
            else:
                compare_args = request.form
        else:
            compare_args = request.args
        try:
            kind, cx, cy = parse_compare_request(compare_args)
        except FormError as err:
            return jsonify({"ok": False, "error": err.message}), 400

        ctx = detail_context(data)
        result = ctx["result"]
        if not result.feasible:
            return jsonify({
                "ok": False,
                "error": "conflict",
                "message": result.conflict.message if result.conflict else "当前标记下无解",
                "conflict": result.conflict.to_dict() if result.conflict else None,
            }), 409

        payload = build_compare_payload(result, ctx["spot_labels"], kind, cx, cy)
        if payload is None:
            return jsonify({
                "ok": False,
                "error": f"来源 {kind}@({cx},{cy}) 不是本分析亮斑对应的候选来源，无法对照。",
            }), 400
        return jsonify(payload)

    @app.post("/api/analyses/<int:aid>/markings")
    def api_add_marking(aid: int):
        try:
            parsed = parse_marking_request(request)
        except FormError as err:
            return jsonify({"ok": False, "error": err.message}), 400
        status, payload, _ = apply_marking(storage, aid, parsed)
        return jsonify(payload), status

    @app.delete("/api/analyses/<int:aid>/markings/<int:mid>")
    def api_delete_marking(aid: int, mid: int):
        load_or_404(storage, aid)
        ok = storage.delete_marking(aid, mid)
        if not ok:
            return jsonify({"ok": False, "error": "标记不存在"}), 404
        return jsonify({"ok": True})


# 供 `python app.py` 与 `flask --app astro.web` 使用的模块级应用。
app = create_app()
