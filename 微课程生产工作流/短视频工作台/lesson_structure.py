"""Choose teaching boundaries before generating the individual frames."""
import re

import motion_sync
import providers
import visual_outline


TURN = re.compile(r"^(?:(?:那么|几种)\s*[，,：:]\s*)?(?:(?:第[一二三四五六七八九十\d]+(?:种|类|个模式)(?:是|叫|为|[、：:]|[，, ])?)|"
                  r"回到刚才|接下来(?:我们)?(?:看|对比|演示)|最后(?:总结|回顾|来看)|总结一下|我们来小结)")
CONTINUES = re.compile(r"^(?:[并且而](?:将|把|分发|分配|转交|送给|用|输出|需)|"
                       r"并且|从而|而且|而无需|这些结果|这个结果|该结果)")
PURPOSES = {"opening", "definition", "example", "process", "comparison", "cause", "summary", "context"}
INTENTS = {"sequence", "input", "delegation", "exchange", "containment", "contrast",
           "parallel", "condition", "cause", "prerequisite"}

INSTRUCTION = (
    "你是微课分镜导演。依据完整旁白和按时间排列的字幕，先分出教学段，再给每段一个要讲清的问题。"
    "在同一教学段内保留一件连续的事，直到动作结果说完。术语首次宣读或论证转折才换段。"
    "保留比较对象、原料到结果、指挥与回传、同级协商和因果证据。枚举的朗读先后不等于实际流程。"
    "如果实际换了一种模式，切点放在说到新模式的第一条字幕起点。"
    "不要把延续半句的字幕当作下一镜，也不要在前一种模式还没讲完时提前显示下一种标题。"
    "用原有例子串起段落。若已有总结，把它与最后一段新信息分开。末尾可提炼一个已讲过的关键结论。"
    "镜头长度由内容决定，通常五到十五秒。first 是该镜第一条字幕的编号，严格升序，第一镜用 1。"
    "每镜 title 写短而完整的主题，goal 写观众在这一镜要理解的关系。"
    "relation 只在旁白清楚表达时填写。delegation 由上位角色向下派发任务。exchange 同级之间互相提出方案和回应。"
    '返回 {"sections":[{"first":1,"title":"主题","goal":"要理解的关系",'
    '"purpose":"opening/definition/example/process/comparison/cause/summary/context",'
    '"relation":"sequence/input/delegation/exchange/containment/contrast/parallel/condition/cause/prerequisite 或空"}],'
    '"takeaway":{"text":"一句简短结论","evidence":"旁白连续原文"}}。'
)


def plan(timing, brief, max_shots, *, on_plan=None):
    cues, duration = timing["cues"], timing["duration"]
    if duration < 18 or len(cues) < 6:
        return {}
    # Even without a text model, an expressly introduced new mode is a better
    # boundary than the middle of a multi-cue description.
    strong = [i for i, cue in enumerate(cues) if i and TURN.match(cue["text"])]

    def validate(result):
        sections = result.get("sections")
        if not isinstance(sections, list) or not 2 <= len(sections) <= max_shots:
            raise ValueError("教学段数量无效")
        rows, previous = [], 0
        for item in sections:
            if not isinstance(item, dict):
                raise ValueError("教学段格式无效")
            first = item.get("first")
            if (type(first) is not int or not previous < first <= len(cues)
                    or not rows and first != 1):
                raise ValueError("教学段起点无效")
            title, goal = item.get("title"), item.get("goal")
            if not isinstance(title, str) or not isinstance(goal, str):
                raise ValueError("教学段缺少目标")
            purpose, relation = item.get("purpose", ""), item.get("relation", "")
            rows.append({"first": first, "title": title.strip()[:32], "goal": goal.strip()[:160],
                         "purpose": purpose if isinstance(purpose, str) and purpose in PURPOSES else "context",
                         "relation": relation if isinstance(relation, str) and relation in INTENTS else ""})
            previous = first
        takeaway = result.get("takeaway")
        if isinstance(takeaway, dict):
            label, quote = takeaway.get("text"), takeaway.get("evidence")
            spoken = motion_sync.spoken_text("".join(cue["text"] for cue in cues))
            if (isinstance(label, str) and 2 <= len(label.strip()) <= 28 and isinstance(quote, str)
                    and len(key := motion_sync.spoken_text(quote)) >= 4 and key in spoken):
                return rows, label.strip()
        return rows, ""

    ready = providers.capabilities()
    rows, takeaway = [], ""
    if len(cues) <= 520 and any(ready.get(name) for name in providers.TEXT_ORDER):
        if on_plan:
            on_plan()
        try:
            _, result = providers.structured(INSTRUCTION, {"brief": brief[:1000], "max_sections": max_shots,
                "captions": [[i, c["start"], c["text"]] for i, c in enumerate(cues, 1)]}, validate,
                quick=True, timeout=25)
            if result:
                rows, takeaway = result
        except (ValueError, OSError):
            pass
    if not rows and not strong:
        return {}
    # Keep early boundaries for explicit chapter introductions and reject cuts
    # whose next caption starts with a dependent clause.
    candidates = {cues[i]["start"]: {} for i in strong}
    for item in rows[1:]:
        cue = cues[item["first"] - 1]
        if not CONTINUES.match(cue["text"]):
            candidates[cue["start"]] = item
    if not rows:
        candidates.update({at: {} for at in timing["cuts"] if all(abs(at - cues[i]["start"]) >= 3 for i in strong)
                           and not any(c["start"] == at and CONTINUES.match(c["text"]) for c in cues)})
    cuts = []
    for at in sorted(candidates):
        if len(cuts) >= max_shots - 1 or at < 1.5 or duration - at < 1.5:
            continue
        if cuts and at - cuts[-1] < 2:
            if any(cues[i]["start"] == at for i in strong) and cuts[-1] not in {cues[i]["start"] for i in strong}:
                cuts[-1] = at
            continue
        cuts.append(at)
    if not cuts or any(b - a > 300 for a, b in zip([0, *cuts], [*cuts, duration])):
        return {}
    sections = [rows[0] if rows else {}, *(candidates[at] for at in cuts)]
    return {"cuts": cuts, "sections": sections, "takeaway": takeaway}


def sections(timing):
    selected = timing.get("lesson_structure") or {}
    if selected.get("cuts") == timing["cuts"]:
        return selected.get("sections", [])
    return []


def title(hint):
    text = hint.get("title", "") if hint else ""
    return text if text and not visual_outline.sentence(text) else ""
