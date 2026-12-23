"""Non-modal, project-scoped reviews shared by production chat and the editor."""
from copy import deepcopy
import re

import asset_library
import character_art
import character_quality
import mg_specs
import model as m
import scene_routing
import visual_directions as directions


REMAKE = re.compile(r"(?:重[做画绘]|重新(?:生成|设计|画|绘制|做)|换(?:个|一个|成)|再生成|再画).{0,24}(?:形象|人物|角色|小人|造型|外观)"
                    r"|(?:形象|人物|角色|小人|造型|外观).{0,20}(?:重画|重做|换成|重新(?:生成|设计|画|绘制|做)|再生成)")
CONTROLS = {"visual-apply", "visual-cancel", "portrait-keep", "portrait-use", "portrait-again", "portrait-pick"}


def card(state, kind, text, **details):
    state["visual_review"] = {"id": m.uid(), "type": kind, "detail": text, **details}
    return {"text": text}


def ready(state, text, project=None, base=None):
    state.pop("visual_review", None)
    state.pop("_portrait", None)
    if project is None:
        return {"text": text}
    return {"text": text, "artifact": {"kind": "applied-edit", "summary": text},
            "_candidate": {"project": project, "base": base}}


def review(state, rules, rows, issues=(), *, active=False):
    affected = [{"shot": i, "label": directions.LABELS[row["directed"]["kind"]]}
                for i, row in enumerate(rows, 1) if row.get("directed")]
    return card(state, "direction", " ".join(issues) if issues else
                "已定位需要修改的镜头。确认后应用，保留当前配音和字幕。",
                rules=rules, affected=affected, blocked=bool(issues), active=active)


def actor_issues(rows, roles):
    issues = []
    for n, row in enumerate(rows, 1):
        if row.get("directed", {}).get("kind") != "interaction":
            continue
        actors = row.get("narrative_cast") or []
        if len(actors) != 2:
            issues.append(f"第{n}镜缺少双方角色。")
        for actor in actors:
            name = actor["role"]
            issue = roles.get("art_failures", {}).get(name)
            if issue:
                reason = issue["detail"].split("，当前镜头使用图解")[0]
                issues.append(f"第{n}镜的{name}未通过复检。{reason}")
    return list(dict.fromkeys(issues))


def check_stage(state):
    rules = directions.requirements(state)
    rows = state.get("drafts", {}).get("storyboard", {}).get("shots", [])
    if not rules or not rows or state.get("visual_review"):
        return
    issues = directions.plan(state, deepcopy(rows))
    if (state.get("ppt_binding") or {}).get("mode") == "pages":
        issues.append("逐页讲解保留原页画面。请改用内容重排或撤回本次画面要求。")
    if state.get("stage") == "roles":
        issues.extend(actor_issues(rows, state["drafts"].get("roles", {})))
    if issues:
        return review(state, rules, rows, issues, active=True)


def portrait(state, project, index, request, name, report, on_visual, base):
    """Keep the live rig intact while validating the candidate, including actual scene contacts."""
    roles = state.get("drafts", {}).get("roles", {})
    choices = {k: v for k, v in roles.get("rigs", {}).items() if v.get("preview") and v.get("look", {}).get("mesh")}
    if not name:
        matches = [k for k in choices if k in request] or list(choices)
        if not matches:
            return card(state, "portrait", "尚无可替换的分层角色，请先准备角色素材。", request=request)
        if len(matches) > 1:
            return card(state, "pick", "选择要重新生成的角色，其他角色保持原样。", names=matches, request=request)
        name = matches[0]
    if name not in choices:
        raise ValueError("当前角色已变更，请重新指定。")
    old = choices[name]
    style = state.get("style_brief") or state.get("guided_course", {}).get("style_brief", "")
    report("正在绘制新形象并检查关节与动作")
    try:
        art = character_art.generate(name, old.get("personality", "自然"), request, style, progress=report)
        checks = art["checks"]
        if checks.get("version") != character_quality.VERSION or not checks.get("trial"):
            raise ValueError("新形象未通过骨骼与试动作检查。")
        look, preview, assets = character_art.register(name, art, index)
        if preview == old["preview"]:
            raise ValueError("生成结果和原形象相同，请补充新的外观描述。")
        candidate = {"id": old["id"], "source": "", "personality": old.get("personality", "自然"),
                     "look": look, "preview": preview, "checks": checks}
        if state["stage"] == "edit":
            import timeline_ops
            report("正在复检原镜头的动作和道具接触")
            timeline_ops.replace_character_art(project, old, candidate, deepcopy(roles.get("composition", [])), index)
        on_visual(assets)
    except (ValueError, OSError, KeyError, ImportError, TypeError) as exc:
        reason = str(exc) if isinstance(exc, ValueError) else "请检查生图服务和素材。"
        state.pop("_portrait", None)
        return card(state, "portrait", "新形象复检未完成，仍保留原形象。" + reason[:200],
                    request=request, name=name, old=old["preview"])
    state["_portrait"] = {"design": candidate, "base": base}
    return card(state, "portrait", f"{name}的新形象已通过骨骼和试动作复检。选定后才会替换。",
                name=name, old=old["preview"], new=preview, request=request)


def adopt(state, pending, project, index, base):
    stored = state.get("_portrait") or {}
    roles = state["drafts"]["roles"]
    name = pending["name"]
    old = roles["rigs"].get(name, {})
    new = stored.get("design", {})
    if (not new or old.get("id") != new["id"] or old.get("preview") != pending.get("old")
            or new["preview"] != pending.get("new") or stored.get("base") not in (None, base)
            or new["preview"] not in index or any(p["asset"] not in index for p in new["look"]["images"].values())):
        raise ValueError("工程或角色素材已更新，请重新生成并复检。")
    updated = None
    if state["stage"] == "edit":
        import timeline_ops
        updated = timeline_ops.replace_character_art(project, old, new, roles.get("composition", []), index)
    roles["rigs"][name] = new
    roles.setdefault("cast", {})[name] = "__new__"
    roles.get("art_failures", {}).pop(name, None)
    return ready(state, f"已替换{name}的形象，同一角色沿用原有动作。", updated, base)


def apply_rules(state, rules, project, index, templates, report, on_visual, base):
    import production as flow
    work = deepcopy(state)
    work["visual_requirements"] = rules
    rows = work["drafts"]["storyboard"]["shots"]
    problems = asset_library.route_scenes(work, rows, index)
    if (work.get("ppt_binding") or {}).get("mode") == "pages" and rules:
        problems.append("逐页模式保留原页构图，请改用内容重排后再指定镜头。")
    active = bool(state.get("visual_review", {}).get("active"))
    if problems:
        return review(state, rules, rows, problems, active=active)
    stage = work["stage"]
    updated = None
    if stage in ("roles", "edit"):
        roles = work["drafts"].setdefault("roles", {})
        profiles = asset_library.profiles_for(work, index)
        actors = scene_routing.character_rows(work, rows)
        roles["direction"] = asset_library.prepare_roles(work, actors, profiles)
        if any(row.get("directed", {}).get("kind") == "interaction" for row in actors):
            added = asset_library.prepare_character_art(work, actors, index, profiles, roles["direction"],
                                                        lambda step, detail=None: report(detail or "正在复检人物"), retry=True)
            if problems := actor_issues(rows, roles):
                return review(state, rules, rows, problems, active=active)
            on_visual(added)
    if stage == "edit":
        report("正在核对指定镜头的实际构图和动作")
        original = state["drafts"]["storyboard"]["shots"]
        targets = [i for i, row in enumerate(rows) if row.get("directed") != original[i].get("directed")]
        if not targets:
            state["visual_requirements"] = rules
            return ready(state, "这些镜头已满足当前要求。")
        result = flow.assemble(work, project, templates, index)
        updated = deepcopy(project)
        # Only replace approved shots. Other scenes, voice and caption edits stay intact.
        old_records = state["drafts"]["roles"].get("composition", [])
        for i, record in enumerate(old_records):
            if i not in targets and i < len(roles["composition"]):
                roles["composition"][i] = record
        if len(result["scenes"]) != len(project["scenes"]):
            raise directions.Unmet("镜头数量已变化，请先核对时间线。")
        for i in targets:
            prior, shot = project["scenes"][i], result["scenes"][i]
            if (prior.get("locked") or prior.get("start") != shot.get("start")
                    or prior["duration"] != shot["duration"]):
                raise directions.Unmet(f"第{i+1}镜已锁定或时长已变，请先核对时间线。")
            shot["id"] = prior["id"]
            for key in ("caption_style", "transition"):
                if key in prior:
                    shot[key] = prior[key]
            updated["scenes"][i] = shot
        updated = m.normalize_project(updated, index)
    state.update(drafts=work["drafts"], visual_requirements=rules)
    return ready(state, "画面要求已应用，可以从当前步骤继续。", updated, base)


def handle(state, project, message, index, templates, report, on_visual, base):
    action = message.get("action")
    pending = state.get("visual_review") or {}
    text = message["text"].strip()
    if action in CONTROLS:
        if not pending or pending["id"] != message.get("source"):
            raise ValueError("这张卡片已过期，请使用当前的确认卡片。")
    elif pending and action:
        return {"text": "请先处理当前画面要求，已保留进度。"}
    elif action not in (None, "", "confirm-requirements", "edit-video", "portrait-generate"):
        return None
    if pending and not action:
        if re.fullmatch(r"撤回(?:这次)?要求|取消(?:这次修改|本次要求)?[。！]?", text):
            action = "visual-cancel"
        elif pending["type"] == "portrait":
            if re.fullmatch(r"(?:保留|用|选)(?:原|旧)(?:的|形象)?[。！]?", text):
                action = "portrait-keep"
            elif re.fullmatch(r"(?:使用|换成|用|选)新(?:的|形象)?[。！]?", text):
                action = "portrait-use"
            elif re.search("重画|再画|换成|改成|重新生成|再生成", text):
                action = "portrait-again"
    if action in ("visual-cancel", "portrait-keep"):
        if action == "portrait-keep" and pending.get("type") != "portrait":
            raise ValueError("请选择当前卡片中的选项。")
        if pending.get("active"):
            return apply_rules(state, [], project, index, templates, report, on_visual, base)
        return ready(state, "已保留原形象和原有进度。" if action == "portrait-keep" else "已取消本次修改，保留原有进度。")
    if action == "portrait-use":
        if not pending.get("new"):
            raise ValueError("请先生成并完成复检。")
        return adopt(state, pending, project, index, base)
    if action == "portrait-pick":
        if pending.get("type") != "pick" or text not in pending["names"]:
            raise ValueError("请选择卡片中的角色。")
        return portrait(state, project, index, pending["request"], text, report, on_visual, base)
    if action == "portrait-again":
        if pending.get("type") != "portrait":
            raise ValueError("请先选择角色。")
        request = pending["request"] if message.get("action") else text
        return portrait(state, project, index, request, pending.get("name"), report, on_visual, base)
    if pending and pending["type"] != "direction":
        return {"text": "请先选择角色形象，或在对话中补充重画要求。"}
    known = state.get("drafts", {}).get("roles", {}).get("rigs", {})
    by_name = any(name in text for name in known) and re.search("重画|重做|换成|重新生成|重新绘制|再画", text)
    if action == "portrait-generate" or (not pending and (REMAKE.search(text) or by_name) and
            not re.search("不要|不需要|不用|不必", text) and state.get("drafts", {}).get("roles")):
        return portrait(state, project, index, text, "", report, on_visual, base)
    if action == "visual-apply":
        if pending.get("base", base) != base:
            raise ValueError("时间线已变化，请撤回本次要求并重新指定镜头。")
        try:
            return apply_rules(state, pending["rules"], project, index, templates, report, on_visual, base)
        except directions.Unmet as exc:
            pending.update(blocked=True, detail=str(exc))
            return {"text": str(exc)}
    changes = directions.parse(text)
    rules = pending.get("rules", directions.requirements(state))
    if pending and not changes:
        target = directions.SHOT.search(text)
        point_text = directions.SHOT.sub("", text).strip(" ：:，,。")
        data = mg_specs.from_points([p.strip() for p in re.split("[，,。；、]", point_text) if p.strip()], point_text)
        charts = [r for r in rules if r["kind"] in ("columns", "bars")]
        if target and len(rules) == 1:
            changes = [{**rules[0], "shot": directions.number(target[1]), "topic": "",
                        **({"data": data} if data and charts else {})}]
            rules = []
        elif data and len(charts) == 1:
            changes = [{**charts[0], "data": data}]
        else:
            return {"text": "当前要求仍待处理，请补充镜号、人物或数据，也可以撤回本次要求。"}
    if not changes:
        return None
    if pending and pending.get("blocked") and len(rules) == 1 and len(changes) == 1:
        rules = []
    rules = directions.merge(rules, changes)
    rows = deepcopy(state.get("drafts", {}).get("storyboard", {}).get("shots", []))
    if rows:
        problems = directions.plan({**state, "visual_requirements": rules}, rows)
        reply = review(state, rules, rows, problems, active=bool(pending.get("active")))
        state["visual_review"]["base"] = base
        return reply
    state["visual_requirements"] = rules
    if action == "confirm-requirements" or re.search("微课|做.*视频|生成.*分镜|口播稿|生成视频|配音|字幕|做.*动画", text):
        return None
    return {"text": "已记下画面要求。分镜完成时会核对镜头、数据和角色，再继续制作。"}
