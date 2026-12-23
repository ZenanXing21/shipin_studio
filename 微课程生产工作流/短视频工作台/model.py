"""Validated scene and library data for the short-video workbench."""
from contextlib import contextmanager
from contextvars import ContextVar
import hashlib
import json
import math
import re
import code_styles
import shutil
import subprocess
import uuid
import zipfile
from pathlib import Path
from xml.etree import ElementTree

import mg_specs

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
WORKFLOW = HERE.parent
DATA = ROOT / "短视频工作台项目"
ACCOUNT_DATA = ContextVar("studio_account_data", default=None)
KIT = ROOT / ".agents/skills/ppt-microcourse/assets/portable-kit"
FONT = KIT / "examples/smoke/fonts/NotoSansSC.ttf"
LIBRARY = ROOT / "资产库"
REFERENCE = WORKFLOW / "设计规范/浅色默认设计规范_v1.md"
IMAGE = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".svg": "image/svg+xml"}
AUDIO = {".mp3": "audio/mpeg", ".wav": "audio/wav", ".m4a": "audio/mp4", ".aac": "audio/aac", ".ogg": "audio/ogg"}
VIDEO = {".mp4": "video/mp4", ".webm": "video/webm"}
DOC = {".txt", ".md", ".markdown", ".json", ".docx", ".pptx", ".pdf", ".srt"}
MAX_SECONDS = 300
MAX_EPISODE_CHAPTERS = 12
MAX_EPISODE_SECONDS = MAX_EPISODE_CHAPTERS * MAX_SECONDS
MAX_PARAGRAPH_SHOTS = 2000  # At most one shot per cue plus splits of long cues.
MAX_ASSET = 60 * 1024 * 1024
MAX_LAYERS = 96  # two full character rigs plus editable props and labels
MAX_PPT_LAYERS = 180  # Keep dense diagrams and table cells individually editable.
PPT_ROLES = ("cover", "chapter", "list", "process", "diagram", "table", "content", "ending")
MOTIONS = ("none", "fade", "rise", "slide", "reveal", "iris", "zoom", "pop", "flip", "trace", "count",
           "center-wipe", "diagonal-wipe", "stamp")
PATH_SHAPES = ("line", "ring", "arc", "check", "route", "gauge", "outline-rect")
SHAPES = ("rect", "pill", "ellipse", "triangle", "diamond", "hexagon", "arrow", "spark", "pointer", *PATH_SHAPES)
SHAPE_LIMITS = {"stroke_width": (1, 24), "arc_start": (-360, 360), "arc_sweep": (0, 360), "line_tilt": (-100, 100)}
MOTION_ASSET_SOURCE = "已确认动效"
LIBRARY_SOURCES = {"工作台素材", "正式资产库", "项目角色库", "团队资产库", "导入视频", MOTION_ASSET_SOURCE}


def data_dir():
    return ACCOUNT_DATA.get() or DATA


def is_team_workspace():
    return data_dir().parent.parent == DATA / "teams"


def team_library():
    if not is_team_workspace():
        return {}
    items = {}
    for path in (data_dir() / "asset-review").glob("*.json"):
        row = read_json(path)
        if row.get("status") != "approved":
            continue
        asset, key = row["asset"], row["team_asset"]
        if items.get(key, {}).get("approved_at", "") > row["reviewed"]:
            continue
        items[key] = {"title": asset["title"], "source": "团队资产库", "approved_at": row["reviewed"],
                      "reviewer": row["reviewer"], "submitted_by": row["applicant"],
                      **{name: asset[name] for name in ("role_id", "role_name", "tags") if name in asset}}
    return items


@contextmanager
def use_account_data(path):
    token = ACCOUNT_DATA.set(path)
    try:
        yield
    finally:
        ACCOUNT_DATA.reset(token)


def uid():
    return uuid.uuid4().hex[:16]


def file_sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def save_json(path, content):
    save_text(path, json.dumps(content, ensure_ascii=False, indent=2))


def save_text(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{uid()}.tmp")
    try:
        temp.write_text(content, encoding="utf-8")
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def entries(value, limit):
    if not isinstance(value, list) or len(value) > limit:
        raise ValueError(f"需要列表，每项最多 {limit} 条")
    return value


def number(value, minimum, maximum):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError("时间、位置和尺寸须为有限数值")
    return round(max(minimum, min(value, maximum)), 3)


def string(value, limit=100):
    if not isinstance(value, str):
        raise ValueError("文字字段格式无效")
    return value[:limit]


def color(value):
    if not isinstance(value, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", value):
        raise ValueError("颜色须使用六位十六进制")
    return value


def identifier(item, seen):
    key = item.get("id") or uid()
    if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", key) or key in seen:
        raise ValueError("元素或镜头 ID 重复或无效")
    seen.add(key)
    return key


def require_asset(asset_id, index, kind):
    if not isinstance(asset_id, str) or index.get(asset_id, {}).get("kind") != kind:
        raise ValueError(f"找不到可用的{kind}素材")
    return asset_id


def canvas_box(raw):
    """Logical stage coordinates, independent of the editor's zoom and aspect ratio."""
    if not isinstance(raw, dict) or not {"x", "y", "w", "h"} <= raw.keys():
        raise ValueError("请在画布内重新框选范围")
    box = {}
    for axis, size, limit in (("x", "w", 1920), ("y", "h", 1080)):
        start, length = number(raw[axis], 0, limit), number(raw[size], 1, limit)
        if start != raw[axis] or length != raw[size] or start + length > limit + .0001:
            raise ValueError("选区超出画布，请重新框选")
        box.update({axis: start, size: length})
    return box


def normalize_changes(raw, seconds, kind, index=None):
    changes = []
    for item in entries(raw, 120):
        start = number(item["start"], 0, seconds)
        end = number(item["end"], 0, seconds)
        if end <= start:
            raise ValueError("局部修改时间范围无效")
        fields = item["fields"]
        limits = {"x": (-1920, 3840), "y": (-1080, 2160), "w": (1 if kind == "shape" else 4, 3840),
                  "h": (1 if kind == "shape" else 4, 2160), "size": (8, 900), "opacity": (0, 1), "scale": (.05, 8),
                  "dx": (-1920, 1920), "dy": (-1080, 1080), "weight": (100, 900),
                  "radius": (0, 1080), "focus_y": (0, 100), **SHAPE_LIMITS}
        common = {"x", "y", "w", "h", "dx", "dy", "opacity", "scale", "hidden", "color", "size"}
        allowed = {
            "shot": {"bg", "background", "caption_style", "region_tint", "media_tint"},
            "text": common | {"text", "weight", "align", "font", "ppt_fill"},
            "shape": common | {"radius", "shape", *SHAPE_LIMITS},
            "image": common | {"asset", "fit", "focus_y"},
        }[kind]
        if not isinstance(fields, dict) or not fields or set(fields) - allowed:
            raise ValueError("局部修改属性无效")
        result = {}
        for key, value in fields.items():
            if key in limits:
                result[key] = number(value, *limits[key])
            elif key == "region_tint":
                result[key] = {**canvas_box(value), "color": color(value.get("color"))}
            elif key in ("color", "bg", "ppt_fill", "media_tint"):
                result[key] = color(value)
            elif key == "text" and kind == "text":
                result[key] = string(value, 1500)
            elif key == "hidden" and isinstance(value, bool):
                result[key] = value
            elif key == "asset":
                result[key] = require_asset(value, index or {}, "图片")
            elif key == "background":
                result[key] = normalize_background(value, index or {})
            elif key == "caption_style":
                result[key] = normalize_caption_style(value)
            elif key == "align" and value in ("left", "center", "right"):
                result[key] = value
            elif key == "font" and value in ("sans", "serif"):
                result[key] = value
            elif key == "fit" and value in ("contain", "cover"):
                result[key] = value
            elif key == "shape" and value in SHAPES:
                result[key] = value
            else:
                raise ValueError("该元素不支持此属性")
        changes.append(dict(start=start, end=end, fields=result))
    return changes


def normalize_background(raw, index):
    if not isinstance(raw, dict):
        raise ValueError("背景设置无效")
    result = {"color": color(raw.get("color", "#101b17"))}
    if raw.get("asset"):
        result["asset"] = require_asset(raw["asset"], index, "图片")
        result["fit"] = "contain" if raw.get("fit") == "contain" else "cover"
    return result


def words_in_cue(raw, start, end):
    words = []
    for item in raw[:500] if isinstance(raw, list) else ():
        if not isinstance(item,dict) or not isinstance(item.get("text"),str) or not item["text"].strip():
            continue
        at = item.get("start")
        if type(at) in (int,float) and math.isfinite(at) and start <= at < end:
            words.append({"text":item["text"][:100],"start":round(at,3)})
    return sorted(words,key=lambda item:item["start"])


def normalize_caption_style(style):
    limits = {"top": (0, 1030), "size": (8, 100), "weight": (100, 900)}
    if not isinstance(style, dict) or set(style) - {*limits, "color"}:
        raise ValueError("字幕样式只支持字号、字重、颜色和纵向位置")
    return {key: color(value) if key == "color" else number(value, *limits[key])
            for key, value in style.items()}


def normalize_chapter_timing(raw):
    samples = {}
    count = None
    for row in entries(raw, 2 * MAX_SECONDS + 2):
        if not isinstance(row, dict):
            raise ValueError("章节进度采样格式无效")
        fills = entries(row.get("fills"), 12)
        if count is None:
            count = len(fills)
        active = row.get("active")
        if not 2 <= count == len(fills) or type(active) is not int or not 0 <= active < count:
            raise ValueError("章节进度采样须对应相同的分段数量")
        at = number(row.get("t"), 0, MAX_SECONDS)
        samples[at] = {"t": at, "active": active, "fills": [number(value, 0, 1) for value in fills]}
    return [samples[at] for at in sorted(samples)]


def normalize_shot(raw, index, seen):
    seconds = number(raw.get("duration", 5), .1, MAX_SECONDS)
    result = dict(id=identifier(raw, seen), name=string(raw.get("name", "镜头")),
                  duration=seconds, bg=color(raw.get("bg", "#101b17")), layers=[])
    if raw.get("background") is not None:
        result["background"] = normalize_background(raw["background"], index)
    if frame := raw.get("media_frame"):
        x, y = number(frame["x"], 0, 1919), number(frame["y"], 0, 1079)
        result["media_frame"] = dict(x=x, y=y, w=number(frame["w"], 1, 1920-x), h=number(frame["h"], 1, 1080-y))
    if raw.get("caption_style") is not None:
        result["caption_style"] = normalize_caption_style(raw["caption_style"])
    if "transition_in" in raw:
        result["transition_in"] = number(raw["transition_in"], 0, 1)
    if isinstance(key := raw.get("scene_group"), str) and re.fullmatch(r"[a-z0-9-]{1,64}", key):
        result["scene_group"] = key
    if raw.get("chapter_timing"):
        result["chapter_timing"] = normalize_chapter_timing(raw["chapter_timing"])
    groups = []
    for item in entries(raw.get("groups", []), 60):
        parent = item.get("parent", "")
        if parent and parent not in {group["id"] for group in groups}:
            raise ValueError("图层组的父组须在子组之前")
        group=dict(id=identifier(item, seen), name=string(item.get("name", "图层组")),
                   parent=parent, locked=item.get("locked") is True)
        if isinstance(asset:=item.get("motion_asset"),str) and re.fullmatch(r"upload-[a-f0-9]{18}",asset):
            group["motion_asset"]=asset
        if isinstance(component := item.get("motion_component"), str) and re.fullmatch(r"[a-z][a-z-]{0,40}", component):
            group["motion_component"] = component
        if component == "character-code" and isinstance(item.get("rig_id"), str):
            group["rig_id"] = string(item["rig_id"], 64)
            if item.get("rig"):
                import character_runtime
                group["rig"] = character_runtime.normalize(item["rig"], seconds)
        groups.append(group)
    group_ids = {group["id"] for group in groups}
    result["groups"] = groups
    if raw.get("changes"):
        result["changes"] = normalize_changes(raw["changes"], seconds, "shot", index)
    if raw.get("asset"):
        result["asset"] = require_asset(raw["asset"], index, "视频")
        if raw.get("recreation_pending") is True:
            result["recreation_pending"] = True
        source = index[result["asset"]]["seconds"]
        result["offset"] = number(raw.get("offset", 0), 0, max(0, source - .02))
        if raw.get("fit") in ("cover", "contain"):
            result["fit"] = raw["fit"]
    result["locked"] = raw.get("locked") is True
    page = raw.get("ppt_page")
    if isinstance(page, dict) and page.get("role") in PPT_ROLES:
        result["ppt_page"] = {"number": int(number(page["number"], 1, 10000)), "role": page["role"],
                              "effects": int(number(page.get("effects", 0), 0, MAX_PPT_LAYERS))}
    for item in entries(raw.get("layers", []), MAX_PPT_LAYERS if "ppt_page" in result else MAX_LAYERS):
        kind = item.get("type")
        if kind not in ("text", "shape", "image"):
            raise ValueError("元素类型无效")
        start = number(item.get("start", 0), 0, seconds - .02)
        end = number(item.get("end", seconds), start + .02, seconds)
        keys = {}
        for key in entries(item.get("keys", []), 100):
            t = number(key["t"], start, end)
            keys[t] = dict(t=t, x=number(key["x"], -1920, 3840), y=number(key["y"], -1080, 2160))
            if item.get("shape") == "outline-rect" and "w" in key and "h" in key:
                keys[t].update(w=number(key["w"], 1, 3840), h=number(key["h"], 1, 2160))
            for attr, low, high in (("opacity", 0, 1), ("scale", .05, 8), ("rotation", -360, 360)):
                if attr in key:
                    keys[t][attr] = number(key[attr], low, high)
            if key.get("easing") in ("linear", "in", "out", "smooth"):
                keys[t]["easing"] = key["easing"]
        motion = item.get("motion", "none")
        align = item.get("align", "left")
        layer = dict(id=identifier(item, seen), type=kind, name=string(item.get("name", "元素")),
                     x=number(item.get("x", 200), -1920, 3840), y=number(item.get("y", 200), -1080, 2160),
                     w=number(item.get("w", 600), 1 if kind == "shape" else 4, 3840),
                     h=number(item.get("h", 180), 1 if kind == "shape" else 4, 2160),
                     start=start, end=end, color=color(item.get("color", "#ecf4e7")),
                     radius=number(item.get("radius", 0), 0, 1080),
                     text=string(item.get("text", ""), 1500), size=number(item.get("size", 64), 8, 900),
                     weight=number(item.get("weight", 600), 100, 900),
                     align=align if align in ("left", "center", "right") else "left",
                     motion=motion if motion in MOTIONS else "none",
                     opacity=number(item.get("opacity", 1), 0, 1), scale=number(item.get("scale", 1), .05, 8),
                     locked=item.get("locked") is True, hidden=item.get("hidden") is True,
                     keys=[keys[t] for t in sorted(keys)])
        if "rotation" in item:
            layer["rotation"] = number(item["rotation"], -360, 360)
        if isinstance(key := item.get("continuity_key"), str) and re.fullmatch(r"[a-z0-9-]{1,64}", key):
            layer["continuity_key"] = key
        if kind != "text" and item.get("flip_x") is True:
            layer["flip_x"] = True
        if item.get("group"):
            if item["group"] not in group_ids:
                raise ValueError("元素所在图层组不存在")
            layer["group"] = item["group"]
        if item.get("changes"):
            layer["changes"] = normalize_changes(item["changes"], seconds, kind, index)
        if item.get("master_layer") is True:
            layer["master_layer"] = True
        if item.get("ppt_part") in ("brand", "date", "body", "cell", "decor"):
            layer["ppt_part"] = item["ppt_part"]
        if kind == "shape":
            if item.get("shadow") is True:
                layer["shadow"] = True
            if "ppt_alpha" in item:
                layer["ppt_alpha"] = number(item["ppt_alpha"], 0, 1)
            if item.get("ppt_border"):
                layer.update(ppt_border=color(item["ppt_border"]),
                             ppt_width=number(item.get("ppt_width", 1), .1, 48))
            if item.get("ppt_process") is True:
                layer["ppt_process"] = True
        if kind == "shape" and isinstance(path := item.get("ppt_path"), str):
            # Only our normalized, bounded DrawingML path grammar. Never accept XML, URLs or style text.
            if not path.startswith("M") or len(path) > 8192 or not re.fullmatch(r"[MLCQZ0-9 .-]+", path):
                raise ValueError("课件曲线路径无效")
            layer.update(ppt_path=path, ppt_line=number(item.get("ppt_line", 0), 0, 80))
        if kind == "text":
            if isinstance(face := item.get("ppt_font"), str) and re.fullmatch(r"[\w .-]{1,60}", face):
                layer["ppt_font"] = face
            if item.get("ppt_valign") in ("center", "end", "start"):
                layer["ppt_valign"] = item["ppt_valign"]
            if item.get("ppt_fill"):
                layer["ppt_fill"] = color(item["ppt_fill"])
                if isinstance(cell := item.get("ppt_cell"), list) and len(cell) == 3:
                    layer["ppt_cell"] = [int(number(n, 0, MAX_PPT_LAYERS)) for n in cell]
        if item.get("theme_role") in ("ink", "panel", "accent", "detail"):
            layer["theme_role"] = item["theme_role"]
        if "motion_duration" in item:
            layer["motion_duration"] = number(item["motion_duration"], .06, 3)
        if "motion_distance" in item:
            layer["motion_distance"] = number(item["motion_distance"], 0, 6)
        if item.get("motion_direction") in ("left", "right", "up", "down"):
            layer["motion_direction"] = item["motion_direction"]
        if item.get("motion_ease") in ("out", "smooth"):
            layer["motion_ease"] = item["motion_ease"]
        if isinstance(beat := item.get("beat"), dict) and isinstance(beat.get("id"), str) and re.fullmatch(r"[a-z0-9-]{1,64}", beat["id"]):
            layer["beat"] = {"id":beat["id"], "cue":string(beat.get("cue", ""), 100),
                             "basis":beat["basis"] if beat.get("basis") in ("cue","word","manual","estimated") else "estimated"}
            if beat.get("part") in ("label", "panel", "connector", "accent"):
                layer["beat"]["part"] = beat["part"]
            if "offset" in beat:
                layer["beat"]["offset"] = number(beat["offset"], -.30, .36)
        if kind == "image":
            layer["asset"] = require_asset(item.get("asset"), index, "图片")
            if item.get("rig_skin") is True:
                layer["rig_skin"] = True
            if isinstance(request := item.get("scene_request"), str) and re.fullmatch(r"[a-z0-9-]{1,64}", request):
                layer["scene_request"] = request
            if item.get("fit") in ("cover", "contain"):
                layer["fit"] = item["fit"]
            if "focus_y" in item:
                layer["focus_y"] = number(item["focus_y"], 0, 100)
        if kind in ("shape", "text"):
            art = item.get("code_art")
            if isinstance(art, str) and art in code_styles.ART and (kind == "shape" or art in ("type", "glitch")):
                _, ink, _, _, detail = code_styles.ART[art]["colors"]
                layer.update(code_styles.program(art, color(item.get("art_detail", detail)),
                             color(item.get("art_paper", code_styles.ART[art]["colors"][0])),
                             color(item.get("art_ink", ink)), compact=item.get("art_compact") is True))
                layer["art_speed"] = number(item.get("art_speed", 1), .25, 3)
        if kind == "shape":
            if item.get("shape") in SHAPES:
                layer["shape"] = item["shape"]
            for key, limits in SHAPE_LIMITS.items():
                if key in item:
                    layer[key] = number(item[key], *limits)
        if kind == "text":
            if item.get("template_field") in ("header", "title", "subtitle", "footer", "watermark", "sample_caption"):
                layer["template_field"] = item["template_field"]
            if item.get("font") == "serif":
                layer["font"] = "serif"
            if item.get("preview_only") is True:
                layer["preview_only"] = True
        if isinstance(chapter := item.get("chapter"), dict) and chapter.get("part") in ("label", "rail", "fill", "highlight"):
            key = string(chapter.get("key", ""), 8)
            if len(key) == 1:
                layer["chapter"] = {"key": key, "order": number(chapter.get("order", 0), 0, 12), "part": chapter["part"]}
        if kind in ("text", "image") and item.get("watermark") is True:
            layer["watermark"] = True
            if "hide_overlap" in item:
                layer["hide_overlap"] = number(item["hide_overlap"], .01, 1)
            if kind == "text" and item.get("text_source") in ("shot_title", "title_initial"):
                layer["text_source"] = item["text_source"]
        result["layers"].append(layer)
    if isinstance(mg := raw.get("mg"), dict) and isinstance(mg.get("source"), dict):
        made = mg.get("layers", [])
        style = mg.get("style", "")
        if isinstance(made, list) and isinstance(style, str) and (not style or re.fullmatch(r"mg-[a-z0-9-]{1,35}", style)):
            result["mg"] = {"style": style, "source": mg_specs.source_fields(mg["source"]),
                            "layers": [layer["id"] for layer in result["layers"] if layer["id"] in made[:MAX_LAYERS]]}
    return result


def normalize_episode(raw):
    if not isinstance(raw, dict):
        raise ValueError("整集章节格式无效")
    seen = set()
    chapters = [{"id": identifier(item, seen), "name": string(item["name"], 100).strip()}
                for item in entries(raw.get("chapters"), MAX_EPISODE_CHAPTERS)]
    if len(chapters) < 2 or any(not chapter["name"] for chapter in chapters):
        raise ValueError("整集需包含至少两个有名称的小节")
    return {"chapters": chapters}


def shot_windows(project):
    cursor = 0
    for shot in project["scenes"]:
        start = shot.get("start", cursor)
        end = round(start + shot["duration"], 3)
        yield shot, start, end
        cursor = max(cursor, end)


def project_duration(project):
    return max(project.get("canvas_duration", 0),
               max((end for _, _, end in shot_windows(project)), default=0))


def shot_granularity(record):
    generation = record.get("generation")
    if isinstance(generation, dict) and generation.get("shot_granularity") in ("logic", "paragraph"):
        return generation["shot_granularity"]
    return "sentence"


def normalize_caption_position(position):
    # Text centre, in the same logical space as canvas layers.
    if not isinstance(position, dict) or set(position) != {"x", "y"}:
        raise ValueError("字幕位置需要横向和纵向坐标")
    return {"x": number(position["x"], 0, 1920), "y": number(position["y"], 0, 1080)}


def normalize_project(raw, index):
    episode = normalize_episode(raw["episode"]) if "episode" in raw else None
    capacity = MAX_EPISODE_CHAPTERS if episode else 1
    limit = capacity * MAX_SECONDS
    seen = set()
    scenes = []
    chapter_ids = {chapter["id"] for chapter in episode["chapters"]} if episode else set()
    chapter = episode["chapters"][0]["id"] if episode else ""
    paragraph = shot_granularity(raw) in ("logic", "paragraph")
    for shot in entries(raw.get("scenes"), MAX_PARAGRAPH_SHOTS if paragraph else capacity * 30):
        normalized = normalize_shot(shot, index, seen)
        if "start" in shot:
            normalized["start"] = number(shot["start"], 0, limit)
        if episode:
            chapter = shot.get("episode_chapter") or chapter
            if chapter not in chapter_ids:
                raise ValueError("镜头所属的小节不存在")
            normalized["episode_chapter"] = chapter
        scenes.append(normalized)
    timing = {"scenes": scenes}
    if "canvas_duration" in raw or any("start" in shot for shot in scenes):
        timing["canvas_duration"] = number(raw.get("canvas_duration", 0), 0, limit)
        for shot, start, _ in shot_windows(timing):
            shot["start"] = start
        timing["canvas_duration"] = project_duration(timing)
    total = project_duration(timing)
    if not scenes or total > limit:
        raise ValueError(f"项目需含镜头，且总时长最多 {limit} 秒")
    audio = []
    for item in entries(raw.get("audio", []), capacity * 60):
        asset_id = require_asset(item.get("asset"), index, "音频")
        source = index[asset_id]["seconds"]
        if source < .02:
            raise ValueError("音频过短")
        start = number(item.get("start", 0), 0, total - .02)
        offset = number(item.get("offset", 0), 0, source - .02)
        end = number(item.get("end", start + source - offset), start + .02, min(total, start + source - offset))
        role = item.get("role", "voice")
        audio.append(dict(id=identifier(item, seen), asset=asset_id, start=start, end=end,
                          offset=offset, volume=number(item.get("volume", 1), 0, 1),
                          role=role if role in ("voice", "music", "effect") else "voice",
                          muted=item.get("muted") is True, locked=item.get("locked") is True))
    track_position = raw.get("caption_position")
    captions = []
    boundary = 0
    for cue in entries(raw.get("captions", []), capacity * 1000):
        start = number(cue["start"], 0, limit)
        end = number(cue["end"], 0, limit)
        if start < boundary or end <= start or end > total:
            raise ValueError("字幕时间重叠或超出项目时长")
        caption = dict(start=start, end=end, text=string(cue["text"], 500))
        # Preserve older projects until the first track-wide placement.
        if track_position is None and cue.get("position") is not None:
            caption["position"] = normalize_caption_position(cue["position"])
        if words := words_in_cue(cue.get("words"),start,end):
            caption["words"] = words
        captions.append(caption)
        boundary = end
    result = dict(schema=1, name=string(raw.get("name", "短视频项目")),
                ratio="9:16" if raw.get("ratio") == "9:16" else "16:9",
                scenes=scenes, audio=audio, captions=captions, captions_locked=raw.get("captions_locked") is True)
    if paragraph:
        result["generation"] = {"shot_granularity": shot_granularity(raw)}
    if track_position is not None:
        result["caption_position"] = normalize_caption_position(track_position)
    if "ppt_style" in raw and any("ppt_page" in shot for shot in scenes):
        result["ppt_style"] = ppt_options(raw["ppt_style"], scenes)
        if isinstance(origin := raw.get("ppt_origin"), str) and re.fullmatch(r"upload-[a-f0-9]{18}", origin):
            result["ppt_origin"] = origin
    if isinstance(style := raw.get("mg_style"), str) and re.fullmatch(r"mg-[a-z0-9-]{1,35}", style):
        result["mg_style"] = style
    if "canvas_duration" in timing:
        result["canvas_duration"] = total
    if episode:
        result["episode"] = episode
    if raw.get("background") is not None:
        result["background"] = normalize_background(raw["background"], index)
    if raw.get("progress_bar") is not None and raw["progress_bar"] is not False:
        bar = raw["progress_bar"]
        if not isinstance(bar,dict):
            raise ValueError("成片进度条格式无效")
        result["progress_bar"] = {"color":color(bar.get("color","#2FA37E"))}
    return result


def ppt_options(values, scenes=None):
    if not isinstance(values, dict) or values.get("mode", "source") not in ("source", "brand", "content"):
        raise ValueError("请选择有效的 PPT 风格")
    clean = {"mode": values.get("mode", "source")}
    pages = {s["ppt_page"]["number"] for s in scenes or [] if "ppt_page" in s}
    for name in ("opening", "body", "closing"):
        page = values.get(name, 0)
        if type(page) is not int or not (-1 if name == "closing" else 0) <= page <= 10000:
            raise ValueError("PPT 参考页无效")
        if page > 0 and scenes is not None and page not in pages:
            raise ValueError("所选 PPT 参考页不存在或已隐藏，请重新选择")
        clean[name] = page
    return clean


def default_project(index):
    return normalize_project(read_json(HERE / "demo.json"), index)


def asset_file(folder, asset_id, suffix):
    return folder / (asset_id + (".json-body" if suffix == ".json" else suffix))


_DAMAGED_LABEL = re.compile(r"�|[─-╿░-▓].*[─-╿░-▓]|[─-╿░-▓][\x80-ÿΑ-ω]|[\x80-ÿΑ-ω][─-╿░-▓]")


def readable_name(value, *, legacy_zip=False):
    """Reverse a mistaken ZIP code page only on a strict, lossless Chinese decode."""
    if not value or value.isascii():
        return value
    for encoding in ("cp437", "latin1", "cp1252"):
        try:
            raw = value.encode(encoding)
        except UnicodeError:
            continue
        for codec in ("utf-8", "gb18030"):
            if codec == "gb18030" and not (legacy_zip or re.search(r"[─-╿░-▓]", value)
                                          or re.search(r"[\x80-ÿΑ-ω]{4}", value) and encoding == "cp437"):
                continue
            try:
                fixed = raw.decode(codec)
            except UnicodeError:
                continue
            if re.search(r"[\u3400-\u9fff]", fixed) and fixed.isprintable() and fixed.encode(codec) == raw:
                return fixed
    return value


def display_label(value):
    title = readable_name(value)
    return title if title and not _DAMAGED_LABEL.search(title) else ""


def asset_label(item):
    if title := display_label(item.get("title")):
        return title
    # Lost bytes cannot be inferred. Use known metadata and a short identifier.
    hints = (item.get("role_name"), *(item.get("tags") or []))
    hint = next((name for value in hints if (name := display_label(value))), item.get("kind", "素材"))
    return f"{hint} · {item['id'][-6:]}{item.get('suffix', '')}"


def asset_index():
    items = {"standard": dict(id="standard", title=REFERENCE.stem, kind="文档",
                              source="微课程生产工作流", path=REFERENCE)}
    if ACCOUNT_DATA.get() is None and (LIBRARY / "资产索引.json").exists():
        for item in read_json(LIBRARY / "资产索引.json")["assets"]:
            if item["status"] not in {"当前采用", "已使用", "已确认", "用户已批准"}:
                continue
            path = (LIBRARY / item["file"]).resolve()
            if not path.is_relative_to(LIBRARY.resolve()) or not path.is_file() or path.suffix.lower() not in IMAGE:
                continue
            items[item["id"]] = dict(id=item["id"], title=item["title"], kind="图片", path=path,
                                     source="正式资产库", sha256=item["sha256"],
                                     role_id=item.get("role_id"), role_name=item.get("role_name"),
                                     tags=item.get("tags") or item.get("roles") or [])
    for path in (data_dir() / "assets").glob("*.json"):
        item = read_json(path)
        item["title"] = asset_label(item)
        items[item["id"]] = {**item, "path": asset_file(path.parent, item["id"], item["suffix"])}
    return items


def in_library(item):
    return not item.get("library_hidden") and (bool(item.get("placements")) or
        item.get("reusable") is not False and
        (item.get("source") in LIBRARY_SOURCES or item.get("library_approved") is True))


def public_asset(item):
    public = {key: value for key, value in item.items() if key != "path"}
    public["title"] = asset_label(item)
    if item.get("role_name"):
        public["role_name"] = display_label(item["role_name"])
    if item.get("placements"):
        public["placements"] = []
        for place in item["placements"]:
            label = display_label(place["name"]) or public["title"]
            public["placements"].append(place if label == place["name"] else {**place, "display_name": label})
    return {**public,
            **({"library_hidden": True} if not in_library(item) else {}),
            "url": "/media/" + item["id"] if item["kind"] in ("图片", "音频", "视频", "字幕") else None}


def find_asset(asset_id):
    if re.fullmatch(r"upload-[a-f0-9]{18}", asset_id):
        folder = data_dir() / "assets"
        meta = folder / (asset_id + ".json")
        if meta.is_file():
            item = read_json(meta)
            if item["id"] == asset_id:
                return {**item, "path": asset_file(folder, asset_id, item["suffix"])}
    return asset_index().get(asset_id)


def ff(name):
    variable = {"ffmpeg": "MICROCOURSE_FFMPEG", "ffprobe": "MICROCOURSE_FFPROBE"}[name]
    from os import environ
    result = environ.get(variable) or shutil.which(name)
    if not result:
        raise ValueError(f"找不到 {name}，请安装 FFmpeg 或配置 {variable}")
    return result


def register_asset(name, raw, source="工作台素材"):
    name = Path(name.replace("\\", "/")).name[:180]
    suffix = Path(name).suffix.lower()
    signatures = {
        ".png": raw.startswith(b"\x89PNG\r\n\x1a\n"),
        ".jpg": raw.startswith(b"\xff\xd8\xff"),
        ".jpeg": raw.startswith(b"\xff\xd8\xff"),
        ".webp": raw.startswith(b"RIFF") and raw[8:12] == b"WEBP",
    }
    if suffix in signatures:
        if not signatures[suffix]:
            raise ValueError("图片内容与格式不符")
        kind = "图片"
    elif suffix in AUDIO:
        kind = "音频"
    elif suffix in VIDEO:
        kind = "视频"
    elif suffix in DOC:
        kind = "动效" if suffix == ".json" and source == MOTION_ASSET_SOURCE else "字幕" if suffix == ".srt" else "文档"
    else:
        raise ValueError("支持 PNG/JPEG/WebP、MP4/WebM、MP3/WAV/M4A/AAC/OGG、TXT/MD/JSON/DOCX/PPTX/PDF/SRT")
    digest = hashlib.sha256(raw).hexdigest()
    item_id = "upload-" + digest[:18]
    if kind == "动效":
        suffix = ".motion"
    folder = data_dir() / "assets"
    folder.mkdir(parents=True, exist_ok=True)
    metadata = folder / (item_id + ".json")
    path = asset_file(folder, item_id, suffix)
    if metadata.exists() and path.is_file():
        return read_json(metadata)
    temp = folder / (uid() + suffix)
    item = dict(id=item_id,title=Path(name).stem if kind=="动效" else name,kind=kind,source=source,suffix=suffix,sha256=digest)
    try:
        temp.write_bytes(raw)
        if kind in ("音频", "视频"):
            stream = "a:0" if kind == "音频" else "v:0"
            result = subprocess.run([ff("ffprobe"), "-v", "error", "-select_streams", stream,
                                     "-show_entries", "stream=duration:format=duration", "-of", "json", str(temp)],
                                    capture_output=True, check=True, timeout=20)
            probe = json.loads(result.stdout)
            streams = probe.get("streams", [])
            seconds = next((float(value) for value in (
                streams[0].get("duration"), probe.get("format", {}).get("duration")) if value not in (None, "N/A")), 0) if streams else 0
            if not math.isfinite(seconds) or seconds < .02:
                raise ValueError("媒体没有有效时长")
            item["seconds"] = round(seconds, 3)
        temp.replace(path)
        save_json(metadata, item)
    finally:
        temp.unlink(missing_ok=True)
    return item


def document_text(path, limit=12000):
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        from pypdf import PdfReader
        reader = PdfReader(path)
        pages = reader.pages[:20]
        parts = []
        for page in pages:
            parts.append(page.extract_text() or "")
            if sum(map(len, parts)) >= limit:
                break
        text = "\n".join(parts)
    elif suffix in (".docx", ".pptx"):
        try:
            with zipfile.ZipFile(path) as archive:
                names = ["word/document.xml"] if suffix == ".docx" else sorted(
                    (name for name in archive.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", name)),
                    key=lambda name: int(re.search(r"(\d+)\.xml$", name)[1]))[:30]
                parts = []
                for name in names:
                    if archive.getinfo(name).file_size > 4 * 1024 * 1024:
                        raise ValueError("Office 文档单页内容过大")
                    root = ElementTree.fromstring(archive.read(name))
                    parts.extend("".join(el.text or "" for el in para.iter() if el.tag.endswith("}t"))
                                 for para in root.iter() if para.tag.endswith("}p"))
                    if sum(map(len, parts)) >= limit:
                        break
                text = "\n".join(parts)
        except (zipfile.BadZipFile, KeyError, ElementTree.ParseError, RuntimeError) as exc:
            raise ValueError(f"无法解析 {suffix[1:].upper()} 文件，请检查文件或重新另存") from exc
    else:
        with path.open(encoding="utf-8-sig") as handle:
            text = handle.read(limit)
    if not text.strip():
        if suffix == ".docx":
            raise ValueError("这份 Word 文件没有可提取的正文文字")
        raise ValueError("未提取到文档文字，扫描版 PDF 请先进行 OCR")
    return text[:limit]


def read_srt(path):
    return parse_srt(path.read_text(encoding="utf-8-sig"))


def parse_srt(text):
    def seconds(h, m, s, ms):
        return round(int(h) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000, 3)

    cues = []
    for block in re.split(r"\n\s*\n", text.strip()):
        lines = block.splitlines()
        if lines and lines[0].strip().isdigit():
            lines.pop(0)
        match = re.fullmatch(r"(\d+):(\d\d):(\d\d)[,.](\d{3})\s+-->\s+(\d+):(\d\d):(\d\d)[,.](\d{3})", lines[0].strip()) if lines else None
        if not match or not "\n".join(lines[1:]).strip():
            raise ValueError("SRT 字幕格式或正文无效")
        cues.append(dict(start=seconds(*match.groups()[:4]), end=seconds(*match.groups()[4:]), text="\n".join(lines[1:])))
    return cues
