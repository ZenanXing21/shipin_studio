"""Structured storyboard content, independent of the selected visual style."""

import math
import re

import storyboard_visuals
import visual_outline
import scene_routing


KINDS = {"concept": "概念讲解", "process": "流程", "data": "数据对比",
         "software": "软件操作", "character": "角色场景"}
UNITS = ("%", "小时", "分钟", "万元", "秒", "天", "人", "件", "次", "元", "基点")
MEASURE = re.compile(r"(?<![\d.±+-])(\d{1,9}(?:\.\d{1,5})?)\s*(" + "|".join(UNITS) + ")")
APPROXIMATE = re.compile(r"大约|约为|约\s*\d|至少|至多|不到|超过|低于|多于|[~～]|左右")
PROCESS_LAYOUTS = {"flow", "hierarchy", "cause", "cycle", "timeline", "containment", "transfer", "relations"}


def text(value, limit=70):
    return value.strip()[:limit] if isinstance(value, str) else ""


def metric_label(item, unit):
    value = f"{item['value']:.5f}".rstrip("0").rstrip(".")
    return value + (unit if unit == "%" else " " + unit)


def normalize(raw, spoken=None):
    if not isinstance(raw, dict) or not isinstance(raw.get("kind"), str) or raw["kind"] not in KINDS:
        return None
    kind = raw["kind"]
    unit = text(raw.get("unit"), 8)
    items = []
    for row in (raw.get("items") if isinstance(raw.get("items"), list) else [])[:storyboard_visuals.MAX_POINTS]:
        if not isinstance(row, dict) or not (label := text(row.get("label"))):
            return None
        item = {"label": label, "trigger": text(row.get("trigger")) or label}
        if kind == "data":
            value = row.get("value")
            if type(value) not in (float, int) or not 0 <= value <= 999_999_999 or not math.isfinite(value):
                return None
            item["value"] = round(value, 5)
        items.append(item)
    if kind != "data":
        return {"kind": kind, "items": items}
    if unit not in UNITS or len(items) < 2 or not any(item["value"] for item in items):
        return None
    if unit == "%" and any(item["value"] > 100 for item in items):
        return None
    if spoken is not None:
        spoken = storyboard_visuals.normalized_numbers(spoken)
        if APPROXIMATE.search(spoken):
            return None
        measured = ((float(value), label) for value, label in MEASURE.findall(spoken))
        for item in items:
            if not any(measurement == (item["value"], unit) for measurement in measured):
                return None
    return {"kind": kind, "unit": unit, "items": items}


def from_points(points, spoken, triggers=()):
    items = []
    units = set()
    for i, point in enumerate(points):
        display = storyboard_visuals.normalized_numbers(point)
        match = MEASURE.search(display)
        if not match or APPROXIMATE.search(display):
            return None
        label = (display[:match.start()] + display[match.end():]).strip(" ：:﹣—()（）")
        if re.search(r"[\d±+-]", label):
            return None
        label = label or match[0]
        items.append({"label": label, "value": float(match[1]),
                      "trigger": (triggers[i] if i < len(triggers) else "") or point})
        units.add(match[2])
    if len(units) != 1:
        return None
    return normalize({"kind": "data", "unit": units.pop(), "items": items}, spoken)


def for_shot(row):
    if data := row.get("directed", {}).get("data"):
        if valid := normalize(data):
            return valid
    raw = row.get("shot_spec")
    requested = raw.get("kind") if isinstance(raw, dict) else None
    if row.get("layout") == "software" and requested != "software":
        raw = {**(raw or {}), "kind": "software"} if isinstance(raw, dict) else {"kind": "software"}
        requested = "software"
    spoken = row.get("spoken", "")
    if spec := normalize(raw, spoken):
        if spec["items"] or spec["kind"] == "data":
            return spec
    points = row.get("points", [])[:storyboard_visuals.MAX_POINTS]
    triggers = row.get("point_triggers", [])[:storyboard_visuals.MAX_POINTS]
    if requested == "data" or not requested and row.get("layout") in ("compare", "list"):
        if spec := from_points(points, spoken, triggers):
            return spec
    items = [{"label": point, "trigger": triggers[i] if i < len(triggers) else ""}
             for i, point in enumerate(points) if point]
    kind = requested if isinstance(requested, str) and requested in KINDS and requested != "data" else None
    kind = kind or ("character" if row.get("role") else "process" if row.get("layout") in PROCESS_LAYOUTS else "concept")
    return normalize({"kind": kind, "items": items})


def scale(spec):
    return 100 if spec["unit"] == "%" else max(item["value"] for item in spec["items"])


def source_fields(row):
    result = {key: text(row.get(key), limit) for key, limit in (
        ("title", 100), ("screen", 1500), ("layout", 20), ("role", 100),
        ("root", 40), ("trigger", 100), ("spoken", 4000))}
    for key in ("points", "point_triggers"):
        result[key] = [text(value) for value in row[key][:storyboard_visuals.MAX_POINTS]] if isinstance(row.get(key), list) else []
    if "keywords" in row or "relations" in row:
        result["keywords"] = storyboard_visuals.terms(row.get("keywords"))
        links = row.get("relations")
        result["relations"] = ([link for value in links[:storyboard_visuals.MAX_RELATIONS]
                                if (link := storyboard_visuals.link_fields(value))] if isinstance(links, list) else [])
    style = row.get("mg_style")
    if isinstance(style, str) and re.fullmatch(r"mg-[a-z0-9-]{1,35}", style):
        result["mg_style"] = style
    if spec := normalize(row.get("shot_spec"), result["spoken"]):
        result["shot_spec"] = spec
    if metaphor := visual_outline.metaphor(row.get("metaphor"), result["spoken"]):
        result["metaphor"] = metaphor
    if scene_routing.is_software(row):
        if box := scene_routing.highlight_box(row.get("highlight_box")):
            result["highlight_box"] = box
    return result
