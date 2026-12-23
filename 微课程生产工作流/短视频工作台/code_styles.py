"""Local style catalogue. Program IDs dispatch to audited renderers, never user code."""
import json
from pathlib import Path
import re


ART = json.loads(Path(__file__).with_name("code-styles.json").read_text(encoding="utf-8"))
PREFIX = "mg-code-"
COMPONENTS = {"art-" + key: key for key in ART}


def pack(key, row):
    paper, ink, panel, accent, detail = row["colors"]
    category = row["family"]
    serif = key in {"ink", "brush", "sketch", "plot", "riso"}
    hard = key in {"editor", "glitch", "pixel", "hud", "vhs", "ascii", "type", "comic", "dither"}
    return dict(id=PREFIX + key, title=row["title"], aliases=[category] if category != row["title"] else [],
                description=row["motion"] + "，适合" + row["use"] + "。", version=1,
                motif="code", art=key, font="serif" if serif else "sans",
                palette=dict(paper=paper, ink=ink, panel=panel, accent=accent, detail=detail),
                radius=0 if hard else 29, weight=700 if serif else 800,
                entry=row["entry"], title_seconds=.52, settle_seconds=0,
                components=dict(data="bars", process="steps", concept="art-" + key,
                                software="interface", character="portrait"),
                variations=dict(process=["process-rail", "step-cards"], data=["columns", "gauges"]),
                layouts={kind: dict(top=112, size=101 if kind == "intro" else 86, width=1420, body=307)
                         for kind in ("intro", "summary", "concept", "steps", "data", "comparison")})


STYLES = {PREFIX + k: pack(k, v) for k, v in ART.items()}


def program(key, detail, paper, ink, *, compact=False):
    return dict(code_art=key, art_detail=detail, art_paper=paper, art_ink=ink,
                art_compact=compact, art_speed=1)


def single(key, canvas):
    """An editable standalone insert, with independent copy and a bounded animation."""
    row = ART[key]
    paper, ink, panel, accent, detail = row["colors"]
    canvas.background = paper
    if key in ("type", "glitch"):
        canvas.text(row["motion"], row["focus"], (842, 174, 974, 720), 95, accent, align="center",
                    **program(key, detail, paper, ink))
    else:
        canvas.shape(row["motion"], (842, 174, 974, 720), accent, **program(key, detail, paper, ink))
    canvas.shape("引导线", (149, 308, 145, 12), detail, motion="reveal", radius=6)
    canvas.text("主题", row["title"], (140, 361, 686, 160), 102, ink, .06, motion=row["entry"], weight=850)
    canvas.text("要点", row["question"] if key in ("type", "glitch") else row["focus"],
                (148, 554, 658, 166), 54, accent, .52, motion="rise", weight=620)


# Select a visual metaphor only for a matching single concept. Other relationships
# keep their own scene template (a numeric comparison must never get invented bars).
CONCEPTS = (
    ("curve", "函数图|斜率|切线"), ("assembly", "模块拼装|分解重组"), ("editor", "执行代码|运行程序|命令行"),
    ("type", "排版|字距"), ("cut", "剪辑节奏|快剪"), ("sketch", "灵感|头脑风暴"),
    ("rosette", "几何对称|参数曲线"), ("aurora", "极光|色彩渐变"), ("vj", "舞台灯光|节拍同步"),
    ("audio", "声谱|频谱|音量变化"), ("mesh", "三维网格|曲面建模"), ("comic", "漫画分镜|漫画特效"),
    ("particle", "粒子|分子运动"), ("glitch", "信号干扰|信号中断"), ("pixel", "像素游戏|像素画"),
    ("ascii", "ASCII|字符编码"), ("data", "趋势图|折线图"), ("ink", "水墨|远山|山水画"),
    ("brush", "书法|汉字结构"), ("scope", "示波器|相位差"), ("plot", "等高线|单线绘图"),
    ("dither", "灰度|点阵图"), ("riso", "套印|孔版印刷"), ("grow", "植物生长|树木生长|枝叶|发芽"),
    ("tiles", "平面铺砌|铺砖"), ("fractal", "分形|自相似"), ("voxel", "体素|积木搭建"),
    ("hud", "雷达|目标锁定"), ("map", "路线规划|规划路线|配送路线"), ("demo", "消失点|透视法"),
    ("sand", "沙漏|落沙"), ("wind", "流场|风向|绕流"), ("vhs", "录像带|磁带"),
    ("fold", "折纸|纸飞机"), ("poly", "低多边形|三角剖分"), ("light", "光线追踪|材质反射"),
    ("space", "公转|行星轨道|太阳系"), ("glass", "折射|凸透镜"),
)


def for_concept(row):
    topic = " ".join((row.get("title", ""), row.get("screen", ""), *row.get("points", [])))
    return next(("art-" + key for key, pattern in CONCEPTS if re.search(pattern, topic, re.I)), None)


def compose_focus(scene, ratio):
    """Direct clean cover shots only. Never move cast, media, graph nodes or keywords."""
    layers = scene["layers"]
    if layers[0]["name"] != "章节色标":
        return
    if len(layers) == 3 and layers[2].get("code_art") and layers[2]["type"] == "text":
        bar, title, art = layers
        bar.update(x=837, y=65, w=246)
        title.update(x=128, y=100, w=1664, h=150, size=115, align="center")
        art.update(x=128, y=269, w=1664, h=628 if ratio=="16:9" else 514)
        return
    if len(layers) != 4 or not layers[2].get("code_art") or layers[3]["type"] != "text":
        return
    bar, title, art, label = layers
    key = art["code_art"]
    if ratio == "9:16":
        bar.update(x=839, y=95, w=242, h=6)
        title.update(x=118, y=130, w=1684, h=142, size=137, align="center")
        art.update(x=90, y=285, w=1740, h=356)
        label.update(x=150, y=704, w=1620, h=150, size=99)
        return
    if key in {"audio", "scope", "aurora", "wind", "map", "plot", "demo", "type", "glitch"}:
        bar.update(x=863, y=65, w=194)
        title.update(x=128, y=100, w=1664, h=145, size=106, align="center")
        art.update(x=208, y=250, w=1504, h=467)
        label.update(x=148, y=742, w=1624, h=142, size=68, align="center")
        return
    preceding = key in {"assembly", "pixel", "comic", "space", "sketch", "riso", "tiles", "grow",
                        "voxel", "fold", "sand", "light", "vj", "ascii", "poly"}
    x = 1096 if preceding else 136
    art.update(x=58 if preceding else 850, y=108, w=1012, h=775)
    bar.update(x=x+5, y=226, w=153, h=14, radius=7)
    title.update(x=x, y=282, w=713, h=246, size=117, align="left")
    label.update(x=x+4, y=552, w=706, h=286, size=65, align="left")
    if key in {"ink", "brush", "sketch", "plot"}:
        label["color"] = art["color"]


def title_only(scene, key, group, area, palette):
    """Keep an original title as a single editable line, even without secondary copy."""
    if key in ("type", "glitch"):
        scene["layers"][-1].update(program(key, palette["detail"], palette["paper"], palette["ink"]),
                                  x=144, y=162, w=1632, h=645, align="center", color=palette["accent"])
        return
    left, top, right, bottom = area
    scene["layers"].append(dict(type="shape", name=ART[key]["motion"], group=group,
        x=left, y=top, w=right-left, h=bottom-top, color=palette["accent"], motion="fade",
        **program(key, palette["detail"], palette["paper"], palette["ink"])))
