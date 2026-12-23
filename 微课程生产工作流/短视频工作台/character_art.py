"""Generate a complete illustrated character and register its editable body layers."""

import re
from io import BytesIO

import character_cutout
import character_quality
import model as m
import providers


SPRITE_PARTS = {"head", "torso", "hips", "upper_arm", "forearm", "hand", "thigh", "shin", "shoe"}
GENERATED = "AI 生图"
ASSET_ID = re.compile(r"upload-[a-f0-9]{18}")
MAX_READINGS = 3
MAX_PORTRAITS = 2


class BindingError(ValueError):
    """A rejected drawing must not be installed or reused by the compositor."""

    def __init__(self, issues):
        self.issues = issues
        super().__init__("角色自动复检未通过，已拦截该形象。" + issues[-1])


def description(role, personality, appearance, style, attempt=0):
    correction = "双臂进一步向两侧伸展，双手与腰之间各留出至少一个手掌宽的纯背景。\n" if attempt else ""
    # Only borrow identity and clothing from scene direction. Holding a
    # document or sitting at a desk is a later, animated action.
    appearance = "，".join(s for s in re.split(r"[，,。；;\n]", appearance)
                          if not re.search(r"站姿|坐姿|坐在|双手|抬手|伸手|手持|打开|翻阅|书写|书桌|拿着|握笔|答题|叉腰", s))
    return (
        "画一张连贯的原创全身人物插画，作为微课可驱动角色的原画。自然人体比例，服装、轮廓及阴影从头到脚风格统一。"
        "单人全身正面，头和鞋都完整在画面内，眼睛自然看向镜头，双脚与髋同宽站稳。"
        "标准动画绑定 A 字站姿，双臂从肩膀向左右斜下方各伸出约四十五度，手腕在肘部外侧，"
        "空手、手指自然朝斜下方，双手是人物轮廓最左和最右的部分。手臂与腰部之间是完整的品红色三角形空隙。"
        "Front view A-pose, straight arms diagonally out and down, open empty hands well away from the body. "
        "服饰避免遮住膝盖，保持布料连续。人物应像一幅完成的插画，无球形关节、机械分段、文字、水印、图表或背景道具。"
        "背景使用无渐变的纯品红色 #FF00FF，人物自身不用近似品红色，无地面投影。\n"
        + correction + f"角色身份：{role[:100]}。气质：{personality[:120]}。"
          f"外观参考：{appearance[:300]}。本片美术方向：{style[:240]}。"
          "只使用服饰和颜色参考，严格保持正面 A 字站姿，四肢分离，双手远离腰腿。"
    )


def normalize_sprites(value):
    """Continue to open multipart sheets saved by older studios."""
    if not isinstance(value, dict) or value.keys() != SPRITE_PARTS:
        raise ValueError("骨骼角色部件不完整")
    result = {}
    for key, part in value.items():
        asset = part.get("asset") if isinstance(part, dict) else None
        if not isinstance(asset, str) or not ASSET_ID.fullmatch(asset):
            raise ValueError("骨骼角色的图片素材无效")
        result[key] = {"asset": asset, "aspect": m.number(part["aspect"], .08, 12)}
    return result


def generate(role, personality, appearance, style, reference=None, *, progress=None):
    if reference is not None:
        return bind_reference(reference, progress=progress)
    if not providers.vision_settings():
        raise ValueError("需要可用的视觉模型校准生图角色关节")
    issues = []
    for attempt in range(MAX_PORTRAITS):
        prompt = description(role, personality, appearance, style, attempt)
        if issues:
            prompt += "上次原画未通过全身动作检查，请修正遮挡、肢体比例和轮廓分离。问题为 " + issues[-1]
            if progress:
                progress("原画不适合动作，正在重新生成人物并复检")
        try:
            _, raw = providers.role_image(prompt, fast=not attempt, timeout=85)
        except (ValueError, OSError) as exc:
            if not issues:
                raise
            raise BindingError(issues) from exc
        try:
            art = bind_original(character_cutout.matte(raw), progress=progress)
            art["checks"].update(portraits=attempt+1, previous_issues=issues)
            return art
        except BindingError as exc:
            issues.extend(exc.issues)
        except providers.VisionError:
            raise
        except (ValueError, OSError):
            issues.append("全身轮廓或透明底不完整")
    raise BindingError(issues)


def bind_reference(source, *, progress=None):
    image = character_cutout.reference_matte(source)
    if not providers.vision_settings():
        raise ValueError("已选原画，启用视觉识别后可在这张图上标定关节。")
    return bind_original(image, progress=progress)


def bind_original(image, *, progress=None, previous=None, correction=None):
    """Fit, test and correct on the same image before considering a redraw."""
    issues = []
    for attempt in range(MAX_READINGS):
        if progress:
            progress("正在检查关节与试动作" if not attempt and not correction else
                     f"正在按原画重新定位关节并复检 · {attempt+1}/{MAX_READINGS}")
        joints = None
        try:
            if previous is not None and not attempt:
                raw = previous
            elif correction:
                raw = character_cutout.joints_from_image(image, correction=correction)
            else:
                raw = character_cutout.joints_from_image(image)
            joints = character_cutout.joint_map(raw)
            fitted = False
            try:
                character_quality.check_landmarks(image, joints)
            except ValueError:
                if not attempt:
                    raise
                adjusted = character_quality.fit_to_outline(image, joints)
                if adjusted == joints:
                    raise
                character_quality.check_landmarks(image, adjusted)
                joints, fitted = adjusted, True
            art = {**character_cutout.cut(image, joints, source_pose=True), "source_pose":True}
            character_quality.check_parts(art)
            probe = character_quality.exercise(art)
            return {**art, "cover":character_cutout.png(image),
                    "checks":{"version":character_quality.VERSION, "readings":attempt+1, "issues":issues,
                              "trial":probe, "contour_corrected":fitted}}
        except providers.VisionError as exc:
            # Redrawing cannot repair a missing or unavailable vision service.
            if attempt == 0 and providers.vision_settings():
                issues.append("视觉识别未完成，使用同一张原画重试")
                continue
            raise providers.VisionError("校正关节时视觉服务不可用，未采用未通过检查的角色。") from exc
        except (ValueError, OSError, KeyError, IndexError, TypeError) as exc:
            issue = str(exc)[:120] if isinstance(exc,ValueError) else "骨骼图层或关节数据不完整"
            issues.append(issue)
            correction = {"问题":issue}
            if joints:
                correction["上次坐标"] = {key:[round(x*1000),round(y*1000)] for key,(x,y) in joints.items()}
    raise BindingError(issues)


def verify_saved(source, joints, *, progress=None, correction=None):
    """Use the exact saved crop. Its coordinates must not move on a cache hit."""
    from PIL import Image
    with Image.open(source) as original:
        image = original.convert("RGBA")
    return bind_original(image, progress=progress, previous=None if correction else joints,
                         correction=correction)


def rebind(source, joints, *, source_pose=False):
    """Recalculate a saved role's skin weights using the same original PNG."""
    from PIL import Image

    raw = source.read_bytes()
    with Image.open(BytesIO(raw)) as source_image:
        image = source_image.convert("RGBA")
    return {**character_cutout.cut(image, joints, source_pose=source_pose), "cover": raw,
            "source_pose": source_pose}


def register(role, artwork, index):
    images, additions = {}, {}

    def install(title, content, tag):
        asset = m.register_asset(title + ".png", content, GENERATED)["id"]
        info = {"title": title, "tags": [tag], "reusable": False, "library_hidden": True}
        index[asset] = {**m.find_asset(asset), **info}
        additions[asset] = info
        return asset

    for key, (content, box) in artwork["parts"].items():
        title = f"{role[:70]} · {character_cutout.NAMES[key]}"
        images[key] = {"asset": install(title, content, "骨骼角色部件"), "box": box}
    cover = install(f"{role[:70]} · 骨骼角色", artwork["cover"], "角色预览")
    look = {"form": "cutout", **character_cutout.normalize({"images": images, "joints": artwork["joints"],
            "aspect": artwork["aspect"], "binding_version": character_cutout.BINDING_VERSION,
            "source_pose": artwork.get("source_pose", False),
            "mesh": {"asset": cover, **artwork["mesh"]}}, ASSET_ID)}
    return look, cover, additions
