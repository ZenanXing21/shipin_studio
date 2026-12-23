"""Editable shot components. Every length and timestamp comes from the storyboard."""

import re

import character_motion
import desk_explainer
import mg_specs
import mg_styles
import code_styles
import model as m
import motion_sync
import narrative
import scene_routing
import storyboard_visuals


CHECKING = re.compile(r"查(?:证|验|核|找|一下|原文|来源)|一查|核(?:查|验|实|对)|复核|验证|翻找|检查")
CHECK_OUTCOME = re.compile(r"查无记录|查不到|找不到|未找到|没有记录|不一致|不匹配|已证实|已验证|"
                           r"匹配成功|来源一致|引用不存在|胡说八道|发现错误|发现有误")
CHECK_RESULT = re.compile(CHECK_OUTCOME.pattern + r"|查无|核查结果|核验结果|核实结果|查证发现.{0,8}(?:错误|有误|不符|胡说)")
HANDOFF = re.compile(r"交接给|转交给|交付给|交给|传递给|传给")
PEER = re.compile(r"(?:角色|成员|[工职]位|[岗位员]|设计师|主管|节点|智能体|团队|Agent)(?:\s*[A-Z0-9])?$", re.I)


def graphic(group, name, bounds, color, *, timing=None, shape="rect", motion="none", opacity=1, radius=0, **geometry):
    result = mg_styles.shape(name, bounds, color, group=group, kind=shape, opacity=opacity, radius=radius)
    if timing:
        result.update(timing, motion=motion)
    return {**result, **geometry}


def label(group, name, copy, bounds, theme, *, timing=None, size=50, align="left", motion="reveal", direction="right"):
    x, y, w, h = bounds
    result = {"id": m.uid(), "type": "text", "group": group, "name": name, "text": copy,
              "x": x, "y": y, "w": w, "h": h, "color": theme["ink"], "font": theme["font"],
              "size": size, "weight": theme["weight"], "align": align, "theme_role": "ink"}
    if timing:
        result.update(timing, motion=motion, motion_direction=direction)
    return result


def timings(row, items, anchor, seconds):
    cues = motion_sync.arrange({**row, "point_triggers": [item["trigger"] for item in items]},
                              [item["label"] for item in items], anchor, seconds)
    return [{"start": cue["start"], "motion_duration": cue["motion_duration"], "motion_ease": "smooth",
             "beat": {"id": m.uid(), "part": "label", "cue": cue["cue"], "basis": cue["basis"], "offset": 0}}
            for cue in cues]


def part(timing, name, *, delay=0, length=None, seconds=None):
    start = timing["start"] + delay
    if seconds is not None:
        start = max(0, min(seconds - .02, start))
    return {**timing, "start": round(start, 3), "motion_duration": max(.06, length or timing["motion_duration"]),
            "beat": {**timing["beat"], "part": name, "offset": round(start - timing["start"], 3)}}


def circle(cx, cy, height, ratio):
    width = height * (256 / 81 if ratio == "9:16" else 1)
    return cx - width / 2, cy - height / 2, width, height


def route(group, name, start, target, color, timing, *, wide=True, stroke=7, opacity=1):
    ax, ay = start
    bx, by = target
    if wide:
        height = max(36, abs(by - ay))
        box = (min(ax, bx), (ay + by - height) / 2, max(4, abs(bx - ax)), height)
        direction, tilt = ("right" if bx > ax else "left"), (ay - by) * 100 / height
    else:
        width = max(36, abs(bx - ax))
        box = ((ax + bx - width) / 2, min(ay, by), width, max(4, abs(by - ay)))
        direction, tilt = ("down" if by > ay else "up"), (ax - bx) * 100 / width
    return graphic(group, name, box, color, timing=timing, motion="trace", shape="route",
                   opacity=opacity, motion_direction=direction, line_tilt=tilt, stroke_width=stroke)


def chart(context, mode):
    spec, group, theme, area = (context[key] for key in ("spec", "group", "theme", "area"))
    items = spec["items"]
    left, top, right, bottom = area
    height = (bottom - top - 34) / len(items)
    if height < 58:
        return []
    width = right - left
    tick_width = min(188, width * .13)
    plot_x = left + width * .32
    plot_w = width * .66 if mode == "icons" else right - plot_x - tick_width / 2
    upper = mg_specs.scale(spec)
    layers = []
    if mode != "icons":
        ticks = 4 if mode == "ruler" else 2
        for i in range(ticks + 1):
            x = plot_x + i * plot_w / ticks
            if mode == "ruler":
                layers.append(graphic(group, "刻度引线", (x, top + 27, 3, bottom - top - 31),
                                      theme["accent"], opacity=.23))
            layers.append(label(group, "数值刻度", mg_specs.metric_label({"value": upper * i / ticks}, spec["unit"]),
                                (x - tick_width / 2, top, tick_width, 35), theme, size=29, align="center"))
    cells = min(8, max(3, (context["limit"] - len(layers) - 4 * len(items)) // (2 * len(items))))
    for i, (item, timing) in enumerate(zip(items, context["timings"])):
        y = top + 33 + i * height
        accent = theme["accent"] if i == len(items) - 1 else theme["detail"]
        fraction = item["value"] / upper
        layers.append(label(group, "数据标签", item["label"], (left, y+height*.13, width*.31, height*.33),
                            theme, timing=timing, size=48))
        layers.append(label(group, "显示数值", mg_specs.metric_label(item, spec["unit"]),
                            (left, y+height*.48, width*.31, height*.46), theme, timing=part(timing, "accent"),
                            size=64 if mode == "editorial" else 48, motion="count"))
        bar_y = y + height * .49
        if mode == "icons":
            step = plot_w / cells
            box_h = min(64, height * .45)
            for slot in range(cells):
                x = plot_x + step * slot
                box_w = step * .73
                box = (x, bar_y - box_h / 2, box_w, box_h)
                layers.append(graphic(group, "空白图标", box, accent, opacity=.20, shape="pill"))
                filled = min(1, max(0, cells * fraction - slot))
                if filled * box_w >= 1:
                    layers.append(graphic(group, "图标计量", (x, box[1], filled * box_w, box_h), accent,
                                          timing=part(timing, "accent", delay=slot*.036, seconds=context["seconds"]),
                                          motion="iris", shape="pill"))
        else:
            bar_h = min(42, height * .25) if mode == "editorial" else 7
            layers.append(graphic(group, "数值底线", (plot_x, bar_y, plot_w, bar_h), accent, opacity=.25))
            if plot_w * fraction >= 1:
                layers.append(graphic(group, "数值长度", (plot_x, bar_y, plot_w * fraction, bar_h), accent,
                                      timing=part(timing, "accent"), motion="reveal"))
            if mode == "ruler":
                marker = graphic(group, "数值扫描线", (plot_x - 8, bar_y-20, 16, 47), accent,
                                 timing=part(timing, "accent"), motion="reveal")
                marker["keys"] = [
                    {"t": timing["start"], "x": plot_x-8, "y": bar_y-20},
                    {"t": min(context["seconds"], timing["start"] + timing["motion_duration"]),
                     "x": plot_x + plot_w*fraction - 8, "y": bar_y-20},
                ]
                layers.append(marker)
    return layers


def columns(context, _mode):
    spec, group, theme = (context[key] for key in ("spec", "group", "theme"))
    left, top, right, bottom = context["area"]
    width, height = right - left, bottom - top
    items = spec["items"]
    if height < 205 or width < 420:
        return chart(context, "editorial")
    upper = mg_specs.scale(spec)
    origin = left + width * .13
    step = (right - origin) / len(items)
    chart_top, baseline = top + max(64, height*.12), bottom - height*.16
    plot_height = baseline - chart_top
    layers = []
    for tick in (0, .5, 1):
        y = baseline - plot_height*tick
        layers += [
            graphic(group, "同尺度横线", (origin, y, right-origin, 3), theme["ink"], opacity=.32),
            label(group, "刻度", mg_specs.metric_label({"value": upper*tick}, spec["unit"]),
                  (left, y-15, origin-left-16, 33), theme, size=30, align="right"),
        ]
    for i, (item, timing) in enumerate(zip(items, context["timings"])):
        x = origin + step*i
        center = x + step*.5
        bar = plot_height*item["value"]/upper
        accent = theme["accent"] if i == len(items)-1 else theme["detail"]
        if bar >= 1:
            layers.append(graphic(group, "数值柱", (center-step*.26, baseline-bar, step*.52, bar), accent,
                                  timing=part(timing,"accent"), motion="reveal", motion_direction="up"))
        layers += [
            label(group, "数据标签", item["label"], (x+10, baseline+9, step-20, height*.14),
                  theme, timing=timing, size=43, align="center"),
            label(group, "显示数值", mg_specs.metric_label(item,spec["unit"]),
                  (x+10, baseline-bar-54, step-20, 50), theme, timing=part(timing,"accent"),
                  size=57, align="center", motion="count"),
        ]
    return layers


def gauges(context, _mode):
    spec, group, theme, ratio = (context[key] for key in ("spec","group","theme","ratio"))
    left, top, right, bottom = context["area"]
    width, height = right-left, bottom-top
    if spec["unit"] != "%" or width < 460 or height < 180:
        return chart(context,"bars")
    items = spec["items"]
    step = width/len(items)
    aspect = 256/81 if ratio == "9:16" else 1
    diameter = min(step*.74/aspect, height*.68)
    if diameter < 100:
        return chart(context,"bars")
    center_y = top + height*.40
    portrait = ratio == "9:16"
    value_height, value_size = (40, 91) if portrait else (72, 70)
    layers = []
    for i, (item, timing) in enumerate(zip(items,context["timings"])):
        x = left + step*i
        box = circle(x+step/2,center_y,diameter,ratio)
        accent = theme["accent"] if i == len(items)-1 else theme["detail"]
        layers.append(graphic(group,"完整刻度环",box,accent,shape="ring",opacity=.17,stroke_width=7))
        if item["value"] > 0:
            layers.append(graphic(group,"百分比进度弧",box,accent,timing=part(timing,"accent"),
                                  motion="trace",shape="gauge",arc_sweep=item["value"]*3.6,stroke_width=7))
        layers += [
            label(group, "显示数值", mg_specs.metric_label(item, "%"),
                  (x + step * .15, center_y - value_height / 2, step * .7, value_height),
                  theme, timing=part(timing, "accent"), size=value_size, align="center", motion="count"),
            label(group,"数据标签",item["label"],(x+10,center_y+diameter/2+12,step-20,height*.21),
                  theme,timing=timing,size=58 if portrait else 47,align="center"),
        ]
    return layers


def continuous_path(context, mode):
    """Lay out the whole path once and reveal only the spoken prefix of it."""
    plan = context["row"].get("_path")
    if not plan:
        return []
    group, theme, area = (context[key] for key in ("group", "theme", "area"))
    left, top, right, bottom = area
    width, height = right-left, bottom-top
    count = plan["count"]
    columns = 1 if context["ratio"] == "9:16" else count if count <= 4 else (count+1)//2
    rows = (count+columns-1)//columns
    dx, dy = width/columns, height/rows
    w, h = min(dx*.80, width*.75), min(dy*.61, height*.38)
    if w < 95 or h < 32:
        return []
    prefix = plan["previous"]
    cells = [(text, None) for text in prefix]
    cells.extend((context["spec"]["items"][i]["label"], context["timings"][i]) for i in plan["indices"])
    layers = []
    for i, (text, cue) in enumerate(cells):
        identity = f'{plan["origin"]}-{plan["offset"]+i}'
        r, c = divmod(i, columns)
        cx = left + dx*((columns-1-c if r%2 else c)+.5)
        cy = top + dy*(r+.5)
        if i:
            if c:
                sign = -1 if r%2 else 1
                a, b = (cx-sign*(dx-w/2), cy), (cx-sign*w/2, cy)
            else:
                a, b = (cx, cy-dy+h/2), (cx, cy-h/2)
            edge = route(group, "因果路径" if plan["kind"] == "cause" else "步骤连接", a, b,
                         theme["accent"], part(cue, "connector") if cue else None, wide=bool(c))
            edge["continuity_key"] = f"edge-{identity}"
            layers.append(edge)
            size = min(24, h*.26, (dx-w if c else dy-h)*.48)
            tip = (b[0]-size if c and sign > 0 else b[0] if c else b[0]-size/2,
                   b[1]-size/2 if c else b[1]-size, size, size)
            layers.append(graphic(group, "流程方向", tip, theme["accent"], shape="arrow",
                                  timing=part(cue, "accent") if cue else None, motion="fade",
                                  continuity_key=f"edge-{identity}-tip", motion_direction=edge["motion_direction"]))
        box = (cx-w/2, cy-h/2, w, h)
        panel = graphic(group, "步骤底板", box, theme["panel"], radius=min(theme.get("radius", 18), h*.25),
                        timing=part(cue, "panel") if cue else None, motion="fade",
                        ppt_border=theme["accent"], ppt_width=3)
        copy = label(group, "步骤内容", text, (box[0]+8, box[1], w-16, h), theme, timing=cue,
                     align="center", size=min(54, h*.56, max(26, (w-22)/max(1, len(text)) * (1.8 if h>100 else 1))),
                     motion="fade")
        copy["ppt_valign"] = "center"
        for suffix, item in (("panel", panel), ("label", copy)):
            item["continuity_key"] = f"node-{identity}-{suffix}"
            # The last visible node stays emphasized until the next narration cue.
            dim = .52 if suffix == "panel" else .76
            if i+1 < len(prefix):
                item["opacity"] = dim
            elif i+1 < len(cells) and cells[i+1][1]:
                at = cells[i+1][1]["start"]
                item["keys"] = [dict(t=t, x=item["x"], y=item["y"], opacity=value, easing="smooth")
                                for t, value in ((at, 1), (min(at+.2, context["seconds"]), dim))]
            layers.append(item)
    return layers


def steps(context, mode):
    left, top, right, bottom = context["area"]
    width, height = right - left, bottom - top
    group, theme, ratio, seconds = (context[key] for key in ("group", "theme", "ratio", "seconds"))
    items, cues = context["spec"]["items"], context["timings"]
    tall = ratio == "9:16" or width / len(items) < 265
    if len(items) < 2 or height < 180 or width < 360:
        return []
    span = (height if tall else width) / len(items)
    marker = min(98, span * (.42 if tall else .32), height * .27)
    centers = [(left + min(width*.16, 165), top + span*(i+.5)) if tall else
               (left + span*(i+.5), top + height*(.31 if i % 2 == 0 or mode == "timeline" else .48))
               for i in range(len(items))]
    pins = [circle(cx, cy, marker, ratio) for cx, cy in centers]
    pin_shape = {"flat": "spark", "geometry": "diamond", "blueprint": "diamond"}.get(theme["motif"], "ellipse")
    layers = []
    for i, (item, timing, (cx, cy), pin) in enumerate(zip(items, cues, centers, pins)):
        accent = theme["accent"] if i % 2 == 0 else theme["detail"]
        if i:
            previous_x, previous_y = centers[i-1]
            start = (previous_x, previous_y+marker/2) if tall else (previous_x+pin[2]/2,previous_y)
            end = (cx, cy-marker/2) if tall else (cx-pin[2]/2, cy)
            lead = min(.30, (timing["start"] - cues[i-1]["start"])/2, seconds - timing["start"])
            draw = part(timing, "connector", delay=-lead, length=2*lead, seconds=seconds)
            path_name = "因果路径" if mode == "cause" else f"步骤连接 {i}"
            layers.append(route(group, path_name, start, end, accent, draw, wide=not tall))
            if mode == "cause":
                tip = circle(*end, marker * .22, ratio)
                layers.append(graphic(group, "因果箭头", tip, accent, shape="arrow", motion="pop",
                                      timing=part(timing, "accent"), motion_direction="down" if tall else "right"))
        halo = circle(cx, cy, marker*1.29, ratio)
        layers.append(graphic(group, "节点外圈", halo, accent, timing=part(timing,"accent"),
                              motion="trace", shape="ring", opacity=.63, stroke_width=4))
        layers.append(graphic(group, "流程节点", pin, accent, timing=part(timing,"panel"),
                              motion="pop" if theme["motif"] == "flat" else "iris", shape=pin_shape))
        if tall:
            x = cx + pin[2]*.76
            box = (x, cy-span*.43, right-x, span*.86)
        else:
            y = cy + marker*.72
            box = (cx-span*.45, y, span*.9, bottom-y)
        layers.append(label(group, "步骤内容", item["label"], box, theme, timing=timing,
                            size=56, align="left" if tall else "center", direction="up"))
    return layers


def cause_pairs(context, _mode):
    """One independently timed source and result per row, with no cross-row link."""
    left, top, right, bottom = context["area"]
    width, height = right-left, bottom-top
    group, theme, items, cues = context["group"], context["theme"], context["spec"]["items"], context["timings"]
    links = context["row"].get("relations") or []
    pairs = sorted(((link.get("from_point", 0)-1, link["point"]-1) for link in links))
    used = {index for pair in pairs for index in pair}
    if not pairs or len(used) != len(pairs)*2 or min(used) < 0 or max(used) >= len(items):
        return []
    rest = [i for i in range(len(items)) if i not in used]
    span = height/(len(pairs)+.52*len(rest))
    layers = []
    for slot, (a,b) in enumerate(pairs):
        source, result = cues[a], cues[b]
        tone = theme["accent"] if slot % 2 == 0 else theme["detail"]
        y = top+span*(slot+.5)
        h = min(span*.79, 165)
        size = min(58, h*.54)
        layers.extend([
            graphic(group, "原因标线", (left+width*.03, y-h*.35, 9, h*.7), tone,
                    timing=part(source,"panel"), motion="reveal", radius=4),
            label(group, "原因", items[a]["label"], (left+width*.05, y-h/2, width*.35, h),
                  theme, timing=source, motion="rise", size=size),
            graphic(group, "独立因果箭头", (left+width*.415, y-h*.13, width*.10, h*.26),
                    tone, timing=part(result,"connector"), motion="reveal", shape="arrow", motion_direction="right"),
            graphic(group, "结果底色", (left+width*.55, y-h/2, width*.42, h), tone,
                    timing=part(result,"panel"), motion="center-wipe", radius=18, opacity=.15),
            label(group, "对应结果", items[b]["label"], (left+width*.565, y-h/2, width*.39, h),
                  theme, timing=result, motion="slide", size=size, align="center"),
        ])
    for slot, index in enumerate(rest):
        box = (left, top+span*(len(pairs)+slot*.52), width, span*.52)
        layers.append(label(group, "补充信息", items[index]["label"], box, theme, timing=cues[index],
                            size=min(43, span*.34), align="center", motion="fade"))
    return layers


def impact_chain(context, _mode):
    """Let each arrow sit in the shared horizontal span of two adjacent steps."""
    left, top, right, bottom = context["area"]
    width, height = right-left, bottom-top
    group, theme, items, cues = context["group"], context["theme"], context["spec"]["items"], context["timings"]
    if not 2 <= len(items) <= 6:
        return []
    span = height/len(items)
    layers = []
    for i, (item, cue) in enumerate(zip(items, cues)):
        offset = width*.43*i/(len(items)-1)
        x, y = left+offset, top+i*span
        tone = theme["detail"] if not i else theme["accent"]
        if i:
            shared = width*(.57-.43/(len(items)-1))
            arrow = min(span*.29, shared*.45)
            layers.append(graphic(group, "影响传导", (x+(shared-arrow)/2, y-span*.14, arrow, span*.28), tone,
                                  timing=part(cue,"connector"), shape="arrow", motion="reveal", motion_direction="down"))
        layers.extend([
            graphic(group,"影响区域",(x,y+span*.14,width*.57,span*.72), tone, timing=part(cue,"panel"),
                    motion="reveal", opacity=.10+.12*(i+1)/len(items), radius=min(16,span*.17)),
            label(group,"因果阶段",item["label"],(x+width*.016, y+span*.14, width*.538, span*.72),
                  theme, timing=cue, motion="slide", size=min(56,span*.50), align="center")
        ])
    return layers


def reference_search(context, _mode):
    """Locate a passage in a document, then transfer the selected material to the output."""
    left, top, right, bottom = context["area"]
    w, h = right-left, bottom-top
    group, theme, items, cues = context["group"], context["theme"], context["spec"]["items"], context["timings"]
    if not 2 <= len(items) <= 5:
        return []
    first, accent, ink = cues[0], theme["accent"], theme["ink"]
    scan = next((i for i, item in enumerate(items[1:-1], 1) if re.search(
        "查找|检索|查阅|翻阅|搜索|定位|筛选|提取", item["label"] + (item.get("trigger") or ""))), 0)
    scan = min(len(items)-2, max(1,scan))
    # Establish the blank document immediately. Its actual labels and search
    # stay locked to the narrated words, even after a long spoken introduction.
    first = {"start": min(first["start"], .22), "motion_duration": .30, "motion_ease": "smooth"}
    layers = [
        graphic(group, "资料页背板", (left+w*.034, top+h*.067, w*.42, h*.919), accent,
                timing=first, motion="rise", opacity=.24, radius=20),
        graphic(group, "资料页", (left+w*.017, top, w*.42, h*.94), theme["panel"],
                timing=first, motion="rise", radius=20),
        graphic(group, "资料页装订线", (left+w*.021, top+h*.05, 8, h*.84), accent,
                timing=first, motion="reveal", radius=4)
    ]
    for i in range(scan+1):
        box = (left+w*.055, top+h*(.025+i*.46/(scan+1)), w*.36, h*.45/(scan+1))
        layers.append(label(group, "检索对象", items[i]["label"], box, theme,
                            timing=cues[i], size=min(51, box[3]*.72), motion="reveal"))
    for i in range(4):
        line = (left+w*.062, top+h*(.54+i*.093), w*(.23 if i==3 else .31), h*.024)
        layers.append(graphic(group,"文档行",line,ink,opacity=.21,timing=first,motion="reveal",radius=4))
    at = cues[scan]["start"]
    until = min(context["seconds"]-.02, at+1.12, cues[scan+1]["start"])
    if until-at >= .15:
        x, y = left+w*.05, top+h*.508
        layers.append(graphic(group,"定位段落",(x,y,w*.346,h*.087),accent,opacity=.39,start=at,radius=5,
                              keys=[{"t":at,"x":x,"y":y}, {"t":round(until,3),"x":x,"y":y+h*.186,"easing":"out"}]))
    else:
        layers.append(graphic(group,"定位段落",(left+w*.05,top+h*.694,w*.346,h*.087),
                              accent, timing=part(cues[scan],"accent"), motion="reveal",opacity=.39,radius=5))
    span = h/(len(items)-scan-1)
    for j in range(scan+1, len(items)):
        cue = cues[j]
        y = top+span*(j-scan-.5)
        last = j==len(items)-1
        if j == scan+1:
            layers.append(route(group,"提取证据",(left+w*.45,top+h*.737),(left+w*.562,y),
                                accent,part(cue,"connector"),stroke=7))
        else:
            layers.append(graphic(group,"整合方向",(left+w*.755,y-span*.625,w*.027,span*.25),
                                  accent, timing=part(cue,"connector"),motion="reveal",shape="arrow",motion_direction="down"))
        size = min(span*.68,h*.35)
        layers.extend([
            graphic(group,"输出区域" if last else "摘录区域",(left+w*.57,y-size/2,w*.40,size),
                    accent if last else theme["detail"],timing=part(cue,"panel"),opacity=.21 if last else .10,
                    motion="center-wipe",radius=18),
            label(group,"输出结果" if last else "相关信息",items[j]["label"], (left+w*.584,y-size/2,w*.37,size),
                  theme, timing=cue, motion="rise" if last else "slide", align="center",size=min(56,size*.56))
        ])
    return layers


def step_cards(context, _mode):
    left, top, right, bottom = context["area"]
    width, height = right - left, bottom - top
    group, theme, ratio, seconds = (context[key] for key in ("group", "theme", "ratio", "seconds"))
    items, cues = context["spec"]["items"], context["timings"]
    tall = ratio == "9:16" or width / len(items) < 295
    span = (height if tall else width) / len(items)
    gap = min(46, span * .22)
    card_width = width * .89 if tall else span - gap
    card_height = span - gap if tall else min(244, height * .65)
    if len(items) < 2 or card_width < 210 or card_height < 54:
        return []
    layers = []
    for i, (item, cue) in enumerate(zip(items, cues)):
        x = left + (width-card_width)/2 if tall else left + i*span + gap/2
        y = top + i*span + gap/2 if tall else top + (height-card_height)/2
        tone = theme["accent"] if i % 2 == 0 else theme["detail"]
        if i:
            start = (x + card_width/2, y-gap+4) if tall else (x-gap+4, y+card_height/2)
            end = (start[0], y-4) if tall else (x-4, start[1])
            lead = min(.22, (cue["start"] - cues[i-1]["start"]) / 2)
            layers.append(route(group, "步骤卡片连线", start, end, tone,
                                part(cue,"connector",delay=-lead,length=2*lead,seconds=seconds),
                                wide=not tall,stroke=6))
        panel = part(cue,"panel")
        marker_size = min(56, card_height*.43, card_width*(.077 if ratio=="9:16" else .22))
        badge = circle(x+card_width*.145, y+card_height/2, marker_size, ratio)
        text_x = x + card_width*.28
        layers.extend([
            graphic(group,"步骤卡片",(x,y,card_width,card_height),theme["panel"],timing=panel,
                    motion="center-wipe",radius=24,opacity=.86),
            graphic(group,"步骤卡片标记",badge,theme["ink"],timing=part(cue,"accent"),motion="stamp",shape="ellipse"),
            label(group,"步骤序号",str(i+1),badge,{**theme,"ink":theme["panel"]},
                  timing=part(cue,"accent"),motion="stamp",size=marker_size*.66 if ratio=="16:9" else marker_size*1.60,
                  align="center"),
            label(group,"步骤内容",item["label"],(text_x,y+card_height*.30,x+card_width-text_x-18,card_height*.61),
                  theme,timing=cue,motion="diagonal-wipe",size=50),
        ])
    return layers


def process_rail(context, _mode):
    left, top, right, bottom = context["area"]
    width, height = right-left, bottom-top
    group, theme, ratio, seconds = (context[key] for key in ("group","theme","ratio","seconds"))
    items, cues = context["spec"]["items"], context["timings"]
    tall = ratio=="9:16" or width/len(items) < (190 if all(len(item["label"])<=12 for item in items) else 250)
    span = (height if tall else width)/len(items)
    if len(items) < 2 or height < 150 or span < (63 if tall else 160):
        return []
    centers = [(left+width*.17,top+span*(i+.5)) if tall else (left+span*(i+.5),top+height*.42)
               for i in range(len(items))]
    track = route(group,"流程轨道",centers[0],centers[-1],theme["accent"],
                  part(cues[0],"connector"),wide=not tall,stroke=7,opacity=.28)
    layers = [track]
    marker = min(50, span*.38, height*.24)
    for i,(item,cue,(cx,cy)) in enumerate(zip(items,cues,centers)):
        tone = theme["detail"] if i == len(items)-1 else theme["accent"]
        if i:
            previous = centers[i-1]
            lead = min(.30, (cue["start"]-cues[i-1]["start"])*.7)
            transit = part(cue,"connector",delay=-lead,length=lead,seconds=seconds)
            layers.append(route(group,"进度连线",previous,(cx,cy),tone,transit,wide=not tall,stroke=9))
            arrival = cue["start"]
            if arrival-transit["start"] >= .09:
                origin = circle(*previous,marker*.45,ratio)
                target = circle(cx,cy,marker*.45,ratio)
                layers.append(graphic(group,"推进光点",origin,tone,shape="ellipse",timing=transit,
                                      end=min(seconds,arrival+.06),keys=[
                                          {"t":transit["start"],"x":origin[0],"y":origin[1]},
                                          {"t":arrival,"x":target[0],"y":target[1]},
                                      ]))
        layers.append(graphic(group,"进度节点",circle(cx,cy,marker,ratio),tone,
                              timing=part(cue,"panel"),shape="diamond",motion="stamp"))
        text_box = (cx+width*.10,cy-span*.42,right-cx-width*.11,span*.84) if tall else (
            cx-span*.45,cy+marker*.70,span*.90,bottom-cy-marker*.70)
        layers.append(label(group,"步骤内容",item["label"],text_box,theme,timing=cue,
                            motion="center-wipe",size=min(55, span*.26) if not tall else 53,align="left" if tall else "center"))
    return layers


def peer_grid(context, mode):
    left, top, right, bottom = context["area"]
    width, height = right-left, bottom-top
    group, theme, row, ratio, seconds = (context[key] for key in ("group", "theme", "row", "ratio", "seconds"))
    items, cues = context["spec"]["items"], context["timings"]
    nested = mode == "containment"
    if not items or not nested and len(items) < 2 or width < 440 or height < 145:
        return []
    cols = min(len(items), 2 if ratio == "9:16" else 3)
    rows = (len(items) + cols - 1) // cols
    shape = {"geometry": "diamond", "flat": "spark", "blueprint": "diamond"}.get(theme.get("motif"), "ellipse")
    layers = []
    if nested:
        entrance = part(cues[0], "panel", delay=-.16, seconds=seconds)
        root = row.get("root") or row["title"]
        strip = min(90, height*.28)
        layers.append(graphic(group, "包含范围", (left, top, width, height), theme["accent"],
                              timing=entrance, motion="reveal", opacity=.14, radius=24))
        layers.append(label(group, "上位概念", root, (left+23, top+5, width-46, strip-5), theme,
                            timing=entrance, size=48))
        left, top, right, bottom = left+18, top+strip, right-18, bottom-18
        width, height = right-left, bottom-top
    gap = min(24, height*.06)
    tile_w = (width-gap*(cols-1))/cols
    tile_h = (height-gap*(rows-1))/rows
    for i, (item, cue) in enumerate(zip(items,cues)):
        col, line = i % cols, i // cols
        x, y = left+col*(tile_w+gap), top+line*(tile_h+gap)
        name = "包含成员" if nested else "并列要点"
        tone = theme["accent"]
        marker = min(36, tile_h*.25, tile_w*.10)
        icon = circle(x+tile_w*.12, y+tile_h*.50, marker, ratio)
        label_x = max(x+tile_w*.23, icon[0]+icon[2]+12)
        text_h = min(tile_h*.80, 108)
        layers.extend([
            graphic(group, name+"底板", (x,y,tile_w,tile_h), theme["panel"], timing=part(cue,"panel"),
                    motion="center-wipe" if nested else "reveal", radius=13),
            graphic(group, name+"标记", icon, tone, timing=part(cue,"accent"), motion="iris", shape=shape),
            label(group, name, item["label"], (label_x,y+(tile_h-text_h)/2,x+tile_w-label_x-12,text_h), theme,
                  timing=cue, size=min(55,max(27,tile_h*.52))),
        ])
    return layers


def peer_rows(context, _mode):
    left, top, right, bottom = context["area"]
    width = right - left
    group, theme = context["group"], context["theme"]
    items, cues = context["spec"]["items"], context["timings"]
    span = (bottom - top) / len(items)
    if len(items) < 2 or width < 360 or span < 45:
        return []
    layers = []
    for i, (item, cue) in enumerate(zip(items, cues)):
        y = top + i*span
        direction = "left" if i % 2 else "right"
        layers.extend([
            graphic(group, "并列标记", (left, y+span*.19, 8, span*.52), theme["accent"],
                    timing=part(cue, "panel"), motion="reveal", motion_direction="down", radius=4),
            label(group, "并列要点", item["label"], (left+30, y+span*.10, width-36, span*.72), theme,
                  timing=cue, size=min(58, max(28, span*.48)), motion="slide", direction=direction),
            graphic(group, "并列分隔线", (left+30, y+span*.85, width-36, 3), theme["detail"],
                    timing=part(cue, "accent"), motion="reveal", motion_direction=direction, opacity=.42),
        ])
    return layers


def relation_rows(context, mode):
    left, top, right, bottom = context["area"]
    width, height = right-left, bottom-top
    group, theme, row, seconds = (context[key] for key in ("group", "theme", "row", "seconds"))
    items, cues = context["spec"]["items"], context["timings"]
    links = [link for link in row.get("relations", []) if 1 <= link["point"] <= len(items)]
    if not links or width < 480 or height < 150:
        return []
    used = {link["point"] for link in links} | {link.get("from_point") for link in links}
    other = [i for i in range(len(items)) if i+1 not in used]
    gap = min(15, height*.035)
    span = height / (len(links) + bool(other))
    height_unit = span-gap
    split = left+width*.37
    target_x = left+width*.63
    layers = []
    for index, link in enumerate(links):
        kind, position = link["kind"], link["point"]-1
        name = storyboard_visuals.EFFECTS[kind][0]
        cue = cues[position]
        if match := motion_sync.find_quoted_anchor(row.get("cues", []), link["to"], link["trigger"], row["start"], row["end"]):
            beat = {**cue["beat"], "id": m.uid(), "cue": link["trigger"], "basis": match[1]}
            cue = {**cue, "start": max(0, min(seconds-.02, match[0]-row["start"])), "beat": beat}
        source = link.get("source_label")
        if index_from := link.get("from_point"):
            if index_from <= len(items):
                source = items[index_from-1]["label"]
        source = source or (row.get("root") if kind in {"containment", "condition"} else "") or storyboard_visuals.source_term(link)
        edge = link["condition"] or {"input": "用作输入", "sequence": "随后", "cause": "促成", "containment": "包含"}.get(kind, name)
        directed = kind in {"input", "sequence", "cause", "condition", "prerequisite", "delegation"}
        tone = theme["detail"] if kind in {"containment", "parallel", "contrast"} else theme["accent"]
        y = top+index*span
        size = min(51,max(24,height_unit*.42))
        left_box = (left,y,split-left-8,height_unit)
        right_box = (target_x+10,y,right-target_x-10,height_unit)
        source_beat = part(cue,"panel",delay=-.14,seconds=seconds)
        layers.extend([
            graphic(group, name+"来源底板", left_box, theme["panel"], timing=source_beat, motion="center-wipe", radius=12),
            graphic(group, name+"目标底板", right_box, theme["panel"], timing=part(cue,"panel"), motion="reveal", radius=12),
            label(group, name+"来源", source, (left+11,y+height_unit*.14,split-left-30,height_unit*.72), theme,
                  timing=part(cue,"accent",delay=-.10,seconds=seconds),size=size,align="center"),
            label(group, name+"目标", items[position]["label"],
                  (target_x+19,y+height_unit*.14,right-target_x-28,height_unit*.72),theme,timing=cue,size=size,align="center"),
            label(group, name+"关系", edge,(split+9,y,target_x-split-18,height_unit*.55),theme,
                  timing=part(cue,"accent"),size=min(size,37),align="center"),
            graphic(group, name+"连线", (split+8,y+height_unit*.66,target_x-split-16,max(4,height_unit*.12)),tone,
                    timing=part(cue,"connector"),motion="reveal" if directed else "trace",shape="arrow" if directed else "line",
                    motion_direction="right",stroke_width=4),
        ])
        if mode == "handoff" and kind == "input":
            end = cue["start"]
            start = max(0, end - .38)
            if end - start >= .10:
                dot = circle(split+12, y+height_unit*.72, min(28, height_unit*.28), context["ratio"])
                layers.append(graphic(group, "传递中的输入", dot, tone, shape="pill", start=start,
                                      end=min(seconds, end+.08), keys=[
                                          {"t": start, "x": dot[0], "y": dot[1], "scale": .72},
                                          {"t": end, "x": target_x-dot[2], "y": dot[1], "scale": 1,
                                           "easing": "out"},
                                      ]))
    for col,i in enumerate(other):
        pad = width/len(other)
        box = (left+col*pad, bottom-span+gap, pad-9, height_unit)
        layers.append(label(group,"同镜要点",items[i]["label"],box,theme,timing=cues[i],size=38,align="center"))
    return layers


def prerequisite(context, _mode):
    """Trace a dependency between two spoken beats without inventing a verdict."""
    group, theme, seconds = (context[k] for k in ("group", "theme", "seconds"))
    x, y, right, bottom = context["area"]
    width, height = right-x, bottom-y
    left, goal = context["spec"]["items"]
    first, last = context["timings"]
    wide = context["ratio"] == "16:9" and width >= 1.6 * height
    w = width * (.355 if wide else .86)
    h = min(height * (.54 if wide else .31), 228 if wide else 168)
    cx, cy = x+width/2, y+height/2
    dx, dy = (width*.302, 0) if wide else (0, height*.31)
    ox, oy = (dx-w/2, 0) if wide else (0, dy-h/2)
    a, b = (cx-ox, cy-oy), (cx+ox, cy+oy)
    layers = []
    for node, cue, name, center, tone in (
            (left, first, "前提", (cx-dx, cy-dy), theme["accent"]),
            (goal, last, "目标", (cx+dx, cy+dy), theme["detail"])):
        px, py = center
        layers.extend([
            graphic(group, name+"底板", (px-w/2, py-h/2, w, h), theme["panel"],
                    timing=part(cue, "panel", delay=-.12, seconds=seconds), motion="reveal", radius=h*.13),
            graphic(group, name+"标记", (px-w*.12, py-h*.32, w*.24, max(3, h*.028)), tone,
                    timing=part(cue, "accent"), motion="reveal", shape="pill"),
            label(group, name+"关键词", node["label"], (px-w*.45, py-h*.16, w*.90, h*.6),
                  theme, timing=cue, motion="rise", align="center", size=min(68, max(32, h*.35))),
        ])
    span = max(0, last["start"]-first["start"])
    travel = min(1.15, span*.75)
    trace = part(last, "connector", delay=-travel, length=travel, seconds=seconds)
    line = (a[0], cy-2.5, 2*ox, 5) if wide else (cx-2.5, a[1], 5, 2*oy)
    layers.append(graphic(group, "前提到目标", line, theme["accent"], timing=trace, motion="reveal",
                          motion_direction="right" if wide else "down"))
    if travel >= .12:
        dot = circle(*a, min(26, h*.18), context["ratio"])
        end = last["start"]
        layers.append(graphic(group, "条件传递", dot, theme["accent"], shape="ellipse",
                              start=trace["start"], end=min(seconds, end+.08), keys=[
                                  {"t": trace["start"], "x": dot[0], "y": dot[1], "scale": .65},
                                  {"t": end, "x": dot[0]+2*ox, "y": dot[1]+2*oy,
                                   "scale": 1, "easing": "smooth"}]))
    layers.append(graphic(group, "目标连接点", circle(*b, min(h*.28, 44), context["ratio"]),
                          theme["detail"], shape="ring", motion="trace", stroke_width=5,
                          timing=part(last, "accent")))
    return layers


def delegation(context, assignments):
    group, theme, row, seconds = (context[k] for k in ("group", "theme", "row", "seconds"))
    left, top, right, bottom = context["area"]
    width, height = right - left, bottom - top
    items, cues = context["spec"]["items"], context["timings"]
    # The source and the task can be keywords. Only destinations receive a node.
    endpoints = sorted({link["point"] - 1 for link in assignments if 1 <= link["point"] <= len(items)})
    if not endpoints or width < 400 or height < 180:
        return []
    root = row.get("root") or storyboard_visuals.source_term(assignments[0])
    center = (left + right) / 2
    h, w = min(104, height*.24), min(440, width*.64/len(endpoints))
    source_y, target_y = top + height*.08, bottom - height*.30
    split = (source_y + h + target_y) / 2
    font = min(52, h*.58)
    layers = [
        graphic(group, "发令者底板", (center-w/2, source_y, w, h), theme["panel"], radius=16),
        label(group, "发令者", root, (center-w/2+10, source_y+8, w-20, h-16), theme, size=font, align="center"),
    ]
    xs = [left + (i + .5) * width / len(endpoints) for i in range(len(endpoints))]
    common = part(cues[endpoints[0]], "connector", delay=-.17, length=.24, seconds=seconds)
    color = theme["accent"]
    layers.append(route(group, "派发主干", (center, source_y+h), (center, split), color, common, wide=False))
    for cx, index in zip(xs, endpoints):
        timing = cues[index]
        trace = part(timing, "connector", delay=-.10, length=.28, seconds=seconds)
        if cx != center:
            layers.append(route(group, "派发横线", (center, split), (cx, split), color, trace))
        layers.extend([
            route(group, "派发路径", (cx, split), (cx, target_y-6), color, trace, wide=False),
            graphic(group, "任务派发箭头", (cx-12, target_y-25, 24, 22), color, shape="arrow",
                    timing=trace, motion="fade", motion_direction="down"),
            graphic(group, "接收者底板", (cx-w/2, target_y, w, h), theme["panel"], radius=16,
                    timing=part(timing, "panel"), motion="fade"),
            label(group, "接收者", items[index]["label"], (cx-w/2+10, target_y+8, w-20, h-16), theme,
                  timing=timing, size=font, align="center", motion="fade"),
        ])
    return layers


def branches(context, _mode):
    group, theme, row, ratio, seconds = (context[key] for key in ("group","theme","row","ratio","seconds"))
    left, top, right, bottom = context["area"]
    width, height = right-left, bottom-top
    items, cues = context["spec"]["items"], context["timings"]
    assignments = [link for link in row.get("relations", []) if link["kind"] == "delegation"]
    if assignments:
        return delegation(context, assignments)
    row_height = height / len(items)
    if width < 535 or row_height < 80:
        return []
    root = row.get("root", "")
    has_root_label = bool(root and root != row["title"])
    source_right = left + width * (.30 if has_root_label else .15)
    split = left + width*.43
    target_x = left + width*.60
    center = top+height*.50
    size = min(100, height*.25, width*.11 if ratio=="16:9" else width*.055)
    knot = circle(split,center,size*.61,ratio)
    accent = theme["accent"]
    first = cues[0]
    common = part(first,"connector",delay=-.16,seconds=seconds)
    root_h = min(height*.45,136)
    portrait = ratio == "9:16"
    root_text_height = min(root_h * .78, 40) if portrait else root_h * .78
    root_entry = part(first, "panel", delay=-.22, seconds=seconds)
    layers = []
    if has_root_label:
        layers.append(graphic(group, "判断节点", (left, center - root_h / 2, source_right - left, root_h),
                              theme["panel"], timing=root_entry, motion="reveal", shape="pill"))
        layers.append(label(group, "判断条件", root, (left + 12, center - root_text_height / 2,
                            source_right - left - 24, root_text_height), theme,
                            timing={**root_entry, "motion_duration": .18},
                            size=57 if portrait else 48, align="center"))
    else:
        layers.append(graphic(group, "判断节点", circle(source_right, center, size * .72, ratio), accent,
                              timing=part(first, "accent", delay=-.22, seconds=seconds),
                              motion="trace", shape="ring", stroke_width=6))
    layers.extend([
        route(group, "主干连线", (source_right, center), (split, center), accent, common),
        graphic(group, "分流触点", knot, accent, timing=part(first, "accent"), shape="diamond", motion="iris"),
    ])
    conditions = {link["point"]: link["condition"] for link in row.get("relations", [])
                  if link["kind"] == "condition" and link["condition"]}
    for i, (item,timing) in enumerate(zip(items,cues)):
        cy = top + row_height*(i+.5)
        tone = accent if i % 2 == 0 else theme["detail"]
        lead = min(.20, timing["start"])
        trace = part(timing,"connector",delay=-lead,length=.44,seconds=seconds)
        layers.append(route(group, f"条件路径 {i+1}", (split, center), (target_x, cy), tone, trace))
        layers.append(graphic(group,"分支端点",circle(target_x,cy,size*.36,ratio),tone,
                              timing=part(timing,"accent"),motion="pop",shape="ellipse"))
        start_x = target_x + max(28, knot[2]*.55)
        text_w = right-start_x
        condition = conditions.get(i+1)
        condition_height = min(row_height * .37, 36) if portrait else row_height * .37
        outcome_height = min(row_height * .48, 58) if portrait else row_height * .48
        if condition:
            layers.append(label(group, "分支条件", condition,
                                (start_x, cy - condition_height - 5, text_w, condition_height),
                                theme, timing=part(timing, "accent"), size=51 if portrait else 38))
        layers.append(label(group, "分支结果", item["label"], (start_x, cy if condition else cy - outcome_height / 2,
                            text_w, outcome_height), theme, timing=timing, size=63 if portrait else 52))
    return layers


def exchange(context, _mode):
    left, top, right, bottom = context["area"]
    group, theme, row = (context[k] for k in ("group", "theme", "row"))
    items, cues = context["spec"]["items"], context["timings"]
    width, height = right - left, bottom - top
    if not items or width < 520 or height < 160:
        return []
    link = next(link for link in row["relations"] if link["kind"] == "exchange")
    at = cues[link["point"] - 1]
    if phrase := re.search(r"(?:多轮|反复|互相)(?:对话|讨论|协商|交流)", row["spoken"]):
        if match := motion_sync.find_anchor(row.get("cues", []), phrase[0], row["start"], row["end"]):
            at = {**at, "start": match[0] - row["start"],
                  "beat": {**at["beat"], "id": m.uid(), "cue": phrase[0], "basis": match[1]}}
    names = [item["label"] for item in items if PEER.search(item["label"])]
    if len(names) < 2:
        names = ["参与者 A", "参与者 B"]
    names = names[:4]
    span = width / len(names)
    w, h = span * .66, min(height * .40, 144)
    y = (top + bottom - h) / 2
    centers = [left + (i + .5) * span for i in range(len(names))]
    layers = []
    for cx, name in zip(centers, names):
        box = (cx-w/2, y, w, h)
        layers.extend([graphic(group, "协商成员", box, theme["panel"], radius=18),
                       label(group, "成员名称", name, (box[0]+12, y+h*.10, w-24, h*.80), theme,
                             size=min(58, h*.43), align="center")])
    for a, b in zip(centers, centers[1:]):
        x0, x1 = a+w/2+5, b-w/2-5
        edge_y = y+h*.30
        for n, direction in enumerate((1, -1)):
            color = theme["accent"] if not n else theme["detail"]
            edge = part(at, "connector", delay=n*.12, length=.22, seconds=context["seconds"])
            layers.append(graphic(group, "同级双向消息", (x0, edge_y+n*22, x1-x0, 16), color,
                                  timing=edge, shape="arrow", motion="reveal",
                                  motion_direction="right" if direction == 1 else "left"))
    if term := next((item["label"] for item in items if re.search(r"共识|统一意见|一致结论", item["label"])), ""):
        # The outcome appears at its own voice beat after the discussion.
        shown = next(t for item, t in zip(items, cues) if item["label"] == term)
        layers.append(label(group, "协商结论", term, (left, y+h+18, width, height*.19), theme,
                            timing=shown, size=47, align="center", motion="fade"))
    return layers


def contrast(context, mode):
    left, top, right, bottom = context["area"]
    width, height = right-left, bottom-top
    group, theme, ratio = (context[key] for key in ("group","theme","ratio"))
    items = context["spec"]["items"]
    if len(items) < 2 or height < 165 or width < 375:
        return []
    tall = ratio == "9:16" or width / len(items) < 280
    step = (height if tall else width) / len(items)
    layers = []
    for i,(item,timing) in enumerate(zip(items,context["timings"])):
        x, y = (left,top+i*step) if tall else (left+i*step,top)
        w, h = (width,step) if tall else (step,height)
        accent = theme["accent"] if i==len(items)-1 else theme["detail"]
        if mode == "comparison-cards":
            card = (x+w*.06, y+h*.16, w*.88, h*.70)
            layers.append(graphic(group, "对照卡片", card, theme["panel"], timing=part(timing, "panel"),
                                  motion="center-wipe", radius=22))
            layers.append(label(group, "对比标签", item["label"], (x+w*.10,y+h*.31,w*.80,h*.42),
                                theme, timing=timing, size=59, align="center", motion="slide",
                                direction="left" if i%2 else "right"))
            layers.append(graphic(group, "对比强调线", (x+w*.22,y+h*.74,w*.56,4), accent,
                                  timing=part(timing, "accent"), motion="reveal",
                                  motion_direction="left" if i%2 else "right"))
            continue
        stamp = circle(x+w*.5,y+h*.30,min(h*.28,w*(.10 if tall else .26)),ratio)
        shape = "diamond" if i%2 else "ellipse"
        layers.extend([
            graphic(group,"对比图形",stamp,accent,timing=part(timing,"panel"),motion="iris",
                    shape=shape,opacity=.81),
            graphic(group,"对比强调线",(x+w*.12,y+h*.55,w*.76,max(3,h*.018)),accent,
                    timing=part(timing,"accent"),motion="reveal",motion_direction="left" if i%2 else "right"),
            label(group,"对比标签",item["label"],(x+w*.10,y+h*.64,w*.80,h*.29),theme,timing=timing,size=59,align="center"),
        ])
        if i:
            box=(x+w*.04,y,w*.92,3) if tall else (x,y+h*.14,3,h*.74)
            layers.append(graphic(group,"对比分界",box,theme["ink"],opacity=.20))
    return layers


def concept(context, mode):
    left, top, right, bottom = context["area"]
    width, height = right-left, bottom-top
    group, theme, ratio = (context[key] for key in ("group","theme","ratio"))
    items, cues = context["spec"]["items"], context["timings"]
    if height < 144 or width < 380:
        return []
    count = len(items)
    layers = []
    lead = part(cues[0],"panel")
    offset = 0
    if mode in ("concept-illustration","callout"):
        offset = width*.32
        center_x, center_y = left+offset*.45, top+height*.47
        size = min(height*.61, offset*(.28 if ratio=="9:16" else .72))
        accent = theme["accent"]
        halo = circle(center_x,center_y,size,ratio)
        core = circle(center_x,center_y,size*.54,ratio)
        layers.append(graphic(group,"图解轮廓",halo,accent,timing=part(cues[0], "accent"),motion="trace",
                              shape="ring",stroke_width=4,opacity=.67))
        layers.append(graphic(group,"概念图形",core,accent,timing=lead,motion="iris",
                              shape="spark" if mode=="concept-illustration" else "diamond"))
        if mode=="callout":
            layers.append(route(group,"图解标注线",(center_x+halo[2]/2,center_y),(left+offset,top+height*.28),
                                theme["detail"],part(cues[0],"connector"),stroke=5))
        else:
            layers.append(graphic(group,"插画高光",circle(center_x+halo[2]*.37,center_y-size*.44,size*.17,ratio),
                                  theme["detail"],timing=lead,motion="pop",shape="ellipse"))
    elif mode=="stacked":
        inset = min(width*.085,135)
        offset = inset*.74
        panel = (left+offset,top+height*.10,width-2*offset,height*.77)
        for delta, tone, opacity in ((-offset*.54,theme["detail"],.15),(offset*.33,theme["accent"],.12)):
            x,y,w,h=panel
            layers.append(graphic(group,"错位衬层",(x+delta,y+delta*.45,w,h),tone,radius=44,opacity=opacity))
        layers.append(graphic(group,"玻璃说明层",panel,theme["panel"],timing=lead,motion="slide",radius=40,opacity=.86))
    content_w = width-offset*1.23
    line_height = height*(.60 if count==1 else .86)/count
    x = left+offset
    y = top + height*(.24 if count==1 else .07)
    for i,(item,timing) in enumerate(zip(items,cues)):
        tone=theme["accent"] if i%2==0 else theme["detail"]
        line_y = y+i*line_height
        layers.extend([
            graphic(group,"画面强调线",(x,line_y+line_height*.80,content_w*(.18 if mode=="type-poster" else .66),
                    max(3,line_height*.034)),tone,timing=part(timing,"accent"),motion="reveal",radius=3),
            label(group,"概念标签",item["label"],(x+8,line_y,content_w-8,line_height*.74),theme,timing=timing,
                  size=76 if count==1 and mode=="type-poster" else 57,direction="up" if i%2==0 else "right"),
        ])
    return layers


def highlight(context, _mode):
    left, top, right, bottom = context["area"]
    width, height = right-left, bottom-top
    group, theme = context["group"], context["theme"]
    items, cues = context["spec"]["items"], context["timings"]
    span = height*.86 / len(items)
    if width < 340 or span < 50:
        return []
    layers = []
    for i,(item,cue) in enumerate(zip(items,cues)):
        x, y = left+width*.04, top+height*.07+i*span
        tone = theme["accent"] if i % 2 == 0 else theme["detail"]
        layers.extend([
            graphic(group,"重点底色",(x,y+span*.20,width*.89,span*.61),tone,opacity=.22,radius=13,
                    timing=part(cue,"accent"),motion="diagonal-wipe"),
            graphic(group,"重点下划线",(x+width*.03,y+span*.77,width*.26,4),tone,
                    timing=part(cue,"accent",delay=.09),motion="reveal",radius=2),
            label(group,"重点词句",item["label"],(x+width*.035,y+span*.22,width*.83,span*.51),
                  theme,timing=cue,motion="center-wipe",size=72 if len(items)==1 else 52),
        ])
    return layers


def screenshot_card(context, _mode):
    image = context["image"]
    if not image or image.get("type") != "screenshot" or not image.get("image_size") or context["limit"] < 2:
        return []
    width, height = image["image_size"]
    left, top, right, bottom = context["area"]
    padding, lift = 18, 8
    if width <= 0 or height <= 0 or min(right-left, bottom-top-lift) < 2*padding+4:
        return []
    # Layer positions use the same coordinate plane in both project ratios.
    aspect = width / height * (256 / 81 if context["ratio"] == "9:16" else 1)
    h = min(bottom-top-lift-2*padding, (right-left-2*padding) / aspect)
    w = h * aspect
    if min(w, h) < 4:
        return []
    x = (left+right-w)/2
    y = (top+bottom-lift-h)/2
    group, row, seconds = (context[key] for key in ("group", "row", "seconds"))
    accent = "#28975d"
    layers = [
        graphic(group, "截图卡底", (x-padding, y-padding, w+2*padding, h+2*padding), "#ffffff",
                radius=24, ppt_border=accent, ppt_width=3, shadow=True),
        {**mg_styles.shape(image["name"], (x, y, w, h), "#ffffff", group=group),
         "type": "image", "asset": image["asset"], "fit": "contain"},
    ]
    entrance = min(.35, seconds)
    for layer, key in zip(layers, ("screen-border", "screen-image")):
        layer["continuity_key"] = key
        layer["keys"] = [{"t": 0, "x": layer["x"], "y": layer["y"]+lift},
                         {"t": entrance, "x": layer["x"], "y": layer["y"], "easing": "out"}]
    if context["limit"] > len(layers) and (box := scene_routing.highlight_box(row.get("highlight_box"))):
        trigger = box.get("trigger") or row.get("trigger")
        items = context["spec"]["items"]
        if not trigger and len(items) == 1:
            trigger = items[0]["trigger"] or items[0]["label"]
        start = row.get("start", 0)
        cue = motion_sync.find_quoted_anchor(
            row.get("cues", []), trigger, trigger, start, start+seconds) if trigger else None
        if cue and (at := round(cue[0]-start, 3)) <= seconds-.02:
            bounds = (x+box["x"]*w, y+box["y"]*h, w*box["w"], h*box["h"])
            frame = graphic(group, "截图高亮框", bounds, accent, shape="outline-rect", stroke_width=3,
                            start=at, continuity_key="focus")
            length = round(min(.25, seconds-at), 3)
            if length >= .06:
                frame.update(motion="trace", motion_duration=length, motion_ease="smooth")
            if at < entrance:
                # The outline follows the remainder of the same rise as the image.
                offset = lift * (1-at/entrance)**3
                frame["keys"] = [{"t": at, "x": frame["x"], "y": frame["y"]+offset},
                                 {"t": entrance, "x": frame["x"], "y": frame["y"], "easing": "out"}]
            layers.append(frame)
    return layers


def operation(context, mode):
    area, theme, group, spec = (context[key] for key in ("area", "theme", "group", "spec"))
    left, top, right, bottom = area
    width = right - left
    height = bottom - top
    if height <= 0 or width <= 0 or context["limit"] < 1:
        return []
    items = spec["items"]
    gap = 20
    card = (height - 84 - (len(items) - 1) * gap) / len(items)
    if height < 154 or width < 345 or card < 30 or context["limit"] < 5*len(items)+6:
        contents = label(group, "步骤内容", items[0]["label"], (left+12, top, width-24, height), theme,
                         size=min(48, height*.52), align="center")
        if context["limit"] == 1:
            return [contents]
        return [graphic(group, "软件面板", (left, top, width, height), theme["panel"], radius=22), contents]
    cues = context["timings"]
    accent, ratio = theme["accent"], context["ratio"]
    layers = [
        graphic(group, "软件面板", (left, top, width, height), theme["panel"], opacity=.84, radius=22),
        graphic(group, "软件标题栏", (left+22, top+33, width-44, 3), accent, opacity=.39),
    ]
    for i in range(3):
        layers.append(graphic(group, "窗口状态点", circle(left+29+i*35, top+16, 8, ratio), accent,
                              shape="ellipse", opacity=.85-i*.20))
    centers = [(left + width*(.80 if i % 2 == 0 else .86), top + 62 + (card+gap)*i + card*.5)
               for i in range(len(items))]
    moves = [min(mark["start"], max(0, mark["start"] - .24, cues[i - 1]["start"] + .06 if i else 0))
             for i, mark in enumerate(cues)]
    for i, (item, timing, (cx, cy)) in enumerate(zip(items, cues, centers)):
        y = cy-card*.5
        tone = accent if i%2==0 else theme["detail"]
        layers.append(graphic(group,"操作区底线",(left+22,y+card,width-44,2),tone,opacity=.24))
        layers.append(label(group,"步骤内容",item["label"],(left+28,y+2,width*.71-36,card-1),
                            theme,timing=timing,size=55,direction="up"))
        control_size = min(56, card * .71)
        layers.append(graphic(group, "控件热区", circle(cx, cy, control_size, ratio), tone,
                              timing=part(timing, "accent"), motion="trace", shape="ring", stroke_width=7))
        pointer = circle(cx + 16, cy + 16, min(45, card * .61), ratio)
        bx, by = centers[i - 1] if i else (right - pointer[2] - 22, top + 47)
        at = moves[i]
        arrive = timing["start"]
        leave = moves[i + 1] if i + 1 < len(moves) else context["seconds"]
        if leave - arrive >= .18:
            pulse_end = min(leave, arrive + .46)
            pulse = graphic(group, "点击回波", circle(cx, cy, control_size * .85, ratio), tone,
                            timing=part(timing, "accent"), shape="ring", stroke_width=4, opacity=.82, end=pulse_end)
            pulse["keys"] = [{"t": arrive, "x": pulse["x"], "y": pulse["y"], "scale": .88, "opacity": .82},
                             {"t": pulse_end, "x": pulse["x"], "y": pulse["y"], "scale": 1.68, "opacity": 0}]
            layers.append(pulse)
        cursor = graphic(group,"操作光标",pointer,theme["ink"],shape="pointer",
                         timing=part(timing,"accent",delay=at-arrive,seconds=context["seconds"]))
        cursor["end"] = max(at+.02,min(context["seconds"],leave))
        if arrive-at>=.02 and arrive<cursor["end"]:
            cursor["keys"] = [{"t":at,"x":bx,"y":by},{"t":arrive,"x":pointer[0],"y":pointer[1]}]
        layers.append(cursor)
    if mode=="wireframe":
        layers.append(graphic(group,"界面定位线",(right-width*.27,top+38,3,height-51),theme["ink"],opacity=.18))
    return layers


def character(context, _mode):
    left, top, right, bottom = context["area"]
    width, height = right - left, bottom - top
    group, theme, row = (context[key] for key in ("group", "theme", "row"))
    timing = context["timings"][0]
    size = min(width * .27, height * 1.08)
    cx, cy = left + size * .56, top + height * .45
    motif = theme["accent"]
    art = [
        graphic(group, "人物光环", (cx-size*.5, cy-height*.37, size, height*.79), motif,
                shape="ellipse", opacity=.22),
        graphic(group, "人物面部", (cx-size*.13, cy-height*.24, size*.26, height*.31), motif,
                timing=part(timing, "panel"), shape="ellipse", motion="iris"),
        graphic(group, "人物轮廓", (cx-size*.22, cy+height*.08, size*.44, height*.25), motif,
                timing=part(timing, "panel"), motion="reveal", motion_direction="up", shape="pill"),
    ] if not context["image"] else [{
        **mg_styles.shape(context["image"]["name"], (left, top, size*1.12, height), motif, group=group),
        "type": "image", "asset": context["image"]["asset"], "fit": "contain",
        "start": timing["start"], "motion": "iris",
        **({"scene_request": context["image"]["scene_request"]} if context["image"].get("scene_request") else {}),
    }]
    notes = context["spec"]["items"]
    art.append(label(group, "人物角色", row.get("role") or row.get("title") or "人物",
                     (left+size*1.24, top+height*.2, width-size*1.28, height*.28), theme,
                     timing=timing, size=68))
    if note := notes[0]["label"]:
        art.append(label(group, "人物动作", note, (left+size*1.24, top+height*.52, width-size*1.28, height*.43),
                         theme, timing=part(timing, "accent"), size=52))
    return art


def paper_cards(context, mode):
    left, top, right, bottom = context["area"]
    group, theme, seconds = (context[key] for key in ("group", "theme", "seconds"))
    items, cues = context["spec"]["items"], context["timings"]
    count = len(items)
    width, height = right-left, bottom-top
    span = width / count
    if seconds < .65 or height < 180 or span < 152 or mode == "paper-contrast" and count != 2:
        return []
    position = (top + height*.33, min(158, height*.49))
    layers = []
    cards = []
    for i, (item, cue) in enumerate(zip(items, cues)):
        y, h = position
        w = min(739, span*.84)
        x = left + span*(i+.5) - w/2
        if mode == "paper-stack" and i:
            x -= min(65, span*.15)
        shade = (desk_explainer.PEACH, desk_explainer.SAGE, desk_explainer.PAPER)[i % 3]
        if mode == "paper-focus":
            shade = desk_explainer.PEACH
        at = cue["start"]
        land = max(at, min(.18, seconds-.02))
        begin = max(0, land-.32)
        settle = min(seconds-.01, land+.22)
        tilt = 5 if i % 2 else -5
        shadow = graphic(group,"纸卡阴影",(x+8,y+9,w,h),desk_explainer.RUST,opacity=.18,radius=14,start=begin)
        card = graphic(group,"桌面纸卡",(x,y,w,h),shade,radius=14,start=begin)
        tape = graphic(group,"纸胶带",(x+w*.30,y-8,w*.38,18),"#dbc894",radius=3,start=begin)
        copy = label(group,"纸卡内容",item["label"],(x+18,y+h*.16,w-36,h*.67),
                     theme,timing=cue,size=min(60, span*.24),align="center",motion="reveal")
        pieces = [shadow, card, tape, copy]
        pivot = (x + w/2, y + h/2)
        poses = [desk_explainer.Pose(begin, tilt * 13, -46, .84, tilt*2, 0),
                 desk_explainer.Pose(land, -tilt*.8, 3, 1.035, -tilt*.4, easing="out"),
                 desk_explainer.Pose(settle, rotation=tilt*.28)]
        if mode == "paper-stack" and i == 0 and len(cues) > 1:
            contact = max(settle+.01, cues[1]["start"])
            if contact + .28 < seconds:
                poses.extend([desk_explainer.Pose(contact, rotation=tilt*.28),
                              desk_explainer.Pose(contact+.16, -35, 28, .98, -12, easing="out"),
                              desk_explainer.Pose(contact+.28, -25, 22, .98, -8)])
        desk_explainer.animate_layers(pieces, pivot, poses, group=group)
        cards.append((x, y, w, h))
        layers.extend(pieces)
        if i and context["row"].get("layout") == "flow":
            a, b = cards[i-1], cards[i]
            layers.append(route(group,"纸卡之间的步骤连接",(a[0]+a[2],a[1]+a[3]*.52),(b[0],b[1]+b[3]*.52),
                                theme["accent"],part(cue,"connector",delay=-min(.16,at),seconds=seconds)))
    if mode == "paper-focus" and count == 1 and CHECKING.search(context["row"].get("spoken", "")):
        x, y, w, h = cards[0]
        start = min(seconds-.14, cues[0]["start"] + .18)
        lens = circle(x+w*.76, y, min(90,height*.28), context["ratio"])
        rim = graphic(group,"放大镜轮廓",lens,theme["accent"],shape="ring",stroke_width=7,
                      timing={"start": start, "motion_duration": .32},motion="trace")
        handle = graphic(group,"放大镜手柄",(lens[0]+lens[2]*.84,lens[1]+lens[3]*.76,82,37),theme["ink"],
                         shape="line",line_tilt=-72,stroke_width=12,start=start)
        desk_explainer.animate_layers([rim, handle],(x+w*.76,y),[
            desk_explainer.Pose(start, 100, -31, .83, 14, 0),
            desk_explainer.Pose(min(seconds-.01,start+.40),rotation=-3,easing="out")],group=group)
        layers.extend([rim,handle])
    if mode == "paper-contrast":
        layers.append(graphic(group,"对比分界",(left+width*.5-2,top+height*.24,4,height*.49),theme["accent"],
                              timing=part(cues[-1],"accent"),motion="reveal",motion_direction="down",radius=2))
    return layers


def paper_verification(context, _mode):
    claim_cue, result_cue = context["timings"]
    row = context["row"]
    start, end = row["start"], row["end"]
    cues, spoken = row.get("cues", []), row.get("spoken", "")
    check_at = next((round(match[0] - start, 3) for check in CHECKING.finditer(spoken)
                     if (match := motion_sync.find_anchor(cues, check[0], start, end,
                                                        after=start + claim_cue["start"]))), None)
    if check_at is not None:
        for outcome in CHECK_OUTCOME.finditer(spoken):
            match = motion_sync.find_anchor(cues, outcome[0], start, end, after=start + check_at + .001)
            if match:
                if (outcome_at := round(match[0] - start, 3)) > result_cue["start"]:
                    result_cue = {**result_cue, "start": outcome_at,
                                  "beat": {**result_cue["beat"], "cue": outcome[0], "basis": match[1]}}
                break
        context = {**context, "timings": [claim_cue, result_cue]}
    layers = paper_cards(context, "paper-contrast")
    cards = [layer for layer in layers if layer["name"] == "桌面纸卡"]
    if len(cards) != 2:
        return layers
    claim, evidence = cards
    group, theme, seconds = (context[key] for key in ("group", "theme", "seconds"))
    result_at = result_cue["start"]
    at = min(check_at, result_at) if check_at is not None else result_at
    landing = min(seconds - .001, max(result_at, at + .35))
    size = min(86, evidence["h"] * .6)
    cx, cy = evidence["x"] + evidence["w"] * .79, evidence["y"] - size * .52
    lens = circle(cx, cy, size, context["ratio"])
    rim = graphic(group, "核验焦点", lens, theme["accent"], shape="ring", stroke_width=8, start=at)
    handle = graphic(group, "核验手柄", (lens[0]+lens[2]*.83, lens[1]+lens[3]*.73, 66, 27),
                     theme["ink"], shape="line", line_tilt=-65, stroke_width=11, start=at)
    desk_explainer.animate_layers([rim, handle], (cx, cy), [
        desk_explainer.Pose(at, claim["x"] + claim["w"] * .8 - cx, 0, .83, -9, 1),
        desk_explainer.Pose(landing, easing="out"),
    ], group=group)
    return [*layers, rim, handle]


def paper_handoff(context, _mode):
    row, area, group, theme, seconds = (context[key] for key in ("row", "area", "group", "theme", "seconds"))
    items, cues = context["spec"]["items"], context["timings"]
    links = row.get("relations", [])
    if len(links) != 1 or links[0]["kind"] not in ("input", "sequence") or not 1 <= links[0]["point"] <= len(items):
        return []
    left, top, right, bottom = area
    width, height = right-left, bottom-top
    if width < 630 or height < 185:
        return []
    link = links[0]
    source = storyboard_visuals.source_term(link)
    i = link["point"] - 1
    target_label = HANDOFF.sub("", items[i]["label"]).strip() or items[i]["label"]
    cue = cues[i]
    at = cue["start"]
    w, h = width*.34, height*.36
    x, y = left+width*.04, top+height*.34
    target = right-w-width*.04
    begin = max(0, at-.18)
    end = min(seconds-.01, max(at+.48, begin+.36))
    layers = [
        graphic(group,"来源纸卡",(x,y,w,h),desk_explainer.PEACH,radius=16,start=0),
        label(group,"输入来源",source,(x+18,y+4,w-36,h-8),theme,
              size=50,align="center"),
        graphic(group, "接收盒", (target, y, w, h), desk_explainer.SAGE, radius=16, opacity=.47),
        graphic(group, "接收反馈", (target, y, w, h), desk_explainer.SAGE, radius=16,
                timing=part(cue, "panel", delay=end-at, length=.17, seconds=seconds), motion="fade"),
        label(group, "交接对象", target_label, (target+18, y+4, w-36, h-8), theme, size=50, align="center"),
    ]
    x1, x2, cy = x+w+10, target-10, y+h*.48
    layers.append(graphic(group, "交接路径", (x1, cy-12, max(4, x2-x1), 24), theme["accent"],
                          timing=part(cue, "connector", delay=begin-at, length=.47, seconds=seconds),
                          motion="reveal", shape="arrow", motion_direction="right"))
    if end-begin < .12:
        return layers
    envelope = graphic(group,"交接信封",(x1,cy-28,84,52),desk_explainer.PEACH,radius=8,start=begin,end=end+.01)
    fold = graphic(group,"信封折页",(x1+3,cy-25,78,32),theme["accent"],shape="triangle",
                   opacity=.75,rotation=180,start=begin,end=end+.01)
    flight = [desk_explainer.Pose(begin,rotation=-8),
              desk_explainer.Pose((begin+end)/2,(x2-x1)/2,-58,.92,10),
              desk_explainer.Pose(end,x2-x1-48,0,.76,-3,easing="out")]
    desk_explainer.animate_layers([envelope,fold],(x1+42,cy),flight,group=group)
    return [*layers,envelope,fold]


def artwork(context, component):
    """One beat of illustration. Give media and multi-point explanations priority."""
    key = code_styles.COMPONENTS[component]
    theme, group = context["theme"], context["group"]
    left, top, right, bottom = context["area"]
    w, h = right-left, bottom-top
    if len(context["spec"]["items"]) != 1 or w < 480 or h < 120:
        return concept(context, "callout")
    item = context["spec"]["items"][0]
    cue = context["timings"][0]
    tall = context["ratio"] == "9:16" or w < 960
    if tall:
        visual = (left, top, w, h*.65)
        words = (left, top+h*.69, w, h*.29)
    else:
        visual = (left+w*.458, top, w*.542, h)
        words = (left, top+h*.20, w*.425, h*.60)
    style = code_styles.ART[key]
    values = code_styles.program(key, theme["detail"], theme.get("paper", "#11261f"), theme["ink"])
    if key in ("type", "glitch"):
        words = (left, top, w, h)
        text = label(group, style["motion"], item["label"], words, theme, timing=cue,
                     size=97, align="center", motion="fade")
        return [{**text, **values, "color": theme["accent"], "theme_role": "accent"}]
    art = graphic(group, style["motion"], visual, theme["accent"], timing=part(cue, "accent"),
                  motion="fade", **values)
    text = label(group, "要点", item["label"], words, theme, timing=cue, size=82 if tall else 68,
                 align="center" if tall else "left", motion=style["entry"])
    return [art, text]


def image_card(context, component):
    image, area = context["image"], context["area"]
    if not image or image.get("kind") != component:
        return []
    group, theme = context["group"], context["theme"]
    left, top, right, bottom = area
    box = left, top, right-left, bottom-top
    start = context["anchor"]
    name = "插画" if component == "illustration" else "真实界面截图"
    return [
        graphic(group, name + "底衬", box, theme["accent"], opacity=.12,
                radius=theme.get("radius", 24), start=start),
        {**mg_styles.shape(name, box, theme["ink"], group=group),
         "type": "image", "asset": image["asset"], "fit": "contain", "start": start, "motion": "fade"},
    ]


POSES = {"idle", "point", "nod", "present"}


def action_pose(action):
    text = " ".join(action.get(field, "") for field in ("event", "quote"))
    kind = action.get("kind", "")
    if kind in ("handoff", "present") or re.search(r"交付|递交|移交|交接|交给|呈交", text):
        return "present"
    if kind in ("acknowledge", "nod") or re.search(r"结论|总结|小结|点头", text):
        return "nod"
    if kind in ("demonstrate", "point") or re.search(r"下一步|接下来|下一个步骤|指向", text):
        return "point"
    return "idle"


def mascot(context, *, pose=None):
    row = context["row"]
    actions = (row.get("narrative") or {}).get("actions") or []
    if not actions:
        return [], []
    if pose is not None and pose not in POSES:
        raise ValueError("角色姿势须为 idle、point、nod 或 present。")
    performers = [actor for actor in row.get("performers", ()) if character_motion.drawable(actor.get("look") or {})]
    if not performers:
        return [], []
    left, top, right, bottom = context["area"]
    width = (right-left) / len(performers)
    clock = narrative.clock(row)
    parent = context["group"]
    layers, rigs = [], []
    for i, actor in enumerate(performers):
        performance = actor.get("performance") or {}
        beats = performance.get("beats") if pose is None else None
        if beats is None:
            beats = []
            for number, action in enumerate(actions, 1):
                initiating = action["actor"] == actor["role"]
                if not initiating and action.get("target") != actor["role"]:
                    continue
                gesture = (pose or action_pose(action)) if initiating else "idle"
                beats.append({"event": number, "action": "observe" if gesture == "idle" else gesture,
                              "quote": action["quote"], "face": "affirm" if gesture == "nod" else "neutral"})
        if not beats:
            continue
        avatar = {**row, "rig_id": actor.get("rig_id"), "event_clock": clock, "performance": {**performance, "beats": beats}}
        bounds = left+i*width, top, width, bottom-top
        parts, rig = character_motion.draw(actor["name"], actor["look"], bounds, avatar,
                                           context["anchor"], context["seconds"], compact=len(performers) > 2)
        if len(layers) + len(parts) > context["limit"]:
            return [], []
        layers.extend(parts)
        rigs.append({**rig, "parent": parent})
    if not layers:
        return [], []
    return layers, [{"id": parent, "name": "角色层", "motion_component": "mascot"}, *rigs]


def routed_text(context, component):
    left, top, right, bottom = context["area"]
    items, beats = context["spec"]["items"], context["timings"]
    height = (bottom-top) / len(items) if items else 0
    if height < 32:
        return []
    return [label(context["group"], "关键词", item["label"],
                  (left, top + i*height, right-left, height), context["theme"],
                  timing=beat, size=min(64, height*.7), align="center", motion="fade")
            for i, (item, beat) in enumerate(zip(items, beats))]


BUILDERS = {**dict.fromkeys(code_styles.COMPONENTS, artwork),
            "cause-pairs": cause_pairs, "impact-chain": impact_chain, "reference-search": reference_search,
            "continuous-path": continuous_path,
            "bars": chart, "editorial": chart, "ruler": chart, "icons": chart,
            "columns": columns, "gauges": gauges, "steps": steps, "timeline": steps, "cause": steps,
            "step-cards": step_cards, "process-rail": process_rail, "highlight": highlight,
            "branches": branches, "exchange": exchange, "prerequisite": prerequisite, "contrast": contrast, "comparison-cards": contrast,
            "containment": peer_grid, "parallel": peer_grid, "peer-rows": peer_rows,
            "relations": relation_rows, "transfer": relation_rows, "handoff": relation_rows,
             "illustration": image_card, "screenshot": image_card, "screenshot-card": screenshot_card,
             "mascot": mascot, "routed-text": routed_text,
            "concept-illustration": concept, "callout": concept, "type-poster": concept, "stacked": concept,
            "interface": operation, "wireframe": operation, "portrait": character,
            "paper-contrast": paper_cards, "paper-flow": paper_cards, "paper-stack": paper_cards,
            "paper-focus": paper_cards, "paper-verification": paper_verification, "paper-handoff": paper_handoff}


RELATION_COMPONENTS = {"containment", "parallel", "relations", "transfer"}

FAMILIES = {
    "flow": ("steps", "step-cards", "process-rail", "timeline"),
    "timeline": ("timeline", "process-rail"),
    "list": ("parallel", "peer-rows", "highlight"),
    "parallel": ("parallel", "peer-rows"),
    "compare": ("contrast", "comparison-cards"),
    "hierarchy": ("branches",),
    "containment": ("containment",),
    "relations": ("relations",),
    "transfer": ("transfer", "handoff"),
    "cause": ("cause",),
    "cycle": (),
    "focus": ("highlight", "callout", "type-poster", "stacked", "concept-illustration"),
    "data": ("columns", "bars", "editorial", "ruler", "icons", "gauges"),
    "software": ("interface", "wireframe"),
    "character": ("portrait",),
}

def is_verification(row, spec):
    return (len(spec["items"]) == 2 and row.get("layout") in {"compare", "flow", "cause", "list"}
            and CHECKING.search(row.get("spoken", "")) and CHECK_RESULT.search(spec["items"][-1]["label"]))


def prefer_style(style, category, options):
    """Rank only components that can express the chosen scene structure."""
    if not style:
        return options
    requested = (style["components"].get(category), *style.get("variations", {}).get(category, ()))
    compatible = ("concept-illustration" if option == "illustration" else option for option in requested)
    return tuple(dict.fromkeys((*[option for option in compatible if option in options], *options)))


def component_options(style, spec, row, *, tabletop=False):
    layout, kind = row.get("layout"), spec["kind"]
    links = row.get("relations") or []
    kinds = {link["kind"] for link in links}
    if kinds == {"delegation"} and len({(e["from_shot"], e["from"]) for e in links}) == 1:
        return ("branches",)
    if kinds == {"exchange"}:
        return ("exchange", "relations")
    if tabletop and kinds == {"sequence"} and len(links) == 1 and HANDOFF.search(links[0]["to"]):
        return ("paper-handoff", "paper-flow")
    if (len(links) == 1 and links[0]["kind"] == "prerequisite" and len(spec["items"]) == 2
            and links[0].get("from_point") == 1 and links[0]["point"] == 2):
        return ("prerequisite",)
    if kind == "data" and layout in ("compare", "focus", "list", None) and all(
            link["kind"] == "contrast" for link in row.get("relations", ())):
        family, preferred = "data", "data"
    elif (kind in ("character", "software") and layout in (None, "focus", "list", "flow")
          and all(link["kind"] == "sequence" for link in row.get("relations", ()))):
        family = preferred = kind
    else:
        family = layout if layout in FAMILIES else "focus"
        preferred = "process" if family == "flow" else "concept"
    options = FAMILIES[family]
    if (family == "focus" and kind == "concept" and len(spec["items"]) <= 1
            and not row.get("performers") and not row.get("relations") and not row.get("vector")):
        if style and style.get("art"):
            return ("art-" + style["art"], *options)
        if not style and not tabletop and (art := code_styles.for_concept(row)):
            return (art, *options)
    if tabletop:
        if family in {"compare", "flow", "cause", "list"} and is_verification(row, spec):
            return ("paper-verification", *options)
        shot = {"compare": "paper-contrast", "flow": "paper-flow", "focus": "paper-focus",
                "transfer": "paper-handoff"}.get(family)
        if family in {"list", "parallel", "flow"} and re.search(r"挤出|挤到|堆积|堆叠", row.get("spoken", "")):
            shot = "paper-stack"
        if shot:
            return (shot, *options)
    if family == "flow" and len(spec["items"]) > 3:
        return ("process-rail", "steps", "step-cards")
    return prefer_style(style, preferred, options)


def draw(component, spec, row, area, theme, *, seconds, anchor, limit, ratio, image=None, pose=None):
    if component in ("screenshot-card", "interface"):
        context = {"spec": spec, "row": row, "image": image, "area": area, "theme": theme, "group": m.uid(),
                   "seconds": seconds, "limit": limit, "ratio": ratio}
        if layers := BUILDERS["screenshot-card"](context, "screenshot-card"):
            return layers, [{"id": context["group"], "name": "界面截图卡片", "motion_component": "screenshot-card"}]
        component, image = "interface", None
    if image and component in code_styles.COMPONENTS:
        component = "callout"
    builder = BUILDERS.get(component)
    if component in ("illustration", "screenshot", "mascot"):
        context = {"row": row, "image": image, "area": area, "theme": theme, "group": m.uid(),
                   "seconds": seconds, "anchor": anchor, "limit": limit}
        if component == "mascot":
            return builder(context, pose=pose)
        layers = builder(context, component)
        if layers and len(layers) <= limit:
            return layers, [{"id": context["group"], "name": layers[-1]["name"], "motion_component": component}]
        return [], []
    if not builder or spec["kind"] == "data" and not spec["items"]:
        return [], []
    items = spec["items"]
    if not items:
        note = row.get("screen", "")
        if component in ("interface", "wireframe"):
            note = note or row.get("title") or "软件操作"
        if (note and note != row.get("title")) or component in ("interface", "wireframe"):
            items = [{"label": note, "trigger": row.get("trigger", "")}]
        elif not (component == "routed-text" and image):
            return [], []
    group = m.uid()
    media = None
    if image and component != "portrait":
        left, top, right, bottom = area
        if not items:
            box = (left, top, right-left, bottom-top)
        elif ratio == "16:9":
            split = left + (right-left) * .67
            area, box = (left, top, split-22, bottom), (split, top, right-split, bottom-top)
        else:
            split = top + (bottom-top) * .62
            area, box = (left, top, right, split-15), (left, split, right-left, bottom-split)
        media = {**mg_styles.shape(image["name"], box, theme["ink"], group=group),
                 "type": "image", "asset": image["asset"], "fit": "contain", "start": anchor, "motion": "iris",
                 **({"scene_request": image["scene_request"]} if image.get("scene_request") else {})}
    context = {"spec": {**spec, "items": items}, "row": row, "area": area, "group": group, "theme": theme,
               "limit": limit - bool(media), "image": image, "seconds": seconds, "ratio": ratio,
               "timings": timings(row, items, anchor, seconds)}
    layers = builder(context, component)
    if (layers or media and component == "routed-text") and len(layers) <= context["limit"]:
        if media:
            layers.append(media)
        name = {"cause-pairs":"独立因果对照", "impact-chain":"影响传导", "reference-search":"检索与引用",
                "continuous-path": "连续图解", "prerequisite": "前提引出目标", "containment": "包含层级", "parallel": "并列维度", "peer-rows": "并列条目",
                "relations": "逻辑关系", "transfer": "输入产出", "handoff": "输入交接",
                "comparison-cards": "双向对照卡片", "paper-contrast": "纸卡对比", "paper-flow": "纸卡推进",
                "paper-stack": "纸卡堆叠", "paper-focus": "要点纸卡", "paper-verification": "查证对照",
                "paper-handoff": "信封交接"}
        if component in code_styles.COMPONENTS:
            name[component] = code_styles.ART[code_styles.COMPONENTS[component]]["motion"]
        return layers, [{"id": group, "name": name.get(component, mg_specs.KINDS[spec["kind"]]),
                         "motion_component": component}]
    return [], []
