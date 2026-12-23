"""Build editable motion graphics inside a template's visual style."""

from copy import deepcopy
import math
import re
import unicodedata

import character_motion
import asset_router
import motion_library
import prop_stage
import desk_explainer
import model as m
import mg_components
import mg_specs
import mg_styles
import code_styles
import motion_sync
import narrative
import paper_scenes
import paper_story
import scene_routing
import storyboard_visuals


TITLE_NAMES = {"标题", "主标题", "页面主标题", "镜头主标题"}
BRAND = re.compile(r"logo|徽标|品牌标识|页眉|页脚|^header|^footer|^顶部标题$|^底部(?:导航|标签|选中|进度)", re.I)
BACKDROP = re.compile(r"^(?:底图|背景|画布背景|统一背景|全片背景|版式背景|文字区衬底|背景底板)$", re.I)
RULE = re.compile(r"标题.*线|^强调线$|^分隔线$")
LAYOUT_NAMES = {"flow": "流程图", "compare": "比较图", "hierarchy": "层级图", "list": "要点列表", "focus": "重点说明",
                "cause": "因果图", "cycle": "循环图", "timeline": "时间里程碑", "containment": "包含层级",
                "transfer": "输入产出", "parallel": "并列维度", "relations": "逻辑关系", "software": "软件操作"}
SPECIAL_LAYOUTS = {"cause", "cycle", "timeline"}
DATE = re.compile(r"(?:周|星期)[一二三四五六日天]|第[一二三四五六七八九十\d]+[天周月年]|\d{1,2}月|\d{4}年")


def classify_layout(text):
    if re.search(r"相比|对比|区别|前者.{1,70}后者",text):
        return "compare"
    if re.search(r"闭环|循环|回到起点|再回到|回到.{1,12}重新",text):
        return "cycle"
    if re.search(r"时间轴|时间线|里程碑",text) or len(DATE.findall(text)) >= 2:
        return "timeline"
    if re.search(r"因果|导致|因此|造成|因为.{1,80}所以",text):
        return "cause"
    if re.search(r"先.{1,45}(?:再|然后)|首先|随后|最后一步|流程",text):
        return "flow"
    if re.search(r"分为|下设|下辖|层级|由.{2,32}组成",text):
        return "hierarchy"
    if re.search(r"第一.{1,70}第二|三点|两点|分别是|清单",text):
        return "list"
    return "focus"


def main_title(layers):
    return next((item for item in layers if item.get("template_field") == "title"), None) or next(
        (item for item in layers if item["type"] == "text" and item["name"] in TITLE_NAMES), None)


def backdrop_layer(item):
    return (item["type"] in ("shape", "image")
            and (BACKDROP.search(item["name"]) or
                 item["x"] <= 32 and item["y"] <= 32 and item["w"] >= 1850 and item["h"] >= 990))


def fixed_layer(item):
    return (item.get("master_layer") or item.get("chapter") or item.get("watermark")
            or item.get("template_field") in ("header", "footer", "watermark", "sample_caption")
            or BRAND.search(item["name"]) or backdrop_layer(item)
            or item["type"] == "shape" and item["h"] <= 16 and RULE.search(item["name"]))


def groups_for_layers(groups, layers):
    used = {item["group"] for item in layers if item.get("group")}
    for group in reversed(groups):
        if group["id"] in used and group.get("parent"):
            used.add(group["parent"])
    return used


def line_count(text, width, size):
    columns = max(1, width / size)
    return sum(max(1, math.ceil(sum(1 if unicodedata.east_asian_width(c) in "FW" else .58
                                    for c in line) / columns))
               for line in text.split("\n"))


def master_scene(source, headline, seconds, *, chapter=None, summary="", use_summary=False):
    layers = source["layers"]
    title = main_title(layers) or max(
        (item for item in layers if item["type"] == "text" and not fixed_layer(item)
         and not item.get("template_field") and item["y"] < 650),
        key=lambda item: item["size"], default=None)
    subtitle = next((item for item in layers if item.get("template_field") == "subtitle"), None)
    if subtitle is None:
        subtitle = next((item for item in layers if item["type"] == "text" and item["name"] == "副标题"), None)
    locked_groups = set()
    for group in source.get("groups", []):
        if group["locked"] or group.get("parent") in locked_groups:
            locked_groups.add(group["id"])
    kept = [deepcopy(item) for item in layers if item is title or item is subtitle or item.get("locked")
            or item.get("group") in locked_groups or fixed_layer(item) and item.get("template_field") not in ("title", "subtitle")]
    used = groups_for_layers(source.get("groups", []), kept)
    group_ids = {gid: m.uid() for gid in used}
    groups = [{**group, "id": group_ids[group["id"]], "parent": group_ids.get(group.get("parent"), "")}
              for group in source.get("groups", []) if group["id"] in used]
    for item in kept:
        original = item["id"]
        item.update(id=m.uid(), start=0, end=seconds, master_layer=True)
        item.pop("changes", None)
        if item.get("template_field") == "sample_caption":
            item["preview_only"] = True
        if item.get("group"):
            item["group"] = group_ids[item["group"]]
        if title and original == title["id"]:
            item["template_field"] = "title"
            if not item.get("locked") and title.get("group") not in locked_groups:
                item["text"] = headline
                # A template title box can include room for several lines of sample copy.
                lines = line_count(headline, item["w"], item["size"])
                item["h"] = min(item["h"], item["size"] * (lines * 1.24 + .14))
        if subtitle and original == subtitle["id"] and not item.get("locked") and subtitle.get("group") not in locked_groups:
            ordinal = r"第[一二三四五六七八九十0-9]+字"
            if re.search(ordinal, item["text"]):
                if chapter and 0 <= int(chapter["order"]) < 10:
                    numeral = "一二三四五六七八九十"[int(chapter["order"])]
                    item["text"] = re.sub(ordinal, f"第{numeral}字", item["text"])
            else:
                item["text"] = summary[:52] if use_summary else ""
        if chapter and item.get("text_source") == "title_initial":
            item["text"] = chapter["key"]
    return {**{key: deepcopy(source[key]) for key in ("background", "caption_style") if key in source},
            "bg": source["bg"], "groups": groups, "layers": kept}


def blend(base, tint, amount):
    return "#" + "".join(f"{round(a + (b - a) * amount):02x}"
                         for a, b in zip(bytes.fromhex(base[1:]), bytes.fromhex(tint[1:])))


def luminance(color):
    rgb = [channel / 255 for channel in bytes.fromhex(color[1:])]
    linear = [value / 12.92 if value <= .04045 else ((value + .055) / 1.055) ** 2.4 for value in rgb]
    return sum(value * weight for value, weight in zip(linear, (.2126, .7152, .0722)))


def contrast(ink, surface):
    dark, light = sorted((luminance(ink), luminance(surface)))
    return (light + .05) / (dark + .05)


def palette(source, background):
    layers = source["layers"]
    title = main_title(layers) or {}
    on_light = luminance(background) > .32
    neutral = "#14231c" if on_light else "#f7faf4"
    preferred = title.get("color", neutral)
    if contrast(preferred, background) < 4.5:
        preferred = neutral
    candidates = [item["color"] for item in layers if item.get("template_field") == "subtitle"]
    candidates.extend(item["color"] for item in layers if item["type"] == "shape" and RULE.search(item["name"]))
    candidates.extend(item["color"] for item in layers if item["type"] == "text" and not fixed_layer(item))

    def colorful(color):
        rgb = bytes.fromhex(color[1:])
        return max(rgb) - min(rgb) >= 26

    hues = list(dict.fromkeys(color for color in candidates if colorful(color)))
    tint = hues[0] if hues else preferred
    accent = next((color for amount in (0, .28, .52, .76, 1)
                   if contrast(color := blend(tint, preferred, amount), background) >= 2.8), preferred)
    detail = hues[1] if len(hues) > 1 and contrast(hues[1], background) >= 2.8 else accent
    panel = blend(background, accent, .115 if on_light else .17)
    ink = preferred if contrast(preferred, panel) >= 4.5 else neutral
    return {"accent": accent, "detail": detail, "panel": panel, "ink": ink,
            "font": title.get("font"), "weight": max(500, min(670, title.get("weight", 700) - 80))}


def subtract(box, blocker):
    x, y, r, b = box
    left, top, right, bottom = blocker
    left, top, right, bottom = max(x, left), max(y, top), min(r, right), min(b, bottom)
    if left >= right or top >= bottom:
        return [box]
    return [(x, y, left, b), (right, y, r, b), (x, y, r, top), (x, bottom, r, b)]


def content_area(scene, *, artwork=False):
    title = main_title(scene["layers"])
    if artwork and title and title["w"] >= 600:
        left, right = max(72, title["x"]), min(1848, title["x"] + title["w"])
    else:
        left = max(78, min(192, title["x"])) if title else 126
        right = 1920 - left
    caption_top = scene.get("caption_style", {}).get("top", 935)
    bottom = min(900, caption_top - 38) if caption_top >= 650 else 900
    for item in scene["layers"]:
        if item.get("hidden") or item.get("preview_only"):
            continue
        if item.get("chapter") or item.get("template_field") == "footer" and item.get("text"):
            if item["y"] >= 670:
                bottom = min(bottom, item["y"] - 28)
    box = (left, 138, right, bottom)
    options = subtract(box, (128, caption_top - 18, 1792, caption_top + 100)) if caption_top < 650 else [box]
    for item in scene["layers"]:
        if (item.get("hidden") or item.get("preview_only") or item.get("watermark") or item.get("chapter")
                or backdrop_layer(item) or item["type"] == "text" and not item.get("text")):
            continue
        margin = 22 if item is title else 15
        block = (item["x"] - margin, item["y"] - margin,
                 item["x"] + item["w"] + margin, item["y"] + item["h"] + margin)
        options = list(dict.fromkeys(part for option in options for part in subtract(option, block)
                                     if part[2] - part[0] >= 280 and part[3] - part[1] >= 90))
        options.sort(key=lambda box: (box[2] - box[0]) * (box[3] - box[1]), reverse=True)
        options = options[:20]
    if not options:
        raise ValueError("模板的固定图层占满了画面内容区")
    if title:
        below = title["y"] + title["h"] + 18
        options.sort(key=lambda box: (box[2] - box[0]) * (box[3] - box[1]) * (1.3 if box[1] >= below - 4 else 1),
                     reverse=True)
    return options[0]


def layer(kind, name, x, y, w, h, style, **fields):
    return {"type": kind, "name": name, "x": x, "y": y, "w": max(4, w), "h": max(4, h),
            "color": style, **fields}


def comparison_values(points, spoken):
    spec = mg_specs.from_points(points, spoken)
    return [item["value"] / mg_specs.scale(spec) for item in spec["items"]] if spec else []


def motion_part(timing, part, shot_seconds, length, offset=0):
    start = round(max(0, min(shot_seconds - .02, timing["start"] + offset)), 3)
    return {**timing, "start": start, "motion_duration": round(length, 3),
            "beat": {**timing["beat"], "part": part, "offset": round(start - timing["start"], 3)}}


def beat_style(cue):
    return {"start": cue["start"], "motion_duration": cue["motion_duration"], "motion_distance": .88,
            "motion_ease": "smooth", "beat": {"id": m.uid(), "cue": cue["cue"], "basis": cue["basis"]}}


def fit_layers(items, source_ratio, ratio, area):
    left,top,right,bottom=area
    x=min(item["x"] for item in items)
    y=min(item["y"] for item in items)
    width=max(item["x"]+item["w"] for item in items)-x
    height=max(item["y"]+item["h"] for item in items)-y
    aspect=1 if source_ratio==ratio else 256/81 if ratio=="9:16" else 81/256
    scale=min((right-left)/(width*aspect),(bottom-top)/height,1.15)
    sx,sy=aspect*scale,scale
    dx=(left+right-width*sx)/2-x*sx
    dy=(top+bottom-height*sy)/2-y*sy
    for item in items:
        fields=[item,*item["keys"],*(patch["fields"] for patch in item.get("changes",[]))]
        for field in fields:
            for key, factor, anchor in (("x",sx,dx),("y",sy,dy),("w",sx,0),("h",sy,0),
                                        ("dx",sx,0),("dy",sy,0),("size",sx,0),("radius",sx,0)):
                if key in field:
                    field[key]=field[key]*factor+anchor


def apply_motion_asset(choice, row, points, cues, area, theme, ratio, seconds, group):
    preview=choice["project"]
    source=preview["scenes"][0]
    layers=deepcopy(source["layers"])
    labels=sorted((item for item in layers if item.get("beat",{}).get("part")=="label"),key=lambda item:item["start"])
    beats={item["beat"]["id"]:(item["start"],point,cue,m.uid()) for item,point,cue in zip(labels,points,cues)}
    fit_layers(layers,preview["ratio"],ratio,area)
    speed=seconds/source["duration"]
    for item in layers:
        original_start=item["start"]
        beat=item.get("beat")
        if beat:
            origin,point,cue,beat_id=beats[beat["id"]]
            shift=max(-cue["lead"], min(.36, (original_start-origin)*min(1,speed)))
            item["start"]=max(0,min(seconds-.02,cue["start"]+shift))
            item["beat"]={**beat,"id":beat_id,"cue":cue["cue"],"basis":cue["basis"],
                          "offset":item["start"]-cue["start"]}
            if beat["part"]=="label":
                item["text"]=point
        else:
            item["start"]=min(seconds-.02,original_start*speed)
            if item["type"]=="text":
                item["text"]=row.get("root") or row["title"]
        item["end"]=seconds if item["end"]>=source["duration"]-.002 else min(
            seconds,max(item["start"]+.02,item["start"]+(item["end"]-original_start)*speed))
        if "motion_duration" in item:
            item["motion_duration"]=min(item["motion_duration"],item["motion_duration"]*speed)
        item.update(id=m.uid(),group=group,color=theme.get(item.get("theme_role"),item["color"]))
        if item["type"]=="text":
            item["font"]=theme["font"]
    return layers


def linear_diagram(layout, points, cues, area, theme, ratio, group, seconds):
    left, top, right, bottom = area
    wide = ratio == "16:9" and (right-left) / len(points) >= 286
    grid = (right-left if wide else bottom-top) / len(points)
    aspect = 1 if ratio == "16:9" else 256/81
    causal = layout == "cause"
    h = min(104 if causal else 46, (bottom-top) * .29, grid * .42 if not wide else 110)
    w = min(h * aspect, (right-left) * .23)
    base = {"group": group}
    output = []
    for i, (point, cue) in enumerate(zip(points,cues)):
        timing = beat_style(cue)
        focus = theme["detail"] if causal and i == len(points)-1 else theme["accent"]
        if wide:
            cx,cy=left+(i+.5)*grid,top+(bottom-top)*.48
            label_y=cy-h/2-83 if not causal and i%2==0 else cy+h/2+15
            label = (cx-grid*.46, label_y, grid*.92, 65)
            link = (cx-grid+w/2, cy-(21 if causal else 18)/2, grid-w, 21 if causal else 18)
        else:
            cx,cy=left+w/2+12,top+(i+.5)*grid
            label = (cx+w/2+22, cy-min(67,grid*.59)/2, right-cx-w/2-22, min(67,grid*.59))
            link = (cx-18,(cy-grid)+h/2,36,grid-h)
        if i:
            output.append(layer("shape", f"{'因果箭头' if causal else '里程碑连线'} {i}", *link, focus, **base,
                **motion_part(timing,"connector",seconds,.29,-cue["lead"]),
                shape="arrow" if causal else "line", stroke_width=15, motion="reveal" if causal else "trace",
                motion_direction="right" if wide else "down", theme_role="accent"))
        marker = "hexagon" if causal and i==len(points)-1 else "diamond" if causal else "ellipse"
        output.append(layer("shape", f"{'因果节点' if causal else '里程碑节点'} {i+1}",cx-w/2,cy-h/2,w,h,focus,**base,
            **motion_part(timing,"panel",seconds,min(.37,cue["motion_duration"]+.07)),
            shape=marker,motion="pop", theme_role="detail" if causal and i==len(points)-1 else "accent"))
        output.append(layer("text", f"要点 {i+1}", *label, theme["ink"], **base,
            **motion_part(timing,"label",seconds,.16), text=point,size=46,weight=theme["weight"],
            align="center" if wide else "left",font=theme["font"],motion="fade",theme_role="ink"))
    return output


def cycle_diagram(points, cues, area, theme, ratio, group, seconds):
    left,top,right,bottom=area
    width,height=right-left,bottom-top
    label_width=min(width*.34, 470)
    label_height=min(98,height*.18)
    aspect=1 if ratio=="16:9" else 256/81
    orbit_w=min(width-label_width-12,(height-label_height-12)*aspect)
    orbit_h=orbit_w/aspect
    if len(points) == 3:
        label_width=min(label_width,orbit_w*.68)
    cx,cy=(left+right)/2,(top+bottom)/2
    base={"group":group}
    orbit=(cx-orbit_w/2,cy-orbit_h/2,orbit_w,orbit_h)
    guide=(cx-orbit_w*.46,cy-orbit_h*.46,orbit_w*.92,orbit_h*.92)
    paths=[layer("shape","循环底轨",*guide,theme["accent"],**base,shape="ring",stroke_width=4,
                 opacity=.23,start=cues[0]["start"],motion="trace",motion_duration=.50,motion_ease="smooth",theme_role="accent")]
    nodes=[]
    interval=360/len(points)
    for i,(point,cue) in enumerate(zip(points,cues)):
        timing=beat_style(cue)
        angle=-90+i*interval
        if i:
            paths.append(layer("shape",f"循环弧箭 {i}",*orbit,theme["accent"],**base,
                **motion_part(timing,"connector",seconds,.38,-cue["lead"]),
                shape="arc",stroke_width=4,arc_start=angle-interval+11,arc_sweep=interval-22,motion="trace",
                theme_role="accent"))
        radians=math.radians(angle)
        x=cx+orbit_w*.48*math.cos(radians)-label_width/2
        y=cy+orbit_h*.48*math.sin(radians)-label_height/2
        nodes.append(layer("shape",f"循环节点 {i+1}",x,y,label_width,label_height,theme["panel"],**base,
            **motion_part(timing,"panel",seconds,.29),shape="pill",motion="zoom", theme_role="panel"))
        nodes.append(layer("text",f"要点 {i+1}",x+17,y+label_height*.18,label_width-34,label_height*.64,
            theme["ink"],**base,**motion_part(timing,"label",seconds,.16),text=point,size=43,
            align="center",weight=theme["weight"],font=theme["font"],motion="fade",theme_role="ink"))
    paths.append(layer("shape","闭环返回",*orbit,theme["detail"],**base,
        **motion_part(timing,"connector",seconds,.49,min(.21,cue["motion_duration"]*.67)),
        shape="arc",stroke_width=4,arc_start=angle+11,arc_sweep=interval-22,motion="trace",theme_role="detail"))
    return paths+nodes


def tree_links(x, center, left, top, height, gap, accent, base, timing, i, shot_seconds, lead):
    branch = top + height / 2
    join = (x + left) / 2
    previous = branch - (height + gap)
    trunk = max(previous, center) if branch >= center else center
    sections = []
    if i == 0:
        sections.append(("主干连线", x, center - 2, join - x, 4, "right"))
    if abs(branch - trunk) >= 4:
        sections.append((f"竖向连线 {i + 1}", join - 2, min(branch, trunk), 4, abs(branch - trunk),
                         "down" if branch > trunk else "up"))
    sections.append((f"分支连线 {i + 1}", join - 2, branch - 2, left - join + 2, 4, "right"))
    length = max(.06, min(.28, timing["motion_duration"] + lead) / len(sections))
    return [layer("shape", name, sx, sy, w, h, accent, **base,
                  **motion_part(timing, "connector", shot_seconds, length, index * length * .89 - lead),
                  motion="reveal", motion_direction=direction, theme_role="accent")
            for index, (name, sx, sy, w, h, direction) in enumerate(sections)]


def build_motion(row, area, theme, ratio, image, *, seconds, anchor, limit, approved=None, style=None, spec=None,
                 components=()):
    if components and components[0] in ("illustration", "screenshot", "screenshot-card", "interface", "mascot", "routed-text"):
        return motion_library.draw(components[0], spec, row, area, theme, seconds=seconds,
                                   anchor=anchor, limit=limit, ratio=ratio, image=image)
    layout = row.get("layout")
    points = [point for point in row.get("points", []) if isinstance(point, str) and point.strip()][:storyboard_visuals.MAX_POINTS]
    conditions = {link["point"]-1: link["condition"] for link in row.get("relations", [])
                  if link["kind"] == "condition" and link["condition"]}
    conditional_tree = layout == "hierarchy" and bool(conditions)
    if layout in mg_components.RELATION_COMPONENTS:
        layout = "list"
    if (not isinstance(layout,str) or layout not in LAYOUT_NAMES or layout == "focus"
            or len(points) < 2 and not conditional_tree):
        layout = "focus"
        headline = row.get("title", "")
        screen = next((text for text in (row.get("screen"), *points)
                       if text and text.strip() != headline.strip()), "")
        points = [screen] if screen else []
    x, y, right, bottom = area
    group = m.uid()
    base = {"group": group}
    media = None
    if image:
        wide = ratio == "16:9" and right - x >= 890 and points
        if not points:
            ix, iy = x, y
        elif wide:
            ix, iy = x + .65 * (right - x), y
        else:
            ix, iy = x, y + .62 * (bottom - y)
        media = layer("image", image["name"], ix, iy, right - ix, bottom - iy, theme["ink"],
                      **base, asset=image["asset"], fit="contain", start=anchor, motion="fade")
        if image.get("scene_request"):
            media["scene_request"] = image["scene_request"]
        if points and wide:
            right = ix - 38
        elif points:
            bottom = iy - 18
    count = len(points)
    if (approved and not conditional_tree and approved["count"]==count and approved["layout"]==LAYOUT_NAMES[layout]
            and len(approved["project"]["scenes"][0]["layers"])+bool(media)<=limit
            and right-x>=400 and bottom-y>=160):
        cues=motion_sync.arrange(row,points,anchor,seconds,focus=layout=="focus")
        reused=apply_motion_asset(approved,row,points,cues,(x,y,right,bottom),theme,ratio,seconds,group)
        if media:
            reused.append(media)
        return reused,[{"id":group,"name":LAYOUT_NAMES[layout],"motion_asset":approved["id"]}]
    for component in components:
        native, groups = motion_library.draw(component, spec, row, area, theme, seconds=seconds,
                                             anchor=anchor, limit=limit, ratio=ratio, image=image)
        if native:
            return native, groups
    if not points and not image:
        return [], []
    decorative = limit - count - bool(media)
    if decorative < 0:
        raise ValueError("模板图层过多，无法添加本镜的内容图层")
    if layout in SPECIAL_LAYOUTS:
        cycle = layout == "cycle"
        if right-x >= (630 if cycle else 440) and bottom-y >= (254 if cycle else 164) and decorative >= 2*count+1:
            cues = motion_sync.arrange(row, points, anchor, seconds)
            if cycle:
                special = cycle_diagram(points,cues,(x,y,right,bottom),theme,ratio,group,seconds)
            else:
                special = linear_diagram(layout,points,cues,(x,y,right,bottom),theme,ratio,group,seconds)
            if media:
                special.append(media)
            return special,[{"id":group,"name":LAYOUT_NAMES[layout]}]
        layout = "list" if cycle else "flow"
    tree = layout == "hierarchy" and decorative >= 3 + 3 * count and right - x >= 510 and bottom - y >= 160
    if layout == "hierarchy" and not tree:
        layout = "list"
    values = comparison_values(points, row.get("spoken", "")) if layout == "compare" and decorative >= count * 3 else []
    tall = bool(values) or layout in ("list", "hierarchy") or ratio == "9:16" or (count > 1 and (right - x) / count < 329)
    gap = 56 if layout == "flow" and not tall else 29
    gap = min(gap, (bottom - y) * .13) if tall else gap
    width = right - x if tall or count <= 1 else (right - x - (count - 1) * gap) / count
    height = (bottom - y - (count - 1) * gap) / count if tall and count else min(bottom - y, 268)
    height = min(height, 230) if layout == "focus" else height
    flows = motion_sync.arrange(row, points, anchor, seconds, focus=layout=="focus")
    layers = []
    if tree:
        root_width = min(width * .28, 418)
        branch_gap = min(width * .12, 124)
        center = (y + bottom) / 2
        root_height = min(height, 156)
        root = (row.get("root") or row.get("title") or "核心主题")[:26]
        root_size = min(46, root_height * .48)
        root_line = root_size * (1.27 if ratio == "16:9" else .42)
        root_text_height = min(root_height * .82, line_count(root, root_width - 24, root_size) * root_line + 5)
        root_timing = {"start": min(anchor, flows[0]["start"]), "motion": "fade", "motion_duration": .22,
                       "motion_ease": "smooth"}
        layers.extend([
            layer("shape", "层级主节点", x, center - root_height / 2, root_width, root_height, theme["panel"],
                  **base, **root_timing, radius=18, theme_role="panel"),
            layer("text", "层级主节点标题", x + 12, center - root_text_height / 2, root_width - 24, root_text_height,
                  theme["ink"], **base, **root_timing, text=root, size=root_size, weight=700, align="center", theme_role="ink"),
        ])
        root_right = x + root_width
        x = root_right + branch_gap
        width = right - x
        decorative -= 3 + 2 * count
    arrows = min(decorative, count - 1) if layout == "flow" else 0
    cards = decorative - arrows >= count
    bars = decorative - arrows >= 2 * count
    for i, (point, cue) in enumerate(zip(points, flows)):
        if (condition := conditions.get(i)) and storyboard_visuals.missing_terms([condition], [point]):
            point = condition + "\n" + point
        length = cue["motion_duration"]
        timing = beat_style(cue)
        left = x if tall else x + i * (width + gap)
        top = y + i * (height + gap) if tall else y + max(0, (bottom - y - height) * .14)
        accent = theme["detail"] if layout == "compare" and i % 2 else theme["accent"]
        entry = {"motion": "rise"}
        if layout == "compare" or tree:
            entry = {"motion": "slide", "motion_direction": "left" if layout == "compare" and i % 2 else "right"}
        if tree:
            lead = min(cue["lead"], max(0, cue["start"] - root_timing["start"] - .08))
            layers.extend(tree_links(root_right, center, left, top, height, gap, accent, base, timing, i, seconds, lead))
        if i and i <= arrows:
            box = (left + width / 2 - 11, top - gap + 3, 22, gap - 6) if tall else (
                left - gap + 5, top + height / 2 - 15, gap - 10, 30)
            connector_lead = cue["lead"]
            connector_length = min(.28, length + connector_lead)
            if style:
                # Adapt the 0.6-second arrow with a halfway node reveal from Motion Canvas's state-machine scene.
                gap_before_cue = cue["start"] - flows[i - 1]["start"]
                connector_lead = min(.30, gap_before_cue / 2, seconds - cue["start"])
                connector_length = max(.04, 2 * connector_lead)
            layers.append(layer("shape", f"步骤连接 {i}", *box, accent, **base,
                                **motion_part(timing, "connector", seconds, connector_length, -connector_lead),
                                shape="arrow", motion="reveal", motion_direction="down" if tall else "right",
                                theme_role="accent"))
        if cards:
            layers.append(layer("shape", "重点底板" if count == 1 else f"卡片 {i + 1}", left, top, width, height,
                                theme["panel"], **base, **motion_part(timing, "panel", seconds, length), **entry,
                                radius=min(24, height * .11),
                                theme_role="panel"))
        if bars and not values:
            layers.append(layer("shape", f"强调色 {i + 1}", left + 13, top + height * .19, 5, height * .62,
                                accent, **base, **motion_part(timing, "accent", seconds, min(.21, length), length * .23),
                                radius=2, motion="reveal", motion_direction="down",
                                theme_role="detail" if layout == "compare" and i % 2 else "accent"))
        padding = min(36, width * .10)
        text_width = width - 2 * padding
        size = min(58 if count == 1 else 50, max(20, height * (.88 if ratio == "9:16" else .50)))
        line_height = size * (1.27 if ratio == "16:9" else .42)
        text_height = min(height * (.57 if values else .84), line_count(point, text_width, size) * line_height + 5)
        text_top = top + height * (.39 if values else .50) - text_height / 2
        if values:
            rail_height = max(5, min(12, height * .10))
            rail_y = top + height * .76
            layers.append(layer("shape", f"数值底线 {i + 1}", left + padding, rail_y, text_width, rail_height,
                                accent, **base, radius=rail_height / 2, start=cue["start"], opacity=.28, theme_role="accent"))
            if values[i]:
                layers.append(layer("shape", f"数值长度 {i + 1}", left + padding, rail_y, text_width * values[i],
                                    rail_height, accent, **base, radius=rail_height / 2,
                                    **motion_part(timing, "accent", seconds, length, length * .12),
                                    motion="reveal", motion_direction="right", theme_role="accent"))
        label_timing = motion_part(timing, "label", seconds, max(.06, min(.16, length * .61)))
        label_timing["motion_ease"] = "out"
        layers.append(layer("text", "屏显说明" if count == 1 else f"要点 {i + 1}", left + padding,
                            text_top, text_width, text_height, theme["ink"], **base, text=point,
                            size=size, weight=theme["weight"], font=theme["font"], motion="fade", theme_role="ink",
                            **label_timing))
    if media:
        layers.append(media)
    return layers, [{"id": group, "name": LAYOUT_NAMES[layout]}]


def style_variant(row, opening=False, closing=False, spec=None):
    if row.get("_path"):
        return "steps"
    if row.get("continuity"):
        opening = closing = False
    layout = row.get("layout")
    spec = spec or mg_specs.for_shot(row)
    if spec["kind"] == "data":
        return "data"
    if layout == "compare":
        return "comparison"
    if spec["kind"] in ("process", "software") or layout in ("flow", "timeline", "cycle", "hierarchy", "containment", "transfer"):
        return "steps"
    if closing or re.match(r"(?:小结|总结|记住|回顾|带走)", row.get("title", "")):
        return "summary"
    return "intro" if opening else "concept"


def apply_style_to_panels(elements, style, seconds):
    for item in elements:
        if (item["type"] != "shape" or item.get("theme_role") != "panel"
                or item.get("shape", "rect") not in ("rect", "pill")):
            continue
        item["radius"] = min(style["radius"], item["h"] * .23)
        item["motion"] = style["entry"]
        item["motion_duration"] = min(item.get("motion_duration", .32), style["title_seconds"], seconds)
        if style["motif"] == "glass":
            item["opacity"] = .88


def keyword_layer(missing, area, theme, ratio, height):
    left, _, right, bottom = area
    copy = "  ·  ".join(missing)
    size = 35 if ratio == "16:9" else 54
    vertical_scale = 1.27 if ratio == "16:9" else .42
    while size > 20 and line_count(copy, right - left, size) * size * vertical_scale > height - 4:
        size -= 2
    return layer("text", "必留关键词", left, bottom - height, right - left, height, theme["ink"],
                 text=copy, size=size, weight=theme["weight"], font=theme["font"], start=0,
                 align="center", theme_role="ink")


def story_cast(scene, row, area, theme, interaction, clock, anchor, seconds):
    actors = row["performers"]
    events = row["narrative"]["actions"]
    left, top, right, bottom = area
    staff = ""
    if interaction:
        order = next((event for event in events if event["kind"] == "request" and event["target"]), None)
        handoff = next((event for event in events if event["kind"] == "handoff"), None)
        staff = (order or {}).get("target") or (handoff or {}).get("actor", "")
        shopper = (order or {}).get("actor") or (handoff or {}).get("target") or actors[0]["role"]
        positions = {shopper: (1160, 557, 184, 251)}
        if staff and staff != shopper:
            positions[staff] = (1465, 476, 177, 236)
    else:
        lane = (right-left)*(.46 if len(actors)>1 else .27)
        content_right = right-lane-22
        height = (bottom-top)*.85
        width = lane/len(actors)
        positions = {actor["role"]: (right-lane+i*width, top+8, width, height)
                     for i, actor in enumerate(actors)}
        area = left, top, content_right, bottom

    entered = any(event["kind"] == "arrive" for event in events)
    objects = {"arrive": (1060, 482, 140, 170), "request": (1342, 556, 102, 91),
               "acknowledge": (1342, 556, 102, 91), "handoff": (1340, 562, 210, 116),
               "inspect": (1291 if entered else 1084, 476, 122, 112)} if interaction else {}
    fallback = (left+(area[2]-left)*.57, top, (area[2]-left)*.33, (bottom-top)*.58)
    actor_budget = m.MAX_LAYERS - max(10, len(row.get("points", []))*4+3)
    pending_effects = []
    for i, performer in enumerate(actors):
        role = performer["role"]
        bounds = positions.get(role)
        effect_bounds = {}
        for number, event in enumerate(events, 1):
            if event["emphasis"] == "object":
                effect_bounds[number] = objects.get(event["kind"], fallback)
            if event["emphasis"] == "target" and event["target"] in positions:
                effect_bounds[number] = positions[event["target"]]
        performance = {**row, "performance": performer["performance"], "event_clock": clock, "effect_bounds": effect_bounds,
                       "reaction_events": [number for number, event in enumerate(events, 1) if event["target"] == role]}
        if bounds:
            look = performer["look"]
            faces_content = look.get("form") == "cutout" and len(actors) == 1
            avatar, group = character_motion.draw(performer["name"], look, bounds, performance, anchor, seconds,
                                                  facing=1 if role == staff or not interaction and (i%2 or faces_content) else -1,
                                                  compact=len(actors)>2)
            if performer.get("rig_id"):
                group["rig_id"] = performer["rig_id"]
            if len(scene["layers"])+len(avatar) <= actor_budget-(len(actors)-i-1):
                if role == staff:
                    counter = next((j for j, item in enumerate(scene["layers"]) if item["name"] == "点单柜台前沿"), len(scene["layers"]))
                    scene["layers"][counter:counter] = avatar
                else:
                    scene["layers"].extend(avatar)
                group["name"] = f"{role} · {performer['name']}"[:100] if role != performer["name"] else group["name"]
                scene["groups"].append(group)
                character_motion.add_effect(pending_effects, group["id"], bounds, performance, anchor, seconds, theme["detail"])
                continue
        cue = next((clock[n][0] for n, event in enumerate(events) if role in (event["actor"], event["target"])), anchor)
        x, y, w, _ = bounds or (1020+(i%4)*155, 823+(i//4)*38, 150, 42)
        scene["layers"].append(layer("text", "叙事参与者", x, y, w, 46, theme["ink"],
                                     text=role, size=24, align="center", start=cue, motion="rise"))
    if not interaction:
        for event, (at, end) in zip(events, clock):
            if (event["kind"] == "handoff" and event["actor"] in positions and event["target"] in positions
                    and end-at >= .15 and len(scene["layers"]) <= actor_budget-2):
                story_handoff(scene, positions, event, at, min(at+.77, end), seconds, theme)
    scene["layers"].extend(pending_effects[:max(0, actor_budget-len(scene["layers"]))])
    return area


def story_handoff(scene, positions, event, at, end, seconds, theme):
    source, target = (positions[event[key]] for key in ("actor", "target"))
    x, y, width, height = source
    dest_x, dest_y, dest_width, dest_height = target
    direction = 1 if dest_x > x else -1
    source_x = x+width*(.69 if direction > 0 else .31)
    dest_x += dest_width*(.31 if direction > 0 else .69)
    source_y, dest_y = y+height*.56, dest_y+dest_height*.56
    w = min(126, max(48, width*.53))
    start, stop = at, min(seconds, end+.48)
    slot = event["object"][:12]
    prop = layer("shape", "交接物件", source_x-w/2, source_y-25, w, 50, theme["panel"], radius=8,
                 start=start, end=stop)
    objects = [prop]
    if slot:
        objects.append(layer("text", "物件名称", prop["x"]+3, prop["y"]+6, w-6, 38, theme["ink"],
                             text=slot, size=min(24, (w-8)/max(3, len(slot))), weight=680, align="center", start=start, end=stop))
    pose = desk_explainer.Pose
    dx, dy = dest_x-source_x, dest_y-source_y
    key = m.uid()
    desk_explainer.animate_layers(objects, (source_x, source_y), [pose(at, scale=.8),
        pose(at+(end-at)*.42, dx*.48, dy*.48-20, rotation=direction*7, easing="out"),
        pose(end, dx, dy), pose(stop, dx, dy)], group=key)
    scene["groups"].append({"id": key, "name": "交接 · "+slot if slot else "交接物件", "motion_component": "story-handoff"})
    scene["layers"].extend(objects)


def style_action(scene, style, variant):
    """Retain stage blocking and rig coordinates while applying a video style."""
    colors = mg_styles.palette(style, variant)
    scene["bg"] = colors["paper"]
    scene["caption_style"]["color"] = colors["ink"]
    title = main_title(scene["layers"])
    for layer in scene["layers"]:
        if layer["name"] in ("镜头主标题", "必留关键词", "轨迹关键词", "沿途变化", "变化关键词", "要求名称"):
            layer.update(color=colors["ink"], font=style["font"])
        if layer["name"] == "待填项":
            layer.update(color=colors["panel"], ppt_border=colors["accent"], ppt_width=2)
        if layer["name"] in ("已选条件", "待确认"):
            layer.update(color=colors["ink"], font=style["font"])
        if layer["name"] in ("标题短线", "移动焦点", "选择光点"):
            layer["color"] = colors["accent"]
        if layer["name"] in ("参照虚线", "推演落点"):
            layer["color"] = colors["detail"]
    if title:
        title.update(weight=style["weight"], motion=style["entry"])
    if style.get("art") and len(scene["layers"]) < m.MAX_LAYERS:
        group = m.uid()
        mark = mg_styles.ornaments(style, "steps", "16:9", group)[-1]
        mark.update(x=1550, y=32, w=213, h=144)
        scene["layers"].append(mark)
        scene["groups"].append({"id":group, "name":style["title"]})
        if title:
            title["w"] = min(title["w"], 1500-title["x"])


def compose(row, template, image, ratio, seconds, anchor, *, chapter=None, background=None, approved=None,
            style=None, tabletop=False, opening=False, closing=False, component_counts=None,
            scene_template=None, prop_state=None):
    source = row
    software = scene_routing.is_software(row)
    screenshot = software and image and image.get("type") == "screenshot"
    routed = bool(row.get("screen_type") or screenshot)
    media_focused = bool(screenshot or routed and (
        software or image and image.get("kind") == "video"
        or scene_template and scene_template.component in ("illustration", "mascot")))
    spec = mg_specs.for_shot(row)
    summary = row.get("screen", "")
    headline = row.get("title", "")
    point_text = row.get("points", [])
    show_summary = (row.get("layout") in ("flow", "compare", "list", "hierarchy") and len(point_text) > 1
                    and 0 < len(summary) <= 48 and summary not in (headline, *point_text))
    actor = image if (not routed and not software and image and image.get("usage") == "character" and character_motion.drawable(image.get("look"))
                      and (tabletop or image["asset"] == row.get("character") and not image.get("scene_request"))) else None
    performers = None if software else row.get("performers")
    if performers and actor:
        actor, image = None, None
    interaction = row.get("interaction") if not (routed or software) and tabletop and not style and (not image or actor) else None
    if actor:
        image = None
    if (actor or performers or scene_template and not image) and spec["kind"] == "character":
        spec = {**spec, "kind": "concept"}
    if (not routed and tabletop and len(performers or ()) > 2 and mg_components.is_verification(row, spec)
            and not (interaction or style or image or actor or approved or row.get("character"))):
        # The verification prop needs the stage when a multi-person scene has fallen back to a comparison.
        performers = None
        row = {**row, "performers": []}
    clock = narrative.clock(row) if performers else []
    if not software and not scene_template and style and not (template or image or approved or (background or {}).get("asset")) and (
            row.get("metaphor") or performers) and ratio == "16:9":
        import scene_library
        import scene_schema
        scene_template = scene_library.Library().choose(scene_schema.describe(row, 1), row, free=True,
            tabletop=False, style=style, image=None, ratio=ratio, background=background)
    if not software and (scene_template and scene_template.stage or
            not routed and not scene_template and tabletop and not (interaction or image or actor or approved or style)
            and ratio == "16:9" and not (background or {}).get("asset")):
        kind = scene_template.stage if scene_template else ""
        if kind in prop_stage.STAGES:
            directed = prop_stage.build(row, spec, clock, seconds, anchor, kind, prop_state, tabletop)
        else:
            directed = paper_story.stage(row, spec, clock, seconds, anchor)
        if directed:
            if style:
                style_action(directed, style, style_variant(row, opening, closing, spec))
            if source.get("shot_spec"):
                directed["mg"] = {"style": style["id"] if style else "", "layers": [layer["id"] for layer in directed["layers"]],
                                  "source": mg_specs.source_fields(source)}
            return {**directed, "id": m.uid(), "name": headline, "duration": seconds}
    if style:
        variant = style_variant(row, opening, closing, spec)
        scene, style_area = mg_styles.frame(style, variant, headline or mg_styles.LAYOUTS[variant], ratio, seconds,
                                            media_focused=media_focused)
        if spec["items"] and ("keywords" not in row or spec["kind"] == "data"):
            entries = spec["items"]
            row = {**row, "points": [item["label"] + (" " + mg_specs.metric_label(item, spec["unit"])
                                                       if spec["kind"] == "data" else "") for item in entries],
                   "point_triggers": [item["trigger"] for item in entries]}
        if not routed and spec["kind"] == "data" and not row.get("relations") and row.get("layout") not in ("hierarchy", "cycle"):
            row["layout"] = "compare"
        elif not routed and "relations" not in row and spec["kind"] in ("process", "software") and row.get("layout") in ("focus", "list"):
            row = {**row, "layout": "flow"}
    elif interaction:
        beats = None
        if performers:
            prop_action = {"arrive": "enter", "inspect": "inspect", "request": "order", "acknowledge": "acknowledge", "handoff": "receive"}
            beats = {}
            for event, (at, end) in zip(row["narrative"]["actions"], clock):
                if prop := prop_action.get(event["kind"]):
                    beats.setdefault(prop, (at, min(end, at+.90)))
        scene, style_area = paper_scenes.frame(row, interaction, seconds, anchor, narrative_beats=beats)
    elif tabletop:
        scene, style_area = desk_explainer.video_frame(headline, seconds, use_desk=paper_scenes.desk_needed(row))
    elif template:
        scene = master_scene(template, headline, seconds, chapter=chapter, summary=summary, use_summary=show_summary)
    else:
        scene = {"bg": "#11261f", "layers": [], "groups": []}
    layout = row.get("layout")
    components = (mg_components.component_options(style, spec, row, tabletop=tabletop)
                  if style or tabletop or component_counts is not None or any(
                      link["kind"] == "prerequisite" for link in row.get("relations", ())) else
                  (layout,) if layout in mg_components.RELATION_COMPONENTS else ())
    if software:
        components = ("screenshot-card" if screenshot else "interface",)
    elif scene_template and scene_template.component:
        components = (scene_template.component,)
    elif scene_template and scene_template.stage:
        components = components[:1]
    if (component_counts is not None and len(components) > 1 and
            (not tabletop or components[0] not in {"paper-stack", "paper-handoff", "paper-verification"})):
        count = component_counts.get(components, 0)
        component_counts[components] = count + 1
        offset = count % len(components)
        components = components[offset:] + components[:offset]
    surface = background or scene.get("background") or {"color": scene["bg"]}
    theme = palette(template or scene, surface["color"])
    theme["paper"] = surface["color"]
    if style:
        colors = mg_styles.palette(style, variant)
        theme.update(ink=colors["ink"], panel=colors["panel"], accent=colors["accent"], detail=colors["detail"],
                     font=style["font"], weight=style["weight"], motif=style["motif"], paper=colors["paper"],
                     radius=style["radius"])
    elif tabletop:
        theme.update(ink=desk_explainer.INK, panel=desk_explainer.PAPER, accent=desk_explainer.TEAL,
                     detail=desk_explainer.RUST, motif="paper")
    elif not template:
        theme.update(accent="#b9e68a", detail="#a4cabb", panel=blend(surface["color"], "#93c6ac", .16))
    theme.setdefault("motif", "minimal")
    if not main_title(scene["layers"]) and headline:
        scene["layers"].append(layer("text", "镜头主标题", 126, 150, 1668, 146, theme["ink"],
                                     text=headline, size=88, weight=780, start=0, motion="rise", theme_role="ink"))
    required = [*row.get("keywords", []), *(link["condition"] for link in row.get("relations", []) if link["condition"])]
    paper = (next((item for item in scene["layers"] if item["name"] == "纸面纹理"), None)
             if tabletop and not interaction and source.get("shot_granularity") == "logic" else None)
    if software or image or actor or performers or summary or point_text or required or (style or row.get("_path")) and spec["items"]:
        artwork = bool(surface.get("asset"))
        area = style_area if style or tabletop else content_area(scene, artwork=artwork)
        if not style and not tabletop and show_summary and area[3] - area[1] < 265:
            for item in scene["layers"]:
                if item.get("template_field") == "subtitle" and not item.get("locked") and item["text"] == summary:
                    item["text"] = ""
            area = content_area(scene, artwork=artwork)
        if actor:
            if interaction:
                bounds = (1081, 525, 230, 278)
            else:
                left, top, right, bottom = area
                width = (right-left)*.23
                bounds = (right-width, top-58, width, bottom-top+52)
                area = (left, top, right-width-32, bottom)
            avatar, actor_group = character_motion.draw(actor["name"], actor["look"],
                                                         bounds, row, anchor, seconds)
            scene["layers"].extend(avatar)
            scene["groups"].append(actor_group)
            character_motion.add_effect(scene["layers"], actor_group["id"], bounds, row, anchor, seconds, theme["detail"])
        if performers and not routed:
            area = story_cast(scene, row, area, theme, interaction, clock, anchor, seconds)
        if not software and row.get("vector"):
            area = asset_router.place(scene, row["vector"], area, theme, anchor, seconds)
        limit = m.MAX_LAYERS - len(scene["layers"])

        def body(box, capacity):
            elements, groups = build_motion(row, box, theme, ratio, image, seconds=seconds, anchor=anchor,
                                            limit=capacity, approved=approved, style=style, spec=spec,
                                            components=components)
            if style and not routed and not any(group.get("motion_asset") for group in groups):
                apply_style_to_panels(elements, style, seconds)
            return elements, groups

        def uncovered(elements):
            visible = [
                item["text"] for item in scene["layers"] + elements
                if item["type"] == "text" and not item.get("hidden")]
            if "放大镜" not in row.get("spoken", "") and any(item["name"] == "核验焦点" for item in elements):
                visible.append("放大镜")
            return storyboard_visuals.missing_terms(list(dict.fromkeys(required)), visible)

        elements, groups = body(area, limit)
        if missing := uncovered(elements):
            height = min(88, (area[3] - area[1]) * .32)
            box = (*area[:3], area[3] - height - 7)
            elements, groups = body(box, limit - 1)
            if missing := uncovered(elements):
                elements.append(keyword_layer(missing, area, theme, ratio, height))
        if verification := next((group for group in groups if group.get("motion_component") == "paper-verification"), None):
            verdict_at = max(item["start"] for item in elements
                             if item["group"] == verification["id"] and item["name"] == "纸卡内容")
            title = main_title(scene["layers"])
            if title and mg_components.CHECK_RESULT.search(title.get("text", "")):
                title["start"] = max(title.get("start", 0), verdict_at)
        scene["layers"].extend(elements)
        scene["groups"].extend(groups)
        if paper and elements:
            paper["start"] = min(item.get("start", 0) for item in elements)
    elif paper and headline:
        # A standalone topic needs no empty worksheet behind it.
        scene["layers"].remove(paper)
        topic = main_title(scene["layers"])
        topic.update(y=394, h=220, align="center", size=112 if len(headline) <= 12 else 78)
        for item in scene["layers"]:
            if item["name"] == "标题短线":
                item.update(x=960-item["w"]/2, y=364)
    if style and style.get("art") and not (media_focused or software):
        if (len(scene["layers"]) == 2 and components and components[0] in code_styles.COMPONENTS
                and not (image or actor or performers)):
            code_styles.title_only(scene, style["art"], scene["groups"][0]["id"], style_area, colors)
        code_styles.compose_focus(scene, ratio)
    if style or software or source.get("shot_spec"):
        for item in scene["layers"]:
            if "id" not in item:
                item["id"] = m.uid()
        scene["mg"] = {"style": style["id"] if style else "", "layers": [item["id"] for item in scene["layers"]],
                       "source": mg_specs.source_fields({**source, "shot_spec": spec} if style else source)}
    if tabletop:
        scene.setdefault("caption_style", {"color": desk_explainer.INK, "top": 922, "size": 50, "weight": 600})
    return {**scene, "id": m.uid(), "name": headline or "镜头", "duration": seconds}
