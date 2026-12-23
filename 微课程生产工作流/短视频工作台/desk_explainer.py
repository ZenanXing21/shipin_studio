"""Editable tabletop explainer inspired by a paper-and-props reference video."""

from copy import deepcopy
from dataclasses import dataclass
from functools import lru_cache
from math import cos, radians, sin

import model as m
from motion_canvas import Canvas


ID = "desk-metaphor"
TITLE = "桌面比喻 · 动画讲解"
BACKGROUND = "#f2f1e8"
INK = "#25362f"
MUTED = "#587268"
TEAL = "#4e7769"
SAGE = "#d8e5d5"
PAPER = "#fffdf1"
CLAY = "#e8d1b0"
PEACH = "#f5d7be"
RUST = "#955630"
LILAC = "#e7dfee"
LIMIT = "预算 ≤ ¥3,000"
SUMMARY_ROWS = (
    ("目标", "任务目标", "安排一次团队活动"),
    ("限制", "关键条件", LIMIT),
    ("下一步", "后续动作", "根据摘要继续"),
)


@dataclass(frozen=True)
class Pose:
    time: float
    dx: float = 0
    dy: float = 0
    scale: float = 1
    rotation: float = 0
    opacity: float = 1
    easing: str = "smooth"


def heading(canvas, value):
    canvas.shape("标题短线", (148, 111, 86, 7), RUST, .04, radius=4,
                 motion="reveal", motion_duration=.34)
    canvas.text(canvas.title, value, (146, 147, 1628, 105), 78, INK, .12,
                motion="reveal", motion_duration=.55, weight=800)


def note(canvas, label, slot, value, box, fill, start=0, motion="rise", accent=TEAL):
    x, y, w, h = box
    first = len(canvas.layers)
    effects = {"motion": motion, "motion_duration": .46, "motion_ease": "smooth"}
    canvas.shape(label + " · 纸影", (x+10, y+11, w, h), "#8f7868", start, radius=16, opacity=.20, **effects)
    canvas.shape(label + " · 纸卡", box, fill, start, radius=16, **effects)
    canvas.shape(label + " · 纸胶带", (x+w*.31, y-10, w*.38, 21), "#dbc894", start+.05, radius=3, **effects)
    canvas.text(label + " · 类型", label, (x+26, y+26, w-52, 53), 32, accent, start+.08,
                replaceable=False, weight=650, **effects)
    canvas.text(slot, value, (x+26, y+77, w-52, h-86), min(54, w*.126), INK, start+.13,
                replaceable=bool(slot), weight=760, **effects)
    return canvas.layers[first:]


def animate_layers(layers, pivot, waypoints, *, group=None):
    """Give a paper object one trajectory while keeping its pieces editable."""
    px, py = pivot
    group = group or layers[0]["id"]
    for layer in layers:
        layer["group"] = group
        cx, cy = layer["x"] + layer["w"]/2, layer["y"] + layer["h"]/2
        keys = []
        for pose in waypoints:
            angle = radians(pose.rotation)
            x = (cx-px)*cos(angle) - (cy-py)*sin(angle)
            y = (cx-px)*sin(angle) + (cy-py)*cos(angle)
            keys.append({"t": pose.time, "x": px + pose.dx + x*pose.scale - layer["w"]/2,
                         "y": py + pose.dy + y*pose.scale - layer["h"]/2, "scale": pose.scale,
                         "rotation": layer.get("rotation", 0) + pose.rotation,
                         "opacity": layer.get("opacity", 1)*pose.opacity, "easing": pose.easing})
        layer["keys"] = keys


def desk(canvas, x=214, y=320, width=1492):
    first = len(canvas.layers)
    canvas.shape("桌面 · 地面阴影", (x+60, y+422, width-120, 78), "#786f51", shape="ellipse", opacity=.14)
    for side in (x+166, x+width-249):
        canvas.shape("桌脚 · 后侧", (side, y+235, 83, 190), "#75866a", radius=39)
    for side in (x+87, x+width-196):
        canvas.shape("桌脚 · 前侧", (side, y+253, 109, 220), "#83936e", radius=46)
        canvas.shape("桌脚 · 受光面", (side+14, y+259, 45, 192), "#acbb8c", radius=23, opacity=.65)
    canvas.shape("桌面 · 前缘", (x, y+14, width, 320), "#d9b993", radius=97)
    canvas.shape("桌面 · 软陶面", (x, y, width, 305), CLAY, radius=94)
    canvas.shape("桌面 · 柔光", (x+55, y+12, width-110, 268), "#f1dfc4", radius=81)
    canvas.shape("桌面 · 前沿高光", (x+73, y+284, width-146, 8), "#f7e8d5", radius=4)
    return canvas.layers[first:]


def magnifier(canvas, x, y, size, start):
    first = len(canvas.layers)
    canvas.shape("放大镜 · 镜面", (x+9, y+9, size-18, size-18), PAPER, start, shape="ellipse", opacity=.16,
                 motion="iris", motion_duration=.3)
    canvas.shape("放大镜 · 轮廓", (x, y, size, size), TEAL, start, shape="ring", stroke_width=10,
                 motion="trace", motion_duration=.46)
    canvas.shape("放大镜 · 镜面反光", (x+19, y+19, size-38, size-38), PAPER, start+.13,
                 shape="arc", arc_start=208, arc_sweep=75, stroke_width=4, opacity=.74,
                 motion="trace", motion_duration=.38)
    canvas.shape("放大镜 · 手柄", (x+size*.81, y+size*.79, size*.53, size*.29), INK, start+.19,
                 shape="line", line_tilt=-74, stroke_width=17, motion="trace", motion_duration=.24)
    return canvas.layers[first:]


def conflict(seconds, slots):
    """Use the same speaker / response staging as newly generated lessons."""
    import character_motion
    import character_skills
    import narrative
    import paper_story

    parts = [LIMIT, "建议包一艘游艇"]
    row = {"title": "需求说清了，答案却跑偏", "start": 0, "end": seconds,
           "spoken": "安排团队活动。建议包一艘游艇。",
           "cues": [{"text": "安排团队活动。", "start": .25, "end": 1.8},
                    {"text": "建议包一艘游艇。", "start": 1.9, "end": 4.6}]}
    row["narrative"] = narrative.normalize({"actions": [
        {"kind": "request", "actor": "提问者", "target": "助手", "quote": "安排团队活动", "event": "提出预算"},
        {"kind": "react", "actor": "助手", "target": "提问者", "quote": "建议包一艘游艇", "event": "给出建议"},
    ]}, row["spoken"])
    actors = character_skills.narrative_cast(row, {}, {"cast": [
        {"role": "提问者", "personality": "谨慎", "beats": [{"event": 2, "face": "surprised", "action": "reject"}]},
        {"role": "助手", "personality": "活泼"}]})
    row["performers"] = [{**actor, "look": {**character_motion.profile({}), "form": form}}
                         for actor, form in zip(actors, ("prompt-key", "speech-bubble"))]
    shot = paper_story.stage(row, {"kind": "concept", "items": [{"label": v} for v in parts]},
                             narrative.clock(row), seconds, 0)
    ids = {group["id"]: f"hook-group-{i}" for i, group in enumerate(shot["groups"])}
    for group in shot["groups"]:
        group["id"] = ids[group["id"]]
    for i, layer in enumerate(shot["layers"]):
        layer.update(id=f"hook-layer-{i}", group=ids[layer["group"]])
        if layer.get("text") in parts:
            label = "关键条件" if layer["text"] == LIMIT else "跑偏的回答"
            slots.setdefault(label, []).append(layer["id"])
    return {**shot, "id": "hook", "name": "提出矛盾", "duration": seconds}


def accumulate(canvas):
    heading(canvas, "新的信息一张张堆上来")
    desk(canvas)
    original = note(canvas, "已知条件", "关键条件", LIMIT, (388, 416, 402, 157), PEACH, .31, "none", RUST)
    animate_layers(original, (589, 495), [
        Pose(.31, -52, -90, .91, -18, 0), Pose(.68, 9, 13, 1.054, 6, easing="out"),
        Pose(.95, rotation=-3), Pose(3.52, rotation=-3),
        Pose(3.86, -114, 37, .98, -16, easing="out"), Pose(4.14, -96, 28, .96, -8),
    ])
    map_card = note(canvas, "先加入的资料", "补充信息一", "场地路线", (855, 354, 310, 151), SAGE, 1.11, "none")
    animate_layers(map_card, (1010, 430), [
        Pose(1.11, 80, -116, .78, 14, 0), Pose(1.48, 23, -16, .97, 7, easing="out"),
        Pose(1.73, -8, 7, 1.045, -8), Pose(1.99, rotation=-5),
    ])
    agenda = note(canvas, "补充", "补充信息二", "活动安排", (1246, 417, 291, 151), LILAC, 2.05, "none")
    animate_layers(agenda, (1391, 493), [
        Pose(2.05, 114, 37, .79, 18, 0), Pose(2.44, -12, -11, 1.075, -3, easing="out"),
        Pose(2.73, rotation=4),
    ])
    first = len(canvas.layers)
    for i in range(3):
        canvas.shape("草案叠层", (791-i*9, 452+i*7, 361, 150), ("#ded5be", "#eae2ca", "#e9e2d2")[i],
                     2.95+i*.09, radius=14)
    note(canvas, "最新资料", "补充信息三", "方案草稿", (793, 456, 362, 152), PAPER, 3.12, "none")
    animate_layers(canvas.layers[first:], (974, 532), [
        Pose(2.95, 275, -104, .89, 14, 0), Pose(3.52, -27, 4, 1.02, -7, easing="out"),
        Pose(3.76, -48, 12, 1.045, -12), Pose(4.02, rotation=-3),
    ])
    canvas.text("拥挤提示", "关键条件被后来的材料挤到边上", (144, 848, 1632, 64), 42, RUST, 4.00,
                align="center", motion="reveal", replaceable=False)


def filter_history(canvas):
    heading(canvas, "第一种情况 · 关键条件没带进来")
    canvas.shape("历史卷页 · 纸背", (178, 341, 629, 418), "#d7dbcb", radius=30)
    canvas.shape("历史卷页 · 纸面", (163, 329, 630, 408), PAPER, radius=27)
    canvas.text("历史标签", "完整历史", (221, 369, 455, 60), 42, TEAL, .35, replaceable=False, motion="reveal")
    for i, width in enumerate((476, 520, 390)):
        canvas.shape("历史记录线", (221, 654+i*21, width, 4), "#d8dfd1", .43+i*.12,
                     motion="reveal", motion_duration=.51)
    old = note(canvas, "旧记录", "关键条件", LIMIT, (223, 449, 432, 166), PEACH, .53, "stamp", RUST)
    animate_layers(old, (439, 532), [
        Pose(.53, rotation=-3), Pose(4.01, rotation=-3), Pose(4.31, 0, -9, 1.055, -3, easing="out"),
        Pose(4.60, rotation=-3),
    ])
    canvas.shape("收件盒 · 后侧", (1251, 477, 477, 235), "#b1c9ba", .65, radius=26, motion="flip")
    canvas.shape("筛选路径", (711, 337, 898, 323), TEAL, 1.35, shape="arc", stroke_width=4,
                 arc_start=180, arc_sweep=180, opacity=.38, motion="trace", motion_duration=1.7)
    recent = note(canvas, "本次带入", "最近记录", "近期记录", (680, 379, 327, 160), "#ecf3e7", .92, "none")
    animate_layers(recent, (844, 459), [
        Pose(.92, -201, 43, .75, -11, 0), Pose(1.18, -110, 24, .91, -8),
        Pose(1.53, 0, 0, 1, 4), Pose(1.91, 0, 0, 1, 4),
        Pose(2.38, 251, -91, 1.025, -13), Pose(3.10, 624, 11, .93, 11, easing="out"),
        Pose(3.54, 645, 62, .86, 0, easing="in"), Pose(3.89, 643, 43, .90),
    ])
    front = len(canvas.layers)
    canvas.shape("收件盒 · 前沿", (1251, 612, 477, 126), SAGE, .65, radius=21, motion="rise")
    canvas.text("本轮标签", "本轮收到", (1276, 650, 427, 58), 44, INK, .71, align="center",
                replaceable=False, motion="reveal")
    animate_layers(canvas.layers[front:], (1489, 612), [
        Pose(0), Pose(3.41), Pose(3.58, 0, 13, 1.024, 0, easing="out"), Pose(3.88),
    ])
    canvas.link("仍留在历史区", (246, 603), (626, 603), RUST, 4.06, speed=.61, width=5)
    canvas.text("留在历史的说明", "这条条件停在历史里", (164, 816, 728, 64), 40, RUST, 4.36,
                motion="reveal", replaceable=False)


def scan_focus(canvas):
    heading(canvas, "第二种情况 · 带进来了，却漏看")
    table = desk(canvas, 196, 330, 1528)
    animate_layers(table, (960, 530), [Pose(0, 0, 26, .83), Pose(.85, 0, 0, 1.024, easing="out"), Pose(1.14)])
    condition = note(canvas, "关键条件", "关键条件", LIMIT, (325, 434, 420, 163), PEACH, .66, "stamp", RUST)
    animate_layers(condition, (535, 515), [
        Pose(.66, rotation=-4), Pose(3.88, rotation=-4),
        Pose(4.22, -16, -36, 1.14, 4, easing="out"), Pose(4.55, -14, -27, 1.115),
    ])
    for x, y, w, color, start, slot, value, rotation in (
            (790, 424, 326, SAGE, .98, "补充信息一", "场地路线", -3),
            (1188, 432, 344, LILAC, 1.20, "补充信息二", "活动安排", 5)):
        card = note(canvas, "资料", slot, value, (x, y, w, 170), color, start, "slide", MUTED)
        animate_layers(card, (x+w/2, y+85), [
            Pose(start, rotation=rotation), Pose(4.0, rotation=rotation),
            Pose(4.45, 19, 13, .96, rotation, .34),
        ])
    lens = magnifier(canvas, 1223, 395, 206, 1.69)
    animate_layers(lens, (1326, 498), [
        Pose(1.69, 95, -109, .77, 22, 0), Pose(2.11, 0, 0, 1, -8, easing="out"),
        Pose(2.48, 0, 0, 1, -8), Pose(2.95, -392, -38, .93, -14),
        Pose(3.32, -392, -38, .93, -14), Pose(4.01, -739, -118, 1.14, 7, easing="out"),
        Pose(4.39, -715, -116, 1.10, 2),
    ])
    canvas.link("重点复核 · 纸卡下划线", (351, 548), (706, 548), RUST, 4.40, speed=.65, width=7)
    canvas.text("聚焦提示", "可见的信息越多，越要对齐关注点", (144, 853, 1632, 62), 42, RUST, 4.80,
                align="center", motion="reveal", replaceable=False)


def summary_paper(canvas, start, row_times, checked_at):
    """Use the same editable summary at the end of one scene and the start of the next."""
    first = len(canvas.layers)
    entry = "rise" if start else "none"
    canvas.shape("摘要 · 深色纸影", (580, 329, 788, 467), "#d3cebb", start, radius=29, motion=entry)
    canvas.shape("摘要 · 主纸面", (566, 314, 788, 467), PAPER, start, radius=29, motion=entry)
    canvas.shape("摘要 · 顶部胶带", (847, 299, 225, 31), "#bdd2c1", start, radius=8, motion=entry)
    canvas.text("摘要标题", "任务摘要", (623, 353, 597, 82), 57, INK, start,
                weight=770, motion="reveal" if start else "none")
    for i, ((label, slot, content), at) in enumerate(zip(SUMMARY_ROWS, row_times)):
        y = 453+i*86
        motion = "reveal" if at else "none"
        canvas.text(label, label, (625, y, 160, 60), 39, TEAL, at, motion=motion, replaceable=False)
        canvas.text(slot, content, (805, y, 479, 63), 43, INK, at, motion=motion, weight=700)
    canvas.link("重要条件 · 检查线", (805, 596), (1281, 596), RUST, checked_at, speed=.55, width=6)
    if not checked_at:
        canvas.layers[-1]["motion"] = "none"
    mark_at = checked_at+.65 if checked_at else 0
    canvas.shape("已检查标记", (1241, 356, 58, 58), TEAL, mark_at, shape="check",
                 motion="trace" if checked_at else "none", motion_duration=.46, stroke_width=11)
    return canvas.layers[first:]


def summarize(canvas):
    heading(canvas, "核对之后，压成一张摘要")
    row_times = (1.89, 2.84, 3.74)
    summary_paper(canvas, .36, row_times, 4.30)
    for i, ((label, slot, content), arrive, color) in enumerate(zip(SUMMARY_ROWS, row_times, (SAGE, PEACH, LILAC))):
        y = 331+i*148
        sheet = note(canvas, label, slot, content, (149, y, 333, 138), color, .42+i*.21, "none")
        pivot = (315, y+69)
        settle = 83-i*62
        animate_layers(sheet, pivot, [
            Pose(.42+i*.21, -57, -26, .87, -15, 0), Pose(.79+i*.21, rotation=(-6, 4, -3)[i], easing="out"),
            Pose(arrive-.80, rotation=(-6, 4, -3)[i]),
            Pose(arrive-.48, 176, -51, .92, -13), Pose(arrive-.10, 522, settle, .68, 2, easing="out"),
            Pose(arrive+.10, 543, settle, .60, 0, 0),
        ])
        for part in sheet:
            part["end"] = arrive+.11


def handoff(canvas):
    heading(canvas, "把关键条件一起带到下一步")
    canvas.shape("接收区 · 纸影", (1163, 347, 574, 386), "#c9d4c7", 1.30, radius=39, motion="rise")
    canvas.shape("接收区 · 纸面", (1153, 330, 574, 386), "#e6eee2", 1.30, radius=39, motion="rise")
    canvas.text("接收标题", "本轮新输入", (1207, 370, 451, 76), 51, TEAL, 1.49,
                motion="reveal", replaceable=False)
    canvas.shape("交接路线", (783, 440, 710, 241), TEAL, 1.53, shape="arc", stroke_width=4,
                 arc_start=180, arc_sweep=180, motion="trace", motion_duration=1.12, opacity=.36)
    sheet = summary_paper(canvas, 0, (0, 0, 0), 0)
    animate_layers(sheet, (960, 548), [
        Pose(0), Pose(.43), Pose(1.09, -47, -31, .61, -7), Pose(1.42, -78, 43, .43, 5, 0, easing="in"),
    ])
    for part in sheet:
        part["end"] = 1.43
    first = len(canvas.layers)
    canvas.shape("信封 · 阴影", (651, 462, 472, 232), "#8b9a86", .92, radius=24, opacity=.32, motion="rise")
    canvas.shape("信封 · 封面", (640, 449, 472, 232), "#b7cfbf", .92, radius=24, motion="reveal",
                 motion_direction="up", motion_duration=.40)
    canvas.shape("信封 · 折页", (646, 452, 460, 133), "#d8e6d8", 1.15, shape="triangle", rotation=180,
                 motion="flip", motion_duration=.39)
    canvas.link("信封 · 折痕左", (651, 457), (876, 584), TEAL, 1.30, speed=.24, width=5)
    canvas.link("信封 · 折痕右", (876, 584), (1101, 457), TEAL, 1.30, speed=.24, width=5)
    canvas.text("封面", "已核对摘要", (700, 594, 352, 65), 46, INK, 1.31,
                align="center", replaceable=False, motion="reveal")
    animate_layers(canvas.layers[first:], (876, 565), [
        Pose(.92), Pose(1.52), Pose(1.73, -49, 20, .94, -13),
        Pose(2.22, 251, -100, 1.025, 13), Pose(2.64, 595, -13, .89, 5, easing="out"),
        Pose(2.91, 564, 11, .86), Pose(3.10, 564, 11, .86), Pose(3.54, 572, 63, .78, 0, .32),
    ])
    received = note(canvas, "接收条件", "关键条件", LIMIT, (1252, 471, 377, 179), PEACH, 2.97, "none", RUST)
    animate_layers(received, (1441, 560), [
        Pose(2.97, 0, 89, .73, -8, 0), Pose(3.42, -13, -34, 1.07, 4, easing="out"),
        Pose(3.72, rotation=-2),
    ])
    canvas.shape("交接确认勾", (1621, 371, 54, 54), TEAL, 3.58, shape="check", stroke_width=11,
                 motion="trace", motion_duration=.43)
    canvas.text("结论", "先把关键信息放回手边，再继续任务", (144, 830, 1632, 77), 51, TEAL, 3.65,
                align="center", motion="reveal", weight=760)


@lru_cache(maxsize=1)
def source():
    slots = {}
    scenes = [conflict(4.8, slots)]
    for prefix, label, seconds, draw in (
            ("desk", "积累与挤出", 6.3, accumulate),
            ("filter", "区分历史与本轮", 6.6, filter_history), ("focus", "扫视与校准", 6.6, scan_focus),
            ("summary", "压缩并核对", 6.8, summarize), ("handoff", "交接与回扣", 5.2, handoff)):
        canvas = Canvas(label, seconds)
        draw(canvas)
        shot = canvas.project()["scenes"][0]
        root = prefix+"-layers"
        groups = {"motion": {"id": root, "name": label}}
        shot.update(id=prefix, bg=BACKGROUND)
        for layer in shot["layers"]:
            group = layer["group"]
            if group not in groups:
                groups[group] = {"id": f"{prefix}-group-{group}", "name": layer["name"].split(" · ", 1)[0], "parent": root}
            if layer["id"] in canvas.text_fields:
                slots.setdefault(layer["name"], []).append(prefix+"-"+layer["id"])
            layer.update(id=prefix+"-"+layer["id"], group=groups[group]["id"])
        shot["groups"] = list(groups.values())
        scenes.append(shot)
    project = m.normalize_project({"name": TITLE, "ratio": "16:9", "scenes": scenes}, {})
    return {"project": project, "text_slots": [{"label": label, "layers": layers} for label, layers in slots.items()]}


def template(folder):
    return {"id": ID, "folder": folder, "title": TITLE, "animated": True,
            "video_template": True, "category": "角色动画",
            "description": "随旁白安排角色问答、动笔、路径推演、查证和交接。可从项目资产库选角，在时间线调整朝向。", **deepcopy(source())}


def video_frame(headline, seconds, *, use_desk=True):
    canvas = Canvas(headline, seconds)
    heading(canvas, headline)
    canvas.layers[-1]["template_field"] = "title"
    if use_desk:
        table = desk(canvas, 186, 307, 1548)
        for item in table:
            item["y"] = 307 + (item["y"] - 307) * 1.42
            item["h"] *= 1.42
    else:
        canvas.shape("纸面纹理", (126, 302, 1668, 507), PAPER, opacity=.58, radius=38)
    group = m.uid()
    for item in canvas.layers:
        item.update(id=m.uid(), group=group)
    name = "桌面与标题" if use_desk else "纸面与标题"
    area = (249, 354, 1671, 714) if use_desk else (184, 340, 1736, 765)
    return {"bg": BACKGROUND, "layers": canvas.layers, "groups": [{"id": group, "name": name}]}, area
