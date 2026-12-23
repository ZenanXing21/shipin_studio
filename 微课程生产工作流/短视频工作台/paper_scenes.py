"""Editable scenes for physical interactions in the paper illustration style."""

import re

import desk_explainer as paper
import model as m
import motion_sync
from motion_canvas import Canvas


STORE = re.compile(r"奶茶店|咖啡馆|咖啡店|便利店|餐厅|餐馆|门店|饮品店")
DRINK = re.compile(r"奶茶|咖啡|果汁|饮料|气泡水|茶饮|一杯|来杯|喝的")
ORDER = re.compile(r"点单|下单|点(?:了|一杯|杯)?[^，。！？]{0,10}?(?:奶茶|咖啡|果汁|饮料|茶饮)|(?:来|要|给我)(?:一)?杯[^，。！？]{0,10}")
RECEIVE = re.compile(r"接过|拿到|递过来|(?:递给|递来)[^，。！？]{0,10}(?:杯|茶|咖啡|饮料)|取餐|取杯|取走")
ENTER = re.compile(r"走进|进店|推门|进入|来到|推开")
ACTIONS = {"enter": ENTER, "order": ORDER, "receive": RECEIVE}


def interaction(row, supplied=None):
    spoken = row.get("spoken", "")
    if (row.get("shot_spec") or {}).get("kind") == "software":
        return None
    context = " ".join((spoken, row.get("title", ""), row.get("visual", "")))
    narrative = motion_sync.spoken_text(spoken)
    events = {}
    if isinstance(supplied, dict):
        place = supplied.get("place")
        for item in supplied.get("actions", ())[:3] if isinstance(supplied.get("actions"), list) else (supplied,):
            if not isinstance(item, dict):
                continue
            action, quote = item.get("action"), item.get("quote")
            if not isinstance(action, str) or action not in ACTIONS or not isinstance(quote, str) or not 2 <= len(quote) <= 56:
                continue
            if (offset := next(motion_sync.excerpt_occurrences(narrative, motion_sync.spoken_text(quote)), None)) is not None:
                events.setdefault(action, (offset, quote))
        if events and isinstance(place, str) and place.strip():
            return pack(place.strip()[:12], events)
    store, drink = STORE.search(context), DRINK.search(context)
    if not (store or drink):
        return None
    for action, pattern in ACTIONS.items():
        for match in pattern.finditer(spoken):
            if action == "enter" and not store:
                continue
            before = motion_sync.spoken_text(spoken[:match.start()])
            if not re.search(r"(?:不要|不用|别|无需|从未|没有|不)$", before):
                events.setdefault(action, (len(before), match[0]))
                break
    place = store[0] if store else next((label for word, label in (("奶茶", "奶茶店"), ("咖啡", "咖啡馆"))
                                          if word in context), "饮品店")
    return pack(place, events) if events else None


def pack(place, events):
    return {"place": place, "actions": [{"action": action, "quote": quote}
             for action, (_, quote) in sorted(events.items(), key=lambda item: item[1][0])]}


def schedule(row, plan, seconds, anchor):
    start = row["start"]
    cues = row.get("cues", [])
    narrative = motion_sync.spoken_text(row.get("spoken", ""))
    events = []
    for event in plan["actions"]:
        quote = event["quote"]
        match = motion_sync.find_quoted_anchor(cues, quote, quote, start, start + seconds)
        offset = narrative.find(motion_sync.spoken_text(quote))
        at = match[0] - start if match else anchor + (seconds - anchor) * max(0, offset) / max(1, len(narrative))
        events.append((event["action"], max(events[-1][1] if events else 0, min(seconds*.94, at))))
    pace = {"calm": 1.0, "snappy": .58}.get((row.get("performance") or {}).get("tempo"), .82)
    return {action: (at, min(seconds*.99, at + pace, events[i+1][1] if i+1 < len(events) else seconds))
            for i, (action, at) in enumerate(events)}


def desk_needed(row):
    if (row.get("shot_spec") or {}).get("kind") == "software":
        return False
    return bool(re.search(r"便签|信封|纸张|资料交接|清单|单据|凭证|归档|摊开纸|翻动纸", row.get("spoken", "")))


def group(canvas, first, name, component=None):
    key = m.uid()
    for item in canvas.layers[first:]:
        item.update(id=m.uid(), group=key)
    return {"id": key, "name": name, **({"motion_component": component} if component else {})}


def shopfront(canvas, place, entrance, *, show_menu=False):
    first = len(canvas.layers)
    canvas.shape("门店地面", (921, 801, 894, 16), "#d5c4a9", shape="ellipse", opacity=.66)
    canvas.shape("店铺纸墙", (1001, 349, 724, 463), "#eddfc5", radius=37)
    canvas.shape("店铺玻璃", (1276, 457, 390, 246), "#cbdbca", radius=21)
    if entrance:
        at, entered = entrance
        canvas.shape("店门框", (1046, 448, 174, 351), "#547366", radius=18)
        canvas.shape("门内透光", (1057, 460, 152, 335), "#aec0aa", radius=12)
        canvas.shape("门扇", (1074, 460, 135, 335), "#6c8a77", radius=8)
        canvas.shape("门把手", (1093, 627, 11, 34), paper.PAPER, shape="pill")
        paper.animate_layers(canvas.layers[-2:], (1211, 625), [
            paper.Pose(at), paper.Pose(at + (entered-at)*.52, 43, scale=.78, easing="out"),
        ])
    if show_menu or not entrance:
        left = 1291 if entrance else 1084
        canvas.shape("店内菜单", (left, 477, 122, 112), paper.PAPER, radius=12)
        canvas.text("菜单标题", "菜单", (left+15, 487, 95, 28), 20, paper.INK, weight=690)
        for index, width in enumerate((82, 59, 71)):
            canvas.shape("菜单条目", (left+15, 525+16*index, width, 4), paper.MUTED, radius=3)
    canvas.shape("遮阳棚", (972, 399, 786, 58), paper.TEAL, radius=19)
    for offset in (118, 353, 589):
        canvas.shape("遮阳棚浅色条", (972+offset, 399, 106, 58), "#e5ead5", radius=9)
    canvas.shape("招牌纸板", (1160, 304, 409, 84), paper.PAPER, radius=24)
    canvas.text("门店招牌", place, (1175, 320, 379, 56), 35, paper.INK, align="center", weight=790)
    return group(canvas, first, "纸艺门店", "paper-storefront")


def counter(canvas, beats, *, grounded=False, request_label=""):
    first = len(canvas.layers)
    canvas.shape("点单柜台前沿", (1367, 659, 318, 23), "#ad885f", radius=7)
    canvas.shape("柜台", (1386, 677, 282, 136), "#d8bc8e", radius=13)
    canvas.shape("柜台纸纹", (1417, 710, 221, 68), "#edd6b1", radius=10)
    if order := beats.get("order"):
        at, done = order
        width = 138 if request_label else 56
        canvas.shape("点单小票", (1360, 592, width, 61), paper.PAPER, at, motion="rise", radius=6)
        if request_label:
            canvas.text("小票内容", request_label, (1368, 599, width-16, 33), 19, paper.INK, at, motion="reveal", weight=700)
        else:
            canvas.shape("小票字线", (1372, 607, 32, 4), paper.TEAL, at, motion="trace")
        if "acknowledge" in beats:
            checked_at = beats.get("acknowledge", (at+(done-at)*.55, done))[0]
            canvas.shape("小票确认", (1360+width-34, 631, 22, 14), paper.TEAL, checked_at, shape="check", motion="trace")
    if receive := beats.get("receive"):
        at, done = receive
        first_cup = len(canvas.layers)
        canvas.shape("杯身", (1574, 595, 46, 61), "#dca173", at, radius=9)
        canvas.shape("杯套", (1575, 615, 44, 19), paper.RUST, at, opacity=.65, radius=3)
        canvas.shape("杯沿", (1569, 589, 55, 12), paper.PAPER, at, radius=4)
        canvas.shape("吸管", (1594, 565, 6, 25), paper.RUST, at, rotation=10)
        paper.animate_layers(canvas.layers[first_cup:], (1586, 630), [
            paper.Pose(at), paper.Pose(at+(done-at)*.36, -51, -21), paper.Pose(done, -273, 16, easing="out"),
        ])
    return group(canvas, first, "点单柜台", "paper-order" if order else "paper-counter")


def frame(row, plan, seconds, anchor, *, narrative_beats=None):
    canvas = Canvas(row["title"], seconds)
    paper.heading(canvas, row["title"])
    canvas.layers[-1]["template_field"] = "title"
    beats = narrative_beats if narrative_beats is not None else schedule(row, plan, seconds, anchor)
    request = next((event["object"] for event in row.get("narrative", {}).get("actions", [])
                    if event["kind"] == "request" and event["object"]), "")
    groups = [group(canvas, 0, "镜头标题"), shopfront(canvas, plan["place"], beats.get("enter"), show_menu="inspect" in beats),
              counter(canvas, beats, grounded=narrative_beats is not None, request_label=request[:7])]
    return {"bg": paper.BACKGROUND, "layers": canvas.layers, "groups": groups}, (125, 355, 900, 753)
