"""Check that style packs compose native shots without changing narration timing."""

import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

import conversation
import edits
import mg_style_samples
import mg_styles
import model as m
import motion_layout
import production as flow
import server


class MGStyleTests(unittest.TestCase):
    def test_all_packs_provide_six_layouts_and_same_scale_non_percentage_data(self):
        for style_id in mg_styles.STYLES:
            for ratio in ("16:9", "9:16"):
                with self.subTest(style=style_id, ratio=ratio):
                    project = mg_style_samples.sample_project(style_id, ratio, sample=mg_style_samples.TRAVEL)
                    self.assertEqual(project["ratio"], ratio)
                    self.assertEqual([shot["groups"][0]["name"].split(" · ")[-1] for shot in project["scenes"]],
                                     list(mg_styles.LAYOUTS.values()))
                    self.assertTrue(all(not layer["locked"] for shot in project["scenes"] for layer in shot["layers"]))
                    style = mg_styles.STYLES[style_id]
                    self.assertEqual([shot["caption_style"]["color"] for shot in project["scenes"]],
                                     [mg_styles.palette(style, variant)["ink"] for variant in mg_styles.LAYOUTS])
                    data_layers = project["scenes"][4]["layers"]
                    if style_id == "mg-flat-cartoon":
                        filled = [item for item in data_layers if item["name"] == "图标计量"]
                        lengths = [sum(item["w"] for item in filled if item["beat"]["cue"] == label)
                                   for label in ("打车 30 元", "住宿 240 元")]
                    elif style_id == "mg-bauhaus":
                        bars = [item for item in data_layers if item["name"] == "数值柱"]
                        lengths = [item["h"] for item in bars]
                        self.assertTrue(all(item["motion_direction"] == "up" for item in bars))
                        self.assertAlmostEqual(bars[0]["y"] + bars[0]["h"], bars[1]["y"] + bars[1]["h"])
                    else:
                        lengths = [item["w"] for item in data_layers if item["name"] == "数值长度"]
                    self.assertEqual(len(lengths), 2)
                    self.assertAlmostEqual(lengths[1] / lengths[0], 8, places=2)

    def test_one_style_adapts_to_new_content_and_content_controls_the_first_shot(self):
        row = {"start": 0, "end": 2.4, "anchor": .18, "title": "账号开通与检查", "layout": "flow",
               "screen": "", "spoken": "先填姓名，再检查权限", "points": ["填姓名", "检查权限"]}
        shot = flow.make_scene(row, None, None, "9:16", style=mg_styles.STYLES["mg-flat-cartoon"], opening=True)
        self.assertEqual(shot["groups"][0]["name"], "扁平卡通 · 步骤")
        self.assertEqual([layer["text"] for layer in shot["layers"] if layer["type"] == "text"],
                         ["账号开通与检查", "填姓名", "检查权限"])
        no_claim = {**row, "layout": "compare", "spoken": "两组花销大约相当", "points": ["30 元", "240 元"]}
        self.assertEqual(motion_layout.style_variant(no_claim), "comparison")

    def test_repeated_flow_shots_use_distinct_components_at_the_spoken_beats(self):
        key = "mg-frosted-glass"
        voice = "upload-123456789012345678"
        sample = ("入职流程", tuple(
            (title, "flow", [first, second], [(start, start+2, first), (start+2, start+4, second)])
            for title, first, second, start in (
                ("提交申请", "填写表格", "提交申请", 0),
                ("开通账号", "收到邀请", "设置密码", 4),
                ("领取设备", "核对编号", "确认签收", 8),
            )
        ))
        rows = list(mg_style_samples.sample_rows(sample))
        cues = [cue for row in rows for cue in row["cues"]]
        state = {"folder": flow.DEFAULT, "template": key,
                 "drafts": {"roles": {"cast": {}}, "storyboard": {"shots": rows}, "audio": {"asset": voice},
                            "timing": {"cues": cues}}}
        for ratio in ("16:9", "9:16"):
            with self.subTest(ratio=ratio):
                project = flow.assemble(state, {"ratio": ratio}, {key: mg_styles.item(key, flow.DEFAULT)},
                                        {voice: {"kind": "音频", "seconds": 12}})
                first, second, third = [shot["layers"] for shot in project["scenes"]]
                self.assertIn("流程节点", [layer["name"] for layer in first])
                self.assertIn("步骤卡片", [layer["name"] for layer in second])
                self.assertIn("流程轨道", [layer["name"] for layer in third])
                labels = [next(layer for layer in layers if layer["text"] == text)
                          for layers, text in ((second, "设置密码"), (third, "确认签收"))]
                self.assertEqual([(layer["start"], layer["beat"]["basis"]) for layer in labels],
                                 [(2, "cue"), (2, "cue")])
                self.assertEqual([layer["motion"] for layer in labels], ["diagonal-wipe", "center-wipe"])
                packet = next(layer for layer in third if layer["name"] == "推进光点")
                self.assertLess(packet["keys"][0]["t"], packet["keys"][1]["t"])
                self.assertEqual(packet["keys"][-1]["t"], labels[-1]["start"])
                self.assertTrue(all(not layer["locked"] for layers in (second, third) for layer in layers))

    def test_changing_a_pack_keeps_audio_and_word_anchors_in_the_editable_project(self):
        rows = list(mg_style_samples.sample_rows())
        rows[2]["cues"][1]["words"] = [
            {"text": "再", "start": 9.85},
            {"text": "填写申请", "start": 10.12},
        ]
        cues = [cue for row in rows for cue in row["cues"]]
        audio_end = cues[-1]["end"]
        voice = "upload-123456789012345678"
        index = {voice: {"kind": "音频", "seconds": audio_end}}
        for key in mg_styles.STYLES:
            state = {"folder": flow.DEFAULT, "template": key,
                     "drafts": {"roles": {"cast": {}}, "storyboard": {"shots": rows},
                                "audio": {"asset": voice}, "timing": {"cues": cues}}}
            project = flow.assemble(state, {"ratio": "9:16"}, {key: mg_styles.item(key, flow.DEFAULT)}, index)
            labels = [(layer["text"], layer["start"], layer["beat"]["basis"])
                      for shot in project["scenes"] for layer in shot["layers"]
                      if layer.get("beat", {}).get("part") == "label"]
            self.assertEqual(project["captions"], cues)
            self.assertTrue(project["captions_locked"])
            self.assertEqual(project["audio"][0]["end"], audio_end)
            self.assertTrue(project["audio"][0]["locked"])
            self.assertEqual(project["audio"][0]["asset"], voice)
            self.assertIn(("填写申请", 1.92, "word"), labels)
            if key != "mg-product-demo":
                connector = next(layer for layer in project["scenes"][2]["layers"] if layer["name"] == "步骤连接 1")
                self.assertAlmostEqual(connector["start"] + connector["motion_duration"] / 2, 1.92, places=3)
                self.assertEqual(connector["motion_duration"], .60)
                self.assertEqual(connector["beat"]["offset"], -.30)

    def test_starting_from_style_card_retains_portrait_ratio(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(m, "DATA", Path(directory)):
            summary = server.template_list({}, flow.DEFAULT)
            packs = {item["id"]: item for item in summary if item.get("style_pack")}
            self.assertEqual(set(packs), set(mg_styles.STYLES))
            key = "mg-frosted-glass"
            result = server.StudioHandler.mutate(None, "/api/production-new", {
                "folder": flow.DEFAULT, "name": "竖版教学", "ratio": "9:16", "template": key})
            self.assertEqual(result["project"]["ratio"], "9:16")
            state = {"guided_course": {}}
            flow.choose_course_template(state, key, {key: mg_styles.item(key, flow.DEFAULT)}, "9:16")
            self.assertEqual(state["guided_course"]["ratio"], "9:16")

    def test_gallery_templates_open_as_editable_multi_shot_projects(self):
        markers = {"mg-editorial-data": "数值长度", "mg-product-demo": "界面外框", "mg-flow-guide": "主干连线"}
        with tempfile.TemporaryDirectory() as directory, patch.object(m, "DATA", Path(directory)):
            for key, prefix in markers.items():
                with self.subTest(template=key):
                    first = server.StudioHandler.mutate(None, "/api/new", {"folder": flow.DEFAULT, "template": key})
                    second = server.StudioHandler.mutate(None, "/api/new", {"folder": flow.DEFAULT, "template": key})
                    self.assertNotEqual(first["id"], second["id"])
                    project = first["project"]
                    self.assertGreaterEqual(len(project["scenes"]), 4)
                    self.assertTrue(project["captions"])
                    self.assertTrue(any(
                        layer["name"].startswith(prefix) and not layer["locked"]
                        for shot in project["scenes"] for layer in shot["layers"]))

    def test_one_structured_data_shot_chooses_three_different_components(self):
        raw = {"title": "首次解决率", "layout": "compare",
               "shot_spec": {"kind": "data", "unit": "%", "items": [
                   {"label": "上月", "value": 62, "trigger": "上月"},
                   {"label": "本月", "value": 78, "trigger": "本月"},
               ]}}
        cues = [{"start": 0, "end": 1.3, "text": "上月 62%"}, {"start": 1.3, "end": 4, "text": "本月 78%"}]
        row = flow.storyboard_rows([raw], [{"start": 0, "end": 4, "anchor": .18,
                                           "spoken": "上月 62%，本月 78%", "cues": cues}])[0]
        for key, mark in (("mg-flat-cartoon", "图标计量"), ("mg-blueprint", "数值扫描线"),
                          ("mg-editorial-data", "数值长度")):
            shot = flow.make_scene(row, None, None, "16:9", style=mg_styles.STYLES[key])
            native = [layer for layer in shot["layers"] if layer["name"] == mark]
            self.assertTrue(native)
            self.assertIn("78%", [layer.get("text") for layer in shot["layers"]])
            current = [layer for layer in native if layer["beat"]["cue"] == "本月"]
            self.assertTrue(current)
            if key == "mg-flat-cartoon":
                self.assertEqual(min(layer["start"] for layer in current), 1.3)
                self.assertGreater(len({layer["start"] for layer in current}), 1)
            else:
                self.assertTrue(all(layer["start"] == 1.3 for layer in current))
                scale_max = next(layer for layer in shot["layers"] if layer.get("text") == "100%")
                rail = next(layer for layer in shot["layers"] if layer["name"] == "数值底线")
                self.assertAlmostEqual(scale_max["x"] + scale_max["w"] / 2, rail["x"] + rail["w"])
        invalid = {**raw, "shot_spec": {**raw["shot_spec"], "items": [
            raw["shot_spec"]["items"][0], {"label": "本月", "value": 92, "trigger": "本月"}]}}
        self.assertEqual(flow.storyboard_rows([invalid], [row])[0]["shot_spec"]["kind"], "concept")
        swapped = {**raw, "shot_spec": {**raw["shot_spec"], "items": [
            {"label": "上月", "value": 78, "trigger": "上月"},
            {"label": "本月", "value": 62, "trigger": "本月"}]}}
        self.assertEqual(flow.storyboard_rows([swapped], [row])[0]["points"], [])

    def test_percentage_dials_keep_exact_angles_when_content_changes(self):
        style = mg_styles.STYLES["mg-frosted-glass"]
        metrics = [("试运行", 0), ("第一次", 62), ("第二次", 100)]
        cues = [{"start": i, "end": i + 1, "text": f"{label} {value}%"}
                for i, (label, value) in enumerate(metrics)]
        row = {"title": "验收通过率", "layout": "compare", "points": [], "start": 0, "end": 3,
               "anchor": .16, "spoken": "，".join(cue["text"] for cue in cues), "cues": cues,
               "shot_spec": {"kind": "data", "unit": "%", "items": [
                   {"label": label, "value": value, "trigger": label} for label, value in metrics]}}
        for ratio in ("16:9", "9:16"):
            raw = flow.make_scene(row, None, None, ratio, style=style)
            layers = m.normalize_project({"ratio": ratio, "scenes": [raw]}, {})["scenes"][0]["layers"]
            arcs = [layer for layer in layers if layer.get("shape") == "gauge"]
            self.assertEqual([layer["arc_sweep"] for layer in arcs], [223.2, 360])
            self.assertEqual([layer["start"] for layer in arcs], [1, 2])
            self.assertEqual([layer["text"] for layer in layers if layer["motion"] == "count"], ["0%", "62%", "100%"])
            self.assertEqual([layer["text"] for layer in layers if layer["name"] == "数据标签"],
                             [label for label, _ in metrics])
            for layer in layers:
                self.assertGreaterEqual(layer["x"], 0)
                self.assertLessEqual(layer["x"] + layer["w"], 1920)

    def test_grounded_conditions_get_distinct_branches_and_keep_word_anchors(self):
        rows = list(mg_style_samples.sample_rows(mg_style_samples.GALLERY_SAMPLES["mg-flow-guide"]))
        row = rows[2]
        self.assertEqual([link["condition"] for link in row["relations"]], ["信息齐全", "资料不足"])
        row["cues"][1]["words"] = [{"text": "资料不足", "start": 13.35},
                                   {"text": "请用户补充", "start": 14}]
        shot = flow.make_scene(row, None, None, "16:9", style=mg_styles.STYLES["mg-flow-guide"],
                               approved={"id": "layout-without-condition-labels"})
        self.assertEqual([layer["text"] for layer in shot["layers"] if layer["name"] == "分支条件"],
                         ["信息齐全", "资料不足"])
        outcomes = [layer for layer in shot["layers"] if layer["name"] == "分支结果"]
        self.assertEqual([layer["text"] for layer in outcomes], ["直接分派", "请用户补充"])
        self.assertEqual((outcomes[1]["start"], outcomes[1]["beat"]["basis"]), (3.35, "word"))
        self.assertEqual(sum(layer.get("shape") == "route" for layer in shot["layers"]), 3)

    def test_cause_uses_directional_motion_and_an_edited_label_survives_restyle(self):
        raw = {"title": "找出成本变化的原因", "layout": "cause", "points": ["订单增加", "配送成本上升"]}
        timing = {"start": 0, "end": 4, "anchor": .14, "spoken": "订单增加，因而配送成本上升",
                  "cues": [{"start": 0, "end": 1.2, "text": "订单增加"},
                           {"start": 1.2, "end": 4, "text": "因而配送成本上升"}]}
        row = flow.storyboard_rows([raw], [timing])[0]
        scene = flow.make_scene(row, None, None, "16:9", style=mg_styles.STYLES["mg-flow-guide"])
        project = m.normalize_project({"scenes": [scene], "captions": timing["cues"]}, {})
        layers = project["scenes"][0]["layers"]
        self.assertTrue(any(layer.get("shape") == "route" and layer["name"] == "因果路径" for layer in layers))
        self.assertTrue(any(layer.get("shape") == "arrow" and layer["name"] == "因果箭头" for layer in layers))
        cause = next(layer for layer in layers if layer.get("text") == "配送成本上升")
        cause["text"] = "配送费上升"
        revised = edits.propose_chat(project, "把第一镜改成科技图纸风", None, {}, [], {}, flow.DEFAULT)["project"]
        result = next(layer for layer in revised["scenes"][0]["layers"] if layer.get("text") == "配送费上升")
        self.assertEqual(result["start"], cause["start"])

    def test_logical_relations_control_composition_and_preserve_all_spoken_nodes(self):
        points = ["产研", "市场", "销售", "生产", "交付", "运维"]
        cues = [{"start": i, "end": i+1, "text": text} for i, text in enumerate(points)]
        timing = {"start": 0, "end": 6, "anchor": 0, "spoken": " ".join(points), "cues": cues}
        links = [{"kind": "sequence", "from_shot": 1, "from_point": i, "from": points[i-1],
                  "to": text, "point": i+1, "trigger": text} for i, text in enumerate(points) if i]
        style = mg_styles.STYLES["mg-frosted-glass"]
        row, = flow.storyboard_rows([{"title": "业务流转", "layout": "list", "points": points,
                                      "relations": links}], [timing], generated=True)
        self.assertEqual(row["layout"], "flow")
        for ratio in ("16:9", "9:16"):
            scene = flow.make_scene(row, None, None, ratio, style=style)
            steps = [layer for layer in scene["layers"] if layer["name"] == "步骤内容"]
            self.assertEqual([layer["text"] for layer in steps], points)
            self.assertEqual([layer["start"] for layer in steps], list(range(6)))
            self.assertEqual(len(scene["mg"]["source"]["relations"]), 5)
        row["relations"] = [{**link, "kind": "parallel"} for link in row["relations"]]
        flow.storyboard_visuals.apply_relations(row)
        scene = flow.make_scene(row, None, None, "16:9", style=style)
        self.assertEqual([layer["text"] for layer in scene["layers"] if layer["name"] == "并列要点"], points)
        self.assertFalse(any(layer.get("shape") in ("arrow", "route") for layer in scene["layers"]))

    def test_one_shot_can_represent_containment_and_input_as_distinct_relations(self):
        cues = [{"start": 0, "end": 1, "text": "公司 SOP 包含业务流"},
                {"start": 1, "end": 2, "text": "也包含财务支持"},
                {"start": 2, "end": 4, "text": "SOP 是 AI 开发的输入"}]
        timing = {"start": 0, "end": 4, "anchor": 0, "spoken": " ".join(cue["text"] for cue in cues), "cues": cues}
        links = [{"kind": kind, "from_shot": 1, "from": "公司 SOP", "source_label": "SOP",
                  "to": cues[i]["text"], "trigger": term, "point": i+1}
                 for i, (kind,term) in enumerate((("containment", "业务流"),("containment", "财务支持"),("input", "AI 开发")))]
        board = {"title": "SOP 的组成与用途", "points": ["业务流", "财务支持", "AI 开发"], "relations": links}
        row, = flow.storyboard_rows([board], [timing], generated=True)
        self.assertEqual(row["layout"], "relations")
        style = mg_styles.STYLES["mg-frosted-glass"]
        scene = flow.make_scene(row, None, None, "16:9", style=style)
        self.assertEqual([layer["shape"] for layer in scene["layers"] if layer["name"] in ("包含连线", "输入产出连线")],
                         ["line", "line", "arrow"])
        self.assertTrue(any(layer.get("text") == "用作输入" for layer in scene["layers"]))
        contained = {**board, "points": board["points"][:2], "relations": links[:2]}
        row, = flow.storyboard_rows([contained], [timing], generated=True)
        scene = flow.make_scene(row, None, None, "16:9", style=style)
        self.assertTrue(any(layer["name"] == "包含范围" for layer in scene["layers"]))
        self.assertEqual([layer["text"] for layer in scene["layers"] if layer["name"] == "包含成员"], ["业务流", "财务支持"])

    def test_chat_restyles_only_the_requested_shot_and_keeps_a_user_layer(self):
        project = mg_style_samples.sample_project("mg-editorial-data")
        project["scenes"][1]["layers"].append({"type": "text", "id": m.uid(), "name": "自定义注释", "text": "保留"})
        audio_id = "upload-123456789012345678"
        index = {audio_id: {"kind": "音频", "seconds": 20}}
        project["audio"] = [{"asset": audio_id, "locked": True, "end": 20}]
        project = m.normalize_project(project, index)
        prompt = "把第二镜改成科技图纸风"
        self.assertEqual(conversation.local_request(prompt, [], [], index, stage="edit", scope=None, awaiting="")["action"],
                         "edit-video")
        proposal = edits.propose_chat(project, prompt, None, index, [], {}, flow.DEFAULT)
        revised = proposal["project"]
        self.assertEqual(revised["mg_style"], "mg-editorial-data")
        self.assertEqual(revised["scenes"][1]["mg"]["style"], "mg-blueprint")
        self.assertEqual(revised["scenes"][1]["id"], project["scenes"][1]["id"])
        self.assertEqual(revised["scenes"][1]["duration"], project["scenes"][1]["duration"])
        self.assertTrue(any(layer["name"] == "数值扫描线" for layer in revised["scenes"][1]["layers"]))
        self.assertEqual(revised["scenes"][1]["layers"][-1]["text"], "保留")
        self.assertEqual(revised["scenes"][:1] + revised["scenes"][2:], project["scenes"][:1] + project["scenes"][2:])
        self.assertEqual(revised["captions"], project["captions"])
        self.assertEqual(revised["audio"], project["audio"])
        selection = edits.propose_chat(project, "把默认风格设为科技图纸", None, index, [], {}, flow.DEFAULT)["project"]
        self.assertEqual(selection["mg_style"], "mg-blueprint")
        self.assertEqual(selection["scenes"], project["scenes"])

    def test_software_and_character_use_their_own_editable_components(self):
        window = {"start": 0, "end": 4, "anchor": .12, "cues": [],
                  "spoken": "打开搜索栏，然后让小周找到手册"}
        for kind, label, marker in (("software", "打开搜索栏", "软件面板"), ("character", "找到手册", "人物轮廓")):
            row = flow.storyboard_rows([{"title": "查看手册", "role": "小周" if kind == "character" else "",
                                        "shot_spec": {"kind": kind, "items": [{"label": label, "trigger": label}]}}],
                                       [window])[0]
            scene = flow.make_scene(row, None, None, "16:9", style=mg_styles.STYLES["mg-blueprint"])
            self.assertTrue(any(layer["name"] == marker for layer in scene["layers"]))
            self.assertTrue(any(layer.get("text") == label for layer in scene["layers"]))

        product = mg_style_samples.sample_project("mg-product-demo")
        layers = product["scenes"][1]["layers"]
        cursors = [layer for layer in layers if layer.get("shape") == "pointer"]
        steps = [layer for layer in layers if layer["name"] == "步骤内容"]
        self.assertEqual(len(cursors), 3)
        self.assertFalse(any(layer["locked"] for layer in cursors))
        self.assertEqual(cursors[1]["keys"][-1]["t"], steps[1]["start"])
        self.assertEqual(cursors[1]["end"], cursors[2]["start"])
