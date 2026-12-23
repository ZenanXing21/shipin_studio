"""Regression checks for the staged flow, scoped assets and bounded timeline edits."""
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from base64 import b64decode

import edits
import model as m
import motion_assets
import motion_sync
import motion_templates
import production as p
import captions
import character_skills
import server
import session_memory
import timeline_ops
import visual_assets


class ProductionTests(unittest.TestCase):
    def test_caption_track_position_is_shared_after_replacement_and_retiming(self):
        anchor = {"x": 960, "y": 210.5}
        first = {"start": 0, "end": 1.8, "text": "输入", "words": [{"start": .3, "text": "输入"}]}
        second = {"start": 2, "end": 3, "text": "输出"}
        raw = {"scenes": [{"duration": 2}, {"duration": 2, "caption_style": {"top": 920}}],
               "captions": [{**first, "position": {"x": 600, "y": 100}}, second],
               "captions_locked": True, "caption_position": anchor}
        saved = m.normalize_project(raw, {})
        self.assertEqual(saved["caption_position"], anchor)
        self.assertEqual(saved["captions"], [first, second])
        self.assertEqual(saved["scenes"][1]["caption_style"]["top"], 920)
        self.assertEqual(captions.srt_text(saved["captions"]), captions.srt_text(raw["captions"]))
        saved["captions"] = [timeline_ops.cue_timing(first, .1, 1.9, .1), {**second, "text": "新字幕"}]
        reopened = m.normalize_project(saved, {})
        self.assertEqual(reopened["caption_position"], anchor)
        self.assertEqual(reopened["captions"][0]["words"][0]["start"], .4)
        del reopened["caption_position"]
        self.assertNotIn("caption_position", m.normalize_project(reopened, {}))

    def test_caption_position_survives_save_and_retiming_without_changing_srt(self):
        cue = {"start": .2, "end": 1.8, "text": "输入与输出",
               "words": [{"start": .3, "text": "输入"}], "position": {"x": 960, "y": 785.125}}
        original = {"scenes": [{"duration": 4, "caption_style": {"top": 930}}],
                    "captions_locked": True, "captions": [cue, {"start": 2, "end": 3, "text": "职责"}]}
        saved = m.normalize_project(original, {})
        self.assertEqual(saved["captions"], original["captions"])
        self.assertTrue(saved["captions_locked"])
        self.assertEqual(m.normalize_project(saved, {}), saved)
        moved = timeline_ops.cue_timing(saved["captions"][0], .3, 1.9, .1)
        self.assertEqual(moved["position"], cue["position"])
        self.assertEqual(moved["words"][0]["start"], .4)
        del saved["captions"][0]["position"]
        self.assertEqual(captions.srt_text(saved["captions"]), captions.srt_text(original["captions"]))

    def test_caption_position_bounds_and_validation(self):
        def track(position):
            return m.normalize_project({"scenes": [{"duration": 1}], "caption_position": position}, {})

        def saved(position):
            project = {"scenes": [{"duration": 1}], "captions": [
                {"start": 0, "end": 1, "text": "职责", "position": position}]}
            return m.normalize_project(project, {})["captions"][0]["position"]
        self.assertEqual(saved({"x": -1, "y": 1200}), {"x": 0, "y": 1080})
        self.assertEqual(track({"x": 2000, "y": -1})["caption_position"], {"x": 1920, "y": 0})
        for invalid in ([], {"x": 100}, {"x": True, "y": 10}, {"x": 3, "y": float("inf")}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                saved(invalid)
            with self.subTest(track=invalid), self.assertRaises(ValueError):
                track(invalid)

    def test_recover_chinese_asset_labels_without_changing_legacy_delete_keys(self):
        from io import BytesIO
        from zipfile import ZipFile
        for codec in ("utf8", "gbk"):
            raw = BytesIO()
            name = "人物/角色说明.txt"
            encoded = name.encode(codec)
            marker = b"x" * (len(encoded)-4) + b".txt"
            with ZipFile(raw, "w") as archive:
                archive.writestr(marker.decode(), b"demo")
            files, folders, _ = p.read_asset_archive(raw.getvalue().replace(marker, encoded))
            self.assertEqual(files, [("角色说明.txt", b"demo", "人物")])
            self.assertEqual(folders, ["人物"])
        old = "流程说明.txt".encode().decode("cp437")
        obj = {"title": old, "id": "abc", "kind": "文档", "placements": [{"name": old, "directory": None}]}
        result = m.public_asset(obj)
        self.assertEqual(result["title"], "流程说明.txt")
        self.assertEqual(result["placements"][0], {"name": old, "display_name": "流程说明.txt", "directory": None})
        self.assertEqual(obj["title"], old)
        self.assertEqual(m.readable_name("图标-α-Café.png"), "图标-α-Café.png")
        for name in ("G3_课程开场.png", "资产库", "技能说明.txt", "人物角色_书本.svg"):
            self.assertEqual(m.display_label(name.encode().decode("cp437")), name)
        self.assertEqual(m.public_asset({**obj, "title": "�.txt", "suffix": ".txt",
                                         "role_name": "课程说明"})["title"], "课程说明 · abc.txt")

    def test_image_thumbnail_keeps_aspect_and_does_not_change_original(self):
        from PIL import Image
        from io import BytesIO
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "横图.png"
            Image.new("RGBA", (320, 160), "#176b5980").save(path)
            raw = path.read_bytes()
            with Image.open(BytesIO(server.image_thumbnail(path, path.stat().st_mtime_ns))) as preview:
                self.assertEqual(preview.size, (112, 56))
                self.assertEqual(preview.getpixel((0, 0))[-1], 128)
            self.assertEqual(path.read_bytes(), raw)

    def test_background_steps_release_only_their_own_session_and_keep_the_workspace(self):
        with tempfile.TemporaryDirectory() as temp, m.use_account_data(Path(temp)):
            a, _ = p.create_video(p.DEFAULT, "对话甲", "16:9")
            b, _ = p.create_video(p.DEFAULT, "对话乙", "16:9")
            entered, release = threading.Event(), threading.Event()
            transition = p.transition

            def wait_for_result(video):
                for _ in range(300):
                    with server.LOCK:
                        if (m.data_dir(), video) not in server.ACTIVE_STEPS:
                            return p.read_state(video)
                    time.sleep(.01)
                self.fail("后台任务未结束")

            def slow(state, *args, **kwargs):
                if state["id"] == a["id"]:
                    entered.set()
                    if not release.wait(4):
                        raise ValueError("等待超时")
                return transition(state, *args, **kwargs)

            data = {"action": "save", "version": 0, "id": a["id"], "request_id": "first",
                    "background": True, "text": "甲的稿件"}
            with patch.object(p, "transition", side_effect=slow) as task:
                try:
                    self.assertEqual(server.production_step(data, p.DEFAULT), {"accepted": "first"})
                    self.assertTrue(entered.wait(2))
                    self.assertEqual(server.production_step(data, p.DEFAULT), {"accepted": "first"})
                    with self.assertRaisesRegex(ValueError, "正在处理"):
                        server.production_step({**data, "request_id": "another"}, p.DEFAULT)
                    server.production_step({**data, "id": b["id"], "request_id": "second", "text": "乙的稿件"}, p.DEFAULT)
                    self.assertEqual(wait_for_result(b["id"])["drafts"]["script"]["text"], "乙的稿件")
                    self.assertEqual(p.read_state(a["id"])["version"], 0)
                finally:
                    release.set()
                    result = wait_for_result(a["id"])
                self.assertEqual(task.call_count, 2)
            self.assertEqual(result["drafts"]["script"]["text"], "甲的稿件")
            self.assertEqual(result["events"][-1]["step_request"], "first")
            server.production_step({**data, "version": 1, "request_id": "bad", "text": ""}, p.DEFAULT)
            self.assertEqual(wait_for_result(a["id"])["version"], 1)
            self.assertIn("口播正文", server.STEP_ERRORS.pop(((m.data_dir(), a["id"]), "bad")))

    def test_storyboard_uses_quoted_cross_shot_relationships_for_editable_branches(self):
        reference = [
            {"start": 0, "end": 1, "anchor": 0, "spoken": "先查 FAQ",
             "cues": [{"start": 0, "end": 1, "text": "先查 FAQ"}]},
            {"start": 1, "end": 6, "anchor": 1, "spoken": "命中已审核答案 就直接回复 未命中则识别意图并人工复核",
             "cues": [{"start": 1, "end": 2, "text": "命中已审核答案",
                       "words": [{"start": 1.1, "end": 2, "text": "命中已审核答案"}]},
                      {"start": 2, "end": 3, "text": "就直接回复"},
                      {"start": 3, "end": 6, "text": "未命中则识别意图并人工复核",
                       "words": [{"start": 3.12, "end": 3.8, "text": "未命中"},
                                 {"start": 3.8, "end": 6, "text": "则识别意图并人工复核"}]}]},
        ]
        links = [
            {"kind": "condition", "from_shot": 1, "from": "先查 FAQ", "to": "命中已审核答案就直接回复",
             "point": 1, "trigger": "命中已审核答案", "condition": "命中"},
            {"kind": "condition", "from_shot": 1, "from": "先查 FAQ", "to": "未命中则识别意图并人工复核",
             "point": 2, "trigger": "未命中", "condition": "未命中"},
        ]
        raw = [{"title": "查 FAQ"}, {"title": "答复分流", "root": "查 FAQ", "layout": "flow",
                                     "points": ["命中已审核答案就直接回复", "未命中则识别意图"],
                                     "keywords": ["人工复核", "未命中"], "relations": links}]
        rows = p.storyboard_rows(raw, reference, generated=True)
        shot = rows[1]
        self.assertEqual(shot["layout"], "hierarchy")
        self.assertEqual(shot["points"], ["直接回复", "识别意图"])
        self.assertFalse(p.storyboard_visuals.copy_issue(shot))
        self.assertEqual([link["at"] for link in shot["relations"]], [1.1, 3.12])
        self.assertEqual([link["basis"] for link in shot["relations"]], ["word", "word"])
        self.assertEqual(p.storyboard_rows(rows, reference)[1]["relations"], shot["relations"])
        scene = p.make_scene(shot, None, None, "16:9")
        branch = [item for item in scene["layers"] if item.get("beat", {}).get("part") == "label"]
        self.assertEqual([item["text"] for item in branch], ["命中已审核答案\n直接回复", "未命中\n识别意图"])
        self.assertEqual([item["start"] for item in branch], [.1, 2.12])
        self.assertIn("人工复核", [item["text"] for item in scene["layers"] if item["type"] == "text"])
        self.assertEqual(scene["mg"]["source"]["relations"][1]["condition"], "未命中")
        broken = {**rows[1], "relations": [{**links[0], "to": "没有出现在旁白"}]}
        with self.assertRaisesRegex(ValueError, "第 2 镜"):
            p.storyboard_rows([rows[0], broken], reference)
        wrong_polarity = {**rows[1], "relations": [{**links[1], "condition": "命中"}]}
        with self.assertRaisesRegex(ValueError, "第 2 镜"):
            p.storyboard_rows([rows[0], wrong_polarity], reference)
        repeated = [{"start": 0, "end": 2, "text": "未命中就分流，命中就回复", "words": [
            {"start": 0, "text": "未命中就分流"}, {"start": 1, "text": "命中就回复"},
        ]}]
        self.assertEqual(motion_sync.find_quoted_anchor(repeated, repeated[0]["text"], "命中", 0, 2),
                         (1, "word"))

    def test_spoken_percentages_use_one_chart_scale_and_the_second_comparison_cue(self):
        cues = [{"start": 0, "end": 2, "text": "上月百分之六十二点五"},
                {"start": 2, "end": 4, "text": "本月百分之七十八"}]
        reference = [{"start": 0, "end": 4, "anchor": 0, "spoken": " ".join(cue["text"] for cue in cues),
                      "cues": cues}]
        raw = {"title": "转化率", "layout": "compare", "points": ["上月 62.50%", "本月 78%"],
               "keywords": ["62.5%", "78%"], "point_triggers": ["上月", "本月"],
               "relations": [{"kind": "contrast", "from_shot": 1, "from": cues[0]["text"],
                              "to": cues[1]["text"], "point": 2, "trigger": "本月"}]}
        row, = p.storyboard_rows([raw], reference, generated=True)
        self.assertEqual(row["points"], ["上月 62.5%", "本月 78%"])
        self.assertFalse(p.storyboard_visuals.copy_issue(row))
        layers = p.make_scene(row, None, None, "16:9")["layers"]
        bars = [layer for layer in layers if layer["name"].startswith("数值长度")]
        self.assertAlmostEqual(bars[0]["w"] / bars[1]["w"], 62.5 / 78)
        self.assertEqual([layer["start"] for layer in layers if layer.get("beat", {}).get("part") == "label"], [0, 2])

    def test_storyboard_only_repairs_a_shot_with_repeated_narration_or_invented_value(self):
        a = "变量可以给一组经常变化的数据保存相同的名字"
        b = "对比上月百分之六十二和本月百分之七十八的转化率"
        state = {"brief": "变量和数据对比", "drafts": {"audio": {"script_text": f"{a}。{b}。"},
            "timing": {"duration": 6, "cuts": [3], "cues": [
            {"start": 0, "end": 3, "text": a}, {"start": 3, "end": 6, "text": b},
        ]}}}
        requests = []

        def generate(_instruction, data, validate):
            self.assertEqual(data["narration"], f"{a}。{b}。")
            requests.append([row["shot"] for row in data["windows"]])
            shots = ([{"title": "变量", "screen": "数据命名", "keywords": ["变量"]},
                      {"title": "转化率", "screen": b, "keywords": ["94%"]}]
                     if len(requests) == 1 else [{"title": "转化率", "screen": "前后对比", "keywords": ["转化率"]}])
            return "fixture", validate({"shots": shots})

        with patch("providers.capabilities", return_value={}), patch("providers.structured", side_effect=generate):
            board = p.storyboard(state, {})
        self.assertEqual(requests, [[1, 2], [2]])
        self.assertEqual([row["screen"] for row in board["shots"]], ["数据命名", "前后对比"])
        self.assertEqual(board["shots"][1]["keywords"], ["转化率"])

    def test_visual_rows_survive_a_bad_shot_in_the_same_model_response(self):
        state = {"brief": "仓库复核", "drafts": {"timing": {"duration": 9, "cuts": [3, 6], "cues": [
            {"start": 0, "end": 3, "text": "入库时先核对清单，再检查货品和数量"},
            {"start": 3, "end": 6, "text": "发现异常时记录货号并提交复核"},
            {"start": 6, "end": 9, "text": "完成复核后更新库存记录"},
        ]}}}
        requests = []

        def generate(_instruction, data, validate):
            requests.append([row["shot"] for row in data["windows"]])
            if len(requests) == 1:
                shots = [{"title": "入库检查", "screen": "入库前核对", "points": ["清单", "货品", "数量", "货号"]},
                         None, {"title": "复核完成", "screen": "更新库存"}]
            else:
                shots = [{"title": "异常复核", "screen": "记录问题货品"}]
            try:
                return "fixture", validate({"shots": shots})
            except (TypeError, ValueError) as exc:
                raise p.providers.StructuredError("模型批次格式无效") from exc

        with patch("providers.capabilities", return_value={}), patch("providers.structured", side_effect=generate):
            board = p.storyboard(state, {})
        self.assertEqual(requests, [[1, 2, 3], [2]])
        self.assertEqual([shot["screen"] for shot in board["shots"]], ["入库前核对", "记录问题货品", "更新库存"])
        self.assertFalse(any(shot.get("review_note") for shot in board["shots"]))

    def test_storyboard_retries_ungrounded_relationships_and_uses_a_list_if_they_cannot_be_repaired(self):
        state = {"brief": "FAQ 用法", "drafts": {"timing": {"duration": 6, "cuts": [3], "cues": [
            {"start": 0, "end": 3, "text": "FAQ 是常见问题库"},
            {"start": 3, "end": 6, "text": "客服可以查阅问题库并查看已审核答案"},
        ]}}}
        bad = {"title": "知识库", "layout": "hierarchy", "points": ["查问题库", "查看已审核答案"],
               "relations": [{"kind": "condition", "from_shot": 1, "from": "FAQ 是常见问题库",
                              "to": "未命中就转人工", "point": 1, "trigger": "未命中", "condition": "未命中"}]}
        requests = []

        def generate(_instruction, data, validate):
            requests.append([row["shot"] for row in data["windows"]])
            if "repair" in data:
                self.assertIn("句间关系", data["repair"][0]["issue"])
                return "fixture", validate({"shots": [bad]})
            return "fixture", validate({"shots": [{"title": "FAQ"}, bad]})

        with patch("providers.capabilities", return_value={}), patch("providers.structured", side_effect=generate):
            board = p.storyboard(state, {})
        self.assertEqual(requests, [[1, 2], [2]])
        row = board["shots"][1]
        self.assertEqual(row["layout"], "list")
        self.assertEqual(row["relations"], [])
        self.assertIn("核对", row["review_note"])
        scene = p.make_scene(row, None, None, "16:9")
        self.assertFalse(any(layer["name"] == "主干连线" for layer in scene["layers"]))

    def test_local_storyboard_and_empty_screen_never_fall_back_to_a_narration_layer(self):
        spoken = "变量可以给一组经常变化的数据保存相同的名字"
        cue = {"start": 0, "end": 3, "text": spoken}
        state = {"brief": "变量教学", "drafts": {"timing": {"duration": 3, "cuts": [], "cues": [cue]}}}
        with patch("providers.capabilities", return_value={}), patch("providers.structured", return_value=("local", None)):
            row, = p.storyboard(state, {})["shots"]
        self.assertEqual(row["cues"], [cue])
        self.assertEqual(row["screen"], "")
        self.assertTrue(row["review_note"])
        scene = p.make_scene(row, None, None, "16:9")
        self.assertNotIn(spoken, [layer.get("text") for layer in scene["layers"]])

    def test_beats_use_word_data_and_estimate_distinct_starts_in_long_cues(self):
        cue = {"start":1,"end":5,"text":"先提出建议，然后确认交付",
               "words":[{"start":1.45,"text":"提出建议"},{"start":4.06,"text":"确认交付"}]}
        row = {"start":0,"end":6,"anchor":1,"title":"流程","layout":"flow",
               "points":["提出方案","验收结果"],"point_triggers":["提出建议","确认交付"],"cues":[cue]}
        shot = p.make_scene(row,None,None,"16:9")
        labels = [item for item in shot["layers"] if item["name"].startswith("要点")]
        self.assertEqual([item["start"] for item in labels],[1.45,4.06])
        self.assertEqual([item["beat"]["basis"] for item in labels],["word","word"])
        self.assertTrue(all(item["motion_duration"]<=.32 for item in labels))
        sentence = {key:value for key,value in cue.items() if key!="words"}
        time,basis = motion_sync.find_anchor([sentence],"确认交付",0,6)
        self.assertGreater(time,3)
        self.assertLess(time,5)
        self.assertEqual(basis,"estimated")

    def test_repeated_spoken_cues_keep_their_order_and_supporting_motion(self):
        cue = {"start": .2, "end": 4.2, "text": "先验收设备，再验收文档",
               "words": [{"text": text, "start": time} for text, time in [
                   ("先", .2), ("验收", .65), ("设备", 1.05), ("再", 2.1), ("验收", 2.5), ("文档", 3.2)]]}
        row = {"start":0,"end":5,"anchor":.2,"title":"验收方式","layout":"flow",
               "points":["设备交付","资料核对"],"point_triggers":["验收","验收"],"cues":[cue]}
        shot = p.make_scene(row,None,None,"16:9")
        project = m.normalize_project({"scenes": [shot]}, {})
        layers = {item["name"]: item for item in project["scenes"][0]["layers"]}
        first, second = layers["要点 1"], layers["要点 2"]
        self.assertEqual([(item["start"], item["beat"]["basis"]) for item in (first, second)],
                         [(.65, "word"), (2.5, "word")])
        link, accent = layers["步骤连接 1"], layers["强调色 2"]
        self.assertLess(link["start"], second["start"])
        self.assertGreater(accent["start"], second["start"])
        self.assertEqual({item["beat"]["id"] for item in (second, link, accent)}, {second["beat"]["id"]})
        self.assertEqual([second["beat"]["part"], link["beat"]["part"], accent["beat"]["part"]],
                         ["label", "connector", "accent"])
        self.assertEqual(layers["卡片 2"]["motion_ease"], "smooth")
        matched = motion_sync.reanchor(project["scenes"][0], [cue], 0)
        self.assertEqual([matched[(item["group"], item["beat"]["id"])] for item in (first,second)],
                         [(.65,"word"), (2.5,"word")])

    def test_image_references_run_concurrently_in_original_order(self):
        index = {key: {"kind": "图片", "title": key, "path": Path(key)} for key in ("a", "b", "c")}
        barrier = threading.Barrier(3, timeout=3)

        def inspect(item, brief):
            barrier.wait()
            return item["path"].name + brief

        with patch("production.image_source", side_effect=inspect):
            sources = p.narration_sources({"refs": ["c", "a", "b"], "brief": "说明"}, index)
        self.assertEqual([(item["title"], item["text"]) for item in sources],
                         [("c", "c说明"), ("a", "a说明"), ("b", "b说明")])

    def test_automatic_tts_reuses_only_the_same_script_and_voice(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(m, "DATA", Path(tmp)):
            state, _ = p.create_video(p.DEFAULT, "配音复用", "16:9")
            state, _ = p.transition(state, {"action": "approve", "text": "确认口播"}, {}, {})
            path = Path(tmp) / "narration.mp3"
            path.write_bytes(b"archived asset")
            audio = {"asset": "voice", "script_text": "确认口播", "tts_profile": "same"}
            state["prior_approvals"] = [{"audio": {"value": audio}}]
            index = {"voice": {"id": "voice", "kind": "音频", "path": path}}
            with patch("providers.tts_profile", return_value="same"), patch("providers.tts") as tts:
                restored, _ = p.transition(state, {"action": "synthesize", "reuse": True}, index, {})
            self.assertEqual(restored["drafts"]["audio"], audio)
            tts.assert_not_called()
            restored.pop("prior_approvals")
            m.save_json(p.meta_path(restored["id"]), restored)
            with (
                patch.object(m, "asset_index", return_value=index),
                patch("providers.tts_profile", return_value="same"),
                patch("providers.tts") as tts,
            ):
                repeated = server.production_step({"id": restored["id"], "version": restored["version"],
                                                   "action": "synthesize", "reuse": True}, p.DEFAULT)["state"]
            self.assertEqual(repeated["drafts"]["audio"], audio)
            tts.assert_not_called()
            with patch("providers.tts_profile", return_value="new-voice"), patch("providers.tts") as tts, patch.object(
                    m, "register_asset", return_value={"id": "replacement"}):
                updated, _ = p.transition(repeated, {"action": "synthesize", "reuse": True}, index, {})
            self.assertEqual(updated["drafts"]["audio"]["asset"], "replacement")
            tts.assert_called_once()
            with patch("providers.tts_profile", return_value="same"), patch("providers.tts") as tts, patch.object(
                    m, "register_asset", return_value={"id": "fresh"}):
                fresh, _ = p.transition(repeated, {"action": "synthesize"}, index, {})
            self.assertEqual(fresh["drafts"]["audio"]["asset"], "fresh")
            tts.assert_called_once()

    def test_script_and_existing_audio_generate_reviewable_subtitles_without_asr(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(m, "DATA", Path(tmp)), patch(
                "providers.capabilities", return_value={"asr": False}), patch.object(
                    captions, "audio_pauses", return_value=[(0, 120), (920, 1320), (2140, 2500)]
                ) as detect, patch("providers.transcribe") as transcribe:
            state, project = p.create_video(p.DEFAULT, "字幕", "16:9")
            state, project = p.transition(state, {"action": "approve", "text": "学会变量。理解函数。"}, {}, {})
            # The voice was attached before script snapshots existed.
            state["stage"] = "timing"
            state["drafts"]["audio"] = {"asset": "voice"}
            audio = {"kind": "音频", "seconds": 2.5, "path": Path(tmp) / "voice.mp3"}
            updated, _ = p.transition(state, {"action": "draft"}, {"voice": audio}, {})
            draft = updated["drafts"]["timing"]
            self.assertEqual(updated["stage"], "timing")
            self.assertNotIn("timing", updated["approvals"])
            self.assertEqual(draft["source"], "script")
            self.assertEqual(draft["warnings"], [])
            self.assertEqual(draft["cues"], [
                {"start": .12, "end": .96, "text": "学会变量"},
                {"start": 1.28, "end": 2.14, "text": "理解函数"},
            ])
            detect.assert_called_once_with(audio["path"], 2.5)
            transcribe.assert_not_called()
            output = Path(tmp) / "字幕草稿.srt"
            output.write_text(captions.srt_text(draft["cues"]), encoding="utf-8")
            self.assertEqual(m.read_srt(output), draft["cues"])

    def test_caption_splitting_keeps_words_and_srt_preserves_timing(self):
        script = "先认识 Python，再用变量 my_variable_name 保存一个示例值并打印结果。"
        cues = captions.align_script(script, 6, [])
        self.assertTrue(any("my_variable_name" in cue["text"] for cue in cues))
        self.assertEqual("".join(cue["text"] for cue in cues).replace(" ", ""), "先认识Python再用变量my_variable_name保存一个示例值并打印结果")
        self.assertTrue(all(a["end"] <= b["start"] for a, b in zip(cues, cues[1:])))
        self.assertEqual(cues[-1]["end"], 6)

    def test_default_captions_split_into_single_lines_and_keep_question_and_exclamation_marks(self):
        script = "帮助大家了解 Python 3.11 的概念、常用表达和学习方法。\n准备好了吗?现在开始!记得保存……"
        self.assertEqual(captions.split_script(script), [
            "帮助大家了解 Python 3.11 的概念", "常用表达和学习方法",
            "准备好了吗？", "现在开始！", "记得保存",
        ])
        self.assertEqual(captions.split_script("进度从 62% 提升到 78%。"), ["进度从 62% 提升到 78%"])

    def test_caption_segmentation_keeps_complete_phrases_and_uses_recognized_word_times(self):
        prose = ("和大家快速聊聊 Python 这门编程语言。"
                 "希望这份简短的介绍能帮大家顺利迈出第一步。"
                 "接下来，请大家配置好本地的运行环境。")
        self.assertEqual(captions.split_script(prose), [
            "和大家快速聊聊 Python 这门编程语言", "希望这份简短的介绍能帮大家顺利迈出第一步",
            "接下来，请大家配置好本地的运行环境",
        ])
        recognized = [
            {"start": .2, "end": 1, "text": "这门编程语", "words": [{"start": .4, "text": "这门编程语"}]},
            {"start": 1.069, "end": 1.3, "text": "言", "words": [{"start": 1.069, "text": "言"}]},
            {"start": 1.6, "end": 1.9, "text": "接下来", "words": [{"start": 1.6, "text": "接下来"}]},
            {"start": 2, "end": 4, "text": "请准备好。现在开始！", "words": [
                {"start": 2, "text": "请准备好"}, {"start": 3.7, "text": "现在开始"}]},
        ]
        with patch("captions.audio_pauses") as pauses:
            rows = captions.compact_recognition(recognized, {"seconds": 4})
        pauses.assert_not_called()
        self.assertEqual([(r["start"], r["end"], r["text"]) for r in rows], [
            (.2, 1.3, "这门编程语言"), (1.6, 3.7, "接下来请准备好"), (3.7, 4, "现在开始！"),
        ])
        self.assertEqual(rows[0]["words"], [*recognized[0]["words"], *recognized[1]["words"]])

    def test_legacy_storyboard_rejects_a_full_subtitle_as_screen_copy_on_approval_and_in_assembly(self):
        cue = {"start": 0, "end": 3, "text": "欢迎大家一起来学习变量的用法"}
        source = {"start": 0, "end": 3, "anchor": 0, "spoken": cue["text"] + " 今天正式开始", "cues": [cue]}
        raw = {"title": "变量", "screen": cue["text"], "points": [cue["text"]]}
        old, = p.storyboard_rows([raw], [source], generated=True)
        self.assertEqual(old["screen"], cue["text"])
        normalized, = p.storyboard_rows([old], [source])
        self.assertEqual(normalized["screen"], "")
        self.assertEqual(normalized["points"], [])

        state = {"drafts": {"roles": {"cast": {}}, "storyboard": {"shots": [old]},
                            "audio": {"asset": "voice"}, "timing": {"cues": [cue]}}}
        preview = p.assemble(state, m.default_project({}), {}, {"voice": {"kind": "音频", "seconds": 3}})
        first, = preview["scenes"]
        self.assertNotIn(cue["text"], [layer.get("text") for layer in first["layers"]])
        self.assertEqual(preview["captions"], [cue])

    def test_generated_asr_captions_and_imported_subtitles_use_their_respective_formatting(self):
        state = {"drafts": {"audio": {"asset": "voice"}}, "approvals": {}}
        index = {"voice": {"seconds": 3, "path": Path("voice.mp3")}}
        recognized = [{"start": .1, "end": 2.5, "text": "做完了吗？马上完成！"},
                      {"start": 2.6, "end": 3, "text": "提交。"}]
        with patch("providers.capabilities", return_value={"asr": True}), patch(
                "providers.transcribe", return_value=recognized), patch("captions.audio_pauses", return_value=[]):
            generated = p.draft_timing({}, state, index)["cues"]
        self.assertEqual([cue["text"] for cue in generated], ["做完了吗？", "马上完成！", "提交"])
        self.assertEqual((generated[0]["start"], generated[1]["end"]), (.1, 2.5))
        supplied = [{"start": .1, "end": 2, "text": "原有两行。\n作者保留的标点。"}]
        self.assertEqual(p.draft_timing({"cues": supplied}, state, index)["cues"], supplied)

    def test_template_leaves_space_for_the_image_without_changing_the_template(self):
        template = m.default_project({})["scenes"][1]
        title = template["layers"][0]["text"]
        shot = p.make_scene({"start": 0, "end": 4, "anchor": 0, "title": "学习内容概览",
                             "screen": "基本概念 · 常用表达 · 学习方法"},
                            template, {"asset": "image", "name": "人物"}, "16:9")
        image = shot["layers"][-1]
        self.assertEqual(image["asset"], "image")
        self.assertTrue(all(item["x"] + item["w"] <= image["x"] or item["x"] >= image["x"] + image["w"]
                            or item["y"] + item["h"] <= image["y"] or item["y"] >= image["y"] + image["h"]
                            for item in shot["layers"][:-1]))
        self.assertEqual(shot["layers"][0]["x"], template["layers"][0]["x"])
        self.assertNotIn("想法    →    分镜    →    制作", [item["text"] for item in shot["layers"] if item["type"]=="text"])
        self.assertEqual(template["layers"][0]["text"], title)

    def test_template_builds_distinct_editable_shots_and_matches_point_timings(self):
        template = m.normalize_project({"scenes": [{"bg": "#2E2E2E", "caption_style": {"top": 922},
            "layers": [
                {"type":"text","template_field":"header","name":"页眉","text":"系列页眉","x":90,"y":44,"h":62},
                {"type":"text","template_field":"subtitle","name":"章节小标签","text":"课程 · 第一字",
                 "x":136,"y":210,"h":66,"color":"#EA661B"},
                {"type":"text","template_field":"title","name":"主标题","text":"上一集标题",
                 "x":136,"y":300,"w":1080,"h":145,"size":86,"color":"#FFFFFF"},
                {"type":"shape","name":"标题绿线","x":136,"y":460,"h":3,"color":"#2FA37E"},
                {"type":"text","name":"旧视频统计","text":"旧视频示例数字","x":280,"y":610,"color":"#F1A347"},
            ]}]}, {})["scenes"][0]
        row = {"start":10,"end":16,"anchor":10.4,"title":"交付检查",
               "screen":"从目标到验收","points":["明确目标","选定步骤","验收交付"],
               "cues":[{"start":10.4,"text":"先明确目标"},{"start":12,"text":"再选定步骤"},{"start":14,"text":"最后验收交付"}]}
        variants = {}
        for layout in ("flow", "compare", "hierarchy", "list", "focus"):
            shot = p.make_scene({**row,"layout":layout},template,None,"16:9")
            self.assertEqual(shot["bg"],"#2E2E2E")
            self.assertEqual(shot["caption_style"],{"top":922})
            self.assertIn("系列页眉",[item.get("text") for item in shot["layers"]])
            self.assertNotIn("旧视频示例数字",[item.get("text") for item in shot["layers"]])
            contents = [item for item in shot["layers"] if item.get("theme_role")]
            self.assertTrue(contents)
            self.assertTrue(all(item["y"] + item["h"] < 922 for item in contents))
            variants[layout] = contents
        flow = variants["flow"]
        self.assertEqual([item["text"] for item in flow if item["name"].startswith("要点")],row["points"])
        self.assertEqual([item["start"] for item in flow if item["name"].startswith("要点")],[.4,2,4])
        self.assertEqual([item["shape"] for item in flow if item["name"].startswith("步骤连接")],["arrow","arrow"])
        self.assertEqual([item["motion"] for item in flow if item["name"].startswith("步骤连接")], ["reveal", "reveal"])
        self.assertEqual({item["color"] for item in flow if item["theme_role"]=="accent"},{"#ea661b"})
        self.assertFalse(any(item["name"].startswith("步骤连接") for item in variants["compare"]))
        self.assertEqual([item["motion_direction"] for item in variants["compare"] if item["name"].startswith("卡片")],
                         ["right", "left", "right"])
        branches = [item for item in variants["hierarchy"] if item["name"].startswith("分支连线")]
        self.assertEqual([(round(item["start"] - item["beat"]["offset"], 3), item["motion"]) for item in branches],
                         [(.4, "reveal"), (2, "reveal"), (4, "reveal")])
        self.assertEqual(len({item["y"] for item in variants["list"] if item["name"].startswith("要点")}),3)
        self.assertEqual(next(item["text"] for item in variants["focus"] if item["name"]=="屏显说明"),row["screen"])
        self.assertEqual(template["layers"][2]["text"],"上一集标题")

    def test_numeric_comparison_only_draws_values_supported_by_narration(self):
        row = {"start":0,"end":5,"anchor":.2,"title":"工期对比","layout":"compare",
               "points":["旧流程 12天","新流程 4天"],"spoken":"旧流程需要12天，新流程只要4天"}
        original = p.make_scene(row,None,None,"16:9")
        bars = [item for item in original["layers"] if item["name"].startswith("数值长度")]
        self.assertEqual(len(bars),2)
        self.assertAlmostEqual(bars[0]["w"],3*bars[1]["w"])
        for different in ("新流程 7天", "新流程 4小时"):
            other = p.make_scene({**row,"points":["旧流程 12天",different]},None,None,"16:9")
            self.assertFalse(any(item["name"].startswith("数值长度") for item in other["layers"]))

    def test_special_layouts_have_distinct_editable_shapes_for_both_ratios(self):
        examples=[
            ("需求变更导致交付推迟","cause",("diamond","hexagon","arrow")),
            ("收集反馈，再调整方案，进入下一次循环","cycle",("ring","arc","pill")),
            ("第一周立项，第二周验收","timeline",("ellipse","line")),
        ]
        for spoken,layout,expected in examples:
            self.assertEqual(p.motion_layout.classify_layout(spoken),layout)
            for ratio in ("16:9","9:16"):
                shot=p.make_scene({"start":0,"end":5,"anchor":.2,"title":"工作安排","layout":layout,
                                   "points":["落实目标","修订方案","复核结果"],"spoken":spoken},None,None,ratio)
                project=m.normalize_project({"ratio":ratio,"scenes":[shot]}, {})
                layers=project["scenes"][0]["layers"]
                self.assertEqual({item["shape"] for item in layers if item.get("shape")},set(expected))
                self.assertTrue(all(item["y"]+item["h"]<=901 for item in layers))

    def test_applying_template_keeps_the_existing_motion_and_recolors_generated_layers(self):
        row = {"start":0,"end":4,"anchor":.36,"title":"原镜头","screen":"新内容","layout":"focus"}
        shot = p.make_scene(row,None,None,"16:9")
        project = m.normalize_project({"scenes":[shot],"captions":[{"start":.5,"end":3,"text":"新内容"}]}, {})
        target = project["scenes"][0]
        template = m.normalize_project({"scenes":[{"bg":"#F5F7F5","layers":[
            {"name":"工作坊页眉","type":"text","template_field":"header","text":"工作坊","y":48},
            {"name":"主标题","type":"text","template_field":"title","text":"模板示例","color":"#233C31"},
        ]}]}, {})
        output = edits.apply_operations(project,{},0,4,{"main"},[
            {"target":target["id"],"op":"apply-template","fields":{"template":"workshop"}}],
            refs=("workshop",),templates={"workshop":{"project":template}})["project"]
        self.assertEqual(output["captions"],project["captions"])
        updated = output["scenes"][0]
        self.assertEqual((updated["id"],updated["duration"],updated["bg"]),(target["id"],4,"#F5F7F5"))
        self.assertEqual(updated["layers"][0]["text"],"工作坊")
        content = {item["id"]:item for item in updated["layers"] if item.get("theme_role")}
        self.assertEqual({key for key in content}, {item["id"] for item in target["layers"]})
        for item in target["layers"]:
            self.assertEqual((content[item["id"]]["start"],content[item["id"]]["motion"],content[item["id"]]["text"]),
                             (item["start"],item["motion"],item["text"]))
            self.assertNotEqual(content[item["id"]]["color"],item["color"])

    def test_shared_background_and_watermark_round_trip(self):
        from media_jobs import required_assets

        index = {"backdrop": {"kind": "图片"}, "logo": {"kind": "图片"}}
        project = m.normalize_project({
            "background": {"color": "#11261f", "asset": "backdrop", "fit": "contain"},
            "scenes": [{"name": "考核标准", "layers": [
                {"type": "image", "asset": "logo", "watermark": True},
                {"type": "text", "watermark": True, "text_source": "shot_title"},
            ]}],
        }, index)
        self.assertEqual(project, m.normalize_project(project, index))
        self.assertEqual(project["scenes"][0]["layers"][1]["text_source"], "shot_title")
        self.assertEqual(required_assets(project), ["backdrop", "logo"])

    def test_confirmed_storyboard_prepares_library_and_video_assets(self):
        pixel = b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVQIHWP4z8DwHwAFgAI/ScLttAAAAABJRU5ErkJggg==")
        with tempfile.TemporaryDirectory() as tmp, patch.object(m, "DATA", Path(tmp)), patch.object(
                m, "LIBRARY", Path(tmp) / "unused-library"):
            folder = p.add_folder("案例")["id"]
            existing = m.register_asset("路线地图.png", pixel + b"existing")
            p.add_assets(folder, [existing["id"]])
            state, _ = p.create_video(folder, "配图", "16:9")
            rows = [{"start": i, "end": i+1, "anchor": i, "spoken": f"旁白 {i+1}", "title": "标题",
                     "screen": "", "visual": "", "trigger": "", "role": role, "layout": "focus", "points": []}
                    for i, role in enumerate(("", "物流主管", "物流主管", "", ""))]
            state.update(stage="storyboard", drafts={"storyboard": {"shots": rows}, "audio": {"asset": "voice"},
                                                      "timing": {"cues": []}}, guided_course={})
            p.choose_course_template(state, "", {}, "16:9")
            m.save_json(p.meta_path(state["id"]), state)
            index = p.scoped_index(folder, m.asset_index())
            index["voice"] = {"id": "voice", "kind": "音频", "seconds": 5}

            def planner(instruction, context, validate):
                self.assertEqual(context["shots"][0]["visual"], "使用路线地图")
                return "mock", validate({"images": [{"shot": 1, "asset": existing["id"], "name": "路线地图"},
                    {"shot": 2, "name": "物流主管", "prompt": "可复用的物流主管", "reusable": True},
                    {"shot": 4, "name": "本次路线异常", "prompt": "本次路线异常", "reusable": False}]})

            def image(need):
                return ".png", pixel + need["name"].encode()

            def step(action, version, **data):
                return server.production_step({"id": state["id"], "version": version, "action": action, **data},
                                              folder, index)

            with patch("providers.structured", side_effect=planner), patch("providers.capabilities", return_value={"image": True}), patch(
                    "visual_assets.render_image", side_effect=image) as generate:
                edited = [{**rows[0], "visual": "使用路线地图"}, *rows[1:]]
                prepared = step("approve", 0, shots=edited)
                plan = prepared["state"]["drafts"]["roles"]["media"]
                reused, role, repeat, one_off, mg = plan["placements"]
                self.assertEqual(reused["asset"], existing["id"])
                self.assertEqual(role, repeat)
                self.assertEqual(role["status"], "video")
                self.assertEqual(one_off["status"], "video")
                self.assertIsNone(mg)
                self.assertEqual(prepared["assets"], [])
                step("prepare", 1)
                self.assertEqual(generate.call_count, 2)
                finished = step("approve", 2)

            loaded = p.scoped_index(folder, m.asset_index())
            self.assertFalse(m.in_library(loaded[role["asset"]]))
            self.assertIn("物流主管", loaded[role["asset"]]["tags"])
            self.assertFalse(loaded[one_off["asset"]]["reusable"])
            self.assertNotIn(one_off["asset"], p.scoped_index(p.DEFAULT, m.asset_index()))
            self.assertEqual([[layer["asset"] for layer in shot["layers"] if layer["type"] == "image"]
                              for shot in finished["project"]["scenes"]],
                             [[existing["id"]], [role["asset"]], [role["asset"]], [one_off["asset"]], []])

    def test_material_planning_uses_only_referenced_brand_art(self):
        index = {"approved-logo": {"kind": "图片", "title": "课程-logo.png", "library_approved": True}}
        state = {"refs": [], "drafts": {"storyboard": {"shots": [{"title": "文字接龙"}, {"title": "推荐书名"}]}}}

        def plan(instruction, context, validate):
            return "mock", validate({"images": [
                {"shot": 1, "asset": "approved-logo", "name": "课程 Logo"},
                {"shot": 2, "name": "taoke-logo", "prompt": "画一张黄色标志"},
            ]})

        with patch("providers.structured", side_effect=plan), patch("providers.capabilities", return_value={"image": True}), patch(
                "visual_assets.render_image") as render:
            media, _ = visual_assets.prepare(state, index, lambda *_: None)
            self.assertEqual(media["placements"], [None, None])
            state["refs"] = ["approved-logo"]
            media, _ = visual_assets.prepare(state, index, lambda *_: None)
            self.assertEqual(media["placements"][0]["asset"], "approved-logo")
            self.assertIsNone(media["placements"][1])
            render.assert_not_called()

    def test_paper_template_holds_a_store_event_across_narration_cuts_and_animates_each_action(self):
        cue_text = ("我走进奶茶店。", "我说来一杯奶茶。", "店员递给我奶茶。", "具体描述需求能让回答更准确。")
        cues = [{"start": i*3+.35, "end": i*3+2.5, "text": text} for i, text in enumerate(cue_text)]
        timing = {"duration": 12, "cuts": [3, 6, 9], "cues": cues}
        state = {"id": "test-paper-actor", "folder": p.DEFAULT, "template": "desk-metaphor", "refs": [], "brief": "奶茶店点单",
                 "drafts": {"timing": timing, "audio": {"asset": "voice"}, "roles": {"cast": {}}}}
        authored = [{"title": title, "visual": visual} for title, visual in (
            ("走到柜台", "人物进店"), ("点单", "抬手并出现小票"), ("接过饮品", "店员递杯"), ("把需求讲清楚", "用纸卡呈现重点"))]

        def plan(_instructions, data, validate, **_):
            if "windows" in data:
                return "fixture", validate({"shots": authored})
            return "fixture", validate({"shots": [{"shot": 1, "tempo": "snappy", "beats": [
                {"action": "greet", "effect": "spark", "quote": "来一杯奶茶"},
                {"action": "react", "effect": "highlight", "quote": "递给我奶茶"}]}]})

        template = p.builtin_template(p.DEFAULT, {}, "desk-metaphor")
        index = {"voice": {"kind": "音频", "seconds": 12}}
        with (patch("providers.structured", side_effect=plan), patch("providers.capabilities", return_value={}),
              patch("session_memory.design_context", return_value=[])):
            state["drafts"]["storyboard"] = p.storyboard(state, index)
        shop, concept = state["drafts"]["storyboard"]["shots"]
        self.assertEqual([event["action"] for event in shop["interaction"]["actions"]], ["enter", "order", "receive"])
        self.assertNotIn("character", shop)
        self.assertEqual([a["character"] for a in shop["narrative_cast"]], ["", ""])
        self.assertEqual((shop["start"], shop["end"], concept["start"]), (0, 9, 9))
        timeline = p.assemble(state, {"ratio": "16:9"}, {template["id"]: template}, index)
        storefront, explanation = timeline["scenes"]
        self.assertEqual(timeline["captions"], cues)
        self.assertEqual([shot["duration"] for shot in timeline["scenes"]], [9, 3])
        self.assertEqual(storefront["bg"], explanation["bg"])
        layers = {item["name"]: item for item in storefront["layers"]}
        self.assertFalse(any(item["type"] == "image" for item in layers.values()))
        self.assertNotIn("标志圆头", layers)
        self.assertTrue(any(l["keys"] and l["keys"][0]["x"] < l["keys"][-1]["x"]-50
                            for l in storefront["layers"] if l["name"] == "脸部"))
        self.assertLess(min(key["scale"] for key in layers["左眼"]["keys"]), .3)
        self.assertTrue(3.35 <= layers["点单小票"]["start"] < 5.5)
        self.assertGreaterEqual(layers["杯身"]["keys"][0]["t"], 6.35)
        self.assertGreater(layers["杯身"]["keys"][0]["x"], layers["杯身"]["keys"][-1]["x"])
        self.assertEqual(sum(item["name"] == "动作反馈" for item in storefront["layers"]), 2)
        self.assertTrue({"人物 · 顾客", "人物 · 店员"}.issubset({group["name"] for group in storefront["groups"]}))
        self.assertNotIn("小票确认", layers)
        self.assertFalse(any(item["name"].startswith("桌面") for item in explanation["layers"]))

    def test_narrative_uses_manual_profiles_and_visual_feedback_for_an_unrelated_scene(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(m, "DATA", Path(temp)), patch.object(m, "LIBRARY", Path(temp)/"library"):
            folder = p.add_folder("工位交接")["id"]
            pixel = b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVQIHWP4z8DwHwAFgAI/ScLttAAAAABJRU5ErkJggg==")
            image = m.register_asset("复核员.png", pixel)["id"]
            profile = m.register_asset("SKILL.md", ("---\nname: 档案书精灵\nimage: 复核员.png\nform: open-book\ntempo: calm\n---\n"
                                                       "## 人设\n谨慎，核对信息之后才点头。\n").encode())["id"]
            p.add_asset_entries(folder, [(image, "角色", "复核员.png"), (profile, "角色", "SKILL.md")])
            phrases = ["我把检查清单交给复核员。", "复核员核对清单版本。", "确认无误后他点头。"]
            cues = [{"start": .35+2*i, "end": 1.7+2*i, "text": phrase} for i, phrase in enumerate(phrases)]
            index = p.scoped_index(folder, m.asset_index())
            index["voice"] = {"kind": "音频", "seconds": 6}
            state = {"id": "narrative-test", "folder": folder, "brief": "工位交接和复核", "refs": [],
                     "drafts": {"timing": {"duration": 6, "cuts": [], "cues": cues},
                                "audio": {"asset": "voice"}, "roles": {"cast": {}}}}
            actions = [
                {"actor": "交接人", "target": "复核员", "kind": "handoff", "event": "递交检查清单", "quote": "把检查清单交给复核员",
                 "object": "检查清单", "staging": "清单从左手移向接收者", "focus": "交到手里的清单", "feedback": "接收者伸手", "emphasis": "object"},
                {"actor": "复核员", "kind": "inspect", "event": "检查版本", "quote": "核对清单版本",
                 "staging": "视线落到清单", "focus": "正在阅读的复核员", "feedback": "本镜保留检查过程", "emphasis": "actor"},
                {"actor": "复核员", "target": "交接人", "kind": "acknowledge", "event": "确认无误", "quote": "他点头",
                 "focus": "点头的复核员", "feedback": "确认标记出现", "emphasis": "actor"},
                {"actor": "经理", "kind": "react", "event": "同意发布", "quote": "经理同意发布"},
            ]

            def llm(_prompt, data, validate, **_):
                if "windows" in data:
                    return "fixture", validate({"shots": [{"title": "先复核再确认", "narrative": {"location": "工位", "actions": actions}}]})
                self.assertEqual([event["kind"] for event in data["shots"][0]["narrative"]["actions"]], ["handoff", "inspect", "acknowledge"])
                self.assertEqual(data["shots"][0]["narrative"]["actions"][0]["focus"], "交到手里的清单")
                return "fixture", validate({"shots": [{"shot": 1, "cast": [
                    {"role": "交接人", "character": "taoke-logo",
                     "beats": [{"event": 1, "action": "offer", "face": "smile", "effect": "trace"}]},
                    {"role": "复核员", "character": image, "tempo": "snappy", "beats": [
                        {"event": 2, "action": "inspect", "face": "focused", "effect": "highlight"},
                        {"event": 3, "action": "nod", "face": "affirm", "effect": "check"}]},
                    {"role": "经理", "character": "unknown"}]}]})

            with (patch("providers.structured", side_effect=llm) as planner, patch("providers.capabilities", return_value={}),
                  patch("providers.vision_settings", return_value=[])):
                state["drafts"]["storyboard"] = p.storyboard(state, index)
                project = p.assemble(state, {"ratio": "16:9"}, {}, index)
            self.assertEqual(planner.call_count, 2)
            shot, = state["drafts"]["storyboard"]["shots"]
            sender, reviewer = shot["narrative_cast"]
            self.assertEqual((sender["name"], sender["character"]), ("交接人", ""))
            self.assertEqual((reviewer["name"], reviewer["performance"]["tempo"]), ("档案书精灵", "calm"))
            self.assertEqual([beat["action"] for beat in reviewer["performance"]["beats"]], ["receive", "inspect", "nod"])
            scene, = project["scenes"]
            self.assertEqual(project["captions"], cues)
            prop = next(layer for layer in scene["layers"] if layer["name"] == "交接物件")
            self.assertGreater(prop["keys"][-1]["x"], prop["keys"][0]["x"])
            self.assertTrue(any(layer["shape"] == "check" and layer["start"] > 4.35
                                for layer in scene["layers"] if layer["name"] == "动作反馈"))
            self.assertTrue({"人物 · 交接人", "复核员 · 档案书精灵"}.issubset({group["name"] for group in scene["groups"]}))
            self.assertFalse(any(group.get("motion_component") == "paper-storefront" for group in scene["groups"]))

    def test_project_character_skill_applies_multiple_gestures_and_records_approved_design(self):
        pixel = b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVQIHWP4z8DwHwAFgAI/ScLttAAAAABJRU5ErkJggg==")
        with tempfile.TemporaryDirectory() as temp, patch.object(m, "DATA", Path(temp)), patch.object(m, "LIBRARY", Path(temp)/"library"):
            folder = p.add_folder("归档演示")["id"]
            image = m.register_asset("01.png", pixel)["id"]
            skill = m.register_asset("SKILL.md", "---\nname: 档案书精灵\nimage: 01.png\nform: open-book\ntempo: calm\n---\n## 动作风格\n先指给对方看，再递交清单。".encode())["id"]
            soul = m.register_asset("SOUL.md", "## 人设\n耐心，交接前先确认细节。".encode())["id"]
            p.add_asset_entries(folder, [(image, "归档", "01.png"), (skill, "归档", "SKILL.md"), (soul, "归档", "SOUL.md")])
            index = p.scoped_index(folder, m.asset_index())
            profiles = character_skills.index_profiles(index)
            self.assertEqual(character_skills.matching_profile("档案书精灵", profiles), image)
            self.assertEqual(profiles[image]["tempo"], "calm")
            self.assertIn("耐心", character_skills.skill_index(profiles))
            self.assertNotIn(image, character_skills.index_profiles(p.scoped_index(p.DEFAULT, m.asset_index())))
            cue = {"start": .4, "end": 4.8, "text": "先指出材料缺口。再递交归档清单。"}
            authored = {"title": "归档清单", "visual": "检查材料后交接", "role": "档案书精灵", "character": image}
            row, = p.storyboard_rows([authored], [{"start": 0, "end": 5, "anchor": .4, "spoken": cue["text"], "cues": [cue]}], generated=True)
            character_skills.bind(row, profiles)
            with patch("providers.structured", side_effect=lambda _prompt, _data, check, **_: ("fixture", check({"shots": [
                {"shot": 1, "beats": [{"action": "offer", "effect": "trace", "quote": "递交归档清单"},
                                       {"action": "point", "effect": "highlight", "quote": "指出材料缺口"},
                                       {"action": "nod", "quote": "原文中没有这句"}]}]}))):
                character_skills.plan_motion([row], profiles)
            self.assertEqual([beat["action"] for beat in row["performance"]["beats"]], ["point", "offer"])
            state = {"id": "approved-shot", "folder": folder, "drafts": {"storyboard": {"shots": [row]},
                     "roles": {"cast": {}}, "audio": {"asset": "voice"}, "timing": {"cues": [cue]}}}
            index["voice"] = {"kind": "音频", "seconds": 5}
            with patch("providers.vision_settings", return_value=[]):
                project = p.assemble(state, {"name": "档案归档", "ratio": "16:9"}, {}, index)
            layers = project["scenes"][0]["layers"]
            self.assertFalse(any(layer["type"] == "image" for layer in layers))
            self.assertEqual(sum(layer["name"] == "动作反馈" for layer in layers), 2)
            session_memory.record_design(state, project, {})
            self.assertIn("档案书精灵", session_memory.design_path(folder).read_text(encoding="utf-8"))
            self.assertTrue(session_memory.design_context(folder, "沿用归档清单的动作"))
            self.assertFalse(session_memory.design_context(p.DEFAULT, "沿用归档清单的动作"))

    def test_stages_keep_audio_and_caption_lock_and_preserve_approved_history(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(m, "DATA", Path(tmp)), patch(
                "providers.structured", return_value=("local", None)):
            index = {"voice": {"kind": "音频", "seconds": 2.4}}
            folder = p.add_folder("培训")["id"]
            state, _ = p.create_video(folder, "开场", "16:9")
            with self.assertRaises(ValueError):
                p.transition(state, {"action": "synthesize"}, index, {})
            def run(action, **data):
                nonlocal state
                state, project = p.transition(state, {"action": action, **data}, index, {})
                m.save_json(p.timeline_path(state["id"]), project)
                return project
            run("draft", brief="先判断任务，再确定工具。")
            run("approve", text=state["drafts"]["script"]["text"])
            run("attach", asset="voice")
            run("approve")
            run("draft", cues=[{"start":0.1,"end":2.2,"text":"先判断任务，再确定工具。"}])
            run("approve")
            self.assertEqual(state["stage"], "template")
            run("choose-template", template="")
            self.assertEqual(state["stage"], "storyboard")
            run("draft")
            run("approve")
            project = run("approve", cast={})
            self.assertEqual(state["stage"], "edit")
            self.assertTrue(project["audio"][0]["locked"])
            self.assertTrue(project["captions_locked"])
            self.assertEqual(sum(s["duration"] for s in project["scenes"]), 2.4)
            run("return", step="script")
            self.assertIn("audio", state["prior_approvals"][0])
            self.assertNotIn("audio", state["drafts"])

    def test_scoped_library_is_private_until_shared(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(m, "DATA", Path(tmp)):
            a, b = p.add_folder("A")["id"], p.add_folder("B")["id"]
            index = {"one": {"kind": "文档"}, "two": {"kind": "文档"}}
            p.add_assets(a, ["one"])
            p.add_assets(b, ["two"])
            self.assertEqual(set(p.scoped_index(a,index)), {"one"})
            self.assertEqual(set(p.scoped_index(p.DEFAULT,index)), set())
            p.add_assets(b, ["one"])
            self.assertEqual(set(p.scoped_index(b,index)), {"one","two"})

    def test_crossing_a_cut_does_not_repeat_a_subtitle_in_two_storyboard_shots(self):
        cues = [{"start": 2, "end": 5, "text": "于是拿书名去查证"},
                {"start": 5, "end": 7, "text": "出版社没有这本书"}]
        left, right = p.storyboard_windows({"cuts": [4], "duration": 8, "cues": cues})
        self.assertEqual(left["spoken"], cues[0]["text"])
        self.assertEqual(right["spoken"], cues[1]["text"])
        self.assertEqual(cues[0]["end"], 5)

    def test_paper_template_reserves_verification_motion_for_an_evidence_beat(self):
        cues = [{"start": .2, "end": 2, "text": "AI推荐了一本书"},
                {"start": 2.4, "end": 4.6, "text": "到出版社核实，查无记录"}]
        row = {"title": "核对书名", "screen": "核对书名", "points": ["推荐书名", "查无记录"],
               "point_triggers": ["推荐", "查无记录"], "layout": "compare", "start": 0, "end": 5,
               "anchor": .2, "spoken": " ".join(cue["text"] for cue in cues), "cues": cues}
        row = p.storyboard_visuals.review_copy(row, 0)
        scene = p.make_scene(row, None, None, "16:9", tabletop=True)
        self.assertIn("paper-verification", {item.get("motion_component") for item in scene["groups"]})
        self.assertEqual([layer["text"] for layer in scene["layers"] if layer.get("text") == "核对书名"], ["核对书名"])
        focus = next(layer for layer in scene["layers"] if layer["name"] == "核验焦点")
        result = next(layer for layer in scene["layers"] if layer.get("text") == "查无记录")
        self.assertGreaterEqual(focus["start"], 2.4)
        self.assertLess(focus["start"], result["start"])
        self.assertGreater(focus["keys"][-1]["x"], focus["keys"][0]["x"])
        duplicate = p.storyboard_visuals.review_copy({**row, "points": [row["title"]]}, 0)
        self.assertEqual(duplicate["points"], [])
        introduction = p.make_scene({**row, "layout": "focus", "points": ["表达流畅"],
                                      "spoken": "大模型可以生成语句通顺的回答。", "cues": []},
                                     None, None, "16:9", tabletop=True)
        self.assertFalse(any(layer["name"].startswith(("放大镜", "核验")) for layer in introduction["layers"]))

    def test_video_template_applies_tabletop_motion_to_new_content_by_relation(self):
        fixtures = [
            ("两种入库方式", "并行登记，集中核对。", ["并行登记", "集中核对"],
             [{"kind": "contrast", "from_shot": 1, "from": "并行登记", "to": "集中核对", "point": 2}]),
            ("资料交接", "整理复核清单，进入归档环节。", ["进入归档环节"],
             [{"kind": "input", "from_shot": 2, "from": "复核清单", "to": "进入归档环节", "point": 1}]),
        ]
        windows, authored = [], []
        for i, (title, spoken, points, relations) in enumerate(fixtures):
            cue = {"start": i*5+.7, "end": i*5+4, "text": spoken}
            windows.append({"start": i*5, "end": (i+1)*5, "anchor": cue["start"], "spoken": spoken, "cues": [cue]})
            authored.append({"title": title, "points": points, "relations": relations})
        rows = p.storyboard_rows(authored, windows, generated=True)
        template = p.builtin_template(p.DEFAULT, {}, "desk-metaphor")
        self.assertTrue(p.template_summary(template)["video_template"])
        voice = {"asset": "voice"}
        index = {"voice": {"kind": "音频", "seconds": 10}}
        state = {"template": template["id"], "drafts": {
            "roles": {"cast": {}}, "storyboard": {"shots": rows},
            "timing": {"cues": [row["cues"][0] for row in rows]}, "audio": voice}}
        project = p.assemble(state, {"ratio": "16:9"}, {template["id"]: template}, index)
        compare, handoff = project["scenes"]
        self.assertEqual(compare["bg"], "#f2f1e8")
        self.assertIn("paper-contrast", {group.get("motion_component") for group in compare["groups"]})
        self.assertIn("paper-handoff", {group.get("motion_component") for group in handoff["groups"]})
        self.assertTrue(any(layer["keys"] for layer in handoff["layers"] if layer["name"] == "交接信封"))
        self.assertTrue(all(not layer["locked"] for layer in handoff["layers"]))
        copy = {layer.get("text") for shot in project["scenes"] for layer in shot["layers"]}
        self.assertTrue({"复核清单", "进入归档环节", "集中核对"}.issubset(copy))
        self.assertFalse({"预算 ≤ ¥3,000", "建议包一艘游艇"} & copy)
        state.pop("template")
        free = p.assemble(state, {"ratio": "16:9"}, {}, index)
        self.assertIn("contrast", {group.get("motion_component") for group in free["scenes"][0]["groups"]})
        self.assertIn("transfer", {group.get("motion_component") for group in free["scenes"][1]["groups"]})
        state["template"] = template["id"]
        state["drafts"]["roles"]["media"] = {"placements": [None, {"name": "小陈", "asset": "sticker"}]}
        index["sticker"] = {"kind": "图片", "title": "小陈.png", "directories": ["培训资料/人物资产"]}
        index["room"] = {"kind": "图片", "title": "培训室.png", "tags": ["场景资产"]}
        uses = {entry["id"]: entry["usage"] for entry in visual_assets.catalog({
            key: item for key, item in index.items() if item["kind"] == "图片"})}
        self.assertEqual(uses, {"sticker": "character", "room": "scene"})
        with_character = p.assemble(state, {"ratio": "16:9"}, {template["id"]: template}, index)["scenes"][1]
        actor = next(group for group in with_character["groups"] if group.get("motion_component") == "character-code")
        parts = [layer for layer in with_character["layers"] if layer.get("group") == actor["id"]]
        self.assertEqual(actor["name"], "人物 · 小陈")
        self.assertFalse(any(layer["type"] == "image" for layer in with_character["layers"]))
        self.assertTrue({"脸部", "左袖", "左手", "上衣"}.issubset({layer["name"] for layer in parts}))
        arm = next(layer for layer in parts if layer["name"] == "左袖")
        self.assertGreater(len({key["rotation"] for key in arm["keys"]}), 1)
        text = next(layer for layer in with_character["layers"] if layer["name"] == "交接对象")
        self.assertLess(text["x"] + text["w"], min(layer["x"] for layer in parts))
        self.assertTrue(any(layer["name"] == "交接信封" and layer["keys"] for layer in with_character["layers"]))

    def test_video_template_renders_recognized_mascots_and_preserves_scene_images(self):
        assets = ["book", "book", "robot", "room", "plain-book"]
        titles = {"book": "图01.png", "robot": "图02.png", "room": "培训现场.png", "plain-book": "手册封面.png"}
        index = {asset: {"kind": "图片", "title": title, "path": asset + ".png"} for asset, title in titles.items()}
        index["room"]["tags"] = ["场景资产"]
        index["voice"] = {"kind": "音频", "seconds": 20}
        windows, shots = [], []
        for position in range(len(assets)):
            start = position*4
            cue = {"start": start+.4, "end": start+3.1, "text": "注意：左侧登记，右侧复核。"}
            windows.append({"start": start, "end": start+4, "anchor": cue["start"], "spoken": cue["text"], "cues": [cue]})
            shots.append({"title": "核对入库信息", "points": ["左侧登记", "右侧复核"], "layout": "compare"})
        rows = p.storyboard_rows(shots, windows, generated=True)
        state = {"template": "desk-metaphor", "drafts": {
            "roles": {"cast": {}, "media": {"placements": [{"name": titles[key], "asset": key} for key in assets]}},
            "storyboard": {"shots": rows}, "audio": {"asset": "voice"},
            "timing": {"cues": [row["cues"][0] for row in rows]}}}
        template = p.builtin_template(p.DEFAULT, {}, "desk-metaphor")
        parts = [{"name": name, "shape": shape, "box": box, "joint": joint, "color": "#336e74"}
                 for name, shape, box, joint in [
                     ("机械外壳", "rect", [42, 30, 155, 160], "body"),
                     ("天线", "spark", [115, 10, 12, 26], "static"),
                     ("左显示眼", "diamond", [90, 77, 12, 13], "eye"),
                     ("右显示眼", "diamond", [135, 77, 12, 13], "eye"),
                     ("机械臂", "pill", [30, 107, 24, 66], "arm"),
                 ]]
        designs = {
            "图01.png": {"usage": "character", "form": "open-book", "magnifier": True},
            "图02.png": {"usage": "character", "form": "mascot", "parts": parts},
            "手册封面.png": {"usage": "illustration"},
        }
        with (patch("providers.vision_settings", return_value=[True]),
              patch("providers.visual_jpeg", return_value=b"fixture"),
              patch("providers.analyze_images", side_effect=lambda _images, _prompt, data, **_: (
                  "fixture", designs[data["素材名称"]])) as analyze):
            timeline = p.assemble(state, {"ratio": "16:9"}, {template["id"]: template}, index)
        self.assertCountEqual([call.args[2]["素材名称"] for call in analyze.call_args_list], list(designs))
        for scene, marker in zip(timeline["scenes"], ("左书页", "左书页", "机械外壳")):
            group = next(group for group in scene["groups"] if group.get("motion_component") == "character-code")
            layers = {layer["name"]: layer for layer in scene["layers"] if layer.get("group") == group["id"]}
            self.assertIn(marker, layers)
            self.assertTrue(all(layer["type"] == "shape" and not layer["locked"] for layer in layers.values()))
            arm = layers["放大镜框"] if marker == "左书页" else layers["机械臂"]
            self.assertGreater(len({key["rotation"] for key in arm["keys"]}), 1)
        for scene, asset in zip(timeline["scenes"][3:], ("room", "plain-book")):
            self.assertTrue(any(layer.get("asset") == asset for layer in scene["layers"]))
            self.assertFalse(any(group.get("motion_component") == "character-code" for group in scene["groups"]))

    def test_all_motion_templates_are_editable_and_listed_only_as_templates(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(m, "DATA", Path(tmp)):
            index = p.scoped_index(p.DEFAULT, {})
            self.assertEqual(index, {})
            gallery = {item["id"] for item in server.template_list(index, p.DEFAULT) if item.get("motion")}
            self.assertEqual(gallery, set(motion_templates.BY_ID))
            self.assertEqual(len(gallery - {key for key in gallery if key.startswith("motion-template-art-")}), 22)
            self.assertEqual(len(gallery), 60)
            for ratio in ("16:9", "9:16"):
                original = m.normalize_project({"ratio": ratio, "scenes": [{"duration": 3.2}]}, {})
                for key in gallery:
                    with self.subTest(ratio=ratio, template=key):
                        item = p.read_template(p.DEFAULT, key, index, ratio=ratio)
                        self.assertEqual(item["project"]["ratio"], ratio)
                        text_layers = {layer["id"] for layer in item["project"]["scenes"][0]["layers"] if layer["type"] == "text"}
                        self.assertTrue(set(item["text_fields"]) <= text_layers and item["text_fields"])
                        preset = motion_assets.load(key, index)
                        pending = {"start": .5, "end": 2.95, "tracks": ["mg"]}
                        edited = motion_assets.place(original, preset, pending, index)
                        shot = edited["scenes"][0]
                        self.assertEqual(edited["ratio"], ratio)
                        self.assertEqual(shot["duration"], 3.2)
                        self.assertEqual(len(shot["layers"]), len(preset["scenes"][0]["layers"]))
                        self.assertEqual({layer["type"] for layer in shot["layers"]}, {"text", "shape"})
                        self.assertTrue(all(.5 <= layer["start"] < layer["end"] <= 2.95 and not layer["locked"]
                                            for layer in shot["layers"]))
                        self.assertEqual(motion_assets.load(key, index), preset)

    def test_applying_a_builtin_template_creates_an_independent_editable_video(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(m, "DATA", Path(tmp)):
            folder = p.add_folder("团队培训")["id"]
            template = "motion-template-decision-tree"
            original = p.read_template(folder, template, {})["project"]
            self.assertEqual(motion_assets.load("openmotion-decision-tree", {}), original)
            draft = p.read_template(folder, template, {})["project"]
            draft["name"] = "报销审批教学"
            draft["scenes"][0]["layers"][1]["text"] = "发票是否齐全？"
            response = server.StudioHandler.mutate(None, "/api/new", {"folder": folder, "template": template, "draft": draft})
            state = p.read_state(response["id"])
            self.assertEqual((state["template"], state["stage"], state["folder"]), (template, "edit", folder))
            self.assertEqual(m.read_json(p.timeline_path(response["id"])), response["project"])
            self.assertEqual(response["project"]["name"], "报销审批教学")
            self.assertEqual(response["project"]["scenes"][0]["layers"][1]["text"], "发票是否齐全？")
            self.assertEqual(p.read_template(folder, template, {})["project"], original)
            with self.assertRaisesRegex(ValueError, "内置模板"):
                p.archive_template(folder, template, {}, "")

    def test_uploaded_directory_names_stay_with_the_project(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(m, "DATA", Path(tmp)):
            a, b = p.add_folder("A")["id"], p.add_folder("B")["id"]
            index = {"one": {"kind": "文档"}}
            directory = p.asset_directory("课程资料/参考/大纲.md", "大纲.md")
            p.add_assets(a, ["one"], directory)
            p.add_assets(a, ["one"], directory)
            p.add_assets(a, ["one"], "已归档")
            p.add_assets(b, ["one"])
            self.assertEqual(p.scoped_index(a, index)["one"]["directories"], ["课程资料/参考", "已归档"])
            self.assertNotIn("directories", p.scoped_index(b, index)["one"])
            for path in ("/大纲.md", "../大纲.md", "课程资料//大纲.md", "课程资料\\隐藏/大纲.md", "参考/别名.md"):
                with self.subTest(path=path), self.assertRaisesRegex(ValueError, "文件夹路径无效"):
                    p.asset_directory(path, "大纲.md")

    def test_scope_preserves_original_elements_and_rejects_locked_changes(self):
        project = m.normalize_project({"name":"示例","scenes":[{
            "id":"main","duration":4,"groups":[{"id":"brand","locked":True}],
            "layers":[{"id":"headline","type":"text","name":"标题","text":"开场"},
                      {"id":"logo","type":"text","name":"页眉","text":"品牌","group":"brand"}]}]}, {})
        result = edits.apply_operations(project, {}, 1, 2, {"layer:headline"}, [
            {"target":"headline","fields":{"text":"新标题"}}])["project"]
        a, b = result["scenes"][0]["layers"]
        self.assertEqual(a["text"],"开场")
        self.assertEqual(a["changes"],[{"start":1,"end":2,"fields":{"text":"新标题"}}])
        self.assertEqual(b,project["scenes"][0]["layers"][1])
        with self.assertRaisesRegex(ValueError,"未选中、锁定"):
            edits.apply_operations(project, {}, 1, 2, {"layer:logo"}, [{"target":"logo","fields":{"text":"换标"}}])

    def test_change_audio_preserves_source_offsets_outside_selected_window(self):
        index = {"music":{"kind":"音频","seconds":5}}
        project = m.normalize_project({"scenes":[{"duration":4}],"audio":[
            {"id":"a","asset":"music","start":0,"end":4,"offset":.5,"role":"music"}]},index)
        result = edits.apply_operations(project,index,1,2,{"audio:a"},[
            {"target":"a","fields":{"volume":.25}}])["project"]["audio"]
        self.assertEqual([(clip["start"],clip["end"],clip["offset"],clip["volume"]) for clip in result],
                         [(0,1,.5,1),(1,2,1.5,.25),(2,4,2.5,1)])


if __name__ == "__main__":
    unittest.main()
