"""Select storyboard images and prepare requests for new character scenes."""

from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
from io import BytesIO
import json
from pathlib import Path
import re

import casting
import character_designs
import asset_router
import desk_explainer
import illustration_prompt
import model as m
import paper_scenes
import providers
import scene_routing


GENERATED = "AI 生图"
CHAT_GENERATED = "对话生图"
SCREENSHOT_NAME = re.compile(r"界面截图|应用截图|截图|截屏|屏幕快照|screen[ _-]?(?:shot|capture)", re.I)
SCREENSHOT_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}
PLAN = (
    '给已确认分镜挑选视觉素材。只有人物、具体情境、道具或示意图能帮助理解时才选图。'
    '流程、对比、结构、标题等由可编辑的 MG 图层表达，纯 MG 镜头不列出。'
    '分镜有 role 时须保留该角色身份。已有合适母版优先沿用；不可用别的角色冒充。'
    '优先选项目里用途匹配的图片，asset 必须是 library 中的 ID。refs 是用户本片主动引用的素材。'
    'usage 为 character 的素材用于角色外观，可以是人、动物、吉祥物、机器人或拟人化物件。'
    '角色形象、真实场景和可动画图解分别处理。角色原图提供外观线索，不能据此推定背景、控件或角色动作。'
    '如果需要展示具体的情境或角色动作，且库里找不到合适画面，scene_reference 填该角色的已确认人物参考图 ID，'
    'asset 留空，reason 解释为什么单个人物或 MG 不足以讲清这段。只有 character_reference 为 true 的图片能作场景参考。'
    '场景申请的 name 和 prompt 要描述新情境，明确主体、地点、动作与构图。现有人物已足够时不要申请。'
    '无合适素材且确实需要时填 name 和 prompt，prompt 具体描述主体、构图和用途，不生成品牌 Logo 或大段文字。'
    '仅在用户主动引用了品牌标志时选该图片。知识图解、抽象概念和无人物动作的镜头不用角色或标志填充。'
    'layout 或镜头类型为 software 的镜头由界面截图流程处理，忽略这些镜头。'
    '只给本片安排素材。自动生成的图留在本片，由用户决定是否收录。'
    'tags 用简短的主体、角色和用途关键词。每镜最多一张。同一素材跨镜时名称一致。'
    '为每项写 kind，取 icon 标准图标、shape 简单图形、photo 实拍、illustration 定制插画或 auto。'
    '若有 videos 且明确需要把现有视频片段放进画面，在 visual 中注明播放的文件名，kind 填 video，asset 填其 ID。仅作风格参考的视频不能嵌入。'
    '图标和图形用短名称。需要配图时即使图库为空也要写 name、kind 和生图 prompt。'
    '返回 {"images":[{"shot":1,"asset":"已有图片 ID 或空字符串","name":"准确的素材名",'
    '"prompt":"缺图时的生图描述","scene_reference":"人物参考 ID 或空字符串","reason":"申请理由",'
    '"reusable":false,"tags":["标签"]}]}，shot 从 1 开始。'
)


def clean(value, limit):
    return value.strip()[:limit] if isinstance(value, str) else ""


def asset_labels(item):
    return [clean(value, 60) for value in (item.get("tags") or []) if clean(value, 60)]


def name_key(name):
    return re.sub(r"[\W_]+", "", name.casefold())


def brand_mark(name):
    return name_key(Path(name).stem).endswith(("logo", "徽标", "品牌标识", "品牌标志"))


def is_character(item):
    return bool(item.get("role_id") and item.get("role_name")
                or item.get("source") == "正式资产库" and "人物母版" in item["title"])


def image_usage(item):
    if item.get("visual_kind") == "illustration":
        return "illustration"
    names = [*asset_labels(item), Path(item.get("title", "")).stem, item.get("role_name") or ""]
    directories = [*item.get("directories", ()),
                   *(entry.get("directory", "") for entry in item.get("placements", ()))]
    names.extend(part for directory in directories if directory for part in directory.split("/"))
    if any(re.search(r"场景(?:资产|图|候选|背景)|情境插画", name) for name in names):
        return "scene"
    if is_character(item) or character_designs.identify(item) or any(re.search(
            r"人物(?:资产|母版|贴图|立绘|素材)|角色(?:资产|母版|贴图|立绘|素材)|^(?:人物|角色|头像|立绘)$"
            r"|拟人|吉祥物|卡通角色|IP(?:角色|形象)", name, re.I) for name in names):
        return "character"
    return "illustration"


def character_matches(role, item):
    names = [item.get("role_name") or "", Path(item["title"]).stem, *asset_labels(item)]
    return is_character(item) and (not role or any(name_key(role) == name_key(name) for name in names))


def match_image(name, images, *, role=False):
    label = name_key(name)
    if not label:
        return None
    for asset, item in images.items():
        if label in {name_key(item.get("role_name") or ""), name_key(Path(item["title"]).stem)}:
            return asset
    return next((asset for asset, item in images.items() if (not role or is_character(item))
                 and any(name_key(tag) == label for tag in asset_labels(item))), None)


def local_image(shot, images):
    text = " ".join(shot.get(field, "") for field in ("visual", "spoken", "screen"))
    for asset, item in images.items():
        title = Path(item["title"]).stem
        if len(title) >= 3 and re.search(r"(?<![a-zA-Z0-9])" + re.escape(title) + r"(?![a-zA-Z0-9])", text, re.I):
            return {"asset": asset, "name": title, "prompt": "", "reusable": False, "tags": []}
    return None


def library_images(index):
    return {asset: item for asset, item in index.items() if item["kind"] == "图片" and m.in_library(item)}


def footage(state, index):
    library = casting.policy(state)["library"]
    return {key: {"id": key, "title": item["title"], "seconds": item.get("seconds", 0)}
            for key, item in index.items() if item["kind"] == "视频" and
            (key in state.get("refs", []) or library and m.in_library(item))}


def catalog(images):
    return [{"id": asset, "title": item["title"], "role": item.get("role_name"),
             "character_reference": is_character(item),
             "usage": image_usage(item), "tags": asset_labels(item)[:12]} for asset, item in images.items()]


def plan_key(state, rows):
    content = [[{field: clean(row.get(field), 1200) for field in ("title", "spoken", "screen", "visual", "layout", "role", "root", "character")}
                for row in rows], state.get("refs", []), casting.policy(state)]
    return hashlib.sha256(json.dumps(content, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def validate_items(result, count):
    planned = {}
    for item in m.entries(result["images"], count):
        if not isinstance(item, dict):
            raise ValueError("素材规划须按镜头返回对象")
        shot = item.get("shot")
        if type(shot) is not int or not 1 <= shot <= count or shot in planned:
            raise ValueError("素材规划的镜头编号无效")
        planned[shot] = item
    return planned


def saved_image_plan(storyboard, key, count):
    plan = storyboard.get("image_plan") or {}
    if plan.get("key") == key:
        try:
            return validate_items(plan, count)
        except (ValueError, TypeError, KeyError):
            pass
    return None


def plan_images(state, rows, images, enabled, *, planned=None, videos=None):

    proposal, issue = {}, ""
    if planned is not None:
        proposal = planned
    elif images or enabled or videos:
        try:
            _, proposal = providers.structured(PLAN, {
                "brief": clean(state.get("brief"), 1000),
                "refs": [asset for asset in state.get("refs", []) if asset in images],
                "shots": [{"shot": i, **{field: clean(row.get(field), 420) for field in
                           ("title", "spoken", "screen", "visual", "layout", "role")}}
                          for i, row in enumerate(rows, 1)],
                "library": catalog(images), "videos": list((videos or {}).values())[:60],
            }, lambda result: validate_items(result, len(rows)))
        except ValueError:
            issue = "素材规划模型暂不可用，已用角色和素材名称继续匹配"
    needs = []
    staged = set()
    for i, row in enumerate(rows, 1):
        item = (proposal or {}).get(i, {})
        picture_requested = asset_router.PICTURE.search(asset_router.NO_PICTURE.sub(
            "", row.get("visual", "") + " " + str(state.get("brief", ""))))
        # A suggested illustration must not replace an executable relationship
        # or metaphor. Keep explicit images, references and requested video.
        if (row.get("metaphor") or row.get("relations") or row.get("narrative") or row.get("review_note")) and (
                not row.get("character") and not row.get("role") and not item.get("asset")
                and not item.get("scene_reference") and item.get("kind") not in ("video", "photo")
                and not picture_requested):
            needs.append(None)
            staged.add(i)
            continue
        role = row.get("role", "")
        name = clean(item.get("name"), 100)
        asset = clean(item.get("asset"), 100)
        character = row.get("character")
        if row.get("narrative_cast") and (asset not in images or asset not in state.get("refs", [])):
            needs.append(None)
            if item.get("kind") != "photo" and not picture_requested:
                staged.add(i)
            continue
        if character in images and item.get("scene_reference") != character:
            needs.append({"asset": character, "name": role or images[character]["title"], "role": role,
                          "prompt": "", "tags": [], "reusable": True, "indexed_character": True})
            continue
        if (state.get("template") == desk_explainer.ID and paper_scenes.interaction(row, row.get("interaction"))
                and (asset not in images or asset not in state.get("refs", []))):
            needs.append(None)
            continue
        prompt = clean(item.get("prompt"), 1300)
        tags = item.get("tags")
        tags = [clean(tag, 40) for tag in tags[:10] if clean(tag, 40)] if isinstance(tags, list) else []
        reference = clean(item.get("scene_reference"), 100)
        if reference and (asset not in images or is_character(images[asset])):
            original = images.get(reference)
            if not original or not character_matches(role, original):
                reference = match_image(role, {asset: value for asset, value in images.items() if is_character(value)}, role=True)
            if reference and prompt:
                needs.append({"scene_reference": reference, "role": role, "name": name or row["title"] or "分镜场景",
                              "prompt": prompt, "reason": clean(item.get("reason"), 280)})
            else:
                needs.append({"asset": reference, "name": role, "role": role, "prompt": "",
                              "tags": [], "reusable": False} if reference else local_image(row, images))
            continue
        name = role or name
        if role:
            prompt = prompt or f"可复用的角色素材：{role}。与分镜风格一致，单人，主体完整，简洁纯色背景。"
        if asset in images or name and (role or prompt or match_image(name, images)):
            needs.append({"asset": asset, "name": name or images[asset]["title"][:100],
                          "role": role, "prompt": prompt, "tags": tags,
                          "reusable": item.get("reusable") is True or bool(role and "reusable" not in item)})
        else:
            needs.append(local_image(row, images))
        kind = item.get("kind")
        if isinstance(kind, str) and kind in asset_router.KINDS:
            if not needs[-1] and name:
                needs[-1] = {"name": name, "asset": "", "prompt": "", "tags": tags, "reusable": False}
            if needs[-1]:
                needs[-1] = {**needs[-1], "kind": kind}
    needs = [None if i in staged else asset_router.image_requirement(row, need, (proposal or {}).get(i, {}))
             for i, (row, need) in enumerate(zip(rows, needs), 1)]
    for i, row in enumerate(rows):
        if key := asset_router.video_for(row, videos, (proposal or {}).get(i+1, {})):
            needs[i] = {"kind": "video", "name": videos[key]["title"], "asset": key}
    return needs, issue


def choose_image(need, images):
    if need.get("indexed_character") and need["asset"] in images:
        return need["asset"]
    role = need.get("role")
    same = match_image(need["name"], images, role=bool(role))
    selected = images.get(need["asset"])
    if role and selected and selected.get("role_name") and need["asset"] != same:
        selected = None
    if role and same:
        return same
    return need["asset"] if selected else same


def checked_image(raw):
    from PIL import Image
    try:
        with Image.open(BytesIO(raw)) as picture:
            suffix = {"PNG": ".png", "JPEG": ".jpg", "WEBP": ".webp"}.get(picture.format)
            if not suffix:
                raise ValueError("生图结果的图片格式无效")
            picture.load()
    except (OSError, Image.DecompressionBombError) as exc:
        raise ValueError("生图服务返回的图片无法完整解码") from exc
    return suffix, raw


def raster_size(source):
    from PIL import Image
    try:
        with Image.open(source) as picture:
            if picture.format not in {"PNG", "JPEG", "WEBP"}:
                raise ValueError("界面截图须为 PNG、JPEG 或 WebP。")
            picture.load()
            width, height = picture.size
            if picture.getexif().get(274) in (5, 6, 7, 8):
                width, height = height, width
            return width, height
    except (OSError, Image.DecompressionBombError) as exc:
        raise ValueError("无法读取界面截图尺寸。") from exc


def is_screenshot_source(item):
    suffix = item.get("suffix") or Path(item.get("path") or "").suffix
    return (item.get("kind") == "图片" and suffix.lower() in SCREENSHOT_EXTENSIONS
            and item.get("visual_kind") != "illustration"
            and item.get("source") not in (GENERATED, CHAT_GENERATED, "百炼万相"))


def screenshot_placement(row, index):
    asset = row.get("screenshot_asset")
    item = index.get(asset)
    if not item or not is_screenshot_source(item):
        return None
    try:
        path = Path(item["path"])
        if not path.is_file():
            return None
        size = item.get("image_size")
        if not (isinstance(size, (list, tuple)) and len(size) == 2
                and all(type(dim) is int and dim > 0 for dim in size)):
            size = raster_size(path)
    except (OSError, KeyError, TypeError, ValueError):
        return None
    return {"type": "screenshot", "kind": "screenshot", "asset": asset, "name": item["title"],
            "image_size": size, "status": "reuse", "usage": "scene"}


def illustration_binding(row):
    return {"kind": "illustration", "row_id": row["id"],
            "narration_hash": hashlib.sha256(row["spoken"].encode("utf-8")).hexdigest()}


def illustration_key(binding):
    return binding["row_id"] + ":" + binding["narration_hash"]


def save_illustration(state, row, prompt, raw, index, *, replacing=""):
    suffix, raw = checked_image(raw)
    name = row["title"][:90] + " · 插画"
    item = m.register_asset(name + suffix, raw, GENERATED)
    asset = item["id"]
    if asset == replacing:
        raise ValueError("万相返回了相同的插画，请补充要修改的构图再试。")
    previous = index.get(asset, {})
    binding = illustration_binding(row)
    bindings = list(previous.get("illustration_bindings", ()))
    if binding not in bindings:
        bindings.append(binding)
    info = {"title": previous.get("title", name), "source": GENERATED,
            "reusable": True, "library_approved": True, "visual_kind": "illustration",
            "illustration_bindings": bindings,
            "tags": list(dict.fromkeys([*asset_labels(previous), "扁平插画", *row.get("keywords", ())]))}
    index[asset] = {**m.find_asset(asset), **previous, **info}
    state.setdefault("illustration_cache", {})[illustration_key(binding)] = asset
    placement = {**binding, "asset": asset, "name": name, "status": "stored", "generation_brief": prompt}
    return placement, {asset: info}


def prepare_routed(state, index, report, palette_for):
    storyboard = state["drafts"]["storyboard"]
    rows = storyboard["shots"]
    previous = state["drafts"].get("roles", {}).get("media") or {}
    key = plan_key(state, rows)
    overrides = previous.get("image_overrides", {}) if previous.get("key") == key else {}
    prior_placements = previous.get("placements", [])
    cache = state.get("illustration_cache", {})
    library_bindings = {}
    for asset, item in index.items():
        for binding in item.get("illustration_bindings", ()):
            library_bindings.setdefault(illustration_key(binding), set()).add(asset)
    library = library_images(index) if casting.policy(state)["library"] else {}
    stills = {asset: item for asset, item in library.items()
              if image_usage(item) != "character" and item.get("type") != "screenshot"}
    planned = saved_image_plan(storyboard, key, len(rows)) or {}
    videos = footage(state, index)
    default_video = [asset for asset in state.get("refs", ()) if asset in videos]
    request = {"kind": "video", "asset": default_video[0]} if len(default_video) == 1 else {}
    requested_videos, ordinary, scene_refs = {}, set(), {}
    for i, row in enumerate(rows):
        if scene_routing.is_software(row) or str(i) in overrides:
            continue
        proposed = planned.get(i+1, {})
        if video := asset_router.video_for(row, videos, proposed or request):
            requested_videos[i] = video
            continue
        reference = clean(proposed.get("scene_reference"), 100)
        if reference in library and row.get("role") and character_matches(row["role"], library[reference]):
            scene_refs[i+1] = proposed
            ordinary.add(i)
            continue
        if scene_routing.uses_character(row):
            continue
        visual = asset_router.NO_PICTURE.sub("", row.get("visual", ""))
        if (local_image(row, stills) or asset_router.VECTOR.search(visual) or asset_router.PHOTO.search(visual)
                or not row.get("metaphor") and asset_router.PICTURE.search(visual)):
            ordinary.add(i)

    standard, added = prepare(state, index, report, slots=ordinary, scene_refs=scene_refs) if ordinary else ({}, {})
    placements = standard.get("placements", [None] * len(rows))
    needs = standard.get("needs", [None] * len(rows))
    failures, pending, reuse = standard.get("failures", []), {}, {}
    routes = [{"source": row["screen_type"]} for row in rows]
    for i, row in enumerate(rows):
        if str(i) in overrides:
            choice = overrides[str(i)]
            if choice is None:
                continue
            if not scene_routing.is_software(row) and choice["asset"] in index:
                placements[i], routes[i] = choice, {"source": "manual", "asset": choice["asset"]}
                continue
        if scene_routing.is_software(row):
            if placement := screenshot_placement(row, index):
                routes[i].update(source="screenshot", asset=placement["asset"])
                placements[i] = placement
            else:
                routes[i]["source"] = "operation"
            continue
        if i in requested_videos:
            routes[i] = {"source": "video", "asset": requested_videos[i]}
            continue
        if i in ordinary:
            routes[i] = standard["routes"][i]
            if placements[i] or routes[i]["source"] in ("svg", "icon") or not row.get("metaphor"):
                continue
        if row["screen_type"] != "illustration":
            continue
        prompt = illustration_prompt.build(row, palette_for(row))
        if not prompt:
            continue
        binding = illustration_binding(row)
        needs[i] = {"prompt": prompt, "kind": "illustration"}
        identity = illustration_key(binding)
        asset = cache.get(identity)
        candidates = library_bindings.get(identity, ())
        if asset not in index and len(candidates) == 1:
            asset = next(iter(candidates))
        if asset in index and binding in index[asset].get("illustration_bindings", ()):
            state.setdefault("illustration_cache", {})[identity] = asset
            routes[i]["asset"] = asset
            last = prior_placements[i] if i < len(prior_placements) else None
            if last and last.get("asset") == asset and last.get("narration_hash") == binding["narration_hash"]:
                prompt = last.get("generation_brief", prompt)
            placements[i] = {**binding, "asset": asset, "name": row["title"][:90] + " · 插画",
                             "status": "stored", "generation_brief": prompt}
        elif (i and row.get("continuity", {}).get("mode") == "continue"
              and row.get("metaphor") == rows[i-1].get("metaphor")
              and (i-1 in pending or i-1 in reuse or (placements[i-1] or {}).get("kind") == "illustration")
              and str(i-1) not in overrides):
            # Same depiction in one scene. A separately approved version always wins above.
            reuse[i] = reuse.get(i-1, i-1)
        else:
            pending[i] = prompt
    if pending and not (model := providers.wan_image_model()):
        failures.extend({"name": rows[i]["title"], "detail": "百炼万相生图尚未配置，本镜使用关键词。"} for i in pending)
    elif pending:
        count = len(pending)
        report(1, f"正在生成 {count} 张插画")
        with ThreadPoolExecutor(max_workers=min(3, count)) as pool:
            jobs = {pool.submit(providers.wan_image, prompt, model, fast=True): i for i, prompt in pending.items()}
            for finished, job in enumerate(as_completed(jobs), 1):
                i = jobs[job]
                try:
                    placement, linked = save_illustration(state, rows[i], pending[i], job.result(), index)
                    placements[i] = placement
                    routes[i]["asset"] = placement["asset"]
                    added.update(linked)
                except (ValueError, OSError, KeyError, TypeError, ImportError) as exc:
                    detail = str(exc) if isinstance(exc, ValueError) else "图片生成或保存失败"
                    failures.append({"name": rows[i]["title"], "detail": detail})
                report(1, f"正在准备插画 · {finished} / {count}")
    for i, origin in reuse.items():
        original = placements[origin]
        if not original:
            failures.append({"name": rows[i]["title"], "detail": "连续场景的插画不可用，本镜使用关键词。"})
            continue
        asset = original["asset"]
        binding = illustration_binding(rows[i])
        bindings = list(index[asset].get("illustration_bindings", ()))
        if binding not in bindings:
            bindings.append(binding)
        index[asset]["illustration_bindings"] = bindings
        added.setdefault(asset, {})["illustration_bindings"] = bindings
        state.setdefault("illustration_cache", {})[illustration_key(binding)] = asset
        placements[i] = {**original, **binding, "name": rows[i]["title"][:90] + " · 插画"}
        routes[i]["asset"] = asset
    return {"key": key, "needs": needs, "routes": routes, "placements": placements,
            "failures": failures, "planning_error": "", "scene_requests": standard.get("scene_requests", []),
            **({"image_overrides": overrides} if overrides else {})}, added


def render_image(need):
    prompt = ("为短视频生成一张独立视觉素材。主体清晰，画面留白，无大段文字、字幕、水印。\n"
              f"素材：{need['name']}\n画面：{need['prompt']}")
    _, raw = providers.role_image(prompt, fast=not need.get("role"))
    return checked_image(raw)


def scene_application(shot, title, reference, original, need):
    return {"shot": shot, "shot_title": title, "reference": reference, "reference_title": original["title"],
            "reference_sha256": original["sha256"], "name": need["name"], "prompt": need["prompt"],
            "reason": need.get("reason") or "本镜需要展示角色在具体情境中的动作。"}


def generate_scene(request, index):
    original = library_images(index).get(request["reference"])
    if not original or not is_character(original):
        raise ValueError("这张人物参考已不可用，请重新选择已确认的人物资产。")
    if original["sha256"] != request["reference_sha256"] or m.file_sha256(original["path"]) != request["reference_sha256"]:
        raise ValueError("人物参考已更新，请用当前人物图重新发起申请。")
    prompt = ("用这张参考图生成一张用于微课分镜的独立场景图。保持同一角色的面容、发型和主要服装特征。"
              "用环境和动作表达讲解内容，主体清晰，无文字、Logo、字幕或水印。\n" + request["prompt"])
    _, raw = providers.role_image(prompt, original["path"])
    suffix, raw = checked_image(raw)
    item = m.register_asset(request["name"] + suffix, raw, GENERATED)
    return item["id"]


def revise_prepared_images(media, rows, positions, instruction, index, *, omit=False, state=None):
    first = positions[0]
    current = media["placements"][first]
    request_ids = {media["placements"][position].get("scene_request") for position in positions}
    scenes = [request for request in media.get("scene_requests", []) if request["id"] in request_ids]
    scene = next((request for request in scenes if request["id"] == current.get("scene_request")), None)
    asset = None
    info = {}
    if not omit:
        if current.get("kind") == "screenshot":
            raise ValueError("请在项目资产库上传要使用的真实界面截图，再重新匹配素材。")
        need = media["needs"][first] or {}
        original = current.get("generation_brief") or (scene or {}).get("prompt") or need.get("prompt") or (
            rows[first].get("visual") or rows[first].get("title", ""))
        brief = "\n".join(part for part in (clean(original, 1800), clean(instruction, 1000)) if part)
        if current.get("kind") == "illustration":
            if len(positions) != 1 or state is None:
                raise ValueError("请指定要重新生成插画的镜头。")
            row = rows[first]
            if not need.get("prompt") or not row.get("metaphor") or row.get("screen_type") != "illustration":
                raise ValueError("请先确认这一镜的比喻和插画方案。")
            if not (model := providers.wan_image_model()):
                raise ValueError("请配置百炼万相生图后重新生成插画。")
            brief = original.removesuffix(illustration_prompt.COMPOSITION).rstrip()
            if change := clean(instruction, 1000):
                brief += "\n构图修改 " + change
            brief += "\n" + illustration_prompt.COMPOSITION
            raw = providers.wan_image(brief, model, fast=True)
            placement, info = save_illustration(state, row, brief, raw, index, replacing=current["asset"])
            media["placements"][first] = media.setdefault("image_overrides", {})[str(first)] = placement
            media["routes"][first]["asset"] = placement["asset"]
            return placement["asset"], info
        if scene:
            asset = generate_scene({**scene, "prompt": brief}, index)
        else:
            name = current["name"]
            suffix, raw = render_image({**need, "name": name,
                                        "prompt": "用新的构图生成这张图片。\n" + brief})
            asset = m.register_asset(name + suffix, raw, GENERATED)["id"]
        if asset == current["asset"]:
            raise ValueError("生图服务返回了相同的图片。可以补充要修改的细节再试一次。")
        if asset not in index:
            info = {asset: {"title": current["name"], "reusable": False,
                            "tags": list(dict.fromkeys([current["name"], *need.get("tags", [])]))}}
            index[asset] = {**m.find_asset(asset), **info[asset]}

    overrides = media.setdefault("image_overrides", {})
    for i in positions:
        item = media["placements"][i]
        if omit:
            updated = None
            if item.get("kind") in ("screenshot", "illustration"):
                media["routes"][i].pop("asset", None)
        else:
            updated = {**item, "asset": asset, "generation_brief": brief,
                       "status": "adopted" if item.get("scene_request") else "video"}
        media["placements"][i] = overrides[str(i)] = updated
    for scene in scenes:
        if omit:
            media["scene_requests"].remove(scene)
        else:
            scene.update(status="ready", candidate=asset)
    return asset, info


def prepare(state, index, report, *, overrides=None, slots=None, scene_refs=None):
    settings = casting.policy(state)
    images = library_images(index) if settings["library"] else {}
    if not settings["actors"]:
        images = {k: v for k, v in images.items() if image_usage(v) != "character"}
    if slots is not None:
        references = {clean(proposal.get("scene_reference"), 100) for proposal in (scene_refs or {}).values()}
        images = {k: v for k, v in images.items() if k in references or
                  (image_usage(v) != "character" and v.get("type") != "screenshot")}
    storyboard = state["drafts"]["storyboard"]
    rows = storyboard["shots"]
    key = plan_key(state, rows)
    previous = state["drafts"].get("roles", {}).get("media") or {}
    if not previous.get("key") and (not settings["library"] or not settings["actors"]):
        previous = {}
    if previous and (previous.get("key", key) != key or len(previous.get("needs", [])) != len(rows)):
        previous = {}
    enabled = providers.capabilities().get("image")
    if slots is not None:
        matched = {i+1: match for i in slots if (match := local_image(rows[i], images)) and match["asset"] not in references}
        matched.update(scene_refs or {})
        media_rows = [{**row, "role": ""} if i in slots and i+1 not in (scene_refs or {}) else row
                      for i, row in enumerate(rows)]
        needs, issue = plan_images(state, media_rows, images, enabled, planned=matched)
        needs = [need if i in slots else None for i, need in enumerate(needs)]
    elif all(map(scene_routing.is_software, rows)):
        needs, issue = [None] * len(rows), ""
    elif previous and not previous["planning_error"]:
        needs, issue = previous["needs"], ""
    else:
        items = saved_image_plan(storyboard, key, len(rows))
        needs, issue = plan_images(state, rows, images, enabled, planned=items, videos=footage(state, index))

    needs = list(needs)
    for i, (row, need) in enumerate(zip(rows, needs)):
        if not need or row.get("role") or row.get("character") or row.get("narrative_cast") or need.get("kind") == "video":
            continue
        candidate = need.get("scene_reference") or (choose_image(need, images) if "asset" in need else None)
        if (candidate in images and candidate not in state.get("refs", ()) and
                image_usage(images[candidate]) == "character"):
            needs[i] = None
    routes = [{"source": "video", "asset": need["asset"]} if need and need.get("kind") == "video" else
              asset_router.route(row, need, images, choose_image(need, images) if need and "asset" in need else None,
                                 requested=(need or {}).get("kind", "auto"), refs=state.get("refs", []))
              for row, need in zip(rows, needs)]
    selections, grouped, generated, errors = {}, {}, {}, {}
    placements, requests = [None] * len(rows), []
    prior_requests = {item["shot"]: item for item in previous.get("scene_requests", [])}
    manual_images = previous.get("image_overrides", {})
    for i, need in enumerate(needs):
        if slots is not None and i not in slots:
            continue
        if scene_routing.is_software(rows[i]):
            needs[i] = None
            placement = screenshot_placement(rows[i], index) if manual_images.get(str(i), True) is not None else None
            placements[i] = placement
            routes[i] = {"source": "screenshot", "asset": placement["asset"]} if placement else {"source": "operation"}
            continue
        if str(i) in manual_images:
            item = manual_images[str(i)]
            routes[i] = {"source": "manual" if item else "omit"}
            if item is None or item["asset"] in index:
                placements[i] = item
                if item and item.get("scene_request") and i + 1 in prior_requests:
                    requests.append(prior_requests[i + 1])
                continue
        route = routes[i]
        if route["source"] == "video":
            continue
        if route["source"] in ("icon", "svg"):
            route["svg"] = asset_router.svg(route["key"])
            continue
        if route["source"] == "photo":
            if route.get("asset"):
                asset = route["asset"]
                placements[i] = {"asset": asset, "name": images[asset]["title"], "status": "reuse"}
            continue
        if route.get("reason") == "no-photo" and need:
            prefix = "摄影风格的原创配图，"
            need = needs[i] = {**need, "asset": "", "prompt": prefix + need["prompt"].removeprefix(prefix)}
        if route["source"] == "rig" and not (need and need.get("asset") in state.get("refs", [])):
            continue
        if not need:
            continue
        if (reference := need.get("scene_reference")) is not None:
            role = need["role"]
            reference = (overrides or {}).get(role, reference)
            original = images.get(reference)
            if not original or not character_matches(role, original):
                continue
            old = previous.get("placements", [])
            adopted_before = i < len(old) and old[i] and old[i].get("status") == "adopted"
            if state.get("template") == desk_explainer.ID and not adopted_before:
                placements[i] = {"asset": reference, "name": role or original["title"], "status": "reuse"}
                continue
            application = scene_application(i + 1, rows[i]["title"], reference, original, need)
            prior = prior_requests.get(i + 1, {})
            if all(prior.get(key) == value for key, value in application.items()):
                application = prior
            else:
                application.update(id=m.uid(), status="pending")
            requests.append(application)
            last = previous["placements"][i] if prior else None
            adopted = (application.get("candidate") if last and last.get("status") == "adopted"
                       and last.get("scene_request") == application["id"] else None)
            adopted = adopted if adopted in index else None
            placements[i] = {"asset": adopted or reference, "name": need["name"] if adopted else original["title"],
                             "reference": reference, "status": "adopted" if adopted else "reuse",
                             "scene_request": application["id"]}
            continue
        group = ("role", name_key(need["role"])) if need.get("role") else (
            "image", name_key(need["name"]), "" if need["reusable"] else need["prompt"])
        grouped.setdefault(group, []).append(i)
    pending = {}
    referenced = set(state.get("refs", []))
    for group, slots in grouped.items():
        role = needs[slots[0]].get("role")
        if role and overrides and role in overrides:
            selections[group] = {"asset": overrides[role], "status": "reuse"}
            continue
        matches = [choose_image(needs[i], images) if routes[i].get("reason") != "no-photo" else None for i in slots]
        if asset := next((asset for asset in matches if asset and
                          (asset in referenced or not brand_mark(images[asset]["title"]))), None):
            selections[group] = {"asset": asset, "status": "reuse"}
        elif brand_mark(needs[slots[0]]["name"]) or any(asset and brand_mark(images[asset]["title"]) for asset in matches):
            continue
        else:
            prior = next((item for i in slots if i < len(previous.get("placements", []))
                          and needs[i] == previous["needs"][i]
                          and (item := previous["placements"][i]) and item["asset"] in index), None)
            if prior:
                selections[group] = prior
            elif need := next((needs[i] for i in slots if needs[i]["prompt"]), None):
                pending[group] = need
            else:
                errors[group] = "项目中没有找到此素材"

    if pending and not enabled:
        errors.update(dict.fromkeys(pending, "生图未配置，当前镜头使用 MG 图解"))
    elif pending:
        count = len(pending)
        report(1, f"正在生成缺少的 {count} 张图片 · 0 / {count}")
        with ThreadPoolExecutor(max_workers=min(3, count)) as pool:
            jobs = {pool.submit(render_image, need): group for group, need in pending.items()}
            for finished, job in enumerate(as_completed(jobs), 1):
                group = jobs[job]
                need = pending[group]
                try:
                    suffix, raw = job.result()
                    item = m.register_asset(need["name"] + suffix, raw, GENERATED)
                    asset = item["id"]
                    existing = index.get(asset)
                    if existing and m.in_library(existing):
                        selections[group] = {"asset": asset, "status": "reuse"}
                    else:
                        info = {"title": need["name"], "reusable": False,
                                "tags": list(dict.fromkeys([need["name"], *need["tags"]]))}
                        info = generated.setdefault(asset, info)
                        index[asset] = {**m.find_asset(asset), **info}
                        selections[group] = {"asset": asset, "status": "video"}
                except (ValueError, OSError, KeyError, TypeError, IndexError, ImportError) as exc:
                    errors[group] = ("生图依赖 Pillow 未安装" if isinstance(exc, ImportError) else
                                     str(exc) if isinstance(exc, ValueError) else "图片生成或保存失败")
                report(1, f"正在准备缺少的图片 · {finished} / {count}")

    failures = []
    for group, slots in grouped.items():
        if group in selections:
            for i in slots:
                placements[i] = {"name": needs[i]["name"], **selections[group]}
                routes[i].update(source="generated" if selections[group]["status"] == "video" else "local",
                                 asset=selections[group]["asset"])
        if group in errors:
            failures.append({"name": needs[slots[0]]["name"], "detail": errors[group]})
    return {"key": key, "needs": needs, "routes": routes, "placements": placements, "failures": failures, "planning_error": issue,
            "scene_requests": requests, **({"image_overrides": manual_images} if manual_images else {})}, generated
