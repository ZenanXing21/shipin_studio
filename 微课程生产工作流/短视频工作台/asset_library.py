"""Project-scoped asset resolution shared by planning, approval and composition."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from functools import partial
from pathlib import Path

import casting
import character_art
import character_cutout
import character_motion
import character_quality
import character_skills
import model as m
import providers
import scene_routing
import scene_continuity
import storyboard_visuals
import visual_assets
import visual_directions
import visual_outline


SCREENSHOT_GENERIC = {"界面", "功能", "操作", "页面", "示例", "软件", "素材", "图片", "screen", "ui"}


def screenshots(state, index, explicit=()):
    allow_library = casting.policy(state)["library"]
    refs = set(state.get("refs", ()))
    result = {}
    for asset, item in index.items():
        if not (asset in refs or (allow_library or asset in explicit) and m.in_library(item)):
            continue
        if not visual_assets.is_screenshot_source(item):
            continue
        names = [Path(item["title"]).stem, *visual_assets.asset_labels(item),
                 *(Path(place["name"]).stem for place in item.get("placements", ()))]
        if (not any(visual_assets.SCREENSHOT_NAME.search(name) for name in names)
                and "screenshot" not in (item.get("type"), item.get("visual_kind"), item.get("usage"))):
            continue
        terms = {visual_assets.name_key(visual_assets.SCREENSHOT_NAME.sub("", name)) for name in names}
        result[asset] = {term for term in terms if len(term) >= 2 and term not in SCREENSHOT_GENERIC}
    return result


def match_screenshot(row, catalog, refs, *, single_shot=False):
    spec = row.get("shot_spec") or {}
    if not scene_routing.is_software(row):
        return ""
    selected = row.get("screenshot_ref")
    if selected:
        return selected if selected in catalog else ""
    names = [row.get("title", ""), *row.get("keywords", ()),
             *(item["label"] for item in spec.get("items", ()))]
    terms = {visual_assets.name_key(name) for name in names}
    terms = {term for term in terms if len(term) >= 2 and term not in SCREENSHOT_GENERIC}
    matches = []
    for asset, labels in catalog.items():
        strength = max((min(len(term), len(label)) for term in terms for label in labels
                        if term in label or label in term), default=0)
        if strength:
            matches.append((strength, asset in refs, asset))
    matches.sort(reverse=True)
    if matches and (len(matches) == 1 or matches[0][:2] != matches[1][:2]):
        return matches[0][-1]
    if single_shot and len(attached := refs & catalog.keys()) == 1:
        return next(iter(attached))
    return ""


def route_scenes(state, rows, index, positions=None):
    issues = visual_directions.plan(state, rows, positions)
    routed = scene_routing.enabled(state)
    software = [row for row in rows if scene_routing.is_software(row)]
    selected = {row["screenshot_ref"] for row in software if row.get("screenshot_ref")}
    catalog = screenshots(state, index, selected) if software else {}
    refs = set(state.get("refs", ()))
    automatic = catalog if casting.policy(state)["library"] else {key: catalog[key] for key in refs & catalog.keys()}
    positions = range(len(rows)) if positions is None else positions
    for position, row in zip(positions, rows):
        choices = catalog if row.get("screenshot_ref") else automatic
        if screenshot := match_screenshot(row, choices, refs, single_shot=len(software) == 1):
            row["screenshot_asset"] = screenshot
        else:
            row.pop("screenshot_asset", None)
        if routed or row.get("directed"):
            row["id"] = row.get("id") or f"{state['id']}-shot-{position + 1}"
            row["screen_type"] = scene_routing.route(row)
        else:
            row.pop("screen_type", None)
            row.pop("continuity", None)
    if routed:
        scene_continuity.plan(rows)
    return issues


def profiles_for(state, index):
    policy = casting.policy(state)
    return (character_skills.index_profiles(index, state.get("refs") or ())
            if policy["actors"] and policy["library"] else {})


def prepare_roles(state, rows, profiles):
    policy = casting.policy(state)
    for row in rows:
        casting.clean(row, policy, profiles, state=state)
        if not policy["actors"] and row.get("directed", {}).get("kind") != "interaction":
            continue
        character_skills.bind(row, profiles)
        if not row.get("narrative"):
            row.pop("narrative_cast", None)
            continue
        actors = row.get("narrative_cast")
        if not actors or any(a.get("character") and a["character"] not in profiles for a in actors):
            row["narrative_cast"] = character_skills.narrative_cast(row, profiles, {})
    options = casting.choices(rows, profiles, state.get("refs", []))
    roles = state["drafts"].setdefault("roles", {})
    if (scene_routing.enabled(state) and m.shot_granularity(state) == "logic"
            or any(row.get("directed", {}).get("kind") == "interaction" for row in rows)):
        # A speaking role inferred from a story still needs real artwork.
        # Without an approved rig, the scene falls back to its visual logic.
        roles["art_mode"] = "image"
    if roles.get("art_mode") == "image":
        return options
    # Generate an unbound design once for this film, even before the first
    # composition. Never publish or register it as a library item here.
    designs = state["drafts"].setdefault("roles", {}).setdefault("rigs", {})
    selections = state["drafts"]["roles"].get("cast", {})
    for row in rows:
        for actor in row.get("narrative_cast", []):
            name = actor["role"]
            if options[name]["candidates"] and selections.get(name) != "__new__":
                continue
            saved = designs.get(name, {})
            if saved and not saved.get("source") and (
                not actor.get("design") or casting.usable_generated_look(saved.get("look"))
            ):
                continue
            if look := casting.design(actor, state.get("id", state.get("brief", ""))):
                designs[name] = {"id": m.uid(), "source": "", "personality": actor["personality"], "look": look}
    return options


def prepare_character_art(state, rows, index, profiles, options, report, *, retry=False, regenerate=""):
    """Prepare one image rig per used role and reuse its pieces across shots."""
    roles = state["drafts"]["roles"]
    roles["art_mode"] = "image"
    designs = roles.setdefault("rigs", {})
    failures = roles.setdefault("art_failures", {})
    selected = roles.get("cast", {})
    pending, completed = {}, set()
    style = state.get("style_brief") or (state.get("guided_course") or {}).get("style_brief") or ""
    def progress(name, detail):
        report(1, f"{name} · {detail}")
    for row in rows:
        for actor in row.get("narrative_cast", []):
            name = actor["role"]
            if name in completed:
                continue
            completed.add(name)
            notify = partial(progress, name)
            direction = options.get(name, {})
            key = selected.get(name) or direction.get("selected") or actor["character"]
            if direction.get("ask") and name not in selected:
                continue
            key = "" if key == "__new__" else key
            profile = profiles.get(key, {})
            preset = profile.get("rig_look") or {}
            texture = preset.get("mesh", {}).get("asset")
            if preset and not texture:
                failures.pop(name, None)
                continue
            source = texture or profile.get("asset") or (key if index.get(key, {}).get("kind") == "图片" else "")
            original = index.get(source, {})
            reference = Path(original["path"]) if original.get("path") else None
            reference_hash = original.get("sha256")
            if reference and reference.is_file() and not reference_hash:
                reference_hash = m.file_sha256(reference)
            saved = designs.get(name, {})
            look = saved.get("look", {})
            existing = index.get(look.get("mesh", {}).get("asset"), {})
            identity = {"source": key, "personality": actor["personality"]}
            if source:
                identity.update(reference=source, reference_sha256=reference_hash)
            if (name != regenerate and saved.get("source") == key and look.get("form") == "cutout"
                    and (not source or reference_hash and saved.get("reference") == source
                         and saved.get("reference_sha256") == reference_hash and look.get("source_pose") is True)
                    and existing.get("path") and Path(existing["path"]).is_file() and character_motion.drawable(look)
                    and all(index.get(part["asset"],{}).get("path") and Path(index[part["asset"]]["path"]).is_file()
                            for part in look["images"].values())):
                if (look.get("binding_version") != character_cutout.BINDING_VERSION
                        or saved.get("checks",{}).get("version") != character_quality.VERSION):
                    rebind = partial(character_art.verify_saved, Path(existing["path"]), look["joints"],
                                     progress=notify)
                    pending[name] = ({**identity, "id": saved["id"]}, rebind)
                else:
                    failures.pop(name, None)
                continue
            if not retry and failures.get(name, {}).get("source") == key:
                continue
            if texture and reference and reference_hash:
                # Library cutouts use coordinates relative to their exact
                # saved texture. Test it without cropping a second time.
                prepare = partial(character_art.verify_saved, reference, preset["joints"], progress=notify)
            elif reference and reference_hash:
                prepare = partial(character_art.bind_reference, reference, progress=notify)
            elif key:
                failures[name] = {"source": key, "blocking":True, "detail": "所选角色原画已不可用。"}
                continue
            elif not providers.capabilities().get("image"):
                failures[name] = {"source": key, "detail": "角色生图未配置，当前镜头使用图解。"}
                continue
            else:
                appearance = actor.get("design", {}).get("appearance", "")
                if row.get("directed", {}).get("kind") == "interaction":
                    explicit = [d["text"] for d in visual_directions.requirements(state)
                                if d["kind"] == "interaction" and name in d.get("roles", [])]
                    appearance = "，".join([*explicit, appearance]).strip("，")
                prepare = partial(character_art.generate, name, actor["personality"], appearance, style, progress=notify)
            pending[name] = ({**identity, "id": profile.get("rig_id") or saved.get("id") or m.uid()}, prepare)
    roles["art_failures"] = failures = {name: detail for name, detail in failures.items() if name in completed}
    if not pending:
        return {}
    added = {}
    report(1, f"正在准备角色原画和骨骼 · 0 / {len(pending)}")
    with ThreadPoolExecutor(max_workers=min(2, len(pending))) as pool:
        jobs = {pool.submit(task): name for name, (_, task) in pending.items()}
        for finished, job in enumerate(as_completed(jobs), 1):
            name = jobs[job]
            identity, _ = pending[name]
            try:
                artwork = job.result()
                look, preview, assets = character_art.register(name, artwork, index)
                designs[name] = {**identity, "look": look, "preview": preview, "checks":artwork["checks"]}
                failures.pop(name, None)
                added.update(assets)
            except (ValueError, OSError, KeyError, TypeError, ImportError) as exc:
                previous = designs.get(name, {})
                verified = (previous.get("source") == identity["source"]
                            and previous.get("preview") in index and Path(index[previous["preview"]]["path"]).is_file()
                            and previous.get("reference_sha256") == identity.get("reference_sha256")
                            and previous.get("checks",{}).get("version") == character_quality.VERSION)
                if not verified:
                    designs.pop(name, None)
                failures[name] = {"source": identity["source"],
                                  "detail": str(exc) if isinstance(exc, ValueError) else "角色部件生成或保存失败"}
                if verified:
                    failures[name]["detail"] += " 已保留通过检查的原角色。"
                else:
                    failures[name].update(blocking=True, issues=getattr(exc, "issues", []))
            report(1, f"正在装配骨骼角色 · {finished} / {len(pending)}")
    return added


def refit_motion(roles, index, fault, report):
    """Correct only the failing performer, preserving the exact approved portrait."""
    design = roles.get("rigs", {}).get(fault.role)
    if not design or not design.get("checks"):
        raise fault
    source = index.get(design["preview"], {}).get("path")
    if not source or not providers.vision_settings():
        raise fault
    try:
        art = character_art.verify_saved(Path(source), None, correction={"动作检查": fault.reason},
                                         progress=lambda detail:report(1,f"{fault.role} · {detail}"))
    except (ValueError,OSError) as exc:
        raise fault from exc
    look,preview,assets = character_art.register(fault.role,art,index)
    design.update(look=look, preview=preview, checks={**art["checks"], "motion_repair":fault.reason})
    return assets


def resolve(state, rows, index, *, tabletop=False):
    rows = [storyboard_visuals.review_copy(row, i) for i, row in enumerate(rows)]
    for number, row in enumerate(rows, 1):
        if visual_outline.needs_plan(row):
            raise ValueError(f"第 {number} 镜缺少可用关键词，请补充本镜主题后再合成。")
    drafts = state["drafts"]
    policy = casting.policy(state)
    profiles = profiles_for(state, index)
    routed = scene_routing.enabled(state)
    actor_rows = scene_routing.character_rows(state, rows)
    options = prepare_roles(state, actor_rows, profiles)
    cast = {key: value["selected"] for key, value in options.items() if value["selected"]}
    cast.update({name: key for name, key in drafts["roles"].get("cast", {}).items()
                 if key == "__new__" or policy["library"] and key in index})
    media = drafts["roles"].get("media", {})
    generated_art = drafts["roles"].get("art_mode") == "image"
    placements = media.get("placements", [None] * len(rows))
    image_overrides = media.get("image_overrides", {})
    assignments = [(row.get("narrative_cast") or []) if not scene_routing.is_software(row)
                   and (not routed or scene_routing.uses_character(row)) else []
                   for row in rows]
    images = []
    for i, row in enumerate(rows):
        if (row.get("directed", {}).get("kind") in ("interaction", "columns", "bars")
                or str(i) in image_overrides and image_overrides[str(i)] is None):
            images.append(None)
            continue
        if scene_routing.is_software(row):
            images.append(visual_assets.screenshot_placement(row, index))
            continue
        role = row["role"]
        image = placements[i] if i < len(placements) else None
        if routed and not scene_routing.uses_character(row):
            images.append({**image, "usage": "scene"} if image and image["asset"] in index else None)
            continue
        if image and (image["asset"] not in index or not policy["library"] and m.in_library(index[image["asset"]])
                      or not policy["actors"] and visual_assets.image_usage(index[image["asset"]]) == "character"):
            image = None
        if role in cast and cast[role] != "__new__" and not profiles.get(cast[role], {}).get("rig_look") and not assignments[i] and (
                not image or not image.get("scene_request") or image["reference"] != cast[role]):
            image = {"name": role, "asset": cast[role]}
        if not image and (selected := profiles.get(row.get("character"))) and selected.get("asset"):
            image = {"name": selected["name"], "asset": selected["asset"]}
        if image:
            if assignments[i] and not image.get("scene_request") and image["asset"] in profiles:
                images.append(None)
                continue
            usage = "character" if image["asset"] in profiles else visual_assets.image_usage(index[image["asset"]])
            if (usage == "character" and not role and not row.get("character") and not assignments[i]
                    and image["asset"] not in state.get("refs", ()) and str(i) not in image_overrides
                    and image.get("status") in ("reuse", "generated")):
                images.append(None)
                continue
            if image.get("scene_request"):
                usage = "scene" if image.get("status") == "adopted" else "character"
            if generated_art and usage == "character":
                usage = "scene"  # An unbound source remains the selected image.
            image = {**image, "usage": usage}
        images.append(image)
    visual_roles = {image["asset"]: (index[image["asset"]], image["usage"]) for image in images
                                      if image and image["usage"] != "scene"
                                      and (tabletop or image["asset"] in profiles or image["usage"] == "character")
                                      and not image.get("scene_request")}
    if not generated_art:
        for actors in assignments:
            for actor in actors:
                selection = profiles.get(cast.get(actor["role"], actor["character"]), {})
                if selection.get("asset") in index:
                    asset = selection["asset"]
                    visual_roles[asset] = (index[asset], "character")
    looks = character_motion.prepare(visual_roles)
    designs = drafts["roles"].setdefault("rigs", {})
    for i, (row, image, actors) in enumerate(zip(rows, images, assignments)):
        if scene_routing.is_software(row):
            yield {**row, "performers": []}, image
            continue
        if image and (look := looks.get(image["asset"])):
            profile = profiles.get(image["asset"], {})
            if form := profile.get("form"):
                look = {**look, "form": form}
            if character_motion.drawable(look):
                image = {**image, "usage": "character", "look": look}
            if profile and image.get("look"):
                chosen = row.get("performance") if row.get("character") == image["asset"] else None
                row = {**row, "character": image["asset"], "performance": character_skills.performance(chosen, row, profile)}
        if actors and not (image and image.get("scene_request")):
            row = {**row, "performers": []}
            for actor in actors:
                key = cast.get(actor["role"], actor["character"])
                profile = profiles.get(key, {})
                if key == "__new__" or not generated_art and key not in profiles:
                    key = ""
                rig = designs.get(actor["role"])
                if generated_art:
                    if profile.get("rig_look") and not profile["rig_look"].get("mesh"):
                        rig = {"id": profile["rig_id"], "look": profile["rig_look"]}
                    elif (not rig or key != rig.get("source") or rig["look"].get("form") != "cutout"
                          or key and not (rig.get("reference") and rig["look"].get("source_pose"))
                          or rig["look"].get("mesh", {}).get("asset") not in index
                          or any(part["asset"] not in index for part in rig["look"]["images"].values())):
                        break
                elif not rig or key != rig.get("source"):
                    look = profile.get("rig_look") or looks.get(profile.get("asset"))
                    if not look and not profile.get("asset"):
                        look = casting.design(actor, state.get("id", state.get("brief", "")))
                    if not look:
                        break
                    rig = designs[actor["role"]] = {"id": profile.get("rig_id") or m.uid(), "source": key, "look": look,
                                                    "personality": actor["personality"]}
                look = rig["look"]
                if (form := profile.get("form")) and look.get("form") not in ("cutout", "sprite"):
                    look = {**look, "form": form}
                if not (character_motion.drawable(look) if key else casting.usable_generated_look(look)):
                    break
                performer = {**actor, "look": look, "rig_id": rig["id"], "character": key,
                             "name": profile.get("name", actor["role"])}
                if key != actor["character"] and profile:
                    personality, tempo = profile.get("personality", "自然"), profile.get("tempo", "neutral")
                    style = character_skills.acting_style(personality, tempo)
                    beats = []
                    for beat in actor["performance"]["beats"]:
                        event = row["narrative"]["actions"][beat["event"]-1]
                        action, face = character_skills.acting_defaults(event, actor["role"], style)
                        beats.append({**beat, "action": action, "face": face})
                    performer.update(name=profile["name"], character=key, personality=personality,
                                     performance={"tempo": tempo, "style": style, "beats": beats})
                row["performers"].append(performer)
            if len(row["performers"]) != len(actors):
                # A partial cast would leave gestures targeting a missing actor.
                casting.clear_actors(row)
        yield row, image
