"""Structured timeline operations that change whole items or their order."""

from copy import deepcopy
from pathlib import Path

import model as m
import motion_layout
import production as flow


def duration(project):
    return m.project_duration(project)


def start_of(project, shot):
    return next(start for item, start, _ in m.shot_windows(project) if item is shot)


def picture_window_at(project, time):
    windows = list(m.shot_windows(project))
    at_end = time == duration(project)
    return max((row for row in reversed(windows) if row[1] <= time and
                (time < row[2] or at_end and time == row[2])), key=lambda row: row[1], default=None)


def bounded(value, low, high, label):
    if high < low:
        raise ValueError(label + "可用范围不足")
    checked = m.number(value, low, high)
    if abs(checked - value) > .001:
        raise ValueError(label + "超出可用范围")
    return checked


def fields_for(fields, allowed):
    if not isinstance(fields, dict) or set(fields) - set(allowed.split()):
        raise ValueError("这项修改包含不适用的属性")
    return fields


def require_fits(project):
    total = duration(project)
    limit = m.MAX_EPISODE_SECONDS if project.get("episode") else m.MAX_SECONDS
    if total > limit:
        raise ValueError(f"视频总时长最多 {limit} 秒")
    if any(item["end"] > total + .0001 for item in [*project["audio"], *project["captions"]]):
        raise ValueError("新时长装不下现有音频或字幕，请先调整对应轨道")


def unlocked_shot(shot):
    if shot["locked"] or any(item["locked"] for item in [*shot["groups"], *shot["layers"]]):
        raise ValueError("这个镜头包含锁定内容")


def existing_mascot_look(rig, layers):
    """Recover joint bindings from old timeline geometry, never supply new artwork."""
    import character_motion
    look = rig["look"]
    if look["form"] != "mascot" or look.get("parts"):
        return look
    joints = {"角色轮廓": "body", "左臂": "arm", "左手": "arm", "嘴部": "face",
              "左眼": "eye", "右眼": "eye"}
    parts = [layer for layer in layers if layer["shape"] in character_motion.RIG_SHAPES]
    if not set(joints).issubset(layer["name"] for layer in parts):
        return look
    left, top = min(p["x"] for p in parts), min(p["y"] for p in parts)
    size = max(max(p["x"]+p["w"]-left, p["y"]+p["h"]-top) for p in parts)
    unit = 240/size
    design = []
    for part in parts:
        x, y = part["x"]-left, part["y"]-top
        rotation = part.get("rotation", 0)
        if rig["facing"] < 0:
            x, rotation = size-x-part["w"], -rotation
        design.append({"joint": joints.get(part["name"], "static"), "name": part["name"], "color": part["color"],
                       "shape": part["shape"], "rotation": rotation,
                       "box": [round(v*unit, 6) for v in (x, y, part["w"], part["h"])]})
    return {**look, "parts": character_motion.native_parts(design)}


def retarget_bone_key(key, base, layer):
    mirror = -1 if bool(layer.get("flip_x")) != bool(base.get("flip_x")) else 1
    sx, sy = mirror*layer["w"]/base["w"], layer["h"]/base["h"]
    return {**key,"x":layer["x"]+sx*(key["x"]-base["x"]),
            "y":layer["y"]+sy*(key["y"]-base["y"]),
            "rotation":layer.get("rotation",0)+mirror*(key.get("rotation",0)-base.get("rotation",0))}


def replace_character_art(project, previous, design, records, index):
    """Replay the current clips against a new skeleton, without rebuilding unrelated layers."""
    import character_cutout
    import character_motion
    import character_quality
    import character_skills

    result = deepcopy(project)
    changed = []
    for i, shot in enumerate(result["scenes"]):
        for group in shot["groups"]:
            rig = group.get("rig")
            if not rig or group.get("rig_id") != previous["id"]:
                continue
            if rig["look"].get("mesh", {}).get("asset") != previous["preview"]:
                raise ValueError("时间线上角色原画已经变更，请重新选择角色。")
            parts = [layer for layer in shot["layers"] if layer.get("group") == group["id"]]
            if shot.get("locked") or group.get("locked") or any(p.get("locked") for p in parts):
                raise ValueError(f"第{i+1}镜的角色已锁定，请先解锁。")
            steps = [character_motion.Movement(character_skills.ACTIONS[c["action"]], "", c["start"],
                                               c["end"], c["face"]) for c in rig["clips"]]
            rig["look"] = deepcopy(design["look"])
            layers, (sx, sy) = character_cutout.draw(rig["look"], rig["bounds"], steps,
                                                     shot["duration"], group["id"])
            if rig["facing"] < 0:
                character_motion.mirror_parts(layers, rig["bounds"])
                sx = rig["bounds"][0]*2+rig["bounds"][2]-sx
            rig["shoulder"] = [sx, sy]
            by_name = {p["name"]: p for p in layers}
            original = [p for p in parts if p["name"] in by_name]
            if len(original) != len(layers) or len({p["name"] for p in original}) != len(layers):
                raise ValueError(f"第{i+1}镜人物图层已拆分或缺失，请检查后再替换。")
            for part in original:
                fresh = by_name[part["name"]]
                for key in ("asset", "keys", "x", "y", "w", "h", "rotation"):
                    if key in fresh:
                        part[key] = fresh[key]
            if rig["contacts"]:
                character_cutout.contact(original, rig, list(rig["contacts"]), replace=True,
                                         writing=any(c["action"] == "write" for c in rig["clips"]))
            if i not in changed:
                changed.append(i)
    if not changed:
        raise ValueError("时间线上找不到这位角色，已保留原工程。")
    result = m.normalize_project(result, index)
    for i in changed:
        record = records[i] if i < len(records) else {"program": ""}
        character_quality.inspect_project({"scenes": [result["scenes"][i]]}, [record])
    return result


def rebind_character(shot, group, parts, index):
    """Re-fit the selected actor to its original image and replay its action clips."""
    import character_art
    import character_cutout
    import character_motion
    import character_runtime
    import character_skills

    rig = group["rig"]
    look = rig["look"]
    skin = next((part for part in parts if part.get("rig_skin")), None)
    if look["form"] != "cutout" or not skin or look.get("mesh", {}).get("asset") != skin["asset"]:
        raise ValueError("当前角色缺少可重新绑定的原画")
    if look.get("binding_version") != character_cutout.BINDING_VERSION:
        artwork = character_art.rebind(Path(index[skin["asset"]]["path"]), look["joints"],
                                       source_pose=look.get("source_pose") is True)
        new_mesh = {"asset":skin["asset"],**artwork["mesh"]}
        look = {**look,"joints":artwork["joints"],"mesh":new_mesh,
                "binding_version":character_cutout.BINDING_VERSION}
        rig["look"] = {**look,**character_cutout.normalize(look,character_art.ASSET_ID)}
    steps = [character_motion.Movement(character_skills.ACTIONS[clip["action"]],"",clip["start"],clip["end"],clip["face"])
             for clip in rig["clips"] if clip["end"]-clip["start"] >= .012]
    layers, (sx,sy) = character_cutout.draw(rig["look"],rig["bounds"],steps,shot["duration"],group["id"])
    if rig["facing"] < 0:
        character_motion.mirror_parts(layers,rig["bounds"])
        sx = rig["bounds"][0]*2+rig["bounds"][2]-sx
    rig["shoulder"] = [sx,sy]
    by_name = {layer["name"]:layer for layer in layers if not layer.get("rig_skin")}
    updated = set()
    for part in parts:
        if not (base := by_name.get(part["name"])):
            continue
        frames = {key["t"]:key for key in base["keys"] if part["start"] < key["t"] < part["end"]}
        for time in (part["start"],part["end"]):
            frames[time] = {"t":time,**character_runtime.pose_at(base,time),"easing":"smooth"}
        part["keys"] = [retarget_bone_key(frames[time],base,part) for time in sorted(frames)]
        updated.add(part["id"])
    if not updated:
        raise ValueError("未找到可重新绑定的角色控制图层")
    if rig["contacts"]:
        character_cutout.contact(parts,rig,rig["contacts"])
    return character_patch(shot,group["id"],updated,index)


def character_patch(shot, group, updated, index):
    checked = m.normalize_shot(shot, index, set())
    return {"parts":[{"id":p["id"],"keys":p["keys"]} for p in checked["layers"] if p["id"] in updated],
            "rig":next(g["rig"] for g in checked["groups"] if g["id"]==group)}


def character_action(data, index):
    """Return a patch for one actor only. The editor owns undo and saving."""
    import character_motion
    import character_skills
    shot = m.normalize_shot(data["shot"], index, set())
    groups = {g["id"]: g for g in shot["groups"]}
    group = groups.get(data["group"])
    if not group or not (rig := group.get("rig")):
        raise ValueError("请选择带骨骼的角色组")
    kinds = ("shape", "image") if rig["look"]["form"] in ("cutout", "sprite") else ("shape",)
    parts = [layer for layer in shot["layers"] if layer.get("group") == group["id"] and layer["type"] in kinds]
    if not parts:
        raise ValueError("角色组中没有人物部件")
    parent = group
    while parent:
        if parent["locked"] or shot["locked"] or any(part["locked"] for part in parts):
            raise ValueError("请先解锁镜头、角色和部件")
        parent = groups.get(parent["parent"])
    if data.get("rebind") is True:
        return rebind_character(shot,group,parts,index)
    start = bounded(data["start"], min(p["start"] for p in parts), max(p["end"] for p in parts)-.08, "动作起点")
    end = bounded(data["end"], start+.08, max(p["end"] for p in parts), "动作终点")
    action, face = data["action"], data["face"]
    if action not in character_skills.ACTIONS or face not in character_skills.FACES:
        raise ValueError("未知动作或表情")
    # Bake once in local time, then retime the entire gesture to the selected interval.
    row = {"performance": {"style": rig["style"], "tempo": rig["tempo"],
                           "beats": [{"event": 1, "action": action, "face": face}]}, "event_clock": [(0, 4)]}
    poses, baked = character_motion.draw(rig["role"], existing_mascot_look(rig, parts), rig["bounds"], row, 0, 4,
                                         facing=rig["facing"], compact=rig["compact"])
    span = baked["rig"]["clips"][0]["end"]
    templates = {}
    for pose in poses:
        templates.setdefault(pose["name"], []).append(pose)
    updated = []
    for layer in parts:
        matches = templates.get(layer["name"])
        if not matches:
            continue
        base = matches.pop(0)
        if not (start < layer["end"] and end > layer["start"]):
            continue
        frames = {k["t"]: k for k in layer["keys"] if not start <= k["t"] <= end}
        # Keep the user's placement, dimensions, colours, mirroring and IDs.
        for t in (start, end):
            frames[t] = {k: layer[k] for k in ("x", "y", "rotation", "scale", "opacity") if k in layer}
            frames[t]["t"] = t
        for key in base.get("keys", []):
            if key["t"] > span+.001:
                continue
            t = round(start + min(1, key["t"]/span)*(end-start), 3)
            frames[t] = retarget_bone_key({**key,"t":t},base,layer)
        if len(frames) > 100:
            raise ValueError("角色关键帧过多，请扩大替换范围或拆分镜头")
        layer["keys"] = [frames[t] for t in sorted(frames)]
        updated.append(layer["id"])
    if not updated:
        raise ValueError("未找到可驱动的角色部件")
    clips = [{"action": action, "face": face, "start": start, "end": end}]
    for clip in rig["clips"]:
        if clip["start"] < start:
            clips.append({**clip, "end": min(start, clip["end"])})
        if clip["end"] > end:
            clips.append({**clip, "start": max(end, clip["start"])})
    rig["clips"] = sorted(clips, key=lambda c: c["start"])
    rig["contacts"] = [point for point in rig["contacts"] if not start <= point[0] <= end]
    return character_patch(shot,group["id"],updated,index)


def whole_item(span, left, right):
    if span[0] > left + .0001 or span[1] < right - .0001:
        raise ValueError("请选择完整的镜头、图层或音频再修改它的结构")


def new_shot(source=None):
    if not source:
        return {"id": m.uid(), "name": "新镜头", "duration": 5, "groups": [], "layers": [], "bg": "#101b17"}
    shot = deepcopy(source)
    shot["id"] = m.uid()
    group_ids = {group["id"]: m.uid() for group in shot["groups"]}
    for group in shot["groups"]:
        group.update(id=group_ids[group["id"]], parent=group_ids.get(group.get("parent"), ""))
    for layer in shot["layers"]:
        layer["id"] = m.uid()
        if layer.get("group"):
            layer["group"] = group_ids[layer["group"]]
    return shot


def reorder(items, item, where):
    if type(where) is not int or not 0 <= where < len(items):
        raise ValueError("移动的目标位置不存在")
    items.pop(items.index(item))
    items.insert(where, item)


def whole_project(project, index, templates, op, fields):
    shots = project["scenes"]
    if op == "set":
        fields_for(fields, "name ratio background progress_bar")
        if "name" in fields and not m.string(fields["name"]).strip():
            raise ValueError("请输入项目名称")
        if "ratio" in fields and fields["ratio"] not in ("16:9", "9:16"):
            raise ValueError("画幅请选择横版 16:9 或竖版 9:16")
        if "background" in fields and any(shot["locked"] for shot in shots):
            raise ValueError("全片背景会影响锁定的镜头")
        project.update(fields)
        if "background" in fields and fields["background"] is None:
            project.pop("background")
        if "progress_bar" in fields:
            if fields["progress_bar"] is False:
                project.pop("progress_bar", None)
                return "移除成片进度条"
            return "设置成片进度条"
        return "更新工程" + (" · " + project["name"] if "name" in fields else "")
    if op == "add-shot":
        fields_for(fields, "name duration index asset template")
        where = fields.get("index", len(shots))
        if type(where) is not int or not 0 <= where <= len(shots):
            raise ValueError("镜头的插入位置不存在")
        source = None
        if fields.get("template"):
            record = referenced_template(project, templates, fields["template"])
            source = record["scenes"][0]
        shot = new_shot(source)
        if fields.get("asset"):
            asset = m.require_asset(fields["asset"], index, "视频")
            shot.update(asset=asset, offset=0, name=index[asset]["title"], duration=index[asset]["seconds"])
        if "duration" in fields:
            resize_shot(shot, bounded(fields["duration"], .1, m.MAX_SECONDS, "镜头时长"))
        shot["name"] = m.string(fields.get("name", shot["name"])).strip() or "新镜头"
        if project.get("episode"):
            shot["episode_chapter"] = shots[max(0, where-1)]["episode_chapter"]
        if "canvas_duration" in project:
            shot["start"] = duration(project) if where == len(shots) else start_of(project, shots[where])
        shots.insert(where, shot)
        require_fits(project)
        return f"插入第 {where + 1} 镜 · {shot['name']}"
    if op == "add-audio":
        fields_for(fields, "asset start end offset role volume")
        asset = m.require_asset(fields.get("asset"), index, "音频")
        total = duration(project)
        start = bounded(fields.get("start", 0), 0, total - .02, "音频开始")
        offset = bounded(fields.get("offset", 0), 0, index[asset]["seconds"] - .02, "素材入点")
        limit = min(total, start + index[asset]["seconds"] - offset)
        end = bounded(fields.get("end", limit), start + .02, limit, "音频结束")
        if fields.get("role", "voice") not in ("voice", "music", "effect"):
            raise ValueError("音轨可用类型为旁白、音乐或音效")
        project["audio"].append({**fields, "asset": asset, "start": start, "end": end, "offset": offset, "id": m.uid()})
        return "添加音频 · " + index[asset]["title"]
    if op == "use-srt":
        fields_for(fields, "asset")
        source = m.require_asset(fields.get("asset"), index, "字幕")
        project["captions"] = m.read_srt(index[source]["path"])
        require_fits(project)
        return "替换全片字幕 · " + index[source]["title"]
    raise ValueError("工程不支持这项操作")


def referenced_template(project, templates, key):
    if key not in templates:
        raise ValueError("请 @ 引用要使用的模板")
    source = templates[key]["project"]
    if source["ratio"] != project["ratio"]:
        raise ValueError("所选模板的横竖版与当前视频不同")
    return source


def resize_shot(shot, seconds):
    previous = shot["duration"]
    shot["duration"] = seconds
    def trim_changes(item, until):
        if "changes" in item:
            item["changes"] = [{**change, "end": min(change["end"], until)}
                               for change in item["changes"] if change["start"] < until]
    trim_changes(shot, seconds)
    for layer in shot["layers"]:
        layer["start"] = min(layer["start"], round(seconds - .02, 3))
        layer["end"] = seconds if layer["end"] == previous else min(seconds, max(layer["start"] + .02, layer["end"]))
        layer["keys"] = [key for key in layer["keys"] if layer["start"] <= key["t"] < layer["end"]]
        trim_changes(layer, layer["end"])


def restyle_shot(project, shot, template):
    source = template["scenes"][0]
    title = motion_layout.main_title(shot["layers"])
    headline = title["text"] if title else shot["name"]
    chapter = flow.template_chapter(template["scenes"], headline)
    master = motion_layout.master_scene(source, headline, shot["duration"], chapter=chapter)
    backdrop = template.get("background") or master.get("background") or {"color": master["bg"]}
    colors = motion_layout.palette(source, backdrop["color"])
    observed_chapters = bool(shot.get("chapter_timing"))
    new_title = motion_layout.main_title(master["layers"])
    fixed = [item for item in master["layers"]
             if (not title or item is not new_title) and not (observed_chapters and item.get("chapter"))]
    fixed_fields = {item.get("template_field") for item in fixed} & {"header", "footer", "watermark", "sample_caption"}
    layers = []
    for item in shot["layers"]:
        timed_chapter = observed_chapters and item.get("chapter")
        replace = item.get("master_layer") or item.get("template_field") in fixed_fields
        if item is not title and not timed_chapter and replace:
            continue
        if role := item.get("theme_role"):
            item["color"] = colors[role]
            if item["type"] == "text" and role == "ink":
                item.pop("font", None)
                if colors["font"]:
                    item["font"] = colors["font"]
        elif title and item["id"] == title["id"] and new_title:
            item["color"] = new_title["color"]
        layers.append(item)
    if len(fixed) + len(layers) > m.MAX_LAYERS:
        raise ValueError("套用模板后超出镜头图层数量上限")
    old_groups = motion_layout.groups_for_layers(shot["groups"], shot["layers"])
    used_groups = motion_layout.groups_for_layers(shot["groups"], layers)
    groups = [group for group in shot["groups"] if group["id"] not in old_groups or group["id"] in used_groups]
    added_groups = motion_layout.groups_for_layers(master["groups"], fixed)
    shot.update(bg=master["bg"], background=backdrop, layers=[*fixed, *layers],
                groups=[*groups, *(group for group in master["groups"] if group["id"] in added_groups)])
    if master.get("caption_style"):
        shot["caption_style"] = master["caption_style"]
    changes = []
    for item in shot.get("changes", []):
        remaining = {key: value for key, value in item["fields"].items() if key not in ("bg", "background")}
        if remaining:
            changes.append({**item, "fields": remaining})
    if project.get("background"):
        changes.append({"start": 0, "end": shot["duration"], "fields": {"background": backdrop}})
    if changes:
        shot["changes"] = changes
    else:
        shot.pop("changes", None)


def whole_shot(project, shot, index, templates, op, fields, ripple):
    shots = project["scenes"]
    if op in ("delete", "duplicate", "reorder") and not ripple:
        raise ValueError("删除、复制或移动镜头会影响后续时间位置，请在对话中指定完整镜头")
    if op == "delete":
        unlocked_shot(shot)
        if len(shots) == 1:
            raise ValueError("请保留至少一个镜头")
        shots.remove(shot)
    elif op == "duplicate":
        duplicate = new_shot(shot)
        if "canvas_duration" in project:
            duplicate["start"] = duration(project)
        shots.insert(shots.index(shot) + 1, duplicate)
    elif op == "reorder":
        unlocked_shot(shot)
        where = fields_for(fields, "index").get("index")
        if "canvas_duration" in project and type(where) is int and 0 <= where < len(shots):
            neighbor = shots[where]
            if neighbor is not shot:
                at = start_of(project, neighbor)
                shot["start"] = round(max(0, at - shot["duration"]) if where < shots.index(shot)
                                      else at + neighbor["duration"], 3)
        reorder(shots, shot, where)
    elif op == "apply-template":
        unlocked_shot(shot)
        source = referenced_template(project, templates, fields_for(fields, "template").get("template"))
        restyle_shot(project, shot, source)
    elif op == "set":
        fields_for(fields, "name duration asset fit offset")
        if "duration" in fields:
            if not ripple:
                raise ValueError("修改镜头时长会移动后续镜头，请指定完整镜头后再操作")
            unlocked_shot(shot)
            resize_shot(shot, bounded(fields["duration"], .1, m.MAX_SECONDS, "镜头时长"))
        if "fit" in fields and fields["fit"] not in ("contain", "cover"):
            raise ValueError("画面适配可选显示完整或铺满")
        if "offset" in fields or "asset" in fields:
            video = m.require_asset(fields.get("asset", shot.get("asset")), index, "视频")
            fields["offset"] = bounded(fields.get("offset", shot.get("offset", 0)), 0,
                                       max(0, index[video]["seconds"] - shot["duration"]), "视频素材入点")
        shot.update({key: value for key, value in fields.items() if key != "duration"})
    else:
        raise ValueError("这个镜头不支持这项操作")
    require_fits(project)
    return shot["name"]


def whole_layer(project, shot, layer, op, fields):
    if op == "delete":
        shot["layers"].remove(layer)
    elif op == "reorder":
        reorder(shot["layers"], layer, fields_for(fields, "index").get("index"))
    elif op == "set":
        fields_for(fields, "name start end group motion motion_duration motion_direction motion_ease text_source beat_basis cue_anchor beat_part")
        basis = fields.pop("beat_basis", "manual")
        cue = fields.pop("cue_anchor", None)
        part = fields.pop("beat_part", None)
        if basis not in ("cue","word","estimated","manual"):
            raise ValueError("入场时间来源无效")
        if "motion_duration" in fields:
            fields["motion_duration"] = bounded(fields["motion_duration"], .06, 3, "入场时长")
        start = bounded(fields.get("start", layer["start"]), 0, shot["duration"] - .02, "图层入点")
        end = bounded(fields.get("end", layer["end"]), start + .02, shot["duration"], "图层出点")
        if "group" in fields and fields["group"]:
            groups = {group["id"]: group for group in shot["groups"]}
            parent = fields["group"]
            if parent not in groups:
                raise ValueError("这个图层组不在当前镜头")
            while parent:
                if groups[parent]["locked"]:
                    raise ValueError("目标图层组已锁定")
                parent = groups[parent]["parent"]
        if "motion" in fields and fields["motion"] not in m.MOTIONS:
            raise ValueError("入场动效名称无效")
        if "motion_direction" in fields and fields["motion_direction"] not in ("left", "right", "up", "down"):
            raise ValueError("动效方向可选向左、向右、向上或向下")
        if "motion_ease" in fields and fields["motion_ease"] not in ("out", "smooth"):
            raise ValueError("速度曲线可选缓出或缓入缓出")
        if part is not None and (not layer.get("beat") or part not in ("", "label", "panel", "connector", "accent")
                                  or part == "label" and layer["type"] != "text"
                                  or part == "panel" and layer["type"] != "shape"):
            raise ValueError("先选择带口播时间的 MG 图层")
        if "text_source" in fields:
            if layer["type"] != "text" or not layer.get("watermark") or fields["text_source"] not in (
                    "custom", "shot_title", "title_initial"):
                raise ValueError("只有文字水印能更改文字来源")
        layer.update(fields, start=start, end=end)
        if "start" in fields and layer.get("beat"):
            layer["beat"] = {**layer["beat"], "basis":basis}
            if cue is not None:
                layer["beat"]["cue"] = m.string(cue,100)
        if part:
            layer["beat"]["part"] = part
        elif part == "":
            layer["beat"].pop("part", None)
        layer["keys"] = [key for key in layer["keys"] if start <= key["t"] < end]
    elif op in ("keyframe", "remove-keyframe"):
        fields_for(fields, "time x y opacity scale")
        at = m.number(fields.get("time"), 0, duration(project))
        time = bounded(at - start_of(project, shot), layer["start"], layer["end"], "关键帧时间")
        existing = next((key for key in layer["keys"] if abs(key["t"] - time) < .012), None)
        if existing:
            layer["keys"].remove(existing)
        if op == "keyframe":
            current = existing or {"x": layer["x"], "y": layer["y"]}
            layer["keys"].append({**current, **fields, "t": time})
        elif not existing:
            raise ValueError("这个时刻没有关键帧")
    else:
        raise ValueError("这个图层不支持这项操作")
    return layer["name"]


def whole_audio(project, index, clip, fields):
    fields_for(fields, "asset start end offset role")
    asset = m.require_asset(fields.get("asset", clip["asset"]), index, "音频")
    seconds = index[asset]["seconds"]
    offset = bounded(fields.get("offset", 0 if asset != clip["asset"] else clip["offset"]), 0, seconds - .02, "素材入点")
    start = bounded(fields.get("start", clip["start"]), 0, duration(project) - .02, "音频起点")
    end = bounded(fields.get("end", clip["end"]), start + .02, min(duration(project), start + seconds - offset), "音频终点")
    role = fields.get("role", clip["role"])
    if role not in ("voice", "music", "effect"):
        raise ValueError("音轨可用类型为旁白、音乐或音效")
    clip.update(asset=asset, offset=offset, start=start, end=end, role=role)
    return "更新音频 · " + index[asset]["title"]


def timing_target(project, clip, start, end):
    kind = clip["kind"]
    if kind == "captions":
        target, lower, upper = project["captions"], 0, duration(project)
        if not target:
            raise ValueError("这条时间线没有字幕")
    elif kind == "caption":
        target = next((cue for cue in project["captions"] if cue["start"] == start and cue["end"] == end), None)
        lower, upper = start, end
    else:
        items = project["audio"] if kind == "audio" else project["scenes"]
        target = next((item for item in items if item["id"] == clip.get("id")), None)
        if target is None:
            raise ValueError("所选片段已更新，请在时间线重新选择")
        if kind == "audio":
            if target["locked"] and target["role"] != "voice":
                raise ValueError("此音轨已锁定")
            lower, upper = target["start"], target["end"]
        else:
            lower = start_of(project, target)
            upper = round(lower + target["duration"], 3)
    if target is None or abs(start - lower) > .001 or abs(end - upper) > .001:
        raise ValueError("所选片段已更新，请在时间线重新选择")
    return target


def cue_timing(cue, start, end, shift=0):
    revised = {**cue, "start": round(start, 3), "end": round(end, 3)}
    words = [{**word, "start": round(word["start"] + shift, 3)}
             for word in cue.get("words", [])]
    revised.pop("words", None)
    if words := m.words_in_cue(words, revised["start"], revised["end"]):
        revised["words"] = words
    return revised


def retime_clip(project, index, scope, command):
    output = deepcopy(project)
    start, end = scope["start"], scope["end"]
    clip = scope["clip"]
    kind, total = clip["kind"], duration(output)
    target = timing_target(output, clip, start, end)
    mode, value = command
    shift = value if mode == "shift" else value - start if mode == "move" else None
    if kind == "audio":
        offset = target["offset"]
        if shift is not None:
            shift = min(max(shift, .02 - end), total - .02 - start)
            a, b = max(0, start + shift), min(total, end + shift)
            offset += max(0, -start - shift)
        else:
            a, b = value if mode == "range" else (value, end) if mode == "start" else (start, value)
            if mode == "start":
                offset += a - start
        whole_audio(output, index, target, {"start": round(a, 3), "end": round(b, 3), "offset": round(offset, 3)})
        label = "旁白" if target["role"] == "voice" else index[target["asset"]]["title"]
    elif kind == "shot":
        unlocked_shot(target)
        if shift is None and mode != "start":
            raise ValueError("镜头可以提前、延后或移动到指定时刻。时长可另行调整。")
        a = round(start + shift if shift is not None else value, 3)
        limit = m.MAX_EPISODE_SECONDS if output.get("episode") else m.MAX_SECONDS
        if not 0 <= a <= round(limit - target["duration"], 3):
            raise ValueError("镜头位置超出项目时长上限")
        b = round(a + target["duration"], 3)
        if a != start:
            for shot, original, _ in m.shot_windows(output):
                shot["start"] = original
            target["start"] = a
            output["canvas_duration"] = max(total, b)
        label = target["name"]
    elif kind == "captions":
        if shift is None:
            raise ValueError("整轨字幕请指定提前或延后多少秒")
        revised = []
        for cue in target:
            a, b = max(0, cue["start"] + shift), min(total, cue["end"] + shift)
            if round(a, 3) < round(b, 3):
                revised.append(cue_timing(cue, a, b, shift))
        if not revised:
            raise ValueError("移动后字幕会全部移出视频范围")
        output["captions"] = revised
        a, b = 0, total
        label = f"整轨字幕平移 {shift:+.3f} 秒"
        if len(revised) != len(target):
            label += f"，{len(target) - len(revised)} 条移出画面"
    else:
        if shift is not None:
            a, b = start + shift, end + shift
        else:
            a, b = value if mode == "range" else (value, end) if mode == "start" else (start, value)
        a, b = round(a, 3), round(b, 3)
        if not 0 <= a < b <= total:
            raise ValueError("字幕入出点须在视频范围内")
        if any(cue is not target and cue["start"] < b and cue["end"] > a for cue in output["captions"]):
            raise ValueError("目标位置已有字幕，可裁短这条字幕，或选中整条字幕轨平移")
        revised = cue_timing(target, a, b, shift or 0)
        target.clear()
        target.update(revised)
        output["captions"].sort(key=lambda cue: cue["start"])
        label = "字幕 · " + target["text"][:28]
    a, b = round(a, 3), round(b, 3)
    summary = [label] if kind == "captions" else [f"{label} · {a:.3f}–{b:.3f} 秒"]
    return {"project": m.normalize_project(output, index), "summary": summary, "start": a, "end": b,
            "selection": {**scope, "start": a, "end": b}, "provider": "local"}
