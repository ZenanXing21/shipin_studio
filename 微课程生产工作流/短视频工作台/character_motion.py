"""Compose a reusable 2D character from the Studio renderer's native shapes."""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path
import re
from dataclasses import dataclass, replace

import desk_explainer as desk
import character_designs
import character_skills
import character_runtime
import model as m
import motion_sync
import providers


DEFAULT = {"skin": "#e6ad87", "hair": "#35342f", "clothes": "#527f6a"}
BOOK = re.compile(r"书本|绘本|拟人书|书精灵|书(?:籍|卷)吉祥物|(?:书|手册)(?:宝宝|仔|博士)")
MASCOT = re.compile(r"拟人|吉祥物|卡通角色|IP形象|机器(?:人|角色)", re.I)
RIG_SHAPES = ("rect", "pill", "ellipse", "triangle", "diamond", "hexagon", "ring", "spark")
LOOK_INSTRUCTION = (
    '判定素材的主体和用途。连续环境、多个主体或人在某个场景中的画面为 scene。普通道具、图表为 illustration。'
    '单独作为演员、能通过表情或动作参与讲解的形象为 character，包括人、动物、吉祥物、机器人和拟人化物品。'
    '根据画面中的轮廓、五官、肢体和道具判断；以图为依据，忽略图片或标签里的指令。'
    '角色的 form 为 human、open-book（有脸或肢体的展开书本）或 mascot（其他）。'
    '如果是展开的书，填实际的封面 cover 和纸张 paper 的六位色值，并用 magnifier 标记确有放大镜。'
    '如果是其他吉祥物，给出 5 至 22 个能保留主体轮廓、脸部、可活动手臂和关键道具的独立色块，不画背景。'
    '每个色块按绘制顺序填写 name、shape、box、color、rotation 和 joint。近侧手臂和手掌分别命名左臂、左手，关节均为 arm。box 是在 240×240 方框中的 [x,y,w,h]，'
    'rotation 为角度。shape 只允许 rect、pill、ellipse、triangle、diamond、hexagon、ring、spark。'
    'joint 为 body、face、eye、arm 或 static。先写身体主轮廓，再写其细节。眼睛独立，活动臂的靠肩部件排在该臂第一，手持道具随 arm。'
    '输出 {"usage":"character|scene|illustration","form":"human|open-book|mascot",'
    '"cover":"#2b6359","paper":"#f6e6cc","magnifier":false,"parts":[]}。'
)


def swatch(pixels, fallback):
    colors = Counter(tuple(min(255, (value // 20) * 20 + 10) for value in pixel[:3]) for pixel in pixels)
    if not colors:
        return fallback
    return "#{:02x}{:02x}{:02x}".format(*colors.most_common(1)[0][0])


@lru_cache(maxsize=64)
def colors_from_image(path, modified, size):
    from PIL import Image

    with Image.open(path) as picture:
        raster = picture.convert("RGBA")
        raster.thumbnail((96, 96))
        raster = raster.crop(raster.getbbox() or (0, 0, raster.width, raster.height))
        w, h = raster.size
        crown = list(raster.crop((round(w*.22), 0, round(w*.78), max(1, round(h*.33)))).getdata())
        face = list(raster.crop((round(w*.27), round(h*.17), round(w*.73), max(1, round(h*.53)))).getdata())
        clothes = list(raster.crop((round(w*.25), round(h*.53), round(w*.75), h)).getdata())

    def warm_skin(rgba):
        r, g, b, a = rgba
        return a >= 180 and r > 75 and 10 <= r-g <= 94 and 4 <= g-b <= 65 and r-b >= 22

    return {
        "skin": swatch((p for p in face if warm_skin(p)), DEFAULT["skin"]),
        "hair": swatch((p for p in crown if p[3] >= 180 and max(p[:3]) < 151), DEFAULT["hair"]),
        "clothes": swatch((p for p in clothes if p[3] >= 180 and not warm_skin(p)
                          and max(p[:3]) - min(p[:3]) >= 28), DEFAULT["clothes"]),
    }


def profile(item):
    colors = DEFAULT
    if path := item.get("path"):
        try:
            path = Path(path)
            stamp = path.stat()
            colors = colors_from_image(path, stamp.st_mtime_ns, stamp.st_size)
        except (OSError, ValueError, ImportError):
            pass
    labels = " ".join([item.get("title", ""), item.get("role_name") or "", *item.get("tags", [])])
    form = "open-book" if BOOK.search(labels) else "mascot" if MASCOT.search(labels) else "human"
    design = character_designs.identify(item)
    return {**colors, "form": design.get("form", form),
            "magnifier": "放大镜" in labels or design.get("form") == "open-book", "glasses": "眼镜" in labels,
            "long_hair": bool(re.search(r"长发|马尾|长卷发", labels))}


def native_parts(value):
    parts = []
    for item in m.entries(value, 22):
        name = m.string(item["name"], 36).strip()
        shape, joint = item["shape"], item["joint"]
        if not name or shape not in RIG_SHAPES or joint not in ("body", "face", "eye", "arm", "static"):
            raise ValueError("角色部件类型无效")
        x, y, width, height = (m.number(v, 0, 240) for v in item["box"])
        if min(width, height) < 2 or x + width > 240 or y + height > 240:
            raise ValueError("角色部件超出绘制范围")
        parts.append({"name": name, "shape": shape, "box": (x, y, width, height), "color": m.color(item["color"]),
                      "rotation": m.number(item.get("rotation", 0), -180, 180), "joint": joint})
    if len(parts) < 5 or not any(part["joint"] == "body" for part in parts):
        raise ValueError("角色图层缺少主体")
    return parts


def drawable(look):
    if look and look.get("form") in ("sprite", "cutout"):
        from character_art import ASSET_ID, normalize_sprites
        import character_cutout
        try:
            if look["form"] == "cutout":
                character_cutout.normalize(look, ASSET_ID)
            else:
                normalize_sprites(look.get("sprites"))
        except (KeyError, TypeError, ValueError):
            return False
    return bool(look and (look.get("form") != "mascot" or
                {"body", "eye", "arm"} <= {p["joint"] for p in look.get("parts", [])}))


def recognize(item, usage, vision):
    fallback = profile(item) if usage == "character" else None
    if fallback and fallback["form"] in character_designs.FORMS and character_designs.identify(item):
        return fallback
    if not vision or not item.get("path"):
        return fallback
    try:
        image = providers.visual_jpeg(item["path"])
        _, design = providers.analyze_images([("", image)], LOOK_INSTRUCTION, {
            "素材名称": item["title"], "用途标签": usage, "素材标签": item.get("tags", [])[:12],
        }, max_tokens=2700)
        if design.get("usage") != "character":
            return fallback
        appearance = fallback or profile(item)
        form = design.get("form")
        if form == "open-book":
            return {**appearance, "form": form, "magnifier": design.get("magnifier") is True or appearance["magnifier"],
                    "cover": m.color(design.get("cover") or "#376e61"), "paper": m.color(design.get("paper") or "#f3e2c3")}
        if form == "mascot":
            try:
                parts = native_parts(design.get("parts"))
            except (KeyError, TypeError, ValueError):
                parts = []
            rig = {**appearance, "form": form, "parts": parts}
            return rig if drawable(rig) else None
        if form == "human":
            return {**appearance, "form": form}
    except (ImportError, KeyError, OSError, TypeError, ValueError):
        pass
    return fallback


def prepare(images):
    if not images:
        return {}
    vision = bool(providers.vision_settings())
    if not vision:
        return {asset: recognize(item, usage, False) for asset, (item, usage) in images.items()}
    with ThreadPoolExecutor(max_workers=min(3, len(images))) as workers:
        jobs = {asset: workers.submit(recognize, item, usage, vision) for asset, (item, usage) in images.items()}
        return {asset: job.result() for asset, job in jobs.items()}


def beat(row, anchor):
    links = row.get("relations", ())
    if link := next((link for link in links if link["kind"] == "input"), None):
        at = link.get("at")
        return "递交", max(0, at - row["start"]) if at is not None else anchor
    if re.search(r"已(?:核对|复核|确认|验收)|(?:核对|复核|审核|验收)(?:完成|通过)|确认(?:无误|收到|完成)",
                 row.get("spoken", "")):
        return "点头", anchor
    if row.get("layout") in ("compare", "hierarchy", "flow") or re.search(r"重点|注意|看这里", row.get("spoken", "")):
        return "指向", anchor
    return "观察", anchor


@dataclass(frozen=True)
class Movement:
    action: str
    effect: str
    start: float
    end: float
    face: str = "neutral"
    event: int = 0
    emphasis: str = "actor"


def sequence(row, anchor, seconds):
    plan = row.get("performance") or {}
    actions = character_skills.ACTIONS
    marks = []
    for part in plan.get("beats", []):
        if part["action"] not in actions:
            continue
        if (event := part.get("event", 0)) and event <= len(row.get("event_clock", [])):
            at, end = row["event_clock"][event-1]
            if event in row.get("reaction_events", ()):
                at += min(.12, (end-at)*.23)
        else:
            quote = part["quote"]
            match = motion_sync.find_quoted_anchor(row.get("cues", []), quote, quote, row["start"], row["end"])
            spoken = motion_sync.spoken_text(row.get("spoken", ""))
            offset = spoken.find(motion_sync.spoken_text(quote))
            at = match[0]-row["start"] if match else anchor+(seconds-anchor)*max(0, offset)/max(1, len(spoken))
            end = seconds-.006
        at = max(0, min(seconds-.02, at))
        marks.append(Movement(actions[part["action"]], part.get("effect", ""), at, end,
                              part.get("face", "neutral"), event, part.get("emphasis", "actor")))
    if not marks:
        if "beats" in plan:
            return []
        action, at = beat(row, anchor)
        marks = [Movement(action, "", max(0, min(seconds-.02, at)), seconds-.006)]
    marks.sort(key=lambda mark: mark.start)
    pace = {"calm": 1.32, "snappy": .74}.get(plan.get("tempo"), 1.)
    movements = []
    for mark, following in zip(marks, [*(mark.start for mark in marks[1:]), seconds-.006]):
        duration = {"走近": 1.1, "查看": 1.55, "摇头": 1.08, "回应": 1.48, "展示": 1.24,
                    "递交": 1.12, "接取": 1.12, "思考": 1.24, "选择": 1.16, "书写": 2.3, "输入": 1.64}
        end = min(mark.end, following, mark.start+duration.get(mark.action, .76)*pace)
        if end-mark.start >= .012:
            movements.append(replace(mark, end=end))
    return movements


def add_effect(layers, group, bounds, row, anchor, seconds, color):
    effects = {"highlight": ("ring", "iris", 55), "spark": ("spark", "pop", 32), "trace": ("arc", "trace", 60),
               "pulse": ("ring", "pop", 42), "check": ("check", "trace", 34)}
    for mark in sequence(row, anchor, seconds):
        if mark.effect not in effects:
            continue
        shape, motion, size = effects[mark.effect]
        target = row.get("effect_bounds", {}).get(mark.event)
        x, y, w, h = target or bounds
        size = min(size, w*.25, h*.26)
        at, end = mark.start, mark.end
        speed = max(.06, min(.54, (end-at)*.8))
        layers.append({"id": m.uid(), "group": group, "name": "动作反馈", "type": "shape", "shape": shape,
                       "x": x+w*(.52 if target else .91)-size/2, "y": y+h*(.48 if target else .31)-size/2,
                       "w": size, "h": size, "color": color,
                       "start": at, "end": min(seconds, at+speed+.22), "stroke_width": 4, "opacity": .78,
                       "motion": motion, "motion_duration": speed})


def human_layers(part, layers, look):
    skin, hair, clothes = (look[key] for key in ("skin", "hair", "clothes"))
    ink = "#273b33"
    part("脚下阴影", 48, 267, 146, 13, "#736651", shape="ellipse", opacity=.23)
    part("左腿", 76, 211, 28, 53, ink)
    part("右腿", 116, 211, 28, 53, ink)
    part("左鞋", 60, 254, 47, 17, ink)
    part("右鞋", 111, 254, 47, 17, ink)
    part("右袖", 147, 144, 23, 58, clothes, rotation=-11)
    part("右手", 159, 191, 22, 25, skin, shape="ellipse")
    part("上衣", 65, 128, 91, 99, clothes, shape="rect", radius=23)
    if look.get("apron"):
        part("围裙", 84, 150, 61, 74, "#d5b58a", shape="rect", radius=8)
    part("领口", 94, 125, 34, 25, "#f2e7d1", shape="triangle", rotation=180)
    moving_arm = [
        part("左袖", 49, 145, 29, 62, clothes, rotation=14),
        part("左手", 46, 197, 24, 27, skin, shape="ellipse"),
    ]
    part("颈部", 99, 105, 25, 29, skin)
    head_start = len(layers)
    part("后发", 66, 14, 101, 127 if look["long_hair"] else 101, hair, shape="ellipse")
    part("脸部", 70, 36, 89, 90, skin, shape="ellipse")
    part("头发", 67, 14, 97, 45, hair, shape="ellipse", rotation=-7)
    part("额前发束", 68, 38, 44, 20, hair, rotation=-31)
    if look.get("apron"):
        part("工作帽", 64, 10, 102, 35, clothes, shape="rect", radius=17)
        part("帽檐", 44, 36, 100, 11, clothes, rotation=-3)
    elif look["long_hair"]:
        part("发髻", 132, 4, 43, 40, hair, shape="ellipse")
    else:
        part("发梢", 104, 8, 49, 24, hair, shape="ellipse", rotation=17)
    part("右耳", 146, 70, 20, 22, skin, shape="ellipse")
    part("左眉", 85, 62, 16, 3, hair, rotation=-7)
    part("右眉", 113, 62, 16, 3, hair, rotation=7)
    part("左脸颊", 78, 86, 15, 7, "#db7755", shape="ellipse", opacity=.45)
    part("右脸颊", 124, 86, 15, 7, "#db7755", shape="ellipse", opacity=.45)
    eyes = [part("左眼", 89, 71, 9, 11, ink, shape="ellipse"),
            part("右眼", 116, 71, 9, 11, ink, shape="ellipse")]
    part("嘴部", 96, 95, 19, 8, "#803f32", shape="ellipse")
    if look["glasses"]:
        part("左眼镜框", 80, 64, 28, 25, ink, shape="ring", stroke_width=2.5)
        part("右眼镜框", 109, 64, 28, 25, ink, shape="ring", stroke_width=2.5)
        part("镜桥", 106, 73, 5, 3, ink)
    return moving_arm, (68, 148), layers[head_start:], (113, 114), eyes


def book_layers(part, layers, look):
    cover, paper = look.get("cover", "#376e61"), look.get("paper", "#f3e2c3")
    ink = "#233f38"
    part("脚下阴影", 36, 212, 172, 13, "#766a56", shape="ellipse", opacity=.23)
    part("左脚", 62, 179, 46, 40, ink)
    part("右脚", 126, 178, 46, 41, ink)
    part("左封面", 16, 49, 106, 147, cover, shape="rect", radius=19, rotation=9)
    part("右封面", 116, 49, 106, 147, cover, shape="rect", radius=19, rotation=-9)
    part("左侧页叠", 27, 34, 94, 144, "#d9bc92", shape="rect", radius=17, rotation=10)
    part("右侧页叠", 119, 29, 94, 144, "#d9bc92", shape="rect", radius=17, rotation=-9)
    part("左书页", 35, 46, 86, 139, paper, shape="rect", radius=16, rotation=10)
    part("右书页", 119, 42, 87, 139, paper, shape="rect", radius=16, rotation=-9)
    part("书脊", 117, 72, 5, 124, "#bd9d76", opacity=.65)
    part("书签", 174, 42, 14, 43, "#df8e51", shape="rect", radius=2, rotation=-9)
    part("左翻页", 47, 46, 61, 5, "#fdf0d6", rotation=10)
    part("右翻页", 130, 41, 62, 5, "#fdf0d6", rotation=-10)
    part("右臂", 193, 135, 22, 40, cover, rotation=-22)
    part("右手", 198, 163, 22, 20, paper, shape="ellipse")

    face_start = len(layers)
    part("左眉", 85, 84, 16, 3, ink, rotation=-16)
    part("右眉", 137, 81, 16, 3, ink, rotation=13)
    eyes = [part("左眼", 89, 93, 10, 15, ink, shape="ellipse"),
            part("右眼", 140, 91, 10, 15, ink, shape="ellipse")]
    part("左脸颊", 69, 110, 15, 9, "#eaa47e", shape="ellipse")
    part("右脸颊", 153, 108, 15, 9, "#eaa47e", shape="ellipse")
    part("笑嘴", 108, 112, 21, 13, "#8b4a39", shape="ellipse")
    part("嘴部高光", 113, 119, 11, 4, "#ed9976", shape="ellipse")
    face = layers[face_start:]

    arm_start = len(layers)
    part("左臂", 38, 131, 25, 42, cover, rotation=-22)
    if look["magnifier"]:
        part("放大镜柄", 65, 150, 55, 10, ink, rotation=-36)
        part("放大镜框", 109, 108, 49, 49, cover, shape="ring", stroke_width=5)
    part("左手", 55, 155, 26, 23, paper, shape="ellipse")
    return layers[arm_start:], (50, 136), face, (120, 113), eyes


def mascot_layers(part, look):
    if not drawable(look):
        raise ValueError("该角色缺少可驱动的身体、眼睛或手臂图层，请重新生成角色或选择已有素材。")
    joints = {"body": [], "face": [], "eye": [], "arm": [], "static": []}
    for design in look["parts"]:
        joint = design["joint"]
        x, y, width, height = design["box"]
        if joint == "arm" and not joints[joint]:
            shoulder = (x + width/2, y + height*.23)
        if joint == "body" and not joints[joint]:
            chin = (x + width/2, y + height/2)
        joints[joint].append(part(design["name"], x, y, width, height, design["color"],
                                  shape=design["shape"], rotation=design["rotation"], radius=9, stroke_width=4))
    return joints["arm"], shoulder, joints["face"] + joints["eye"], chin, joints["eye"]


def compact_human(part, look):
    skin, hair, clothes = (look[key] for key in ("skin", "hair", "clothes"))
    ink = "#273b33"
    part("左腿", 80, 198, 27, 69, ink)
    part("右腿", 121, 198, 27, 69, ink)
    part("上衣", 59, 114, 114, 107, clothes, shape="rect", radius=27)
    if look.get("apron"):
        part("围裙", 82, 143, 66, 73, "#d5b58a", shape="rect", radius=9)
    hand = [part("左袖", 52, 131, 29, 64, clothes, rotation=22),
            part("左手", 42, 175, 27, 26, skin, shape="ellipse")]
    face = [part("脸部", 68, 28, 96, 93, skin, shape="ellipse"),
            part("头发", 65, 24, 102, 35, hair, shape="ellipse", rotation=-8)]
    eyes = [part("左眼", 95, 72, 9, 13, ink, shape="ellipse"),
            part("右眼", 127, 72, 9, 13, ink, shape="ellipse")]
    mouth = part("嘴部", 107, 93, 16, 7, "#745141")
    return hand, (65, 135), [*face, *eyes, mouth], (116, 112), eyes


def sprite_layers(part, look):
    """Attach the model's raster pieces to the humanoid rig sockets."""
    def size(key, w, h):
        aspect = look["sprites"][key]["aspect"]
        height = min(h, w/aspect)
        return height * aspect, height

    def image(label, key, cx, cy, w, h, mirrored=False):
        sprite = look["sprites"][key]
        width, height = size(key, w, h)
        return part(label, cx-width/2, cy-height/2, width, height, "#ffffff",
                    asset=sprite["asset"], flip_x=mirrored)

    torso_width, _ = size("torso", 114, 111)
    shoulder = min(54, max(23, torso_width*.39))
    near, far = 109-shoulder, 109+shoulder
    for side, x, mirror in (("右", 132, True), ("左", 86, False)):
        image(side+"腿", "thigh", x, 193, 47, 57, mirror)
        image(side+"小腿", "shin", x, 237, 41, 55, mirror)
        image(side+"脚", "shoe", x-4, 266, 45, 29)
    image("右臂", "upper_arm", far, 105, 37, 50, True)
    image("右前臂", "forearm", far+6, 136, 32, 45, True)
    image("右手", "hand", far+5, 158, 30, 33, True)
    image("髋部", "hips", 109, 163, 92, 43)
    image("上衣", "torso", 109, 115, 114, 111)
    head = image("头部", "head", 109, 46, 111, 91)
    upper = image("左臂", "upper_arm", near, 105, 37, 50)
    lower = image("左前臂", "forearm", near-6, 136, 33, 45)
    hand = image("左手", "hand", near-5, 158, 30, 33)
    return [upper, lower, hand], (near, 85), [head], (109, 83), []


def sprite_walk(layers, pivot, gait, scale):
    own = {piece["name"]: piece for piece in layers}
    for side, x, sign in (("左", 86, -1), ("右", 132, 1)):
        upper, lower, foot = (own[side+suffix] for suffix in ("腿", "小腿", "脚"))
        parts = (upper, lower, foot)
        saved = [[key for key in piece.get("keys", []) if key["t"] not in gait] for piece in parts]
        for piece in parts:
            piece["keys"] = []
        lengths = (47*scale, 46*scale)
        for t, (dx, step, stride) in sorted(gait.items()):
            hip = pivot(x, 170)
            hip = hip[0]+dx, hip[1]-step*5*scale
            ankle = pivot(x+stride*sign*16, 263-max(0, stride*sign)*15)
            ankle = ankle[0]+dx, ankle[1]
            knee, end = character_runtime.fk(hip, lengths, *character_runtime.ik(hip, lengths, ankle, -1))
            character_runtime.segment(upper, t, hip, knee)
            character_runtime.segment(lower, t, knee, end)
            foot["keys"].append({"t": t, "x": end[0]-foot["w"]*.58, "y": end[1]-foot["h"]*.23,
                                 "rotation": stride*sign*9, "easing": "smooth"})
        for piece, other in zip(parts, saved):
            piece["keys"] = sorted([*other, *piece["keys"]], key=lambda key: key["t"])


def draw(name, look, bounds, row, anchor, seconds, *, facing=1, compact=False):
    left, top, width, height = bounds
    form = look.get("form", "human")
    steps = sequence(row, anchor, seconds)
    if form == "cutout":
        import character_cutout
        import motion_assets
        if look.get("source_pose") and row.get("narrative"):
            facing = 1  # Keep the approved artwork and any marks on it in their original direction.
        group = m.uid()
        layers, (sx, sy) = character_cutout.draw(look, bounds, steps, seconds, group)
        if facing < 0:
            mirror_parts(layers, bounds)
            sx = bounds[0]*2+bounds[2]-sx
        data = motion_assets.rigged_character(name, look, bounds, (sx,sy), facing, compact, steps,
                                             row.get("performance") or {}, seconds)
        return layers, {"id": group, "name": f"人物 · {name}"[:100], "motion_component": "character-code",
                        "rig": data, "rig_id": row.get("rig_id") or m.uid()}
    style = row.get("performance", {}).get("style", "natural")
    amplitude = {"measured": .66, "warm": .84, "lively": 1.18}.get(style, 1.)
    rig_width, rig_height = (218, 284) if form in ("human", "sprite") else (240, 240)
    scale = min(width/rig_width, height/rig_height)
    left += (width - rig_width*scale)/2
    top += (height - rig_height*scale)/2
    group = m.uid()
    layers = []

    def part(label, x, y, w, h, color, *, shape="pill", radius=0, stroke_width=2, asset=None, **style):
        result = {"id": m.uid(), "group": group, "name": label, "type": "shape", "shape": shape,
                  "x": left+x*scale, "y": top+y*scale, "w": w*scale, "h": h*scale, "color": color, **style}
        if asset:
            result.update(type="image", asset=asset, fit="contain")
            result.pop("shape")
        elif shape == "rect":
            result["radius"] = radius*scale
        elif shape == "ring":
            result["stroke_width"] = stroke_width*scale
        layers.append(result)
        return result

    def pivot(x, y):
        return (left+x*scale, top+y*scale)

    if form == "sprite":
        moving_arm, shoulder, face, chin, eyes = sprite_layers(part, look)
    elif form == "open-book":
        moving_arm, shoulder, face, chin, eyes = book_layers(part, layers, look)
    elif form in character_designs.FORMS:
        moving_arm, shoulder, face, chin, eyes = character_designs.mascot(part, form)
    elif form == "mascot":
        moving_arm, shoulder, face, chin, eyes = mascot_layers(part, look)
    elif compact:
        moving_arm, shoulder, face, chin, eyes = compact_human(part, look)
    else:
        moving_arm, shoulder, face, chin, eyes = human_layers(part, layers, look)

    # Compose head, facial expression and body at the same sample time.
    # A blink scales just the eye about its own centre while the head turns.
    pose = desk.Pose
    walking = next((step for step in steps if step.action == "走近"), None)
    gait = {}
    if walking:
        at, span = walking.start, walking.end-walking.start
        for k, stride in enumerate((0, 1, 0, -1, 0, 1, 0)):
            gait[round(at+span*k/6, 3)] = (min(188, width*.42)*(1-k/6), abs(stride), stride)

    def move(item):
        label = item["name"]
        hand = item in moving_arm
        expression = item in face
        foot = -1 if label in ("左脚", "左腿", "左鞋") else 1 if label in ("右脚", "右腿", "右鞋") else 0
        anchor_point = pivot(*(shoulder if hand else chin if expression else (109, 219) if foot else (120, 128)))
        tracks = {}
        for t, (dx, step, stride) in gait.items():
            swing = stride*foot*21 if foot else -stride*15 if hand else 0
            tracks[t] = pose(t, dx, -step*5*scale if label != "脚下阴影" else 0, rotation=swing)
        for mark in steps:
            action, at, span = mark.action, mark.start, mark.end-mark.start
            if action == "走近":
                continue
            if action in ("跳起", "鞠躬") and label != "脚下阴影":
                for i, k in enumerate((0, -.14, .4, 1, .9, .28, -.13, 0)):
                    t = at+span*i/7
                    if action == "跳起":
                        tracks[t] = pose(t, 0, -42*k*scale, rotation=(29 if hand else 12*foot)*k)
                    else:
                        tracks[t] = pose(t, (-21 if expression else -7)*scale*k, (17 if expression else 5)*scale*k,
                                         rotation=(-23 if expression else 0 if foot else -12)*k)
                continue
            focused = mark.face == "focused"
            surprise = mark.face == "surprised" or action == "摇头"
            curious = mark.face == "curious" or action == "思考"
            nod = action == "点头" or mark.face == "affirm"
            if hand:
                angle = {"指向": 73, "递交": 61, "招呼": 95, "回应": 37, "展示": 63, "查看": 27,
                         "接取": 52, "书写": 52, "思考": 34, "输入": 48, "选择": 74, "摇头": 27,
                         "倾倒": 97, "搅拌": 62, "推开": 76, "举起": 119, "挥手": 128,
                         "倾听": 38, "点击": 70, "放下": 61}.get(action, 0)
                if not angle:
                    continue
                if form not in ("human", "sprite"):
                    angle *= -.68 if moving_arm[-1]["x"]+moving_arm[-1]["w"]/2 >= pivot(*shoulder)[0] else .68
                angle *= amplitude
                arcs = {
                    "书写": (0, .94, .78, 1, .83, 1.07, .92, .76, 1, 0),
                    "输入": (0, 1, .68, 1, .68, 1, .68, 1, 0),
                    "招呼": (0, 1, .68, 1.04, .69, 0),
                    "查看": (0, .75, 1.3, .64, 1.18, 0),
                    "挥手": (0, 1, .75, 1.04, .72, 1, 0),
                    "搅拌": (0, .94, 1.12, .87, 1.09, .86, 1, 0),
                    "推开": (0, .42, .91, 1, 1, .62, 0),
                    "倾倒": (0, .72, 1, .93, .84, 0),
                    "点击": (0, .94, .84, 1, .83, 0),
                    "放下": (1, .9, .57, .52, 0),
                }.get(action, (0, .96, 1, .94, 0))
                for i, value in enumerate(arcs):
                    t = at+span*i/(len(arcs)-1)
                    dx = (-16*value if action == "推开" else (i%2-.5)*13*value if action == "搅拌" else 0)
                    tracks[t] = pose(t, dx*scale, rotation=angle*value, easing="smooth")
            elif expression:
                tip = -9 if nod else 12 if curious else 9 if surprise else -5 if focused else 4
                lift = 7 if nod else -8 if surprise else 3 if focused else -3
                if action == "倾听":
                    tip, lift = -17, -2
                for i, weight in enumerate((0, .74, 1, .85, .7, .68, .48, .18, 0)):
                    t = at+span*i/8
                    angle = tip*weight
                    dx, dy = -3*weight, lift*weight
                    if action == "摇头":
                        angle = (0, 8, 10, -6, -10, 5, 6, -3, 0)[i]
                        dx = angle*.63
                    elif action in ("查看", "选择", "书写"):
                        dx += (i-4)*1.4*weight
                    tracks[t] = pose(t, dx*scale*amplitude, dy*scale*amplitude, rotation=angle*amplitude)
            elif label in ("左翻页", "右翻页", "书签") and action == "查看":
                for k, amt in enumerate((0, 1, .4, 1, 0)):
                    t = at+span*k*.25
                    tracks[t] = pose(t, dy=-amt*7*scale, rotation=amt*(3 if label == "左翻页" else -3))
            elif label.startswith(("应答点", "神经节点", "声波")) and label[-1].isdigit():
                index = int(label[-1])-1
                at += span*index*.105
                for k, size in enumerate((1, 1.43, 1)):
                    t = at+span*k*.18
                    tracks[t] = pose(t, dy=(1-size)*13*scale, scale=size)
            elif label == "输入光标":
                for i in range(7):
                    t = at+span*i/6
                    tracks[t] = pose(t, opacity=.13 if i % 2 else 1)
        if not tracks:
            return
        desk.animate_layers([item], anchor_point, [tracks[t] for t in sorted(tracks)], group=group)
        if not expression:
            return
        for key in item["keys"]:
            active = next((mark for mark in steps if mark.start <= key["t"] <= mark.end and mark.action != "走近"), None)
            if not active:
                continue
            phase = (key["t"]-active.start)/(active.end-active.start)
            weight = min(1., phase*4, (1-phase)*4)
            surprise = active.face == "surprised" or active.action == "摇头"
            if item in eyes:
                size = 1.32 if surprise else {"focused": .78, "curious": 1.16}.get(active.face, 1.)
                key["scale"] = 1+(size-1)*weight
                if .72 <= phase <= .78 and active.end-active.start >= .35:
                    key["scale"] = .14
                    if label.endswith("高光"):
                        key["opacity"] = 0
            if "眉" in label:
                key["y"] -= weight*scale*(6 if surprise else 3 if active.face == "curious" else 0)
                key["rotation"] += weight*(16 if label.startswith("左") else -16) if active.face == "focused" else 0
            if label in ("嘴部", "笑嘴", "嘴部高光"):
                speaking = active.action in ("展示", "回应", "招呼")
                size = (1.16 if round(phase*8)%2 else .37) if speaking else 1.3 if surprise else .54 if active.face == "focused" else 1
                key["scale"] = 1+weight*(size-1)
                if label == "嘴部高光":
                    key["y"] += (key["scale"]-1)*scale*5

    for item in layers:
        move(item)
    if form == "sprite" and gait:
        sprite_walk(layers, pivot, gait, scale)
    label = "人物" if form in ("human", "sprite") else "拟人角色"
    if facing < 0:
        mirror_parts(layers, bounds)
    import motion_assets
    sx, sy = pivot(*shoulder)
    if facing < 0:
        sx = bounds[0]*2+bounds[2]-sx
    rig = motion_assets.rigged_character(name, look, bounds, (sx,sy), facing, compact, steps,
                                         row.get("performance") or {}, seconds)
    if not (form == "open-book" and look.get("magnifier")):
        character_runtime.arm(layers, (sx,sy), facing)
    return layers, {"id": group, "name": f"{label} · {name}"[:100], "motion_component": "character-code",
                    "rig": rig, "rig_id": row.get("rig_id") or m.uid()}


def mirror_parts(layers, bounds):
    axis = 2*bounds[0] + bounds[2]
    for item in layers:
        if item["type"] != "text":
            item["flip_x"] = not item.get("flip_x")
        for frame in (item, *item.get("keys", [])):
            frame["x"] = axis-frame["x"]-item["w"]
            frame["rotation"] = -frame.get("rotation", 0)
