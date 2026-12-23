"""Project character profiles and the motion vocabulary available to the storyboard planner."""

import re
from pathlib import PurePosixPath

import casting
import character_designs
import model as m
import motion_sync
import narrative
import providers
import visual_assets


ACTIONS = {"approach": "走近", "observe": "观察", "point": "指向", "nod": "点头", "offer": "递交",
           "greet": "招呼", "react": "回应", "present": "展示", "inspect": "查看", "receive": "接取",
           "think": "思考", "write": "书写", "type": "输入", "choose": "选择", "reject": "摇头",
           "pour": "倾倒", "stir": "搅拌", "push": "推开", "lift": "举起", "listen": "倾听",
           "jump": "跳起", "bow": "鞠躬", "wave": "挥手", "tap": "点击", "place": "放下"}
PHYSICAL = {"approach": "走近|走到|走进|进店", "point": "指向|指着|伸手指", "nod": "点头",
            "offer": "递给|递过来|递过去", "receive": "接住|接过|接取",
            "pour": "倒入|注入|倾倒", "stir": "搅拌|搅动|调制|摇匀", "push": "推开|推动|推门",
            "lift": "举起|拿起|抬起|拿出", "listen": "倾听|侧耳", "jump": "跳起|跳了起来",
            "bow": "弯腰|鞠躬", "wave": "挥手|招手", "tap": "点击|按下|点选", "place": "放下|放到|摆好"}
EFFECTS = {"highlight": "聚焦", "spark": "短促星光", "trace": "描边提示", "pulse": "反馈波纹", "check": "确认标记"}
FACES = {"curious": "好奇", "focused": "专注", "smile": "微笑", "affirm": "确认", "surprised": "惊讶", "neutral": "平静"}
TEMPOS = {"calm": "舒缓", "neutral": "自然", "snappy": "利落"}
SECTIONS = {"描述": "description", "适用场景": "description", "角色设定": "personality", "人设": "personality",
            "性格": "personality", "外观": "appearance", "动作风格": "motion_style", "动作": "motion_style",
            "特效": "effect_style", "特效风格": "effect_style", "参考图": "image", "角色": "name"}
FIELDS = {"name", "description", "personality", "appearance", "motion_style", "effect_style", "image", "form", "tempo"}


def locations(item):
    if placements := item.get("placements"):
        return [(place["directory"] or "", place["name"]) for place in placements]
    return [(path, item["title"]) for path in (item.get("directories") or [""])]


def read_profile(path):
    try:
        with path.open("rb") as file:
            raw = file.read(24_576).decode("utf-8-sig", errors="replace")
    except OSError:
        return {}
    content, header = raw, ""
    if front := re.match(r"\A---\s*\n(.*?)\n---[ \t]*\r?\n", content, re.S):
        header, content = front[1], content[front.end():]
    fields = {}
    for key, value in re.findall(r"(?m)^([\w-]+)[ \t]*[：:][ \t]*(.+)$", header):
        key = SECTIONS.get(key, key.replace("-", "_"))
        if key in FIELDS:
            fields[key] = value.strip().strip('"\'')[:260]
    for part in re.finditer(r"(?ms)^#{2,4}\s*([^\n]+)\n(.*?)(?=^#{1,4}\s|\Z)", content):
        heading, value = part[1].strip(), part[2].strip()
        if value and (key := SECTIONS.get(heading)):
            fields.setdefault(key, " ".join(value.split())[:260])
    if "name" not in fields and (title := re.search(r"(?m)^#\s+(.+)$", content)):
        label = title[1].strip()
        if label.casefold() not in {"skill.md", "soul.md", "人物设定", "人设"}:
            fields["name"] = label[:80]
    return fields


def index_profiles(index, refs=()):
    profiles = {}
    visible = {key: item for key, item in index.items() if m.in_library(item)}
    # References first, then the retained revision when both library
    # variants share one role. Never promote a temporary upload here.
    preferred = {ref: i for i, ref in enumerate(refs) if isinstance(ref, str)}
    visible = dict(sorted(visible.items(), key=lambda pair: (
        preferred.get(pair[0], len(preferred)), "_v2" not in pair[1].get("title", "").lower())))
    pictures = {key: item for key, item in visible.items() if item.get("kind") == "图片"}
    by_location = {}
    for key, item in pictures.items():
        for directory, filename in locations(item):
            by_location.setdefault((directory, filename.casefold()), []).append(key)
        if visual_assets.image_usage(item) == "character":
            profiles[key] = image_profile(key, item)
    # A character explicitly saved from the timeline is already articulated.
    # Reuse its design but let the new scene supply the action track.
    import motion_assets
    for key, item in visible.items():
        if item.get("kind") != motion_assets.KIND or not item.get("path"):
            continue
        try:
            groups = motion_assets.load(key, index)["scenes"][0]["groups"]
        except (ValueError, TypeError, KeyError, OSError, IndexError):
            continue
        if len(groups) == 1 and (rig := groups[0].get("rig")):
            profiles[key] = {"id": key, "name": rig["role"], "description": item["title"],
                             "source": item["title"], "tempo": rig["tempo"], "form": rig["look"]["form"],
                             "rig_look": rig["look"], "rig_id": groups[0]["rig_id"]}
    manifests = []
    for item in visible.values():
        if item.get("kind") == "文档" and item.get("path"):
            manifests.extend((filename, directory, item) for directory, filename in locations(item)
                             if filename.casefold() in ("soul.md", "skill.md"))
    for filename, directory, item in sorted(manifests, key=lambda row: row[0].casefold() == "skill.md"):
        fields = read_profile(item["path"])
        image = fields.pop("image", "").removeprefix("./")
        if link := re.fullmatch(r"!?\[[^\]]+\]\(([^)]+)\)", image):
            image = link[1].removeprefix("./")
        if image in pictures:
            choices = [image]
        elif image and not PurePosixPath(image).is_absolute() and ".." not in PurePosixPath(image).parts:
            location = PurePosixPath(directory, image)
            folder = "" if location.parent == PurePosixPath(".") else str(location.parent)
            choices = by_location.get((folder, location.name.casefold()), ())
        elif not image:
            choices = list(dict.fromkeys(key for (folder, _), ids in by_location.items()
                                         if folder == directory for key in ids))
        else:
            choices = ()
        if len(choices) != 1:
            continue
        key = choices[0]
        base = profiles.get(key) or image_profile(key, pictures[key])
        if fields.get("form") not in character_designs.FORMS | {"human", "mascot"}:
            fields.pop("form", None)
        if fields.get("tempo") not in TEMPOS:
            fields.pop("tempo", None)
        profile = {**base, **fields, "name": (fields.get("name") or base["name"])[:80]}
        path = "/".join(filter(None, (directory, filename)))
        profile["documents"] = [*base.get("documents", []), path]
        profiles[key] = profile
    return profiles


def image_profile(key, item):
    tags = visual_assets.asset_labels(item)
    design = character_designs.identify(item)
    stem = PurePosixPath(item["title"]).stem
    if design:
        tags = list(dict.fromkeys([design["name"], stem, *tags]))
    return {"id": key, "asset": key, "tempo": "neutral", **design,
            "name": item.get("role_name") or design.get("name") or stem,
            "description": " · ".join(tags[:6]), "tags": tags, "source": item["title"]}


def skill_index(profiles):
    lines = ["# 人物索引", "", "按分镜的角色和动作调用人物资产。", ""]
    for profile in profiles.values():
        lines.extend(("## " + profile["name"], ""))
        for key, label in (("description", "用途"), ("personality", "人设"), ("appearance", "外观"),
                           ("motion_style", "动作风格"), ("effect_style", "特效"), ("source", "参考素材")):
            if profile.get(key):
                lines.append(f"- {label}：{profile[key]}")
        if profile.get("documents"):
            lines.append("- 设定文件：" + "、".join(profile["documents"]))
        lines.append("")
    return "\n".join(lines)


def matching_profile(name, profiles):
    label = visual_assets.name_key(name)
    if not label:
        return None
    exact = next((key for key, profile in profiles.items() if any(label == visual_assets.name_key(value)
                  for value in (profile["name"], *profile.get("tags", ())))), None)
    if exact:
        return exact
    if form := character_designs.identify({"title": name}).get("form"):
        return next((k for k, p in profiles.items() if p.get("form") == form and p.get("asset")), None)
    return None


def bind(row, profiles, *, tabletop=False):
    import visual_outline
    visual_outline.ground_analogy(row)
    selected = row.get("character")
    key = selected if selected in profiles else matching_profile(row.get("role", ""), profiles)
    if key in profiles:
        row["character"] = key
        if not row.get("role"):
            row["role"] = profiles[key]["name"]
    else:
        row.pop("character", None)
        row.pop("performance", None)
    if not row.get("narrative"):
        if story := (narrative.retail_story(row.get("interaction"), row.get("spoken", ""))
                     or narrative.dialogue(row) or narrative.from_actor(row)):
            row["narrative"] = story
            row.pop("narrative_cast", None)
    casting.ground_roles(row, profiles)


def performance(value, row, profile=None):
    value = value if isinstance(value, dict) else {}
    tempo = value.get("tempo")
    tempo = tempo if isinstance(tempo, str) and tempo in TEMPOS else (profile or {}).get("tempo", "neutral")
    raw = value.get("beats")
    narrative = motion_sync.spoken_text(row.get("spoken", ""))
    beats = {}
    for item in raw[:8] if isinstance(raw, list) else (value,):
        if not isinstance(item, dict):
            continue
        action, effect = item.get("action"), item.get("effect")
        quote = visual_assets.clean(item.get("quote"), 60)
        offset = narrative.find(motion_sync.spoken_text(quote)) if quote else -1
        if not isinstance(action, str) or action not in ACTIONS or offset < 0:
            continue
        effect = effect if isinstance(effect, str) and effect in EFFECTS else ""
        beat = {"action": action, "effect": effect, "quote": quote}
        if face := text_id(item.get("face"), FACES):
            beat["face"] = face
        beats.setdefault((offset, action), beat)
    style = acting_style((profile or {}).get("personality", ""), tempo)
    return {"tempo": tempo, "style": style, "beats": [value for _, value in sorted(beats.items())]}


def acting_style(personality, tempo):
    if re.search(r"活泼|外向|热情|俏皮", personality):
        return "lively"
    if re.search(r"专注|沉稳|谨慎|克制|耐心|内敛", personality) or tempo == "calm":
        return "measured"
    return "warm" if re.search(r"亲切|温和|友好", personality) else "natural"


def acting_defaults(event, role, style):
    initiating = event["actor"] == role
    gesture, reaction = {
        "arrive": ("approach", "observe"), "inspect": ("inspect", "observe"), "request": ("present", "observe"),
        "acknowledge": ("nod", "observe"), "handoff": ("offer", "receive"), "demonstrate": ("present", "observe"),
        "react": ("react", "observe"), "other": ("observe", "observe"),
        "think": ("think", "observe"), "write": ("write", "inspect"), "type": ("type", "observe"),
        "choose": ("choose", "inspect"), "reject": ("reject", "react"),
    }[event["kind"]]
    if event["kind"] == "demonstrate" and not (event.get("object") or event.get("target")):
        gesture = "observe"
    if event["kind"] == "handoff" and not event.get("target"):
        gesture = "present"
    expression = "affirm" if gesture == "nod" and initiating else "focused"
    if style in ("warm", "lively"):
        expression = "curious" if gesture in ("approach", "inspect") else "smile"
    if event["kind"] in ("think", "write", "inspect", "reject", "choose", "type"):
        expression = {"think": "curious", "reject": "surprised"}.get(event["kind"], "focused")
    if initiating and event["kind"] not in ("arrive", "handoff"):
        gesture = next((k for k, pattern in PHYSICAL.items() if re.search(pattern, event["quote"])), gesture)
        if re.search("愣住|惊讶|没想到|大吃一惊", event["quote"]):
            expression = "surprised"
        elif re.search("笑着|微笑|笑了|高兴", event["quote"]):
            expression = "smile"
    return (gesture if initiating else reaction), expression


def narrative_cast(row, profiles, proposal, *, previous=None):
    story = row["narrative"]
    proposal = proposal if isinstance(proposal, dict) else {}
    assigned = {entry["role"]: entry for entry in proposal.get("cast", []) if isinstance(entry, dict)
                and isinstance(entry.get("role"), str)} if isinstance(proposal.get("cast"), list) else {}
    people = narrative.roles(story)
    selected = []
    for role in people:
        supplied = assigned.get(role, {})
        remembered = (previous or {}).get(role, {})
        match = matching_profile(role, profiles)
        named = row.get("role") if row.get("role") in people else people[0]
        chosen = row.get("character") if role == named and row.get("character") in profiles else None
        if chosen and any(matching_profile(other, profiles) == chosen for other in people if other != role):
            chosen = None
        key = (chosen or match or text_id(remembered.get("character"), profiles)
               or text_id(supplied.get("character"), profiles)
               or character_designs.for_role(role, story["actions"], profiles))
        if any(other["character"] == key for other in selected):
            key = None
        profile = profiles.get(key, {})
        personality = profile.get("personality") or narrative.text(supplied.get("personality"), 90) or remembered.get("personality") or "自然"
        tempo = profile.get("tempo", "neutral")
        if tempo == "neutral" and isinstance(supplied.get("tempo"), str) and supplied["tempo"] in TEMPOS:
            tempo = supplied["tempo"]
        style = acting_style(personality, tempo)
        planned = supplied.get("beats", [])
        choices = {part.get("event"): part for part in planned if isinstance(part, dict) and type(part.get("event")) is int
                   } if isinstance(planned, list) else {}
        legacy = performance(proposal, row, profile)["beats"] if role == people[0] and not assigned else []
        beats = []
        for i, event in enumerate(story["actions"], 1):
            if role not in (event["actor"], event["target"]):
                continue
            gesture, face = acting_defaults(event, role, style)
            choice = choices.get(i) or next((item for item in legacy if motion_sync.spoken_text(item["quote"]) in
                                          motion_sync.spoken_text(event["quote"])), {})
            action = gesture
            # An art direction may refine a gesture, but the actor must still
            # perform the verb that was spoken and reach the same object.
            if (event["actor"] == role and event["kind"] == "demonstrate"
                    and (requested := text_id(choice.get("action"), PHYSICAL))
                    and re.search(PHYSICAL[requested], event["quote"])):
                action = requested
            effect = (text_id(choice.get("effect"), EFFECTS) if (event["actor"] == role or event["kind"] == "handoff") and (
                event.get("object") or event.get("target") or event["kind"] == "acknowledge") else "")
            if effect == "check" and event["kind"] != "acknowledge":
                effect = "trace"
            beats.append({"event": i, "action": action, "quote": event["quote"],
                          "face": text_id(choice.get("face"), FACES) or face,
                          "effect": effect, "emphasis": event["emphasis"]})
        design = supplied.get("design") or {}
        design = design if isinstance(design, dict) else {}
        look = {k: design[k] for k in ("long_hair", "glasses", "apron") if type(design.get(k)) is bool}
        if appearance := narrative.text(design.get("appearance"), 160):
            look["appearance"] = appearance
        if design.get("form") in ("human", "mascot", "open-book"):
            look["form"] = design["form"]
        for paint in ("clothes", "hair", "skin"):
            if re.fullmatch("#[0-9a-fA-F]{6}", str(design.get(paint, ""))):
                look[paint] = design[paint]
        if look.get("form") == "mascot" and design.get("parts"):
            from character_motion import native_parts
            try:
                parts = native_parts(design["parts"])
                if {"eye", "arm", "body"} <= {p["joint"] for p in parts}:
                    look["parts"] = parts
            except (KeyError, TypeError, ValueError):
                pass
        selected.append({"role": role, "character": key or "", "name": profile.get("name") or role,
                         "design": remembered.get("design") or look,
                         "personality": personality, "performance": {"tempo": tempo, "style": style, "beats": beats}})
    return selected


def text_id(value, catalogue):
    return value if isinstance(value, str) and value in catalogue else ""


def plan_motion(rows, profiles, *, brief="", image_rig=False):
    cast = {i: row for i, row in enumerate(rows, 1) if row.get("character") in profiles or row.get("narrative")}
    if not cast:
        return
    art = ('design 的 appearance 用一句话写适合该角色的体态、轮廓、服装和美术风格。'
           '后端会用生图模型绘制完整人物原画，再识别关节并拆层。描写角色自身，不写 SVG、坐标或颜色表。') if image_rig else (
        'design 按剧本和画面风格给 form（human、mascot、open-book），clothes、hair、skin 填十六进制色，glasses、long_hair、apron 填布尔值。'
        '同名角色首次出现时按身份设计外形，避免不同角色长相雷同。拟人道具或原创吉祥物用 mascot，'
        'design.parts 画5到18个独立部件，按遮挡顺序给 name、shape（rect pill ellipse triangle diamond hexagon ring spark）、'
        'box（240方格内的[x,y,宽,高]）、color（#RRGGBB）、joint（body face eye arm static）。'
        'mascot 的主体至少由两个不同的 body 层组成，例如头部与外壳，造型应体现脚本里的身份和动作。'
        '避免单块几何身体加五官和四肢的占位形象，同镜角色不可只换配色。'
        '至少要有主体、双眼和能独立转动的手臂，近侧上臂、手掌分别命名左臂、左手（joint 均为 arm），嘴命名为嘴部，左右脚分别命名左脚、右脚。绝不输出脚本。'
    )
    instruction = (
        '叙事动作和观看焦点已拆好。先根据每个角色的叙事职责和用户指定素材，从 profiles 中选择人设。'
        '同一角色全片保持身份。无匹配资产时 character 留空，写性格和 design。' + art +
        '为每个事件安排对应动作和表情，安排手和台词里的真实物件接触。速度、注视和表情体现人设。'
        '站定等待时用 observe，手势限于原文的动作和已出现的对象。'
        '按每个事件已有的焦点与反馈选择特效；没有需要强调的变化时 effect 留空。旁白没讲到的结果有意保留为空。'
        '不要因为出现技术名词就添加吉祥物、默认讲解员或品牌标志。只为已确定有表演任务的角色选材，保留用户点名的身份。'
        'narrative 动作以 event 序号关联，序号从 1 开始。示例 {"shots":[{"shot":1,"cast":[{"role":"提问者",'
        '"character":"","tempo":"neutral","beats":[{"event":1,"action":"present",'
        '"face":"curious","effect":""}]}]}]}。没有 narrative 的旧单角色镜头仍用 shots 的 tempo 与 beats，'
        'beat 写 action、effect 和逐字引用的 quote。只从给出的动作、表情、节奏、特效中选值。')
    catalogue = [{field: profile[field] for field in ("id", "name", "description", "personality", "motion_style", "effect_style", "tempo")
                  if field in profile} for profile in profiles.values()][:50]
    results = {}
    for start in range(0, len(cast), 6):
        batch = list(cast.items())[start:start+6]
        data = {"brief": brief[:1800], "actions": ACTIONS, "faces": FACES, "effects": EFFECTS, "tempos": TEMPOS,
                "profiles": catalogue, "shots": [{"shot": i, **{key: row.get(key) for key in (
                    "title", "visual", "spoken", "character", "role", "relations", "narrative")}} for i, row in batch]}
        try:
            _, result = providers.structured(instruction, data, lambda value: {
                item["shot"]: item for item in value.get("shots", []) if isinstance(item, dict)
                and type(item.get("shot")) is int and item["shot"] in cast})
            results.update(result)
        except (KeyError, TypeError, ValueError):
            continue
    continuity = {}
    for i, row in cast.items():
        if story := row.get("narrative"):
            actors = narrative_cast(row, profiles, results.get(i), previous=continuity)
            row["narrative_cast"] = actors
            for actor in actors:
                continuity[actor["role"]] = actor
        elif row.get("character") in profiles:
            row["performance"] = performance(results.get(i) or row.get("performance"), row, profiles[row["character"]])
