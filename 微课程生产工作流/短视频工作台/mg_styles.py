"""Reusable MG styles with six layouts built from native Studio layers."""

from copy import deepcopy
from functools import lru_cache
import json

import model as m
import code_styles


STYLES = {key: {**style, "id": key}
          for key, style in json.loads((m.HERE / "mg-style-packs.json").read_text(encoding="utf-8")).items()}
STYLES.update(code_styles.STYLES)
LAYOUTS = {"intro": "片头", "concept": "概念", "steps": "步骤", "comparison": "对比",
           "data": "数据", "summary": "总结"}
DEFAULT_LAYOUT = {"top": 139, "size": 92, "width": 1500, "body": 391}
PREVIEW_DIR = m.HERE / "style-previews"


def shape(name, box, color, *, opacity=1, radius=0, kind="rect", group):
    x, y, w, h = box
    return {"id": m.uid(), "name": name, "type": "shape", "group": group, "shape": kind,
            "x": x, "y": y, "w": w, "h": h, "color": color, "opacity": opacity, "radius": radius}


def ornaments(style, layout, ratio, group):
    if key := style.get("art"):
        theme = style["palette"]
        bar = shape("章节色标", (130, 79, 119, 9), theme["accent"], group=group, radius=4)
        bar.update(motion="reveal", motion_duration=.45)
        if layout in ("steps", "comparison", "data"):
            mark = shape(code_styles.ART[key]["motion"], (1528, 76, 270, 182), theme["accent"], group=group)
            mark.update(code_styles.program(key, theme["detail"], theme["paper"], theme["ink"], compact=True))
            return [bar, mark]
        return [bar]
    primary, secondary, third, fourth, highlight = style["decor"]
    edge = 1775 if ratio == "16:9" else 1735
    if style["motif"] == "flat":
        if layout in ("intro", "summary"):
            return [
                shape("图形底板", (1330, 122, 420, 260), primary, radius=70, opacity=.10, group=group),
                shape("插画圆形", (edge-142, 136, 122, 118), fourth, kind="ellipse", group=group),
                shape("插画贴纸", (1454, 248, 94, 91), secondary, kind="diamond", group=group),
                shape("插画连接点", (1596, 270, 31, 31), third, kind="ellipse", group=group),
            ]
        return [
            shape("插画分类卡", (1597, 166, 158, 114), primary, radius=29, opacity=.13, group=group),
            shape("插画重点", (1635, 207, 67, 57), fourth if layout == "data" else secondary,
                  kind="diamond" if layout == "comparison" else "ellipse", group=group),
        ]
    if style["motif"] == "glass":
        layers = []
        for color, cx, cy in ((primary, 1490, 213), (secondary, 495, 611)):
            for size, opacity in ((622, .10), (535, .08), (450, .07), (356, .05)):
                height = size if ratio == "16:9" else size*.57
                layers.append(shape("柔光", (cx-size/2, cy-height/2, size, height), color, opacity=opacity,
                                    kind="ellipse", group=group))
        layers.extend([
            shape("玻璃外框", (89, 92, 1742, 777), highlight, radius=51, opacity=.32, group=group),
            shape("半透明玻璃", (93, 96, 1734, 769), fourth, radius=48, opacity=.92, group=group),
            shape("玻璃高光", (1436, 100, 270, 4), third, radius=2, opacity=.62, group=group),
        ])
        return layers
    if style["motif"] == "editorial":
        colors = palette(style, layout)
        return [
            shape("编辑网格顶线", (128, 96, 1664, 4), colors["ink"], opacity=.29, group=group),
            shape("色标", (1640, 112, 151, 16), colors["accent"], group=group),
            shape("页脚细线", (128, 894, 1664, 3), colors["ink"], opacity=.25, group=group),
        ]
    if style["motif"] == "interface":
        return [
            shape("界面外框", (86, 96, 1748, 785), highlight, radius=34, group=group),
            shape("界面面板", (90, 100, 1740, 777), primary, radius=31, group=group),
            shape("界面顶部条", (154, 139, 340, 7), secondary, opacity=.57, radius=3, group=group),
            *(shape("界面状态点", (1630 + i * 49, 133, 22, 22), color, kind="ellipse", group=group)
              for i, color in enumerate((secondary, third, fourth))),
        ]
    if style["motif"] == "diagram":
        return [
            shape("流程左边线", (85, 128, 7, 680), secondary, group=group),
            shape("流程右标线", (1570, 137, 202, 6), secondary, group=group),
            shape("流程起点", (1554, 124, 32, 32), primary, kind="ellipse", group=group),
            shape("流程分支点", (1747, 116, 44, 44), third if layout == "steps" else fourth,
                  kind="diamond", group=group),
        ]
    if style["motif"] == "blueprint":
        return [
            shape("图纸顶线", (84, 90, 1752, 3), highlight, group=group),
            shape("图纸左标线", (84, 90, 3, 803), highlight, group=group),
            shape("图纸底线", (84, 893, 1752, 3), highlight, group=group),
            *(shape("图纸定位线", (84, y, 1752, 2), secondary, opacity=.65, group=group)
              for y in (329, 516, 703)),
            shape("图纸角标", (1710, 121, 76, 8), primary, group=group),
        ]
    return [
        shape("几何边线", (87, 101, 8, 753), third, group=group),
        shape("构成色块", (1409, 116, 341, 170 if layout in ("intro", "summary") else 110), primary, group=group),
        shape("几何圆", (edge-187, 153, 141, 141), secondary, kind="ellipse", group=group),
        shape("几何标记", (1410, 248, 54, 26), fourth, group=group),
    ]


def palette(style, variant):
    return {**style["palette"], **style["layouts"].get(variant, {}).get("palette", {})}


def frame(style, variant, headline, ratio, seconds, *, media_focused=False):
    colors = palette(style, variant)
    geometry = style["layouts"].get(variant, DEFAULT_LAYOUT)
    group = m.uid()
    labels = [{"id": group, "name": style["title"] + " · " + LAYOUTS[variant]}]
    width = geometry["width"] if ratio == "16:9" else min(geometry["width"] + 170, 1660)
    if style.get("art") and variant in ("steps", "comparison", "data"):
        width = min(width, 1350)
    size = geometry["size"]
    length = max(1, len(headline.strip()))
    size = min(size, max(44, width * 1.83 / length))
    title_top = geometry["top"] if ratio == "16:9" else geometry["top"] - 16
    title_height = max(84, size * (2.38 if length * size > width else 1.30))
    layers = [] if media_focused else ornaments(style, variant, ratio, group)
    layers.append({"id": m.uid(), "type": "text", "name": "镜头主标题", "template_field": "title",
                   "group": group, "x": 128 if style["motif"] != "glass" else 158, "y": title_top,
                   "w": width, "h": title_height, "size": size, "weight": style["weight"], "font": style["font"],
                   "text": headline, "color": colors["ink"], "theme_role": "ink",
                   "motion": "fade" if media_focused else style["entry"], "motion_ease": "out",
                   "motion_duration": min(.42 if media_focused else style["title_seconds"], seconds)})
    if not media_focused and style["settle_seconds"] and seconds > .18:
        title = layers[-1]
        pop_end = min(style["title_seconds"], seconds * .58)
        title["keys"] = [{"t": time, "x": title["x"], "y": title["y"], "scale": scale}
                         for time, scale in ((0, .86), (pop_end, style["overshoot"]),
                             (min(seconds, pop_end+style["settle_seconds"]), 1))]
        title["motion"] = "reveal"
        title["motion_duration"] = min(.19, pop_end)
    caption_top = 935 if ratio == "16:9" else 925
    scene = {"bg": colors["paper"], "layers": layers, "groups": labels,
             "caption_style": {"top": caption_top, "size": 46, "color": colors["ink"]}}
    left = 158 if style["motif"] == "glass" else 128
    body_top = max(geometry["body"], title_top + title_height + 37)
    body_bottom = min(caption_top - 49, 848) if style["motif"] == "interface" else caption_top - 49
    area = (left, body_top, 1920 - left, body_bottom)
    return scene, area


@lru_cache(maxsize=len(STYLES) * 2)
def _template(style_id, ratio):
    style = STYLES[style_id]
    scenes = []
    for variant, name in LAYOUTS.items():
        scene, _ = frame(style, variant, name, ratio, 5)
        scenes.append({**scene, "id": m.uid(), "name": name, "duration": 5})
    return m.normalize_project({"name": style["title"], "ratio": ratio, "scenes": scenes}, {})


def item(style_id, folder, ratio="16:9"):
    if ratio not in ("16:9", "9:16"):
        raise ValueError("画幅须为横版或竖版")
    style = STYLES[style_id]
    return {"id": style_id, "title": style["title"], "description": style["description"], "folder": folder,
            "aliases": list(style.get("aliases", ())),
            "style_pack": True, "style_version": style["version"], "layouts": list(LAYOUTS.values()),
            "preview_url": f"/style-preview/{style_id}.mp4?v={style['version']}",
            "poster_url": f"/style-preview/{style_id}.jpg?v={style['version']}",
            "project": deepcopy(_template(style_id, ratio))}
