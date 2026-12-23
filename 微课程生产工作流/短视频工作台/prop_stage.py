"""Multi-part props, animated on narration events. All pieces remain editable."""
import re

import desk_explainer as paper
import paper_story
from desk_explainer import Pose, animate_layers
import scene_schema
import model
import character_runtime
import visual_outline

STAGES = {"counter", "drink", "missing", "accumulate", "evidence", "definition", "checklist"}


class Props(paper_story.Stage):
    def mark(self, pattern, default=None):
        match = re.search(pattern, self.row["spoken"], re.I)
        if not match:
            return default
        return self.at(scene_schema.locate(self.row, match[0])[0])

    def title(self):
        self.copy("镜头主标题", self.row["title"], (125, 88, 1670, 104), 72, self.ink, 0,
                  weight=800, motion="rise")
        self.group("主题", "paper-title")

    def counter(self):
        c = self.canvas
        request = next(e for e, _ in self.events if e["kind"] == "request")
        at = self.when({"request"})[0]
        reply = self.when({"react", "acknowledge"}, self.mark("怎么做|什么|问你", self.seconds))[0]
        entrance = self.when({"arrive"}, 0)[0]
        c.shape("店面", (162, 208, 1596, 642), self.wall, radius=58)
        c.shape("入口", (250, 289, 408, 535), self.glass, radius=27)
        c.shape("门框", (434, 289, 11, 535), self.wall)
        c.shape("门把手", (472, 523, 15, 76), self.trim, radius=7)
        if any(e["kind"] == "arrive" for e, _ in self.events):
            animate_layers(c.layers[-2:], (434, 523), [Pose(entrance),
                Pose(self.at(entrance+.48), -112, 0, easing="out"), Pose(self.at(entrance+1.32))])
        c.shape("招牌底", (150, 204, 1620, 88), self.trim, radius=28)
        for x in (214, 423, 1322, 1531):
            c.shape("雨棚拼色", (x, 204, 120, 88), "#f6d7a1", radius=16)
        self.copy("店名", self.row["interaction"]["place"], (652, 208, 616, 80), 46, "#fff9eb", 0,
                  align="center", weight=780)
        self.group("店面与入口", "service-entrance")
        for actor in self.people:
            customer = actor["role"] == request["actor"]
            self.slots.append((actor, (262, 316, 529, 515) if customer else (1144, 300, 475, 465),
                               -1 if customer else 1))
        c.shape("柜台", (1056, 616, 582, 211), "#c99a69", radius=27)
        c.shape("台面", (1022, 596, 652, 34), "#895e45", radius=16)
        c.shape("柜台内板", (1092, 655, 510, 138), "#efd1a0", radius=18)
        c.shape("发言", (698, 343, 506, 135), "#fffdf4", at, radius=38, motion="pop")
        c.shape("话尾", (685, 416, 60, 45), "#fffdf4", at, shape="triangle", rotation=260, motion="fade")
        request_word = visual_outline.short_label(request["quote"], self.row["spoken"], self.row.get("keywords", []))
        self.copy("请求原话", request_word or self.label(0), (715, 348, 472, 124), 47, "#283c34", at,
                  align="center", weight=780, motion="reveal")
        if reply < self.seconds-.1:
            c.shape("疑问气泡", (1507, 333, 112, 113), "#fff8e7", reply, shape="ellipse", motion="pop")
            self.copy("疑问", "?", (1509, 329, 108, 116), 78, "#b45834", reply, motion="stamp", align="center")
        question = re.search(r"[^，。：“？” ]{0,3}(?:什么|多少)[^？！” ]{1,6}", self.row["spoken"])
        if question and "怎么做" not in question[0]:
            self.copy("追问", question[0]+"？", (1108, 679, 478, 85), 50, "#503c30",
                      self.mark(re.escape(question[0]), at), align="center", motion="reveal", weight=750)

    def drink(self):
        # The instruction and the physical result run on the same cue.
        c = self.canvas
        self.title()
        prior = self.state.get("cup", {})
        current = dict(prior)
        events = list(re.finditer(r"茶底|加不加糖|冰的还是热的|去冰|少冰|加冰|[一二三四五六七八九]分[甜糖]|半糖|无糖|全糖|加波霸|加珍珠|加椰果|乌龙奶茶|奶茶|拿铁|咖啡|果茶", self.row["spoken"]))
        marks = {m[0]: self.mark(re.escape(m[0]), 0) for m in events}
        if not marks and not prior:
            return
        c.shape("托盘影子", (957, 777, 680, 70), self.trim, shape="ellipse", opacity=.18)
        c.shape("杯壁", (1090, 340, 400, 451), "#93b5b0", radius=66)
        c.shape("空杯", (1104, 354, 372, 421), "#e9f5ef", radius=51)
        self.group("容器", "vessel")
        for idx, (key, label) in enumerate((("ice", "温度"), ("sugar", "甜度"), ("extra", "配料"), ("base", "茶底"))):
            y = 272+idx*129
            self.copy("要求名称", label, (198, y, 194, 80), 46, self.ink, 0, weight=650)
            c.shape("待填项", (408, y-3, 393, 91), self.wall, radius=20)
            rule = {"ice": r"去冰|少冰|加冰", "sugar": r"分[甜糖]|半糖|无糖|全糖",
                    "extra": r"加波霸|加珍珠|加椰果", "base": r"茶$|咖啡|拿铁"}[key]
            term = next((name for name in marks if re.search(rule, name)), None)
            value, t = (term, marks[term]) if term else (prior.get(key), 0)
            question = {"sugar": "加不加糖", "ice": "冰的还是热的", "base": "茶底"}.get(key)
            if question in marks and (not value or marks[question]+.2 < t):
                self.copy("待确认", question+"？", (422, y, 366, 80), 40, self.ink, marks[question],
                          align="center", motion="pop", end=t if value else self.seconds)
            if not value:
                continue
            current[key] = value
            self.copy("已选条件", value, (420, y, 366, 78), 46, self.ink, t, weight=780,
                      align="center", motion="stamp" if term else "none", motion_duration=.18)
            if key == "sugar":
                n = {"全糖": 10, "半糖": 5, "无糖": 0}.get(value, "〇一二三四五六七八九".find(value[0]))
                if n > 0:
                    c.shape("糖量刻度", (431, y+75, n*34, 9), "#dc9346", t, radius=4, motion="reveal")
        self.state["cup"] = current
        self.group("订单", "requirements")
        if prior.get("ice") != "去冰" or current.get("ice") != "去冰":
            show = self.mark("冰的还是热的|加冰|少冰", 0)
            remove = marks.get("去冰")
            for i in range(3):
                t = self.at(show+i*.035)
                if remove is not None and remove <= t+.03:
                    continue
                c.shape("冰块", (1156+97*i, 633-40*(i%2), 81, 82), "#8dcce2", t,
                        radius=13, rotation=i*17-13, opacity=.89, motion="iris")
                if remove is not None:
                    # Short final syllables still begin the change before the cut.
                    animate_layers(c.layers[-1:], (1196+i*97, 666),
                                   [Pose(remove), Pose(self.at(remove+.34), -42+i*47, -137, .22, 26, 0)])
        if "base" in current:
            t = marks.get(current["base"], 0)
            c.shape("注入饮品", (1106, 410, 368, 362), "#da9c60", t, radius=49, motion="reveal",
                    motion_direction="up", motion_duration=max(.08, min(.96, self.seconds-t)))
            c.shape("茶面", (1106, 394, 368, 53), "#efc68f", t, shape="ellipse")
            animate_layers(c.layers[-1:], (1290, 421), [Pose(t, 0, 317), Pose(self.at(t+.94))])
        if "extra" in current:
            start = marks.get(current["extra"], 0)
            for i in range(11):
                x = 1140 + ((i*3) % 7)*43 + (i//7)*18
                y = 716 - (i//7)*39
                at = self.at(start+i*.052)
                c.shape("配料颗粒", (x, y, 36, 36), "#533b36", at, shape="ellipse")
                animate_layers(c.layers[-1:], (x+18, y+18), [
                    Pose(at, (1290-x)*.55, 260-y, easing="in"), Pose(self.at(at+.49)),
                    Pose(self.at(at+.60), 0, -24, easing="out"), Pose(self.at(at+.72))])
        c.shape("杯口", (1060, 322, 461, 46), "#91b8ae", radius=20)
        done = self.mark(r"做出来|做好|完成|递给|交给|交付|接过|拿到")
        if prior.get("sealed"):
            done = 0
        if done is not None and "base" in current:
            current["sealed"] = True
            c.shape("杯盖", (1056, 297, 471, 62), self.trim, done, motion="pop", radius=23)
            c.shape("吸管", (1364, 196, 24, 120), "#ce6843", done, rotation=12, motion="reveal")
        self.group("随口播制作", "drink-assembly")
        # Independently animated parts of the vessel keep their identities even
        # when ingredients are added or removed between two spoken windows.
        names = ("托盘影子", "杯壁", "空杯", "冰块", "注入饮品", "茶面", "配料颗粒", "杯口", "杯盖", "吸管", "糖量刻度")
        counts = dict.fromkeys(names, 0)
        for layer in c.layers:
            name = layer["name"]
            if name in counts:
                layer["continuity_key"] = f"prop-{names.index(name)}-{counts[name]}"
                counts[name] += 1
                if name == "冰块" and "去冰" in marks:
                    layer["transfer"] = True
        if not self.people:
            return
        # Keep the same people on the same sides of the work surface across cuts.
        # Each rig is built separately; only the props share this coordinate space.
        for item in c.layers:
            if item["group"] == self.groups[0]["id"]:
                continue
            for pos in (item, *item.get("keys", [])):
                pos["x"] = 324 + pos["x"]*.695
                pos["y"] = 165 + pos["y"]*.695
            for key in ("w", "h", "size", "radius"):
                if key in item:
                    item[key] *= .695
        for person in self.people[:2]:
            customer = next((e["actor"] if e["kind"] == "request" else e["target"]
                             for e, _ in self.events if e["kind"] in ("request", "acknowledge", "handoff")), "")
            left = person["role"] == (customer or self.people[0]["role"])
            self.slots.append((person, (4 if left else 1295, 240, 485 if left else 565, 600), -1 if left else 1))

    def deliver(self, parts):
        """Move the assembled vessel as a unit; attach each wrist only during its grip."""
        event = next(((e, span) for e, span in self.events if e["kind"] == "handoff" and e.get("target")), None)
        if not event or len(parts) != 2 or not self.state.get("cup", {}).get("base"):
            return False
        hand, (at, until) = event
        people = {slot[0]["role"]: group for slot, (_, group) in zip(self.slots, parts)}
        sender, receiver = people.get(hand["actor"]), people.get(hand["target"])
        if not sender or not receiver or until-at < .2:
            return False
        layers = self.canvas.layers
        body = next(layer for layer in layers if layer["name"] == "杯壁")
        x, y = character_runtime.center(body)
        reach = receiver["rig"]["bounds"]
        target = reach[0]+reach[2]+body["w"]*.4
        end = min(at+1.18, until)
        mid = (at+end)/2
        dx = target-x
        trip = [Pose(at), Pose(mid, dx*.5, -body["h"]*.15, .78), Pose(end, dx, 0, .72)]
        for layer in layers:
            if not layer.get("continuity_key", "").startswith("prop-") or layer["name"] in ("糖量刻度", "托盘影子"):
                continue
            before = [key for key in layer.get("keys", []) if key["t"] < at]
            animate_layers([layer], (x, y), trip, group=layer["group"])
            layer["keys"] = before + [key for key in layer["keys"] if key["t"] >= layer["start"]]
            layer["transfer"] = True
            layer["transfer_at"] = at
        for group, side, path in ((sender, 1, trip[:2]), (receiver, -1, trip[1:])):
            character_runtime.contact(layers, group, [(p.time, x+p.dx+side*body["w"]*.46*p.scale, y+p.dy) for p in path])
        self.state["cup"]["owner"] = hand["target"]
        return True

    def checklist(self):
        """Fill one live brief across successive cuts in the order of speech."""
        c = self.canvas
        spoken = self.row["spoken"]
        terms = sorted(dict.fromkeys(k for k in self.row["keywords"] if k in spoken and len(k) <= 10),
                       key=spoken.index)
        # Distinguish the actual requested fields from the analogy and its topic.
        compare = re.search(r"(?:就像|比如|例如|好比)(.+?)(?:一样|时|，| )", spoken)
        previous = self.state.get("fields", [[], []])
        columns = [list(column) for column in previous]
        for k in terms:
            pos = spoken.index(k)
            if (k in {"一次性", "一起", "全部", "同时", "另外", "还有", "以及"} or
                    re.search(r"不需要|不用|无需|不要|不必", spoken[max(0, pos-9):pos]) or
                    re.match(r"(的时候|时|之前|之后)", spoken[pos+len(k):]) or
                    compare and compare.start() <= pos < compare.end()):
                continue
            side = int(bool(columns[1] or compare and pos >= compare.end() or len(columns[0]) >= 4))
            if not any(k in col for col in columns) and len(columns[side]) < 4:
                columns[side].append(k)
        fields = [(j, i, word) for j,col in enumerate(columns) for i,word in enumerate(col)]
        if not fields:
            self.accumulate()
            return
        self.title()
        self.state["fields"] = columns
        c.shape("任务夹背页", (364, 274, 1220, 542), self.trim, radius=39, rotation=2)
        c.shape("任务夹", (346, 251, 1220, 547), self.wall, radius=33)
        c.shape("装订夹", (752, 219, 408, 64), self.trim, radius=19)
        for i, (column, line, term) in enumerate(fields):
            x = 430 + column*549
            y = 331 + 105*line
            seen = term in previous[column]
            t = 0 if seen else self.mark(re.escape(term), 0)
            c.shape("待办框", (x, y+16, 60, 60), self.glass, radius=16)
            c.shape("勾选", (x+5, y+11, 64, 59), "#206151" if self.ink == paper.INK else "#b4f4d5",
                    t, shape="check", motion="none" if seen else "trace", stroke_width=10)
            self.copy("要点", term, (x+92, y, 420, 90), 53, self.ink, t, weight=720,
                      motion="none" if seen else "reveal")
            c.shape("进度", (426+i*1060/len(fields), 770, 1060/len(fields)-6, 8), self.trim, t,
                    radius=4, motion="none" if seen else "reveal")

    def definition(self):
        self.title()
        c = self.canvas
        spoken = self.row["spoken"]
        terms = sorted(dict.fromkeys(k for k in self.row["keywords"] if k in spoken and len(k) <= 10),
                       key=spoken.index)
        word = next((k for k in terms if re.search(r"(?:所谓|就是|指的是)\s*"+re.escape(k), spoken)),
                    next((k for k in terms if k in self.row["title"]), terms[0]))
        at = self.mark(re.escape(word), 0)
        definitions = [k for k in terms if k != word and spoken.index(k) > spoken.index(word)]
        meaning = " · ".join((definitions or [k for k in terms if k != word])[:2])
        if not meaning:
            return
        left = self.mark(re.escape(terms[0]), 0)
        t = self.mark(re.escape(meaning), max(at, self.seconds*.48))
        c.shape("概念外圈", (193, 302, 447, 447), self.trim, left, shape="ring", stroke_width=15,
                motion="trace", motion_duration=.59)
        if terms[0] != word and left+.3 < at:
            self.copy("具体例子", terms[0], (216, 439, 399, 155), 71, self.ink, left,
                      align="center", end=at, motion="pop")
        self.copy("概念", word, (254, 439, 324, 155), 67, self.ink, at,
                  weight=800, motion="pop", align="center")
        c.link("连接解释", (648, 520), (834, 520), self.trim, max(0, t-.22), speed=.25)
        c.shape("释义气泡", (841, 356, 895, 298), self.wall, t, radius=56, motion="center-wipe")
        c.shape("气泡尾", (900, 609, 109, 98), self.wall, t, shape="triangle", rotation=198, motion="fade")
        self.copy("释义", meaning, (888, 422, 801, 167), 68, self.ink, t, weight=720, align="center", motion="reveal")

    def missing(self):
        self.title()
        c = self.canvas
        quote = re.search(r"[“「]([^”」]{2,16})(?:[”」]|$)", self.row["spoken"])
        items = self.items
        n = len(items)
        w = 1510/(n+1)
        for i, obj in enumerate(items):
            t = self.mark(re.escape(quote[1]), 0) if quote else self.cue(i, i*self.seconds/(n+1))
            x = 196+w*i
            c.shape("已知条件", (x, 386, w-26, 205), self.trim, t, radius=25, motion="slide")
            self.copy("已知项", obj["label"], (x+16, 416, w-58, 142), 50, "#fffdf3", t, align="center", motion="fade")
        at = self.at(t+.25) if quote else self.mark(r"缺|未填|不明确|不清|模糊|不足|还差", self.seconds*.52)
        x = 196+n*w
        c.shape("缺少的信息", (x, 386, w-26, 205), self.wall, at, radius=22, motion="center-wipe")
        self.copy("缺口", "?", (x, 410, w-26, 145), 105, self.ink, at, align="center", motion="pop")
        for i in range(3):
            c.shape("等待", (x+w/2-66+i*50, 639, 20, 20), self.ink, self.at(at+i*.16), shape="ellipse", motion="pop")

    def accumulate(self):
        self.title()
        c = self.canvas
        height = min(124, 541/len(self.items))
        for i, item in enumerate(self.items):
            t = self.cue(i, self.seconds*i/len(self.items))
            y = 802-(i+1)*height
            c.shape("增加一层", (410, y, 1100, height-8), self.wall if i%2 else self.trim, t, radius=21)
            animate_layers(c.layers[-1:], (960, y), [Pose(t, 0, -99, opacity=0),
                           Pose(self.at(t+.24), 0, 8), Pose(self.at(t+.35))])
            self.copy("累积内容", item["label"], (436, y, 1048, height-8), 49,
                      self.ink if i%2 else "#fffdf3", t, align="center", motion="reveal")

    def evidence(self):
        self.title()
        c = self.canvas
        at = self.mark("核查|查证|核实|比对|检索|查无|一查", self.anchor)
        c.shape("来源文档", (463, 232, 995, 568), self.wall, radius=33, motion="rise")
        for i in range(5):
            c.shape("证据行", (558, 405+67*i, 585 if i%2 else 782, 18), self.trim, shape="pill", opacity=.26)
        self.copy("待查条目", self.label(0), (543, 268, 842, 108), 52, self.ink, self.cue(0, 0), motion="reveal")
        lens = paper.magnifier(c, 600, 338, 190, at)
        for item in lens:
            item["start"] = at
        animate_layers(lens, (695, 433), [Pose(at), Pose(self.at(at+.73), 406, 44),
                        Pose(self.at(at+1.39), 181, 160), Pose(self.at(at+1.93), 343, 152)])
        if len(self.items)>1:
            self.copy("核查信息", self.label(1), (469, 806, 988, 80), 46, self.ink,
                      self.cue(1, self.seconds*.72), align="center", motion="stamp")


def build(row, spec, clock, seconds, anchor, kind, state, tabletop):
    s = Props(row, spec, clock, seconds, anchor, kind)
    s.state = state
    s.wall, s.glass, s.trim = "#e9dcc3", "#d0e2d9", "#41685d"
    if not tabletop:
        s.background, s.ink = "#11261f", "#eef7e9"
        s.wall, s.glass, s.trim = "#2b493f", "#436858", "#3b7863"
    getattr(s, kind)()
    if not s.canvas.layers:
        return None
    s.group("叙事道具", "prop-"+kind)
    layers, groups = s.canvas.layers, s.groups
    if s.slots:
        parts = [s.actor(*slot, False) for slot in s.slots]
        if len(layers)+sum(len(rig) for rig, _ in parts) > model.MAX_LAYERS:
            parts = [s.actor(*slot, i == 0) for i, slot in enumerate(s.slots)]
        split = next((i for i, item in enumerate(layers) if item["name"] == "柜台"), len(layers))
        layers[split:split] = [item for rig, _ in parts for item in rig]
        groups.extend(group for _, group in parts)
        delivered = kind == "drink" and s.deliver(parts)
        for (person, _, facing), (_, group) in zip(s.slots, parts):
            if kind == "drink" and facing > 0 and not delivered:
                at = s.mark("做出来|做好|完成|递给|接过|拿到")
                if at is not None:
                    # Wrist grips the right edge of the cup while the lid closes.
                    character_runtime.contact(layers, group, [(s.at(at+.23), 1362, 520),
                                                              (s.at(at+.78), 1362, 500)])
            elif kind == "counter" and facing < 0:
                at = s.when({"request"})[0]
                character_runtime.contact(layers, group, [(s.at(at+.29), 675, 491), (s.at(at+.79), 680, 485)])
    if len(layers) > model.MAX_LAYERS:
        return None
    return {"bg": s.background, "layers": layers, "groups": groups,
            "caption_style": {"color": s.ink, "top": 922, "size": 50, "weight": 600}}
