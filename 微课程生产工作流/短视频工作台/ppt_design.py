"""Use the approved deck as a style reference without mixing other courses' content into shots."""
import re
from copy import deepcopy
from difflib import SequenceMatcher

import model as m
import motion_layout
import scene_library
import scene_schema


def configure(project, options):
    if not project.get("ppt_style"):
        raise ValueError("请选择已解析的 PPT 模板")
    return {**project, "ppt_style": m.ppt_options(options, project["scenes"])}


def brief(deck):
    # No original labels, old dates or cell values in prompts for unrelated courses.
    return {**deck["ppt_style"], "pages": [
        {**s["ppt_page"], "shapes": sorted({v["shape"] for v in s["layers"] if v.get("shape")})}
        for s in deck["scenes"] if s.get("ppt_page")]}


def text_items(shot):
    return [v for v in shot["layers"] if v["type"] == "text" and v["text"].strip()
            and not v.get("hidden") and v.get("ppt_part") not in ("brand", "date")]


def clean(value):
    return re.sub(r"[\W_]+", "", value).casefold()


def heading_overlap(shot, speech):
    title = clean((motion_layout.main_title(shot["layers"]) or {}).get("text", ""))
    if not speech or len(title) < 4:
        return 0
    overlap = SequenceMatcher(None, title, speech, autojunk=False).find_longest_match().size
    return overlap if overlap >= max(4, .45 * len(title)) else 0


def match_score(shot, speech):
    title = clean((motion_layout.main_title(shot["layers"]) or {}).get("text", ""))
    if shot["ppt_page"]["role"] == "chapter":
        title = re.sub(r"\d+(?:m|min|分钟)?$", "", re.sub(r"^\d+", "", title))
    terms = {clean(v["text"]) for v in text_items(shot)}
    hits = [s for s in terms if len(s) >= 2 and s in speech and s != title and not s.isdigit()]
    return (10 if len(title) >= 3 and title in speech else 0) + sum(min(len(s), 6) for s in hits)


def choose(deck, schema, total, same_source):
    """Match approved page overrides first, then the narration and the scene's logical intent."""
    opts = deck["ppt_style"]
    pages = {s["ppt_page"]["number"]: s for s in deck["scenes"] if s.get("ppt_page")}
    intro, outro = opts["opening"], opts["closing"]
    if total > 1 and schema.number == 1 and intro:
        return pages[intro], "opening"
    if total > 1 and schema.number == total and outro:
        return pages[(intro or next(iter(pages))) if outro == -1 else outro], "closing"
    if opts["body"]:
        return pages[opts["body"]], "body"
    body = [s for s in pages.values() if s["ppt_page"]["role"] not in ("cover", "ending")] or list(pages.values())
    roles = {"input": "diagram", "containment": "diagram", "condition": "diagram", "sequence": "process",
             "parallel": "list", "data": "table", "contrast": "table"}
    desired = roles.get(schema.intent, "content")
    speech = clean(schema.title+schema.spoken) if same_source else ""
    def rank(shot):
        role = shot["ppt_page"]["role"]
        matched = match_score(shot, speech) if speech else 0
        # Reordered narration can identify a layout without authorizing all its original text.
        if matched < 7:
            matched += min(heading_overlap(shot, speech), 9)
        if role in ("process", "table") and evidence(shot, speech):
            matched += 8
        if desired == "diagram" and any(v.get("shape") == "hexagon" for v in shot["layers"]):
            matched += 2
        return matched + (
            5 if role == desired else 2 if role in ("content", "list") else -2 if role == "chapter" else 0)
    return max(body, key=rank), "body"


def matrix(shot):
    cells = [v for v in shot["layers"] if v.get("ppt_cell")]
    if not cells or len({v["ppt_cell"][0] for v in cells}) > 1:
        return {}
    return {(v["ppt_cell"][1], v["ppt_cell"][2]): v for v in cells}


def evidence(shot, speech):
    """Find an actual named row/column, never infer a score or use an unrelated record."""
    process = shot["ppt_page"]["role"] == "process"
    hits = []
    for (r, c), cell in matrix(shot).items():
        if (process and r == 0 and c > 0) or (not process and c == 0 and r > 0):
            label = clean(re.sub(r"^\s*(?:[①-⑳]|[A-Za-z]?\d+[.、\s]+)\s*", "", cell["text"]))
            if len(label) >= 2 and label in speech:
                hits.append((speech.index(label), c if process else r))
    return [n for _, n in sorted(hits)]


def matrix_overview(shot, speech, seconds):
    """Explain a named set of dimensions using its own headers, without inventing a data row."""
    if not heading_overlap(shot, speech):
        return None
    count = re.search(r"([二两三四五六七八九十]|\d{1,2})个?(?:维度?|指标|要素|标准|方面)", speech)
    if not count:
        return None
    n = int(count[1]) if count[1].isdigit() else "零一二三四五六七八九十".index(count[1].replace("两", "二"))
    groups = {}
    for (r, col), cell in sorted(matrix(shot).items()):
        key = re.fullmatch(r"([A-Za-z]*)(\d+)[.、：:\s]+(.{1,15})", cell["text"].strip())
        if r == 0 and key:
            groups.setdefault(key[1], []).append((int(key[2]), col, key[1]+key[2], key[3]))
    sets = [fields for fields in groups.values() if len(fields) == n and 2 <= n <= 10
            and [field[0] for field in fields] == list(range(1, n+1))]
    if len(sets) != 1:
        return None
    result = rekey(shot, seconds)
    grid = matrix(result)
    title = motion_layout.main_title(result["layers"])
    if title["y"] + title["h"] > 220:
        return None
    result["layers"] = [v for v in result["layers"] if v.get("master_layer") or v is title]
    columns = n if n <= 5 else (n+1)//2
    width = 1768 / columns
    for i, (_, col, label, text) in enumerate(sets[0]):
        header = grid[0, col]
        top = 340 if n <= 5 else 242 + i//columns*302
        start = seconds*(.12+.61*i/n)
        box = {**header, "x": 76 + i%columns*width, "w": width-10, "align": "center",
               "motion": "rise", "motion_duration": max(.06, min(.34, seconds*.12)), "end": seconds}
        result["layers"].extend([
            {**box, "y": top, "h": 104, "size": 54, "text": label, "start": start,
             "ppt_fill": title["color"], "color": result["bg"]},
            {**box, "id": m.uid(), "y": top+104, "h": 154, "size": 43, "text": text,
             "start": start + min(.12, seconds*.04)}])
    return result


def matrix_detail(shot, row, seconds, hits):
    """Enlarge a narrated process column or compare named records from the source table."""
    grid = matrix(shot)
    if not grid or not hits:
        return None
    process = shot["ppt_page"]["role"] == "process"
    if (process and len(hits) > 10) or (not process and len(hits) > 3):
        return None
    result = rekey(shot, seconds)
    layers = result["layers"] = [v for v in result["layers"] if not v.get("ppt_cell")]
    result["name"] = row["title"]
    if process:
        indices = sorted(i for i, j in grid if j == hits[0] and i and (i, 0) in grid and all((i, col) in grid for col in hits))
        if not 1 <= len(indices) <= 5 or len(indices)*len(hits)+len(layers)+len(hits)+len(indices) > m.MAX_PPT_LAYERS:
            return None
        targets = [grid[0, col]["text"] for col in hits]
        labels = {clean(v["text"]): v for v in layers if v.get("text")}
        if not all(clean(t) in labels for t in targets):
            return None
        # Prefer actual speech boundaries. Without time alignment, divide the readable time evenly.
        starts = [scene_schema.locate(row, target, seconds*(.13+.84*i/len(hits)))[0]
                  for i, target in enumerate(targets)]
        starts[0] = min(seconds*.18, max(seconds*.1, starts[0]))
        if any(b-a < min(.8, seconds/(2*len(hits))) for a, b in zip(starts, starts[1:]+[seconds])):
            starts = [seconds*(.13+.84*i/len(hits)) for i in range(len(hits))]
        for v in layers:
            v["start"] *= .29
            v["motion_duration"] = min(v.get("motion_duration", .3), .32)
        top = max(v["y"]+v["h"] for v in layers if not v.get("master_layer")) + 40
        if top > 590:
            return None
        # A compact header stays in place. Only the values and the active step move with the voice.
        step = 1760/len(indices)
        for k, i in enumerate(indices):
            layers.append({**grid[i, 0], "id": m.uid(), "x": 85+k*step, "w": step-22,
                           "y": top, "h": 82, "size": 41, "weight": 700, "align": "center", "motion": "fade",
                           "start": starts[0], "end": seconds, "text": grid[i, 0]["text"].replace("\n", "")})
        for col, target, start, end in zip(hits, targets, starts, starts[1:]+[seconds]):
            label = labels[clean(target)]
            box = next((v for v in layers if v.get("ppt_process") and
                        v["x"] <= label["x"]+label["w"]/2 <= v["x"]+v["w"]), None)
            if box:
                box["start"] = label["start"] = min(start, box["start"])
                layers.append({**box, "id": m.uid(), "name": "当前步骤", "x": box["x"]-8, "y": box["y"]-8,
                               "w": box["w"]+16, "h": box["h"]+16, "start": start, "end": end, "ppt_alpha": 0,
                               "ppt_process": False, "ppt_border": box.get("ppt_border", box["color"]), "ppt_width": 5})
            for k, i in enumerate(indices):
                layers.append({**grid[i, col], "id": m.uid(), "x": 85+k*step, "w": step-22, "align": "center",
                               "y": top+90, "h": 810-top, "size": 48, "weight": 500, "motion": "rise",
                               "motion_duration": min(.32, (end-start)*.18), "start": start+(end-start)*.06*k,
                               "end": end})
    else:
        cols = sorted(j for i, j in grid if not i and all((k, j) in grid for k in hits))
        if not 2 <= len(cols) <= 10 or len(layers) > 14:
            return None
        # Leave verbose descriptions in the full page when comparing numerical columns.
        scores = [j for j in cols[1:-1] if all(re.fullmatch(r"-?\d+(?:[.]\d+)?%?", grid[i,j]["text"]) for i in hits)]
        if len(scores) >= 2:
            cols = [j for j in cols if j in (cols[0], cols[-1]) or j in scores or
                    all(len(grid[i,j]["text"]) <= 18 for i in hits)]
        weights = [max(265 if j in (cols[0], cols[-1]) else 165, min(375, grid[0, j]["w"])) for j in cols]
        left = 76
        height = min(238, 526/len(hits))
        for k, j in enumerate(cols):
            width = 1768*weights[k]/sum(weights)
            for order, i in enumerate([0, *hits]):
                original = grid[i, j]
                text = original["text"]
                if not order and width < 300:
                    text = re.sub(r"^([A-Za-z]+\d{1,3})\s+(?=\S)", r"\1\n", text)
                delay = .16 if not order else seconds*(.12+.68*(order-1+k/len(cols))/len(hits))
                layers.append({**original, "id": m.uid(), "text": text, "x": left, "w": width, "y": 225 if not order
                               else 353+height*(order-1), "h": 128 if not order else height,
                               "align": "center", "size": 34 if not order else 45, "motion": "fade",
                               "start": delay, "end": seconds})
            left += width
    return result


def diagram(shot, row, schema, seconds):
    """Reuse the actual node/arrow design. A dependency has two ends, an input chain can have three."""
    boxes = sorted((v for v in shot["layers"] if v.get("shape") == "hexagon"), key=lambda v: v["x"])
    arrow = next((v for v in shot["layers"] if v.get("shape") == "arrow"), None)
    points = row.get("points", [])
    if not arrow or not 2 <= len(points) <= min(3, len(boxes)) or schema.intent not in ("input", "condition", "sequence", "cause"):
        return None
    if any(link.get("condition") and link["condition"] not in points for link in schema.relations):
        return None
    stage = motion_layout.master_scene(frame(shot, "source", True), row["title"], seconds)
    if len(points) == 2:
        boxes = [boxes[0], boxes[-1]]
    else:
        boxes = [boxes[0], boxes[len(boxes)//2], boxes[-1]]
    gap = 1650/len(points)
    for i, (box, point) in enumerate(zip(boxes, points)):
        label = next((v for v in text_items(shot) if abs(v["x"]+v["w"]/2-box["x"]-box["w"]/2) < 5
                      and abs(v["y"]+v["h"]/2-box["y"]-box["h"]/2) < 5), None)
        if not label:
            return None
        at = next((c.at for c in schema.cues if c.label == point), 0)
        default = seconds*(.09+.56*i/(len(boxes)-1))
        delay = min(seconds*.8, max(.1, at)) if at > 0 else default
        w, h = min(520, gap*.72), min(360, gap*.50)
        cx, cy = 135+gap*(i+.5), 536
        if i:
            stage["layers"].append({**arrow, "id": m.uid(), "x": cx-gap+w/2+16, "y": cy-21,
                "w": gap-w-32, "h": 42, "motion": "reveal", "start": max(.05, delay-min(.5, seconds*.12)),
                "motion_duration": min(.5, seconds*.12), "end": seconds})
        for v, width in ((box,w), (label,w*.7)):
            item = {**v, "id": m.uid(), "x": cx-width/2, "y": cy-h/2, "w": width, "h": h,
                    "start": delay, "end": seconds, "motion": "zoom", "motion_duration": min(.46, seconds*.15)}
            if v is label:
                item.update(text=point, align="center", ppt_valign="center")
            stage["layers"].append(item)
    return {**stage, "id": m.uid(), "name": row["title"], "duration": seconds}


def frame(shot, mode, body):
    """Only inherited furniture and replaceable typography survive when using a different script."""
    layers = []
    for v in shot["layers"]:
        if v.get("template_field") in ("title", "subtitle"):
            layers.append({**v, "text": "", "locked": False})
        elif v.get("ppt_part") in ("brand", "decor"):
            layers.append(v)
    title = motion_layout.main_title(layers)
    if body and title and (title["y"] > 220 or mode == "brand"):
        # Keep the logo and footer clear when a large cover/section heading is used as a body reference.
        title.update(y=58, x=88, w=1560, h=110, size=min(title["size"], 78), align="left")
        layers = [v for v in layers if v.get("template_field") != "subtitle"]
    return {**shot, "layers": layers}


def rekey(shot, seconds):
    """Reusing a page twice must not share ids, keyframes or stale timings."""
    result = deepcopy(shot)
    factor = seconds/shot["duration"]
    ids = {v["id"]: m.uid() for v in result.get("groups", [])}
    for group in result.get("groups", []):
        group.update(id=ids[group["id"]], parent=ids.get(group.get("parent"), ""))
    for v in result["layers"]:
        v.update(id=m.uid(), start=v["start"]*factor, end=v["end"]*factor)
        if v.get("group"):
            v["group"] = ids[v["group"]]
        if v.get("motion", "none") != "none":
            duration = v.get("motion_duration", .42)
            v["motion_duration"] = max(.06, min(.8, duration*factor) if seconds < 2 else min(
                duration, seconds-v["start"]))
        for key in v.get("keys", []):
            key["t"] *= factor
        for key in v.get("changes", []):
            key["start"] *= factor
            key["end"] *= factor
    result.update(id=m.uid(), duration=seconds)
    result.pop("start", None)
    return result


def title_card(master, row, seconds):
    title = row["title"] or row.get("screen", "")
    words = list(dict.fromkeys(s for s in [*row.get("points", []), *row.get("keywords", [])]
                               if s and clean(s) not in clean(title)))
    subtitle = " · ".join(words) or (row.get("screen", "") if row.get("screen") != title else "")
    result = motion_layout.master_scene(master, title, seconds)
    heading = motion_layout.main_title(result["layers"])
    if not heading:
        return None
    sub = next((v for v in result["layers"] if v.get("template_field") == "subtitle"), None)
    if sub:
        sub.update(text=subtitle, start=min(.62, seconds*.25), motion="fade")
    elif subtitle:
        sub = {**heading, "id": m.uid(), "name": "要点", "size": min(50, heading["size"]*.62),
               "text": subtitle, "template_field": "subtitle", "y": min(780, heading["y"]+heading["h"]+38),
               "h": 122, "start": min(.62, seconds*.25), "motion": "fade"}
        result["layers"].append(sub)
    return {**result, "id": m.uid(), "name": title, "duration": seconds}


def compile_shot(shot, phase, mode, row, schema, ratio, template, *, same_source=False, derived=False,
                 image=None, approved=None, anchor=0, prop_state=None):
    seconds = round(schema.end-schema.start, 3)
    role = shot["ppt_page"]["role"]
    body = phase == "body"
    simple = not (schema.component or image or approved or row.get("performers") or row.get("vector") or row.get("screen_type"))
    speech = clean(schema.spoken+schema.title)
    if same_source and body and simple and mode != "content" and role in ("process", "table"):
        hits = evidence(shot, speech)
        if detail := matrix_detail(shot, row, seconds, hits):
            return detail, "流程步骤详解" if role == "process" else "表格行对照"
        if role == "table" and not hits and (overview := matrix_overview(shot, speech, seconds)):
            return overview, "表格维度概览"
    if body and simple and mode != "content" and role == "diagram" and not re.search(
            r"5w1h|六要素|六个维度", speech):
        if nodes := diagram(shot, row, schema, seconds):
            return nodes, "原稿节点关系"
    native = same_source and mode == "source" and not derived and simple
    if native and match_score(shot, speech) >= 7:
        result = rekey(shot, seconds)
        result["name"] = schema.title
        # Reserve the subtitle strip on dense pages without moving the brand marks.
        content = [v for v in result["layers"] if not v.get("master_layer") and v.get("template_field") != "title"]
        bottom = max((v["y"]+v["h"] for v in content), default=0)
        if bottom > 910:
            scale = 740/(bottom-170)
            for v in content:
                v.update(y=170+(v["y"]-170)*scale, h=v["h"]*scale)
        return result, "原页动效"
    master = frame(shot, mode, body or not simple) if mode != "content" else None
    if master and not body and simple and (role in ("cover", "chapter", "ending") or derived):
        if result := title_card(master, row, seconds):
            return result, "片头标题" if phase == "opening" else "片尾收束"
    result = motion_layout.compose(row, master, image, ratio, seconds, anchor, approved=approved,
                                    scene_template=template, prop_state=prop_state)
    if master:
        face = next((v["ppt_font"] for v in text_items(shot) if v.get("ppt_font")), "")
        for item in result["layers"]:
            if item["type"] == "text" and face:
                item.setdefault("ppt_font", face)
    return result, template.stage or template.component or "layout"


def example(shot, mode, phase, ratio, index, derived=False):
    """A single-page rehearsal. Keep preview text local to this page, never read speaker notes."""
    if mode == "source" and not derived:
        return shot
    title = (motion_layout.main_title(shot["layers"]) or {}).get("text") or shot["name"]
    role = shot["ppt_page"]["role"]
    labels = [v["text"] for v in text_items(shot) if v["text"] != title]
    if role == "process":
        labels = [v["text"] for v in text_items(shot) if v["text"] != title and v.get("ppt_part") != "cell"]
    elif role == "table":
        labels = [v["text"] for v in text_items(shot) if v.get("ppt_cell") and v["ppt_cell"][1] == 0]
    elif role == "diagram":
        boxes = sorted((v for v in shot["layers"] if v.get("shape") == "hexagon"), key=lambda v: v["x"])
        nodes = [v["text"] for box in boxes for v in text_items(shot)
                 if abs(v["x"]+v["w"]/2-box["x"]-box["w"]/2) < 4 and abs(v["y"]+v["h"]/2-box["y"]-box["h"]/2) < 4]
        labels = nodes or labels
    layout = {"process": "flow", "diagram": "transfer", "table": "compare"}.get(role, "list")
    points = list(dict.fromkeys(s.replace("\n", "") for s in labels))[:6]
    if mode == "brand" and phase == "body" and role in ("process", "table"):
        grid = matrix(shot)
        if role == "process" and (0, 1) in grid:
            points = [grid[0, j]["text"] for j in range(1, 4) if (0, j) in grid]
        elif (1, 0) in grid:
            indices = sorted(i for i, j in grid if i and j == 0)
            last = max(j for i, j in grid if i == 1)
            other = next((i for i in indices if (i, last) in grid and grid[i, last]["text"] != grid[1, last]["text"]), None)
            points = [grid[i, 0]["text"] for i in (1, other) if i]
    if derived:
        title, points = "课程回顾", [title]
    row = {"title": title, "spoken": "，".join([title, *points]), "points": points, "screen": "",
           "layout": layout, "start": 0, "end": shot["duration"], "anchor": 0}
    schema = scene_schema.describe(row, 1)
    template = scene_library.Library().choose(schema, row, free=mode=="content", tabletop=False,
                     style=None, image=None, ratio=ratio, background=None)
    result, _ = compile_shot(shot, phase, mode, row, schema, ratio, template, derived=derived, same_source=True)
    return m.normalize_shot(result, index, set())
