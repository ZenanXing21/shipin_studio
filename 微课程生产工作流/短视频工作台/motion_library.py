"""Native motion execution. Only a scene template may request a component."""
from collections import Counter

import character_skills
import mg_components
import model as m
import motion_sync


def catalogue():
    # Keep standalone projects separate: they contain sample text and durations.
    import motion_templates
    return {"primitives": list(m.MOTIONS[1:]), "components": sorted(mg_components.BUILDERS),
            "gestures": character_skills.ACTIONS, "expressions": character_skills.FACES,
            "accents": character_skills.EFFECTS,
            "presets": {p.id: p.title for p in motion_templates.PRESETS}}


def draw(component, *args, **kwargs):
    if component not in mg_components.BUILDERS:
        raise ValueError("未注册的镜头组件：" + component)
    return mg_components.draw(component, *args, **kwargs)


def sync_keywords(scene, row):
    """Avoid revealing a later answer in a footnote on the first frame."""
    for layer in scene["layers"]:
        if layer["name"] != "必留关键词":
            continue
        hits = [motion_sync.find_quoted_anchor(row.get("cues", []), term, term, row["start"], row["end"])
                for term in (t.strip() for t in layer.get("text", "").split("·")) if term]
        if any(hits):
            at, basis = max(hit for hit in hits if hit)
            delay = min(scene["duration"]-.02, max(0, at-row["start"]))
            layer.update(start=round(delay, 3), motion="fade", motion_duration=.15)


def audit(scene):
    layers = [v for v in scene["layers"] if not v.get("hidden")]
    used = Counter(v.get("motion") for v in layers if v.get("motion") not in (None, "none"))
    return {"groups": [g.get("motion_component") or g.get("motion_asset") or g["name"] for g in scene["groups"]],
            "characters": [{"id": g["rig_id"], "role": g["rig"]["role"], "form": g["rig"]["look"]["form"],
                            "clips": g["rig"]["clips"], "contacts": g["rig"]["contacts"]}
                           for g in scene["groups"] if g.get("rig")],
            "art": [{"program": v["code_art"], "speed": v.get("art_speed", 1),
                     "from": v.get("start", 0), "to": v.get("end", scene["duration"])}
                    for v in layers if v.get("code_art")],
            "effects": dict(used), "keys": sum(len(v.get("keys", [])) for v in layers),
            "layers": len(layers), "labels": [v["text"] for v in layers if v.get("text")],
            "late": [v["name"] for v in layers if v["type"] == "text" and
                     v.get("end", scene["duration"])-v.get("start", 0) < .24]}
