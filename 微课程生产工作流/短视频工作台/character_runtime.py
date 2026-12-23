"""Bake a small skeleton to normal Studio keyframes.

World coordinates are in the 1920x1080 editor plane. Angles, in degrees, are
relative to +Y (a relaxed arm); the second FK angle is relative to its parent.
"""
from bisect import bisect_right
from math import acos, atan2, cos, degrees, hypot, radians, sin, sqrt

import model as m

TYPE = "rigged-character"


def fk(origin, lengths, shoulder, elbow):
    x, y = origin
    a, b = lengths
    u, v = radians(shoulder), radians(shoulder+elbow)
    joint = x-a*sin(u), y+a*cos(u)
    return joint, (joint[0]-b*sin(v), joint[1]+b*cos(v))


def ik(origin, lengths, goal, bend=1):
    """Two-link analytic IK. Project unreachable goals onto the reachable annulus."""
    a, b = lengths
    if min(a, b) <= 0:
        raise ValueError("骨骼长度必须大于零")
    dx, dy = goal[0]-origin[0], goal[1]-origin[1]
    distance = min(a+b, max(abs(a-b), hypot(dx, dy)))
    angle = acos(min(1., max(-1., (distance*distance-a*a-b*b)/(2*a*b)))) * (1 if bend >= 0 else -1)
    upper = atan2(-dx, dy)-atan2(b*sin(angle), a+b*cos(angle))
    return degrees(upper), degrees(angle)


def projected_leg(hip, lengths, ankle, side):
    """Project a forward knee bend into the frontal image plane."""
    upper, lower = lengths
    dx,dy = ankle[0]-hip[0],ankle[1]-hip[1]
    distance = hypot(dx,dy)
    ux,uy = (dx/distance,dy/distance) if distance else (0,1)
    reach = min(upper+lower,max(abs(upper-lower),distance,.0001))
    along = (upper**2-lower**2+reach**2)/(2*reach)
    # Most of the flexion is in depth for frontal art. The lateral component
    # keeps the knee distinct without hinging it out to the side.
    lateral = side*.16*sqrt(max(0,upper**2-along**2))
    knee = (hip[0]+ux*along+uy*lateral,hip[1]+uy*along-ux*lateral)
    return knee,(hip[0]+ux*reach,hip[1]+uy*reach)


def center(layer, key=None):
    pose = key or layer
    return pose["x"]+layer["w"]/2, pose["y"]+layer["h"]/2


def pose_at(layer, time):
    """Interpolate the bone pose with the same easing as the Studio player."""
    names = ("x","y","rotation","scale")
    base = {name: layer.get(name,1 if name=="scale" else 0) for name in names}
    keys = layer.get("keys",())
    if not keys:
        return base
    offset = bisect_right(keys,time,key=lambda key:key["t"])
    if offset == 0 or offset == len(keys):
        return {name:keys[0 if offset==0 else -1].get(name,base[name]) for name in names}
    a,b = keys[offset-1:offset+1]
    mix = (time-a["t"])/(b["t"]-a["t"])
    easing = b.get("easing","linear")
    if easing == "smooth":
        mix = mix*mix*(3-2*mix)
    elif easing == "in":
        mix *= mix
    elif easing == "out":
        mix = 1-(1-mix)**2
    return {name:a.get(name,base[name])+(b.get(name,base[name])-a.get(name,base[name]))*mix for name in names}


def segment(piece, t, start, end):
    length = hypot(end[0]-start[0], end[1]-start[1])
    angle = degrees(atan2(start[0]-end[0], end[1]-start[1]))
    if piece["keys"]:
        last = piece["keys"][-1]["rotation"]
        if abs(last-angle) > 180:
            angle += 360 if angle < 0 else -360
    piece["keys"].append({"t": t, "x": (start[0]+end[0]-piece["w"])/2,
                          "y": (start[1]+end[1]-piece["h"])/2,
                          "scale": max(.06, min(3, (length+piece["w"]*.36)/piece["h"])),
                          "rotation": angle, "easing": "smooth"})


def arm(layers, pivot, facing, *, targets=()):
    """Split the near arm at the elbow. Grip events are keyed in stage coordinates."""
    lookup = {p["name"]: p for p in layers}
    upper = lookup.get("左袖") or lookup.get("左臂")
    hand = lookup.get("左手")
    if not upper or not hand:
        return False
    lower = lookup.get("左前臂")
    rest = center(hand)
    if lower is None:
        before = upper["h"]
        upper["h"] = before*.74
        upper["y"] += (before-upper["h"])*.5
        lower = {**upper, "id": m.uid(), "name": "左前臂", "w": upper["w"]*.88}
        layers.insert(layers.index(hand), lower)
    reach = max(hypot(rest[0]-pivot[0], rest[1]-pivot[1]), upper["h"]*1.38)
    lengths = (reach*.59, reach*.53)
    source = {k["t"]: center(hand, k) for k in hand.get("keys", [])}
    if targets:
        source = {t: (x, y) for t, x, y in targets}
    if not source:
        source = {0.: rest}
    upper["keys"], lower["keys"], hand["keys"] = [], [], []
    for t, point in sorted(source.items()):
        # Follow the root during a walk. The key's local wrist offset must not
        # stretch the limb or remain pinned to its original screen position.
        root = lookup.get("上衣") or lookup.get("角色轮廓") or lookup.get("左封面")
        body = next((k for k in (root or {}).get("keys", []) if abs(k["t"]-t) < .001), None)
        anchor = (pivot[0]+body["x"]-root["x"], pivot[1]+body["y"]-root["y"]) if body else pivot
        joint, end = fk(anchor, lengths, *ik(anchor, lengths, point, facing))
        segment(upper, t, anchor, joint)
        segment(lower, t, joint, end)
        hand["keys"].append({"t": t, "x": end[0]-hand["w"]/2, "y": end[1]-hand["h"]/2,
                             "rotation": 0, "scale": 1, "easing": "smooth"})
    return True


def contact(layers, group, targets, *, replace=False, writing=False):
    """Attach a prop to one actor, preserving gestures outside the contact window."""
    rig = group.get("rig")
    if not rig or not targets:
        return
    own = [p for p in layers if p.get("group") == group["id"]]
    if rig["look"]["form"] == "cutout":
        import character_cutout
        character_cutout.contact(own, rig, targets, replace=replace, writing=writing)
        return
    hand = next((p for p in own if p["name"] == "左手"), None)
    if not hand or not any(p["name"] == "左前臂" for p in own):
        return
    first, last = targets[0][0], targets[-1][0]
    rest = [(k["t"], *center(hand, k)) for k in hand["keys"] if k["t"] < first or k["t"] > last]
    arm(own, rig["shoulder"], rig["facing"], targets=targets if replace else rest+list(targets))
    requested = {t for t, _, _ in targets}
    rig["contacts"] = [[k["t"], *center(hand, k)] for k in hand["keys"] if k["t"] in requested]


def normalize(raw, seconds):
    """Accept a bounded rig description only. No scripts or external resources."""
    import character_motion
    import character_skills
    import character_designs
    if not isinstance(raw, dict) or raw.get("type") != TYPE:
        raise ValueError("人物资产类型不正确")
    look = raw["look"]
    form = look["form"]
    if form not in character_designs.FORMS | {"human", "open-book", "mascot", "sprite", "cutout"}:
        raise ValueError("人物造型无效")
    appearance = {k: m.color(look[k]) for k in ("hair", "skin", "clothes", "cover", "paper") if k in look}
    appearance.update({k: bool(look.get(k)) for k in ("long_hair", "glasses", "magnifier", "apron")})
    if look.get("parts"):
        appearance["parts"] = character_motion.native_parts(look["parts"])
    if form == "sprite":
        from character_art import normalize_sprites
        appearance["sprites"] = normalize_sprites(look.get("sprites"))
    if form == "cutout":
        from character_art import ASSET_ID
        import character_cutout
        appearance.update(character_cutout.normalize(look, ASSET_ID))
    clips = []
    for clip in m.entries(raw.get("clips", []), 32):
        start = m.number(clip["start"], 0, m.MAX_SECONDS)
        end = m.number(clip["end"], start, m.MAX_SECONDS)
        if clip["action"] not in character_skills.ACTIONS or clip["face"] not in character_skills.FACES:
            raise ValueError("人物片段动作无效")
        if start < seconds:
            clips.append({"start": start, "end": min(seconds, end), "action": clip["action"], "face": clip["face"]})
    x, y, w, h = raw["bounds"]
    sx, sy = raw["shoulder"]
    return {"type": TYPE, "version": 1, "role": m.string(raw["role"], 100), "clips": clips,
            "look": {**character_motion.DEFAULT, **appearance, "form": form},
            "bounds": [m.number(x,-1920,3840), m.number(y,-1080,2160), m.number(w,1,3840), m.number(h,1,2160)],
            "shoulder": [m.number(sx,-1920,3840), m.number(sy,-1080,2160)],
            "facing": -1 if raw["facing"] == -1 else 1, "compact": raw.get("compact") is True,
            "style": m.string(raw.get("style", "natural"), 24), "tempo": m.string(raw.get("tempo", "neutral"), 24),
            "contacts": [[m.number(t,0,seconds), m.number(a,-1920,3840), m.number(b,-1080,2160)]
                         for t,a,b in m.entries(raw.get("contacts", []), 36) if m.number(t,0,m.MAX_SECONDS) <= seconds]}
