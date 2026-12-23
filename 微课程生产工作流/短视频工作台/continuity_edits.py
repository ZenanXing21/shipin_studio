"""Scoped continuity commands on a private copy of the live timeline."""
from copy import deepcopy
import re

import character_motion
import character_runtime
import edits
import mg_components
import mg_edit
import mg_specs
import mg_styles
import model as m
import motion_layout
import scene_continuity as continuity


SPAN = re.compile(r"第\s*(\d+)\s*镜?\s*(?:到|至|[-–—~～])\s*第?\s*(\d+)\s*镜")
THROUGH = re.compile(r"(?:保留|延续|一直|保持|沿用|继续).{0,10}?(?:到|至)\s*第\s*(\d+)\s*镜")
GROUP = re.compile(r"(?:这一?|当前|整个|本)(?:组(?:镜头|分镜)?|个?连续场景|个场景|几镜)")
FOLLOW = re.compile(r"(?:接着|接上|承接|延续|沿用|保持|衔接|继续用)(?:上|前)一镜|(?:上|前)一镜.{0,6}继续")
FLOW = re.compile(r"流程图?.{0,16}(?:继续|接着|展开|延续|连起来|连成|同一张|不要重画)|(?:同一张|连续|一张图).{0,8}流程")
PERSON = re.compile(r"角色|人物|小人|这个人|演员")
KEEP = re.compile(r"保持|保留|沿用|不(?:要)?换|别换|同一个|固定|一直|不要消失")
SIDE = re.compile(r"(左|右)(?:边|侧)")
BREAK = re.compile(r"取消承接|断开(?:与上一镜的)?衔接|从这镜重新开始")
NO_FADE = re.compile(r"取消转场|不要转场|去掉转场|不要切画面|不切画面")


def scope_range(project, text, message):
    windows = list(m.shot_windows(project))
    if span := SPAN.search(text):
        first, last = (int(n)-1 for n in span.groups())
    else:
        frame, scope = message.get("frame") or {}, message.get("scope") or {}
        instant = frame.get("time", scope.get("start", 0))
        window = edits.timeline.picture_window_at(project, instant)
        if not window:
            raise ValueError("播放头在空白段，请选择镜头。")
        here = windows.index(window)
        first = last = here
        if through := THROUGH.search(text):
            last = int(through[1])-1
        elif FOLLOW.search(text) or BREAK.search(text):
            first -= 1
        elif group := windows[here][0].get("scene_group"):
            while first and windows[first-1][0].get("scene_group") == group:
                first -= 1
            while last+1 < len(windows) and windows[last+1][0].get("scene_group") == group:
                last += 1
        elif "end" in scope:
            matches = [i for i, (_, start, end) in enumerate(windows) if start < scope["end"] and end > scope["start"]]
            if matches:
                first, last = matches[0], matches[-1]
    if not 0 <= first < last < len(windows):
        raise ValueError("这里没有可承接的相邻镜头，请指定范围，例如「第 2 镜到第 4 镜」。")
    chosen = windows[first:last+1]
    if any(s.get("locked") for s, _, _ in chosen):
        raise ValueError("所选范围包含锁定镜头，已保留原画面。")
    return first, last, chosen


def check_layers(shot, layers):
    parents = {g["id"]: g for g in shot["groups"]}
    for layer in layers:
        group = parents.get(layer.get("group"))
        while group and not group.get("locked"):
            group = parents.get(group.get("parent"))
        if group or layer.get("locked") or layer.get("master_layer"):
            raise ValueError("所选内容含锁定图层或母版，已保留原画面。")


def selected_parts(shots, message):
    frame, scope = message.get("frame") or {}, message.get("scope") or {}
    tracks = scope.get("tracks") or [frame.get("track")]
    return [l for s in shots for l in s["layers"] if "layer:"+l["id"] in tracks
            or l.get("group") and "group:"+l["group"] in tracks]


def recolor(shots, text, color, selected):
    keys = {l.get("continuity_key") for l in selected} - {None}
    changed = False
    for s in shots:
        if "背景" in text or "底色" in text and not selected:
            s.setdefault("changes", []).append({"start": 0, "end": s["duration"], "fields": {"bg": color}})
            changed = True
            continue
        if "标题" in text:
            targets = [motion_layout.main_title(s["layers"])]
        elif re.search("连线|连接线|箭头", text):
            targets = [l for l in s["layers"] if l.get("continuity_key", "").startswith("edge-")]
        elif re.search("节点|步骤", text):
            targets = [l for l in s["layers"] if l.get("continuity_key", "").endswith("-panel")]
        else:
            targets = [l for l in s["layers"] if l.get("continuity_key") in keys]
        if not targets or not all(targets):
            # A node can first appear halfway into the selected range.
            continue
        check_layers(s, targets)
        for layer in targets:
            layer.setdefault("changes", []).append({"start": layer["start"], "end": layer["end"], "fields": {"color": color}})
            changed = True
    if not changed:
        raise ValueError("这段镜头中找不到对应图层，请选中连续对象或注明标题、节点、连线。")


def join_path(project, windows):
    if all(any(g.get("motion_component") == "continuous-path" for g in s["groups"]) for s, _, _ in windows):
        groups = {s.get("scene_group") for s, _, _ in windows}
        if len(groups) == 1 and None not in groups:
            return
    rows = []
    for s, start, end in windows:
        source, _ = mg_edit.previous_content(s, "")
        if not s.get("mg") or not continuity.chain(source) or s.get("ppt_page"):
            raise ValueError("请选择连续的可编辑流程镜头，保留原稿页与其他图解。")
        cues = [cue for cue in project["captions"] if cue["end"] > start and cue["start"] < end]
        rows.append({**source, "start": start, "end": end, "cues": cues,
                     "continuity": {"last": len(windows), "mode": "continue"}})
    continuity.plan_paths([(row, None) for row in rows])
    for row, (s, start, end) in zip(rows, windows):
        if "_path" not in row:
            raise ValueError("流程节点重复或结构有分支，请缩小范围。")
        master = s["mg"]
        style = mg_styles.STYLES.get(master["style"])
        groups = {g["id"] for g in s["groups"] if g.get("motion_component") in
                  {"steps", "step-cards", "process-rail", "cause", "continuous-path", "timeline", "paper-flow"}}
        replaced = [l for l in s["layers"] if l.get("group") in groups]
        check_layers(s, replaced)
        if (not style or not replaced or any(l.get("changes") or l["type"] == "image" or l["id"] not in master["layers"]
                                             for l in replaced)):
            raise ValueError("这段流程含自定义内容或没有可重排的风格组件，已保留原图层。")
        _, area = mg_styles.frame(style, "steps", row["title"], project["ratio"], end-start)
        theme = {**mg_styles.palette(style, "steps"), **{key: style[key] for key in ("font", "weight", "radius")}}
        retained = [l for l in s["layers"] if l not in replaced]
        layers, built = mg_components.draw("continuous-path", mg_specs.for_shot(row), row, area, theme, seconds=end-start,
                                          anchor=0, limit=m.MAX_LAYERS-len(retained), ratio=project["ratio"])
        if not layers:
            raise ValueError("当前镜头没有足够空间放下流程，请减少节点。")
        s["groups"] = [g for g in s["groups"] if g["id"] not in groups] + built
        s["layers"] = retained + layers
        master["layers"] = [l["id"] for l in retained if l["id"] in master["layers"]] + [l["id"] for l in layers]


def position_actor(shot, group, dx):
    rig = group["rig"]
    parts = [l for l in shot["layers"] if l.get("group") == group["id"]]
    check_layers(shot, parts)
    rig["bounds"][0] += dx
    rig["shoulder"][0] += dx
    for layer in parts:
        for p in (layer, *layer["keys"]):
            p["x"] += dx
    if rig["contacts"]:
        character_runtime.contact(parts, group, rig["contacts"])


def keep_actor(shots, text, selected, side):
    source = None
    for shot in shots:
        rigs = [g for g in shot["groups"] if g.get("rig")]
        matches = [g for g in rigs if any(l.get("group") == g["id"] for l in selected)
                   or g["rig"]["role"] in text or source and (source["rig_id"] == g["rig_id"]
                   or source["rig"]["role"] == g["rig"]["role"])]
        choices = matches or rigs
        if len(choices) != 1:
            raise ValueError("请选中一个可驱动人物，或指定每镜都有该角色的范围。")
        group = choices[0]
        source = source or group
        rig = group["rig"]
        parts = [l for l in shot["layers"] if l.get("group") == group["id"]]
        if not parts or any(l.get("hidden") for l in parts):
            raise ValueError("该角色缺少可见图层，请核对人物绑定。")
        check_layers(shot, parts)
        if rig["look"] != source["rig"]["look"] or rig["facing"] != source["rig"]["facing"]:
            if any(l.get("changes") for l in parts):
                raise ValueError("人物有局部修改，暂不替换其原画。")
            track = {"rig_id": source["rig_id"], "event_clock": [(c["start"],c["end"]) for c in rig["clips"]],
                     "performance": {**rig, "beats": [{**clip, "event": i} for i, clip in enumerate(rig["clips"], 1)]}}
            drawn, new = character_motion.draw(source["rig"]["role"], source["rig"]["look"], rig["bounds"], track, 0,
                                               shot["duration"], facing=source["rig"]["facing"], compact=rig["compact"])
            for layer in drawn:
                layer["group"] = group["id"]
            start = shot["layers"].index(parts[0])
            shot["layers"] = [layer for layer in shot["layers"] if layer not in parts]
            shot["layers"][start:start] = drawn
            if mg := shot.get("mg"):
                mg["layers"] = [key for key in mg["layers"] if key not in {l["id"] for l in parts}] + [l["id"] for l in drawn]
            group.update(rig={**new["rig"], "contacts": rig["contacts"]}, name=source["name"])
            rig = group["rig"]
        group["rig_id"] = source["rig_id"]
        x, _, width, _ = rig["bounds"]
        position_actor(shot, group, (1920-width if side[1] == "右" else 0)-x if side else 0)
    return source["rig_id"]


def hold_object(shots, selected):
    if not selected:
        raise ValueError("请在时间线选中需要保留的道具。")
    first = shots[0]
    if not all(l in first["layers"] for l in selected):
        raise ValueError("请从选中物件所在的镜头开始指定保留范围。")
    if any(l.get("continuity_key", "").startswith("prop-") for l in selected):
        selected = [l for l in first["layers"] if l.get("continuity_key", "").startswith("prop-")]
    check_layers(first, selected)
    if any(l not in continuity.visible_at_end(first) or l.get("rig_skin") or
           any(g.get("rig") and g["id"] == l.get("group") for g in first["groups"]) for l in selected):
        raise ValueError("请选择在镜尾可见的普通道具图层。")
    for layer in selected:
        layer.setdefault("continuity_key", m.uid())
    for shot in shots[1:]:
        group = {"id": m.uid(), "name": "承接道具"}
        for source in selected:
            if any(l.get("continuity_key") == source["continuity_key"] for l in shot["layers"]):
                continue
            layer = dict(deepcopy(source), id=m.uid(), group=group["id"], end=shot["duration"])
            if not continuity.bridge(layer, source, shot["duration"], freeze=True):
                raise ValueError("该道具无法安全承接，请先检查图层及修改记录。")
            shot["layers"].append(layer)
        if any(l.get("group") == group["id"] for l in shot["layers"]):
            shot["groups"].append(group)


def propose(project, message, index):
    """Only explicit cross-shot commands enter this path. Ordinary single-shot edits stay local."""
    text = edits.CHAT_QUOTE.sub("", message["text"])
    if re.search(r"怎么|如何|为什么|吗[？?。]?$|[?？]|先别操作|暂不修改", text):
        return None
    if not (SPAN.search(text) or THROUGH.search(text) or GROUP.search(text) or FOLLOW.search(text) or BREAK.search(text)):
        return None
    color, side = edits.requested_color(text), SIDE.search(text)
    actor = PERSON.search(text) and (side or KEEP.search(text))
    hold = KEEP.search(text) and re.search("道具|物件|物品|杯子|对象|选中", text)
    if not (color or actor or hold or FLOW.search(text) or NO_FADE.search(text) or FOLLOW.search(text) or BREAK.search(text)):
        return None
    if color and re.search("不要|不用|别改|不改|暂不", text):
        return None
    revised = deepcopy(project)
    first, last, windows = scope_range(revised, text, message)
    shots = [w[0] for w in windows]
    selected = selected_parts(shots, message)
    label = f"第 {first+1}–{last+1} 镜"
    if color:
        recolor(shots, text, color, selected)
        label += "的颜色"
    elif BREAK.search(text):
        shots[-1].pop("scene_group", None)
        shots[-1]["transition_in"] = min(.34, shots[-1]["duration"]*.16)
        label += "的转场"
    else:
        actor_id = None
        if actor:
            actor_id = keep_actor(shots, text, selected, side)
        elif hold:
            hold_object(shots, selected)
        elif FLOW.search(text) or FOLLOW.search(text) and all(continuity.chain(s.get("mg", {}).get("source", {})) for s in shots):
            join_path(revised, windows)
        key = shots[0].get("scene_group") or m.uid()
        follows = not (actor or hold or FLOW.search(text) or NO_FADE.search(text))
        for i, shot in enumerate(shots):
            shot["scene_group"] = key
            if i:
                shot.pop("transition_in", None)
                if not NO_FADE.search(text) and not hold:
                    joined = []
                    if actor or follows:
                        rig_groups = {g["id"] for g in shot["groups"] if g.get("rig") and
                                      (not actor_id or g.get("rig_id") == actor_id)}
                        check_layers(shot, [l for l in shot["layers"] if l.get("group") in rig_groups])
                        joined.extend(continuity.link_rigs(shots[i-1], shot, [], only=actor_id))
                    if not actor:
                        joined.extend(continuity.link_layers(shots[i-1], shot, match=True))
                    if follows and not joined:
                        raise ValueError("两镜没有可匹配的对象，请选中希望延续的道具或指定人物。")
        label += "的镜头衔接"
    scope = {"start": windows[0][1], "end": windows[-1][2], "tracks": ["main"]}
    return ({"project": m.normalize_project(revised, index), "summary": [label], "selection": scope,
             "provider": "local", "start": scope["start"], "end": scope["end"]},
            {"label": label, "at": scope["start"]})
