"""Cut a coherent standing illustration at its measured joints and animate it."""

from collections import Counter
from io import BytesIO
from math import atan2, cos, degrees, hypot, pi, radians, sin

import character_runtime as rig
import model as m
import providers


SIDES = ("left", "right")  # Screen left and right in the unmirrored illustration.
JOINTS = ("neck", "left_shoulder", "left_armpit", "left_elbow", "left_wrist", "left_hip", "left_knee", "left_ankle",
          "right_shoulder", "right_armpit", "right_elbow", "right_wrist", "right_hip", "right_knee", "right_ankle")
NAMES = {"torso": "上衣", "head": "头部"}
for side, prefix in zip(SIDES, ("左", "右")):
    NAMES.update({side+"_"+part: prefix+label for part, label in (
        ("thigh", "腿"), ("shin", "小腿"), ("shoe", "脚"), ("upper", "臂"), ("lower", "前臂"), ("hand", "手"))})
ORDER = ("right_thigh", "right_shin", "right_shoe", "left_thigh", "left_shin", "left_shoe",
         "right_upper", "right_lower", "right_hand", "torso", "head", "left_upper", "left_lower", "left_hand")
SKIN_LAYER = "角色原画"
BINDING_VERSION = 3
NEIGHBORS = {key: {key} for key in ORDER}
for left,right in [("torso","head"),*(pair for side in SIDES for pair in (
    ("torso",side+"_upper"), (side+"_upper",side+"_lower"), (side+"_lower",side+"_hand"),
    ("torso",side+"_thigh"), (side+"_thigh",side+"_shin"), (side+"_shin",side+"_shoe")
))]:
    NEIGHBORS[left].add(right)
    NEIGHBORS[right].add(left)


def png(image):
    out = BytesIO()
    image.save(out, "PNG", optimize=True)
    return out.getvalue()


def matte(raw):
    from PIL import Image, ImageChops, ImageFilter

    with Image.open(BytesIO(raw)) as original:
        if min(original.size) < 380 or max(original.size) > 4096:
            raise ValueError("角色原画需要清晰的全身轮廓")
        image = original.convert("RGBA")
    r, g, b, alpha = image.split()
    dominance = ImageChops.subtract(ImageChops.darker(r, b), g)
    chroma = dominance.point(lambda v: max(0, min(255, int((65-v)*255/39))))
    alpha = ImageChops.multiply(alpha, chroma).filter(ImageFilter.MinFilter(3))
    bounds = alpha.getbbox()
    if not bounds or min(bounds[0], bounds[1], image.width-bounds[2], image.height-bounds[3]) < 3:
        raise ValueError("角色底色未能抠净或全身超出画面")
    image.putalpha(alpha)
    image = image.crop((bounds[0]-3, bounds[1]-3, bounds[2]+3, bounds[3]+3))
    image.thumbnail((850, 850), Image.Resampling.LANCZOS)
    return image


def reference_matte(source):
    """Keep the selected portrait's pixels and remove only a uniform outer background."""
    from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps

    try:
        with Image.open(source) as original:
            if min(original.size) < 128 or max(original.size) > 4096:
                raise ValueError("原画尺寸不适合识别关节，请选择清晰的全身图。")
            image = ImageOps.exif_transpose(original).convert("RGBA")
    except (OSError, Image.DecompressionBombError) as exc:
        raise ValueError("角色原画需使用可读取的 PNG、WebP 或 JPEG 全身图。") from exc
    alpha = image.getchannel("A")
    if sum(alpha.histogram()[:32]) < image.width*image.height*.01:
        rgb = image.convert("RGB")
        corners = [rgb.getpixel((x, y)) for x in (0, rgb.width-1) for y in (0, rgb.height-1)]
        background = corners[0]
        if any(max(abs(a-b) for a, b in zip(background, corner)) > 20 for corner in corners[1:]):
            raise ValueError("原画背景不易和人物分开，请选透明底或纯色底的全身原图。")
        red, green, blue = ImageChops.difference(rgb, Image.new("RGB", rgb.size, background)).split()
        distance = ImageChops.lighter(ImageChops.lighter(red, green), blue)
        mask = ImageOps.expand(distance.point(lambda value: 0 if value <= 14 else 255), border=1)
        ImageDraw.floodfill(mask, (0, 0), 127)
        alpha = mask.crop((1, 1, image.width+1, image.height+1)).point(lambda value: 0 if value == 127 else 255)
        alpha = alpha.filter(ImageFilter.MedianFilter(3))
    bounds = alpha.getbbox()
    if not bounds or min(bounds[2]-bounds[0], bounds[3]-bounds[1]) < 48:
        raise ValueError("原画中未识别到完整的单人轮廓。")
    image.putalpha(alpha)
    image = ImageOps.expand(image.crop(bounds), border=3)
    image.thumbnail((850, 850), Image.Resampling.LANCZOS)
    return image


def joints_from_image(image, *, correction=None):
    instruction = (
        "在这张已裁到全身轮廓的单人插画上标出二维骨骼关节。x、y 相对整张图片左上角，分别用图宽、图高的千分比整数。"
        "left/right 按观看者的左右，不按人物解剖方向。肩关节在肩部内侧，不是袖子外沿。armpit 是手臂与胸廓相接的腋下点。"
        "neck 在颈根。hip 指骨盆两侧的大腿根，若被外衣遮住，应推定裤腰下方的髋关节，不能取围裙或外衣下摆。"
        "knee 和 ankle 指膝和踝的中心。"
        "elbow 和 wrist 指肘弯和袖口腕关节的中心。按图中原有的身材、关节和姿态定位，禁止补造被遮住的肢体。"
        "看不清的关键点返回 null。"
        '输出 {"joints":{"neck":[x,y],...}}，joints 里必须有每个给定键。'
    )
    request = {"关节名": list(JOINTS)}
    if correction:
        instruction += ("上一份标注没有通过骨骼检查。请对照原画重新定位问题部位，"
                        "沿袖子中心线找到肘弯、袖口和手掌交界，沿裤腿中线找到膝和鞋口。"
                        "注意腋窝在躯干与手臂实际分离的位置。重新测量并返回完整坐标。")
        request["上次检查"] = correction
    _, result = providers.analyze_images([("", providers.visual_jpeg(png(image)))], instruction,
        request, timeout=25, max_tokens=1300)
    try:
        joints = {key: tuple(float(v)/1000 for v in result["joints"][key]) for key in JOINTS}
        if any(len(pair) != 2 or any(not 0 <= value <= 1 for value in pair) for pair in joints.values()):
            raise ValueError("关节位置超出人物原画")
        return joints
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("没有识别到完整的人物关节") from exc


def joint_map(raw):
    try:
        result = {key: tuple(m.number(v, 0, 1) for v in raw[key]) for key in JOINTS}
        if any(len(point) != 2 for point in result.values()):
            raise ValueError("关节坐标无效")
        if result["left_shoulder"][0] > result["right_shoulder"][0]:
            for key in ("shoulder","armpit","elbow","wrist","hip","knee","ankle"):
                left,right = "left_"+key,"right_"+key
                result[left],result[right] = result[right],result[left]
        return result
    except (KeyError, TypeError) as exc:
        raise ValueError("骨骼关节不完整") from exc


def validate_pose(joints):
    center, top = joints["neck"]
    for side, sign in zip(SIDES, (-1, 1)):
        shoulder, elbow, wrist, hip, knee, ankle = (joints[side+"_"+k] for k in (
            "shoulder", "elbow", "wrist", "hip", "knee", "ankle"))
        if not (sign*(shoulder[0]-center) > .025 and sign*(wrist[0]-shoulder[0]) > .045
                and .085 < top < .45 and abs(shoulder[1]-top) < .16
                and min(shoulder[1],elbow[1])-.10 < wrist[1] < hip[1]+.22
                and .35 < hip[1] < knee[1]-.08 < ankle[1]-.15 < .85):
            raise ValueError("全身图的姿态不适合绑骨骼，手臂需与躯干留出间隙")


def validate_reference_pose(image, joints):
    """Validate against this silhouette without moving its joints to stock proportions."""
    width, height = image.size
    matte = image.getchannel("A").point(lambda value: 255 if value >= 90 else 0)
    radius = max(2, round(min(width, height)*.025))
    for name, (x, y) in joints.items():
        if name.endswith("_armpit"):
            continue
        px, py = round(x*width), round(y*height)
        if not matte.crop((px-radius, py-radius, px+radius+1, py+radius+1)).getbbox():
            raise ValueError(f"{name} 关节位置和原画轮廓不符，请检查人物是否完整、四肢是否清楚。")
    center, neck_y = joints["neck"]
    for side, sign in zip(SIDES, (-1, 1)):
        shoulder, elbow, wrist, hip, knee, ankle = (joints[side+"_"+name] for name in
                                                    ("shoulder", "elbow", "wrist", "hip", "knee", "ankle"))
        limbs = ((shoulder, elbow), (elbow, wrist), (hip, knee), (knee, ankle))
        if (sign*(shoulder[0]-center) <= .015 or sign*(wrist[0]-center) <= .015
                or min(elbow[1], wrist[1]) < neck_y-.025
                or not shoulder[1] < hip[1] < knee[1] < ankle[1]
                or any(hypot((a[0]-b[0])*width, (a[1]-b[1])*height) < 4 for a, b in limbs)):
            raise ValueError("原画中的肩、肘、腕或腿部关系不清楚，无法安全绑定。")


def center_hinge(a, b, c, aspect, reach):
    """Limit joint estimates to the middle span of a nearly straight limb."""
    dx, dy = (c[0]-a[0])*aspect, c[1]-a[1]
    bx, by = (b[0]-a[0])*aspect, b[1]-a[1]
    length = hypot(dx,dy)
    projected = (bx*dx+by*dy)/max(.0001,length**2)
    along = max(reach[0],min(reach[1],projected))
    normal = (-bx*dy+by*dx)/max(.001,length)
    normal = max(-length*.10,min(length*.10,normal))
    return (a[0]+(along*dx-normal*dy/max(.001,length))/aspect,
            a[1]+along*dy+normal*dx/max(.001,length))


def wrist_seam(matte, elbow, wrist):
    width, height = matte.size
    x, y = wrist[0]*width, wrist[1]*height
    dx, dy = x-elbow[0]*width, y-elbow[1]*height
    distance = hypot(dx,dy)
    if distance < 8:
        return wrist
    ux, uy = dx/distance, dy/distance
    pixels = matte.load()
    reach = round(height*.042)
    rows = []
    for advance in range(-round(height*.036), round(height*.015)+1, 2):
        cx, cy = x+ux*advance, y+uy*advance
        solid = []
        for across in range(-reach,reach+1):
            sx, sy = round(cx-uy*across),round(cy+ux*across)
            if 0 <= sx < width and 0 <= sy < height and pixels[sx,sy] >= 160:
                solid.append(across)
        if len(solid) >= 5:
            offset = (solid[-1]+solid[0])/2
            rows.append((len(solid),advance,(cx-uy*offset,cy+ux*offset)))
    if rows:
        # The cuff is the narrowing before the palm. Keep the visual estimate
        # when the outline does not provide a usable seam.
        thickness,advance,point = min(rows,key=lambda row:row[0]+abs(row[1])*.13)
        if any(later > advance and thicker >= thickness*1.15 for thicker,later,_ in rows):
            return point[0]/width,point[1]/height
    return wrist


def calibrate(image, joints):
    """Bind to the joint inside the drawing, independently of the garment hem."""
    w,h = image.size
    matte = image.getchannel("A")
    middle = round(joints["neck"][0]*w)
    for side, x0, x1 in (("left",0,middle),("right",middle,w)):
        hip, knee, ankle = (joints[side+"_"+key] for key in ("hip","knee","ankle"))
        rows = []
        for y in range(round(max(knee[1]+.045,ankle[1]-.105)*h), round(min(.976,ankle[1]+.035)*h)):
            box = matte.crop((x0,y,x1,y+1)).getbbox()
            if box:
                rows.append((box[2]-box[0], y, (box[0]+box[2])/2+x0))
        if rows:
            narrow, y, x = min(rows)
            if any(width > narrow*1.24 and row > y for width,row,_ in rows):
                ankle = (x/w, y/h)
                joints[side+"_ankle"] = ankle
        neck_y = joints["neck"][1]
        body_span = ankle[1]-neck_y
        if hip[1] > neck_y+body_span*.55:
            hip = (hip[0],neck_y+body_span*.49)
            joints[side+"_hip"] = hip
        joints[side+"_knee"] = center_hinge(hip,knee,ankle,w/h,(.47,.58))
        shoulder,elbow,wrist = (joints[side+"_"+k] for k in ("shoulder","elbow","wrist"))
        rise = min(.022,max(0,shoulder[1]-neck_y-.008)*.56)
        shoulder = (shoulder[0]+(joints["neck"][0]-shoulder[0])*.072,shoulder[1]-rise)
        wrist = wrist_seam(matte,elbow,wrist)
        joints[side+"_shoulder"] = shoulder
        joints[side+"_wrist"] = wrist
        joints[side+"_elbow"] = center_hinge(shoulder,elbow,wrist,w/h,(.45,.56))
    return joints


def opaque_runs(row):
    runs, beginning = [], None
    for x, value in enumerate(row):
        if value >= 18:
            if beginning is None:
                beginning = x
        elif beginning is not None:
            if x-beginning >= 3:
                runs.append((beginning,x))
            beginning = None
    if beginning is not None:
        runs.append((beginning,len(row)))
    return runs


def arm_span(runs, torso, y, shoulder, pit, elbow, wrist, h, sign, detached, *, leg=None):
    # A glove can extend past a short forearm. Distinguish it from the leg on
    # this side using the measured hip and knee, even below the waist.
    depth = .23 if leg else .12
    if y < min(shoulder[1],elbow[1],wrist[1])-h*.025 or y >= wrist[1]+h*depth:
        return None, detached
    a,b = (shoulder,elbow) if y < elbow[1] else (elbow,wrist)
    progress = min(1.25,max(0,(y-a[1])/max(h*.03,b[1]-a[1])))
    center = a[0]+(b[0]-a[0])*progress
    leg_x = None
    if leg and y >= leg[0][1]-h*.035:
        hip, knee = leg
        blend = min(1, max(0, (y-hip[1])/(knee[1]-hip[1])))
        leg_x = hip[0]+blend*(knee[0]-hip[0])
    visible = []
    for lo, hi in runs:
        mid = (lo+hi)/2
        if ((lo, hi) != torso and sign*(mid-shoulder[0]) > (-h*.055 if leg else 0)
                and max(0,lo-center,center-hi) < h*.095
                and (leg_x is None or abs(mid-center) < abs(mid-leg_x))):
            visible.append((lo, hi))
    if visible:
        return (visible[0][0],visible[-1][1]), True
    if torso and not detached and y < pit[1]+h*.14:
        u = min(1,max(0,(y-shoulder[1])/max(h*.03,pit[1]-shoulder[1])))
        seam = shoulder[0]+(pit[0]-shoulder[0])*u
        return ((torso[0],seam) if sign < 0 else (seam,torso[1])), False
    return None, detached


def cut(image, joints, *, source_pose=False):
    from PIL import Image, ImageChops, ImageFilter

    joints = joint_map(joints)
    visible_hips = (joints["left_hip"][1]+joints["right_hip"][1])/2
    if source_pose:
        validate_reference_pose(image, joints)
    else:
        joints = calibrate(image, joints)
        validate_pose(joints)
    w, h = image.size
    points = {name: (x*w, y*h) for name, (x,y) in joints.items()}
    center, neck = points["neck"]
    hips = visible_hips*h
    masks = {name: bytearray(w*h) for name in ORDER}
    arms = []
    for side, sign in zip(SIDES, (-1, 1)):
        shoulder, pit, elbow, wrist = (points[side+"_"+k] for k in ("shoulder", "armpit", "elbow", "wrist"))
        arms.append((side, sign, shoulder, pit, elbow, wrist))
    alpha = image.getchannel("A").tobytes()
    pixels = image.load()
    trunk_color = pixels[round(center),round((neck+hips)/2)][:3]
    arm_colors = {}
    for side,_,shoulder,_,elbow,_ in arms:
        found = pixels[round((shoulder[0]+elbow[0])/2),round((shoulder[1]+elbow[1])/2)]
        if found[3] > 220 and sum((a-b)**2 for a,b in zip(found,trunk_color)) > 45**2:
            arm_colors[side] = found[:3]
    rows = [opaque_runs(alpha[y*w:(y+1)*w]) for y in range(h)]
    torso_runs = [next((run for run in runs if run[0] <= center < run[1]),None) for runs in rows]
    split = next((y for y in range(round(hips-h*.04), round(min(h-3,hips+h*.15)))
                  if all(len(rows[y+i]) >= 2 and torso_runs[y+i] is None for i in range(3))), None)
    pelvis = split + (0 if source_pose else h*.012) if split is not None else hips+h*.042
    detached = dict.fromkeys(SIDES,False)
    limb_cuts = {side: (points[side+"_knee"][1], points[side+"_ankle"][1]) for side in SIDES}
    legs = {side: (points[side+"_hip"], points[side+"_knee"]) for side in SIDES} if source_pose else {}
    omitted = 0
    for y,runs in enumerate(rows):
        spans = []
        if y >= neck:
            for side,sign,shoulder,pit,elbow,wrist in arms:
                span,detached[side] = arm_span(runs,torso_runs[y],y,shoulder,pit,elbow,wrist,h,sign,detached[side],
                                               leg=legs.get(side))
                if span:
                    spans.append((side,shoulder,elbow,wrist,span))
        for lo,hi in runs:
            for x in range(lo,hi):
                arm = next((item for item in spans if item[-1][0] <= x < item[-1][1]), None)
                if arm and (lo,hi) == torso_runs[y] and arm[0] in arm_colors:
                    rgb = pixels[x,y][:3]
                    garment = sum((a-b)**2 for a,b in zip(rgb,trunk_color))
                    sleeve = sum((a-b)**2 for a,b in zip(rgb,arm_colors[arm[0]]))
                    if garment + 18**2 < sleeve:
                        arm = None
                if y < neck:
                    part = "head"
                elif arm:
                    side,shoulder,elbow,wrist,_ = arm
                    past_wrist = (x-wrist[0])*(wrist[0]-elbow[0])+(y-wrist[1])*(wrist[1]-elbow[1]) >= 0
                    past_elbow = (x-elbow[0])*(wrist[0]-shoulder[0])+(y-elbow[1])*(wrist[1]-shoulder[1]) >= 0
                    part = side+("_hand" if past_wrist else "_lower" if past_elbow else "_upper")
                elif y < pelvis and ((lo,hi) == torso_runs[y] or not any(detached.values())):
                    part = "torso"
                elif y < pelvis:
                    omitted += 1
                    continue
                else:
                    side = "left" if x < center else "right"
                    knee,ankle = limb_cuts[side]
                    part = side+("_thigh" if y < knee else "_shin" if y < ankle else "_shoe")
                masks[part][y*w+x] = 255
    foreground = sum(hi-lo for runs in rows for lo,hi in runs)
    if omitted > foreground*.014 or source_pose and not all(detached.values()):
        raise ValueError("角色关节和外轮廓不一致，请使用四肢轮廓清晰的原画。")

    parts = {}
    pad = max(3, round(h*.010))
    for key, flags in masks.items():
        selected = Image.frombytes("L", image.size, bytes(flags))
        box = selected.getbbox()
        if not box or min(box[2]-box[0], box[3]-box[1]) < 4:
            raise ValueError("检测不到完整的" + NAMES[key] + "图层")
        x0, y0, x1, y1 = box
        area = (max(0,x0-pad), max(0,y0-pad), min(w,x1+pad), min(h,y1+pad))
        texture = image.crop(area)
        edge = selected.crop(area).filter(ImageFilter.MaxFilter(pad*2-1))
        texture.putalpha(ImageChops.multiply(texture.getchannel("A"), edge))
        parts[key] = (png(texture), (area[0]/w, area[1]/h, texture.width/w, texture.height/h))
    return {"parts": parts, "joints": joints, "aspect": w/h, "mesh": skin_mesh(image, masks)}


def skin_mesh(image, masks):
    """Weight a continuous texture mesh from the measured body regions."""
    width,height = image.size
    rows = 44
    cols = min(48,max(12,round(rows*width/height)))
    xs = [round(i*width/cols) for i in range(cols+1)]
    ys = [round(i*height/rows) for i in range(rows+1)]
    radius = max(3,round(height/rows*.91))
    vertices, indices, lookup = [], [], {}
    owners = bytearray(width*height)
    for k,name in enumerate(ORDER,1):
        for pixel,flag in enumerate(masks[name]):
            if flag:
                owners[pixel] = k
    neighbors = [{ORDER.index(name) for name in NEIGHBORS[part]} for part in ORDER]

    def vertex(x, y, region):
        counts = [0.]*len(ORDER)
        for yy in range(max(0,y-radius),min(height,y+radius+1),3):
            for xx in range(max(0,x-radius),min(width,x+radius+1),3):
                d2 = (xx-x)**2+(yy-y)**2
                if d2 > radius**2:
                    continue
                owner = owners[yy*width+xx]
                if owner and owner-1 in neighbors[region]:
                    counts[owner-1] += (1 - d2/(radius+1)**2)**2
        ranked = sorted(neighbors[region],key=lambda bone: (-counts[bone], bone))[:3]
        total = sum(counts[k] for k in ranked)
        normalized = [(k,round(counts[k]/total,4)) for k in ranked] if total else [(region,1)]
        weights = tuple((k,value) for k,value in normalized if value)
        key = (x, y, weights)
        if key in lookup:
            return lookup[key]
        lookup[key] = len(vertices)
        vertices.append([x/width,y/height,list(weights)])
        return lookup[key]

    def quad(x0, y0, x1, y1):
        found = Counter(owners[y*width+x] for y in range(y0,y1) for x in range(x0,x1))
        found.pop(0, None)
        if not found:
            return
        region = found.most_common(1)[0][0]-1
        # Subdivide near projected overlaps. The glove and leg can sit a few
        # pixels apart, but they must never share stretch across one triangle.
        if min(x1-x0,y1-y0) >= 4 and any(i-1 not in neighbors[region] and count > 1 for i,count in found.items()):
            mx, my = (x0+x1)//2, (y0+y1)//2
            for left, top, right, bottom in ((x0,y0,mx,my),(mx,y0,x1,my),(x0,my,mx,y1),(mx,my,x1,y1)):
                quad(left, top, right, bottom)
            return
        a,b,c,d = (vertex(x,y,region) for x,y in ((x0,y0),(x1,y0),(x0,y1),(x1,y1)))
        indices.extend([[a,b,c], [b,d,c]])

    for j in range(rows):
        for i in range(cols):
            quad(xs[i],ys[j],xs[i+1],ys[j+1])
    return {"vertices": vertices, "triangles": indices}


def normalize_skin(value, asset_id):
    asset = value.get("asset")
    if not isinstance(asset,str) or not asset_id.fullmatch(asset):
        raise ValueError("角色原画素材无效")
    vertices = []
    for u,v,links in m.entries(value["vertices"],3600):
        weights = [(int(m.number(i,0,len(ORDER)-1)),m.number(weight,0,1)) for i,weight in m.entries(links,3)]
        total = sum(weight for _,weight in weights)
        if total <= 0:
            raise ValueError("角色网格缺少关节权重")
        vertices.append((m.number(u,0,1),m.number(v,0,1),[(i,weight/total) for i,weight in weights]))
    triangles = m.entries(value["triangles"],7000)
    if not vertices or not triangles or any(len(face) != 3 or any(
        type(i) is not int or not 0 <= i < len(vertices) for i in face
    ) for face in triangles):
        raise ValueError("角色网格不完整")
    return {"asset": asset, "vertices": vertices, "triangles": triangles, "bones": [NAMES[key] for key in ORDER]}


def normalize(look, asset_id):
    if not isinstance(look.get("images"), dict) or look["images"].keys() != NAMES.keys():
        raise ValueError("角色图层不完整")
    images = {}
    for key, item in look["images"].items():
        asset = item["asset"]
        x,y,w,h = [m.number(v, 0, 1) for v in item["box"]]
        if not isinstance(asset, str) or not asset_id.fullmatch(asset) or min(w,h) <= 0 or x+w > 1.0001 or y+h > 1.0001:
            raise ValueError("角色图层的位置或素材无效")
        images[key] = {"asset": asset, "box": (x,y,w,h)}
    result = {"images": images, "joints": joint_map(look["joints"]), "aspect": m.number(look["aspect"], .05, 20)}
    if look.get("binding_version") == BINDING_VERSION:
        result["binding_version"] = BINDING_VERSION
    if look.get("source_pose") is True:
        result["source_pose"] = True
    if look.get("mesh"):
        result["mesh"] = normalize_skin(look["mesh"], asset_id)
    return result


def geometry(look, bounds, facing=1):
    left, top, width, height = bounds
    h = min(height, width/look["aspect"])
    w = h*look["aspect"]
    x, y = left+(width-w)/2, top+(height-h)/2
    points = {key: (x+(a if facing == 1 else 1-a)*w, y+b*h)
              for key, (a,b) in look["joints"].items()}
    return (x,y,w,h), points


def angle(a, b):
    return degrees(atan2(a[0]-b[0], b[1]-a[1]))


def difference(after, before):
    return (after-before+180)%360-180


def keyframe(layer, t, before, after, turn=0, scale=1):
    center = rig.center(layer)
    dx, dy = center[0]-before[0], center[1]-before[1]
    theta = radians(turn)
    return {"t": t, "x": after[0]+scale*(dx*cos(theta)-dy*sin(theta))-layer["w"]/2,
            "y": after[1]+scale*(dx*sin(theta)+dy*cos(theta))-layer["h"]/2,
            "rotation": turn, "scale": scale, "easing": "smooth"}


def chain(parts, t, rest, origin, target, *, bend=None, distal_roll=0):
    a,b,c = rest
    sizes = (hypot(b[0]-a[0], b[1]-a[1]), hypot(c[0]-b[0], c[1]-b[1]))
    upper, lower = angle(a,b), angle(b,c)
    if bend is None:
        bend = 1 if difference(lower, upper) >= 0 else -1
    shift = (origin[0]-a[0], origin[1]-a[1])
    neutral = (c[0]+shift[0], c[1]+shift[1])
    if hypot(target[0]-neutral[0], target[1]-neutral[1]) < .02:
        middle, tip = (b[0]+shift[0], b[1]+shift[1]), neutral
    else:
        middle, tip = rig.fk(origin, sizes, *rig.ik(origin, sizes, target, bend))
    upper_turn, lower_turn = difference(angle(origin,middle), upper), difference(angle(middle,tip), lower)
    tip_turn = lower_turn+distal_roll
    return [keyframe(piece,t,start,point,delta) for piece,start,point,delta in zip(
        parts, rest, (origin,middle,tip), (upper_turn, lower_turn, tip_turn))]


def leg_chain(parts, time, rest, hip, ankle, side):
    a,b,c = rest
    upper = hypot(b[0]-a[0],b[1]-a[1])
    lower = hypot(c[0]-b[0],c[1]-b[1])
    dx,dy = hip[0]-a[0],hip[1]-a[1]
    if hypot(ankle[0]-(c[0]+dx),ankle[1]-(c[1]+dy)) < .02:
        knee,foot = (b[0]+dx,b[1]+dy),ankle
    else:
        knee,foot = rig.projected_leg(hip,(upper,lower),ankle,side)
    upper_turn = difference(angle(hip,knee),angle(a,b))
    lower_turn = difference(angle(knee,foot),angle(b,c))
    return [
        keyframe(parts[0],time,a,hip,upper_turn,hypot(knee[0]-hip[0],knee[1]-hip[1])/upper),
        keyframe(parts[1],time,b,knee,lower_turn,hypot(foot[0]-knee[0],foot[1]-knee[1])/lower),
        keyframe(parts[2],time,c,foot),
    ]


GESTURES = {
    "指向": (.91, .31), "展示": (.60, .28), "举起": (.54, -.49), "挥手": (.63, -.31),
    "招呼": (.57, -.22), "回应": (.55, .43), "递交": (.74, .46), "接取": (.54, .55),
    "倾听": (.38, -.28), "思考": (.38, -.12), "查看": (.51, .44), "书写": (.55, .73),
    "输入": (.62, .60), "选择": (.78, .27), "点击": (.75, .31), "倾倒": (.63, .31),
    "搅拌": (.56, .68), "推开": (.91, .28), "放下": (.66, .65),
}


def smooth(value):
    p = min(1,max(0,value))
    return p*p*(3-2*p)


def planted_steps(time, walks, legs, height):
    """Move each foot only during its own swing, in scene coordinates."""
    feet = {side: rest[2] for side, rest in legs.items()}
    if not walks:
        return 0,0,0,feet
    stance = abs(feet["right"][0]-feet["left"][0])
    travel = min(height*.15,stance*.94,height*.26/len(walks))
    root_x, lean, active = 0,0,0
    for step in walks:
        phase = min(1,max(0,(time-step.start)/(step.end-step.start)))
        root_x += travel*(1-smooth(phase))
        if 0 < phase < 1:
            lean = -2.6*sin(pi*phase)
            active = sin(2*pi*phase)
        for index, side in enumerate(SIDES):
            swing = min(1,max(0,2*phase-index))
            x,y = feet[side]
            feet[side] = (x+travel*(1-smooth(swing)),y-height*.023*sin(pi*swing)**2)
    return root_x,lean,active,feet


def shift_body(point, origin, dx, dy, angle_degrees):
    x,y = point[0]-origin[0],point[1]-origin[1]
    theta = radians(angle_degrees)
    return (origin[0]+dx+x*cos(theta)-y*sin(theta),
            origin[1]+dy+x*sin(theta)+y*cos(theta))


def draw(look, bounds, steps, seconds, group):
    (left,top,width,height), points = geometry(look,bounds)
    parts = {}
    for name in ORDER:
        image = look["images"][name]
        x,y,w,h = image["box"]
        parts[name] = {"id":m.uid(),"group":group,"type":"image","name":NAMES[name],
                       "asset":image["asset"],"fit":"contain","color":"#ffffff",
                       "x":left+x*width,"y":top+y*height,"w":w*width,"h":h*height,"keys":[]}
    times = {0, round(max(0, seconds-.001),3)}
    samples = max(2,min(14, (70//max(1,len(steps))-1)//2*2))
    for step in steps:
        times.update(round(min(seconds-.001, step.start+(step.end-step.start)*k/samples),3) for k in range(samples+1))
    walks = [step for step in steps if step.action == "走近"]
    arms = {side: tuple(points[side+"_"+joint] for joint in ("shoulder","elbow","wrist")) for side in SIDES}
    legs = {side: tuple(points[side+"_"+joint] for joint in ("hip","knee","ankle")) for side in SIDES}
    hip_origin = tuple((a+b)/2 for a,b in zip(legs["left"][0],legs["right"][0]))
    neck = points["neck"]
    for t in sorted(times):
        dx, body_turn, stride, feet = planted_steps(t,walks,legs,height)
        mark = next((step for step in steps if step.start <= t <= step.end), None)
        phase = (t-mark.start)/(mark.end-mark.start) if mark else 0
        weight = smooth(phase/.30)*smooth((1-phase)/.32)
        jump = -height*.09*weight if mark and mark.action=="跳起" else 0
        if mark and mark.action == "鞠躬":
            body_turn += 9*weight
        dy = 0
        for side in SIDES:
            hip,knee,ankle = legs[side]
            hip_x,hip_y = shift_body(hip,hip_origin,dx,0,body_turn)
            reach = hypot(knee[0]-hip[0],knee[1]-hip[1])+hypot(ankle[0]-knee[0],ankle[1]-knee[1])
            foot_x,foot_y = feet[side]
            vertical = max(0,reach**2-(foot_x-hip_x)**2)**.5
            dy = max(dy,foot_y-hip_y-vertical)
        shift = lambda p: shift_body(p,hip_origin,dx,dy+jump,body_turn)
        head_turn = 0
        head_drop = 0
        if mark:
            head_turn = {"点头":1.8,"摇头":6*sin(phase*4*pi),"查看":4,"倾听":-5,"鞠躬":4,
                         "回应":2,"思考":-4,"挥手":-2.5,"指向":-2.5}.get(mark.action,0)*weight
            head_drop = .010*height*sin(pi*phase)**2 if mark.action=="点头" else 0
            if mark.action == "书写" and look.get("source_pose"):
                head_turn = 6*weight
                head_drop = .008*height*weight
        neck_x,neck_y = shift(neck)
        parts["torso"]["keys"].append(keyframe(parts["torso"],t,hip_origin,shift(hip_origin),body_turn))
        parts["head"]["keys"].append(keyframe(parts["head"],t,neck,(neck_x,neck_y+head_drop),body_turn*.55+head_turn))
        for side, sign in zip(SIDES,(-1,1)):
            arm_pieces = [parts[side+"_"+part] for part in ("upper","lower","hand")]
            leg_pieces = [parts[side+"_"+part] for part in ("thigh","shin","shoe")]
            shoulder,elbow,wrist = arms[side]
            reach = hypot(elbow[0]-shoulder[0],elbow[1]-shoulder[1])+hypot(wrist[0]-elbow[0],wrist[1]-elbow[1])
            resting = wrist
            target = resting
            wrist_roll = 0
            if mark and side == "left" and mark.action in GESTURES:
                x,y = GESTURES[mark.action]
                target = (resting[0]+weight*(shoulder[0]-reach*x-resting[0]),
                          resting[1]+weight*(shoulder[1]+reach*y-resting[1]))
                if mark.action == "挥手":
                    wrist_roll = weight*(7+12*sin(phase*4*pi))
            elif stride:
                swing = height*.016*stride*sign
                target = (resting[0]+swing,resting[1]-height*.006*abs(stride))
            ankle_target = (feet[side][0],feet[side][1]+jump)
            for piece, key in zip(arm_pieces,chain(arm_pieces,t,arms[side],shift(shoulder),shift(target),
                                                  bend=None if look.get("source_pose") else -sign, distal_roll=wrist_roll)):
                piece["keys"].append(key)
            for piece, key in zip(leg_pieces,leg_chain(leg_pieces,t,legs[side],shift(legs[side][0]),ankle_target,sign)):
                piece["keys"].append(key)
    layers = list(parts.values())
    if skin := look.get("mesh"):
        layers.insert(0, {"id":m.uid(),"group":group,"type":"image","name":SKIN_LAYER,"rig_skin":True,
                          "asset":skin["asset"],"fit":"contain","color":"#ffffff","keys":[],
                          "x":left,"y":top,"w":width,"h":height})
    return layers, points["left_shoulder"]


def contact(layers, data, targets, *, replace=False, writing=False):
    """Solve the pictured shoulder, elbow and hand against the prop position."""
    lookup = {layer["name"]: layer for layer in layers}
    _, points = geometry(data["look"], data["bounds"], data["facing"])
    side = "left"
    measured = data["look"].get("source_pose")
    if measured:
        _, x, y = targets[0]
        side = min(SIDES, key=lambda key: hypot(points[key+"_shoulder"][0]-x, points[key+"_shoulder"][1]-y))
    parts = [lookup.get(NAMES[side+"_"+name]) for name in ("upper","lower","hand")]
    if not all(parts):
        return
    a,b,c = rest = tuple(points[side+"_"+name] for name in ("shoulder","elbow","wrist"))
    root = lookup["上衣"]
    first,last = targets[0][0],targets[-1][0]
    def rest_arm(name):
        # An outstretched registration pose is useful for segmentation, not
        # for waiting at a desk. Lower only arms that extend away from the
        # body. Rotate the original pieces together about the drawn shoulder.
        pivot = points[name+"_shoulder"]
        wrist = points[name+"_wrist"]
        spread = angle(pivot, wrist)
        if not (18 < abs(spread) < 85):
            return
        turn = (18 if spread > 0 else -18)-spread
        for bone in ("upper", "lower", "hand"):
            part = lookup[NAMES[name+"_"+bone]]
            part["keys"] = [keyframe(part,k["t"],pivot,pivot,turn) for k in root["keys"]]
    if writing and measured:
        for name in SIDES:
            rest_arm(name)
    # Keep rest keys outside the contact window. A first key on the prop
    # would put the hand there from the start of the shot.
    kept = []
    for part in parts:
        base = part["keys"]
        ease = .35 if writing else .12
        before = round(max(0, first-ease), 3)
        after = round(min(max((key["t"] for key in base), default=last), last+ease), 3)
        if replace:
            boundaries = {0: {"t": 0, **rig.pose_at(part, 0), "easing": "smooth"}}
            for at in (before, after):
                if not first <= at <= last:
                    boundaries[at] = {"t": at, **rig.pose_at(part, at), "easing": "smooth"}
            kept.append([key for at, key in boundaries.items() if not first <= at <= last])
        else:
            kept.append([key for key in base if not first <= key["t"] <= last])
    def body_point(point, time):
        pose = rig.pose_at(root,time)
        before,after = rig.center(root),rig.center(root,pose)
        turn = radians(pose["rotation"])
        dx,dy = point[0]-before[0],point[1]-before[1]
        return (after[0]+pose["scale"]*(dx*cos(turn)-dy*sin(turn)),
                after[1]+pose["scale"]*(dx*sin(turn)+dy*cos(turn)))

    if measured and side == "right" and not writing:
        # Only the hand on the prop should act during this beat. The other
        # arm follows the torso in its original pose.
        left_arm = [lookup[NAMES["left_"+name]] for name in ("upper","lower","hand")]
        left_joints = [points["left_"+name] for name in ("shoulder","elbow","wrist")]
        for part, joint in zip(left_arm, left_joints):
            if replace:
                times = [key["t"] for key in root["keys"]]
                part["keys"] = []
            else:
                times = [t for t, _, _ in targets]
                part["keys"] = [key for key in part["keys"] if not first <= key["t"] <= last]
            for t in times:
                pose = rig.pose_at(root,t)
                part["keys"].append(keyframe(part,t,joint,body_point(joint,t),pose["rotation"],pose["scale"]))
            part["keys"].sort(key=lambda key: key["t"])

    hand_center = rig.center(parts[-1])
    centers = []
    for t,x,y in targets:
        origin = body_point(a,t)
        wrist_target = (x-(hand_center[0]-c[0]),y-(hand_center[1]-c[1]))
        best = float("inf")
        for _ in range(7):
            candidate = chain(parts,t,rest,origin,wrist_target,
                               bend=None if measured else data["facing"])
            palm = rig.center(parts[-1],candidate[-1])
            error = x-palm[0],y-palm[1]
            distance = hypot(*error)
            if distance < best:
                best,frames,actual = distance,candidate,palm
            if distance < .2:
                break
            wrist_target = (wrist_target[0]+error[0],wrist_target[1]+error[1])
        centers.append([t,*actual])
        for keys, frame in zip(kept, frames):
            keys.append(frame)
    for part, keys in zip(parts, kept):
        part["keys"] = sorted(keys,key=lambda key:key["t"])
    data["contacts"] = centers
