"""Build editable subtitle drafts from a confirmed script and measured audio pauses."""
import re
import subprocess
from bisect import bisect_left, bisect_right
from difflib import SequenceMatcher
from math import ceil
from unicodedata import east_asian_width

import model as m
from motion_sync import spoken_text


PHRASE_BREAK = re.compile(r"\n+|(?<=[。！？；，、!?])(?=[^。！？；，、!?=])|(?<=[.;,])\s+")
TEXT_UNITS = re.compile(
    r"\d+(?:\.\d+)?\s*(?:%|％|个百分点|万元|分钟|小时|秒|元|天|件|次|人)|"
    r"[A-Za-z0-9_]+(?:[.'-][A-Za-z0-9_]+)*|\s+|.")
SPOKEN_UNITS = re.compile(r"[A-Za-z]+|[0-9]+|[^\W\d_]")
SENTENCE_END = re.compile(r"[。！？!?…．.]\s*$")
LEAD_IN = re.compile(r"^(?:接下来|接着|然后|下面|首先|其次|最后|比如|例如|因此|所以|另外|也就是说)[，、,:：]?$")
CLAUSE_START = re.compile(
    r"接下来|接着|然后|并且|同时|如果|所以|因此|从而|但是|而且|不过|比如|例如|另外|以及|再[把用来去看写做]|"
    r"并(?:[把将用可让打印保存]|分发|分配|交给|转交|提交|接收|返回|汇总|校验|发送)|"
    r"[而且]无(?:需|须)|(?<!无)无需|就(?:可以|能|会)|也(?:可以|能|要)|还(?:可以|能|要)")
SILENCE_EVENT = re.compile(r"silence_(start|end):\s*(-?\d+(?:\.\d+)?(?:e[+-]?\d+)?)")
END_PUNCTUATION = re.compile(r"""[\s。．.，,、；;：:！？!?…—–－〜～~\-·•“”‘’"'「」『』（）《》【】〔〕\[\](){}｛｝]+$""")
EMPHASIS = str.maketrans("?!", "？！")
CAPTION_LENGTH = 16


def display_width(text):
    return sum(2 if east_asian_width(char) in "WF" else 1 for char in text)


def max_width(length):
    return length * 2 + min(length, 12)


def join_text(left, right):
    left, right = left.rstrip(), right.lstrip()
    space = left and right and left[-1].isascii() and left[-1].isalnum() and right[0].isascii() and right[0].isalnum()
    return left + (" " if space else "") + right


def caption_line(text):
    text = " ".join(text.split())
    end = END_PUNCTUATION.search(text)
    if end is None:
        return text
    marks = dict.fromkeys(mark for mark in end[0].translate(EMPHASIS) if mark in "？！")
    return text[:end.start()].rstrip() + "".join(marks)


def script_phrases(script):
    parts = []
    for phrase in PHRASE_BREAK.split(script.strip()):
        phrase = " ".join(phrase.split())
        if not phrase:
            continue
        if parts and (LEAD_IN.fullmatch(parts[-1]) or not SPOKEN_UNITS.search(phrase)):
            parts[-1] = join_text(parts[-1], phrase)
        else:
            parts.append(phrase)
    return parts


def split_phrase(phrase, length, *, strict=False):
    """Allow complete clauses to run past the target width before looking for an internal break."""
    limit = length * 2 if strict else max_width(length)
    parts = []
    while display_width(phrase) > limit:
        total = display_width(phrase)
        target = min(length * 2, total // ceil(total / limit))
        width, candidates, fallback = 0, [], None
        for token in TEXT_UNITS.finditer(phrase):
            if width > limit:
                break
            tail = phrase[token.start():]
            if width and SPOKEN_UNITS.match(tail):
                fallback = token.start()
                if width >= max(4, target // 2) and total - width >= min(8, length):
                    natural = CLAUSE_START.match(tail) or phrase[token.start() - 1].isspace()
                    if natural or strict:
                        candidates.append((0 if natural else 1, abs(width - target), token.start()))
            width += display_width(token[0])
        # A complete clause can wrap on screen. A guessed character boundary
        # would instead leave half a word visible until the next subtitle.
        cut = min(candidates)[2] if candidates else (fallback if strict else None)
        if cut is None:
            break
        parts.append(phrase[:cut].rstrip())
        phrase = phrase[cut:].lstrip()
    return parts + [phrase]


def split_script(script, length=CAPTION_LENGTH, *, strict=False):
    parts = [line for phrase in script_phrases(script) for line in split_phrase(phrase, length, strict=strict)]
    return [line for part in parts if (line := caption_line(part)) and SPOKEN_UNITS.search(line)]


def speech_units(text):
    units = SPOKEN_UNITS.findall(text)
    return max(1, sum(max(1, len(unit) * .45) if unit.isascii() and unit.isalpha() else len(unit)
                      for unit in units))


def audio_pauses(path, seconds):
    args = [m.ff("ffmpeg"), "-hide_banner", "-nostats", "-i", str(path), "-map", "0:a:0",
            "-af", "silencedetect=noise=-38dB:d=0.115", "-f", "null", "-"]
    try:
        probe = subprocess.run(args, capture_output=True, encoding="utf-8", errors="replace",
                               check=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError("无法分析当前配音，请确认音频能正常播放") from exc
    total = round(seconds * 1000)
    pauses, start = [], None
    for kind, stamp in SILENCE_EVENT.findall(probe.stderr):
        point = min(total, max(0, round(float(stamp) * 1000)))
        if kind == "start":
            start = point
        elif start is not None and point > start:
            if pauses and start - pauses[-1][1] <= 25:
                start = pauses.pop()[0]
            pauses.append((start, point))
            start = None
    return pauses


def align_script(script, seconds, pauses, *, length=CAPTION_LENGTH):
    parts = split_script(script, length)
    if not parts:
        raise ValueError("请先确认一份用于配音的口播稿")
    return align_lines(parts, seconds, pauses)


def align_lines(parts, seconds, pauses):
    total = round(seconds * 1000)
    left, right = 0, total
    if pauses and pauses[0][0] <= 35:
        left = pauses[0][1]
    if pauses and pauses[-1][1] >= total - 50:
        right = pauses[-1][0]
    if right - left < max(70, len(parts) * 25):
        raise ValueError("配音中可用的声音过短，无法放置这份字幕")

    gaps = [(begin, end) for begin, end in pauses if left < begin < end < right]
    spoken_at, removed = [], [0]
    for begin, end in gaps:
        spoken_at.append(begin - left - removed[-1])
        removed.append(removed[-1] + end - begin)
    spoken_duration = right - left - removed[-1]
    weights = [speech_units(part) for part in parts]
    weight_total = sum(weights)
    minimum = min(400, (right - left) // (2 * len(parts)))
    clock, used, cues = left, 0, []
    for pos, text in enumerate(parts[:-1]):
        used += weights[pos]
        voiced_target = round(spoken_duration * used / weight_total)
        target = left + voiced_target + removed[bisect_right(spoken_at, voiced_target)]
        earliest = clock + minimum
        latest = right - (len(parts) - pos - 1) * minimum
        window = min(850, max(280, round(spoken_duration * min(weights[pos:pos + 2]) / weight_total * .42)))
        nearby = [(abs(mark - voiced_target), begin, end)
                  for mark, (begin, end) in zip(spoken_at, gaps)
                  if earliest <= begin < end <= latest and abs(mark - voiced_target) <= window]
        if nearby:
            _, begin, end = min(nearby)
            padding = min(40, (end - begin) // 3)
            finish, next_start = begin + padding, end - padding
        else:
            finish = next_start = min(latest, max(earliest, target))
        cues.append({"start": clock / 1000, "end": finish / 1000, "text": text})
        clock = next_start
    cues.append({"start": clock / 1000, "end": right / 1000, "text": parts[-1]})
    return cues


def from_narration(script, audio):
    seconds = audio["seconds"]
    if seconds <= 0:
        raise ValueError("请使用可以读取时长的配音")
    return align_script(script, seconds, audio_pauses(audio["path"], seconds))


def recognition_spans(cues, seconds):
    """Map spoken characters to recognition timestamps, using word boundaries when present."""
    heard, spans, words = [], [], []
    end = 0
    for cue in sorted(cues, key=lambda row: row["start"]):
        start = max(end, cue["start"])
        end = min(seconds, cue["end"])
        text = spoken_text(cue["text"])
        if not text or end <= start:
            end = max(start, end)
            continue
        timed_words = m.words_in_cue(cue.get("words"), start, end)
        tokens = [(piece, word["start"]) for word in timed_words if (piece := spoken_text(word["text"]))]
        if "".join(piece for piece, _ in tokens) != text:
            tokens = [(text, start)]
        for i, (piece, begin) in enumerate(tokens):
            finish = tokens[i + 1][1] if i + 1 < len(tokens) else end
            edges = [begin + (finish - begin) * j / len(piece) for j in range(len(piece) + 1)]
            spans.extend(zip(edges, edges[1:]))
        heard.append(text)
        words.extend(timed_words)
    return "".join(heard), spans, words


def align_recognized(lines, recognized, seconds, *, minimum_coverage=.72):
    """Align newly selected subtitle boundaries to the voice, independent of the old SRT."""
    fragments = [spoken_text(line) for line in lines]
    transcript = "".join(fragments)
    heard, spans, words = recognition_spans(recognized, seconds)
    if not heard or not transcript:
        return None
    if transcript == heard:
        positions = evidence = range(len(heard))
    else:
        size = max(len(transcript), len(heard))
        matches = SequenceMatcher(None, transcript, heard, autojunk=size > 12000).get_matching_blocks()
        if sum(block.size for block in matches) < minimum_coverage * size:
            return None
        positions, evidence = [], []
        for block in matches:
            positions.extend(range(block.a, block.a + block.size))
            evidence.extend(range(block.b, block.b + block.size))
    word_starts = [word["start"] for word in words]
    result, offset, previous_end = [], 0, 0
    for text, fragment in zip(lines, fragments):
        first = bisect_left(positions, offset)
        offset += len(fragment)
        last = bisect_left(positions, offset) - 1
        if first > last:
            return None
        start = round(max(previous_end, spans[evidence[first]][0]), 3)
        end = round(spans[evidence[last]][1], 3)
        if end <= start:
            return None
        cue = {"start": start, "end": end, "text": text}
        matched_words = words[bisect_left(word_starts, start):bisect_left(word_starts, end)]
        if matched_words:
            cue["words"] = matched_words
        result.append(cue)
        previous_end = end
    return result


def combine_fragments(cues):
    rows = []
    for cue in cues:
        if rows:
            previous = rows[-1]
            joined = join_text(previous["text"], cue["text"])
            short = min(display_width(previous["text"]), display_width(cue["text"])) <= 8
            if (cue["start"] - previous["end"] <= .28 and short and not SENTENCE_END.search(previous["text"])
                    and not LEAD_IN.fullmatch(cue["text"].strip())
                    and display_width(joined) <= max_width(CAPTION_LENGTH)):
                rows[-1] = {**previous, "end": cue["end"], "text": joined,
                            "words": [*previous.get("words", []), *cue.get("words", [])]}
                continue
        rows.append(cue)
    return rows


def word_aligned(cue, lines):
    offsets, spoken = {}, ""
    for word in cue.get("words") or ():
        piece = spoken_text(word["text"])
        if piece:
            offsets[len(spoken)] = word["start"]
            spoken += piece
    fragments = [spoken_text(line) for line in lines]
    if spoken != "".join(fragments) or not offsets:
        return None
    starts, offset = [cue["start"]], 0
    for fragment in fragments[:-1]:
        offset += len(fragment)
        if (start := offsets.get(offset)) is None or start <= starts[-1] or start >= cue["end"]:
            return None
        starts.append(start)
    return [{"start": begin, "end": end, "text": line}
            for begin, end, line in zip(starts, [*starts[1:], cue["end"]], lines)]


def compact_recognition(cues, audio):
    """Build single-line ASR subtitles within the original time ranges."""
    rows = [(cue, split_script(cue["text"])) for cue in combine_fragments(cues)]
    pauses = None
    result = []
    for cue, lines in rows:
        if not lines:
            continue
        if len(lines) == 1:
            result.append({**cue, "text": lines[0]})
            continue
        parts = word_aligned(cue, lines)
        if parts is None:
            if pauses is None:
                try:
                    pauses = audio_pauses(audio["path"], audio["seconds"])
                except ValueError:
                    pauses = []
            start, end = round(cue["start"] * 1000), round(cue["end"] * 1000)
            local = [(a - start, b - start) for a, b in pauses if start < a < b < end]
            try:
                estimated = align_lines(lines, (end - start) / 1000, local)
            except ValueError:
                if end - start < len(lines):
                    raise
                edges = [round(i * (end - start) / len(lines)) / 1000 for i in range(len(lines) + 1)]
                estimated = [{"start": a, "end": b, "text": text} for a, b, text in zip(edges, edges[1:], lines)]
            parts = [{**part, "start": round(cue["start"] + part["start"], 3),
                      "end": round(cue["start"] + part["end"], 3)} for part in estimated]
        for part in parts:
            if words := m.words_in_cue(cue.get("words"), part["start"], part["end"]):
                part["words"] = words
            result.append(part)
    return result


def srt_text(cues):
    def timecode(seconds):
        minutes, remainder = divmod(round(seconds * 1000), 60_000)
        hours, minutes = divmod(minutes, 60)
        seconds, millis = divmod(remainder, 1000)
        return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"

    return "\n\n".join(
        f"{i}\n{timecode(cue['start'])} --> {timecode(cue['end'])}\n{cue['text']}"
        for i, cue in enumerate(cues, 1)
    ) + "\n"
