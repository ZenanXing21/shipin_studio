"""Stage actions around the object of attention in the paper explainer.

Coordinates are the same editable 1920 x 1080 layers used by the editor.
All event times are local to the confirmed voice window. The last band is
reserved for subtitles. Unsupported relationships stay in the diagram path.
"""

from math import cos, hypot, radians, sin
import re
import unicodedata

import character_cutout
import character_motion
import character_runtime
import desk_explainer as paper
import model
import motion_sync
import narrative
import paper_scenes
import storyboard_visuals
import visual_outline
from desk_explainer import INK, TEAL, RUST, SAGE, PAPER, PEACH, CLAY, Pose
from motion_canvas import Canvas


PINE = "#1e453d"
ORANGE = "#e89958"
PALE = "#dde9dd"


def blocking(row, spec):
    """Select a physical action before choosing the visual treatment."""
    people = row.get("performers") or []
    events = row.get("narrative", {}).get("actions", [])
    kinds = {event["kind"] for event in events}
    if row.get("directed", {}).get("kind") == "interaction" and len(people) == 2:
        return "exchange" if "handoff" in kinds else "dialogue"
    if not row.get("title") or len(spec["items"]) > (5 if kinds & {"write", "type"} else 4):
        return None
    analogy = visual_outline.metaphor(row.get("metaphor"), row.get("spoken", ""))
    change = (analogy or {}).get("change")
    if (change and len(people) <= 1 and spec["kind"] not in {"data", "software"}
            and 1 <= len(spec["items"]) <= 4 and not kinds & {"inspect", "write", "type", "handoff"}
            and all(link["kind"] in {"example", "sequence", "contrast", "cause"} for link in row.get("relations", []))):
        if change == "偏离" and re.search("越.{1,4}越|扩大|放大|加剧", analogy["quote"]):
            return "amplify"
        if change == "延伸" and "choose" in kinds and len(spec["items"]) >= 2:
            return "path"
        if change in ("延伸", "偏离"):
            return "chain" if change == "延伸" else "drift"
        if change == "分歧" and len(spec["items"]) >= 2:
            return "path"
    supported_links = {"sequence", "example"}
    # In an acted event the prop itself carries the state change, such as
    # a checked document changing hands or a response appearing on paper.
    if people and narrative.acted_event(row):
        if kinds & {"write", "type", "handoff", "inspect"}:
            supported_links.update(("cause", "input"))
        if kinds & {"write", "type"}:
            supported_links.add("parallel")
    if len(people) == 1 and kinds == {"inspect"}:
        # Parallel checks are independent entries in a single inspection.
        supported_links.add("parallel")
    if "inspect" in kinds and ("reject" in kinds or "acknowledge" in kinds) and len(spec["items"]) == 2:
        supported_links.add("cause")
    if (len(people) > 2 or spec["kind"] in ("software", "data") or
            row.get("layout") in ("hierarchy", "cycle", "timeline", "containment") or
            any(link["kind"] not in supported_links or link.get("condition") for link in row.get("relations", []))):
        return None
    if len(people) == 2 and any(e["kind"] == "handoff" and e["target"] and (
            e.get("object") or any(next_event["actor"] == e["target"] and next_event["kind"] == "inspect"
                                   for next_event in events[i+1:])) for i, e in enumerate(events)):
        return "exchange"
    if ("request" in kinds and people and
            not kinds & {"handoff", "write", "reject", "inspect"}):
        return "dialogue"
    if len(people) > 1:
        return None
    if people and kinds & {"write", "type"}:
        return "writing"
    if people and "reject" in kinds and re.search(r"暂缓|不予|退回|暂不|不能引用|停止|撤回", row.get("spoken", "")):
        return "decision"
    if people and "inspect" in kinds:
        return "search"
    if people and "think" in kinds:
        return "ponder"
    if len(spec["items"]) >= 2 and ("choose" in kinds or
            re.search(r"分岔|分叉|错误的路径|走错(?:路|方向)|猜下一个词|预测下一个词", row.get("spoken", ""))):
        return "path"
    if people and "react" in kinds and re.search("回答|回复|答复", row.get("spoken", "")):
        return "dialogue"
    return None


def text_size(text, width, maximum):
    cells = sum(1 if unicodedata.east_asian_width(ch) in ("W", "F") else .63 for ch in text)
    return max(24, min(maximum, int((width-16)/max(1, cells))))


class Stage:
    def __init__(self, row, spec, clock, seconds, anchor, kind):
        self.row, self.clock, self.seconds, self.anchor = row, clock, seconds, anchor
        self.people = row.get("performers") or []
        self.events = list(zip(row.get("narrative", {}).get("actions", []), clock))
        self.items = spec["items"] or [{"label": row.get("screen") or row["title"], "trigger": ""}]
        if kind in ("ponder", "exchange", "search"):
            # A production note such as "…比喻" is not part of a role's name.
            subject = re.fullmatch(r"(.{2,8})(?:比喻|类比|举例)", row["title"])
            if (subject and row["title"] not in row["spoken"]
                    and subject[1] in {person["role"] for person in self.people}):
                self.row = row = {**row, "title": subject[1]}
            # The scene already names the subject, and the action is visible.
            # Keep the timed objects of that action, without repeating the title.
            self.items = [v for v in self.items if not storyboard_visuals.grounded_excerpt(
                row["title"], v["label"])] or self.items
        self.canvas = Canvas(row["title"], seconds)
        self.groups, self.first = [], 0
        self.dark = kind in {"path", "drift"}
        self.background = PINE if self.dark else paper.BACKGROUND
        self.ink = PAPER if self.dark else INK
        self.slots = []
        self.grip = []
        self.pen = []
        self.kind = kind

    def group(self, name, component):
        if len(self.canvas.layers) > self.first:
            self.groups.append(paper_scenes.group(self.canvas, self.first, name, component))
            self.first = len(self.canvas.layers)

    def at(self, value):
        return max(0, min(self.seconds-.025, value))

    def when(self, kinds, fallback=None):
        return next((span for event, span in self.events if event["kind"] in kinds),
                    (self.anchor if fallback is None else fallback, self.seconds))

    def label(self, i):
        return self.items[i]["label"]

    def cue(self, i, fallback):
        word = self.items[i].get("trigger", "")
        if word:
            match = motion_sync.find_quoted_anchor(self.row.get("cues", []), word, word, self.row["start"], self.row["end"])
            if match:
                return self.at(match[0]-self.row["start"])
        return self.at(fallback)

    def copy(self, name, text, box, size, color, t, **style):
        size = text_size(text, box[2], size)
        x, y, w, h = box
        if size*len(text) <= w and h > size*1.3:
            box = (x, y+(h-size*1.24)/2, w, size*1.26)
        self.canvas.text(name, text, box, size, color, self.at(t), **style)

    def actor(self, person, box, facing, compact):
        role = person["role"]
        track = {**self.row, "performance": person["performance"], "event_clock": self.clock,
                 "reaction_events": [n for n, (event, _) in enumerate(self.events, 1) if event["target"] == role]}
        look = person["look"]
        if self.kind == "search" and look["form"] == "open-book":
            look = {**look, "magnifier": False}
        layers, group = character_motion.draw(person["name"], look, box, track, self.anchor, self.seconds,
                                              facing=facing, compact=compact)
        if role != person["name"]:
            group["name"] = f"{role} · {person['name']}"[:100]
        if person.get("rig_id"):
            group["rig_id"] = person["rig_id"]
        return layers, group

    def build(self):
        c = self.canvas
        # If the heading is the answer itself, reveal it with its node instead.
        if not any(item["label"] == self.row["title"] for item in self.items):
            c.shape("标题短线", (139, 109, 83, 8), ORANGE if self.dark else RUST, radius=4, motion="reveal")
            self.copy("镜头主标题", self.row["title"], (132, 141, 1660, 103), 74, self.ink, 0, motion="rise", weight=800)
            self.group("主标题", "paper-title")
        getattr(self, self.kind)()
        self.group("叙事道具", "paper-"+self.kind)
        # Keep only the words not already visible on an object, with their
        # own arrival times. Never stamp a verdict at frame zero.
        texts = [layer["text"] for layer in c.layers if layer["type"] == "text"]
        extra = storyboard_visuals.missing_terms(self.row.get("keywords", []), texts)
        if extra:
            value = "  ·  ".join(dict.fromkeys(extra))
            self.copy("必留关键词", value, (140, 843, 1640, 60), 34, PALE if self.dark else TEAL,
                      max([layer["start"] for layer in c.layers if layer["type"] == "text"] or [0]),
                      align="center", motion="fade")
            self.group("补充关键词", "paper-terms")
        # Two actors may have detailed faces. Compact the human rig only
        # when required; never drop a participant to make the shot fit.
        for compact in (False, True):
            parts = [self.actor(*slot, compact) for slot in self.slots]
            count = len(c.layers)+sum(len(layers) for layers, _ in parts)
            if count <= model.MAX_LAYERS:
                break
        if count > model.MAX_LAYERS:
            return None
        actors = [layer for layers, _ in parts for layer in layers]
        layers = actors+c.layers
        if self.grip and parts:
            character_runtime.contact(layers, parts[0][1], self.grip, replace=self.kind != "ponder",
                                      writing=bool(self.pen))
            if self.pen:
                # The arm solver may clamp a requested pose to the reach of this
                # particular drawing. Keep the pencil in the actual palm.
                contacts = parts[0][1]["rig"]["contacts"]
                for piece in self.pen:
                    for key, (_, tx, ty), (_, px, py) in zip(piece["keys"], self.grip, contacts):
                        key["x"] += px-tx
                        key["y"] += py-ty
            # The hand belongs in front of the tool. The page must not cover the elbow.
            for part in actors:
                if part["name"] in ("左袖", "左臂", "左前臂", "左手") or (
                        part.get("rig_skin") and part["group"] == parts[0][1]["id"]):
                    layers.remove(part)
                    layers.append(part)
            for piece in self.pen:
                layers.remove(piece)
                layers.append(piece)
        if self.kind == "exchange":
            for (person, _, _), (_, group) in zip(self.slots, parts):
                character_runtime.contact(layers, group, self.grasps.get(person["role"]))
            for part in actors:
                if part["name"] == "左手":
                    layers.remove(part)
                    layers.append(part)
        return {"bg": self.background, "layers": layers,
                "caption_style": {"color": self.ink, "top": 922, "size": 50, "weight": 600},
                "groups": [g for _, g in parts]+self.groups}

    def dialogue(self):
        c = self.canvas
        first = next((event["actor"] for event, _ in self.events if event["kind"] == "request"), "")
        two = len(self.people) == 2
        for actor in self.people:
            left = actor["role"] == first if two else False
            box = (55 if left else 1295, 280, 570, 546) if two else (1060, 223, 720, 647)
            self.slots.append((actor, box, -1 if left else 1))
        count = len(self.items)
        height = min(160, 475/count)
        for i in range(count):
            even = i % 2 == 0
            at = self.events[i][1][0] if i < len(self.events) else self.anchor+i*self.seconds/count
            at = self.cue(i, at)
            x = (601 if even else 672) if two else (146 if even else 294)
            w = 646 if two else 812
            y = 540+(i-(count-1)*.5)*(height+28)-height*.5
            color = PAPER if even else PINE
            c.shape("话尾", (x+34 if even else x+w-86, y+height-29, 53, 44), color, at,
                    shape="triangle", rotation=200 if even else 160, motion="fade")
            c.shape("发言" if even else "回应", (x, y, w, height), color, at, radius=height*.30, motion="pop")
            self.copy("对话内容", self.label(i), (x+24, y, w-48, height), 50, INK if even else PAPER, at,
                      align="center", motion="reveal", motion_duration=.64, weight=730)
        if count >= 2:
            a, b = self.when({"request"})
            b = min(b, self.cue(1, b))
            if b-a > .65:
                for j in range(3):
                    c.shape("等待回应", (918+j*38, 606, 19, 19), TEAL, self.at(a+.20+j*.13),
                            shape="ellipse", motion="pop", end=b)

    def writing(self):
        c = self.canvas
        bounds = (125, 246, 630, 575)
        self.slots.append((self.people[0], bounds, -1))
        t, end = self.when({"write", "type"})
        typing = any(e["kind"] == "type" for e, _ in self.events)
        c.shape("工作面阴影", (681, 296, 1015, 520), "#dcdac9", radius=26, rotation=1.7)
        c.shape("输入面板" if typing else "答题纸", (657, 280, 1015, 518), PAPER, radius=22)
        if typing:
            for j, color in enumerate((ORANGE, CLAY, TEAL)):
                c.shape("窗口控制点", (701+j*34, 315, 19, 19), color, shape="ellipse")
        else:
            c.shape("装订线", (760, 291, 4, 495), PEACH)
            c.shape("胶带", (1032, 257, 244, 50), "#d2b875", opacity=.75, rotation=-4)
        count = len(self.items)
        spans = [span for e, span in self.events if e["kind"] in ("write", "type")]
        end = spans[-1][1]
        look = self.people[0]["look"]
        measured = not typing and look.get("form") == "cutout" and look.get("source_pose")
        n = count if typing or measured else max(3, count)
        ticks = [self.at(spans[i][0] if len(spans) == n else t+(end-t)*i/n) for i in range(n)]
        for i in range(n):
            if i < count:
                earliest = ticks[i-1] if i else 0 if measured else t
                ticks[i] = self.at(max(earliest, self.cue(i, ticks[i])))
        if measured:
            end = min(self.seconds, max(end, ticks[-1]+1.25))
        trace, start = [], ticks[0]
        gap = min(135, 380/n) if typing else 380/n
        for i in range(n):
            y = 366+gap*i
            length = (682, 578, 416)[i%3]
            at = ticks[i]
            span = min(2.6, max(.06, ((ticks+[end])[i+1]-at)*.56))
            c.shape("纸面横线", (800, y+gap-14, 756, 3), PALE)
            if i < count:
                text = self.label(i)
                size = text_size(text, 715, min(49, int(gap*.57)))
                length = min(710, max(80, size*len(text)))
                self.copy("输入文字" if typing else "手写内容", text, (811, y-12, length+26, gap), size,
                          INK, at, weight=690, motion="reveal", motion_duration=span)
            else:
                c.shape("笔迹", (815, y+gap*.45, length, 13), "#739889", at, radius=6,
                        motion="reveal", motion_duration=span)
            if measured:
                # An earlier constraint can be read before a person puts pen
                # to paper. Do not mime writing during an unrelated explanation.
                active = next(((lo,hi) for lo,hi in spans if lo-.06 <= at <= hi+.15), None)
                if not active:
                    continue
                span = min(span, .85, max(.06, active[1]-at))
            trace.extend([Pose(at, 0, y-366), Pose(self.at(at+span), length+45, y-366, rotation=0 if typing else -4)])
        if typing:
            first = len(c.layers)
            y = 366+gap/2
            c.shape("输入光标", (817, y-27, 7, 53), ORANGE, start)
            paper.animate_layers(c.layers[first:], (821, y+14), trace)
            self.keyboard(bounds, trace)
            return
        if measured:
            if not trace:
                trace = [Pose(t), Pose(self.at(min(t+.75, spans[-1][1])), 325)]
            self.handwriting(look, bounds, trace)
            return
        if trace[-1].time < self.seconds-.55:
            trace.append(Pose(self.at(trace[-1].time+.42), -46, 303, rotation=-17))
        # A small writing pad and enlarged output share the cue, so the
        # wrist travels a few centimetres instead of the full page width.
        c.shape("书写板", (531, 591, 194, 122), TEAL, radius=18)
        c.shape("书写面", (541, 600, 174, 101), PALE, radius=12)
        small = [Pose(k.time, k.dx*.088, k.dy*.20, rotation=k.rotation) for k in trace]
        first = len(c.layers)
        c.shape("笔尖", (583, 604, 19, 27), INK, start, shape="triangle", rotation=160)
        c.shape("铅笔", (558, 500, 22, 115), "#e8a447", start, radius=6, rotation=-20)
        c.shape("橡皮", (540, 494, 22, 20), RUST, start, radius=4, rotation=-20)
        paper.animate_layers(c.layers[first:], (582, 590), small)
        self.grip = [(k.time, 582+k.dx, 590+k.dy) for k in small]

    def handwriting(self, look, bounds, trace):
        """Place the tablet within the drawn arm's reach, then write in short strokes."""
        c = self.canvas
        _, joints = character_cutout.geometry(look, bounds)
        a,b,d = (joints["right_"+k] for k in ("shoulder","elbow","wrist"))
        reach = hypot(a[0]-b[0], a[1]-b[1]) + hypot(d[0]-b[0], d[1]-b[1])
        # Reserve enough reach for the entire stroke, including the final
        # downstroke. Moving the pencil alone would leave the ink behind.
        x, y = a[0]+reach*.56, a[1]+reach*.70
        width = max(66, min(128, reach*.94))
        c.shape("书写板", (x-15, y+16, width, 87), TEAL, radius=10)
        c.shape("书写面", (x-9, y+22, width-12, 75), PALE, radius=6)
        for i in range(3):
            c.shape("书写线", (x-3, y+43+i*19, width-26, 2), SAGE)
        ticks = {}
        def put(t, dx, dy, turn=0):
            t = round(self.at(t), 3)
            ticks[t] = Pose(t, dx, dy, rotation=turn)
        for begin, finish in zip(trace[::2], trace[1::2]):
            distance = min(reach*.17, width*.35, max(width*.19, finish.dx*.1))
            row = min(reach*.08, 22, begin.dy*.07)
            if ticks and begin.time > max(ticks)+.35:
                held = ticks[max(ticks)]
                put(begin.time-.23, held.dx, held.dy, held.rotation)
            put(begin.time, 0, row)
            # Apply the same cue limit as motion_sync.bound_scene to the hand.
            # The next cue may already describe a different reaction.
            stop = next((cue["end"] - self.row["start"] for cue in self.row.get("cues", ())
                         if cue["start"]-.001 <= self.row["start"]+begin.time < cue["end"]), finish.time)
            span = max(.06, min(finish.time, stop)-begin.time)
            for k in range(1,5):
                put(begin.time+span*k/4, distance*k/4, row-(k%2)*5, -4*(k%2))
            c.shape("落笔痕迹", (x+12, y+31+row, distance, 4), INK, begin.time, radius=2,
                    motion="reveal", motion_duration=span)
        last = ticks[max(ticks)]
        release = self.at(last.time+.36)
        put(release, last.dx+4, last.dy-12, -12)
        poses = [ticks[at] for at in sorted(ticks)]
        start, first = poses[0].time, len(c.layers)
        c.shape("笔尖", (x+6, y+19, 13, 18), INK, start, shape="triangle", rotation=156)
        c.shape("铅笔", (x-14, y-49, 14, 76), "#e8a447", start, radius=4, rotation=-24)
        c.shape("橡皮", (x-28, y-55, 15, 13), RUST, start, radius=3, rotation=-24)
        self.pen = c.layers[first:]
        if release-start > .06:
            for piece in self.pen:
                piece["end"] = release
        paper.animate_layers(self.pen, (x, y), poses)
        self.grip = [(k.time, x+k.dx, y+k.dy) for k in poses]

    def keyboard(self, bounds, trace):
        c = self.canvas
        x,y = 531,591
        look = self.people[0]["look"]
        if look.get("source_pose"):
            (left,top,width,height), _ = character_cutout.geometry(look, bounds)
            u,v,w,h = look["images"]["right_hand"]["box"]
            x,y = left+(u+w/2)*width-23, top+(v+h/2)*height-24
        c.shape("键盘", (x, y, 145, 73), TEAL, radius=13)
        keys = [(x+9+26*col, y+9+28*row) for row in range(2) for col in range(5)]
        for left, top in keys:
            c.shape("键帽", (left, top, 22, 22), PALE, radius=4)
        tap = 0
        for beginning, end in zip(trace[::2], trace[1::2]):
            span = end.time-beginning.time
            if span < .04:
                continue
            for fraction in (0,.54):
                left, top = keys[(1, 2, 6)[tap % 3]]
                at = beginning.time+span*fraction
                release = at+min(.11, span*.28)
                c.shape("按键反馈", (left, top, 22, 22), ORANGE, at, radius=4, end=release)
                self.grip.extend([(at, left+11, top+11), (release, left+11, top+4)])
                tap += 1
        self.grip = sorted({round(at, 3): (round(at, 3), left, top) for at, left, top in self.grip}.values())

    def decision(self):
        c = self.canvas
        self.slots.append((self.people[0], (148, 241, 582, 592), -1))
        at, stop = self.when({"reject"})
        c.shape("文件底页", (774, 289, 875, 498), CLAY, radius=21, rotation=-4)
        c.shape("待处理文件", (753, 288, 881, 498), PAPER, radius=18, motion="rise")
        for i in range(len(self.items)-1):
            self.copy("待核事项", self.label(i), (805, 327+i*61, 764, 61), 44, INK, self.cue(i, self.anchor),
                      weight=730, motion="reveal")
        first = len(c.layers)
        for y in (548, 699):
            c.shape("印章横线", (894, y, 603, 9), RUST, self.at(at), radius=4, motion="stamp")
        self.copy("处理决定", self.label(-1), (894, 558, 603, 140), 81, RUST, at, align="center", motion="stamp", weight=830)
        paper.animate_layers(c.layers[first:], (1196, 627), [Pose(self.at(at), rotation=-7)])
        first = len(c.layers)
        start = max(0, at-.58)
        c.shape("印柄", (1156, 385, 80, 164), TEAL, start, radius=35)
        c.shape("章头", (1074, 367, 244, 77), PINE, start, radius=37)
        c.shape("章座", (991, 509, 410, 66), RUST, start, radius=11)
        paper.animate_layers(c.layers[first:], (1196, 572),
                             [Pose(start, 229, -213, .83, 13, 0), Pose((start+at)/2, 18, -129, .96, 1),
                              Pose(self.at(at), 0, 80), Pose(self.at(at+.32), 24, -114, .90, 6),
                              Pose(self.at(at+.72), 199, -209, .77, 15, 0)])

    def search(self):
        c = self.canvas
        self.slots.append((self.people[0], (1040, 243, 663, 592), 1))
        at, stop = self.when({"inspect"})
        stop = max(span[1] for e, span in self.events if e["kind"] == "inspect")
        c.shape("目录夹", (166, 322, 923, 466), TEAL, radius=29, rotation=-3)
        c.shape("索引页", (205, 299, 890, 488), PAPER, radius=18)
        c.shape("索引签", (234, 288, 126, 34), CLAY, radius=7)
        verdict = next(((e, start) for e, (start, _) in self.events if start > at and (
            e["kind"] == "reject" and re.search(r"不符|没有找到|找不到|没查到|错误|查无|不匹配|不对|查不到|胡说|不一致|未通过", e["quote"])
            or e["kind"] == "acknowledge" and confirms(e["quote"]))), None)
        n = len(self.items)
        for i in range(n):
            y = 358+i*(374/n)
            t = self.cue(i, at if i == 0 else min(stop, at+(stop-at)*i/n))
            if i == n-1 and verdict:
                t = self.at(max(t, verdict[1]))
            c.shape("检索条目", (254, y+175/n-9, 19, 19), SAGE, shape="ellipse")
            self.copy("核查条目", self.label(i), (302, y, 648, 350/n), 49, INK, t, motion="reveal")
            c.shape("目录横线", (247, y+353/n, 748, 3), PALE)
        visits = [span for e, span in self.events if e["kind"] == "inspect"]
        span = min(stop-at, 2.9)
        first = len(c.layers)
        at = self.at(at)
        c.shape("查证手柄", (740, 514, 31, 134), RUST, at, radius=13, rotation=-41)
        c.shape("查证镜片", (582, 371, 184, 184), TEAL, at, shape="ring", stroke_width=15)
        c.shape("反光", (621, 401, 42, 10), "#b2d6c8", at, radius=5, rotation=-32)
        path = [Pose(at, 403, -53, .9), Pose(at+span*.38, 379, -4, 1.06),
                Pose(at+span*.68, 379, 56, 1.02), Pose(min(self.seconds, at+span), 472, 108, .64)]
        if 1 < len(visits) == n:
            path = []
            for i, (begin, end) in enumerate(visits):
                y = (i/(n-1)-.5)*151
                path.extend([Pose(begin, 402, y, .83),
                             Pose(begin+(end-begin)*.41, 342, y, 1.08),
                             Pose(begin+(end-begin)*.79, 395, y+13, .89)])
        paper.animate_layers(c.layers[first:], (674, 463), path)
        self.grip = [(key.time, 674+key.dx+104*key.scale, 463+key.dy+138*key.scale) for key in path]
        if verdict:
            event, t = verdict
            if event["kind"] == "reject":
                for angle in (-45, 45):
                    c.shape("不符标记", (987, 643, 14, 86), RUST, self.at(t), rotation=angle, radius=7, motion="stamp")
            else:
                c.shape("动作反馈", (949, 636, 91, 81), TEAL, self.at(t), shape="check", motion="trace", stroke_width=12)

    def exchange(self):
        hand, (start, stop) = next((e, span) for e, span in self.events if e["kind"] == "handoff" and e["target"])
        c = self.canvas
        for person in self.people:
            sender = person["role"] == hand["actor"]
            self.slots.append((person, (305 if sender else 984, 258, 630, 563), -1 if sender else 1))
        start = self.at(start)
        travel = min(self.seconds-start, max(.66, min(stop-start, 1.24)))
        first = len(c.layers)
        c.shape("交接物件", (512, 492, 301, 162), "#ead1a8", start, radius=17)
        label = visual_outline.short_label(hand["object"], self.row["spoken"], self.row.get("keywords", []))
        if label and len(label) <= 10:
            c.shape("文件封口", (512, 492, 301, 65), "#f6dfba", start, shape="triangle", rotation=180)
            self.copy("交接对象", label, (531, 553, 263, 85), 39, INK, start, align="center")
        else:
            # A handoff followed by checking can have an implicit deliverable.
            # Represent it without inventing a title or a successful outcome.
            c.shape("交付页", (524, 501, 277, 143), PAPER, start, radius=9)
            for i, w in enumerate((149, 212, 191)):
                c.shape("待核内容", (549, 535+32*i, w, 10), TEAL, start, radius=4)
        # Both hands meet opposite edges on the same frame. A subsequent
        # inspection tilts the sheet, with the receiving wrist still attached.
        path = [Pose(start, 115, 18, .76, -7), Pose(start+travel*.28, 196, -7, .88, -3),
                Pose(start+travel*.54, 298, -31, .99), Pose(start+travel*.8, 383, -24, .91, 4),
                Pose(min(self.seconds, start+travel), 432, 4, .82)]
        for e, (at, end) in self.events:
            if e["kind"] == "inspect" and e["actor"] == hand["target"] and at >= start:
                at = max(at, path[-1].time)
                if end-at > .32:
                    path.extend([Pose(at+(end-at)*.44, 422, -52, .95, 8), Pose(end, 430, -21, .88, 3)])
        paper.animate_layers(c.layers[first:], (662, 573), path)

        def edge(pose, side):
            reach = side*136*pose.scale
            angle = radians(pose.rotation)
            return pose.time, 662+pose.dx+reach*cos(angle), 573+pose.dy+reach*sin(angle)
        self.grasps = {hand["actor"]: [edge(p, -1) for p in path[:3]],
                       hand["target"]: [(start, 1197, 657), *[edge(p, 1) for p in path[2:]]]}
        for i, item in enumerate(self.items):
            if item["label"] == hand["object"]:
                continue
            # The gesture communicates the handover. Don't caption it a
            # second time with an unedited fragment of the same utterance.
            if (not hand["object"] and hand["quote"].endswith(item["label"])
                    and item["label"] != self.row["title"]
                    and item["label"] not in self.row.get("keywords", [])
                    and not visual_outline.NEG.search(item["label"])
                    and not visual_outline.NUMBER.search(item["label"])):
                continue
            t = self.cue(i, self.events[min(i, len(self.events)-1)][1][0])
            self.copy("交接步骤", item["label"], (700, 305+i*82, 520, 73), 41, INK, t, align="center", motion="rise")
        for e, (t, _) in self.events:
            evidence = next((cue["text"] for cue in self.row.get("cues", [])
                             if cue["start"] <= self.row["start"]+t < cue["end"]), e["quote"])
            if e["kind"] == "acknowledge" and t > start and confirms(evidence):
                c.shape("动作反馈", (1337, 468, 73, 73), TEAL, self.at(t), shape="check", motion="trace", stroke_width=13)

    def metaphor_time(self, default):
        value = visual_outline.metaphor(self.row.get("metaphor"), self.row["spoken"])
        if value:
            quote = value["quote"]
            hit = motion_sync.find_quoted_anchor(self.row.get("cues", []), quote, quote,
                                                 self.row["start"], self.row["end"])
            if hit:
                return self.at(hit[0] - self.row["start"])
        return default

    def chain(self):
        """A new unit locks onto the previous one. No invented odds or sample words."""
        c = self.canvas
        if self.people:
            self.slots.append((self.people[0], (80, 280, 480, 512), -1))
        left = 645 if self.people else 232
        count = len(self.items)
        pitch = min(496, (1720-left)/count)
        left += (1720-left-count*pitch)/2
        moment = self.metaphor_time(self.seconds*.46)
        centers = [left+pitch*(i+.5) for i in range(count)]
        for i, center in enumerate(centers):
            x, w = center-pitch*.426, pitch*.852
            t = self.cue(i, moment if i+1 == count else i*self.seconds/(count+1))
            if i:
                c.link("接续轨道", (centers[i-1]+w/2, 544), (x, 544), TEAL, max(0, t-.35), speed=.35, width=9)
            c.shape("待填词槽", (x, 467, w, 156), SAGE, min(t, i*.22), radius=23, motion="center-wipe")
            piece = len(c.layers)
            color = PINE if i+1 == count else PAPER
            c.shape("接续字块", (x, 448, w, 156), color, t, radius=23)
            self.copy("接续词", self.label(i), (x+10, 448, w-20, 156), 52,
                      PAPER if color == PINE else INK, t, align="center", weight=780)
            if t < self.seconds-.38:
                paper.animate_layers(c.layers[piece:], (center, 526), [
                    Pose(t, 19, -109, .84, -5, 0), Pose(t+.26, 0, 9, 1.03, 1), Pose(t+.36)])
        for i in range(3):
            x = centers[-1]+(i-1)*pitch*.26
            y = 317-abs(i-1)*32
            at = max(0, moment-.83+i*.09)
            c.shape("候选轨迹", (x-14, y-14, 28, 28), ORANGE if i==1 else TEAL,
                    at, shape="ellipse", motion="pop")
            end = min(self.seconds-.03, max(at+.22, moment+.21))
            if end>at+.1:
                paper.animate_layers(c.layers[-1:], (x,y), [
                    Pose(at), Pose(end, centers[-1]-x, 445-y if i==1 else -41, 1 if i==1 else .5, 0, 0)])

    def drift(self):
        """Reveal the gap between a reference path and a progressively diverging trajectory."""
        if self.people:
            self.slots.append((self.people[0], (61, 278, 470, 507), -1))
        c = self.canvas
        x = 649 if self.people else 260
        dx = (1660-x)/6
        for i in range(15):
            x0 = x+i*dx*.4
            c.shape("参照虚线", (x0, 448, dx*.23, 5), "#69998b", i*.018, radius=2, motion="reveal")
        at = self.metaphor_time(self.seconds*.42)
        turn = min(max(at, self.seconds*.16), self.seconds*.83)
        poses = [Pose(0)]
        prev = (x,450)
        for i in range(1,7):
            begin = poses[-1].time
            end = turn*i/2 if i<=2 else turn+(self.seconds*.94-turn)*(i-2)/4
            dest = (x+dx*i, 450+max(0,i-2)**2*14)
            c.link("偏移轨迹", prev, dest, PALE if i<=2 else ORANGE, begin,
                   speed=max(.05, end-begin), width=9)
            c.shape("推演落点", (dest[0]-12, dest[1]-12, 24, 24), PAPER, end,
                    shape="ellipse", motion="pop")
            poses.append(Pose(end, dest[0]-x, dest[1]-450, 1+.07*i))
            prev = dest
        c.shape("移动焦点", (x-22, 428, 44, 44), ORANGE, shape="ring", stroke_width=7)
        paper.animate_layers(c.layers[-1:], (x,450), poses)
        gap = (1760-x+84)/len(self.items)
        for i in range(len(self.items)):
            self.copy("轨迹关键词", self.label(i), (x-84+i*gap, 286, gap-15, 110), 50,
                      PAPER, self.cue(i, turn if i else 0), align="center", weight=730, motion="reveal")

    def amplify(self):
        """A small change propagates into progressively larger reactions."""
        c = self.canvas
        if self.people:
            self.slots.append((self.people[0], (40, 250, 494, 540), -1))
        left = 660 if self.people else 305
        pace = (self.seconds-.12)/6
        for i in range(6):
            x = left+(1540-left)*i/5
            radius = 21+3.6*i*i
            t = i*pace
            if i:
                c.link("传导", (x-(1540-left)/5, 523), (x,523), TEAL, t-pace*.85,
                       speed=max(.05,pace*.85), width=7)
            c.shape("影响范围", (x-radius,523-radius,2*radius,2*radius), PEACH if i>2 else SAGE,
                    t, shape="ellipse", motion="pop")
            c.shape("传导焦点", (x-radius*.6,523-radius*.6,radius*1.2,radius*1.2), RUST if i>2 else TEAL,
                    t, shape="ring", stroke_width=7, motion="trace", motion_duration=max(.05,pace*.84))
        gap = (1840-left)/len(self.items)
        for i in range(len(self.items)):
            self.copy("变化关键词", self.label(i), (left-100+i*gap,690,gap-16,110), 52, self.ink,
                      self.cue(i,self.seconds*i/len(self.items)), align="center", motion="rise", weight=720)

    def ponder(self):
        self.slots.append((self.people[0], (170, 260, 620, 566), -1))
        at = self.when({"think"})[0]
        c = self.canvas
        if self.people[0]["look"]["form"] == "human":
            # Move the hand to the chin at the moment of doubt, then release.
            doubt = re.search(r"迷糊|困惑|不会|不懂|迟疑|犹豫|犯错|发愣", self.row["spoken"])
            if doubt:
                cue = motion_sync.find_quoted_anchor(self.row.get("cues", []), doubt[0], doubt[0],
                                                      self.row["start"], self.row["end"])
                begin = max(at, cue[0]-self.row["start"]-.24) if cue else at
                span = min(1.7, self.seconds-begin)
                if span > .4:
                    self.grip = [(begin+fraction*span, x, y) for fraction, x, y in
                                 ((0, 587, 650), (.22, 580, 530), (.39, 520, 492),
                                  (.72, 513, 483), (.87, 562, 511), (1, 585, 657))]
        for i in range(3):
            d = 24+14*i
            c.shape("思考气泡", (664+i*59, 425-i*42, d, d), TEAL, self.at(at+i*.10),
                    shape="ellipse", motion="pop")
        c.shape("想法", (856, 288, 790, 497), PAPER, self.at(at+.22), radius=117, motion="pop")
        count = len(self.items)
        for i in range(count):
            box = (935, 336+i*389/count, 633, 389/count)
            self.copy("思考关键词", self.label(i), box, 55, INK,
                      self.at(max(at+.24, self.cue(i, at+i*(self.seconds-at)/count))),
                      weight=760, align="center", motion="rise")

    def path(self):
        c = self.canvas
        if self.people:
            self.slots.append((self.people[0], (63, 281, 478, 493), -1))
        x = 645 if self.people else 270
        n = len(self.items)
        times = [self.cue(i, self.anchor+(self.seconds-self.anchor)*i/n) for i in range(n)]
        turn = self.when({"choose"}, times[1])[0]
        times[1] = max(times[1], self.at(turn))
        times = [max(times[:i+1]) for i in range(n)]
        # The unchosen branch is deliberately unlabeled. Never invent a
        # counterfactual option, confidence percentage or correct answer.
        dx = (1640-x)/(n-1)
        points = [(x, 509)]+[(x+dx*i, 621 if i%2 else 549) for i in range(1, n)]
        c.link("未选分支", points[0], (x+dx, 353), "#689185", times[0], width=7)
        c.shape("待选节点", (x+dx-21, 332, 42, 42), "#689185", times[0], shape="ring", stroke_width=6)
        path = [Pose(times[0])]
        for i, (px, py) in enumerate(points):
            t = times[i]
            if i:
                span = min(.73, max(.06, (t-times[i-1])*.64))
                start = max(times[i-1], t-span)
                c.link("推演路线", points[i-1], points[i], ORANGE, self.at(start), speed=span, width=10)
                path.extend((Pose(start, points[i-1][0]-x, points[i-1][1]-509),
                             Pose(t, px-x, py-509, 1.23)))
            c.shape("推演节点", (px-34, py-34, 68, 68), PAPER, t, shape="ring", stroke_width=6, motion="pop")
            w = min(490, dx+42)
            self.copy("沿途变化", self.label(i), (px-w/2, py+57 if i%2 or i==0 else py-157, w, 98), 41, PAPER,
                      t, align="center", motion="rise")
        c.shape("选择光点", (x-18, 491, 36, 36), ORANGE, times[0], shape="ellipse")
        paper.animate_layers(c.layers[-1:], (x, 509), path)


def confirms(quote):
    return (re.search(r"收到|无误|已确认|成功|通过|一致", quote)
            and not re.search(r"不(?!错)|未|否|没有|没能|待|尚|能否|是否|如果|一旦|吗|？|\?", quote))


def stage(row, spec, clock, seconds, anchor):
    if seconds < .55 or not row.get("title"):
        return None
    kind = blocking(row, spec)
    if not kind or len(spec["items"]) > (4 if kind != "writing" else 5):
        return None
    if not spec["items"] and len(row.get("screen") or row["title"]) > 25:
        return None
    if any(len(item["label"]) > (15 if kind in ("path", "exchange") else 25) for item in spec["items"]):
        return None
    return Stage(row, spec, clock, seconds, anchor, kind).build()
