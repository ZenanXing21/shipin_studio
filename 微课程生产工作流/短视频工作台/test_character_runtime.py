"""Regression tests for the storyboard -> rig -> timeline path, including offline projects."""
from base64 import b64decode
from copy import deepcopy
from math import dist
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import asset_library
import asset_router
import casting
import character_art
import character_cutout
import character_motion
import character_quality
import character_runtime as runtime
import model as m
import motion_assets
import providers
import scene_composer
import scene_schema
import timeline_ops
import visual_assets


def row(text, role="", start=0, visual=""):
    return dict(spoken=text, start=start, end=start+4, anchor=start, cues=[], role=role,
                title="今日任务", layout="focus", points=[], keywords=[], visual=visual, screen="")


def state(*rows, **policy):
    return {"id": "trial", "refs": [], "brief": "", **policy,
            "drafts": {"roles": {}, "storyboard": {"shots": list(rows)}}}


def compose(data, index=None, paper=False):
    return scene_composer.compose(data, data["drafts"]["storyboard"]["shots"], {"ratio": "16:9"}, index or {},
                                  master=None, chapter=None, style=None, tabletop=paper)


def actor_shot():
    look = casting.design({"role": "主持人"}, "project")
    layers, group = character_motion.draw("主持人", look, (320, 200, 510, 595),
        {"performance": {"beats": [{"event": 1, "action": "approach"}, {"event": 2, "action": "point"}]},
         "event_clock": [(.1, 1.3), (2, 3)]}, .1, 4, facing=-1)
    return m.normalize_shot({"name": "示范", "layers": layers, "groups": [group], "duration": 4}, {}, set())


class CharacterRuntime(TestCase):
    def test_fk_ik_round_trip_and_unreachable_target(self):
        for bend in (1, -1):
            for goal in ((0, 5), (3, 2), (1, -1), (-3, 2)):
                elbow, wrist = runtime.fk((0, 0), (3, 2), *runtime.ik((0, 0), (3, 2), goal, bend))
                self.assertAlmostEqual(dist((0, 0), elbow), 3)
                self.assertAlmostEqual(dist(elbow, wrist), 2)
                self.assertLess(dist(wrist, goal), .00001)
        for goal, expected in (((20, 0), 5), ((0, 0), 1)):
            _, wrist = runtime.fk((0, 0), (3, 2), *runtime.ik((0, 0), (3, 2), goal))
            self.assertAlmostEqual(dist(wrist, (0, 0)), expected)

    def test_frontal_gait_plants_the_support_foot_and_keeps_knee_flexion_in_depth(self):
        legs = {"left": ((80,230),(80,291),(80,350)), "right": ((121,230),(121,291),(121,350))}
        walk = [character_motion.Movement("走近", "", 1, 2)]
        first = character_cutout.planted_steps(1.1,walk,legs,350)[3]
        second = character_cutout.planted_steps(1.35,walk,legs,350)[3]
        third = character_cutout.planted_steps(1.55,walk,legs,350)[3]
        fourth = character_cutout.planted_steps(1.85,walk,legs,350)[3]
        self.assertEqual(first["right"], second["right"])
        self.assertEqual(third["left"], fourth["left"])
        self.assertEqual(third["left"][1], 350)
        self.assertLess(second["left"][1],350)
        self.assertLess(fourth["right"][1],350)
        knee, ankle = runtime.projected_leg((0,0),(55,50),(0,96),-1)
        self.assertEqual(ankle,(0,96))
        self.assertLess(abs(knee[0]),5)

    def test_no_library_creates_only_requested_speakers_and_reuses_their_design(self):
        for paper in (False, True):
            data = state(row("先挥手，接着点头。", "引导员"), row("检查一遍材料", "引导员", 4),
                         row("结果增长了两倍", start=8), use_library=False)
            index = {"ignored": {"kind": "图片", "title": "引导员.png", "library_approved": True}}
            scenes, record = compose(data, index, paper)
            groups = [[g for g in s["groups"] if g.get("rig")] for s in scenes]
            self.assertEqual(list(map(len, groups)), [1, 1, 0])
            first, second = groups[0][0], groups[1][0]
            self.assertEqual(first["rig_id"], second["rig_id"])
            self.assertEqual(first["rig"]["look"], second["rig"]["look"])
            self.assertIn("wave", [c["action"] for c in first["rig"]["clips"]])
            self.assertNotEqual(first["rig"]["clips"], second["rig"]["clips"])
            self.assertEqual(record[0]["actual"]["characters"][0]["id"], first["rig_id"])
            self.assertFalse(any(p.get("asset") for s in scenes for p in s["layers"]))
            again = compose(data, index, paper)[1]
            self.assertEqual(again[0]["actual"]["characters"][0]["id"], first["rig_id"])

    def test_technical_nouns_and_old_presenters_do_not_create_actors(self):
        for paper in (False, True):
            for role, text in (("AI", "AI根据概率预测下一个词。"), ("助手", "在输入框输入内容。"),
                               ("吉祥物", "结果同比增长两倍。"), ("讲解员", "这是一段代码。")):
                with self.subTest(paper=paper, role=role):
                    shot = row(text, role)
                    shot.update(narrative={"actions": [{"kind": "demonstrate", "quote": text, "actor": role,
                                                       "event": "挥手", "object": "", "target": ""}]},
                                narrative_cast=[{"role": role, "design": {"form": "mascot"}}],
                                performers=[{"role": "不相关的旧角色"}])
                    if "代码" in text:
                        shot["shot_spec"] = {"kind": "software", "items": [{"label": "代码", "trigger": "代码"}]}
                    scenes, record = compose(state(shot, use_library=False), paper=paper)
                    self.assertFalse(record[0]["actual"]["characters"])
                    self.assertFalse(any(g.get("rig") for g in scenes[0]["groups"]))

    def test_course_audience_and_software_capabilities_are_not_unscripted_roles(self):
        intro = row("无论你是完全没有编程基础的新手，还是想要拓展技能栈的开发者，Python都值得学。", "新手")
        intro["narrative"] = {"actions": [
            {"role": "新手", "actor": "新手", "target": "开发者", "kind": "demonstrate",
             "quote": "没有编程基础的新手", "event": "新手挥手", "object": "", "emphasis": "actor"},
            {"actor": "开发者", "target": "", "kind": "react", "quote": "拓展技能栈的开发者",
             "event": "转身", "object": "", "emphasis": "actor"},
        ]}
        example = row("在日常办公中，它也能帮你实现自动化，比如批量处理表格。", "Python", start=4)
        example["narrative"] = {"actions": [
            {"actor": "Python", "target": "", "kind": "demonstrate", "quote": "批量处理表格", "event": "抬手展示",
             "object": "表格", "emphasis": "object"},
        ]}
        for shot in (intro, example):
            shot["points"] = ["课程重点", "操作示例"]
            shot["layout"] = "list"
        data = state(intro, example, use_library=False)
        data["drafts"]["roles"]["art_mode"] = "image"
        with patch("providers.role_image", side_effect=AssertionError("No scripted performer.")):
            options = asset_library.prepare_roles(data, [intro, example], {})
            self.assertEqual(options, {})
            self.assertFalse(asset_library.prepare_character_art(data, [intro, example], {}, {}, options, lambda *_: None))
            scenes, record = compose(data, paper=True)
        self.assertTrue(all(not item["actual"]["characters"] for item in record))
        self.assertTrue(all(any(layer.get("text") == "课程重点" for layer in scene["layers"]) for scene in scenes))

    def test_selected_original_is_bound_without_redrawing_and_stays_in_its_pose(self):
        from io import BytesIO
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from PIL import Image, ImageDraw

        import character_skills

        original = Image.new("RGBA", (360, 420))
        draw = ImageDraw.Draw(original)
        draw.ellipse((127, 46, 233, 150), fill="#e4a786")
        draw.ellipse((153, 92, 165, 105), fill="#322d2d")
        draw.polygon([(135,146),(225,146),(238,260),(123,260)], fill="#2f6472")
        draw.ellipse((172,187,180,196), fill="#f5cd68")
        for leg, boot in (((132,246,170,368), (124,356,173,385)),
                          ((188,246,226,368), (185,356,236,385))):
            draw.rectangle(leg, fill="#273645")
            draw.ellipse(boot, fill="#513229")
        coordinates = {"neck": (180,149)}
        for side, values in (
                ("left",(137,158,127,174,103,207,92,244,152,252,152,303,151,361)),
                ("right",(222,156,233,173,257,196,269,232,208,252,209,305,211,360))):
            coordinates.update({side+"_"+joint: tuple(values[i*2:i*2+2]) for i, joint in enumerate(
                ("shoulder","armpit","elbow","wrist","hip","knee","ankle"))})
            arm = [coordinates[side+"_"+key] for key in ("shoulder","elbow","wrist")]
            draw.line(arm, width=25, fill="#f5cd68")
            x, y = arm[-1]
            hand_length = 63 if side == "right" else 17
            draw.ellipse((x-10,y-5,x+10,y+hand_length), fill="#e4a786")

        raw = BytesIO()
        original.save(raw, "PNG")
        min_x, min_y, max_x, max_y = original.getbbox()
        expected_joints = {key: ((x-min_x+3)/(max_x-min_x+6), (y-min_y+3)/(max_y-min_y+6))
                           for key, (x, y) in coordinates.items()}
        with TemporaryDirectory() as storage, m.use_account_data(Path(storage)):
            asset = m.register_asset("指定讲师.png", raw.getvalue())["id"]
            index = {asset: {**m.find_asset(asset), "role_name": "讲师", "tags": ["人物"]}}
            speech = row("讲师在键盘输入客户编号。", "讲师")
            speech["character"] = asset
            speech["cues"] = [{"text": speech["spoken"], "start": 0, "end": 4,
                               "words": [{"text": "讲师在键盘", "start": 0}, {"text":"输入客户编号", "start":1.2}]}]
            data = state(speech)
            data["drafts"]["roles"]["art_mode"] = "image"
            profiles = character_skills.index_profiles(index)
            options = asset_library.prepare_roles(data, [speech], profiles)
            data["drafts"]["roles"]["cast"] = {"讲师": asset}
            with (patch("providers.vision_settings", return_value=[True]),
                  patch.object(character_cutout, "joints_from_image", return_value=expected_joints) as identify,
                  patch("providers.role_image", side_effect=AssertionError("Do not redraw the selected original."))):
                asset_library.prepare_character_art(data, [speech], index, profiles, options, lambda *_: None)
                design = data["drafts"]["roles"]["rigs"]["讲师"]
                self.assertTrue(design["look"]["source_pose"])
                self.assertEqual(design["reference"], asset)
                self.assertEqual(design["reference_sha256"], index[asset]["sha256"])
                self.assertFalse(asset_library.prepare_character_art(data, [speech], index, profiles, options, lambda *_: None))
                self.assertEqual(identify.call_count, 1)
            self.assertGreater(design["checks"]["trial"]["poses"],1)
            # An opaque but misplaced joint is not caught by a matte-only test.
            wrong = {**expected_joints,"left_elbow":expected_joints["left_hip"]}
            with (patch("providers.vision_settings",return_value=[True]),
                  patch.object(character_cutout,"joints_from_image",side_effect=[wrong,expected_joints]) as read,
                  patch("providers.role_image",side_effect=AssertionError("Must keep the selected portrait"))):
                corrected = character_art.bind_reference(index[asset]["path"])
                self.assertEqual(corrected["checks"]["readings"],2)
                self.assertTrue(read.call_args.kwargs["correction"]["问题"])
                self.assertEqual(corrected["joints"],character_cutout.joint_map(expected_joints))
            with (patch("providers.vision_settings",return_value=[True]),
                  patch.object(character_cutout,"joints_from_image",return_value=wrong) as read,
                  patch.object(character_art,"register",side_effect=AssertionError("Bad rig installed"))):
                asset_library.prepare_character_art(data,[speech],index,profiles,options,lambda *_:None,
                                                    regenerate="讲师")
                self.assertEqual(read.call_count,character_art.MAX_READINGS)
                self.assertEqual(design,data["drafts"]["roles"]["rigs"]["讲师"])
                self.assertNotIn("blocking",data["drafts"]["roles"]["art_failures"]["讲师"])
            crop = original.crop((min_x, min_y, max_x, max_y))
            with Image.open(index[design["preview"]]["path"]) as texture:
                self.assertEqual(texture.crop((3,3,3+crop.width,3+crop.height)).tobytes(), crop.tobytes())
            for joint, (x, y) in expected_joints.items():
                self.assertAlmostEqual(design["look"]["joints"][joint][0], x, delta=.001)
                self.assertAlmostEqual(design["look"]["joints"][joint][1], y, delta=.001)
            boxes = design["look"]["images"]
            glove_x = (269-min_x+3)/(max_x-min_x+6)
            glove_y = (290-min_y+3)/(max_y-min_y+6)
            x, y, w, h = boxes["right_hand"]["box"]
            self.assertTrue(x < glove_x < x+w and y < glove_y < y+h)
            x, _, w, _ = boxes["right_shin"]["box"]
            self.assertLess(x+w, glove_x)
            layers, _ = character_cutout.draw(design["look"], (200, 300, 340, 450), [], 4, "actor")
            for layer in (item for item in layers if not item.get("rig_skin")):
                self.assertTrue(all(abs(key["x"]-layer["x"]) < .001 and abs(key["y"]-layer["y"]) < .001
                                    and abs(key["rotation"]) < .001 for key in layer["keys"]))
            scenes, record = compose(data, index, paper=True)
            scene = scenes[0]
            self.assertEqual(record[0]["program"], "writing")
            actor = next(group["rig"] for group in scene["groups"] if group.get("rig"))
            self.assertEqual(actor["facing"], 1)
            self.assertGreaterEqual(actor["contacts"][0][0], 1.2)
            self.assertTrue(any(layer["name"] == "输入光标" for layer in scene["layers"]))
            keyboard = next(layer for layer in scene["layers"] if layer["name"] == "键盘")
            self.assertTrue(all(keyboard["x"] <= x <= keyboard["x"]+keyboard["w"]
                                and keyboard["y"] <= y <= keyboard["y"]+keyboard["h"]
                                for _, x, y in actor["contacts"]))
            feedback = [layer for layer in scene["layers"] if layer["name"] == "按键反馈"]
            self.assertAlmostEqual(feedback[0]["start"], actor["contacts"][0][0])
            self.assertFalse(any(layer["name"] == "笔迹" for layer in scene["layers"]))
            idle_hand = next(layer for layer in scene["layers"] if layer["name"] == "左手")
            self.assertTrue(all(abs(key["x"]-idle_hand["x"]) < .001 and abs(key["y"]-idle_hand["y"]) < .001
                                for key in idle_hand["keys"]))
            data["generation"] = {"scene_routing": True}
            speech["shot_spec"] = {"kind": "character", "items": [{"label": "客户编号", "trigger": "客户编号"}]}
            asset_library.route_scenes(data, [speech], index)
            _, routed_record = compose(data, index, paper=True)
            self.assertEqual(routed_record[0]["program"], "writing")
            # The same picture can also write by hand. Check the grip
            # after IK, rather than an ideal target beyond the sleeve.
            writing = row("讲师先看表格，再写下编号。", "讲师")
            writing.update(character=asset, screen_type="character", points=["表格","编号"],
                           point_triggers=["表格","写下编号"], layout="list",
                           cues=[{"text":"讲师先看表格","start":0,"end":1},
                                 {"text":"再写下编号","start":2,"end":4}])
            asset_library.prepare_roles(data,[writing],profiles)
            data["drafts"]["storyboard"]["shots"] = [writing]
            data["generation"]["shot_granularity"] = "logic"
            scenes, record = compose(data,index,paper=True)
            self.assertEqual(record[0]["program"],"writing")
            stroke = next(p for p in scenes[0]["layers"] if p["name"] == "铅笔")
            contacts = record[0]["actual"]["characters"][0]["contacts"]
            self.assertTrue(contacts and contacts[0][0] >= 2)
            self.assertEqual([k["t"] for k in stroke["keys"]], sorted(set(t for t,_,_ in contacts)))
            for key, (_,x,y) in zip(stroke["keys"],contacts):
                self.assertLess(dist(runtime.center(stroke,key),(x,y)),15)
            text_times = [p["start"] for p in scenes[0]["layers"] if p["name"] == "手写内容"]
            self.assertTrue(text_times[0] < 1 < text_times[1])
            character_quality.inspect_project({"scenes":scenes},record)
            self.assertEqual(record[0]["motion_checks"][0]["contacts"],len(contacts))
            ink = next(p for p in scenes[0]["layers"] if p["name"] == "落笔痕迹")
            ink["y"] += 80
            with self.assertRaisesRegex(character_quality.MotionError,"笔尖与落笔痕迹脱离"):
                character_quality.inspect_project({"scenes":scenes},record)
            ink["y"] -= 80
            for k in stroke["keys"]:
                k["x"] += 150
            with self.assertRaisesRegex(character_quality.MotionError,"笔与手掌脱离"):
                character_quality.inspect_project({"scenes":scenes},record)

    def test_automatic_rechecks_have_a_limit_and_reject_both_bad_portraits(self):
        actor = {"role":"操作员", "personality":"自然","character":""}
        speech = {**row("操作员输入编号。"), "narrative_cast":[actor]}
        data = state(speech)
        with (patch("providers.capabilities", return_value={"image": True}),
              patch("providers.vision_settings",return_value=[True]),
              patch("providers.role_image",return_value=("cover.png",b"raw")) as draw,
              patch.object(character_cutout,"matte",return_value=object()),
              patch.object(character_cutout,"joints_from_image",return_value={}) as read,
              patch.object(character_art,"register",side_effect=AssertionError("Invalid portrait registered"))):
            for _ in range(2):  # approving again must not start another paid attempt
                asset_library.prepare_character_art(data,[speech],{},{},{},lambda *_:None)
        roles = data["drafts"]["roles"]
        self.assertFalse(roles["rigs"])
        self.assertTrue(roles["art_failures"]["操作员"]["blocking"])
        self.assertEqual(draw.call_count,character_art.MAX_PORTRAITS)
        self.assertEqual(read.call_count,character_art.MAX_PORTRAITS*character_art.MAX_READINGS)
        self.assertIn("上次原画未通过",draw.call_args.args[0])

    def test_vision_outage_retries_the_read_without_buying_another_portrait(self):
        with (patch("providers.vision_settings",return_value=[True]),
              patch("providers.role_image",return_value=("cover.png",b"raw")) as draw,
              patch.object(character_cutout,"matte",return_value=object()),
              patch.object(character_cutout,"joints_from_image",side_effect=providers.VisionError("未完成")) as read):
            with self.assertRaises(providers.VisionError):
                character_art.generate("员工","","","")
        self.assertEqual(draw.call_count,1)
        self.assertEqual(read.call_count,2)

    def test_mascot_without_layers_never_draws_an_unrelated_stock_body(self):
        design = {"form": "mascot"}
        self.assertIsNone(casting.design({"role": "讲师", "design": design}, "my-project"))
        self.assertFalse(character_motion.drawable(design))
        with self.assertRaisesRegex(ValueError, "图层"):
            character_motion.mascot_layers(None, design)
        shot = row("挥手向大家问好", "讲师")
        data = state(shot)
        data["drafts"]["roles"]["rigs"] = {"讲师": {"look": design, "source": "", "id": "stale"}}
        self.assertFalse(compose(data)[1][0]["actual"]["characters"])

    def test_primitive_mascot_is_rejected_even_from_the_saved_automatic_cast(self):
        parts = character_motion.native_parts([
            {"name": name, "shape": shape, "box": box, "joint": joint, "color": "#397494"}
            for name, shape, box, joint in (
                ("身体", "rect", [80, 70, 80, 100], "body"),
                ("左眼", "ellipse", [95, 92, 15, 15], "eye"),
                ("右眼", "ellipse", [130, 92, 15, 15], "eye"),
                ("左臂", "pill", [60, 110, 25, 12], "arm"),
                ("右臂", "pill", [155, 110, 25, 12], "static"),
            )])
        primitive = {"form": "mascot", "parts": parts}
        self.assertTrue(character_motion.drawable(primitive))
        self.assertIsNone(casting.design({"role": "讲师", "design": primitive}, "trial"))
        shot = row("讲师走进来，挥手向大家问好", "讲师")
        data = state(shot, use_library=False)
        data["drafts"]["roles"]["rigs"] = {"讲师": {"look": primitive, "source": "", "id": "stale"}}
        _, record = compose(data)
        self.assertFalse(record[0]["actual"]["characters"])
        developed = {**primitive, "parts": [*parts, {**parts[0], "name": "外壳", "box": [72, 66, 96, 54]}]}
        self.assertIsNotNone(casting.design({"role": "讲师", "design": developed}, "trial"))

    def test_generated_png_parts_reuse_a_rig_and_accept_new_timeline_actions(self):
        from io import BytesIO
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from PIL import Image, ImageChops, ImageDraw

        image = Image.new("RGB", (750, 750), "#ff00ff")
        draw = ImageDraw.Draw(image)
        draw.ellipse((317, 78, 433, 219), fill="#b98262")
        draw.polygon([(307,211),(443,211),(461,462),(289,462)], fill="#52907e")
        for upper, lower, hand, leg, shoe in (
            ((315,222),(249,325),(185,401), (302,430,353,648), (285,630,352,662)),
            ((435,222),(501,325),(565,401), (397,430,448,648), (398,630,465,662)),
        ):
            draw.line([upper, lower, hand], width=38, fill="#e6dab2")
            x,y = hand
            draw.ellipse((x-20,y-12,x+20,y+33), fill="#b98262")
            draw.rectangle(leg, fill="#304f44")
            draw.ellipse(shoe, fill="#493b32")
        png = BytesIO()
        image.save(png, "PNG")
        coordinates = {"neck": (375,212)}
        for side, values in (("left", (315,222,321,270,249,325,185,400,329,440,329,540,330,636)),
                             ("right",(435,222,429,270,501,325,565,400,421,440,421,540,420,636))):
            coordinates.update({side+"_"+joint: tuple(values[i*2:i*2+2]) for i,joint in enumerate(
                ("shoulder","armpit","elbow","wrist","hip","knee","ankle"))})
        x0,y0,x1,y1 = ImageChops.difference(image, Image.new("RGB", image.size, "#ff00ff")).getbbox()
        x0,y0,x1,y1 = x0-2,y0-2,x1+2,y1+2
        joints = {key: ((x-x0)/(x1-x0),(y-y0)/(y1-y0)) for key,(x,y) in coordinates.items()}
        missed = {**joints,"left_elbow":(joints["left_elbow"][0]-.092,joints["left_elbow"][1])}
        with patch.object(character_cutout,"joints_from_image",return_value=missed) as read:
            corrected = character_art.bind_original(character_cutout.matte(png.getvalue()))
            self.assertTrue(corrected["checks"]["contour_corrected"])
            self.assertEqual(read.call_count,2)
            self.assertAlmostEqual(corrected["joints"]["left_elbow"][0],joints["left_elbow"][0],delta=.02)
        data = state(row("讲师挥手向大家问好", "讲师"), row("讲师向左指向菜单", "讲师", 4), use_library=False)
        data["drafts"]["roles"]["art_mode"] = "image"
        rows = data["drafts"]["storyboard"]["shots"]
        options = asset_library.prepare_roles(data, rows, {})
        index = {}
        with TemporaryDirectory() as storage:
            storage_token = m.ACCOUNT_DATA.set(Path(storage))
            try:
                with (patch("providers.capabilities", return_value={"image": True}),
                      patch("providers.vision_settings", return_value=[True]),
                      patch.object(character_cutout, "joints_from_image", return_value=joints),
                      patch("providers.role_image", return_value=("fixture.png", png.getvalue())) as generate):
                    installed = asset_library.prepare_character_art(data, rows, index, {}, options, lambda *_: None)
                    created = data["drafts"]["roles"]["rigs"]["讲师"]
                    self.assertEqual(set(created["look"]["images"]), set(character_cutout.NAMES))
                    self.assertTrue(created["look"]["source_pose"])
                    self.assertIn(created["preview"], installed)
                    self.assertTrue(all(item["reusable"] is False for item in installed.values()))
                    self.assertFalse(asset_library.prepare_character_art(data, rows, index, {}, options, lambda *_: None))
                    self.assertEqual(generate.call_count, 1)
                scenes, _ = compose(data, index, paper=True)
                scenes = [m.normalize_shot(shot, index, set()) for shot in scenes]
                rigs = [next(group for group in shot["groups"] if group.get("rig")) for shot in scenes]
                self.assertEqual(rigs[0]["rig_id"], rigs[1]["rig_id"])
                rig = rigs[1]
                self.assertEqual(rig["rig"]["look"]["form"], "cutout")
                parts = [layer for layer in scenes[1]["layers"] if layer["group"] == rig["id"]]
                self.assertTrue(all(part["type"] == "image" for part in parts))
                texture, = [part for part in parts if part.get("rig_skin")]
                mesh = rig["rig"]["look"]["mesh"]
                self.assertEqual(texture["asset"], mesh["asset"])
                self.assertTrue(mesh["vertices"] and mesh["triangles"])
                # A regenerated role keeps the same identity and timing across the film.
                trial = m.normalize_project({"name":"复检", "ratio":"16:9", "scenes":scenes}, index)
                swapped = timeline_ops.replace_character_art(trial, created, deepcopy(created), [], index)
                for before, after in zip(trial["scenes"], swapped["scenes"]):
                    self.assertEqual([p["id"] for p in before["layers"]], [p["id"] for p in after["layers"]])
                    self.assertEqual([g["rig"]["clips"] for g in before["groups"] if "rig" in g],
                                     [g["rig"]["clips"] for g in after["groups"] if "rig" in g])
                legacy = deepcopy(scenes[1])
                old_group = next(group for group in legacy["groups"] if group.get("rig"))
                old_look = old_group["rig"]["look"]
                old_look.pop("binding_version")
                old_look.pop("source_pose")
                for side in ("left","right"):
                    x,_ = old_look["joints"][side+"_hip"]
                    old_look["joints"][side+"_hip"] = (x,.64)
                with patch("providers.role_image",side_effect=AssertionError("Must reuse original portrait")):
                    repaired = timeline_ops.character_action({"shot":legacy,"group":rig["id"],"rebind":True},index)
                fitted = repaired["rig"]["look"]
                self.assertEqual(fitted["binding_version"], character_cutout.BINDING_VERSION)
                self.assertEqual(fitted["mesh"]["asset"],texture["asset"])
                self.assertLess(fitted["joints"]["left_hip"][1],.60)
                self.assertEqual(repaired["rig"]["clips"],rig["rig"]["clips"])
                self.assertEqual({part["id"] for part in repaired["parts"]},{part["id"] for part in parts}-{texture["id"]})
                changed = timeline_ops.character_action({"shot": scenes[1], "group": rig["id"], "action": "wave",
                    "face": "smile", "start": 1, "end": 2}, index)
                self.assertIn("wave", [clip["action"] for clip in changed["rig"]["clips"]])
                hand = next(part for part in parts if part["name"] == "左手")
                forearm = next(part for part in parts if part["name"] == "左前臂")
                by_part = {part["id"]:part["keys"] for part in changed["parts"]}
                self.assertTrue(by_part[hand["id"]])
                for t in (1.3,1.55,1.7):
                    h = runtime.pose_at({**hand,"keys":by_part[hand["id"]]},t)
                    f = runtime.pose_at({**forearm,"keys":by_part[forearm["id"]]},t)
                    self.assertLess(abs(h["rotation"]-f["rotation"]),20)
            finally:
                m.ACCOUNT_DATA.reset(storage_token)

    def test_no_people_policy_beats_legacy_cast(self):
        data = state(row("你问AI一个问题，AI回答了。", "主持人"), brief="不使用资产库，不要生成人物")
        self.assertEqual(casting.policy(data), {"actors": False, "library": False})
        self.assertFalse(compose(data)[1][0]["actual"]["characters"])

    def test_equally_good_roles_require_a_choice_but_a_reference_breaks_the_tie(self):
        shot = row("向观众挥手", "主持人")
        profiles = {i: dict(id=i, name=i, asset=i, tags=["主持人"]) for i in ("甲", "乙")}
        data = state(shot)
        result = asset_library.prepare_roles(data, [shot], profiles)
        self.assertTrue(result["主持人"]["ask"])
        self.assertEqual(casting.choices([shot], profiles, ["乙"])["主持人"]["selected"], "乙")

    def test_nonhuman_rig_and_exact_grip(self):
        data = state(row("写下姓名", "拟人书"))
        scene = compose(data, paper=True)[0][0]
        group = next(g for g in scene["groups"] if g.get("rig"))
        self.assertEqual(group["rig"]["look"]["form"], "open-book")
        hand = next(p for p in scene["layers"] if p["name"] == "左手")
        self.assertTrue(group["rig"]["contacts"])
        for t, x, y in group["rig"]["contacts"]:
            key = next(k for k in hand["keys"] if k["t"] == t)
            self.assertLess(dist(runtime.center(hand, key), (x, y)), .001)

    def test_legacy_mascot_edits_use_existing_geometry_without_a_new_body(self):
        layers = [{"name": name, "type": "shape", "shape": "ellipse", "color": "#228866",
                   "x": x, "y": y, "w": w, "h": h} for name, x, y, w, h in (
                       ("角色轮廓", 80, 50, 125, 130), ("左臂", 61, 120, 18, 32), ("左手", 58, 150, 22, 23),
                       ("左眼", 120, 89, 10, 12), ("右眼", 164, 89, 10, 12), ("嘴部", 138, 123, 15, 6))]
        group = actor_shot()["groups"][0]
        group["rig"].update(look={"form": "mascot"}, bounds=[20, 10, 240, 240])
        for part in layers:
            part.update(group=group["id"], id=m.uid())
        shot = m.normalize_shot({"layers": layers, "groups": [group], "duration": 4}, {}, set())
        update = timeline_ops.character_action(dict(shot=shot, group=group["id"], start=1., end=3.,
                                                     action="wave", face="smile"), {})
        self.assertIn(layers[2]["id"], {part["id"] for part in update["parts"] if part["keys"]})
        self.assertTrue({part["id"] for part in update["parts"]} <= {p["id"] for p in layers})
        self.assertNotIn("parts", update["rig"]["look"])

    def test_edit_retimes_only_one_character_and_respects_locks(self):
        shot, other = actor_shot(), actor_shot()
        shot["groups"].extend(other["groups"])
        shot["layers"].extend(other["layers"])
        group = shot["groups"][0]
        hand = next(p for p in shot["layers"] if p["name"] == "左手")
        payload = dict(shot=shot, group=group["id"], start=2., end=3.5, action="wave", face="smile")
        original = deepcopy(shot)
        patch = timeline_ops.character_action(payload, {})
        self.assertEqual(shot, original)
        self.assertEqual(patch["rig"]["clips"][-1], dict(start=2., end=3.5, action="wave", face="smile"))
        self.assertFalse({p["id"] for p in patch["parts"]} & {p["id"] for p in other["layers"]})
        keys = next(p for p in patch["parts"] if p["id"] == hand["id"])["keys"]
        self.assertEqual([k for k in keys if k["t"] < 2], [k for k in hand["keys"] if k["t"] < 2])
        self.assertNotEqual(keys, hand["keys"])
        for invalid in ({"action": "unknown"}, {"face": "unknown"}, {"end": 6}, {"start": 3.5}):
            with self.assertRaises(ValueError):
                timeline_ops.character_action({**payload, **invalid}, {})
        hand["locked"] = True
        with self.assertRaisesRegex(ValueError, "解锁"):
            timeline_ops.character_action(payload, {})

    def test_save_and_place_keeps_the_rig_and_offsets_its_clips(self):
        shot = actor_shot()
        preset = motion_assets.normalized_preview("角色", "16:9", shot, shot["groups"][0])
        project = m.normalize_project({"name": "测试", "ratio": "16:9", "scenes": [{"duration": 5}]}, {})
        result = motion_assets.place(project, preset, {"start": 1, "end": 3, "tracks": ["mg"]}, {})
        group = result["scenes"][0]["groups"][0]
        self.assertEqual(group["rig_id"], shot["groups"][0]["rig_id"])
        self.assertEqual(group["rig"]["clips"][0]["start"], 1.05)
        with TemporaryDirectory() as tmp, patch.object(m, "DATA", Path(tmp)):
            asset = motion_assets.save(preset)
            data = state(row("主持人挥手", "主持人"))
            scenes, _ = compose(data, {asset["id"]: asset})
            reused = next(g for g in scenes[0]["groups"] if g.get("rig"))
            self.assertEqual(reused["rig_id"], group["rig_id"])
            self.assertEqual(reused["rig"]["clips"][0]["action"], "wave")

    def test_scene_grounding_keeps_later_requirements_out_of_the_previous_cut(self):
        a, b = row("我要一杯去冰"), row("三分甜，加珍珠", start=4)
        a.update(points=["去冰", "三分甜", "加珍珠"], keywords=["三分甜"])
        scene_schema.ground([a, b])
        self.assertEqual(a["points"], ["去冰"])
        self.assertEqual(b["keywords"], ["三分甜", "加珍珠"])
        self.assertEqual(scene_schema.describe(b, 2).cues[0].label, "三分甜")

    def test_picture_request_without_library_calls_image_provider_once(self):
        for kind in ("定制插画", "实拍照片"):
            data = state(row("介绍设备", visual="展示车间设备的"+kind), use_library=False)
            raw = b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jM1sAAAAASUVORK5CYII=")
            with TemporaryDirectory() as tmp, patch.object(m, "DATA", Path(tmp)), patch(
                    "providers.capabilities", return_value={"image": True}), patch(
                    "providers.structured", return_value=("test", {})), patch(
                    "providers.role_image", return_value=("asset.png", raw)) as generate:
                index = {}
                media, created = visual_assets.prepare(data, index, lambda *_: None)
                self.assertTrue(created, media["failures"])
                self.assertEqual(media["routes"][0]["source"], "generated")
                data["drafts"]["roles"]["media"] = media
                again, _ = visual_assets.prepare(data, index, lambda *_: None)
                self.assertEqual(again["placements"], media["placements"])
                generate.assert_called_once()
                self.assertFalse(m.in_library(index[media["placements"][0]["asset"]]))

    def test_router_preserves_approved_matches_and_native_vectors(self):
        images = {"pic": {"title": "仓库实拍.png", "kind": "图片", "library_approved": True}}
        self.assertEqual(asset_router.route(row("仓库"), {"name": "仓库"}, images, "pic")["source"], "local")
        for name, source in (("搜索图标", "icon"), ("箭头", "svg")):
            route = asset_router.route(row(name, visual=name), {"name": name}, {}, None)
            self.assertEqual(route["source"], source)
            self.assertIn("<svg", asset_router.svg(route["key"]))

    def test_only_scoped_explicit_video_goes_to_the_video_track(self):
        index = {"clip": {"kind": "视频", "title": "流程.mp4", "seconds": 5, "library_approved": True}}
        shots = [row("演示操作", visual="插入录屏 流程.mp4"), row("下一步", start=4, visual="参考视频 流程.mp4")]
        data = state(*shots)
        with patch("providers.structured", return_value=("test", {})), patch("providers.capabilities", return_value={}):
            media, _ = visual_assets.prepare(data, index, lambda *_: None)
        data["drafts"]["roles"]["media"] = media
        scenes, _ = compose(data, index)
        self.assertEqual(m.normalize_shot(scenes[0], index, set())["asset"], "clip")
        self.assertTrue(scenes[0]["media_frame"])
        self.assertFalse(any(p["type"] == "image" for s in scenes for p in s["layers"]))
        self.assertNotIn("asset", scenes[1])
        with self.assertRaisesRegex(ValueError, "视频不可用"):
            compose(data, {})
