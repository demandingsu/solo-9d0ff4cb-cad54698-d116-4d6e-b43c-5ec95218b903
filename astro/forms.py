"""创建分析 / 提交标记的输入解析与校验。

支持三种提交形态，方便网页表单、curl 与自动化测试：

1. ``application/json`` 请求体：
   ``{"title": "...", "photos": [{"name", "dx", "dy", "spots": [{"x","y"}]}]}``
2. 网页 JS 序列化后放在表单隐藏字段 ``data`` 中的同结构 JSON；
3. 原生扁平表单字段（无 JS 也能提交初始行）：
   ``photo_<p>_name|dx|dy`` 与 ``spot_<p>_<s>_x|y``。

标记提交支持 JSON 或表单字段 ``source_kind/source_x/source_y/decision/evidence``，
并接受 ``dead/star``、``必用/排除``、``暗场/星图/人工`` 等中文/别名取值。
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Tuple

from .solver import check_limits, spots_from_photo_records

MAX_TITLE_LEN = 100
MAX_NAME_LEN = 100
MAX_PHOTOS = 32

_DECISION_ALIASES = {
    "required": "required",
    "必用": "required",
    "确认": "required",
    "定为必用": "required",
    "exclude": "excluded",
    "excluded": "excluded",
    "排除": "excluded",
    "屏蔽?": "excluded",
}

_KIND_ALIASES = {
    "D": "D",
    "d": "D",
    "dead": "D",
    "deadpixel": "D",
    "坏点": "D",
    "S": "S",
    "s": "S",
    "star": "S",
    "星点": "S",
}

_EVIDENCE_ALIASES = {
    "dark": "dark",
    "darkframe": "dark",
    "暗场": "dark",
    "暗场照": "dark",
    "starmap": "starmap",
    "star_map": "starmap",
    "星图": "starmap",
    "manual": "manual",
    "手动": "manual",
    "人工": "manual",
    "人工判断": "manual",
    "": "manual",
}


class FormError(ValueError):
    """用户输入不合法；Web 层据此返回 400 并回显错误。"""

    def __init__(self, message: str, values: Optional[dict] = None):
        super().__init__(message)
        self.message = message
        self.values = values or {}


def strict_int(value: Any, field: str) -> int:
    """严格整数解析：拒绝浮点字符串、布尔值、空串。"""
    if isinstance(value, bool):
        raise FormError(f"字段「{field}」必须是整数，不能是布尔值。")
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        text = value.strip()
        if text == "":
            raise FormError(f"字段「{field}」不能为空，请填写整数。")
        # 只接受可选正负号 + 数字，避免 "1.0" / " 3 " 之外的宽松转换。
        if not re.fullmatch(r"[+-]?\d+", text):
            raise FormError(f"字段「{field}」必须是整数，收到 {value!r}。")
        return int(text)
    raise FormError(f"字段「{field}」必须是整数，收到 {type(value).__name__}。")


def _clean_text(value: Any, field: str, max_len: int) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    if len(text) > max_len:
        raise FormError(f"字段「{field}」长度不能超过 {max_len} 个字符。")
    return text


def _normalise_spot(raw: Any, where: str) -> Dict[str, int]:
    if not isinstance(raw, dict):
        raise FormError(f"{where} 的亮斑必须是包含 x、y 的对象。")
    return {
        "x": strict_int(raw.get("x"), f"{where} 的 x 坐标"),
        "y": strict_int(raw.get("y"), f"{where} 的 y 坐标"),
    }


def validate_analysis_limits(photos: List[Dict[str, Any]]) -> None:
    """新规则：总数 ≤48；沿共同候选来源连成的每组 ≤16。

    违规时抛出带具体个数 / 待拆组描述的 :class:`FormError`；
    解析阶段（写库之前）调用，保证整份分析不入库。
    """
    spots = spots_from_photo_records(photos)
    violation = check_limits(spots)
    if violation is not None:
        err = FormError(violation.message)
        err.limit_violation = violation.to_dict()  # type: ignore[attr-defined]
        raise err


def _validate_photos(photos: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    if not isinstance(photos, list) or not photos:
        raise FormError("至少需要 1 张照片。")
    if len(photos) > MAX_PHOTOS:
        raise FormError(f"照片数量最多 {MAX_PHOTOS} 张。")

    cleaned: List[Dict[str, Any]] = []
    for p_idx, raw_photo in enumerate(photos):
        if not isinstance(raw_photo, dict):
            raise FormError(f"第 {p_idx + 1} 张照片的数据格式不正确。")
        name = _clean_text(
            raw_photo.get("name", ""), f"第 {p_idx + 1} 张照片名称", MAX_NAME_LEN
        )
        dx = strict_int(raw_photo.get("dx", 0), f"照片{p_idx + 1} 的平移 dx")
        dy = strict_int(raw_photo.get("dy", 0), f"照片{p_idx + 1} 的平移 dy")
        if p_idx == 0 and (dx != 0 or dy != 0):
            # 首张是相对基准，平移恒为 (0,0)；静默归一为 0。
            dx = dy = 0

        raw_spots = raw_photo.get("spots", [])
        if not isinstance(raw_spots, list):
            raise FormError(f"第 {p_idx + 1} 张照片的亮斑列表格式不正确。")
        spots = [
            _normalise_spot(sp, f"照片{p_idx + 1} 亮斑{s_idx + 1}")
            for s_idx, sp in enumerate(raw_spots)
        ]
        if not spots:
            raise FormError(
                f"第 {p_idx + 1} 张照片（{name or f'照片{p_idx + 1}'}）"
                "至少需要录入 1 个亮斑坐标。"
            )
        cleaned.append({"name": name, "dx": dx, "dy": dy, "spots": spots})

    # 总数与分组上限在全部照片解析完后统一校验（错误信息需给出个数/组号）。
    validate_analysis_limits(cleaned)
    return cleaned


def parse_payload(body: Any) -> Tuple[str, List[Dict[str, Any]]]:
    """解析 JSON / dict 形态的创建载荷。"""
    if not isinstance(body, dict):
        raise FormError("请求体必须是 JSON 对象。")
    title = _clean_text(body.get("title", ""), "分析标题", MAX_TITLE_LEN)
    if not title:
        title = "未命名亮斑分析"
    photos = _validate_photos(body.get("photos"))
    return title, photos


def parse_flat_form(form: Any) -> Tuple[str, List[Dict[str, Any]]]:
    """解析扁平字段表单（Werkzeug MultiDict 或普通 mapping）。"""
    def get(key: str) -> Any:
        return form.get(key) if hasattr(form, "get") else form[key]

    title = _clean_text(get("title") or "", "分析标题", MAX_TITLE_LEN) or "未命名亮斑分析"

    photo_meta: Dict[int, Dict[str, str]] = {}
    spot_cells: Dict[Tuple[int, int], Dict[str, str]] = {}

    keys = list(form.keys()) if hasattr(form, "keys") else list(form)
    photo_re = re.compile(r"^photo_(\d+)_(name|dx|dy)$")
    spot_re = re.compile(r"^spot_(\d+)_(\d+)_([xy])$")

    for key in keys:
        m = photo_re.match(key)
        if m:
            p = int(m.group(1))
            field = m.group(2)
            photo_meta.setdefault(p, {})[field] = str(get(key) if get(key) is not None else "")
            continue
        m = spot_re.match(key)
        if m:
            p, s, axis = int(m.group(1)), int(m.group(2)), m.group(3)
            value = get(key)
            spot_cells.setdefault((p, s), {})[axis] = "" if value is None else str(value)

    if not photo_meta:
        raise FormError("表单中没有照片数据。")

    photos: List[Dict[str, Any]] = []
    for p in sorted(photo_meta):
        meta = photo_meta[p]
        name = _clean_text(meta.get("name", ""), f"第 {p + 1} 张照片名称", MAX_NAME_LEN)
        dx = strict_int(meta.get("dx", ""), f"照片{p + 1} 的平移 dx")
        dy = strict_int(meta.get("dy", ""), f"照片{p + 1} 的平移 dy")
        if p == 0:
            dx = dy = 0

        p_spots = []
        for (pp, s), cell in sorted(spot_cells.items()):
            if pp != p:
                continue
            x_text = (cell.get("x") or "").strip()
            y_text = (cell.get("y") or "").strip()
            if x_text == "" and y_text == "":
                continue  # 空白行视为未填写
            if x_text == "" or y_text == "":
                raise FormError(
                    f"照片{p + 1} 第 {s + 1} 个亮斑的 x、y 坐标必须同时填写。"
                )
            p_spots.append({"x": strict_int(x_text, f"照片{p + 1} 亮斑{s + 1} 的 x"),
                            "y": strict_int(y_text, f"照片{p + 1} 亮斑{s + 1} 的 y")})
        if not p_spots:
            raise FormError(f"第 {p + 1} 张照片（{name or f'照片{p + 1}'}）至少需要 1 个亮斑坐标。")
        photos.append({"name": name, "dx": dx, "dy": dy, "spots": p_spots})

    validate_analysis_limits(photos)
    return title, photos


def parse_create_request(request: Any) -> Tuple[str, List[Dict[str, Any]]]:
    """从 Flask request 解析创建请求，自动识别 JSON / data-JSON / 扁平表单。"""
    if request.is_json:
        try:
            body = request.get_json(force=False, silent=False)
        except Exception as exc:  # noqa: BLE001
            raise FormError("JSON 请求体解析失败。") from exc
        return parse_payload(body)

    data_field = request.form.get("data")
    if data_field:
        try:
            body = json.loads(data_field)
        except json.JSONDecodeError as exc:
            raise FormError(f"隐藏字段 data 中的 JSON 无效：{exc}") from exc
        return parse_payload(body)

    if request.form:
        return parse_flat_form(request.form)

    raise FormError("未收到任何照片与亮斑数据。")


def parse_marking_request(request: Any) -> Dict[str, Any]:
    """解析标记请求，返回归一化 dict。"""
    if request.is_json:
        raw = request.get_json(silent=True) or {}
        if not isinstance(raw, dict):
            raise FormError("标记请求必须是 JSON 对象。")
    else:
        raw = {k: request.form.get(k) for k in (
            "source_kind", "source_x", "source_y", "decision", "evidence", "note"
        )}

    kind_raw = str(raw.get("source_kind", "")).strip()
    kind = _KIND_ALIASES.get(kind_raw.lower() if kind_raw.isascii() else kind_raw)
    if kind is None:
        raise FormError(f"来源类型非法：{kind_raw!r}（应为 D/坏点 或 S/星点）。")

    x = strict_int(raw.get("source_x"), "来源 x 坐标")
    y = strict_int(raw.get("source_y"), "来源 y 坐标")

    decision_raw = str(raw.get("decision", "")).strip()
    decision = _DECISION_ALIASES.get(
        decision_raw.lower() if decision_raw.isascii() else decision_raw
    )
    if decision is None:
        raise FormError(f"标记决定非法：{decision_raw!r}（应为 required/必用 或 excluded/排除）。")

    evidence_raw = str(raw.get("evidence", "manual")).strip()
    evidence = _EVIDENCE_ALIASES.get(
        evidence_raw.lower() if evidence_raw.isascii() else evidence_raw
    )
    if evidence is None:
        evidence = "manual"

    note = _clean_text(raw.get("note", ""), "备注", 200)
    return {
        "source_kind": kind,
        "source_x": x,
        "source_y": y,
        "decision": decision,
        "evidence": evidence,
        "note": note,
    }


def parse_compare_request(args: Any) -> Tuple[str, int, int]:
    """解析对照接口的来源参数。

    主形式：``kind=D&x=500&y=500``（kind 也接受 D/坏点 等别名）。
    兼容形式：``source=D@(500,500)`` / ``source=D:500:500`` / ``key=D,500,500``。
    """
    kind_raw = str(args.get("kind", "") or "").strip()
    x_raw = args.get("x")
    y_raw = args.get("y")

    if not kind_raw:
        source_raw = str(args.get("source") or args.get("key") or "").strip()
        if source_raw:
            text = source_raw.replace("（", "(").replace("）", ")")
            import re as _re
            m = _re.fullmatch(r"\s*([DdSs]|坏点|星点)?\s*[@:,\s]*\(?\s*([+-]?\d+)\s*[,，\s]\s*([+-]?\d+)\s*\)?\s*", text)
            if m:
                kind_raw = m.group(1) or "D"
                x_raw, y_raw = m.group(2), m.group(3)
            else:
                raise FormError(f"对照来源参数无法解析：{source_raw!r}（应为 D@(x,y) 形式）。")

    kind = _KIND_ALIASES.get(kind_raw.lower() if kind_raw.isascii() else kind_raw)
    if kind is None:
        raise FormError(f"对照来源类型非法：{kind_raw!r}（应为 D/坏点 或 S/星点）。")
    x = strict_int(x_raw if x_raw is not None else "", "对照来源 x 坐标")
    y = strict_int(y_raw if y_raw is not None else "", "对照来源 y 坐标")
    return kind, x, y
