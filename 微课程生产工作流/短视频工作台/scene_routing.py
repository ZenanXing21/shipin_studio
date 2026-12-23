"""Select the simplest screen that can communicate the approved storyboard."""

from math import isfinite

import narrative

DIAGRAM_LAYOUTS = {"flow", "list", "compare", "cycle", "hierarchy", "timeline", "containment",
                   "parallel", "transfer", "relations", "cause"}
DIAGRAM_RELATIONS = {"cause", "condition", "sequence"}
STRUCTURAL_RELATIONS = {"prerequisite", "contrast", "parallel", "containment", "input", "delegation", "exchange"}


def is_software(row):
    if row.get("directed", {}).get("kind") in ("interaction", "columns", "bars"):
        return False
    spec = row.get("shot_spec")
    return row.get("layout") == "software" or isinstance(spec, dict) and spec.get("kind") == "software"


def highlight_box(value):
    fields = ("x", "y", "w", "h")
    if isinstance(value, (list, tuple)) and len(value) == len(fields):
        value = dict(zip(fields, value))
    if not isinstance(value, dict):
        return None
    coordinates = [value.get(key) for key in fields]
    if any(type(n) not in (int, float) or not isfinite(n) or not 0 <= n <= 1 for n in coordinates):
        return None
    x, y, width, height = coordinates
    if not width or not height or x >= 1 or y >= 1 or x + width > 1.000001 or y + height > 1.000001:
        return None
    result = dict(zip(fields, (x, y, min(width, 1-x), min(height, 1-y))))
    if isinstance(trigger := value.get("trigger"), str) and trigger.strip():
        result["trigger"] = trigger.strip()[:100]
    return result


RULES = (
    # A matching screenshot already shows the real controls. A reconstructed
    # UI, diagram or actor would add work and could obscure their actual labels.
    ("screenshot", lambda row, kind: is_software(row) and bool(row.get("screenshot_asset"))),
    # A handoff, writing or checking the source already demonstrates the
    # relationship. A second schematic would obscure the hands and object.
    ("character", lambda row, kind: narrative.acted_event(row)),
    # Links and comparisons need visible structure. Actors or illustrations
    # would add detail without making the direction or conditions clearer.
    ("diagram", lambda row, kind: kind == "process" or row.get("layout") in DIAGRAM_LAYOUTS
     or any(link.get("kind") in DIAGRAM_RELATIONS for link in row.get("relations") or ())
     or not row.get("narrative") and any(link.get("kind") in STRUCTURAL_RELATIONS
                                        for link in row.get("relations") or ())),
    # One metaphor or standalone concept needs a single visual anchor.
    # A diagram implies relationships that the narration did not establish.
    ("illustration", lambda row, kind: bool(row.get("metaphor"))
     or kind == "concept" and not row.get("relations") and not (row.get("narrative") or {}).get("actions")),
    # The narrative supplies someone who acts. A keyed pose carries the
    # action without staging another illustrated scene or simulating a UI.
    ("character", lambda row, kind: bool(row.get("narrative") or row.get("performers"))),
    # A chart makes the values legible on their own. Scenic images and actors
    # add visual weight and can obscure the numbers.
    ("data", lambda row, kind: kind == "data"),
    # With no grounded visual relationship or action, a short label conveys
    # the point without inventing a process, character or illustration.
    ("text", lambda row, kind: True),
)


def route(row):
    choice = (row.get("directed") or {}).get("kind")
    if choice in ("columns", "bars"):
        return "data"
    if choice == "interaction":
        return "character"
    kind = (row.get("shot_spec") or {}).get("kind")
    return next(screen for screen, matches in RULES if matches(row, kind))


def enabled(state):
    return ((state.get("generation") or {}).get("scene_routing") is True
            and (state.get("ppt_binding") or {}).get("mode") != "pages")


def character_rows(state, rows):
    if not enabled(state):
        return [row for row in rows if not is_software(row)]
    return [row for row in rows if not is_software(row) and uses_character(row)]


def uses_character(row):
    return row.get("screen_type") == "character" and bool((row.get("narrative") or {}).get("actions"))
