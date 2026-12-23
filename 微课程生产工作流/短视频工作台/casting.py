"""Decide who acts before choosing an appearance. No template owns an actor."""

import colorsys
import hashlib
import re

import narrative


SYSTEM_ROLE = re.compile(
    r"(?:(?:AI|人工智能|大语言模型|大模型|模型|智能|对话|检索)(?:助手|助理|智能体|机器人|伙伴|吉祥物)?"
    r"|助手|智能体|机器人|吉祥物|系统|程序|算法|代码|函数|数据|输入|输出|软件|应用|工具|平台|接口|网络)", re.I)


def policy(state):
    # Never interpret the supplied narration, model answers or filenames as preferences.
    brief = str(state.get("brief", ""))
    instructions = [brief] if len(brief) <= 240 else [brief.splitlines()[0][:160]]
    for msg in state.get("messages", []):
        if msg.get("role") == "user" and not msg.get("artifact"):
            line = str(msg.get("text", "")).strip()
            if len(line) <= 200:
                instructions.append(line)
    preferences = state.get("guided_course") or {}
    def enabled(noun, flag):
        result = True
        for line in instructions:
            for m in re.finditer(r"(不用|不要|没有|不使用|不需要|禁用|无需|不放|不要用|使用|启用|需要|用)"
                                 r"(?:任何|项目|我的|现有|已有|生成|出现|添加|的|\s)*" + noun, line):
                result = m[1] in {"使用", "启用", "需要", "用"}
        return preferences.get(flag, state.get(flag, result)) is not False
    return {"library": enabled(r"(?:素材库|资产库)", "use_library"),
            "actors": enabled(r"(?:人物|角色|小人|出镜角色)", "use_characters")}


def clear_actors(row):
    for field in ("character", "narrative", "interaction", "performance", "narrative_cast", "performers"):
        row.pop(field, None)
    row["role"] = ""
    spec = row.get("shot_spec") or {}
    if spec.get("kind") == "character":
        row["shot_spec"] = {**spec, "kind": "concept"}


def technical_diagram(row, state, profiles):
    """Keep abstract participants inside the diagram unless an actor serves a scene."""
    teaching = row.get("teaching", {})
    if teaching.get("purpose") not in {"definition", "process", "comparison", "cause"} or narrative.acted_event(row):
        return False
    relation = teaching.get("relation")
    if relation not in {"input", "sequence", "delegation", "exchange"} or not any(
        link["kind"] == relation or {link["kind"], relation} == {"input", "sequence"}
        for link in row.get("relations", [])
    ):
        return False
    preferences = state.get("guided_course") or {}
    names = [row.get("role"), *(a.get("role") for a in row.get("narrative_cast", []))]
    if story := row.get("narrative"):
        names.extend(narrative.roles(story))
    choices = state.get("drafts", {}).get("roles", {}).get("cast", {})
    instruction = state.get("brief", "")[:240]
    return not (row.get("interaction") or row.get("character") in profiles
                or preferences.get("use_characters", state.get("use_characters")) is True
                or any(choices.get(name) for name in names)
                or any(key in profiles for key in state.get("refs", ()))
                or re.search(r"拟人|人物动画|角色表演|吉祥物|用(?:人物|小人|角色)(?:来)?(?:展示|表演|演示)", instruction)
                or re.search(r"拟人|化身|走进|拿起|递给|接过|握手|指着", row.get("spoken", "")))


def clean(row, settings, profiles, *, state=None):
    row.pop("performers", None)  # A previous composition is never a new casting instruction.
    if row.get("directed"):
        if row["directed"]["kind"] != "interaction":
            clear_actors(row)
        return
    if not settings["actors"] or state is not None and technical_diagram(row, state, profiles):
        clear_actors(row)
        return
    if row.get("character") not in profiles:
        row.pop("character", None)
        row.pop("performance", None)
    if re.fullmatch(r"(?:淘[课客]标志角色|纸艺店员|taoke-?logo|VIS-[\da-f]+)", row.get("role", ""), re.I) and not row.get("character"):
        row["role"] = ""
    # Historical drafts often include a shop action in a *definition* of ordering.
    spoken = row.get("spoken", "")
    actions = row.get("narrative", {}).get("actions", [])
    # A diagram may be described as a sequence of keystrokes. Do not cast the
    # input, model and output as people unless the story actually stages them.
    metaphor = row.get("metaphor")
    diagram = (isinstance(metaphor, dict) and metaphor.get("change") in {"延伸", "偏离", "分歧", "累积", "缺口"}
               and actions and not row.get("character") and not row.get("role")
               and all(a["kind"] in {"type", "write", "demonstrate", "other"}
                       and not a.get("target") and a["actor"] not in spoken
                       and not narrative.PERSONIFIED.search(a["actor"]) for a in actions)
               and not re.search(r"键入|输入|敲|书写|写下|打字|落笔|点击|走进|递给|选择路径|拟人", spoken))
    comparison = row.get("interaction") and re.search(
        r"(?:就像|所谓|这个过程|点单的过程|点单过程|当成|就是.{0,4}prompt|是因为.*点单)", spoken, re.I)
    filler = (actions and not row.get("character") and not row.get("role") and
              all(a["kind"] in {"demonstrate", "think", "react", "write", "acknowledge"}
                  and a["actor"] not in spoken and not a.get("object") for a in actions)
              and not re.search("讲解者|走进|进店|交给|写|输入|点头|思考|犹豫|拿起|看着|笑|提问|回答|回复", spoken))
    if (comparison and not re.search(r"走进|递给|进店|接过|对店员说", spoken)) or filler or diagram:
        clear_actors(row)
    if row.get("interaction"):
        story = row.get("narrative") or narrative.retail_story(row["interaction"], row["spoken"])
        if story:
            entry = next((a for a in row["interaction"]["actions"] if a["action"] == "enter"), None)
            if entry and not any(a["kind"] == "arrive" for a in story["actions"]):
                # Preserve the speaker's identity when the planner skipped the approach.
                first = narrative.retail_story({"place": story["location"], "actions": [entry]}, row["spoken"])
                if first:
                    first["actions"][0]["actor"] = story["actions"][0]["actor"]
                    story = narrative.merge(first, story, row["spoken"]) or story
                    row.pop("narrative_cast", None)
            row["narrative"] = story


def ground_roles(row, profiles):
    """A technical subject or a presenter's gesture alone is not a scripted role."""
    if row.get("directed", {}).get("kind") == "interaction":
        return
    import character_designs
    import character_skills
    story = row.get("narrative") or {}
    if story:
        fitted = narrative.grounded_story(row)
        if not fitted:
            clear_actors(row)
            return
        if fitted != story:
            row["narrative"] = story = fitted
            row.pop("narrative_cast", None)
    actions = story.get("actions", [])
    names = narrative.roles(story) if actions else [row.get("role", "")]
    spoken = row.get("spoken", "")
    explicit = re.search(r"拟人|精灵|吉祥物|化身", spoken) or re.search(
        r"充当|扮演|走进|进店|接过|递给|交给|握手|眨眼|转身|点头|摇头|挥手|指向|鞠躬|表情|微笑", spoken)
    exchange = any(a["kind"] == "request" and a.get("target") and any(
        b["actor"] == a["target"] and b["kind"] in {"react", "handoff", "acknowledge"}
        for b in actions[i+1:]) for i, a in enumerate(actions))
    interaction = row.get("interaction") or exchange or narrative.dialogue(row)
    if not (explicit or interaction):
        technical = (row.get("shot_spec") or {}).get("kind") in ("software", "data")
        # A role name or an invented action in the visual description cannot
        # turn code, input/output or a data point into an actor.
        # An intentionally staged sequence can use an actual project character
        # with that speciality. Never manufacture its appearance from a noun.
        staged = len(actions) > 1 and all(a["kind"] == "choose" for a in actions) and any(
            character_designs.for_role(name, actions, profiles) for name in names)
        abstract = not staged and any(SYSTEM_ROLE.fullmatch(name) for name in names)
        filler = actions and all(a["kind"] in {"demonstrate", "other", "react", "think", "acknowledge"}
                                 and a["actor"] not in spoken and not a.get("target") for a in actions)
        performed = any(re.search(p, spoken) for p in character_skills.PHYSICAL.values()) or any(
            re.search(p, spoken, re.I) for _, p in narrative.VERBS)
        if (technical or abstract or (filler and not performed) or not any(names)
                or (not actions and not row.get("character") and narrative.PERSONIFIED.search(row.get("role", "")))):
            clear_actors(row)
            return
    if not actions or [a.get("role") for a in row.get("narrative_cast", [])] != list(names):
        row.pop("narrative_cast", None)


def usable_generated_look(look):
    """An original mascot needs a body design beyond one shape and its limbs."""
    import character_motion
    if not character_motion.drawable(look):
        return False
    if look.get("form") != "mascot":
        return True
    body = {(part["shape"], tuple(part["box"]), part.get("rotation", 0))
            for part in look["parts"] if part["joint"] == "body"}
    return len(body) > 1


def design(actor, seed):
    """Persistent, editable parts for a role without a matching reference."""
    role = actor["role"]
    key = hashlib.sha256((str(seed) + "|" + role).encode()).digest()
    def shade(hue, light, saturation):
        rgb = colorsys.hls_to_rgb(hue, light, saturation)
        return "#" + "".join(f"{round(channel * 255):02x}" for channel in rgb)
    look = actor.get("design", {})
    form = look.get("form") or ("open-book" if re.search("书精灵|拟人书", role) else "human")
    if form == "mascot" and not usable_generated_look(look):
        return None
    return {**({"parts": look["parts"]} if look.get("parts") else {}),
            "form": form, "skin": look.get("skin") or shade(.07, .45 + key[0]/750, .65),
            "hair": look.get("hair") or shade(.05, .13 + key[1]/1600, .24),
            "clothes": look.get("clothes") or shade(key[2]/256, .42, .47),
            "glasses": look.get("glasses", key[3] % 4 == 0), "long_hair": look.get("long_hair", bool(key[4] % 2)),
            "apron": look.get("apron", bool(re.search("店员|咖啡师|厨师|服务员", role))),
            "magnifier": bool(re.search("调查|核验|侦探|检索", role))}


def choices(rows, profiles, refs=()):
    """Rank candidates by real role metadata. Equal matches need an inline decision."""
    roles = {}
    for row in rows:
        for actor in row.get("narrative_cast", []):
            role = actor["role"]
            if role in roles:
                role_actions = roles[role]["actions"]
                role_actions.extend(b["action"] for b in actor["performance"]["beats"] if b["action"] not in role_actions)
                continue
            scores = {}
            for key, profile in profiles.items():
                labels = [str(v).strip().casefold() for v in (profile["name"], *profile.get("tags", []))]
                name = role.casefold()
                score = (6 if name in labels else 4 if len(name) > 1 and any(name in v for v in labels)
                         else 3 if len(name) > 1 and name in profile.get("description", "") else 0)
                if score and key in refs:
                    score += 8
                if score:
                    scores[key] = score
            best = max(scores.values(), default=0)
            candidates = [key for key, score in scores.items() if score == best]
            suggested = actor.get("character")
            if not candidates and suggested in profiles:
                candidates = [suggested]
            roles[role] = {"candidates": candidates, "ask": len(candidates) > 1,
                           "selected": candidates[0] if len(candidates) == 1 else "",
                           "personality": actor.get("personality", ""),
                           "actions": list(dict.fromkeys(b["action"] for b in actor["performance"]["beats"]))}
    return roles
