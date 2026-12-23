"""Decide what needs a new visual before consulting the speech clock."""
from bisect import bisect_right
import re

import lesson_structure
import model
import motion_sync
import providers
import visual_outline


DIRECTOR = (
    "你是教学视频导演。先读完整 narration，按观众需要理解的独立问题或画面任务划分镜头。"
    "新主题、新案例、视角变化或实际操作对象切换才另起一镜。没有新信息就保留原画面。"
    "同一问题的条件和结果、因果链、对比双方、连续操作和例证可以在同一画面完成。"
    "通读全片后比较相邻及隔一镜的画面任务。区分人物遇到的问题、解决问题的实际操作、独立的几项收益、"
    "新旧方式的对照。由原理转向应用、由好处转向对照类比时另起一镜。多项收益各自有原因，不能串成前后步骤。"
    "句号、称呼、过渡、预告、求关注、告别不构成画面任务。不要为收尾编造总结页。"
    "每个 section 只写一个明确的知识目标，title 为具体知识点，goal 写出观众要看懂什么。"
    "focus 只选最值得单独放到大屏幕上的 0 到 3 个短语，须是本段原词，保留数字单位、否定和关键条件。"
    "没有新知识时不填。不要摘出泛指的词，不要用创作提示代替知识内容。"
    "第一项 begin 为空。以后每项 begin 逐字摘录新内容开头的连续原文，尽量 8 至 18 字，需能唯一定位。"
    "不输出时间、字数或字幕编号。可只返回一个 section。"
    '只返回 {"sections":[{"begin":"","title":"具体知识点","goal":"画面要说清的事","focus":["原词"],'
    '"purpose":"opening/definition/example/process/comparison/cause/summary/context",'
    '"relation":"sequence/input/delegation/exchange/containment/contrast/parallel/condition/cause/prerequisite 或空"}]}。'
)
# Match a topic change, not a punctuation mark, elapsed time, or caption count.
TOPIC = re.compile(
    r"(?:第[一二三四五六七八九十\d]+(?:种|类|个原因|个问题|个方面|个案例|个误区|个特点|个模式|个方法|点)"
    r"|(?:换一?个|再举一?个|另一个)(?:案例|例子|问题|场景|话题)"
    r"|接下来(?:我们)?(?:看|对比|演示|介绍|讲|讨论|学习)|下面(?:我们)?(?:看|讲|介绍|演示)"
    r"|回到(?:刚才|最初|前面)|再来看|首先(?!要|得|必须|需要)|其次|最后(?:总结|回顾|来看)|总结一下|我们来小结"
    r"|(?:随后|再|然后|接着|之后)(?=去|前往|转到|来到|走进|进入|回到|赶往|出发到|抵达)"
    r"|(?:随后|再|然后|接着|之后)(?=(?:按[^，。；！？]{1,12})?(?:分派|调度|派发|指派|分配|委派|下发)))"
)
DEPENDENT = re.compile(r"^(?:才(?:能|会|可以)|所以|因此|从而|就会|那么就|否则|而无需|并且|也就是|而是|进而|才能够|于是)")
# Strong changes of teaching task survive even when the director folds a
# comparison into the last item of a list. Require evidence for both sides.
PIVOT = re.compile(
    r"(?:为了解决(?:这个|这一|上述|前面这个)问题|(?:这样做|这么做|这种做法|这样一来)(?:会)?有"
    r"[^。！？]{0,12}?(?:好处|优势|优点|收益)|"
    r"(?:所以|因此)?(?:你|我们|大家)?可以这样理解[，,：:。\s]*(?=[^。！？]{0,15}(?:原来|以前|传统|过去|之前|旧版|一种))"
    r"(?=[\s\S]{1,85}(?:而|相比|另一种|现在|新版|反过来)))"
)
SIGNOFF = re.compile(
    r"(?:感谢(?:大家|各位|您|你)?(?:的)?(?:收看|观看|聆听|支持)|谢谢(?:大家|各位)(?:的(?:收看|观看|聆听))?"
    r"|(?:我们|咱们)?下(?:期|节|次|一节|一期)(?:视频|课|课程)?(?:再见|见|再会)|再见[啦了哦吧]?[。！!，,\s]*$"
    r"|(?:欢迎|别忘了|记得|请|快来)(?:大家|你们|你|您)?(?:一起|在|到|来|去|给我|给我们|在下方|在下面)*"
    r"(?:评论区(?:里|中)?(?:留言|分享|说说|告诉|讨论|交流|聊聊)|关注(?:我|我们|本账号)|点赞|一键三连)"
    r"|(?:今天|本期|以上)(?:的)?(?:视频|课程|分享|内容|介绍)?(?:就)?(?:讲到这里|到这里|到此结束|先到这里)"
    r"|(?:今天|本期)(?:我们)?(?:就)?(?:先)?(?:简单)?(?:介绍|讲|聊|说)到这(?:里|儿)"
    r"|(?:(?:大家|你|您)?(?:如果|要是)?(?:还有|有)(?:什么)?(?:问题|疑问|想法|建议)[，, ]*|^|(?<=[，,]))"
    r"(?:可以|欢迎|不妨|记得|请)(?:大家)?(?:在|到)(?:下方)?评论区(?:里|中)?(?:留言|分享|交流|说说|告诉|讨论|聊聊)"
    r"|(?:以上就是|这(?:个)?就是|今天是|本期是).{0,40}?(?:简单介绍|简要介绍|全部内容)"
    r"|(?:如果|要是)(?:你|您|大家).{0,20}?(?=欢迎|请在|记得|可以在|不妨在).{0,8}?(?:评论区(?:里|中)?(?:分享|留言|说说|告诉|讨论|交流|聊聊)|留言|点赞|关注我)"
    r"|(?:你|您|大家)(?:想|打算|准备|会).{0,24}?(?:呢|吗)?[？?](?=.{0,12}?(?:评论区|留言)))"
)
GREETING = re.compile(r"^(?:(?:各位(?:同学|朋友|老师)?|大家|同学们|朋友们)(?:大家)?好|嗨|哈喽|你好[呀啊]?|好[啦了的][，,。！!\s]+)[，,。！!\s]*")
TRIM = "。！？，、：:；;,.!? \n\t"


def teaching_text(text):
    """Suppress spoken housekeeping, including sign-offs in an unpunctuated transcript."""
    text = GREETING.sub("", text.strip())
    text = re.sub(r"(?:你|您|大家)(?:最)?(?:想|打算|准备|会)[^。！？?]{0,30}[？?](?=[^。！？?]{0,12}(?:评论区|留言))", "", text)
    # A sign-off is scoped to its clause. Keep an actual conclusion that follows it.
    parts = []
    for part in re.split(r"(?<=[。！？!?\n])", text):
        if match := SIGNOFF.search(part):
            part = part[:match.start()].rstrip(TRIM)
            part = re.sub(r"(?:如果你|如果大家|你们|大家)?(?:还有)?(?:有)?什么(?:疑问|问题|想法|建议)[，, ]*$", "", part)
        if part.strip(TRIM) and not all(visual_outline.housekeeping(s.strip(), part)
                                      for s in re.split("[、，,；;]", part.strip(TRIM)) if s.strip()):
            parts.append(part)
    return "".join(parts).strip()


def offsets(text):
    return [i for i, ch in enumerate(text) for _ in motion_sync.spoken_text(ch)]


def transcript(cues, narration):
    # Retain punctuation from the script only when it agrees with the actual recording.
    raw = "".join(c["text"] for c in cues)
    if narration and motion_sync.spoken_text(raw) == motion_sync.spoken_text(narration):
        return narration.strip()
    return raw


def local_starts(text):
    starts = [(0, {})]
    for found in sorted((*TOPIC.finditer(text), *PIVOT.finditer(text)), key=lambda m: m.start()):
        at = found.start()
        preceding = text[starts[-1][0]:at]
        if found[0] in ("首先", "其次") and PIVOT.match(preceding) and re.search("好处|优势|优点|收益", preceding[:24]):
            continue
        if not teaching_text(preceding).strip(TRIM):
            continue
        if at and text[at-1] in "从到与和比或把、":
            continue
        if len(motion_sync.spoken_text(text[starts[-1][0]:at])) < 4:
            continue
        if re.match(r"第.+?(?:种|类|点)", found[0]) and re.match(r"和第|、第|与第|到第", text[found.end():]):
            continue
        starts.append((at, {}))
    return starts


def validate_starts(result, text):
    sections = result.get("sections") if isinstance(result, dict) else None
    if not isinstance(sections, list) or not 1 <= len(sections) <= model.MAX_PARAGRAPH_SHOTS:
        raise ValueError("逻辑段格式无效")
    normalized, positions = motion_sync.spoken_text(text), offsets(text)
    starts = []
    for item in sections:
        if not isinstance(item, dict) or not all(isinstance(item.get(k), str) for k in ("begin", "title", "goal")):
            raise ValueError("分镜缺少原文或教学目标")
        quote = motion_sync.spoken_text(item["begin"])
        if not starts:
            if quote and not normalized.startswith(quote):
                raise ValueError("首镜须从原稿开头开始")
            at = 0
        else:
            i = normalized.find(quote)
            if len(quote) < 2 or i <= 0 or i >= len(positions) or normalized.find(quote, i+1) >= 0:
                raise ValueError("分镜起点须能从口播原文唯一定位")
            at = positions[i]
            if at <= starts[-1][0]:
                raise ValueError("分镜原文次序错误")
            if not PIVOT.match(text, at) and (DEPENDENT.match(text[at:]) or lesson_structure.CONTINUES.match(text[at:])):
                continue
        hints = {"title": item["title"].strip()[:32], "goal": item["goal"].strip()[:160]}
        if isinstance(item.get("focus"), list):
            hints["focus"] = [term.strip() for term in item["focus"] if isinstance(term, str) and term.strip()][:3]
        for key, options in (("purpose", lesson_structure.PURPOSES), ("relation", lesson_structure.INTENTS)):
            value = item.get(key)
            hints[key] = value if isinstance(value, str) and value in options else ""
        starts.append((at, hints))
    return starts


def keep_paired_benefits(text, starts):
    """One explanatory task can contain two or three independent causal pairs."""
    if len(starts) < 2:
        return starts
    kept = []
    for i,(at,hints) in enumerate(starts):
        if kept and re.match(r"首先|其次|第三[，,、]", text[at:]):
            begin = kept[-1][0]
            end = next((pos for pos,_ in starts[i+1:] if not re.match(r"首先|其次|第三[，,、]", text[pos:])),len(text))
            part = text[begin:end]
            if re.search("好处|优势|优点|收益",part[:32]):
                plan = visual_outline.evidence_outline(part, len(kept))
                if plan and len(plan["relations"]) >= 2 and all(
                        link["kind"] == "cause" for link in plan["relations"]):
                    kept[-1] = (begin, {"title":plan["title"],"purpose":"cause","source":"local"})
                    continue
        kept.append((at,hints))
    return kept


def sections(text, brief, *, use_model=True):
    starts = None
    ready = providers.capabilities() if use_model else {}
    if any(ready.get(name) for name in providers.TEXT_ORDER):
        try:
            _, starts = providers.structured(DIRECTOR, {"narration": text, "brief": brief[:1000]},
                lambda value: validate_starts(value, text), quick=True, timeout=35)
        except (ValueError, OSError):
            pass
    source = "model" if starts else "local"
    starts = starts or local_starts(text)
    if source == "model":
        # Never move a quoted anchor. Add a missing change only if there is
        # enough original content on both sides, not another nearby heading.
        for turn in PIVOT.finditer(text):
            if len(starts) >= model.MAX_PARAGRAPH_SHOTS:
                break
            at = turn.start()
            index = bisect_right([pos for pos, _ in starts], at)
            before = text[starts[index-1][0]:at]
            after = text[turn.end():starts[index][0] if index < len(starts) else len(text)]
            if (index < len(starts) and starts[index][0] <= turn.end()
                    or min(len(motion_sync.spoken_text(part)) for part in (before, after)) < 10):
                continue
            starts.insert(index, (at, {"source": "local"}))
        starts = keep_paired_benefits(text, starts)
    result = []
    for i, (at, hints) in enumerate(starts):
        end = starts[i+1][0] if i+1 < len(starts) else len(text)
        content = teaching_text(text[at:end])
        if not motion_sync.spoken_text(content):
            continue
        if hints.get("focus"):
            hints["focus"] = [term for term in hints["focus"] if motion_sync.spoken_text(term) in motion_sync.spoken_text(content)
                              and not visual_outline.sentence(term) and not visual_outline.housekeeping(term, content)]
        if hints.get("title") and visual_outline.housekeeping(hints["title"], content):
            hints.pop("title")
        result.append((at if result else 0, {"source": source, **hints}))
    return result


def content_rows(rows):
    """Join speech-only rows in a draft without timing. Preserve absolute link targets."""
    kept, numbers, intro = [], {}, ""
    for number, row in enumerate(rows, 1):
        spoken = row.get("spoken", "")
        visible = teaching_text(spoken)
        if spoken and not visible:
            if kept:
                kept[-1]["spoken"] += spoken
            else:
                intro += spoken
            continue
        if visible:
            row["visual_spoken"] = visible
        if intro:
            row["spoken"] = intro + spoken
            intro = ""
        kept.append(row)
        numbers[number] = len(kept)
    if len(kept) != len(rows):
        for row in kept:
            row["relations"] = [{**edge, "from_shot": numbers[edge["from_shot"]]}
                                for edge in row.get("relations", []) if edge["from_shot"] in numbers]
    return kept


def clip_cues(cues, start, end, lo, hi):
    """Slice private timing references only. The actual subtitle track stays intact."""
    parts = []
    offset = 0
    for cue in cues:
        size = len(motion_sync.spoken_text(cue["text"]))
        a, b = max(0, lo-offset), min(size, hi-offset)
        offset += size
        if b <= a or cue["end"] <= start or cue["start"] >= end:
            continue
        part = {**cue, "start": max(start, cue["start"]), "end": min(end, cue["end"])}
        if a or b < size:
            positions = offsets(cue["text"]) + [len(cue["text"])]
            part["text"] = cue["text"][positions[a] if a else 0:positions[b]]
            if "words" in part:
                part["words"] = [word for word in part["words"] if start <= word["start"] < end]
        parts.append(part)
    return parts


def windows(timing, narration, brief, *, use_model=True):
    cues, total = timing["cues"], timing["duration"]
    text = transcript(cues, narration)
    segments = sections(text, brief, use_model=use_model)
    if not segments:
        raise ValueError("口播只有问候或结束语，请补充需要讲解的内容。")
    spoken, clock = motion_sync.speech_clock(cues)
    positions = offsets(text)
    if not clock or len(positions) != len(clock):
        raise ValueError("无法定位分镜原文，请检查口播和时间戳。")
    # Only after semantic planning do we map the chosen words back to the recording.
    boundaries = []
    pauses, count = {}, 0
    for a, b in zip(cues, cues[1:]):
        count += len(motion_sync.spoken_text(a["text"]))
        if a["end"] < b["start"]:
            pauses[count] = round((a["end"]+b["start"])/2, 3)
    for at, hint in segments:
        offset = len(motion_sync.spoken_text(text[:at]))
        if offset >= len(clock):
            continue
        # A preselected change of topic can fall in a pause. Center that cut only
        # when the recording lacks a measured word, never use pauses to create shots.
        t = round(clock[offset][0], 3) if boundaries else 0
        if boundaries and clock[offset][1] != "word" and offset in pauses:
            t = pauses[offset]
        if boundaries and (t-boundaries[-1][0] < .1 or total-t < .1):
            continue
        boundaries.append((t, offset, at, hint))
    boundaries.append((total, len(spoken), len(text), {}))
    out = []
    for (start, lo, at, hint), (end, hi, stop, _) in zip(boundaries, boundaries[1:]):
        # The editor has a 300 s per-scene storage limit. Continue the same visual
        # in extra clips only for this technical limit, never for a caption quota.
        while round(end-start, 3) > model.MAX_SECONDS:
            cap = start+model.MAX_SECONDS
            j = bisect_right(clock, (cap, "\uffff"), lo, hi)
            if j <= lo+1 or clock[j-1][0] <= start+.1:
                raise ValueError("长段落缺少可用的语音时间，请核对配音。")
            k = next((i for i in range(j-1, lo, -1) if clock[i][0] >= start+model.MAX_SECONDS*.65
                      and text[positions[i]-1] in TRIM), j-1)
            boundary = round(clock[k][0], 3)
            out.append((start, boundary, lo, k, at, positions[k], hint))
            start, lo, at, hint = boundary, k, positions[k], {**hint, "continuation": True}
        out.append((start, end, lo, hi, at, stop, hint))
    result = []
    for start, end, lo, hi, at, stop, hint in out:
        fragments = clip_cues(cues, start, end, lo, hi)
        full = text[at:stop].strip()
        content = teaching_text(full)
        if not content and result and end-result[-1]["start"] <= model.MAX_SECONDS:
            result[-1]["end"] = end
            result[-1]["spoken"] += full
            result[-1]["cues"].extend(fragments)
            continue
        if not content and result:
            content = result[-1]["visual_spoken"]
            hint = {**result[-1]["teaching"], "continuation": True}
        result.append({"start": start, "end": end, "anchor": fragments[0]["start"] if fragments else start,
                       "spoken": full, "visual_spoken": content, "cues": fragments,
                       "teaching": hint})
    return result
