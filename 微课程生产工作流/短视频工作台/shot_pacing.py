"""Group adjacent caption cues into teaching shots, using the spoken clock."""
from bisect import bisect_left
import re

import lesson_structure
from motion_sync import spoken_text


MIN_SHOT = 5
TARGET_END = 8
MAX_SHOT = 10
MAX_CUES = 6
SHORT_CUE = 2.5
PAUSE = re.compile(r"[，、；：。！？…,.!?;:]\s*[\"'”’）)】]*\s*$")
NUMBERED = re.compile(r"^\s*(?:[（(]\d+[）)]|\d+[、)）]|\d+\.(?!\d)|第[一二三四五六七八九十\d]+[步项点])")


def split_long_cue(cue):
    start, end, text = cue["start"], cue["end"], cue["text"]
    if round(end - start, 3) <= MAX_SHOT:
        yield cue
        return

    words = cue.get("words", ())
    offsets = [i for i, ch in enumerate(text) for _ in spoken_text(ch)]
    parts = [spoken_text(word["text"]) for word in words]
    measured = bool(parts) and "".join(parts) == spoken_text(text) and len(offsets) == sum(map(len, parts))
    breaks = []
    if measured:
        offset = len(parts[0])
        for previous, word, part in zip(words, words[1:], parts[1:]):
            if 0 < offset < len(offsets):
                pos = offsets[offset]
                strength = 2 if PAUSE.search(text[:pos]) else int(word["start"] - previous["start"] >= .42)
                breaks.append((word["start"], pos, strength))
            offset += len(part)
    else:
        # A plain SRT has cue boundaries only. Use punctuation to estimate
        # an internal boundary; the approved caption on screen is untouched.
        for match in re.finditer(r"[，、；：。！？…,.!?;:]+\s*", text):
            pos = match.end()
            if pos < len(text):
                breaks.append((round(start + (end - start) * pos / len(text), 3), pos, 2))

    def fragment(a, b, lo, hi):
        part = {**cue, "start": a, "end": b, "text": text[lo:hi].strip()}
        if "words" in part:
            part["words"] = [word for word in words if a <= word["start"] < b]
        return part

    at, pos = start, 0
    while round(end - at, 3) > MAX_SHOT:
        target = round(at + TARGET_END, 3)
        options = [(time, offset, strength) for time, offset, strength in breaks
                   if at + MIN_SHOT <= time <= round(at + MAX_SHOT, 3) and pos < offset < len(text)]
        if options:
            stop, offset, _ = max(options, key=lambda item: (item[2], -abs(item[0] - target)))
        else:
            stop = target
            offset = (next((offset for time, offset, _ in breaks if time >= stop), len(text))
                      if measured else round(len(text) * (stop - start) / (end - start)))
        yield fragment(at, stop, pos, offset)
        at, pos = stop, offset
    yield fragment(at, end, pos, len(text))


def teaching_ranges(timing):
    cues = timing["cues"]
    starts = [cue["start"] for cue in cues]
    plan = timing.get("lesson_structure") or {}
    cuts = plan.get("cuts", timing.get("cuts", []))
    teaching = lesson_structure.sections({**timing, "cuts": cuts})
    boundaries = {0: teaching[0] if teaching else {}}
    for cut, section in zip(cuts, teaching[1:]):
        i = bisect_left(starts, cut)
        if 0 < i < len(cues):
            boundaries[i] = section
    indexes = sorted(boundaries)
    for lo, hi in zip(indexes, [*indexes[1:], len(cues)]):
        yield cues[lo:hi], boundaries[lo]


def split_score(cues, stop, cuts):
    if stop == len(cues):
        return 5
    left, right = cues[stop-1], cues[stop]
    if right["start"] in cuts or lesson_structure.TURN.match(right["text"]):
        return 4
    if NUMBERED.match(right["text"]) or PAUSE.search(left["text"]) and right["start"] - left["end"] >= .2:
        return 3
    if right["start"] - left["end"] >= .45:
        return 2
    return int(any(round(cue["end"] - cue["start"], 3) >= SHORT_CUE for cue in (left, right)))


def storyboard_windows_paragraph(timing):
    windows = []
    for original, teaching in teaching_ranges(timing):
        cues = [part for cue in original for part in split_long_cue(cue)]
        starts = [cue["start"] for cue in cues]
        cut_starts = {starts[i] for cut in timing.get("cuts", []) if (i := bisect_left(starts, cut)) < len(cues)}
        lo = 0
        while lo < len(cues):
            start = cues[lo]["start"]
            stops = [(i, round(cues[i-1]["end"] - start, 3))
                     for i in range(lo + 1, min(lo + MAX_CUES, len(cues)) + 1)]
            possible = [(i, span) for i, span in stops if span <= MAX_SHOT]
            candidates = [i for i, span in possible if MIN_SHOT <= span <= TARGET_END]
            # Typical shots stay inside the target range. An indivisible cue
            # or an unbroken thought can use the extra two seconds.
            stop = (max(candidates, key=lambda i: (split_score(cues, i, cut_starts), -i))
                    if candidates else next((i for i, span in possible if span >= MIN_SHOT), possible[-1][0]))
            group = cues[lo:stop]
            window = {"start": start, "end": group[-1]["end"], "cues": group,
                      "spoken": " ".join(cue["text"] for cue in group), "anchor": start}
            if teaching:
                window["teaching"] = teaching
            windows.append(window)
            lo = stop
    return windows
