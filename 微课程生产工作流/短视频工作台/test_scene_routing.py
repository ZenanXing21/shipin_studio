"""Content routing, project-scoped illustration caching and native MG layers."""
from copy import deepcopy
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from unittest import TestCase
from unittest.mock import Mock, patch

from PIL import Image

import asset_library
import casting
import character_motion
import illustration_prompt
import mg_components
import mg_edit
import mg_styles
import model as m
import motion_assets
import production as flow
import scene_routing
import scene_schema
import visual_assets


FLAT = "mg-flat-cartoon"
PROJECT = {"name": "内容路由", "ratio": "16:9"}


def png(color):
    buffer = BytesIO()
    Image.new("RGB", (64, 36), color).save(buffer, format="PNG")
    return buffer.getvalue()


def shot(title, spoken, kind, *, start=0, duration=4, **extra):
    end = start + duration
    return {"start": start, "end": end, "anchor": start, "title": title, "spoken": spoken, "role": "",
            "layout": "focus", "screen": "", "visual": "展示本镜要点", "points": [title], "point_triggers": [title],
            "cues": [{"start": start, "end": end, "text": spoken}], "keywords": [title],
            "relations": [], "shot_spec": {"kind": kind, "items": [{"label": title, "trigger": title}]}, **extra}


def illustrated(start=0):
    return shot("容器分层", "好比整理工具箱，把不同的工具分层收纳。", "concept", start=start,
                keywords=["工具箱", "分层收纳", "空间", "不进入提示词"],
                metaphor={"quote": "好比整理工具箱", "change": "累积"})


def performed(start=0):
    lines = ["讲师指向下一步", "讲师点头确认结论", "讲师交付方案"]
    actions = [{"kind": kind, "event": line, "quote": line, "actor": "讲师"}
               for kind, line in zip(("demonstrate", "acknowledge", "handoff"), lines)]
    return shot("讲师演示", "。".join(lines), "character", start=start, duration=6, role="讲师",
                narrative={"location": "", "actions": actions},
                cues=[{"start": start+i*2, "end": start+(i+1)*2, "text": line} for i, line in enumerate(lines)])


def state_for(rows):
    total = rows[-1]["end"]
    return {"id": "routing-film", "folder": flow.DEFAULT, "version": 0, "stage": "storyboard",
            "events": [], "approvals": {}, "brief": "微课程", "template": FLAT, "refs": [],
            "generation": {"scene_routing": True},
            "guided_course": {"template_confirmed": True, "template_title": "扁平卡通", "ratio": "16:9",
                              "sources": {}, "material_options": {}},
            "drafts": {"storyboard": {"shots": rows, "provider": "local"},
                       "timing": {"duration": total, "cuts": [row["start"] for row in rows[1:]],
                                  "cues": [cue for row in rows for cue in row["cues"]]},
                       "audio": {"asset": "voice"}}}


class SceneRoutingTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        context = m.use_account_data(Path(directory.name))
        context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)

    def add_screen(self, name, color):
        item = m.register_asset(name + ".png", png(color))
        flow.add_assets(flow.DEFAULT, [item["id"]])
        return item["id"]

    def prepare(self, state, index):
        rows = state["drafts"]["storyboard"]["shots"]
        asset_library.route_scenes(state, rows, index)
        plan, added = visual_assets.prepare_routed(state, index, Mock(), lambda row: mg_styles.STYLES[FLAT]["palette"])
        state["drafts"]["roles"] = {"media": plan, "cast": {}}
        if added:
            flow.add_visual_assets(flow.DEFAULT, added)
        return plan, added

    def test_rules_are_ordered_and_scene_record_uses_the_same_result(self):
        row = {"shot_spec": {"kind": "software"}, "layout": "flow", "screenshot_asset": "screen",
               "metaphor": {"quote": "比喻"}, "narrative": {"actions": []}, "relations": [{"kind": "condition"}]}
        self.assertEqual(scene_routing.route(row), "screenshot")
        self.assertEqual(scene_routing.route({**row, "screenshot_asset": ""}), "diagram")
        self.assertEqual(scene_routing.route({**row, "screenshot_asset": "", "layout": "focus", "relations": []}), "illustration")
        self.assertEqual(scene_routing.route({**row, "screenshot_asset": "", "layout": "focus", "relations": [],
                                              "metaphor": None}), "character")
        self.assertEqual(scene_routing.route({"shot_spec": {"kind": "data"}, "layout": "compare"}), "diagram")
        self.assertEqual(scene_routing.route({"shot_spec": {"kind": "data"}}), "data")
        self.assertEqual(scene_routing.route({}), "text")
        self.assertEqual(scene_schema.describe(illustrated(), 1).record()["screen_type"], "illustration")

    def test_storyboard_routes_automatically_even_when_an_old_request_disables_it(self):
        state = state_for([illustrated()])
        state["generation"] = {"scene_routing": False}
        state["drafts"].pop("storyboard")
        state["stage"] = "timing"
        index = {"voice": {"kind": "音频", "seconds": 4}}
        templates = {FLAT: mg_styles.item(FLAT, flow.DEFAULT)}
        self.assertFalse(scene_routing.enabled(state))
        with (patch("providers.capabilities", return_value={}), patch("providers.structured", return_value=("local", None))):
            selected, _ = flow.transition(state, {"action": "approve"}, index, templates, project=PROJECT)
            self.assertEqual(selected["stage"], "storyboard")
            routed, _ = flow.transition(selected, {"action": "draft"}, index, templates, project=PROJECT)
            self.assertEqual(routed["template"], FLAT)
            self.assertIn("screen_type", routed["drafts"]["storyboard"]["shots"][0])
            repeated, _ = flow.transition(routed, {"action": "draft", "scene_routing": False},
                                        index, templates, project=PROJECT)
        self.assertTrue(scene_routing.enabled(repeated))
        self.assertIn("screen_type", repeated["drafts"]["storyboard"]["shots"][0])
        self.assertFalse(scene_routing.enabled(state))

    def test_one_style_composes_several_motion_components_and_keeps_numeric_content(self):
        items = [{"label": term, "trigger": term} for term in ("登记信息", "检查资料", "提交申请")]
        steps = [shot("办理步骤", "先登记信息，再检查资料，最后提交申请。", "process", start=i*4, layout=layout,
                      points=[item["label"] for item in items],
                      shot_spec={"kind": "process", "items": items}) for i, layout in enumerate(("focus", "list", "flow"))]
        numbers = shot("转化率", "首轮转化率45%，次轮转化率70%。", "data", start=12, layout="compare",
                       points=["首轮45%", "次轮70%"], shot_spec={"kind": "data", "unit": "%", "items": [
                           {"label": "首轮", "value": 45, "trigger": "首轮"},
                           {"label": "次轮", "value": 70, "trigger": "次轮"},
                       ]})
        for style_id, data_component in ((FLAT, "icons"), ("mg-frosted-glass", "gauges")):
            with self.subTest(style=style_id):
                state = state_for([*deepcopy(steps), deepcopy(numbers)])
                state["template"] = style_id
                state["drafts"]["roles"] = {}
                project = flow.assemble(state, PROJECT, {style_id: mg_styles.item(style_id, flow.DEFAULT)},
                                        {"voice": {"kind": "音频", "seconds": 16}})
                records = state["drafts"]["roles"]["composition"][:4]
                self.assertEqual([record["program"] for record in records],
                                 ["steps", "step-cards", "process-rail", data_component])
                self.assertTrue(all(record["style"] == style_id for record in records))
                self.assertIn(data_component, records[3]["actual"]["groups"])
                rendered = project["scenes"][3]
                self.assertEqual(rendered["bg"], mg_styles.palette(mg_styles.STYLES[style_id], "data")["paper"])
                self.assertTrue({"45%", "70%"} <= {layer["text"] for layer in rendered["layers"]})

    def test_automatic_routing_keeps_explicitly_used_project_media(self):
        photo = self.add_screen("路线地图", "#185d52")
        video = "training-clip"
        rows = [shot("路线说明", "看现场的运输路线。", "concept", visual="使用路线地图"),
                shot("现场录屏", "看现场操作。", "concept", start=4, visual="播放录屏 操作示例.mp4")]
        state = state_for(rows)
        state["refs"] = [video]
        index = {**flow.scoped_index(flow.DEFAULT, m.asset_index()),
                 video: {"kind": "视频", "seconds": 4, "title": "操作示例.mp4"},
                 "voice": {"kind": "音频", "seconds": 8}}
        with patch("providers.capabilities", return_value={}):
            plan, _ = self.prepare(state, index)
        self.assertEqual(plan["placements"][0]["asset"], photo)
        self.assertEqual(plan["routes"][1], {"source": "video", "asset": video})
        project = flow.assemble(state, PROJECT, {FLAT: mg_styles.item(FLAT, flow.DEFAULT)}, index)
        self.assertIn(photo, {layer.get("asset") for layer in project["scenes"][0]["layers"]})
        self.assertEqual(project["scenes"][1]["asset"], video)

    def test_grounded_relationships_choose_the_diagram_before_style_variations(self):
        cases = [
            ("发布条件", "配置齐全，直接发布。缺少配置，补全设置。", "condition",
             ("配置齐全", "直接发布"), ("缺少配置", "补全设置"), "branches", "条件路径 2"),
            ("处理方式", "旧版手动检查，新版自动检查。", "contrast",
             ("旧版", "手动检查"), ("新版", "自动检查"), "contrast", "对比分界"),
            ("导出变慢", "队列占满，导致导出变慢。", "cause",
             ("队列占满", "导出变慢"), (), "cause", "因果路径"),
        ]
        rows = []
        for i, (title, line, link, first, second, _, _) in enumerate(cases):
            points = [first[1], second[1]] if second else list(first)
            if link == "condition":
                edges = [{"kind": link, "condition": condition, "point": point, "from_shot": i+1,
                          "from": condition, "to": condition+"，"+outcome, "trigger": outcome,
                          "from_point": 0, "source_label": condition}
                         for point, (condition, outcome) in enumerate((first, second), 1)]
            else:
                edges = [{"kind": link, "condition": "", "point": 2, "from_shot": i+1, "from": points[0],
                          "to": points[1], "trigger": points[1], "from_point": 1, "source_label": points[0]}]
            rows.append(shot(title, line, "concept", start=i*4, layout="list",
                             points=points, relations=edges,
                             shot_spec={"kind": "concept", "items": [
                                 {"label": point, "trigger": point} for point in points]}))
        state = state_for(rows)
        state["drafts"]["roles"] = {}
        project = flow.assemble(state, PROJECT, {FLAT: mg_styles.item(FLAT, flow.DEFAULT)},
                                {"voice": {"kind": "音频", "seconds": 12}})
        for record, scene, (_, _, _, _, _, component, layer) in zip(
                state["drafts"]["roles"]["composition"], project["scenes"], cases):
            self.assertEqual(record["program"], component)
            self.assertIn(layer, {item["name"] for item in scene["layers"]})

    def test_software_uses_matching_project_screenshot_and_ignores_generated_lookalike(self):
        asset = self.add_screen("发布审批截图", "#185d52")
        other = self.add_screen("个人设置截图", "#1469c9")
        row = shot("发布审批", "点击发布审批查看处理状态。", "software", layout="flow")
        state = state_for([row])
        index = flow.scoped_index(flow.DEFAULT, m.asset_index())
        index["fake"] = {**index[asset], "source": visual_assets.GENERATED, "library_approved": True}
        asset_library.route_scenes(state, [row], index)
        self.assertEqual(row["screen_type"], "screenshot")
        self.assertEqual(row["screenshot_asset"], asset)
        state["use_library"] = False
        asset_library.route_scenes(state, [row], index)
        self.assertEqual(row["screen_type"], "diagram")
        state["refs"] = [other, asset]
        asset_library.route_scenes(state, [row], index)
        self.assertEqual(row["screenshot_asset"], asset)

    def test_typed_screenshot_uses_project_scope_and_anchors_the_outline_to_the_actual_word(self):
        data = png("#423ba2")
        image = flow.import_asset_files(flow.DEFAULT, [("发布审批.png", data, None)], [], 0, Lock(),
                                        asset_type="screenshot")
        self.assertEqual((image["type"], image["image_size"]), ("screenshot", [64, 36]))
        other = flow.add_folder("另一个项目")["id"]
        self.assertNotIn(image["id"], flow.scoped_index(other, m.asset_index()))
        self.assertEqual(flow.import_asset_files(other, [("通用配图.png", data, None)], [], 0, Lock()).get("type"), None)
        line = "再点击发布审批"
        rows = [shot("发布审批", "先打开设置 " + line, "concept", layout="software", duration=5,
                     highlight_box={"x": .20, "y": .25, "w": .40, "h": .30, "trigger": "发布审批"},
                     cues=[{"text": "先打开设置", "start": 0, "end": 1.1},
                           {"text": line, "start": 1.5, "end": 4.5,
                            "words": [{"text": "再点击", "start": 1.5}, {"text": "发布审批", "start": 2.21}]}])]
        state = state_for(rows)
        state["generation"] = {"shot_granularity": "paragraph"}
        state["guided_course"]["ratio"] = "9:16"
        index = {**flow.scoped_index(flow.DEFAULT, m.asset_index()), "voice": {"kind": "音频", "seconds": 5}}
        project = {**PROJECT, "ratio": "9:16"}
        templates = {FLAT: mg_styles.item(FLAT, flow.DEFAULT)}
        with (patch("providers.capabilities", return_value={"image": True}),
              patch("providers.structured", side_effect=AssertionError("No image planner needed for a screenshot.")),
              patch("providers.role_image", side_effect=AssertionError("A screenshot must not be generated."))):
            media_state, _ = flow.transition(state, {"action": "approve"}, index, templates, project=project)
            done, result = flow.transition(media_state, {"action": "approve"}, index, templates, project=project)
        self.assertEqual(result["ratio"], "9:16")
        self.assertEqual(media_state["drafts"]["roles"]["media"]["routes"][0]["source"], "screenshot")
        record = done["drafts"]["roles"]["composition"][0]
        self.assertEqual((record["scene"]["screen_type"], record["program"]), ("screenshot", "screenshot-card"))
        card, photo, frame = [layer for layer in result["scenes"][0]["layers"] if layer.get("group") ==
                              next(group["id"] for group in result["scenes"][0]["groups"]
                                   if group.get("motion_component") == "screenshot-card")]
        self.assertEqual(photo["asset"], image["id"])
        self.assertEqual((card["color"], card["radius"], card["ppt_border"], card["ppt_width"], card["shadow"]),
                         ("#ffffff", 24, "#28975d", 3, True))
        self.assertAlmostEqual(photo["w"] / photo["h"] * 81 / 256, 64 / 36, places=3)
        for layer in (card, photo):
            self.assertEqual([key["t"] for key in layer["keys"]], [0, .35])
            self.assertAlmostEqual(layer["keys"][0]["y"] - layer["keys"][1]["y"], 8, places=3)
        self.assertEqual((frame["shape"], frame["motion"], frame["start"], frame["motion_duration"]),
                         ("outline-rect", "trace", 2.21, .25))
        for coordinate, expected in (("x", photo["x"] + .20*photo["w"]), ("y", photo["y"] + .25*photo["h"]),
                                     ("w", .40*photo["w"]), ("h", .30*photo["h"])):
            self.assertAlmostEqual(frame[coordinate], expected, places=2)
        restyled = mg_edit.restyle(result, result["scenes"][0], 0, 5, mg_styles.STYLES[FLAT], index)
        self.assertIn(image["id"], {layer.get("asset") for layer in restyled["layers"]})
        self.assertIn("截图高亮框", {layer["name"] for layer in restyled["layers"]})

    def test_software_without_a_screenshot_uses_operation_even_for_title_only(self):
        row = shot("权限设置", "点击权限设置。", "concept", layout="software", points=[], point_triggers=[],
                   keywords=[], shot_spec=None, highlight_box={"x": 0, "y": 0, "w": 1, "h": 1})
        state = state_for([row])
        state.pop("generation")
        state["template"] = None
        index = {"voice": {"kind": "音频", "seconds": 4}}
        with patch("providers.capabilities", return_value={}):
            media_state, _ = flow.transition(state, {"action": "approve"}, index, {}, project=PROJECT)
            done, result = flow.transition(media_state, {"action": "approve"}, index, {}, project=PROJECT)
        record = done["drafts"]["roles"]["composition"][0]
        self.assertEqual(record["assets"]["route"], "operation")
        self.assertEqual(record["scene"]["component"], "interface")
        self.assertIn("interface", record["actual"]["groups"])
        self.assertIn("软件面板", {layer["name"] for layer in result["scenes"][0]["layers"]})
        self.assertFalse(any(layer["type"] == "image" for layer in result["scenes"][0]["layers"]))

    def test_screenshot_can_be_framed_without_an_unmatched_highlight(self):
        row = shot("设置导出", "打开导出选项", "software", layout="software",
                   highlight_box={"x": .1, "y": .1, "w": .4, "h": .4, "trigger": "没有念过的词"})
        scene = flow.make_scene(row, None, {"type": "screenshot", "image_size": (64, 36),
                                           "name": "导出选项", "asset": "test"}, "16:9")
        self.assertIn("导出选项", {layer["name"] for layer in scene["layers"] if layer["type"] == "image"})
        self.assertNotIn("截图高亮框", {layer["name"] for layer in scene["layers"]})
        with self.assertRaisesRegex(ValueError, "高亮框须在原图内"):
            flow.storyboard_rows([{**row, "highlight_box": [0, 0, 1.1, .4]}], [row])

    def test_prompt_uses_first_three_keywords_and_requires_a_routed_metaphor(self):
        row = {**illustrated(), "screen_type": "illustration"}
        palette = mg_styles.STYLES[FLAT]["palette"]
        lines = illustration_prompt.build(row, palette).splitlines()
        self.assertTrue(lines[0].startswith("风格包色板"))
        self.assertIn(palette["accent"], lines[0])
        self.assertIn(row["title"], lines[1])
        self.assertIn(row["metaphor"]["quote"], lines[2])
        self.assertEqual(lines[3], "画面关键词 工具箱、分层收纳、空间")
        self.assertEqual(lines[4], illustration_prompt.COMPOSITION)
        self.assertEqual(illustration_prompt.build({**row, "screen_type": "diagram"}, palette), "")
        self.assertEqual(illustration_prompt.build({**row, "metaphor": None}, palette), "")

    def test_illustration_is_generated_once_and_reused_after_reopening_the_project(self):
        rows = [illustrated(), shot("质量要求", "质量要求包含清晰的边界。", "concept", start=4)]
        state = state_for(rows)
        with (patch("providers.wan_image_model", return_value="test-model"),
              patch("providers.wan_image", side_effect=[png("#0b18a0"), png("#f13468")]) as wan,
              patch("providers.role_image", side_effect=AssertionError("legacy image path"))):
            plan, added = self.prepare(state, {})
            asset = plan["placements"][0]["asset"]
            binding = visual_assets.illustration_binding(rows[0])
            self.assertEqual(added[asset]["visual_kind"], "illustration")
            self.assertEqual(added[asset]["illustration_bindings"], [binding])
            self.assertEqual(plan["placements"][0]["kind"], "illustration")
            self.assertIsNone(plan["placements"][1])
            state["drafts"].pop("roles")
            state.pop("illustration_cache")
            saved = flow.scoped_index(flow.DEFAULT, m.asset_index())
            self.assertTrue(m.in_library(saved[asset]))
            second, _ = self.prepare(state, saved)
            self.assertEqual(second["placements"][0]["asset"], asset)
            self.assertEqual(wan.call_count, 1)
            rows[0]["spoken"] += "摆放整齐。"
            third, _ = self.prepare(state, saved)
            self.assertNotEqual(third["placements"][0]["asset"], asset)
            self.assertEqual(wan.call_count, 2)

    def test_rejected_illustration_replaces_only_its_slot_and_becomes_the_cached_result(self):
        row = illustrated()
        state = state_for([row])
        index = {}
        with (patch("providers.wan_image_model", return_value="test-model"),
              patch("providers.wan_image", side_effect=[png("#111111"), png("#222222")]) as wan):
            plan, _ = self.prepare(state, index)
            original = plan["placements"][0]["asset"]
            new, updated = visual_assets.revise_prepared_images(plan, [row], [0], "主体更靠中间", index, state=state)
            flow.add_visual_assets(flow.DEFAULT, updated)
            self.assertNotEqual(new, original)
            self.assertEqual(plan["placements"][0]["asset"], new)
            self.assertEqual(plan["routes"][0]["asset"], new)
            self.assertIn("主体更靠中间", wan.call_args.args[0])
            self.assertTrue(wan.call_args.args[0].endswith(illustration_prompt.COMPOSITION))
            repeated, _ = self.prepare(deepcopy(state), flow.scoped_index(flow.DEFAULT, m.asset_index()))
            self.assertEqual(repeated["placements"][0]["asset"], new)
            self.assertEqual(wan.call_count, 2)

    def test_missing_service_and_routed_concept_without_metaphor_use_keywords(self):
        state = state_for([illustrated(), shot("质量要求", "质量要求看清楚。", "concept", start=4)])
        with (patch("providers.wan_image_model", return_value=""),
              patch("providers.wan_image", side_effect=AssertionError("no images allowed"))):
            plan, _ = self.prepare(state, {})
        self.assertEqual(plan["placements"], [None, None])
        self.assertEqual(len(plan["failures"]), 1)
        self.assertIn("万相", plan["failures"][0]["detail"])

    def test_image_components_use_the_same_content_box_and_only_one_light_backing(self):
        row = illustrated()
        area = (130, 310, 1780, 830)
        theme = {**mg_styles.STYLES[FLAT]["palette"], "radius": 36}
        for kind in ("illustration", "screenshot"):
            with self.subTest(kind=kind):
                layers, groups = mg_components.draw(kind, row["shot_spec"], row, area, theme, seconds=4, anchor=0,
                    limit=4, ratio="16:9", image={"kind": kind, "asset": "verified"})
                self.assertEqual([layer["type"] for layer in layers], ["shape", "image"])
                self.assertEqual(layers[0]["opacity"], .12)
                self.assertEqual(layers[1]["asset"], "verified")
                self.assertEqual([layers[1][k] for k in ("x", "y", "w", "h")], [130, 310, 1650, 520])
                self.assertEqual(groups[0]["motion_component"], kind)

    def test_mascot_uses_existing_rig_layers_and_actions_with_no_decoration_actor(self):
        lines = ["下一步核对资料", "得出结论", "交付方案"]
        actions = [{"kind": kind, "event": line, "quote": line, "actor": "顾问", "target": ""}
                   for kind, line in zip(("demonstrate", "acknowledge", "handoff"), lines)]
        row = shot("顾问演示", "。".join(lines), "character", duration=6,
                   narrative={"location": "", "actions": actions},
                   cues=[{"start": i*2, "end": (i+1)*2, "text": line} for i, line in enumerate(lines)])
        performer = {"name": "顾问", "role": "顾问", "rig_id": "consultant",
                     "look": casting.design({"role": "顾问"}, "routing-test")}
        args = {"seconds": 6, "anchor": 0, "limit": 96, "ratio": "16:9"}
        area = (160, 320, 1730, 890)
        layers, groups = mg_components.draw("mascot", row["shot_spec"], {**row, "performers": [performer]},
                                           area, {}, **args)
        rig = groups[-1]
        self.assertEqual(rig["rig_id"], performer["rig_id"])
        self.assertEqual(rig["parent"], groups[0]["id"])
        self.assertEqual([clip["action"] for clip in rig["rig"]["clips"]], ["point", "nod", "present"])
        self.assertEqual([clip["start"] for clip in rig["rig"]["clips"]], [0, 2, 4])
        self.assertTrue(m.normalize_shot({"duration": 6, "layers": layers, "groups": groups}, {}, set())["layers"])
        no_actions = {**row, "narrative": {"actions": []}, "performers": [performer]}
        self.assertEqual(mg_components.draw("mascot", row["shot_spec"], no_actions, area, {}, **args), ([], []))
        self.assertEqual(mg_components.action_pose({"kind": "inspect", "event": "读取信息"}), "idle")

    def test_existing_review_gates_compile_illustration_screenshot_and_reused_character(self):
        screenshot = self.add_screen("发布审批截图", "#135e67")
        look = casting.design({"role": "讲师"}, "routing-test")
        parts, rig = character_motion.draw("讲师", look, (180, 310, 320, 550), {}, 0, 4)
        preview = m.normalize_shot({"duration": 4, "layers": parts, "groups": [rig]}, {}, set())
        asset = motion_assets.save(motion_assets.normalized_preview("讲师骨骼素材", "16:9", preview, preview["groups"][0]))
        flow.add_assets(flow.DEFAULT, [asset["id"]])
        rows = [illustrated(), shot("发布审批", "点击发布审批查看处理状态。", "software", start=4, layout="flow"),
                performed(8)]
        state = state_for(rows)
        index = {**flow.scoped_index(flow.DEFAULT, m.asset_index()), "voice": {"kind": "音频", "seconds": 14}}
        templates = {FLAT: mg_styles.item(FLAT, flow.DEFAULT)}
        with (patch("providers.wan_image_model", return_value="test-model"),
              patch("providers.wan_image", return_value=png("#893355")) as wan,
              patch("providers.capabilities", return_value={}),
              patch("providers.role_image", side_effect=AssertionError("legacy image path"))):
            media_state, _ = flow.transition(state, {"action": "approve"}, index, templates, project=PROJECT,
                                              on_assets=lambda items: flow.add_visual_assets(flow.DEFAULT, items))
            edited, project = flow.transition(media_state, {"action": "approve"}, index, templates, project=PROJECT)
        self.assertEqual((media_state["stage"], edited["stage"]), ("roles", "edit"))
        self.assertEqual(wan.call_count, 1)
        records = edited["drafts"]["roles"]["composition"]
        self.assertEqual([record["scene"]["screen_type"] for record in records], ["illustration", "screenshot", "character"])
        for scene, kind in zip(project["scenes"][:2], ("illustration", "screenshot-card")):
            self.assertEqual(sum(layer["type"] == "image" for layer in scene["layers"]), 1)
            self.assertIn(kind, {group.get("motion_component") for group in scene["groups"]})
        self.assertIn(screenshot, {layer.get("asset") for layer in project["scenes"][1]["layers"]})
        actor = next(group for group in project["scenes"][2]["groups"] if group.get("rig"))
        self.assertEqual(actor["rig_id"], rig["rig_id"])
        self.assertEqual([clip["action"] for clip in actor["rig"]["clips"]], ["point", "nod", "present"])
        self.assertTrue(mg_styles.STYLES[FLAT]["version"] >= 4)
        self.assertFalse({"illustration", "mascot"} & set(mg_styles.STYLES[FLAT]["components"].values()))
