"""Recompose a single shot without changing its place on the timeline."""

import re

import mg_styles
import model as m
import motion_layout
import scene_routing
import visual_assets


STYLE_VERB = re.compile(r"改成|改为|改用|换成|换为|切换(?:成|到|为)|设为|设置为|定为|套用|采用|使用")


def request(prompt, references=()):
    if prompt.rstrip().endswith(("?", "？")) or re.search(r"不要|别用|暂不|不用|先不", prompt):
        return None
    verb = STYLE_VERB.search(prompt)
    if not verb:
        return None
    target = prompt[verb.end():].lstrip(" 「『【“\"")
    for key, style in mg_styles.STYLES.items():
        for name in (style["title"], *style.get("aliases", [])):
            if target.startswith(name) and re.match(r"(?:风格|风)?(?:[\s，。！、,!?；;」』】\"”]|$)", target[len(name):]):
                return key
    if not target or target.startswith(("@", "这个", "这套", "引用")):
        return next((key for key in references if key in mg_styles.STYLES), None)
    return None


def previous_content(shot, spoken):
    meta = shot.get("mg")
    title = motion_layout.main_title(shot["layers"])
    if meta:
        ids = set(meta["layers"])
        source = {**meta["source"]}
        if title:
            source["title"] = title["text"]
        generated = [item for item in shot["layers"] if item["id"] in ids]
        labels = [item["text"] for item in generated if item["type"] == "text"
                  and item.get("beat", {}).get("part") == "label"]
        spec = source.get("shot_spec")
        if labels and spec and len(labels) == len(spec["items"]):
            source["shot_spec"] = {**spec, "items": [{**item, "label": label}
                                                    for label, item in zip(labels, spec["items"])]}
            if spec["kind"] != "data" and len(labels) == len(source["points"]):
                source["points"] = labels
        elif len(labels) == 1 and source.get("screen"):
            source["screen"] = labels[0]
        return source, generated

    names = {label: key for key, label in motion_layout.LAYOUT_NAMES.items()}
    style_prefixes = tuple(style["title"] + " · " for style in mg_styles.STYLES.values())
    groups = {group["id"] for group in shot["groups"] if group["name"] in names
              or group["name"].startswith(style_prefixes)}
    generated = [item for item in shot["layers"] if item.get("group") in groups or item is title]
    labels = [item for item in generated if item["type"] == "text" and item.get("beat", {}).get("part") == "label"]
    layout = next((names[group["name"]] for group in shot["groups"] if group["name"] in names), "focus")
    return {"title": title["text"] if title else shot["name"],
            "screen": labels[0]["text"] if len(labels) == 1 else "",
            "points": [item["text"] for item in labels[:3]], "layout": layout, "spoken": spoken,
            "point_triggers": [item["beat"]["cue"] for item in labels[:3]]}, generated


def restyle(project, shot, start, stop, style, index):
    captions = [cue for cue in project["captions"] if cue["end"] > start and cue["start"] < stop]
    spoken = " ".join(cue["text"] for cue in captions)
    source, generated = previous_content(shot, spoken)
    source.update(start=start, end=stop, cues=captions, spoken=spoken or source.get("spoken", ""))
    if any(layer.get("locked") and not layer.get("watermark") for layer in generated):
        raise ValueError("请先解锁这一镜的 MG 图层，再更换风格。")
    image = next((layer for layer in generated if layer["type"] == "image" and not layer.get("watermark")), None)
    if image and scene_routing.is_software(source):
        screenshot_group = next((group for group in shot["groups"] if group["id"] == image.get("group")), {})
        image = (visual_assets.screenshot_placement({"screenshot_asset": image["asset"]}, index)
                 if screenshot_group.get("motion_component") in ("screenshot", "screenshot-card") else None)
    obsolete = {layer["id"] for layer in generated if not layer.get("watermark")}
    remaining = [layer for layer in shot["layers"] if layer["id"] not in obsolete]
    if len(remaining) == len(shot["layers"]) and shot.get("asset") and not shot["layers"]:
        raise ValueError("这一镜目前只有原视频画面，先生成可编辑图层后再换 MG 风格。")
    anchor = min(max(0, captions[0]["start"] - start), shot["duration"] - .02) if captions else 0
    replacement = motion_layout.compose(source, None, image, project["ratio"], shot["duration"], anchor,
                                        style=style, opening=shot is project["scenes"][0],
                                        closing=shot is project["scenes"][-1])
    keep_groups = {layer.get("group") for layer in remaining}
    replaced_groups = {layer.get("group") for layer in generated}
    groups = []
    for group in reversed(shot["groups"]):
        if group["id"] in keep_groups or group["id"] not in replaced_groups or group.get("locked"):
            keep_groups.add(group.get("parent"))
            groups.append(group)
    if len(remaining) + len(replacement["layers"]) > m.MAX_LAYERS or len(groups) + len(replacement["groups"]) > 60:
        raise ValueError("这一镜的图层数量已接近上限，请先精简部分图层。")
    styled = {**shot, **{field: replacement[field] for field in ("bg", "caption_style", "mg")},
              "layers": replacement["layers"] + remaining, "groups": list(reversed(groups)) + replacement["groups"]}
    if project.get("background") or shot.get("background"):
        if not shot.get("background", {}).get("asset"):
            styled["background"] = {"color": replacement["bg"]}
    return styled


def propose(project, index, key, *, position, selection, default=False):
    title = mg_styles.STYLES[key]["title"]
    windows = list(m.shot_windows(project))
    if position is None and default:
        start, end = 0, m.project_duration(project)
        changed = {**project, "mg_style": key}
        summary = f"把工程默认风格设为「{title}」"
    else:
        if position is None:
            targets = [i for i, (_, start, end) in enumerate(windows)
                       if selection and selection["start"] < end and selection["end"] > start]
            if not selection and len(windows) == 1:
                targets = [0]
            if len(targets) != 1:
                raise ValueError("请指定一个镜头，例如「把第二镜改成科技图纸风」。")
            position = targets[0]
        if not 0 <= position < len(windows):
            raise ValueError("指定的镜头不存在。")
        shot, start, end = windows[position]
        if shot.get("locked"):
            raise ValueError("这个镜头已锁定，请解锁后再换风格。")
        if selection and not (selection["start"] < end and selection["end"] > start):
            raise ValueError("指定的镜头不在当前选区内。")
        scenes = list(project["scenes"])
        scenes[position] = restyle(project, shot, start, end, mg_styles.STYLES[key], index)
        changed = {**project, "scenes": scenes}
        summary = f"把第 {position + 1} 镜改成「{title}」"
    return {"project": m.normalize_project(changed, index), "summary": [summary],
            "start": start, "end": end, "selection": {"start": start, "end": end, "tracks": ["main", "mg"]},
            "provider": "local"}
