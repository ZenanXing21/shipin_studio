"""Apply subtitle edits requested in the conversation."""

import re
from dataclasses import dataclass
from unicodedata import normalize

import captions
import edits
import model as m
import providers
from motion_sync import spoken_text


QUOTED = re.compile(r"""[「『“"‘']([^」』”"’']+)[」』”"’']""")
MERGE = re.compile(
    r"(?:拼接|连接|连|接|拼|合并|合到|并)(?:到|在)?一起|(?:拼接|连接|连|接|拼|合|并)起来|合并|并入|并到"
    r"|(?:拼接|连接|合|连|接|拼|并)(?:成|为)一(?:条|句|行|个词)|(?:放|写|排|留|拼|连)(?:到|在)?同一[行条句]"
    r"|(?:不要|别|不用)(?:再|被)?(?:拆开|分开|断开|换行|分两行)|拼接")
NUMBER = r"[0-9一二两三四五六七八九十]+"
PAIR = re.compile(rf"第\s*({NUMBER})\s*[条句行]?\s*(?:字幕)?\s*(?:和|与|跟|、|,|到|至|及|\+)\s*第?\s*({NUMBER})\s*[条句行]")
NEIGHBOR = re.compile(r"(上一|前一|下一|后一)[条句行]")
PREFIX = re.compile(rf"^(?:(?:请|麻烦|帮我|给我|把|将|让|字幕(?:里|中)?|第\s*{NUMBER}\s*[行条句]|的|[:，,])\s*)+")
SUFFIX = re.compile(r"(?:\s*(?:这两[条句行](?:字幕)?|这[两几]个字|这个词|要|应该|需要|请|帮我))+$")
NON_MERGE = re.compile(r"如何|怎么|为什么|不要|不用|不必|不需要|不应该|取消|先别|别(?:把|合|连|接|拼)|能否|[?？]|吗[。!！]?$")
OTHER_TARGET = re.compile(r"口播稿|讲稿|配音稿|分镜|镜头|标题|动画|视频|音频|时间线|旁白|图片|模板|文件|素材|配音|代码|片段|第\s*\d+\s*镜")
REPLACE = re.compile(r"替换(?:为|成)|改为|改成|换成|换为|改作")
SPLIT = re.compile(r"(?:后面?|之后|前面?|之前)\s*(?:另起一行|换行|分行|断开|断句|切开|拆开|分开|拆成两[行句条])")
REFLOW = re.compile(
    r"(?:重新|重来|再)[^。！？]{0,12}(?:断句|分句|划分|切分|分段|校准|校时|对齐|对一遍|对一下|对字幕)"
    r"|重(?:断句|切分|分段|划分|校时|对齐)|对不(?:上|准)|(?:没对上|字幕错位|断句不自然|断句不对|断句不准)"
    r"|(?:对(?:得|的)?|时间|断句|划分)[^。！？]{0,8}不(?:是)?(?:很|太|够|那么)?(?:准|准确|自然)"
    r"|不(?:是)?(?:很|太|够)?准[^。！？]{0,10}(?:重新修改|重做|重来)"
)
KEEP_TIME = re.compile(r"(?:别|不要|无需|不用|不必)[^，。；]{0,8}(?:改(?:动)?时间|校时|对齐)|保留(?:原有|原来的?)?时间(?:轴|范围)?")
MAX_LENGTH = re.compile(r"(?:每(?:条|行|句)(?:字幕)?\s*)?(?:不超过|最多|至多|上限)\s*(\d{1,3})\s*(?:个)?字")
LINE_PLAN = (
    '为口播字幕重新断句。结合叙述逻辑、标点和用户给出的断句要求重选边界。'
    '在完整的语义单元后断开。把引导语、否定词、数量与单位放在相关内容一侧，术语和英文单词保持完整。'
    '复核旧断句里被切开的词和引用内容。全文的文字、符号、顺序保持一致，不增删，不改写，只改变行的边界。'
    '行内不要换行。优先遵守用户的确切字数要求。返回 {"lines":["第一条字幕原文","第二条字幕原文"]}。'
)


def instruction(text):
    clean = normalize("NFKC", text)
    masked = QUOTED.sub(lambda match: " " * len(match[0]), clean)
    match = MERGE.search(masked) or SPLIT.search(masked) or REPLACE.search(masked)
    if not match or NON_MERGE.search(masked[:match.start()] + masked[match.end():]):
        return None
    if match.re == REPLACE and len(QUOTED.findall(clean)) != 2:
        return None
    return clean, masked, match


def reflow_request(text):
    request = QUOTED.sub("", normalize("NFKC", text)).strip()
    return bool(REFLOW.search(request) and not re.match(r"^(?:为什么|为何|怎么才能|如何)", request)
                and not re.match(r"^(?:别|不要|无需|不用|不必)(?:再|重新|重)", request))


@dataclass(frozen=True)
class Change:
    index: int
    count: int
    rows: list
    note: str

    def apply(self, cues):
        return [*cues[:self.index], *self.rows, *cues[self.index+self.count:]]

    def label(self, cues):
        before = " / ".join(c["text"] for c in cues[self.index:self.index+self.count])
        after = " / ".join(c["text"] for c in self.rows)
        return f"第 {self.index+1} 条 · {before[:65]} → {after[:65]}"


def explicit_target(text):
    parsed = instruction(text)
    return bool(parsed and not OTHER_TARGET.search(parsed[1]) and (
        PAIR.search(parsed[1]) or "字幕" in parsed[1] or edits.ordinal(parsed[1], "条句行") is not None))


def is_question_or_cancel(text):
    masked = QUOTED.sub("", normalize("NFKC", text))
    return bool((MERGE.search(masked) or SPLIT.search(masked) or REPLACE.search(masked)) and NON_MERGE.search(masked))


def targets_captions(text, cues, recent):
    masked = QUOTED.sub("", normalize("NFKC", text))
    if OTHER_TARGET.search(masked):
        return False
    if reflow_request(text):
        return recent or "字幕" in masked
    parsed = instruction(text)
    if not parsed:
        return False
    if explicit_target(text) or recent:
        return True
    return parsed[2].re != REPLACE and bool(changes(text, cues))


def merge(cues, position, *, word=False):
    left, right = cues[position:position + 2]
    text = (left["text"].rstrip() + right["text"].lstrip() if word
            else captions.join_text(left["text"], right["text"]))
    merged = {"start": left["start"], "end": right["end"], "text": text}
    words = [*left.get("words", []), *right.get("words", [])]
    if retained := m.words_in_cue(words, merged["start"], merged["end"]):
        merged["words"] = retained
    return merged


def cut(cue, offset):
    """Use measured word boundaries when present. Only estimate inside this cue."""
    lines = [cue["text"][:offset].rstrip(), cue["text"][offset:].lstrip()]
    if not all(spoken_text(line) for line in lines):
        return None
    if parts := captions.word_aligned(cue, lines):
        for part in parts:
            if words := m.words_in_cue(cue["words"], part["start"], part["end"]):
                part["words"] = words
        return parts, ""
    weights = [len(spoken_text(line)) for line in lines]
    at = round(cue["start"] + (cue["end"]-cue["start"])*weights[0]/sum(weights), 3)
    if not cue["start"] < at < cue["end"]:
        return None
    return [{"start": cue["start"], "end": at, "text": lines[0]},
            {"start": at, "end": cue["end"], "text": lines[1]}], "新断点按原句时长估算，请试听。"


def stitch(cues, i, a, b):
    """Keep the requested word intact without swallowing two surrounding sentences."""
    left, right = cues[i:i+2]
    if a and b < len(right["text"]):
        choices = []
        for move_left in (True, False):
            split = cut(left, a) if move_left else cut(right, b)
            if not split:
                continue
            (first, last), estimate = split
            rows = ([first, merge([last, right], 0, word=True)] if move_left else
                    [merge([left, first], 0, word=True), last])
            widths = [captions.display_width(row["text"]) for row in rows]
            choices.append(((bool(estimate), max(widths)), rows, estimate))
        if choices:
            _, rows, estimate = min(choices, key=lambda c: c[0])
            return Change(i, 2, rows, f"已调整第 {i+1}、{i+2} 条字幕的断点。" + estimate)
    return Change(i, 2, [merge(cues, i, word=True)], f"已合并第 {i+1}、{i+2} 条字幕。")


def terms(clean, operation):
    quotes = QUOTED.findall(clean)
    if quotes:
        return [part.strip() for part in quotes]
    fragment = clean[:operation.start()].strip(" ，,。！!:")
    if not fragment or not PREFIX.sub("", fragment):
        fragment = clean[operation.end():].strip(" ，,。！!:")
    word = SUFFIX.sub("", PREFIX.sub("", fragment)).strip()
    return re.split(r"\s*(?:和|与|跟|、|\+)\s*", word, maxsplit=1)


def changes(text, cues, *, selected=None):
    """Resolve a local instruction to possible patches, without mutating any cue."""
    parsed = instruction(text)
    if not parsed:
        return []
    clean, masked, operation = parsed
    position = edits.ordinal(masked, "条句行")
    if position is None:
        position = selected
    pieces = terms(clean, operation)
    if operation.re == MERGE:
        if match := PAIR.search(masked):
            numbers = [edits.ordinal(f"第{n}条", "条") for n in match.groups()]
            if None in numbers or abs(numbers[0] - numbers[1]) != 1:
                return []
            positions = [min(numbers)]
        elif neighbor := NEIGHBOR.search(masked):
            step = -1 if neighbor[1] in ("上一", "前一") else 1
            which = [position] if position is not None else [
                i for i, cue in enumerate(cues) if len(pieces) == 1 and pieces[0] and pieces[0] in cue["text"]]
            positions = [min(i, i+step) for i in which]
        else:
            positions = None
        if positions is not None:
            return [Change(i, 2, [merge(cues, i)], f"已合并第 {i+1}、{i+2} 条字幕。")
                    for i in positions if 0 <= i < len(cues)-1]
    if not 1 <= len(pieces) <= 2 or not all(pieces):
        return []
    result = []
    if operation.re in (SPLIT, REPLACE):
        if len(pieces) != (1 if operation.re == SPLIT else 2):
            return []
        for i, cue in enumerate(cues):
            if position is not None and i != position:
                continue
            for hit in re.finditer(re.escape(pieces[0]), cue["text"]):
                if operation.re == REPLACE:
                    updated = cue["text"][:hit.start()] + pieces[1] + cue["text"][hit.end():]
                    row = {"start": cue["start"], "end": cue["end"], "text": updated}
                    result.append(Change(i, 1, [row], f"已修改第 {i+1} 条字幕。"))
                else:
                    offset = hit.start() if "前" in operation[0] else hit.end()
                    if split := cut(cue, offset):
                        result.append(Change(i, 1, split[0], f"已拆分第 {i+1} 条字幕。" + split[1]))
        return result

    word = "".join(pieces)
    if len(word) < 2:
        return []
    # Exact text around the cut, never two arbitrary hits in neighboring lines.
    offsets = [len(pieces[0])] if len(pieces) == 2 else range(1, len(word))
    for i, cue in enumerate(cues):
        left = cue["text"].rstrip()
        if i+1 < len(cues) and position in (None, i, i+1):
            right = cues[i+1]["text"].lstrip()
            for n in offsets:
                if not (0 < n <= len(left) and len(word)-n <= len(right)):
                    continue
                if left.endswith(word[:n]) and right.startswith(word[n:]):
                    result.append(stitch(cues, i, len(left)-n, len(word)-n))
                    break
        if position not in (None, i):
            continue
        for gap in re.finditer(r"\s+", left):
            for n in offsets:
                if left[:gap.start()].endswith(word[:n]) and left[gap.end():].startswith(word[n:]):
                    row = {**cue, "text": left[:gap.start()]+left[gap.end():]}
                    result.append(Change(i, 1, [row], f"已拼接第 {i+1} 条字幕里的文字。"))
                    break
    return result


def reflow_span(request, count):
    masked = QUOTED.sub("", normalize("NFKC", request))
    if match := PAIR.search(masked):
        positions = [edits.ordinal(f"第{number}条", "条") for number in match.groups()]
        if None not in positions and all(0 <= pos < count for pos in positions):
            return min(positions), max(positions) + 1
        raise ValueError("所指的字幕序号不存在")
    position = edits.ordinal(masked, "句条")
    if position is None:
        return 0, count
    if not 0 <= position < count:
        raise ValueError("所指的字幕序号不存在")
    return position, position + 1


def join_cues(cues):
    text = ""
    for cue in cues:
        text = captions.join_text(text, cue["text"])
    return text


def planned_lines(text, previous, request):
    limit = MAX_LENGTH.search(normalize("NFKC", request))
    length = max(1, min(250, int(limit[1]))) if limit else captions.CAPTION_LENGTH
    if not limit and re.search(r"短一点|短一些|短点|更短|太长", request):
        length = 12
    width = length * 2 if limit else None
    compact = re.sub(r"\s+", "", text)
    token_ends, offset = set(), 0
    for token in captions.TEXT_UNITS.finditer(text):
        offset += len(re.sub(r"\s+", "", token[0]))
        token_ends.add(offset)

    def validate(result):
        parts = m.entries(result["lines"], 1000)
        lines, end = [], 0
        for part in parts:
            line = " ".join(m.string(part, 500).split())
            end += len(re.sub(r"\s+", "", line))
            if not spoken_text(line) or end not in token_ends or width and captions.display_width(line) > width:
                raise ValueError("字幕断句切断了术语或超过了长度要求")
            lines.append(line)
        if re.sub(r"\s+", "", "".join(lines)) != compact:
            raise ValueError("字幕断句改变了原文")
        return lines

    previous_lines = [spoken_text(cue["text"]) for cue in previous]
    try:
        _, lines = providers.structured(LINE_PLAN, {
            "request": request, "text": text, "old_lines": [cue["text"] for cue in previous],
            "preferred_line_length": length, "hard_length_limit": bool(limit),
        }, validate, quick=True)
    except providers.StructuredError:
        lines = []
    if not lines or [spoken_text(line) for line in lines] == previous_lines:
        lines = captions.split_script(text, length, strict=bool(limit))
    if not lines:
        raise ValueError("这段字幕没有可重新断句的正文")
    if width and any(captions.display_width(line) > width for line in lines):
        raise ValueError("部分完整术语超过了指定字数，请放宽每条字幕的长度")
    return lines


def realign(request, cues, script, audio, report):
    first, stop = reflow_span(request, len(cues))
    selected = cues[first:stop]
    full = first == 0 and stop == len(cues)
    keep_time = KEEP_TIME.search(request) is not None
    recognized = cues if keep_time else []
    if not keep_time and providers.capabilities().get("asr"):
        report("正在从配音提取新的语音时间戳")
        try:
            recognized = providers.transcribe(audio["path"], seconds=audio["seconds"])
        except (ValueError, OSError):
            pass
    text = join_cues(selected)
    if full:
        for candidate in (script, join_cues(recognized)):
            if candidate and spoken_text(candidate) == spoken_text(text):
                text = candidate
                break
    report("正在按句意重新划分字幕")
    lines = planned_lines(text, selected, request)
    complete = [*(cue["text"] for cue in cues[:first]), *lines, *(cue["text"] for cue in cues[stop:])]
    replacement = None
    if recognized and (aligned := captions.align_recognized(complete, recognized, audio["seconds"])):
        result = aligned[first:first + len(lines)]
        left = cues[first - 1]["end"] if first else 0
        right = cues[stop]["start"] if stop < len(cues) else audio["seconds"]
        if left <= result[0]["start"] and result[-1]["end"] <= right:
            replacement = result
    source = "manual" if keep_time else "asr"
    if replacement is None:
        report("正在按配音停顿估算新的字幕时间")
        left, right = (0, round(audio["seconds"] * 1000)) if full and not keep_time else (
            round(selected[0]["start"] * 1000), round(selected[-1]["end"] * 1000))
        pauses = captions.audio_pauses(audio["path"], audio["seconds"])
        local = [(max(a, left) - left, min(b, right) - left) for a, b in pauses if a < right and b > left]
        estimated = captions.align_lines(lines, (right - left) / 1000, local)
        replacement = [{**cue, "start": round(cue["start"] + left / 1000, 3),
                         "end": round(cue["end"] + left / 1000, 3)} for cue in estimated]
        source = "manual" if keep_time else "script"
    return [*cues[:first], *replacement, *cues[stop:]], source
