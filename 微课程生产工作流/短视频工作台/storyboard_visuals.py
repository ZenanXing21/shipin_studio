"""Ground storyboard text and visual relationships in the approved narration."""

from decimal import Decimal
import re
import unicodedata

import motion_sync
import narrative
import scene_routing
import visual_outline as outline


MAX_POINTS = 6
MAX_RELATIONS = 8
EFFECTS = {
    "sequence": ("先后", "flow", "按顺序点亮步骤和连线"),
    "cause": ("因果", "cause", "由原因沿箭头引出结果"),
    "condition": ("条件分支", "hierarchy", "说到条件时点亮对应分支"),
    "prerequisite": ("必要条件", "relations", "前提先出现，沿连线揭示目标"),
    "containment": ("包含", "containment", "先呈现上位概念，再在其范围内展开成员"),
    "input": ("输入产出", "transfer", "在输入与下游环节之间呈现带标签的传递"),
    "contrast": ("对比", "compare", "并排呈现并依次聚焦"),
    "parallel": ("并列", "parallel", "在同一层级逐项揭示"),
    "delegation": ("任务分派", "hierarchy", "从发令者沿分支把任务推送到接收者"),
    "exchange": ("同级协商", "relations", "让同级节点交换消息并汇合意见"),
    "example": ("举例", "focus", "在同一画面里突出例子"),
}
METRIC = re.compile(r"(?<![\d.])([+-]?\d+(?:\.\d+)?)\s*(个百分点|%|万元|分钟|小时|元|秒|天|人|件|次|基点)")
PERCENTAGE = re.compile(r"百分之\s*([零〇一二两三四五六七八九十百点]+|\d+(?:\.\d+)?)")
DIGITS = str.maketrans("零〇一二两三四五六七八九", "001223456789")
HEADING = re.compile(r"^([^\s·：:，、。！？]{1,9})\s*[·：:]\s*([^，、。！？；]{3,16})$")
CONDITION_ACTION = re.compile(r"^(.{1,35}?)(?:时[，,]\s*|[，,]?\s*(?:就|才|则|那么|[：:→]))\s*(.+)$")


def display_key(text):
    return "".join(unicodedata.normalize("NFKC", text).casefold().split())


def terms(raw):
    unique = {}
    for item in raw if isinstance(raw, list) else ():
        if isinstance(item, str) and (word := item.strip()[:38]) and motion_sync.spoken_text(word):
            unique.setdefault(display_key(word), word)
        if len(unique) == 6:
            break
    return list(unique.values())


def missing_terms(keywords, texts):
    visible = [display_key(text) for text in texts if isinstance(text, str)]
    return [term for term in keywords if not any(grounded_excerpt(copy, display_key(term)) for copy in visible)]


def grounded_excerpt(source, phrase):
    return next(motion_sync.excerpt_occurrences(source, phrase), None) is not None


def source_term(link):
    """The quote is evidence, never the on-screen copy for a long source sentence."""
    source = link["from"]
    term = link.get("source_label") or source
    return outline.short_label(term, source) or "起点"


def pasted_narration(text, spoken):
    clean = motion_sync.spoken_text(text)
    source = motion_sync.spoken_text(spoken)
    return len(clean) >= 14 and clean in source or len(clean) >= 9 and clean == source


def normalized_numbers(text):
    """Align common spoken Chinese percentages with the figures used in diagrams."""
    def percentage(match):
        whole, dot, fraction = match[1].translate(DIGITS).partition("点")
        if whole == "1百":
            whole = "100"
        elif "十" in whole:
            tens, ones = whole.split("十", 1)
            if (tens and not tens.isdigit()) or (ones and not ones.isdigit()):
                return match[0]
            whole = str(int(tens or "1") * 10 + int(ones or "0"))
        if not re.fullmatch(r"\d+(?:\.\d+)?", whole) or dot and not fraction.isdigit():
            return match[0]
        return whole + ("." + fraction if dot else "") + "%"

    return PERCENTAGE.sub(percentage, unicodedata.normalize("NFKC", text))


def invented_metric(text, spoken):
    def amounts(value):
        return {(Decimal(amount), unit) for amount, unit in METRIC.findall(normalized_numbers(value))}

    return bool(amounts(text) - amounts(spoken))


def invalid_copy(text, spoken, cues=()):
    if not spoken:
        return False
    key = motion_sync.spoken_text(text)
    return (outline.sentence(text) or pasted_narration(text, spoken) or invented_metric(text, spoken) or
            len(key) >= 9 and any(key == motion_sync.spoken_text(cue["text"]) for cue in cues))


def invalid_keyword(text, spoken):
    key = motion_sync.spoken_text(text)
    return (outline.sentence(text) or len(key) >= 9 and key == motion_sync.spoken_text(spoken)
            or invented_metric(text, spoken))


def expected_relation(row):
    # Only use cues that distinguish real interaction from a list of roles.
    spoken = row["spoken"]
    if re.search(r"(?<!不)(?<!非)(?:分发|分派|分配|下发)给|统一调度.{0,12}(?:下发|分配|执行)", spoken):
        return ("delegation",)
    if re.search(r"互相(?:讨论|协商|沟通|交流)|(?:对话|讨论).{0,5}协商|(?:多轮|反复)(?:对话|讨论).{0,6}(?:共识|一致)|"
                 r"(?:各自|都可以|都能).{0,8}(?:建议|意见).{0,8}(?:决策|共识)", spoken):
        return ("exchange",)
    if any(a["kind"] == "handoff" for a in (row.get("narrative") or {}).get("actions", [])):
        return ()
    if re.search(r"(?:交接给|交付给|转交给|交给|传给|传递给)|用作.{0,12}(?:输入|原料)", spoken):
        return ("input", "sequence")
    relation = row.get("teaching", {}).get("relation")
    return (relation,) if relation in ("delegation", "exchange") else ()


def early_title(row, following):
    title = motion_sync.spoken_text(row.get("title", ""))
    return (len(title) >= 3 and title not in motion_sync.spoken_text(row["spoken"])
            and title in motion_sync.spoken_text(following.get("spoken", "")))


def repeated_copy(row):
    points = [display_key(point) for point in row.get("points", []) if point]
    title, screen = (display_key(row.get(field, "")) for field in ("title", "screen"))
    lone_title = title and points == [title] and not row.get("relations")
    return len(points) != len(set(points)) or bool(lone_title or screen and screen in {title, *points})


def copy_issue(row):
    spoken = row.get("spoken", "")
    if not spoken:
        return False
    texts = [row.get(key, "") for key in ("title", "screen", "root")] + row.get("points", [])
    spec = row.get("shot_spec") or {}
    texts += [item["label"] for item in spec.get("items", []) if isinstance(item, dict) and isinstance(item.get("label"), str)]
    return (outline.needs_plan(row) or repeated_copy(row)
            or any(invalid_copy(text, spoken, row.get("cues", ())) for text in texts)
            or any(invalid_keyword(term, spoken) for term in row.get("keywords", [])))


def local_title(spoken, shot):
    return outline.local_outline(spoken, shot + 1)["title"] if spoken else "画面过渡"


def local_copy(window, shot):
    """Use explicit short chapter headings when available."""
    if window.get("visual_spoken"):
        return outline.logic_outline(window["visual_spoken"], shot + 1)
    first = window["cues"][0]["text"].strip() if window.get("cues") else ""
    if match := HEADING.fullmatch(first):
        title, screen = match.groups()
        return {"title": title, "screen": screen, "keywords": [title]}
    return outline.local_outline(window["spoken"], shot + 1) if window["spoken"] else {"title":"画面过渡"}


def concise_copy(row, shot):
    """Keep usable labels and remove failed generated copy at the field level."""
    spoken, cues = row["spoken"], row.get("cues", ())
    keywords = [text for text in row.get("keywords", []) if text and not invalid_keyword(text, spoken)]
    for key in ("title", "screen", "root"):
        if invalid_copy(row.get(key, ""), spoken, cues):
            short = outline.short_label(row.get(key, ""), spoken, keywords)
            if key == "screen" and any(motion_sync.spoken_text(row[key]) == motion_sync.spoken_text(c["text"]) for c in cues):
                short = ""
            if invalid_copy(short, spoken, cues):
                short = ""
            row[key] = (short or next(iter(keywords), "") or local_title(spoken, shot)) if key == "title" else short
    points = row.get("points", [])
    retained = []
    seen = set()
    # A repeated title can be a timed endpoint of a multi-step sequence.
    # Keep that endpoint and suppress the redundant heading at render time.
    if len(points) == 1 and not row.get("relations"):
        seen.add(display_key(row.get("title", "")))
    for i, text in enumerate(points):
        if invalid_copy(text, spoken, cues):
            text = ("" if any(motion_sync.spoken_text(text) == motion_sync.spoken_text(c["text"]) for c in cues)
                    and not keywords else outline.short_label(text, spoken, keywords))
        key = display_key(text)
        if key and key not in seen and not invalid_copy(text, spoken, cues):
            retained.append((i, text))
            seen.add(key)
    if display_key(row.get("screen", "")) in {display_key(row.get("title", "")), *seen}:
        row["screen"] = ""
    if [t for _, t in retained] != points:
        hints = row.get("point_triggers", [])
        row["points"] = [text for _, text in retained]
        row["point_triggers"] = [hints[i] if i < len(hints) else "" for i, _ in retained]
        renumber = {i + 1: position for position, (i, _) in enumerate(retained, 1)}
        links = []
        for link in row.get("relations", []):
            if link["point"] in renumber and (not link.get("from_point") or link["from_point"] in renumber):
                updated = {**link, "point": renumber[link["point"]]}
                source = updated.pop("from_point", 0)
                if source in renumber:
                    updated["from_point"] = renumber[source]
                links.append(updated)
        row["relations"] = links
        row["shot_spec"] = {"kind": (row.get("shot_spec") or {}).get("kind", "concept"), "items": []}
        row["layout"] = "focus" if len(row["points"]) < 2 else "list"
        apply_relations(row)
    if "keywords" in row:
        row["keywords"] = keywords
    spec = row.get("shot_spec") or {}
    if any(invalid_copy(item["label"], spoken, cues) for item in spec.get("items", [])
           if isinstance(item, dict) and isinstance(item.get("label"), str)):
        row["shot_spec"] = {"kind": "concept", "items": []}
    if not row.get("screen") and not row.get("points") and not scene_routing.is_software(row):
        row["layout"] = "focus"
    return row


def direct_logic(row, shot, *, actors):
    """Check machine-generated plans against the same evidence as the local planner.

    Only run before review. Never apply this to a user edit or a saved timeline.
    """
    select_screen_copy(row, shot)
    if (scene_routing.is_software(row) or (row.get("shot_spec") or {}).get("kind") == "data"
            or row.get("interaction") or row.get("layout") in {"cycle","hierarchy","timeline","containment"}):
        return
    spoken = row.get("visual_spoken") or row.get("spoken", "")
    links = row.get("relations", [])
    kinds = {edge["kind"] for edge in links}
    # Do not flatten an explicit condition, a cross-shot edge or an exchange.
    if (kinds - {"sequence","parallel","cause","contrast","example","input"}
            or any(edge.get("condition") or edge.get("from_shot", shot+1) != shot+1 for edge in links)):
        return
    plan = outline.evidence_outline(spoken, shot+1)
    if plan:
        proposed = plan["relations"]
        kind = proposed[0]["kind"] if proposed else ""
        if kind == "sequence" and not row.get("character"):
            # The narrator may move from a human analogy to a software
            # process. Do not cast the previous actor as an imagined user.
            actions = (row.get("narrative") or {}).get("actions",[])
            if (actions and all(a["actor"] not in spoken and a["kind"] in {"inspect","think","react"}
                                for a in actions) and not narrative.spoken_performance(row)):
                row.pop("narrative", None)
                row.pop("narrative_cast", None)
                row["role"] = ""
        # Give distinct steps to the query, the source passage and the answer.
        # Two effects must not be shown as consequences of one another.
        pairs = [(edge.get("from_point"), edge.get("point")) for edge in links]
        expected = [(edge["from_point"], edge["point"]) for edge in proposed]
        replace = (
            kind == "cause" and (kinds != {"cause"} or pairs != expected)
            or kind == "contrast" and ("contrast" not in kinds or len(row.get("points", ())) != 2)
            or kind == "sequence" and not row.get("character") and not narrative.acted_event(row)
            or not kind and kinds <= {"cause","example","parallel","sequence","input"}
            and len([e for e in links if e["kind"] == "cause"]) <= 1
        )
        if replace:
            title = row.get("title")
            row.update(plan)
            if title and not invalid_copy(title, spoken) and not outline.housekeeping(title, spoken):
                row["title"] = title
            row["root"] = ""
            apply_relations(row)
            row["shot_spec"] = {"kind": "process" if kind == "sequence" else "concept",
                                "items": [{"label": word, "trigger": quote} for word,quote in
                                          zip(row["points"], row["point_triggers"])]}
    if actors and not narrative.acted_event(row) and (story := narrative.spoken_performance(row)):
        # The planner may have named an allegorical person differently from
        # the cited subject. A stale alias cannot take part in a new casting.
        if row.get("role") and row["role"] not in narrative.roles(story):
            row["role"] = ""
        row["narrative"] = story
        row.pop("narrative_cast", None)


def select_screen_copy(row, shot):
    """Filter generated copy without changing the transcript or a user's later edits."""
    spoken = row.get("visual_spoken") or row.get("spoken", "")
    if not spoken:
        return row
    key = motion_sync.spoken_text
    evidence = key(spoken)
    def useful(term):
        return bool(term and not outline.housekeeping(term, spoken) and not outline.FILLER.fullmatch(term)
                    and not re.fullmatch(r"(?:这个|一个|相关)?(?:项目|部分|方面|东西|内容|主题|概念|话题|例子|情况|知识点)", term)
                    and not outline.placeholder(term))
    def supported(term):
        return useful(term) and key(term) in evidence and not invalid_keyword(term, spoken)

    title = row.get("title", "")
    if scene_routing.is_software(row) or (row.get("shot_spec") or {}).get("kind") == "data":
        # Preserve actual control names, data labels, values and their references.
        if outline.housekeeping(title, spoken):
            options = [(row.get("teaching") or {}).get("title"), *outline.candidates(spoken)]
            row["title"] = next((word for word in options if supported(word)), "")
        return row
    links = row.get("relations") or []
    hints = row.get("point_triggers", [])
    had_nodes = bool(row.get("points"))
    keep = []
    for i, point in enumerate(row.get("points", [])):
        if useful(point) and (not invalid_copy(point, spoken) or links):
            keep.append(i)
    if len(keep) != len(row.get("points", [])):
        mapping = {old+1: new+1 for new, old in enumerate(keep)}
        row["points"] = [row["points"][i] for i in keep]
        row["point_triggers"] = [hints[i] if i < len(hints) else "" for i in keep]
        row["relations"] = [{**edge, "point": mapping[edge["point"]],
                             **({"from_point": mapping[edge["from_point"]]} if edge.get("from_point") else {})}
                            for edge in links if edge["point"] in mapping
                            and (not edge.get("from_point") or edge["from_point"] in mapping)]
        if not row["relations"]:
            row["layout"] = "list" if len(keep) > 1 else "focus"
        else:
            apply_relations(row)
    if not useful(row.get("screen")):
        row["screen"] = ""
    if not useful(row.get("root")):
        row["root"] = ""
    terms = [word for word in row.get("keywords", []) if supported(word)]
    focus = [term for term in (row.get("teaching") or {}).get("focus", []) if supported(term)]
    if not useful(title):
        topic = (row.get("teaching") or {}).get("title")
        candidates = [topic, *focus, row.get("screen"), *row.get("points", []), *terms, *outline.candidates(spoken)]
        row["title"] = next((word for word in candidates if supported(word)), "")
    if row.get("screen") == row["title"]:
        row["screen"] = ""
    if row.get("points") == [row["title"]] and not row.get("relations"):
        row.update(points=[], point_triggers=[], layout="focus")
    if had_nodes and not (row.get("points") or row.get("screen") or row.get("narrative")):
        # A failed list may be replaced only by the director's grounded teaching
        # targets. Never pad the frame with every extracted search term.
        targets = [term for term in dict.fromkeys(focus) if key(term) not in key(row["title"])]
        if targets:
            row.update(points=targets, point_triggers=targets.copy(), layout="list" if len(targets)>1 else "focus")
    if row.get("shot_spec"):
        spec = row["shot_spec"]
        spec["items"] = [item for item in spec.get("items", []) if useful(item.get("label"))
                         and (item["label"] != row["title"] or row.get("points"))]
    # Keywords are aids for the renderer, not a second row of disconnected tags.
    shown = [row["title"], row.get("screen", ""), row.get("root", ""), *row.get("points", [])]
    row["keywords"] = [word for word in terms if any(key(word) in key(text) for text in shown)
                       or outline.NUMBER.search(word) or outline.NEG.search(word)]
    return row


def review_copy(row, shot):
    """Clean legacy draft copy before displaying, approving, or assembling it."""
    if (not (row.get("narrative") or row.get("metaphor") or row.get("interaction"))
            and (row.get("shot_spec") or {}).get("kind") != "data" and not scene_routing.is_software(row)
            and (not row.get("relations") or all(link.get("kind") == "parallel" for link in row["relations"]))
            and (dependency := outline.prerequisite(row.get("spoken", ""), shot + 1))):
        if len(row.get("points", [])) == 2 and not copy_issue(row):
            dependency["points"] = row["points"]
            dependency["keywords"] = row.get("keywords") or row["points"].copy()
        if row.get("title") and not invalid_copy(row["title"], row["spoken"]):
            dependency["title"] = row["title"]
        updated = {**row, **dependency, "shot_spec": {"kind":"concept", "items":[]}}
        local = [{**link, "from_shot": 1} for link in dependency["relations"]]
        links = relations(local, [updated], 0, 2)
        if links:
            updated["relations"] = [{**link, "from_shot": shot+1} for link in links]
            return updated
    if outline.needs_plan(row):
        fallback = local_copy(row, shot)
        updated = {"root":"", "point_triggers":[], "points":[], "screen":"", **row, **fallback,
                   "shot_spec":{"kind":"concept","items":[]},
                   "review_note":"原分镜缺少画面方案，已按旁白本地提取关键词，请核对。"}
        if scene_routing.is_software(row):
            updated.update(layout="software", shot_spec={"kind": "software", "items": []})
        if outline.needs_plan(updated):
            updated["review_note"] = "缺少可用的画面关键词，请补充本镜主题或重试。"
            return updated
        if links := updated.get("relations"):
            # A saved draft can be reviewed independently of the other shots.
            local = [{**link, "from_shot":1} for link in links]
            updated["relations"] = [{**link, "from_shot":shot+1}
                                    for link in relations(local, [updated], 0, len(updated["points"]))]
            apply_relations(updated)
            if scene_routing.is_software(row):
                updated["layout"] = "software"
        return updated
    if not copy_issue(row):
        return row
    revised = concise_copy(dict(row), shot)
    revised["review_note"] = "已去除重复的旁白，请核对画面关键词。"
    return revised


def review_board(board):
    # Original slides supply their own artwork and text, so no generated
    # keyword or relationship fields are required for these shots.
    if board.get("provider") == "ppt-pages":
        return board
    return {**board, "shots": [review_copy(row, i) for i, row in enumerate(board["shots"])]}


def link_fields(raw):
    if not isinstance(raw, dict) or not isinstance(raw.get("kind"), str) or raw["kind"] not in EFFECTS:
        return None
    # Structured replies occasionally encode the same one-based ids as strings.
    raw = dict(raw)
    for field in ("from_shot", "point", "from_point"):
        if isinstance(raw.get(field), str) and re.fullmatch(r"[0-9]{1,4}", raw[field].strip()):
            raw[field] = int(raw[field])
    if type(raw.get("from_shot")) is not int or type(raw.get("point")) is not int:
        return None
    link = {name: raw[name] for name in ("kind", "from_shot", "point")}
    if type(raw.get("from_point")) is int and 1 <= raw["from_point"] <= MAX_POINTS:
        link["from_point"] = raw["from_point"]
    for key, limit in (("from", 170), ("to", 170), ("trigger", 70), ("condition", 35), ("source_label", 28)):
        value = raw.get(key, "")
        link[key] = value.strip()[:limit] if isinstance(value, str) else ""
    return link if link["from"] and link["to"] and 1 <= link["point"] <= MAX_POINTS else None


def relations(raw, reference, index, count):
    current = reference[index]
    result = {}
    for value in (raw if isinstance(raw, list) else [])[:MAX_RELATIONS]:
        link = link_fields(value)
        if not link or outline.false_cause(link) or not 1 <= link["from_shot"] <= index + 1 or link["point"] > count:
            continue
        first = reference[link["from_shot"] - 1]
        source, target = (motion_sync.spoken_text(link[key]) for key in ("from", "to"))
        if (not grounded_excerpt(motion_sync.spoken_text(first["spoken"]), source)
                or not grounded_excerpt(motion_sync.spoken_text(current["spoken"]), target)
                or first is current and source == target):
            continue
        if link["kind"] == "prerequisite" and first is current and count == link["point"] == 2:
            link.setdefault("from_point", 1)
        if link.get("from_point") and (first is not current or link["from_point"] > count
                                     or link["from_point"] == link["point"]
                                     or link["kind"] != "exchange" and link["from_point"] > link["point"]):
            continue
        if outline.sentence(link["source_label"]) or not grounded_excerpt(source, motion_sync.spoken_text(link["source_label"])):
            link["source_label"] = ""
        if link["kind"] == "condition" and not grounded_excerpt(target, motion_sync.spoken_text(link["condition"])):
            continue
        if link["kind"] != "condition":
            link["condition"] = ""
        if not grounded_excerpt(target, motion_sync.spoken_text(link["trigger"])):
            link["trigger"] = link["condition"] or link["to"][:70]
        if link["condition"]:
            before_action = re.split(r"就|则|才|那么|[，,。；;]", link["trigger"], maxsplit=1)[0].strip()
            prefix = motion_sync.spoken_text(before_action)
            if prefix.startswith(motion_sync.spoken_text(link["condition"])) and len(before_action) <= 35:
                link["condition"] = before_action
        match = (motion_sync.find_quoted_anchor(current["cues"], link["to"], link["trigger"],
                                                current["start"], current["end"]) if current.get("cues") else None)
        label, _, effect = EFFECTS[link["kind"]]
        link.update(label=label, effect=effect, at=match[0] if match else None,
                    basis=match[1] if match else "unmatched")
        key = (link["point"], link["kind"], link["from_shot"], source)
        result.setdefault(key, link)
    return sorted(result.values(), key=lambda link: link["point"])


def unmatched_relations(raw, validated):
    if not raw:
        return False
    if not isinstance(raw, list) or len(raw) > MAX_RELATIONS:
        return True
    # Exact repeated edges collapse during layout. Distinct ungrounded
    # clauses must still go through repair even when one sibling is valid.
    fields = [link_fields(link) for link in raw]
    return None in fields or len({tuple(link.items()) for link in fields}) > len(validated)


def apply_relations(row):
    links = row["relations"]
    if not links:
        return
    kinds = {link["kind"] for link in links}
    single_kind = next(iter(kinds)) if len(kinds) == 1 else None
    layout = EFFECTS[single_kind][1] if single_kind else "relations"
    primary = links[0]
    if single_kind in {"condition", "containment", "delegation"}:
        sources = {(link["from_shot"], motion_sync.spoken_text(link["from"])) for link in links}
        if len(sources) > 1 or len({link["point"] for link in links}) < len(row["points"]):
            layout = "relations"
        elif not row.get("root"):
            row["root"] = primary.get("source_label") or row["title"]
    if single_kind == "sequence" and row["layout"] in {"timeline", "cycle"}:
        layout = row["layout"]
    elif single_kind in {"sequence", "cause"}:
        # Only draw a single chain when each step is connected to its predecessor.
        targets = {link["point"] for link in links if link.get("from_point", link["point"]-1) == link["point"]-1}
        if len(row["points"]) < 2 or not set(range(2, len(row["points"])+1)).issubset(targets):
            layout = "relations"
    if single_kind == "example":
        row["trigger"] = primary["trigger"]
    single_point_layouts = {"hierarchy", "containment", "relations", "transfer"}
    row["layout"] = layout if len(row["points"]) >= 2 or layout in single_point_layouts else "focus"
    hints = row["point_triggers"]
    hints.extend([""] * (len(row["points"]) - len(hints)))
    for link in sorted(links, key=lambda link: link["kind"] == "condition"):
        hints[link["point"] - 1] = link["trigger"]
        if link["kind"] != "condition":
            continue
        i = link["point"] - 1
        if split := CONDITION_ACTION.fullmatch(row["points"][i]):
            condition, outcome = (part.strip() for part in split.groups())
            if grounded_excerpt(motion_sync.spoken_text(condition), motion_sync.spoken_text(link["condition"])):
                if grounded_excerpt(motion_sync.spoken_text(link["to"]), motion_sync.spoken_text(condition)):
                    link["condition"] = condition
                row["points"][i] = outcome
