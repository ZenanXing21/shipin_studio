"""Inspect the original silhouette, then exercise its actual weighted bones."""

from math import cos, dist, isfinite, radians, sin

import character_cutout as cutout
import character_runtime as runtime


VERSION = 1


def fit_to_outline(image, joints):
    """Recenter small sideways misses on an isolated limb. Never invent a hidden joint."""
    w, h = image.size
    alpha = image.getchannel("A").point(lambda a: 255 if a >= 90 else 0).tobytes()
    middle = joints["neck"][0]*w
    result = dict(joints)
    for side, sign in zip(cutout.SIDES, (-1,1)):
        for name in ("elbow","wrist","knee","ankle"):
            key = side+"_"+name
            x,y = joints[key]
            arm = name in ("elbow","wrist")
            if arm and not joints[side+"_shoulder"][1] < y < joints[side+"_hip"][1]+.1:
                continue
            centers = []
            # Use neighboring scanlines so a gap in a sleeve or a stray pixel
            # cannot pull an anchor onto a different part of the picture.
            for row in range(round(y*h)-2,round(y*h)+3):
                if not 0 <= row < h:
                    continue
                runs = cutout.opaque_runs(alpha[row*w:(row+1)*w])
                torso = any(lo <= middle < hi for lo,hi in runs)
                spans = [(lo,hi) for lo,hi in runs if sign*(lo-middle)>0 and sign*(hi-middle)>0]
                if torso != arm or len(spans) != 1:
                    continue
                lo,hi = spans[0]
                if .012*h <= hi-lo <= .16*h:
                    centers.append((lo+hi)/2)
            if len(centers) < 4 or max(centers)-min(centers) > .025*h:
                continue
            mid = sum(centers)/len(centers)
            if .006*h < abs(mid-x*w) < .075*h:
                result[key] = (mid/w,y)
    return cutout.joint_map(result)


def check_landmarks(image, joints):
    """A point can be opaque and still be on a different limb, or on the torso."""
    cutout.validate_reference_pose(image, joints)
    w,h = image.size
    alpha = image.getchannel("A")
    points = {key: (x*w,y*h) for key,(x,y) in joints.items()}
    center,neck = points["neck"]

    def inside(x,y):
        return 0 <= x < w and 0 <= y < h and alpha.getpixel((int(x), int(y))) >= 90

    def length(a,b):
        return dist(points[a],points[b])

    for side, sign in zip(cutout.SIDES,(-1,1)):
        names = [side+"_"+name for name in ("shoulder","elbow","wrist","hip","knee","ankle")]
        shoulder, elbow, wrist, hip, knee, ankle = (points[name] for name in names)
        pit = points[side+"_armpit"]
        if (any(sign*(x-center) <= 0 for x,y in (elbow, hip, knee, ankle, pit))
                or not neck-h*.03 <= shoulder[1] < hip[1]
                or not shoulder[1]-h*.02 < pit[1] < hip[1]
                or abs(pit[0]-shoulder[0]) > .16*h):
            raise ValueError(f"{side} 肩、腋窝或腿部偏离人物这一侧")
        for a,b,c in (names[:3], names[3:]):
            upper,lower = length(a,b),length(b,c)
            if not .45 <= upper/lower <= 2.15 or min(upper,lower) < h*.045:
                raise ValueError(f"{b} 过于靠近相邻关节")
            for start,end in ((a,b),(b,c)):
                x,y = points[start]
                dx,dy = points[end][0]-x,points[end][1]-y
                hits = sum(inside(x+dx*i/12,y+dy*i/12) for i in range(1,12))
                if hits < 9:
                    raise ValueError(f"{start} 到 {end} 的骨段穿出原画轮廓")
        # Test the gap on this side only. A point inside a shirt cannot
        # control a detached sleeve, even if all three joints are opaque.
        gaps = 0
        for i in range(2,10):
            x = elbow[0]+(wrist[0]-elbow[0])*i/10
            y = elbow[1]+(wrist[1]-elbow[1])*i/10
            if any(not inside(center+(x-center)*j/24,y) for j in range(3,23)):
                gaps += 1
        if gaps < 3:
            raise ValueError(f"{side} 前臂和躯干未分开，请核对肘、腕")


def check_parts(art):
    """Spot hands cut off at fingertips or a leg accidentally included in a glove."""
    for side in cutout.SIDES:
        for part, start, end in (("upper","shoulder","elbow"),("lower","elbow","wrist"),
                                 ("thigh","hip","knee"),("shin","knee","ankle"),
                                 ("hand","wrist",None),("shoe","ankle",None)):
            name = side+"_"+part
            x,y,w,h = art["parts"][name][1]
            for joint in (start,end):
                if joint:
                    u,v = art["joints"][side+"_"+joint]
                    # A jacket can cover the thigh up to the crotch. The hip
                    # pivot is still in the pelvis above the visible leg.
                    margin = .15 if joint == "hip" else .08
                    if not (x-.055 <= u <= x+w+.055 and y-margin <= v <= y+h+.08):
                        raise ValueError(f"{name} 图层没有覆盖 {joint} 关节")
            if part in ("hand", "shoe") and (max(w*art["aspect"],h) > .26 or h < .025):
                raise ValueError(f"{name} 轮廓不完整或粘连")
    if not art["mesh"]["triangles"] or len(art["mesh"]["vertices"]) > 3600 or len(art["mesh"]["triangles"]) > 7000:
        raise ValueError("原画网格无法在播放器中完整使用")


def matrix(layer, t):
    before = runtime.center(layer)
    pose = runtime.pose_at(layer,t)
    cx,cy = runtime.center(layer,pose)
    a = cos(radians(pose["rotation"]))*pose["scale"]
    b = sin(radians(pose["rotation"]))*pose["scale"]
    return a,b,cx-a*before[0]+b*before[1],cy-b*before[0]-a*before[1]


def apply(transform,x,y):
    a,b,dx,dy = transform
    return a*x-b*y+dx, b*x+a*y+dy


def check_motion(layers, rig, *, require_contact=False):
    """Measure the same weighted triangles as scene.js, including mid-transition poses."""
    skin = next((part for part in layers if part.get("rig_skin")), None)
    parts = {part["name"]:part for part in layers}
    look = rig["look"]
    contacts = rig.get("contacts", [])
    if not skin or any(label not in parts for label in cutout.NAMES.values()):
        raise ValueError("骨骼动作缺少原画或身体图层")
    if require_contact and not contacts:
        raise ValueError("动作没有落在道具上")
    mesh = look["mesh"]
    bones = [parts[cutout.NAMES[name]] for name in cutout.ORDER]
    times = sorted({k["t"] for layer in bones for k in layer["keys"]})
    if not times:
        raise ValueError("角色没有动作关键帧")
    # Bound cost for long scenes and always inspect prop contacts.
    samples = set(times[::max(1,len(times)//12)] + times[-1:])
    samples.update((a+b)/2 for a,b in list(zip(times,times[1:]))[::max(1,len(times)//8)])
    for t,x,y in contacts:
        samples.add(t)
        error = min(dist((x,y),runtime.center(p,runtime.pose_at(p,t)))
                    for p in (parts["左手"],parts["右手"]))
        if not isfinite(error) or error > max(2,skin["h"]*.012):
            raise ValueError("道具接触点与手掌脱离")
    base = [(skin["x"]+(1-u if skin.get("flip_x") else u)*skin["w"],skin["y"]+v*skin["h"],weights)
            for u,v,weights in mesh["vertices"]]
    def area(points, tri):
        a,b,c = (points[i] for i in tri)
        return (b[0]-a[0])*(c[1]-a[1])-(c[0]-a[0])*(b[1]-a[1])
    areas = [area(base,tri) for tri in mesh["triangles"]]
    total = sum(map(abs,areas))
    if total < 1:
        raise ValueError("骨骼网格面积异常")
    worst = 0
    for t in samples:
        transforms = [matrix(p,t) for p in bones]
        pts = []
        for x,y,weights in base:
            px = py = 0
            for k,weight in weights:
                u,v = apply(transforms[k],x,y)
                px += u*weight
                py += v*weight
            pts.append((px,py))
        bad = 0
        for tri,ref in zip(mesh["triangles"],areas):
            if ref and not .08 <= area(pts,tri)/ref <= 3.5:
                bad += abs(ref)
        worst = max(worst,bad/total)
    if worst > .035:
        raise ValueError("动作中原画网格出现大面积翻折或拉伸，请复查肩肘和腕部")
    return {"poses":len(samples), "contacts":len(contacts), "max_distorted_area":round(worst,5)}


def exercise(art):
    """Drive the fitted drawing through a small reach before installing any asset."""
    look = {**art, "mesh":{**art["mesh"], "asset":"probe"},
            "images":{name:{"box":box,"asset":name} for name,(_,box) in art["parts"].items()}}
    bounds = (0,0,look["aspect"]*600,600)
    layers,_ = cutout.draw(look,bounds,[],1,"probe")
    rig = {"look":look,"bounds":bounds,"facing":1}
    _,points = cutout.geometry(look,bounds)
    results = []
    for side in cutout.SIDES:
        a,b,c = (points[side+"_"+name] for name in ("shoulder","elbow","wrist"))
        reach = dist(a,b)+dist(b,c)
        sign = -1 if side=="left" else 1
        targets = [(t,a[0]+sign*reach*x,a[1]+reach*y) for t,x,y in ((.3,.60,.83),(.6,.74,.72))]
        cutout.contact(layers,rig,targets,replace=True)
        result = check_motion(layers,rig,require_contact=True)
        errors = [dist(target[1:], actual[1:]) for target,actual in zip(targets,rig["contacts"],strict=True)]
        if max(errors) > .12*reach:
            raise ValueError(f"{side} 手掌无法到达试动作目标")
        results.append(result)
    return {"poses":sum(r["poses"] for r in results), "contacts":sum(r["contacts"] for r in results),
            "max_distorted_area":max(r["max_distorted_area"] for r in results)}


class MotionError(ValueError):
    def __init__(self, shot, role, reason):
        self.role = role
        self.reason = reason
        super().__init__(f"第 {shot} 镜的{role}动作检查未通过，{reason}。未替换原时间线。")


def inspect_project(project, records):
    """Inspect the saved keyframes, after prop placement, timing and normalization."""
    for number,(scene,record) in enumerate(zip(project["scenes"], records, strict=True), 1):
        checks = []
        for group in scene["groups"]:
            rig = group.get("rig")
            if not rig or not rig["look"].get("mesh"):
                continue
            layers = [p for p in scene["layers"] if p.get("group") == group["id"]]
            writing = record["program"] == "writing"
            try:
                metrics = check_motion(layers,rig,require_contact=writing)
                if writing:
                    pencil = next((p for p in scene["layers"] if p["name"] == "铅笔"),None)
                    keyboard = next((p for p in scene["layers"] if p["name"] == "键盘"),None)
                    tip = next((p for p in scene["layers"] if p["name"] == "笔尖"),None)
                    ink = [p for p in scene["layers"] if p["name"] == "落笔痕迹"]
                    if not pencil and not keyboard:
                        raise ValueError("书写或输入动作缺少道具")
                    for t,x,y in rig["contacts"]:
                        if pencil and dist((x,y),runtime.center(pencil,runtime.pose_at(pencil,t))) > pencil["h"]*.32:
                            raise ValueError("笔与手掌脱离")
                        if keyboard and not (keyboard["x"] <= x <= keyboard["x"]+keyboard["w"]
                                             and keyboard["y"] <= y <= keyboard["y"]+keyboard["h"]):
                            raise ValueError("输入动作没有落到键盘上")
                    for stroke in ink:
                        start = stroke["start"]
                        finish = start+stroke.get("motion_duration",0)
                        if not tip:
                            raise ValueError("书写动作缺少笔尖")
                        endpoints = [(start,0), (finish,stroke["w"])] if finish > start else [(start,0)]
                        for t,dx in endpoints:
                            px,py = runtime.center(tip,runtime.pose_at(tip,t))
                            if dist((px,py+tip["h"]*.35),(stroke["x"]+dx,stroke["y"]+stroke["h"]/2)) > tip["h"]*.7:
                                raise ValueError("笔尖与落笔痕迹脱离")
                checks.append({"role":rig["role"], **metrics})
            except ValueError as exc:
                raise MotionError(number,rig["role"],str(exc)) from exc
        if checks:
            record["motion_checks"] = checks
