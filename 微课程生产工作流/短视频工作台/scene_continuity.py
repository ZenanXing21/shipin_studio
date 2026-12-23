"""Plan shot groups from grounded storyboard information, independently of the video style."""
import re

import mg_specs
import character_runtime
import model as m
import scene_routing


GUIDE = (
    "先通读全片，按同一任务、场所、操作对象规划连续场景，再逐镜填信息。"
    "每镜 scene_link 填 continue（延续上一镜的同一对象、流程或表演）、match（同一对象从案例转到概念）"
    "或 cut（新主题、新案例、换场），首镜填 cut。连续镜的角色名、物件名保持一致，"
    "只写本镜新增的节点和动作，明确谁把什么交给谁。跨镜逻辑在 relations 标明 from_shot 和旁白原词。"
    "继续同一流程时沿用 process，只有明确的先后关系才画方向箭头。不要为换画面编造新角色或新步骤。"
    "相邻或隔一镜先比较教学任务。任务变化就改变演示动作，避免跨镜重复同一排节点或卡片。"
    "有角色在场并操作物件时，优先写人物动作、物件变化、动作反馈。查找资料时表现检索、定位和提取。"
    "两组因果用两条独立关系，每条写明 from_point 和 point，禁止添加中间不存在的连线。"
    "收束类比用两侧对照。相同操作继续演示时保留之前的结构与位置。"
)
RESET = re.compile(r"^(?:接下来[，, ]*)?(?:换个|换一个|另一个案例|再举|转到|重新开始|回到主题|下面讲|新订单|另一杯|再来一杯)")
NEXT = re.compile(r"^(?:再|接着|随后|然后|紧接|接下来|下一步|最后|之后|继续|同时|这时|另外|还要|还需|再来|还可以|在此基础上)")
# Share the existing prop program between the normal and the legacy template chooser.
RECIPE = re.compile(r"去冰|少冰|加冰|[一二三四五六七八九]分[甜糖]|半糖|无糖|全糖|加波霸|加珍珠|加椰果")
FINISH = re.compile(r"做好|完成制作|做出来|递给|交给|交付|接过|拿到|取走")


def drink_step(text, prior=False):
    if re.search("例如.*参数|温度.*甜度.*配料", text):
        return False
    return bool((RECIPE.search(text) and (prior or re.search("糖|茶|冰|甜|饮|奶|咖啡", text)))
                or prior and (FINISH.search(text) or re.search("奶茶|咖啡|饮品|果茶|茶底|拿铁", text)))


def role_names(row):
    actions = row.get("narrative", {}).get("actions", [])
    return {name for name in [row.get("role"), *(a.get(k) for a in actions for k in ("actor", "target"))] if name}


def location(row):
    return row.get("narrative", {}).get("location") or row.get("interaction", {}).get("place")


def labels(row):
    return [item["label"] for item in mg_specs.for_shot(row)["items"] if item["label"]]


def chain(row):
    """Only a linear dependency can be extended as a single path."""
    if scene_routing.uses_character(row):
        return ""
    spec = row.get("shot_spec") or {}
    if spec.get("kind") in ("software", "data") or row.get("layout") in ("compare", "hierarchy", "cycle"):
        return ""
    links = row.get("relations") or []
    kinds = {edge["kind"] for edge in links}
    if kinds - {"sequence", "cause", "input"} or len(kinds) > 1:
        return ""
    sources = [(e.get("from_shot"), e.get("from")) for e in links]
    if len(set(sources)) < len(links) or len({e.get("point") for e in links}) < len(links):
        return ""
    if any(e.get("from_point") and e["from_point"] + 1 != e.get("point") for e in links):
        return ""
    if len(links) > 1 and all(e.get("from_point") for e in links):
        # Independent pairs must not get joined by a path in the next scene.
        if any(a["point"] != b["from_point"] for a,b in zip(links, links[1:])):
            return ""
    if not labels(row):
        return ""
    return next(iter(kinds), "sequence" if spec.get("kind") == "process" or row.get("layout") in ("flow", "timeline") else "")


def boundary(left, row, number, has_cup):
    """Return a reason only when a real dependency survives this boundary."""
    link = row.get("scene_link")
    words = row["spoken"].strip()
    if (link == "cut" or row["start"] - left["end"] > 1.5 or row["start"] < left["end"] - .005
            or left.get("mg_style") != row.get("mg_style") or RESET.search(words)
            or left.get("ppt_source_page") or row.get("ppt_source_page")
            or location(left) and location(row) and location(left) != location(row)):
        return ""
    if scene_routing.is_software(left) or scene_routing.is_software(row):
        return "同一界面" if left.get("screenshot_asset") and left["screenshot_asset"] == row.get("screenshot_asset") else ""
    if link == "match":
        return "对象转场"
    if has_cup and drink_step(words, True):
        return "道具延续"
    if link == "continue":
        return "同一场景"
    if any(edge.get("from_shot") == number-1 for edge in row.get("relations", [])):
        return "承接前镜关系"
    if role_names(left) & role_names(row) and (location(left) and location(row) or
            left.get("narrative") and row.get("narrative")):
        return "角色连续动作"
    teaching = row.get("teaching") or {}
    same_section = teaching.get("title") and teaching["title"] == (left.get("teaching") or {}).get("title")
    if chain(left) and chain(left) == chain(row) and set(labels(row)) - set(labels(left)):
        if (same_section or left.get("title") and left["title"] == row.get("title")
                or NEXT.search(words) or labels(left)[-1] == labels(row)[0]):
            return "延续流程"
    if same_section and NEXT.search(words) and row.get("screen_type") == left.get("screen_type"):
        return "同一教学任务"
    return ""


def plan(rows):
    """Always rebuild derived fields after edits, including either side of a regenerated shot."""
    groups = []
    cup = False
    for pos, row in enumerate(rows):
        row.pop("continuity", None)
        row.pop("_path", None)
        reason = boundary(rows[pos-1], row, pos+1, cup) if pos else ""
        if not reason:
            groups.append([])
            cup = False
        groups[-1].append((pos, reason))
        cup = drink_step(row["spoken"], cup) if reason != "对象转场" else False
    for group in groups:
        if len(group) > 1:
            first, last = group[0][0]+1, group[-1][0]+1
            for pos, reason in group:
                rows[pos]["continuity"] = {"first": first, "last": last, "reason": reason or "场景开始",
                                          "mode": "start" if not reason else "match" if reason == "对象转场" else "continue"}


def plan_paths(resolved):
    """Reserve slots once per path. Only visible nodes go into each editable shot."""
    pos = 0
    while pos < len(resolved):
        row, image = resolved[pos]
        group = row.get("continuity")
        if image or not group:
            pos += 1
            continue
        kind = chain(row)
        # A one-point introduction may be the explicit source of the next relation.
        if (not kind and pos+1 < group["last"] and not row.get("relations") and len(labels(row)) == 1
                and row.get("layout") == "focus" and not row.get("performers")
                and mg_specs.for_shot(row)["kind"] == "concept"):
            following = resolved[pos+1][0]
            if any(e.get("from_shot") == pos+1 and e.get("point") == 1 and
                   labels(row)[0] in (e.get("source_label") or e.get("from", "")) for e in following.get("relations", [])):
                kind = chain(following)
        if not kind:
            pos += 1
            continue
        path, steps, offset = [], [], 0
        pages = []
        for j in range(pos, group["last"]):
            current, media = resolved[j]
            if media or j > pos and (kind != chain(current) or current["continuity"]["mode"] == "match"):
                break
            values = labels(current)
            # Do not flatten branches, loops or links back to distant steps into a linear chain.
            if (len(set(values)) != len(values) or path and set(values) & set(path[:-1])
                    or path and path[-1] in values[1:]
                    or any(e.get("from_shot", j+1) < j or
                           e.get("from_shot") == j and (not path or e.get("point") != 1
                           or e.get("source_label") and e["source_label"] != path[-1])
                           for e in current.get("relations", []))):
                break
            new = [(i, text) for i, text in enumerate(values) if text not in path]
            if not new or len(new) > (7 if path else 8):
                break
            if len(path)+len(new) > 8:
                # Keep one shared endpoint on the next page and never recycle node identities.
                pages.append((steps, path, offset))
                offset += len(path)-1
                path, steps = path[-1:], []
            before = len(path)
            path.extend(text for _, text in new)
            steps.append((current, before, [i for i, _ in new]))
        pages.append((steps, path, offset))
        length = sum(len(page) for page, _, _ in pages)
        if length > 1:
            for page, terms, base in pages:
                for current, before, indices in page:
                    current["_path"] = {"kind": kind, "count": len(terms), "previous": terms[:before],
                                        "indices": indices, "offset": base, "origin": pos}
        pos += max(1, length)


def prepare(resolved, routes, *, paths):
    """Recheck boundaries against the actual selected assets, including manual overrides."""
    previous = None
    for i, (row, image) in enumerate(resolved):
        video = i < len(routes) and routes[i].get("source") == "video"
        if scene_routing.is_software(row):
            row["screenshot_asset"] = image["asset"] if image else ""
        if video or previous == "video":
            row["scene_link"] = "cut"
        elif (image and previous and image["asset"] == previous and not scene_routing.is_software(row)
              and not row.get("scene_link") and row.get("screen_type") == "illustration"):
            row["scene_link"] = "continue"
        previous = "video" if video else image["asset"] if image else None
    plan([row for row, _ in resolved])
    if paths:
        plan_paths(resolved)
    # A change of speaker should not swap the positions of the participants.
    for i, (row, _) in enumerate(resolved):
        if row.get("continuity", {}).get("mode") == "continue" and row.get("performers"):
            prior = {p["rig_id"]: n for n, p in enumerate(resolved[i-1][0].get("performers", []))}
            row["performers"] = sorted(row["performers"], key=lambda p: prior.get(p["rig_id"], len(prior)))


def bridge(layer, prior, seconds, *, at=0, freeze=False):
    """Bake the seam as local keys. A direct seek has no dependency on the preceding frame."""
    if layer.get("locked") or layer.get("hidden") or layer.get("master_layer") or layer.get("changes"):
        return False
    if prior.get("flip_x", False) != layer.get("flip_x", False):
        return False
    old = character_runtime.pose_at(prior, prior.get("end", m.MAX_SECONDS))
    scale = prior["h"]/layer["h"]
    old.update(x=old["x"]+(prior["w"]-layer["w"])/2, y=old["y"]+(prior["h"]-layer["h"])/2,
               scale=max(.05, min(8, old["scale"]*scale)))
    duration = min(seconds, layer.get("end", seconds))
    at = max(0, min(at, duration-.02))
    end = round(min(at+.28, duration), 4)
    keys = layer.get("keys", [])
    if layer.get("continuity_key") == "focus":
        # Resizing the outline independently along each axis keeps both rectangles exact.
        begin = {k: prior[k] for k in ("x", "y", "w", "h")}
        finish = {k: layer[k] for k in ("x", "y", "w", "h")}
        keys = [dict(begin, t=0), *([dict(begin, t=at)] if at else []),
                dict(finish, t=min(duration, at+.25), easing="smooth")]
    elif freeze:
        keys = []
        layer.update(old)
    else:
        target = character_runtime.pose_at(layer, end)
        keys = [k for k in keys if k["t"] > end]
        if old != target or keys:
            keys = [dict(old, t=0), *([dict(old, t=at)] if at else []),
                    dict(target, t=end, easing="smooth"), *keys]
    if len(keys) > 100:
        return False
    layer.update(start=0, motion="none", keys=keys)
    layer.pop("motion_duration", None)
    layer.pop("beat", None)
    return True


def visible_at_end(shot):
    return [layer for layer in shot["layers"] if not layer.get("hidden") and not layer.get("changes")
            and layer.get("end", shot["duration"]) >= shot["duration"]-.001
            and (layer.get("keys") or [{}])[-1].get("opacity", layer.get("opacity", 1)) > .01]


def link_rigs(previous, scene, issues, *, only=None):
    old = {g["rig_id"]: g for g in previous["groups"] if g.get("rig")}
    carried = []
    for g in scene["groups"]:
        rig = g.get("rig")
        if not rig or only and g.get("rig_id") != only:
            continue
        prior = old.get(g["rig_id"])
        if not prior:
            if any(p["rig"]["role"] == rig["role"] for p in old.values()):
                issues.append("角色素材已变更，保留所选形象")
            continue
        if prior["rig"]["look"] != rig["look"] or prior["rig"]["facing"] != rig["facing"]:
            issues.append("角色朝向或绑定变化，需核对衔接")
            continue
        bones = {(l["name"], l.get("asset")): l for l in visible_at_end(previous) if l.get("group") == prior["id"]}
        start = min((clip["start"] for clip in rig["clips"]), default=0)
        contacts = rig.get("contacts") or []
        if contacts:
            start = min(start, max(0, contacts[0][0]-.28))
        linked = 0
        for layer in scene["layers"]:
            if layer.get("group") == g["id"] and (part := bones.get((layer["name"], layer.get("asset")))):
                linked += bridge(layer, part, scene["duration"], at=start)
        if linked:
            carried.append(g["rig_id"])
        if not linked or linked < len(bones):
            issues.append("部分角色图层未衔接，请检查绑定及锁定状态")
    return carried


class Sequence:
    """A fresh instance per composition, with no cross-project or global state."""
    def __init__(self):
        self.objects = {}
        self.group = None

    def connect(self, row, scene, program, previous, props):
        link = row.get("continuity")
        if not link:
            self.group = None
            return {}
        if link["mode"] == "start" or not self.group:
            self.group = m.uid()
            self.objects = {}
            previous = None
        scene["scene_group"] = self.group
        notes, actors, held = [], [], []
        if previous:
            actors = link_rigs(previous, scene, notes)
            held = link_layers(previous, scene, match=link["mode"] == "match")
            if actors or held:
                scene.pop("transition_in", None)
            else:
                notes.append("未找到可连续显示的对象，保留原转场")
        for action in row.get("narrative", {}).get("actions", []):
            if obj := action.get("object"):
                if action["kind"] == "handoff" and action.get("target"):
                    self.objects[obj] = action["target"]
                    if program == "drink" and props.get("cup", {}).get("owner") != action["target"]:
                        notes.append("交接未能绑定双方的手部，请核对人物与道具")
                elif obj not in self.objects:
                    self.objects[obj] = action["actor"]
        for layer in scene["layers"]:
            if (layer.get("motion", "none") != "none" and
                    layer.get("start", 0)+layer.get("motion_duration", .42) > layer.get("end", scene["duration"])):
                length = round(layer.get("end", scene["duration"])-layer.get("start", 0), 3)
                if length >= .06:
                    layer["motion_duration"] = length
                else:
                    layer["motion"] = "none"
                    layer.pop("motion_duration", None)
        return {**link, "group": self.group, "kept": held, "rigs": actors, "owners": dict(self.objects),
                "props": dict(props.get("cup", {})) if program == "drink" else {}, "checks": notes}


def link_layers(previous, scene, *, match=False):
    """Use a stable semantic identity, never pair arbitrary layers by their array position."""
    prior = visible_at_end(previous)
    old = {l["continuity_key"]: l for l in prior if l.get("continuity_key")}
    locked, bodies = set(), set()
    for group in scene["groups"]:
        if group.get("locked") or group.get("parent") in locked:
            locked.add(group["id"])
        if group.get("rig"):
            bodies.add(group["id"])
    kept = []
    used = set()
    for layer in scene["layers"]:
        if (layer.get("hidden") or layer.get("locked") or layer.get("master_layer") or layer.get("code_art")
                or layer.get("group") in locked or layer.get("group") in bodies):
            continue
        key = layer.get("continuity_key", "")
        if key.startswith(("node-", "edge-")):
            if key in old and layer.get("text") == old[key].get("text") and not layer.get("start"):
                kept.append(key)
            continue
        if key:
            source = old.get(key)
        elif layer["type"] == "text" and layer.get("text"):
            candidates = [l for l in prior if l.get("text") == layer["text"] and (match or l["name"] == layer["name"])]
            source = candidates[0] if len(candidates) == 1 else None
        elif layer["type"] == "image" and not layer.get("rig_skin"):
            candidates = [l for l in prior if l.get("asset") == layer.get("asset")]
            source = candidates[0] if len(candidates) == 1 else None
        else:
            continue
        if not source or source.get("asset") != layer.get("asset") or source.get("text") != layer.get("text"):
            continue
        if source["id"] in used:
            continue
        used.add(source["id"])
        if key.startswith("prop-") and layer.get("transfer"):
            if "transfer_at" in layer:
                when = layer["transfer_at"]
                keys = [k for k in layer.get("keys", []) if k["t"] >= when]
                old_pose = character_runtime.pose_at(source, previous["duration"])
                layer.update(start=0, motion="none", keys=[dict(old_pose, t=0),
                             *([dict(old_pose, t=when)] if when > 0 else []),
                             *(k for k in keys if k["t"] > when)])
                layer.pop("motion_duration", None)
            kept.append(key)
            continue
        if key == "focus" and not any(v.get("continuity_key") == "screen-image" and
                                       v.get("asset") == old.get("screen-image", {}).get("asset") for v in scene["layers"]):
            continue
        if bridge(layer, source, scene["duration"], at=layer.get("start", 0) if key == "focus" else 0,
                  freeze=key.startswith(("prop-", "screen-")) and not match and layer["h"] == source["h"]):
            identity = key or source.get("continuity_key") or m.uid()
            source["continuity_key"] = layer["continuity_key"] = identity
            kept.append(identity)
    return kept
