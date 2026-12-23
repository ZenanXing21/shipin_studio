"""Ground storyboard decisions in the approved time windows, without recutting speech."""
from dataclasses import asdict, dataclass
import re

import mg_specs
import motion_sync
import narrative
import scene_routing
import storyboard_visuals as copy
import visual_outline


@dataclass(frozen=True)
class Cue:
    label: str
    quote: str
    at: float  # seconds relative to this shot
    basis: str


@dataclass(frozen=True)
class Scene:
    number: int
    start: float
    end: float
    title: str
    spoken: str
    intent: str
    relations: tuple
    cues: tuple
    actions: tuple
    roles: tuple
    location: str
    schema: int = 1
    metaphor: dict | None = None
    screen_type: str = "text"
    component: str = ""
    highlight_box: dict | None = None

    def record(self):
        return asdict(self)


def locate(row, quote, fallback=0):
    start, end = row["start"], row["end"]
    match = motion_sync.find_quoted_anchor(row.get("cues", []), quote, quote, start, end)
    if match:
        return round(match[0]-start, 3), match[1]
    spoken = motion_sync.spoken_text(row["spoken"])
    pos = spoken.find(motion_sync.spoken_text(quote)) if quote else -1
    return round((end-start)*pos/len(spoken) if spoken and pos >= 0 else fallback, 3), "estimated"


def ground(rows):
    """Reattach a cue to the adjacent shot only with explicit, unique evidence."""
    for row, nxt in zip(rows, rows[1:]):
        if row.get("relations") or not row.get("points") or any(
                scene_routing.is_software(r) or (r.get("shot_spec") or {}).get("kind") == "data" for r in (row, nxt)):
            continue
        now, following = (motion_sync.spoken_text(r["spoken"]) for r in (row, nxt))
        kept = []
        hints = row.get("point_triggers", [])
        for i, label in enumerate(row["points"]):
            hint = hints[i] if i < len(hints) else ""
            token = motion_sync.spoken_text(label)
            if (len(token) >= 2 and token not in now and token in following
                    and (not hint or motion_sync.spoken_text(hint) not in now)
                    and len(nxt.get("keywords", [])) < copy.MAX_POINTS):
                if label not in nxt.setdefault("keywords", []):
                    nxt["keywords"].append(label)
                row["keywords"] = [word for word in row.get("keywords", []) if word != label]
            else:
                kept.append((label, hint))
        if len(kept) != len(row["points"]):
            row["points"] = [label for label, _ in kept]
            row["point_triggers"] = [hint for _, hint in kept]
            row["shot_spec"] = {"kind": "concept", "items": []}
            if len(kept) < 2:
                row["layout"] = "focus"
            if any(motion_sync.spoken_text(word) in motion_sync.spoken_text(row.get("screen", ""))
                   for word in nxt.get("keywords", []) if motion_sync.spoken_text(word) not in now):
                row["screen"] = ""
    return rows


def intent(row, spec):
    links = {link["kind"] for link in row.get("relations", [])}
    text = row["spoken"]
    if spec["kind"] in ("software", "data"):
        return spec["kind"]
    if links & {"condition", "prerequisite"}:
        return "condition"
    if links & {"delegation", "exchange"}:
        return "delegation" if "delegation" in links else "exchange"
    if not links and not row.get("narrative"):
        metaphor = visual_outline.metaphor(row.get("metaphor"), text) or {}
        if metaphor.get("change") in ("累积", "缺口"):
            return "accumulate" if metaphor["change"] == "累积" else "missing"
    if re.search("查证|核实|核查|核对|比对|查无|你一查|检索|查不到|亲自检查|复核", text):
        return "verify"
    if re.search("分岔|分叉|错误的路径|走错路|猜下一个词|预测下一个词", text):
        return "path"
    if row.get("narrative"):
        return "interaction"
    if links:
        return next((k for k in ("containment", "input", "cause", "contrast", "sequence", "parallel", "example")
                     if k in links), "focus")
    if re.search("缺少|缺失|没说清|未填写|不明确|模糊|信息不足|还差", text):
        return "missing"
    if re.search("累积|累计|逐个加入|依次添加|不断增加|堆积|叠加", text):
        return "accumulate"
    if re.search("相比|对比|然而|但其实|但今天|而是|看似|却是|以前.*现在", text):
        return "contrast"
    return {"compare": "contrast", "flow": "sequence", "transfer": "input",
            "hierarchy": "containment", "list": "parallel"}.get(row.get("layout"), row.get("layout") or "focus")


def describe(row, number):
    spec = mg_specs.for_shot(row)
    markers = []
    for i, item in enumerate(spec["items"]):
        label = item["label"]
        quote = item.get("trigger") or label
        if motion_sync.spoken_text(quote) not in motion_sync.spoken_text(row["spoken"]):
            quote = label
        at, basis = locate(row, quote, i*(row["end"]-row["start"])/len(spec["items"]))
        markers.append(Cue(label, quote, at, basis))
    for label in row.get("keywords", []):
        if not any(label == m.label for m in markers):
            markers.append(Cue(label, label, *locate(row, label)))
    story = row.get("narrative", {})
    actions = tuple({**e, "at": at, "until": end}
                    for e, (at, end) in zip(story["actions"], narrative.clock(row))) if story else ()
    software = scene_routing.is_software(row)
    component = ("screenshot-card" if row.get("screenshot_asset") else "interface") if software else ""
    return Scene(number, row["start"], row["end"], row["title"], row["spoken"], "software" if software else intent(row, spec),
                 tuple(row.get("relations", [])), tuple(sorted(markers, key=lambda x: x.at)), actions,
                 tuple(narrative.roles(story)) if story else (), story.get("location", ""),
                 metaphor=visual_outline.metaphor(row.get("metaphor"), row["spoken"]),
                 screen_type=scene_routing.route(row), component=component,
                 highlight_box=scene_routing.highlight_box(row.get("highlight_box")) if software else None)
