"""Resolve a visual requirement within the caller's project scope.

The vector subset has one source of geometry for SVG and editable Studio layers.
No supplied SVG, HTML, filesystem location or remote URL is executed.
"""
from pathlib import Path
import re
from xml.etree import ElementTree as ET

import model as m

# Each item is shape, bounding box, palette slot, optional angle. Coordinates use 100 units.
ICONS = {
    "search": ("放大镜|搜索|检索|查找|search", [("ring", 9, 8, 60, 60, 0), ("pill", 57, 69, 40, 10, 1, 45)]),
    "clock": ("时钟|时间|计时|clock", [("ring", 6, 6, 88, 88, 0), ("pill", 47, 21, 6, 32, 0),
                                       ("pill", 46, 54, 26, 6, 1, 33)]),
    "check": ("对勾|勾选|完成|通过|check", [("ring", 4, 4, 92, 92, 0), ("pill", 22, 52, 25, 7, 1, 45),
                                           ("pill", 36, 46, 44, 7, 1, -45)]),
    "alert": ("警告|风险|注意|alert", [("triangle", 4, 6, 92, 86, 1), ("pill", 47, 39, 6, 27, 2),
                                      ("ellipse", 46, 72, 8, 8, 2)]),
    "document": ("文件|文档|清单|报告|document", [("rect", 15, 5, 70, 90, 0),
        ("rect", 23, 13, 54, 74, 2), *[("pill", 30, 28+i*16, 40-i*4, 5, 1) for i in range(3)]]),
    "person": ("联系人|个人账户|账户|账号|account", [("ellipse", 32, 8, 36, 36, 0), ("pill", 12, 51, 76, 38, 1)]),
    "folder": ("目录|文件夹|folder", [("rect", 6, 16, 36, 18, 0), ("rect", 6, 27, 88, 56, 0), ("rect", 6, 41, 88, 42, 1)]),
    "message": ("对话|消息|气泡|聊天|message", [("pill", 2, 12, 96, 62, 0), ("triangle", 18, 58, 23, 30, 0, 180),
                                             *[("ellipse", 26+i*20, 38, 9, 9, 2) for i in range(3)]]),
    "lock": ("锁|安全|密码|lock", [("ring", 25, 5, 50, 62, 0), ("rect", 13, 38, 74, 54, 0),
                                 ("ellipse", 43, 51, 14, 14, 2), ("pill", 47, 60, 6, 16, 2)]),
    "chart": ("柱状图|数据统计|chart", [("rect", 10+29*i, 60-i*22, 20, 30+i*22, int(i == 2)) for i in range(3)]),
    "mail": ("邮件|信封|mail", [("rect", 4, 19, 92, 62, 0), ("triangle", 5, 20, 90, 37, 1, 180)]),
    "pin": ("地点|定位|地标|pin", [("triangle", 19, 41, 62, 56, 0, 180), ("ellipse", 15, 3, 70, 68, 0),
                                    ("ellipse", 35, 20, 30, 30, 2)]),
}
SHAPES = {"圆形": "ellipse", "圆环": "ring", "方框": "rect", "矩形": "rect", "三角形": "triangle",
          "菱形": "diamond", "六边形": "hexagon", "箭头": "arrow", "星芒": "spark"}
PHOTO = re.compile(r"实拍|照片|摄影|真实拍摄|photo(?:graph)?", re.I)
VECTOR = re.compile(r"图标|小图示|icon|svg|简单图形", re.I)
KINDS = {"auto", "icon", "shape", "photo", "illustration"}
PICTURE = re.compile(r"照片|实拍|摄影|插画|配图|背景图|示意图片|场景图|产品图|图片|写实图|photo|illustration", re.I)
NO_PICTURE = re.compile(r"(?:不用|不要|不使用|无需|不需要|避免|不生成|禁止|而非|不必|不做)"
                        r"(?:任何|再|用|使用|放|生成|绘制|添加|插入|一张|整幅|整张|静态|额外|的)*"
                        r"(?:" + PICTURE.pattern + r")", re.I)


def video_for(row, videos, proposal):
    """Only embed explicitly requested footage. Style references remain references."""
    visual = row.get("visual", "")
    if not videos or re.search("仅供参考|仅作参考|只作参考|不使用|不要|不用|不插入|仿照|参考视频|视频风格", visual):
        return None
    if not re.search(r"(?:播放|插入|嵌入|展示|使用|放入).{0,60}(?:视频|录像|录屏|片段|\.mp4|\.webm)", visual, re.I):
        return None
    names = [key for key, v in videos.items() if v["title"].casefold() in visual.casefold()]
    if len(names) == 1:
        return names[0]
    key = proposal.get("asset")
    if proposal.get("kind") == "video" and isinstance(key, str) and key in videos:
        return key
    return None


def image_requirement(row, need, proposal):
    """An explicit request for a picture survives a missing library or image plan."""
    if need and (need.get("role") or need.get("scene_reference")):
        return need
    visual = row.get("visual") or ""
    kind = proposal.get("kind", (need or {}).get("kind"))
    visual, exclusions = NO_PICTURE.subn("", visual)
    if exclusions and not PICTURE.search(visual):
        return None
    if kind in ("icon", "shape"):
        return need
    required = kind in ("photo", "illustration") or PICTURE.search(visual)
    if not required:
        return need
    title = str(proposal.get("name") or (need or {}).get("name") or row.get("title") or "分镜配图")[:100]
    prompt = str(proposal.get("prompt") or (need or {}).get("prompt") or visual or title)[:1300]
    return {"tags": [], "asset": "", "reusable": False, **(need or {}), "name": title,
            "prompt": prompt, "kind": "photo" if kind == "photo" or PHOTO.search(visual) else "illustration"}


def route(row, need, images, match, *, requested="auto", refs=()):
    subject = (need or {}).get("name", "")
    visual = NO_PICTURE.sub("", row.get("visual", ""))
    hint = (subject + " " + visual).strip()
    if (row.get("narrative_cast") or row.get("narrative")) and not need:
        return {"source": "rig"}
    if need and (need.get("role") or need.get("scene_reference") or need.get("indexed_character")):
        return {"source": "character"}
    if not subject and not (VECTOR.search(visual) or PHOTO.search(visual) or requested in ("icon", "shape", "photo")):
        return {"source": "diagram"}
    if match and match in images and (match in refs or not re.search("logo|标志|徽标", images[match]["title"], re.I)):
        if requested != "photo" and not PHOTO.search(hint) or is_photo(images[match]):
            return {"source": "local", "asset": match}
    if requested == "photo" or PHOTO.search(hint):
        words = [PHOTO.sub("", subject).strip(), *row.get("keywords", []), *(need or {}).get("tags", [])]
        def score(item):
            title = " ".join([Path(item["title"]).stem, *item.get("tags", [])]).casefold()
            return sum(len(w) for w in words if len(w) >= 2 and w.casefold() in title)
        choices = [(score(item), key) for key, item in images.items() if is_photo(item)]
        best, key = max(choices, default=(0, ""))
        return {"source": "photo", "asset": key} if best else {"source": "illustration", "reason": "no-photo"}
    if requested in ("icon", "shape") or VECTOR.search(hint) or subject in SHAPES:
        for label, shape in SHAPES.items():
            if label in hint:
                return {"source": "svg", "key": shape}
        for key, (pattern, _) in ICONS.items():
            if re.search(pattern, hint, re.I):
                return {"source": "icon", "key": key}
        return {"source": "diagram"}
    return {"source": "illustration" if need and need.get("prompt") else "diagram"}


def is_photo(item):
    return PHOTO.search(" ".join([item["title"], *item.get("tags", []), *item.get("directories", [])])) is not None


def geometry(key):
    if key in ICONS:
        return ICONS[key][1]
    if key in SHAPES.values():
        return [(key, 6, 6, 88, 88, 0)]
    return []


def svg(key, colors=("#275c58", "#d88044", "#fffdf4")):
    """Safe standalone source used in the routing record, including offline exports."""
    root = ET.Element("svg", xmlns="http://www.w3.org/2000/svg", viewBox="0 0 100 100")
    for shape, x, y, w, h, slot, *angle in geometry(key):
        cx, cy = x+w/2, y+h/2
        style = dict(fill=colors[slot])
        if angle:
            style["transform"] = f"rotate({angle[0]} {cx} {cy})"
        if shape in ("ring", "ellipse"):
            if shape == "ring":
                style.update(fill="none", stroke=colors[slot], **{"stroke-width": "6"})
            ET.SubElement(root, "ellipse", cx=str(cx), cy=str(cy), rx=str(w/2), ry=str(h/2), **style)
        elif shape in ("rect", "pill"):
            ET.SubElement(root, "rect", x=str(x), y=str(y), width=str(w), height=str(h),
                          rx=str(min(w,h)/2 if shape == "pill" else 2), **style)
        else:
            points = {"triangle": "50,0 100,100 0,100", "diamond": "50,0 100,50 50,100 0,50",
                      "hexagon": "25,0 75,0 100,50 75,100 25,100 0,50",
                      "spark": "50,0 64,36 100,50 64,64 50,100 36,64 0,50 36,36",
                      "arrow": "0,35 60,35 60,0 100,50 60,100 60,65 0,65"}[shape]
            style["transform"] = f"translate({x} {y}) scale({w/100} {h/100}) " + style.get("transform", "")
            ET.SubElement(root, "polygon", points=points, **style)
    return ET.tostring(root, encoding="unicode")


def place(scene, key, area, theme, start, seconds):
    parts = geometry(key)
    if not parts or len(scene["layers"]) + len(parts) > 48:
        return area
    left, top, right, bottom = area
    side = min((right-left)*.27, (bottom-top)*.72)
    if side < 80 or right-left-side < 420:
        return area
    group = m.uid()
    scene["groups"].append({"id": group, "name": "矢量图 · " + key, "motion_component": "vector-icon"})
    for i, (shape, x, y, w, h, slot, *angle) in enumerate(parts):
        scene["layers"].append({"id": m.uid(), "group": group, "type": "shape", "shape": shape,
            "name": key + " " + str(i+1), "color": (theme["accent"], theme["detail"], theme["panel"])[slot],
            "x": left + side*x/100, "y": (top+bottom-side)/2 + side*y/100,
            "w": w*side/100, "h": h*side/100, "rotation": angle[0] if angle else 0,
            "start": min(seconds-.02, start+i*.055), "stroke_width": min(20, side*.06),
            "motion": "trace" if shape == "ring" else "pop" if i else "iris"})
    return left+side+38, top, right, bottom
