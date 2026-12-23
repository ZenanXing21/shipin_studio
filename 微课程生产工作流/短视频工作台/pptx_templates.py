"""Translate PowerPoint slides into Studio's editable template layers."""

from copy import deepcopy
from functools import cache, lru_cache
from pathlib import PurePosixPath
import posixpath
import re
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile

import model as m

NS = {
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
}
DEFAULT_MAP = {"bg1": "lt1", "tx1": "dk1", "bg2": "lt2", "tx2": "dk2"}
SHAPES = {"rect": "rect", "roundRect": "rect", "ellipse": "ellipse", "triangle": "triangle",
          "flowChartTerminator": "pill", "flowChartPredefinedProcess": "rect",
          "diamond": "diamond", "hexagon": "hexagon", "rightArrow": "arrow", "line": "line"}
EMU_PER_PT = 12700
MAX_SLIDES = 30
MAX_LAYERS = m.MAX_PPT_LAYERS
MAX_XML = 4 * 1024 * 1024
MAX_IMAGE = 12 * 1024 * 1024
MAX_IMAGES = 32 * 1024 * 1024


def child(node, path):
    return node.find(path, NS) if node is not None else None


def kind(node):
    return node.tag.rsplit("}", 1)[-1]


def point(transform, path, x, y):
    element = child(transform, path)
    return (int(element.get(x, 0)), int(element.get(y, 0))) if element is not None else (0, 0)


def slide_geometry(size):
    width, height = int(size.get("cx", 0)), int(size.get("cy", 0))
    if not (0 < width <= 100_000_000 and 0 < height <= 100_000_000):
        raise ValueError("PowerPoint 的页面尺寸无效")
    ratio = "16:9" if width >= height else "9:16"
    screen_width = 1920 if ratio == "16:9" else 607.5
    scale = min(screen_width / width, 1080 / height)
    sx, sy = scale * 1920 / screen_width, scale
    return ratio, (sx, sy, (1920 - width * sx) / 2, (1080 - height * sy) / 2)


def group_geometry(shape, mapping):
    transform = child(shape, "p:grpSpPr/a:xfrm")
    x, y = point(transform, "a:off", "x", "y")
    w, h = point(transform, "a:ext", "cx", "cy")
    ox, oy = point(transform, "a:chOff", "x", "y")
    iw, ih = point(transform, "a:chExt", "cx", "cy")
    if min(w, h, iw, ih) <= 0:
        return mapping
    sx, sy, dx, dy = mapping
    return sx * w / iw, sy * h / ih, dx + sx * (x - ox * w / iw), dy + sy * (y - oy * h / ih)


def slide_color(element, palette):
    if element is None:
        return None
    name, value = kind(element), element.get("val", "")
    if name == "sysClr":
        value = element.get("lastClr", "")
    if name == "schemeClr":
        value = palette.get(value, "").lstrip("#")
    if name not in ("srgbClr", "sysClr", "schemeClr") or not re.fullmatch(r"[0-9a-fA-F]{6}", value):
        return None
    rgb = bytes.fromhex(value)
    for op in element:
        if kind(op) not in ("tint", "shade", "lumMod", "lumOff"):
            continue
        amount = max(0, min(1, int(op.get("val", 0)) / 100000))
        rgb = [round(255 - (255-c)*amount if kind(op) == "tint" else
                     min(255, c+255*amount) if kind(op) == "lumOff" else c*amount) for c in rgb]
    return "#" + bytes(rgb).hex().upper()


def fill_color(fill, palette):
    return slide_color(next(iter(fill), None), palette) if fill is not None else None


def placeholder_sources(shape, layout, master):
    placeholder = child(shape, "p:nvSpPr/p:nvPr/p:ph")
    if placeholder is None:
        return [], ""
    key = placeholder.get("idx", "0")
    role = placeholder.get("type")
    found = []
    for parent in (layout, master):
        candidates = [(node, ph) for node in parent.findall("p:cSld/p:spTree/p:sp", NS)
                      if (ph := child(node, "p:nvSpPr/p:nvPr/p:ph")) is not None] if parent is not None else []
        match = next(((node, ph) for node, ph in candidates if ph.get("idx", "0") == key
                      and (not role or ph.get("type", "obj") == role)), None)
        if match is None and role:
            match = next(((node, ph) for node, ph in candidates if ph.get("type") == role), None)
        if match:
            node, ph = match
            found.append(node)
            role = role or ph.get("type")
    return found, role or "body"


def text_layer(body, geometry, name, inherited, master_style, role, palette, fonts):
    paragraphs = body.findall("a:p", NS) if body is not None else []
    lines = []
    for paragraph in paragraphs:
        lines.append("".join("\n" if kind(part) == "br" else child(part, "a:t").text or ""
                             for part in paragraph if kind(part) == "br" or child(part, "a:t") is not None))
    text = "\n".join(lines).strip()[:1500]
    if not text:
        return None
    paragraph = next((para for para, line in zip(paragraphs, lines) if line.strip()), paragraphs[0])
    props = child(paragraph, "a:pPr")
    level = min(8, max(0, int(props.get("lvl", 0)))) if props is not None else 0
    style_path = f"a:lvl{level + 1}pPr"
    styles = [props, child(body, "a:lstStyle/" + style_path)]
    for ancestor in inherited:
        styles.extend([child(ancestor, "p:txBody/a:lstStyle/" + style_path), child(ancestor, "p:txBody/a:p/a:pPr")])
    styles.append(child(master_style, style_path))
    run = child(paragraph, "a:r/a:rPr")
    formats = [prop for prop in [run, *(child(style, "a:defRPr") for style in styles)] if prop is not None]
    title = role in {"title", "ctrTitle"}
    size = next((int(prop.get("sz")) / 100 for prop in formats if prop.get("sz")), 36 if title else 20)
    weight = next((700 if prop.get("b") in {"1", "true"} else 400 for prop in formats if "b" in prop.attrib),
                  700 if title else 400)
    align = next((prop.get("algn") for prop in styles if prop is not None and "algn" in prop.attrib), "l")
    color = next((value for prop in formats if (value := fill_color(child(prop, "a:solidFill"), palette))),
                 palette.get("tx1", "#202428"))
    body_props = child(body, "a:bodyPr")
    x, y, w, h, sx, sy = geometry
    inset_x = int(body_props.get("lIns", 91440)) if body_props is not None else 91440
    inset_y = int(body_props.get("tIns", 45720)) if body_props is not None else 45720
    right = int(body_props.get("rIns", 91440)) if body_props is not None else 91440
    bottom = int(body_props.get("bIns", 45720)) if body_props is not None else 45720
    face = next((e.get("typeface") for fmt in formats for key in ("a:ea", "a:latin")
                 if (e := child(fmt, key)) is not None and e.get("typeface")), "+mj-ea" if title else "+mn-ea")
    anchor = next((b.get("anchor") for b in [body_props, *(child(s, "p:txBody/a:bodyPr") for s in inherited)]
                   if b is not None and b.get("anchor")), "ctr" if title else "t")
    size *= EMU_PER_PT * sx
    h -= (inset_y + bottom) * sy
    y += inset_y * sy
    # PowerPoint allows vertically centred paragraphs to extend outside short text boxes.
    if anchor == "ctr" and role != "cell" and h < size*1.24*len(lines):
        extra = size*1.24*len(lines)-h
        y -= extra/2
        h += extra
    return {"type": "text", "name": name, "text": text, "size": size, "weight": weight,
            "ppt_font": fonts.get(face, face), "ppt_valign": {"ctr": "center", "b": "end"}.get(anchor, "start"),
            "color": color, "align": {"ctr": "center", "r": "right"}.get(align, "left"),
            "x": x + inset_x * sx, "y": y, "w": w - (inset_x + right) * sx, "h": h}


def curve(shape_pr):
    commands = {"moveTo": ("M", 1), "lnTo": ("L", 1), "quadBezTo": ("Q", 2),
                "cubicBezTo": ("C", 3), "close": ("Z", 0)}
    result = []
    for path in shape_pr.findall("a:custGeom/a:pathLst/a:path", NS):
        if not all(path.get(k, "").isdigit() and 0 < int(path.get(k)) <= 10**10 for k in ("w", "h")):
            return ""
        for op in path:
            command, count = commands.get(kind(op), ("", -1))
            if len(op) != count or len(result) >= 160:
                return ""
            coords = []
            for pt in op:
                for key, dim in (("x", "w"), ("y", "h")):
                    if not re.fullmatch(r"-?\d{1,12}", pt.get(key, "")):
                        return ""
                    val = int(pt.get(key))*100/int(path.get(dim))
                    if abs(val) > 10000:
                        return ""
                    coords.append(str(round(val, 3)))
            result.append(command+" ".join(coords))
    d = " ".join(result)
    return d if d.startswith("M") and len(d) <= 8192 else ""


def table_cells(table, box, palette, fonts, sx, limit, ordinal):
    widths = [max(1, int(c.get("w", 1))) for c in table.findall("a:tblGrid/a:gridCol", NS)]
    rows = table.findall("a:tr", NS)
    heights = [max(1, int(row.get("h", 1))) for row in rows]
    if not widths or not rows or max(len(rows), len(widths)) > MAX_LAYERS:
        return
    scale_x, scale_y = box["w"]/sum(widths), box["h"]/sum(heights)
    for i, row in enumerate(rows):
        for j, cell in enumerate(row.findall("a:tc", NS)[:len(widths)]):
            if cell.get("hMerge") == "1" or cell.get("vMerge") == "1":
                continue
            if limit <= 0:
                return
            limit -= 1
            line = text_layer(child(cell, "a:txBody"), (0, 0, 0, 0, sx, sx), box["name"], [], None,
                              "cell", palette, fonts) or {"type": "text", "text": "", "color": palette["tx1"]}
            fill = fill_color(child(cell, "a:tcPr/a:solidFill"), palette) or palette["bg1"]
            yield {**line, "name": f"{box['name']} · {i+1} 行 {j+1} 列", "ppt_part": "cell",
                   "ppt_fill": fill, "ppt_valign": "center", "_cell": (i, j, len(rows), len(widths)),
                   "ppt_cell": [ordinal, i, j],
                   "x": box["x"]+sum(widths[:j])*scale_x, "y": box["y"]+sum(heights[:i])*scale_y,
                   "w": sum(widths[j:j+max(1, int(cell.get("gridSpan", 1)))])*scale_x,
                   "h": sum(heights[i:i+max(1, int(cell.get("rowSpan", 1)))])*scale_y}


def sequence_diagram(layers, duration):
    """Reveal input, central activity, satellite labels, then output in a three-node diagram."""
    nodes = sorted([v for v in layers if v.get("shape") == "hexagon"], key=lambda v: v["x"])
    arrows = sorted([v for v in layers if v.get("shape") == "arrow"], key=lambda v: v["x"])
    if len(nodes) != 3 or len(arrows) != 2 or not nodes[0]["x"] < arrows[0]["x"] < nodes[1]["x"] < arrows[1]["x"] < nodes[2]["x"]:
        return
    def center(v):
        return v["x"]+v["w"]/2, v["y"]+v["h"]/2
    times = {center(v): t for v, t in zip([nodes[0], arrows[0], nodes[1], arrows[1], nodes[2]], [.09, .19, .27, .72, .81])}
    cx, cy = center(nodes[1])
    satellites = sorted([v for v in layers if v["type"] == "text" and v.get("ppt_part") == "body"
                         and arrows[0]["x"] < center(v)[0] < arrows[1]["x"] and center(v) not in times
                         and v["y"] > 180], key=lambda v: (round(center(v)[1]/140), v["x"]))
    for i, item in enumerate(satellites):
        times[center(item)] = .34+.35*i/len(satellites)
    for v in layers:
        if v.get("master_layer") or v.get("template_field") == "title":
            continue
        x, y = center(v)
        if v.get("ppt_path") and satellites:
            x, y = cx+2*(x-cx), cy+2*(y-cy)
        point = min(times, key=lambda pair: abs(pair[0]-x)+abs(pair[1]-y))
        near = abs(point[0]-x)+abs(point[1]-y) < 120
        if v["type"] == "shape" and v["w"] > nodes[1]["w"]*2 and v["h"] > nodes[1]["h"]:
            v.update(start=.19*duration, motion="fade")
        elif near:
            v.update(start=times[point]*duration-(.12 if v.get("ppt_path") else 0),
                     motion="reveal" if v.get("shape") == "arrow" else "fade",
                     motion_duration=min(.32, .06*duration))
        elif y < 180:
            v.update(start=.25, motion="fade")


def animate(layers, slide, number, first, last):
    effects = {}
    for effect in slide.findall(".//p:animEffect", NS):
        target, timer = child(effect, "p:cBhvr/p:tgtEl/p:spTgt"), child(effect, "p:cBhvr/p:cTn")
        if target is None or effect.get("transition") == "out":
            continue
        duration = timer.get("dur", "") if timer is not None else ""
        motion = {"wipe": "reveal", "zoom": "zoom", "slide": "slide", "circle": "iris"}.get(
            effect.get("filter", "").split("(")[0], "fade")
        effects.setdefault(target.get("spid"), (len(effects), motion, int(duration)/1000 if duration.isdigit() else .4))
    labels = [v for v in layers if v["type"] == "text" and v.get("ppt_part") not in ("brand", "cell", "date")]
    title = next((v for v in labels if v.get("template_field") == "title"), None)
    if not title and labels:
        title = max(labels, key=lambda v: v["size"] * (1.4 if v["y"] < 180 else 1))
        title["template_field"] = "title"
    heading = title["text"].splitlines()[0] if title else ""
    has_table = any("_cell" in v for v in layers)
    if last and re.search(r"谢谢|感谢|答疑|结束语|再见|thanks|thank you|^Q\s*&\s*A", heading, re.I):
        role = "ending"
    elif first and not has_table and len(labels) <= 4 and len(heading) <= 100:
        role = "cover"
    elif any(v.get("ppt_process") for v in layers) or len(effects) > 2 and any(
            v.get("shape") == "arrow" for v in layers):
        role = "process"
    elif has_table:
        role = "table"
    elif len(labels) == 1 and title["y"] > 200:
        role = "chapter"
    elif sum(v["type"] == "shape" and not v.get("master_layer") for v in layers) >= 3:
        role = "diagram"
    elif len(labels) > 2 or any("\n" in v["text"] for v in labels):
        role = "list"
    else:
        role = "content"
    if role in ("cover", "ending"):
        subtitle = next((v for v in labels if v is not title and v["y"] > title["y"]), None)
        if subtitle:
            subtitle["template_field"] = "subtitle"
    # A click sequence is retimed to fit a shot. Shape, label and corresponding table column share a cue.
    duration = min(10, max(5, len(effects)*.42+1, len(labels)*.17+1))
    marked = {}
    for v in layers:
        if v.get("_id") in effects and v.get("text"):
            marked[re.sub(r"\s", "", v["text"])] = effects[v["_id"]][0]
    columns = {v["_cell"][1]: marked[key] for v in layers if "_cell" in v and v["_cell"][0] == 0
               and (key := re.sub(r"\s", "", v["text"])) in marked}
    for v in layers:
        target, cell = v.pop("_id", ""), v.pop("_cell", None)
        if v.get("master_layer"):
            if v.get("ppt_path") and v.get("ppt_line"):
                v.update(start=.04, motion="trace", motion_duration=1.4)
            continue
        if target in effects:
            order, motion, speed = effects[target]
            v.update(start=.25+order*(duration-1.25)/len(effects), motion=motion, motion_duration=speed)
        elif cell:
            i, j, nr, nc = cell
            delay = .25+columns[j]*(duration-1.25)/len(effects) if j in columns else .35+3*i/nr
            v.update(start=delay, motion="fade", motion_duration=.32)
        elif v is title:
            v.update(start=.48 if role == "cover" else .12, motion="rise", motion_duration=.55, motion_distance=.9)
        elif role in ("cover", "chapter", "ending"):
            v.update(start=1.13 if v.get("template_field") == "subtitle" else .28, motion="fade")
        elif v["type"] == "shape" and v["w"] > 1200 and v["h"] > 105:
            v.update(start=0, motion="fade", motion_duration=.18)
        else:
            cx, cy = (v["x"]+v["w"]/2)/1920, (v["y"]+v["h"]/2)/1080
            order = cx if role in ("diagram", "process") else cy
            v.update(start=max(.2, min(duration-.8, .18+order*(duration-1.55))), motion=(
                "reveal" if v.get("shape") in ("arrow", "line") else "fade"))
    if role == "diagram" and not effects:
        sequence_diagram(layers, duration)
    return {"name": f"第 {number} 页" + (f" · {heading[:60]}" if heading else ""),
            "ppt_page": {"number": number, "role": role, "effects": len(effects)},
            "duration": duration, "layers": layers}


def text_order(archive):
    """Keep text, notes and visuals in presentation order, including gaps in slide filenames."""
    main, rels = "ppt/presentation.xml", "ppt/_rels/presentation.xml.rels"
    if not all(name in archive.namelist() for name in (main, rels)):
        return [(i, f"ppt/slides/slide{i}.xml") for i in range(1, MAX_SLIDES+1)]
    if any(archive.getinfo(name).file_size > MAX_XML for name in (main, rels)):
        raise ValueError("PowerPoint 目录过大")
    names = {rel.get("Id"): posixpath.normpath(posixpath.join("ppt", rel.get("Target", ""))).lstrip("/")
             for rel in ET.fromstring(archive.read(rels)) if rel.get("TargetMode") != "External"}
    slides = ET.fromstring(archive.read(main)).findall("p:sldIdLst/p:sldId", NS)
    return [(i, name) for i, slide in enumerate(slides[:MAX_SLIDES*4], 1)
            if (name := names.get(slide.get("{"+NS["r"]+"}id"), "")).startswith("ppt/slides/")]


def note_bodies(doc):
    """Keep speaker text apart from page numbers, headings and the slide image."""
    for shape in doc.iter():
        if shape.tag.endswith("}sp") and any(ph.tag.endswith("}ph") and ph.get("type") == "body"
                                              for ph in shape.iter()):
            note = " ".join(el.text or "" for el in shape.iter() if el.tag.endswith("}t")).strip()
            if note:
                yield note


def check_topics(scenes, speakers):
    """Flag possible copy/paste mistakes, using only topic pairs actually present in this deck."""
    headings = {}
    for shot in scenes:
        title = next((v["text"] for v in shot["layers"] if v.get("template_field") == "title"), "")
        headings[shot["ppt_page"]["number"]] = re.sub(r"^\s*\d+[、. ]\s*", "", title).strip()
    checks, seen = [], {}
    for shot in scenes:
        n = shot["ppt_page"]["number"]
        note = re.sub(r"\s+", "", speakers.get(n, ""))
        if len(note) > 12:
            earlier = seen.setdefault(note, n)
            if earlier != n:
                checks.append(f"第 {n} 页与第 {earlier} 页的讲者备注重复，口播只引用一次。")
        # Parallel headings such as '售前工作指南' and '售后工作指南' share a stem after the subject.
        title = headings[n]
        body = "".join(v.get("text", "") for v in shot["layers"]
                       if v.get("ppt_part") in ("body", "cell") and v.get("template_field") != "title")
        for width in (4, 3, 2):
            topic = title[:width]
            if len(title) < width+2 or not re.fullmatch(r"[\u3400-\u9fff]+", topic):
                continue
            pairs = [s[:width] for s in headings.values() if s[:width] != topic
                     and s[width:width+2] == title[width:width+2] and re.fullmatch(r"[\u3400-\u9fff]+", s[:width])]
            mismatch = next(((kind, alt) for kind, source in (("正文", body), ("讲者备注", note))
                             for alt in pairs if alt in source and topic not in source and alt not in title), None)
            if mismatch:
                kind, alt = mismatch
                checks.append(f"第 {n} 页标题含「{topic}」，{kind}提到「{alt}」，请核对。")
                break
    return checks


def parse(path, title):
    """Read assets from the package in memory. The caller owns workspace writes."""
    with ZipFile(path) as archive:
        parts = set(archive.namelist())
        xml_bytes = 0

        @cache
        def xml(name):
            nonlocal xml_bytes
            if name not in parts:
                return None
            size = archive.getinfo(name).file_size
            if size > MAX_XML or xml_bytes + size > 24 * 1024 * 1024:
                raise ValueError("PowerPoint 有页面或版式过大，无法生成模板")
            xml_bytes += size
            raw = archive.read(name)
            if b"<!DOCTYPE" in raw.replace(b"\x00", b""):
                raise ValueError("PowerPoint 文件包含不支持的 XML 声明")
            return ET.fromstring(raw)

        @cache
        def links(part):
            parent, name = posixpath.split(part)
            root = xml(posixpath.join(parent, "_rels", name + ".rels"))
            result = {}
            for rel in root if root is not None else ():
                target = rel.get("Target", "")
                if rel.get("TargetMode") == "External" or not target:
                    continue
                target = posixpath.normpath(target.lstrip("/") if target.startswith("/") else posixpath.join(parent, target))
                if target.startswith("ppt/") and target in parts:
                    result[rel.get("Id")] = (rel.get("Type", "").rsplit("/", 1)[-1], target)
            return result

        def related(part, relation):
            return next((target for name, target in links(part).values() if relation == name), "")

        presentation = "ppt/presentation.xml"
        root = xml(presentation)
        size = child(root, "p:sldSz")
        order = root.findall("p:sldIdLst/p:sldId", NS) if root is not None else []
        if size is None or not order:
            raise ValueError("这个 PPTX 文件里没有可用的幻灯片")
        ratio, canvas = slide_geometry(size)
        pictures, issues, image_bytes = {}, {}, 0
        speakers = {}
        scenes = []

        visible, hidden = [], []
        for number, identifier in enumerate(order, 1):
            slide_part = links(presentation).get(identifier.get("{" + NS["r"] + "}id"), (None, ""))[1]
            slide = xml(slide_part)
            if slide is None:
                raise ValueError("PPTX 文件缺少幻灯片内容")
            if slide.get("show") in ("0", "false"):
                hidden.append(str(number))
                continue
            visible.append((number, slide_part, slide))
            if len(visible) > MAX_SLIDES:
                break
        for number, slide_part, slide in visible[:MAX_SLIDES]:
            def flag(reason):
                issues.setdefault(reason, set()).add(number)

            notes_part = related(slide_part, "notesSlide")
            if notes_part and archive.getinfo(notes_part).file_size <= 1024 * 1024:
                try:
                    speakers[number] = " ".join(note_bodies(xml(notes_part)))[:12000]
                except (ET.ParseError, ValueError):
                    flag("无法读取讲者备注")
            layout_part = related(slide_part, "slideLayout")
            layout = xml(layout_part)
            master_part = related(layout_part, "slideMaster")
            master = xml(master_part)
            theme = xml(related(master_part, "theme"))
            fonts = {}
            for prefix, family in [("+mj", "majorFont"), ("+mn", "minorFont")]:
                base = child(theme, f"a:themeElements/a:fontScheme/a:{family}")
                if base is not None:
                    for suffix, paths in [("-ea", ("a:font[@script='Hans']", "a:ea", "a:latin")), ("-lt", ("a:latin",))]:
                        fonts[prefix+suffix] = next((e.get("typeface") for path in paths
                            if (e := child(base, path)) is not None and e.get("typeface")), "")
            colors = child(theme, "a:themeElements/a:clrScheme")
            palette = {"lt1": "#ffffff", "dk1": "#202428"}
            if colors is not None:
                palette.update({kind(entry): color for entry in colors if (color := fill_color(entry, {}))})
            mapping = dict(DEFAULT_MAP)
            for document, location in ((master, "p:clrMap"), (layout, "p:clrMapOvr/a:overrideClrMapping"),
                                       (slide, "p:clrMapOvr/a:overrideClrMapping")):
                color_map = child(document, location)
                if color_map is not None:
                    mapping.update(color_map.attrib)
            palette.update({key: palette[value] for key, value in mapping.items() if value in palette})
            background = next((value for document in (slide, layout, master) if
                               (value := (fill_color(child(document, "p:cSld/p:bg/p:bgPr/a:solidFill"), palette) or
                                          fill_color(child(document, "p:cSld/p:bg/p:bgRef"), palette)))),
                              palette["bg1"])
            layers = []
            table_count = 0
            def picture(shape, owner):
                nonlocal image_bytes
                blip = child(shape, "p:blipFill/a:blip")
                embedded = blip.get("{" + NS["r"] + "}embed") if blip is not None else None
                relation, part = links(owner).get(embedded, (None, ""))
                if relation != "image" or not part.startswith("ppt/media/") or PurePosixPath(part).suffix.lower() not in {
                    ".png", ".jpg", ".jpeg", ".webp"
                }:
                    return None
                if part not in pictures:
                    length = archive.getinfo(part).file_size
                    if length > MAX_IMAGE or image_bytes + length > MAX_IMAGES:
                        return None
                    pictures[part] = archive.read(part)
                    image_bytes += length
                return part

            def walk(tree, canvas, owner, depth=0):
                nonlocal background, table_count
                inherited = owner != slide_part
                for shape in tree if tree is not None else ():
                    if len(layers) >= MAX_LAYERS:
                        flag("超出单页图层上限")
                        return
                    tag = kind(shape)
                    if tag == "grpSp" and depth < 5:
                        walk(shape, group_geometry(shape, canvas), owner, depth + 1)
                        continue
                    if tag not in {"sp", "pic", "cxnSp", "graphicFrame"}:
                        if tag == "grpSp":
                            flag("组合嵌套过深")
                        continue
                    ph = child(shape, "*/p:nvPr/p:ph")
                    if ph is not None and (inherited or ph.get("type") in ("sldNum", "dt")):
                        continue
                    sources, role = placeholder_sources(shape, layout, master)
                    transform = child(shape, "p:xfrm") if tag == "graphicFrame" else next((item for node in [shape, *sources]
                                      if (item := child(node, "p:spPr/a:xfrm")) is not None), None)
                    if transform is None:
                        flag("部分元素缺少定位信息")
                        continue
                    sx, sy, dx, dy = canvas
                    x, y = point(transform, "a:off", "x", "y")
                    w, h = point(transform, "a:ext", "cx", "cy")
                    x, y, w, h = dx + x * sx, dy + y * sy, max(1, w * sx), max(1, h * sy)
                    shape_pr = child(shape, "p:spPr")
                    prop = child(shape, "*/p:cNvPr")
                    if prop is not None and prop.get("hidden") in ("1", "true"):
                        continue
                    name = prop.get("name", "图层")[:80] if prop is not None else "图层"
                    target = prop.get("id") if prop is not None and not inherited else ""
                    geometry = {"name": name, "x": x, "y": y, "w": w, "h": h, "_id": target}
                    if transform.get("rot"):
                        geometry["rotation"] = int(transform.get("rot"))/60000
                    if inherited:
                        geometry.update(master_layer=True, ppt_part="brand")
                    if tag == "graphicFrame":
                        table = child(shape, "a:graphic/a:graphicData/a:tbl")
                        if table is None:
                            flag("复杂图表或嵌入对象暂不能转换")
                            continue
                        table_count += 1
                        layers.extend(table_cells(table, geometry, palette, fonts, sx, MAX_LAYERS-len(layers), table_count))
                        continue
                    if tag == "pic":
                        if (asset := picture(shape, owner)) is not None:
                            alpha = child(shape, "p:blipFill/a:blip/a:alphaModFix")
                            if alpha is not None:
                                geometry["opacity"] = int(alpha.get("amt", 100000))/100000
                            if re.search(r"logo|标志|徽标", name, re.I) or (
                                    w < 420 and h < 230 and y < 180 and (x < 150 or x+w > 1740)):
                                geometry.update(master_layer=True, ppt_part="brand")
                            layers.append({**geometry, "type": "image", "asset": asset, "fit": "contain"})
                        else:
                            flag("图片缺失、格式不支持或超出大小限制")
                        continue
                    preset = child(shape_pr, "a:prstGeom")
                    preset = preset.get("prst") if preset is not None else None
                    fill = fill_color(child(shape_pr, "a:solidFill"), palette)
                    fill_ref = child(shape, "p:style/a:fillRef")
                    if (fill is None and preset and child(shape_pr, "a:noFill") is None
                            and fill_ref is not None and fill_ref.get("idx") not in {"0", "1000"}):
                        fill = fill_color(fill_ref, palette)
                    path = curve(shape_pr) if child(shape_pr, "a:custGeom") is not None else ""
                    stroke = child(shape_pr, "a:ln")
                    ink = fill_color(child(stroke, "a:solidFill"), palette) or fill_color(child(shape, "p:style/a:lnRef"), palette)
                    if preset == "line" or tag == "cxnSp":
                        fill = ink or palette["tx1"]
                        preset = "line"
                        if w > 8 and h <= 3 and child(stroke, "a:tailEnd") is not None:
                            preset = "rightArrow"
                            geometry.update(h=12, y=y-6)
                        else:
                            start = 100 if transform.get("flipV") == "1" else 0
                            if w <= 2:
                                geometry.update(w=3, y=y)
                            geometry.update(ppt_path=f"M0 {start} L100 {100-start}", ppt_line=2)
                    elif path:
                        geometry.update(ppt_path=path, ppt_line=0 if fill else
                                        max(.6, int(stroke.get("w", 12700))*sx) if stroke is not None else 1)
                        fill = fill or ink
                        if not inherited and not scenes and (x <= 1 or y <= 1 or x+w >= 1919 or y+h >= 1079):
                            geometry.update(ppt_part="decor", master_layer=True)
                    elif preset == "roundRect":
                        geometry["radius"] = min(w, h)/6
                    elif preset == "flowChartPredefinedProcess":
                        geometry["ppt_process"] = True
                    alpha = child(shape_pr, "a:solidFill/*/a:alpha")
                    if alpha is not None:
                        geometry["ppt_alpha"] = int(alpha.get("val", 100000))/100000
                    if stroke is not None and ink and not path and tag == "sp" and preset not in ("line", "rightArrow"):
                        if child(stroke, "a:noFill") is None:
                            geometry.update(ppt_border=ink, ppt_width=int(stroke.get("w", 12700))*sx)
                            if not fill:
                                geometry["ppt_alpha"] = 0
                                fill = ink
                    if fill and preset == "rect" and x <= 1 and w >= 1918 and geometry.get("ppt_alpha", 1) == 1:
                        if y <= 1 and h >= 990:
                            # The cover uses an opaque painted backdrop over the master.
                            layers.clear()
                            background = fill
                        if h >= 990 or h < 140 and (y < 40 or y+h > 1040):
                            geometry.update(master_layer=True, ppt_part="brand")
                    if fill:
                        layers.append({**geometry, "type": "shape", "shape": SHAPES.get(preset, "rect"), "color": fill})
                    style = "titleStyle" if role in {"title", "ctrTitle"} else "bodyStyle" if role else "otherStyle"
                    body = child(shape, "p:txBody")
                    label = text_layer(body, (x, y, w, h, sx, sy), name, sources,
                                       child(master, "p:txStyles/p:" + style), role, palette, fonts)
                    if label:
                        label.update(_id=target, ppt_part="body")
                        if preset in ("hexagon", "flowChartPredefinedProcess"):
                            margin = w * (.15 if preset == "hexagon" else .14)
                            label.update(x=x+margin, w=w-2*margin)
                        if role in {"title", "ctrTitle"}:
                            label["template_field"] = "title"
                        if inherited or label["y"] >= 1010 and label["size"] < 38:
                            label.update(master_layer=True, ppt_part="brand", template_field="footer" if y > 800 else "header")
                        elif re.fullmatch(r"\d{4}[年./-]\d{1,2}[月./-]\d{1,2}日?", label["text"]):
                            label.update(ppt_part="date")
                        lines = label["text"].splitlines()
                        if len(lines) >= 2 and w > 720 and label["ppt_part"] == "body" and role not in ("title", "ctrTitle"):
                            step = label["h"]/len(lines)
                            for i, line in enumerate(lines):
                                if line.strip() and len(layers) < MAX_LAYERS:
                                    layers.append({**label, "y": label["y"]+i*step, "h": step, "text": line.strip()})
                        elif len(layers) < MAX_LAYERS:
                            layers.append(label)
                        else:
                            flag("超出单页图层上限")
                    if not fill and not label and (preset or child(shape_pr, "a:custGeom") is not None):
                        flag("部分形状的路径或填充无法还原")

            if slide.get("showMasterSp") not in ("0", "false"):
                if layout is None or layout.get("showMasterSp") not in ("0", "false"):
                    walk(child(master, "p:cSld/p:spTree"), canvas, master_part)
                walk(child(layout, "p:cSld/p:spTree"), canvas, layout_part)
            walk(child(slide, "p:cSld/p:spTree"), canvas, slide_part)
            shot = animate(layers, slide, number, not scenes, number == visible[-1][0])
            scenes.append({**shot, "bg": background})
        if not any(shot["layers"] for shot in scenes):
            raise ValueError("没有识别到可编辑的文字、形状或图片，请检查 PPTX 内容")
        notes = [f"已将 {len(scenes)} 页 PowerPoint 转为镜头草稿，可逐页编辑图层。"]
        if hidden:
            notes.append(f"已跳过隐藏页 { '、'.join(hidden[:30]) }。")
        if len(visible) > MAX_SLIDES:
            notes.append(f"已导入前 {MAX_SLIDES} 个可见页。")
        for reason, pages in issues.items():
            notes.append("第 " + "、".join(map(str, sorted(pages))) + " 页" + reason + "。")
        notes.extend(check_topics(scenes, speakers))
        options = {"mode": "source", "opening": scenes[0]["ppt_page"]["number"]
                   if scenes[0]["ppt_page"]["role"] == "cover" else 0, "body": 0,
                   "closing": scenes[-1]["ppt_page"]["number"] if scenes[-1]["ppt_page"]["role"] == "ending" else 0}
        return {"name": PurePosixPath(title).stem, "ratio": ratio, "scenes": scenes, "ppt_style": options}, pictures, notes


def read(path, title):
    try:
        return parse(path, title)
    except (BadZipFile, ET.ParseError, OverflowError, RuntimeError, NotImplementedError) as error:
        raise ValueError("无法解析这个 PPTX 文件，请检查文件内容或重新另存后上传") from error


@lru_cache(maxsize=3)
def _visual_source(path, stamp, title):
    # Keep only the parsed source. Project-specific asset registration happens after lookup.
    return read(path, title)


def visual_source(source):
    """Only called after a preview, original-page course or template request."""
    path = source["path"]
    info = path.stat()
    raw, pictures, notes = _visual_source(path, (info.st_mtime_ns, info.st_size, info.st_ino), source["title"])
    # materialize rewrites picture references, and editing must never modify the cached deck.
    return deepcopy(raw), pictures, list(notes)


def materialize(project, pictures, index, *, origin=None):
    if origin:
        project["ppt_origin"] = origin
    imported, additions = {}, {}
    for part, raw in pictures.items():
        asset = m.register_asset(PurePosixPath(part).name, raw, "PowerPoint 模板插图")
        imported[part] = asset["id"]
        if asset["id"] not in index:
            index[asset["id"]] = m.find_asset(asset["id"])
            additions[asset["id"]] = {"title": asset["title"], "reusable": False, "tags": ["模板插图"]}
    for shot in project["scenes"]:
        for layer in shot["layers"]:
            if layer["type"] == "image":
                layer["asset"] = imported[layer["asset"]]
    return m.normalize_project(project, index), additions
