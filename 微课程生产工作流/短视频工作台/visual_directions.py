"""User-authored shot instructions. Never infer a requirement from generated text or an asset."""

import re

import mg_specs
import narrative


CHARTS = {"柱状图": "columns", "柱形图": "columns", "柱状": "columns",
          "条形图": "bars", "横向柱状图": "bars", "横向条形图": "bars"}
LABELS = {"columns": "柱状图", "bars": "条形图", "interaction": "人物互动", "none": "不出人物"}
SHOT = re.compile(r"第\s*([0-9一二三四五六七八九十两]+)\s*(?:个)?(?:分镜|镜头|镜|幕|个画面|段画面)")
TOPIC = re.compile(r"(?:讲到|说到|提到|介绍|讲解|在|当)(?:[「“‘【])?([^，。；\n」”’】]{1,24}?)[」”’】]?(?:这[一段个]*|的)?(?:画面|镜头|场景|部分|时|那一段)")
ACT = re.compile(r"(?:人物|角色|小人|两人|二人|真人|个人|双方|双人).{0,10}(?:交互|互动|对话|交流|交接)|(?:互动|交互)(?:式)?(?:的)?(?:人物|角色|小人)")
NO_PERSON = re.compile(r"(?:不要|取消|禁止|去掉|无需|不需要|不用|不出现)(?:再|有|让|出现|任何|添加|的|\s)*(?:人物|角色|小人|两个人|两人)")
PAIR = re.compile(r"(?:让|安排|需要|要有|由|添加|换成|改成|请|^)([\w·]{1,10}?)(?:与|和|跟|向)([\w·]{1,10}?)(?:两人|之间|进行|相互|来|的|有|展开|互相|直接)*(?:对话|交流|问答|互动|交互)")
PASS = re.compile(r"(?:让|安排|由|要有|请|^)([\w·]{1,10}?)(?:把|将)([\w·]{1,15}?)(?:递给|交给|传给)([\w·]{1,10})")


class Unmet(ValueError):
    """An explicit request cannot safely be replaced with the automatic treatment."""


def number(value):
    if value.isdecimal():
        return int(value[:5])
    digits = "〇一二三四五六七八九"
    value = value.replace("两", "二")
    left, ten, right = value.partition("十")
    if ten:
        return (digits.find(left) if left else 1)*10 + digits.find(right)
    return digits.find(left)


def parse(text):
    """Parse the instruction part only. Preserve the original clause for planning and review."""
    request = re.split(r"(?:口播稿|字幕原文|旁白|文稿|原稿|讲稿|正文|脚本)[：:]|【朗读正文】", text, maxsplit=1)[0]
    if re.search(r"什么是|怎么用|有什么区别|哪种.*好|如何(?:绘制|制作)|是否支持|能不能用.*[?？]", request):
        return []
    result = []
    for part in re.split(r"[。！；;\n]", request[:4000]):
        target, topic = 0, ""
        for raw in re.split(r"[,，]", part):
            clause = raw.strip()
            if not clause:
                continue
            if match := SHOT.search(clause):
                target, topic = number(match[1]), ""
            elif match := TOPIC.search(clause):
                topic, target = match[1], 0
            elif re.search("全片|所有镜头|所有数据|全局", clause):
                target, topic = 0, ""
            if (re.search("可以考虑|可选|视情况|根据内容|如果合适|可以有|可以出现|比如说", clause)
                    and not re.search("一定|必须|务必|只允许", clause)):
                continue
            spec = {"shot": target, "topic": topic, "text": clause[:240]}
            chart = next((key for key in sorted(CHARTS, key=len, reverse=True) if key in clause), "")
            if chart and (re.search("用|做成|显示|要求|必须|呈现|换成|改成|指定|选择|绘制|展示|表示|画成|生成|做个|需要", clause)
                          or target or topic or clause == chart):
                if not re.search(r"不(?:要|用|需要|使用)|取消|别用|去掉", clause):
                    result.append(dict(spec, kind=CHARTS[chart]))
            if NO_PERSON.search(clause):
                result.append(dict(spec, kind="none"))
                continue
            action = TOPIC.sub("", SHOT.sub("", clause)).lstrip(" 里中要：:")
            action = re.sub(r"^.*?(?:让|安排|请|需要|要有|改成|换成|展示)", "", action)
            give, pair = PASS.search(action), PAIR.search(action)
            if not (ACT.search(clause) or pair or give):
                continue
            if give:
                spec.update(roles=[give[1], give[3]], prop=give[2])
            elif pair:
                spec.update(roles=list(pair.groups()))
            result.append(dict(spec, kind="interaction", every=bool(re.search("每一?个?镜|每个画面|全程", clause))))
    return result


def merge(existing, changes):
    rules = list(existing)
    # A later replacement wins. Preserve simultaneous requests so the card can expose a conflict.
    for entry in changes:
        if entry["kind"] == "none":
            continue
        rules = [old for old in rules if not ((entry["shot"] or entry["topic"])
                 and (entry["shot"], entry["topic"]) == (old["shot"], old["topic"])
                 and old["kind"] != "none")]
    for entry in changes:
        def replaced(old):
            return ((old["shot"], old["topic"]) == (entry["shot"], entry["topic"])
                    and (old["kind"] in ("columns", "bars")) == (entry["kind"] in ("columns", "bars")))
        rules = [item for item in rules if not replaced(item)]
        rules.append(entry)
    return rules


def requirements(state):
    if "visual_requirements" in state:
        return state["visual_requirements"]
    # The direct production form has no chat turn. Its short brief is the user input.
    return merge([], parse(state.get("brief", ""))) if state.get("id") and not state.get("messages") else []


def data_spec(row):
    spec = mg_specs.for_shot(row)
    if spec["kind"] == "data":
        return spec
    spoken = row.get("spoken", "")
    return (mg_specs.from_points(row.get("points") or [], spoken)
            or mg_specs.from_points(re.split(r"[，,。；;、]", spoken.strip("。；; ")), spoken))


def interaction(row, rule):
    story = row.get("narrative") or {}
    people = narrative.roles(story) if story.get("actions") else []
    if len(people) == 2 and not rule.get("roles") and any(
            a.get("target") and a["kind"] in ("handoff", "request") for a in story["actions"]):
        return story
    # These are speaking functions, never fixed artwork. The image binding is checked separately.
    first, second = rule.get("roles") or (people if len(people) == 2 else ["提问者", "回应者"])
    if first == second:
        return None
    spoken = row.get("spoken", "").strip()
    phrases = [part.strip() for part in re.split("[，,。；;！？]", spoken) if part.strip()]
    if not phrases:
        return None
    if len(phrases) == 1 and len(spoken) >= 4:
        phrases = [spoken[:len(spoken)//2], spoken[len(spoken)//2:]]
    prop = rule.get("prop")
    events = [dict(actor=first, target=second, kind="handoff" if prop else "request",
                   event="递交" if prop else "提问", quote=phrases[0][:50]),
              dict(actor=second, target=first, kind="acknowledge" if prop else "react",
                   event="接收" if prop else "回应", quote=phrases[-1][:50])]
    story = narrative.normalize({"actions": events}, spoken)
    if not story or len(story["actions"]) != 2:
        return None
    if prop:
        story["actions"][0]["object"] = prop
    return story


def plan(state, rows, positions=None):
    """Resolve against final logical shots, not cue numbers. Partial retries keep absolute indices."""
    rules = requirements(state)
    indexes = list(range(len(rows)) if positions is None else positions)
    issues, assigned = [], {}
    for row in rows:
        previous = row.pop("directed", {})
        for key, value in previous.get("original", {}).items():
            if value is None:
                row.pop(key, None)
            else:
                row[key] = value
    for rule in rules:
        kind, target, topic = rule["kind"], rule["shot"], rule["topic"]
        matches = [i for i, (position, row) in enumerate(zip(indexes, rows))
                   if (not target or position+1 == target) and
                   (not topic or topic in row.get("title", "") or topic in row.get("spoken", ""))]
        if not matches:
            if positions is None:
                issues.append(f"未找到「{topic or '第'+str(target)+'镜'}」，请指定现有镜头。")
            continue
        if kind in ("columns", "bars") and not (target or topic):
            if rule.get("data") and len(matches) > 1:
                issues.append("请指定这组数据对应的镜号，避免覆盖其他数据。")
                continue
            matches = [i for i in matches if rule.get("data") or data_spec(rows[i])]
            if not matches and positions is None:
                issues.append("没有可核实的同单位数据。请指定镜头并补充至少两组数值。")
        if kind == "interaction" and not (target or topic or rule.get("every")):
            # An unscoped request needs one meaningful exchange, not a new cast in every shot.
            matches = [max(matches, key=lambda i: (not data_spec(rows[i]), bool(rows[i].get("narrative")),
                                                     rows[i].get("end", 0)-rows[i].get("start", 0)))]
        for i in matches:
            assigned.setdefault(i, {})["chart" if kind in ("bars", "columns") else "people"] = rule
    for i, directions in assigned.items():
        row, n = rows[i], indexes[i]+1
        chart, people = directions.get("chart"), directions.get("people", {}).get("kind")
        if chart and people == "interaction":
            issues.append(f"第{n}镜同时指定了图表和双人互动，请拆到不同镜头或选一种。")
            continue
        if chart:
            if not (spec := chart.get("data") or data_spec(row)):
                issues.append(f"第{n}镜没有两组可核实的同单位数据，请补充名称和数值。")
                continue
            row["directed"] = {"kind": chart["kind"], "data": spec}
        elif people == "interaction":
            if not (story := interaction(row, directions["people"])):
                issues.append(f"第{n}镜需要明确的双方和互动内容。")
                continue
            row["directed"] = {"kind": people, "story": story}
        else:
            row["directed"] = {"kind": "none"}
        apply(row)
    return list(dict.fromkeys(issues))


def apply(row):
    """Prepare a working copy so withdrawing an instruction restores the approved source."""
    import casting
    direction = row.get("directed") or {}
    if not direction or "original" in direction:
        return
    kind = direction["kind"]
    direction["original"] = {key: row.get(key) for key in (
        "character", "role", "narrative", "narrative_cast", "interaction", "performance",
        "shot_spec", "layout", "screen_type")}
    if kind != "interaction":
        casting.clear_actors(row)
        if kind != "none":
            row.update(screen_type="data", layout="compare", shot_spec=direction["data"])
        return
    if row.get("narrative") != direction["story"]:
        row.pop("narrative_cast", None)
    row.update(narrative=direction["story"], screen_type="character")


def check_scene(row, scene, number):
    kind = (row.get("directed") or {}).get("kind")
    if not kind:
        return
    groups = scene.get("groups", [])
    if kind in ("columns", "bars"):
        marker = "数值柱" if kind == "columns" else "数值长度"
        valid = (any(g.get("motion_component") == kind for g in groups)
                 and any(p.get("name") == marker for p in scene["layers"]))
    elif kind == "interaction":
        transfer = any(a["kind"] == "handoff" for a in row["directed"]["story"]["actions"])
        signal = "交接物件" if transfer else "发言"
        valid = (len({g.get("rig_id") for g in groups if g.get("rig") and g.get("rig_id")}) >= 2
                 and any(layer.get("name") == signal for layer in scene["layers"]))
    else:
        valid = not any(g.get("rig") for g in groups)
    if not valid:
        raise Unmet(f"第{number}镜未能完成{LABELS[kind]}，请检查素材、画幅或修改要求。")
