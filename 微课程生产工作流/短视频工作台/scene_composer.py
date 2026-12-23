"""Compile the approved board to Studio layers and a per-shot execution record."""
import asset_library
import casting
import mg_styles
import model as m
import motion_assets
import motion_layout
import motion_library
import ppt_design
import ppt_course
import motion_sync
import scene_library
import scene_continuity
import scene_routing
import scene_schema
import visual_assets
import visual_directions
import storyboard_visuals


def readable_scene(scene, ratio, *, dissolve=False):
    seconds = scene["duration"]
    for layer in scene["layers"]:
        if (layer["type"] != "text" or layer.get("locked") or layer.get("code_art")
                or layer.get("name") in ("输入文字", "手写内容")):
            continue
        if layer.get("motion", "none") != "none":
            remaining = seconds - layer.get("start", 0)
            if remaining < .15 or layer.get("template_field") == "title" or layer["motion"] in ("reveal", "trace"):
                # Avoid a partial heading or card label while preserving the
                # deliberately different animations of shape and data layers.
                layer["motion"] = "fade" if remaining >= .15 else "none"
                layer["motion_duration"] = max(.03, min(.18, remaining * .55))
    old = scene.get("caption_style") or {}
    dark = motion_layout.luminance(scene["bg"]) < .43
    scene["caption_style"] = {**old, "top": 929 if ratio == "16:9" else 924,
                              "size": 46 if ratio == "16:9" else 62,
                              "color": "#f7faf7" if dark else "#23342d", "weight": 600}
    if dissolve:
        scene["transition_in"] = round(min(.34, seconds * .16), 3)


def add_ending(scenes, record, rows, timing, project, style, tabletop, *, paragraph=False):
    """Hold a short recap after the existing voice and its last caption."""
    if len(rows) < 3 or timing.get("duration", 0) < 18 or not paragraph and len(scenes) >= 30:
        return
    takeaway = (timing.get("lesson_structure") or {}).get("takeaway", "")
    if not takeaway:
        terms = []
        featured = [row for row in rows if row.get("teaching", {}).get("relation")]
        for row in featured or rows[1:]:
            label = row.get("title", "")
            if (label and not storyboard_visuals.invalid_copy(label, row["spoken"])
                    and label not in terms and len(label) <= 9):
                terms.append(label)
            if len(terms) == 3:
                break
        takeaway = " · ".join(terms)
    if not takeaway:
        return
    duration = 1.55 if len(takeaway) <= 18 else 1.8
    start = timing["duration"] if paragraph else rows[-1]["end"]
    if paragraph and start + duration > m.MAX_EPISODE_SECONDS:
        return
    row = {**rows[-1], "start": start, "end": start + duration, "title": "小结",
           "screen": takeaway, "points": [], "point_triggers": [], "cues": [], "spoken": "",
           "layout": "focus", "anchor": start}
    for key in ("keyword", "keywords", "shot_spec", "narrative", "narrative_cast", "interaction",
                "relations", "performance", "performers", "vector", "character", "role", "metaphor",
                "screen_type", "screenshot_asset", "screenshot_ref", "highlight_box", "continuity", "_path", "scene_link"):
        row.pop(key, None)
    scene = motion_layout.compose(row, None, None, project["ratio"], duration, 0,
                                  style=style, tabletop=tabletop, closing=True,
                                  background=project.get("background"),
                                  scene_template=scene_library.Template("课程小结", component="callout"))
    readable_scene(scene, project["ratio"], dissolve=not scenes[-1].get("asset"))
    if paragraph:
        scene["start"] = start
        motion_sync.bound_scene(scene, row)
    scenes.append(scene)
    record.append({"scene": scene_schema.describe(row, len(scenes)).record(), "program": "summary",
                   "template": "课程小结", "assets": {"route": "", "image": "", "video": "", "actors": []},
                   "actual": motion_library.audit(scene)})


def compose_pages(deck, rows):
    """Keep every approved slide as editable layers, including its inherited background."""
    if not deck or len(deck["scenes"]) != len(rows):
        raise ValueError("分镜与原稿页数不符，请核对翻页时间。")
    scenes, record = [], []
    for i, (page, row) in enumerate(zip(deck["scenes"], rows), 1):
        if row.get("ppt_source_page") != page["ppt_page"]["number"]:
            raise ValueError(f"第 {i} 镜与原稿页码不符，请重新生成逐页分镜。")
        seconds = round(row["end"] - row["start"], 3)
        scene = ppt_design.rekey(page, seconds)
        # Keep original animation groups intact. Anchor independently animated labels to speech.
        for layer in scene["layers"]:
            if (layer["type"] != "text" or layer.get("master_layer") or layer.get("group")
                    or layer.get("keys") or layer.get("changes") or layer.get("template_field") == "title"
                    or layer.get("motion", "none") == "none" or len(layer["text"].strip()) < 2):
                continue
            cue = motion_sync.find_anchor(row.get("cues", []), layer["text"], row["start"], row["end"])
            if cue and cue[0] - row["start"] < layer["end"] - .4:
                layer["start"] = max(0, round(cue[0] - row["start"] - .15, 3))
        scenes.append(scene)
        record.append({"scene": scene_schema.describe(row, i).record(), "program": "原页动效",
                       "template": deck["name"], "ppt": {**page["ppt_page"], "mode": "pages"},
                       "assets": {"route": "ppt", "image": "", "video": "", "actors": []},
                       "actual": motion_library.audit(scene)})
    return scenes, record


def compose(state, rows, project, index, *, master, chapter, style, tabletop, deck=None):
    if ppt_course.by_page(state):
        return compose_pages(deck, rows)
    grain = m.shot_granularity(state)
    paragraph = grain in ("logic", "paragraph")
    routed = scene_routing.enabled(state)
    library = scene_library.Library()
    roles = state["drafts"]["roles"]
    approved = motion_assets.approved_groups(index) if casting.policy(state)["library"] else {}
    routes = roles.get("media", {}).get("routes", [])
    videos = visual_assets.footage(state, index)
    scenes, record = [], []
    resolved = [(dict(row), image) for row, image in asset_library.resolve(state, rows, index, tabletop=tabletop)]
    if routed:
        scene_continuity.prepare(resolved, routes, paths=not deck)
    continuity = scene_continuity.Sequence()
    for i, (row, image) in enumerate(resolved):
        if paragraph:
            row = {**row, "shot_granularity": grain}
            if grain == "logic" and row.get("visual_spoken"):
                row["spoken"] = row["visual_spoken"]
        software = scene_routing.is_software(row)
        source = rows[i] if routed else row
        if grain == "logic" and row.get("visual_spoken"):
            source = {**source, "spoken": row["visual_spoken"]}
        if software:
            source = {**source, "screenshot_asset": image["asset"] if image else ""}
        schema = scene_schema.describe(source, i+1)
        route = routes[i] if i < len(routes) else {}
        if row.get("directed", {}).get("kind") in ("interaction", "columns", "bars"):
            route = {}
        if software:
            route = {"source": "screenshot" if image else "operation"}
        video = route.get("asset") if route.get("source") == "video" else None
        if video:
            if video not in videos:
                raise ValueError(f"第 {i+1} 镜的视频不可用，请重新确认素材")
            # Reserve the same area as an illustration, then use the existing
            # synchronized video track. Never put the clip in an image element.
            image = {"name": videos[video]["title"], "asset": video, "usage": "scene", "kind": "video"}
        if not image and route.get("source") in ("icon", "svg"):
            row = {**row, "vector": route["key"]}
        shot_style = None if deck else (mg_styles.STYLES.get(row.get("mg_style")) or style)
        mode = deck["ppt_style"]["mode"] if deck else ""
        template = library.choose(schema, row, free=master is None or mode == "content", tabletop=tabletop, style=shot_style,
                                  ratio=project["ratio"], image=image, background=project.get("background"))
        seconds = round(schema.end-schema.start, 3)
        anchor = round(min(max(0, row["anchor"]-schema.start), seconds-.02), 3)
        saved = motion_assets.match(row, approved) if template.allow_saved else None
        reference = {}
        program = template.stage or template.component or "layout"
        if deck:
            same = bool(deck.get("ppt_origin") in state.get("refs", []) and deck.get("ppt_origin") in index)
            slide, phase = ppt_design.choose(deck, schema, len(rows), same)
            result, program = ppt_design.compile_shot(slide, phase, mode, row, schema, project["ratio"], template,
                same_source=same, derived=phase == "closing" and deck["ppt_style"]["closing"] == -1,
                image=image, approved=saved, anchor=anchor, prop_state=library.prop)
            reference = {"ppt": {**slide["ppt_page"], "phase": phase, "mode": mode}}
        else:
            result = motion_layout.compose(row, master, image, project["ratio"], seconds, anchor,
                                           chapter=chapter, background=project.get("background"), approved=saved,
                                           style=shot_style, tabletop=tabletop and not shot_style,
                                           opening=i == 0 and len(rows)>1, closing=i == len(rows)-1 and len(rows)>1,
                                           scene_template=template, prop_state=library.prop)
        if video:
            placeholder = next((p for p in result["layers"] if p.get("asset") == video), None)
            if not placeholder:
                raise ValueError(f"第 {i+1} 镜没有可用的视频位置")
            result["layers"].remove(placeholder)
            if "mg" in result:
                result["mg"]["layers"] = [key for key in result["mg"]["layers"] if key != placeholder["id"]]
            result.update(asset=video, fit="contain", offset=0,
                          media_frame={k: placeholder[k] for k in ("x", "y", "w", "h")})
        motion_library.sync_keywords(result, row)
        if not deck and (style or tabletop or master is None):
            readable_scene(result, project["ratio"], dissolve=bool(
                i and not video and not scenes[-1].get("asset") and result["duration"] >= 1.15))
        if paragraph:
            result["start"] = schema.start
            motion_sync.bound_scene(result, row)
        if routed and not deck and not template.stage:
            program = next((g["motion_component"] for g in result.get("groups", ())
                            if g.get("motion_component")), program)
        visual_directions.check_scene(row, result, i+1)
        library.remember(template, executed=program)
        link = continuity.connect(row, result, program, scenes[-1] if scenes else None, library.prop) if routed else {}
        scenes.append(result)
        record.append({"scene": schema.record(), "template": template.name,
                       **({"requested": row["directed"]["kind"]} if row.get("directed") else {}),
                       **({"continuity": link} if link else {}),
                       "style": (shot_style or {}).get("id", ""), "program": program, **reference,
                       "motion_family": scene_library.family(program),
                       "assets": {"route": route.get("source", ""), "image": image["asset"] if image and not video else "",
                                  "video": video or "",
                                  "actors": [{"role": a["role"], "asset": a["character"], "rig": a["rig_id"],
                                              "beats": a["performance"]["beats"]} for a in row.get("performers", [])]},
                       "actual": motion_library.audit(result)})
    if grain != "logic" and not deck and (style or tabletop or master is None):
        add_ending(scenes, record, rows, state["drafts"].get("timing", {}), project, style, tabletop,
                   paragraph=paragraph)
    return scenes, record
