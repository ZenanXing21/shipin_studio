"""Place editable animation beats on the spoken timeline."""

import re
import unicodedata


QUALIFIER = re.compile(r"(?:尚未|没有|并非|并不|仅在|只有|无需|未|不|无|非|仅|只)$")


def bar_request(text):
    if "进度条" not in text or re.search(
            r"监视器|编辑器|时间线|拖动|拖拽|渲染进度|后台进度|生成进度|章节进度|小节进度|分段进度|怎么|为什么|有没有|能否", text):
        return None
    if re.search(r"关闭|去掉|删掉|隐藏|取消|移除|不要", text):
        return False
    if re.search(r"加|开启|打开|显示|带|保留|设置|改成|改为", text):
        color = re.search(r"#[\da-fA-F]{6}\b", text)
        return {"color": color[0]} if color else {}
    return None


def focus_request(text):
    if re.search(r"怎么|如何|为什么|什么是|是否|[？?]", text):
        return None
    if re.search(r"逐项(?:高亮|聚焦)|逐个高亮|跟着旁白高亮", text):
        return not bool(re.search(r"关掉|关闭|去掉|取消|不要", text))
    target = r"(?:(?:第\s*[一二两三四五六七八九十\d]+\s*镜|这[段镜])(?:的)?\s*)?MG\s*(?:动效|动画)?"
    if re.fullmatch(rf"(?:(?:请|帮我|把|将)\s*){{0,3}}(?:(?:优化|重排)\s*{target}|{target}\s*(?:优化|重排))"
                    r"(?:一下)?[。！!\s]*", text, re.I):
        return True
    return None


def spoken_text(value):
    return "".join(char for char in unicodedata.normalize("NFKC", value).casefold() if char.isalnum())


def occurrences(text, needle):
    offset = text.find(needle)
    while offset >= 0:
        yield offset
        offset = text.find(needle, offset + 1)


def excerpt_occurrences(text, phrase):
    if phrase:
        yield from (at for at in occurrences(text, phrase) if not QUALIFIER.search(text[max(0, at - 2):at]))


def find_anchor(cues, phrase, start, end, *, after=None):
    needle = spoken_text(phrase)
    if not needle:
        return None
    threshold = start if after is None else max(start, after)
    for cue in cues:
        cue_end = cue.get("end", cue["start"])
        if cue_end < threshold or cue["start"] >= end:
            continue
        if words := cue.get("words"):
            phrase_text = ""
            times = []
            for word in words:
                part = spoken_text(word["text"])
                phrase_text += part
                times.extend([word["start"]] * len(part))
            if needle in phrase_text:
                for offset in occurrences(phrase_text, needle):
                    if threshold <= times[offset] < end:
                        return round(times[offset], 3), "word"
                continue
        text = spoken_text(cue["text"])
        for offset in occurrences(text, needle):
            time = cue["start"] + (cue_end - cue["start"]) * offset / len(text)
            effective = max(time, start) if after is None else time
            if threshold <= effective < end:
                return round(effective, 3), "cue" if offset == 0 and effective == time else "estimated"
    return None


def speech_clock(cues):
    """Index normalized narration by word timestamps, interpolating only inside unaligned cues."""
    passages = []
    clock = []
    for cue in cues:
        text = spoken_text(cue["text"])
        if not text:
            continue
        passages.append(text)
        words = cue.get("words") or ()
        parts = [spoken_text(word["text"]) for word in words]
        if "".join(parts) == text:
            clock.extend((word["start"], "word") for word, part in zip(words, parts) for _ in part)
        else:
            duration = cue["end"] - cue["start"]
            clock.extend((cue["start"] + duration * i / len(text), "estimated" if i else "cue")
                         for i in range(len(text)))
    return "".join(passages), clock


def find_quoted_anchor(cues, quote, trigger, start, end, *, after=None):
    """Locate a trigger inside its quoted sentence, including across subtitle lines."""
    quoted = spoken_text(quote)
    target = spoken_text(trigger)
    within = list(excerpt_occurrences(quoted, target))
    if not within:
        return None
    passages, clock = speech_clock(cue for cue in cues if cue["end"] >= start and cue["start"] < end)
    threshold = start if after is None else max(start, after)
    for offset in excerpt_occurrences(passages, quoted):
        for inside in within:
            time, basis = clock[offset + inside]
            if threshold <= time < end:
                return round(time, 3), basis
    return None


def paragraph_beats(cues, points, triggers, marks, start, duration):
    def cue_at(time):
        return next((cue for cue in cues if time < cue["end"]), cues[-1])

    for mark in marks.values():
        cue = cue_at(start + mark["start"])
        if mark["basis"] != "word":
            mark.update(start=cue["start"]-start, basis="cue")
    if 0 not in marks:
        marks[0] = {"start": cues[0]["start"]-start, "cue": triggers[0] if triggers and triggers[0] else points[0],
                    "basis": "estimated"}
    # A label without a verified word belongs with the next grounded beat,
    # or with the last cue if the narrator has already introduced the others.
    upcoming = {"start": max(cues[-1]["start"]-start, marks[max(marks)]["start"])}
    for i in range(len(points)-1, -1, -1):
        if i in marks:
            upcoming = marks[i]
        else:
            marks[i] = {"start": upcoming["start"], "cue": (triggers[i] if i < len(triggers) else "") or points[i],
                        "basis": "estimated"}
    beats = [marks[i] for i in range(len(points))]
    for beat in beats:
        at = beat["start"]
        cue = cue_at(start + at)
        following = next((item["start"] for item in beats if item["start"] > at), duration)
        beat.update(start=round(max(0, min(duration-.02, at)), 3), lead=0,
                    motion_duration=round(max(0, min(.32, duration*.3, cue["end"]-start-at,
                                                    (following-at)*.51)), 3))
    return beats


def arrange(row, points, anchor, duration, *, focus=False):
    if not points:
        return []
    start, end = row["start"], row["end"]
    cues = row.get("cues", [])
    paragraph = row.get("shot_granularity") == "paragraph" and bool(cues)
    triggers = [row.get("trigger", "")] if focus else row.get("point_triggers", [])
    links = {link["point"] - 1: link for link in sorted(row.get("relations", []),
             key=lambda link: link["kind"] == "condition")}
    if focus and links:
        active = next((link for link in links.values() if link["trigger"] == triggers[0]), None)
        links = {0: active} if active else {}
    marks = {}
    last = -.025
    for i, point in enumerate(points):
        hint = triggers[i] if i < len(triggers) else ""
        after = start + last + (-.0001 if paragraph else .021) if marks else None
        if link := links.get(i):
            match = find_quoted_anchor(cues, link["to"], link["trigger"], start, end, after=after)
            if match:
                time, basis = match
                marks[i] = {"start": time-start, "cue": link["trigger"], "basis": basis}
                last = time-start
            if match or row.get("shot_granularity") != "logic":
                continue
            # The target may be a concise screen label. Use its spoken trigger
            # only if unambiguous, never the first occurrence of a repeated word.
            passage, _ = speech_clock(cues)
            candidates = [link.get("trigger"), hint, point]
            hint = next((word for word in candidates if word and spoken_text(word)
                         and passage.count(spoken_text(word)) == 1), "")
            if not hint:
                continue
        for phrase in (hint, point):
            match = find_anchor(cues, phrase, start, end, after=after)
            if row.get("shot_granularity") == "logic" and not match:
                match = find_quoted_anchor(cues, phrase, phrase, start, end, after=after)
            if match:
                time, basis = match
                marks[i] = {"start": time-start, "cue": phrase, "basis": basis}
                last = time - start
                break
    if paragraph:
        return paragraph_beats(cues, points, triggers, marks, start, duration)
    if 0 not in marks:
        earliest = min((item["start"] for item in marks.values()), default=anchor)
        marks[0] = {"start": min(anchor,earliest), "cue": triggers[0] if triggers and triggers[0] else points[0], "basis": "estimated"}
    if row.get("shot_granularity") == "logic":
        # Only verified speech can introduce a new beat. Keep unanchored labels
        # with connected material instead of spacing them out into a sign-off.
        upcoming = marks[max(marks)]["start"]
        for i in range(len(points)-1, -1, -1):
            if i in marks:
                upcoming = marks[i]["start"]
            else:
                marks[i] = {"start": upcoming, "cue": points[i], "basis": "estimated"}
    voiced_end = max((min(end, cue.get("end",end)) - start for cue in cues), default=duration)
    marks[len(points)] = {"start": max(voiced_end, marks[max(marks)]["start"])}
    boundaries = sorted(marks)
    for left, right in zip(boundaries, boundaries[1:]):
        for i in range(left + 1, right):
            time = marks[left]["start"] + (marks[right]["start"] - marks[left]["start"]) * (i - left) / (right - left)
            marks[i] = {"start": time, "cue": triggers[i] if i < len(triggers) and triggers[i] else points[i], "basis": "estimated"}
    rows = [marks[i] for i in range(len(points))]
    for item in rows:
        item["start"] = round(max(0, min(duration - .02, item["start"])), 3)
    for i, item in enumerate(rows):
        following = rows[i+1]["start"] if i + 1 < len(rows) else duration
        previous = rows[i-1]["start"] if i else 0
        gap = item["start"] - previous
        item["motion_duration"] = round(max(.08, min(.32, (following - item["start"]) * .51)), 3)
        item["lead"] = round(max(0, min(.14, (gap - .20) * .24)), 3)
    return rows


def bound_scene(scene, row):
    """Keep entrances within the current spoken beat and the visible layer."""
    seconds = scene["duration"]
    intervals = [(round(cue["start"] - row["start"], 3), round(cue["end"] - row["start"], 3))
                 for cue in row.get("cues", ())]
    if scene.get("transition_in") and intervals:
        scene["transition_in"] = min(scene["transition_in"], intervals[0][1])
    for layer in scene["layers"]:
        motion = layer.get("motion", "none")
        if motion == "none":
            layer.pop("motion_duration", None)
            continue
        at = layer.get("start", 0)
        visible_end = min(seconds, layer.get("end", seconds))
        if intervals:
            origin = round(at - layer.get("beat", {}).get("offset", 0), 3)
            anchored = max(at, origin)
            speech = next((interval for interval in intervals if anchored < interval[1]), None)
            if speech:
                begin, end = speech
                ready = max(anchored, begin)
                if ready <= round(visible_end-.02, 3) and not layer.get("keys"):
                    offset = layer.get("beat", {}).get("offset", 0)
                    layer["start"] = ready
                    if offset and at != ready:
                        layer["beat"]["offset"] = max(-.30, min(.36, round(ready - origin, 3)))
                    at = ready
                visible_end = min(visible_end, end if at >= begin and at >= anchored else at)
            else:
                visible_end = at
        limit = seconds*.3 if motion in ("reveal", "rise", "pop") else 3
        length = round(min(layer.get("motion_duration", .42), limit, visible_end-round(at, 3), 3), 3)
        if length < .06:
            layer["motion"] = "none"
            layer.pop("motion_duration", None)
        else:
            layer["motion_duration"] = length


def reanchor(shot, cues, shot_start):
    beats = {}
    for layer in shot["layers"]:
        if beat := layer.get("beat"):
            key = (layer.get("group"), beat["id"])
            if key not in beats or beat.get("part") == "label":
                beats[key] = layer
    ordered = sorted(beats.items(), key=lambda row: row[1]["start"] - row[1]["beat"].get("offset", 0))
    results, last = {}, {}
    for key, layer in ordered:
        group, _ = key
        beat = layer["beat"]
        previous = last.get(group)
        match = find_anchor(cues, beat["cue"], shot_start, shot_start + shot["duration"], after=previous)
        if match:
            last[group] = match[0] + .021
            results[key] = (match[0] - shot_start, match[1])
    return results
