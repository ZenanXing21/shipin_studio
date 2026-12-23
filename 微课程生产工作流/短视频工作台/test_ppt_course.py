"""Offline coverage for PPT references, template choices and timed page walkthroughs."""
from copy import deepcopy
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import model as m
import ppt_course
import ppt_design
import pptx_templates
import production as flow
import server
from test_template_library import template_pptx


class PptCourseTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        for name, value in (("model.DATA", root), ("model.LIBRARY", root/"library")):
            override = patch(name, value)
            override.start()
            self.addCleanup(override.stop)
        self.mock("providers.capabilities", return_value={"asr": False})
        self.mock("providers.structured", return_value=("local", None))
        self.mock("providers.voice_options", return_value=[])
        self.mock("captions.audio_pauses", return_value=[])
        self.route = self.mock("conversation.semantic_route", return_value=None)
        self.read = self.mock("pptx_templates.read", wraps=pptx_templates.read)
        self.ppt = m.register_asset("入库培训.pptx", template_pptx())["id"]
        self.voice = "upload-" + "a"*18
        m.save_json(root/"assets"/(self.voice + ".json"), {
            "id": self.voice, "kind": "音频", "title": "音频.mp3", "source": "语音接口",
            "suffix": ".mp3", "seconds": 10})
        (root/"assets"/(self.voice + ".mp3")).touch()
        flow.add_assets(flow.DEFAULT, [self.ppt, self.voice])
        self.state, self.project = flow.create_video(flow.DEFAULT, "PPT 测试", "16:9", conversation=True)

    def mock(self, name, **kwargs):
        mock = patch(name, **kwargs)
        self.addCleanup(mock.stop)
        return mock.start()

    def send(self, text, action="", *, expected_error="", **extra):
        version = self.state["version"]
        response = server.chat_turn({"id": self.state["id"], "request_id": f"ppt-{version}",
                                     "text": text, "version": version, "action": action, **extra},
                                    flow.DEFAULT, None)
        self.state = response["state"]
        reply = self.state["messages"][-1]
        if expected_error:
            self.assertTrue(reply.get("error"))
            self.assertIn(expected_error, reply["text"])
        else:
            self.assertFalse(reply.get("error"), reply["text"])
        return reply

    def step(self, action, **extra):
        result = server.production_step({"id": self.state["id"], "version": self.state["version"],
                                         "action": action, **extra}, flow.DEFAULT)
        self.state, self.project = result["state"], result["project"]

    def test_intent_does_not_turn_ordinary_references_into_designs(self):
        for text in ("总结这份 PPT", "用PPT内容做成深蓝风格的微课", "PPT 只作为参考资料",
                     "只用PPT内容写讲稿", "把PPT做成微课的口播稿", "不要套用 PPT 自己的模板"):
            self.assertFalse(ppt_course.intent(text), text)
        for text in ("用ppt自己的模板。", "按 PPT 原来的版式", "提炼整合后用它自己的模板",
                     "把 PPT 提炼成 5 分钟微课，保持原来的风格"):
            self.assertEqual(ppt_course.intent(text), "style", text)
        for text in ("直接把这个PPT变成微课", "把 PPT 原样做成微课", "PPT逐页转为视频", "逐页做微课，保留原稿版式",
                     "把这份 PPT 直接转成一节 5 分钟以内的微课"):
            self.assertEqual(ppt_course.intent(text), "pages", text)

    def test_rephrased_heading_can_select_layout_but_not_import_the_page_text(self):
        def slide(n, role, title):
            return {"ppt_page": {"number": n, "role": role}, "layers": [
                {"type": "text", "template_field": "title", "text": title}]}
        deck = {"ppt_style": {"opening": 0, "body": 0, "closing": 0},
                "scenes": [slide(13, "table", "销售工作AI适用度五维评估"), slide(17, "content", "开发实操")]}
        schema = SimpleNamespace(number=3, intent="explanation", title="评估",
                                 spoken="评估销售工作AI适用度，要看五个维度。")
        selected, _ = ppt_design.choose(deck, schema, 3, True)
        self.assertEqual(selected["ppt_page"]["number"], 13)
        self.assertEqual(ppt_design.match_score(selected, ppt_design.clean(schema.spoken)), 0)
        self.assertEqual(ppt_design.choose(deck, schema, 3, False)[0]["ppt_page"]["number"], 17)

    def test_dimension_headers_must_be_grounded_in_a_matching_table(self):
        slide = {"duration": 5, "bg": "#ffffff", "layers": [
            {"type": "text", "text": "经营目标评估", "color": "#223344", "template_field": "title",
             "start": 0, "end": 5, "y": 40, "h": 110},
            *(dict(type="text", text=t, ppt_cell=[1, 0, i], start=.2, end=5)
              for i, t in enumerate(["任务", "S1 成本", "S2 质量", "判定"])),
            dict(type="text", text="隐藏的明细", ppt_cell=[1, 1, 0], start=.3, end=5)]}
        view = ppt_design.matrix_overview(slide, "经营目标评估看两个方面", 6)
        self.assertEqual([v["text"] for v in view["layers"]], ["经营目标评估", "S1", "成本", "S2", "质量"])
        self.assertIsNone(ppt_design.matrix_overview(slide, "经营目标评估看三个方面", 6))
        self.assertIsNone(ppt_design.matrix_overview(slide, "其他内容也有两个方面", 6))

    def test_writing_and_voice_choice_keep_the_ppt_without_reading_it_aloud(self):
        body = "这是已经提炼好的新讲稿。"
        self.mock("production.script_draft", return_value={"text": body, "provider": "fixture"})
        self.route.return_value = {"action": "draft-template", "intent": "request"}
        draft = self.send("帮我写个5分钟以内的口播稿。", refs=[self.ppt])
        self.assertEqual(draft["artifact"]["kind"], "script")
        self.mock("providers.voice_options", return_value=[
            {"id": "voice1", "label": "龙安欢"}, {"id": "voice2", "label": "安明远"}])
        tts = self.mock("production.synthesize_narration", return_value={"asset": self.voice, "script_text": body})
        card = self.send("用这份稿配音", "speech")
        self.assertEqual(card["artifact"]["script_text"], body)
        voice = self.send("龙安欢", "voice-pick", source=card["id"], voice="voice1")
        self.assertEqual(tts.call_args.args[0], body)
        sub = self.send("给这段配音生成字幕", "captions", source=voice["id"])
        for message in (draft, card, voice, sub):
            self.assertEqual(message["artifact"]["material_refs"], [self.ppt])
        self.read.assert_not_called()

    def test_explicit_future_template_is_deferred_until_the_board(self):
        body = "已提炼的讲稿。"
        self.mock("production.script_draft", return_value={"text": body, "provider": "fixture"})
        self.mock("production.synthesize_narration", return_value={"asset": self.voice, "script_text": body})
        draft = self.send("先根据PPT写一份口播稿，后面用PPT自己的模板。", refs=[self.ppt])
        sub = self.send("配音并生成字幕", "speech-captions", source=draft["id"])
        self.read.assert_not_called()
        board = self.send("用这些字幕生成分镜", "storyboard", source=sub["id"])
        self.assertEqual(board["artifact"]["ppt_binding"]["origin"], self.ppt)
        self.read.assert_called_once()

    def test_one_caption_can_span_two_pages_without_changing_srt(self):
        self.send("按原页制作微课", refs=[self.ppt])
        deck = self.state["guided_course"]["template_project"]
        deck["scenes"][0]["layers"].insert(0, {"type": "text", "text": "客户\n\n\n商机\n\n拜访记录"})
        self.state["drafts"]["script"] = ppt_course.script(self.state, "")
        parts = ppt_course.page_sections(self.state)
        self.assertEqual(len(parts), 2)
        self.assertIn("客户 商机 拜访记录", parts[0])
        self.state["drafts"]["script"]["text"] = "先检查。\n\n再确认。"
        self.state["drafts"]["audio"] = {"asset": self.voice}
        cue = {"start": 0, "end": 8, "text": "先检查。再确认。",
               "words": [{"start": 0, "text": "先检查"}, {"start": 4.42, "text": "再确认"}]}
        timing = flow.timing_input({"cues": [cue]}, self.state, m.asset_index())
        self.assertEqual(timing["cuts"], [4.42])
        self.state["drafts"]["timing"] = timing
        board = ppt_course.page_board(self.state, flow.storyboard_windows(timing))
        self.assertEqual([row["spoken"] for row in board["shots"]], ["先检查。", "再确认。"])
        self.assertEqual(timing["cues"], [cue])
        self.state["drafts"]["script"]["text"] = "已改写为一段。"
        with self.assertRaisesRegex(ValueError, "空行"):
            ppt_course.page_sections(self.state)

    def captions(self, script="先检查入库单。再复核客户的反馈。"):
        writer = self.mock("production.script_draft", return_value={"text": script, "provider": "fixture"})
        tts = self.mock("production.synthesize_narration", return_value={"asset": self.voice, "script_text": script})
        draft = self.send("帮我写个5分钟以内的口播稿。", "script", refs=[self.ppt])
        voice = self.send("用这份稿配音", "speech", source=draft["id"])
        captions = self.send("给这段配音生成字幕", "captions", source=voice["id"])
        for row in (draft, voice, captions):
            self.assertEqual(row["artifact"]["material_refs"], [self.ppt])
        writer.assert_called_once()
        tts.assert_called_once()
        self.read.assert_not_called()
        return captions

    def long_captions(self):
        path = m.DATA / "assets" / (self.voice + ".json")
        m.save_json(path, {**m.read_json(path), "seconds": 339})
        cues = [{"start": round(i*339/180+.1, 3), "end": round((i+1)*339/180-.1, 3),
                 "text": f"复核第{i+1}份入库单"} for i in range(180)]
        self.mock("captions.from_narration", return_value=cues)
        return self.captions("。".join(cue["text"] for cue in cues))

    def test_generate_with_ppt_after_captions_skips_straight_to_one_board(self):
        sub = self.long_captions()["artifact"]
        self.route.return_value = {"intent": "request", "action": "script", "subject_missing": True}
        with (patch("production.script_draft") as write, patch("production.synthesize_narration") as dub,
              patch("production.draft_timing") as realign, patch("production.storyboard", wraps=flow.storyboard) as plan):
            self.send("用这个ppt的模板生成内容。")
            self.assertEqual(self.state["stage"], "storyboard")
            self.assertEqual(self.state["ppt_binding"]["origin"], self.ppt)
            self.assertEqual(set(self.state["approvals"]), {"script", "audio", "timing"})
            self.assertEqual(self.state["drafts"]["script"]["text"], sub["script_text"])
            self.assertEqual(self.state["drafts"]["audio"]["asset"], self.voice)
            self.assertEqual(self.state["drafts"]["timing"]["cues"], sub["timing"]["cues"])
            shots = self.state["drafts"]["storyboard"]["shots"]
            self.assertEqual(shots[-1]["end"], 339)
            self.assertTrue(all(s.get("ppt_source_page") for s in shots))
            self.send("继续生成微课")
            self.assertEqual(self.state["drafts"]["storyboard"]["shots"], shots)
            plan.assert_called_once()
            write.assert_not_called()
            dub.assert_not_called()
            realign.assert_not_called()
        self.step("approve")
        self.step("approve")
        self.assertEqual(self.state["stage"], "edit")
        self.assertEqual(m.project_duration(self.project), 339)
        self.assertEqual(self.project["audio"][0]["end"], 339)
        self.assertEqual(self.project["captions"], sub["timing"]["cues"])
        self.assertEqual(len(self.project["episode"]["chapters"]), 2)

    def test_earlier_script_button_finds_its_audio_and_latest_edited_captions(self):
        self.captions()
        draft = next(line for line in self.state["messages"] if line.get("artifact", {}).get("kind") == "script")
        changed = self.send("合并第1条和第2条字幕")["artifact"]
        self.send("用这份稿制作视频", "video", source=draft["id"])
        self.assertEqual(self.state["stage"], "template")
        self.assertEqual(self.state["drafts"]["timing"]["cues"], changed["timing"]["cues"])
        self.send("用这个PPT的模板生成内容")
        self.assertEqual(self.state["stage"], "storyboard")
        self.assertTrue(self.state["drafts"]["storyboard"]["shots"])

    def test_late_style_then_continue_uses_prior_results_without_a_source_id(self):
        sub = self.captions()["artifact"]
        self.send("用PPT自己的模板。")
        with patch("production.script_draft", wraps=flow.script_draft) as write:
            self.send("继续做成微课")
            write.assert_not_called()
        self.assertEqual(self.state["stage"], "storyboard")
        self.assertEqual(self.state["drafts"]["timing"]["cues"], sub["timing"]["cues"])
        self.assertEqual(self.state["ppt_binding"]["origin"], self.ppt)

    def test_changed_script_invalidates_older_voice_but_no_new_writing(self):
        self.captions()
        draft = next(line for line in self.state["messages"] if line.get("artifact", {}).get("kind") == "script")
        self.send("重新核对发货单。", "save-script", source=draft["id"])
        self.send("用这个ppt的模板生成内容。")
        self.assertEqual(self.state["stage"], "audio")
        self.assertEqual(self.state["drafts"]["script"]["text"], "重新核对发货单。")
        self.assertNotIn("audio", self.state["drafts"])
        self.assertNotIn("timing", self.state["drafts"])

    def test_new_topic_does_not_reuse_previous_production(self):
        self.captions()
        self.send("做一节关于时间管理的微课")
        self.assertEqual(self.state["stage"], "script")
        self.assertFalse(self.state["approvals"])
        self.assertNotIn(self.ppt, self.state["refs"])

    def test_legacy_voice_picker_recovers_the_long_recording_in_chat(self):
        sub = self.long_captions()["artifact"]
        draft = {"text": sub["script_text"]}
        self.state.update(stage="audio", refs=[self.ppt], drafts={"script": draft},
                          approvals={"script": {"source": "provided", "value": draft}})
        course = flow.ensure_course(self.state)
        course.update(inline_script=draft["text"], issues=["旧版本只支持 5 分钟"])
        m.save_json(flow.meta_path(self.state["id"]), self.state)
        with patch("production.synthesize_narration") as synthesize:
            self.send("用上面的口播稿和字幕，按这个PPT的模板生成视频。")
            synthesize.assert_not_called()
        self.assertEqual(self.state["stage"], "storyboard")
        self.assertEqual(self.state["drafts"]["audio"]["asset"], self.voice)
        self.assertEqual(self.state["drafts"]["timing"]["cues"], sub["timing"]["cues"])
        self.assertEqual(self.state["guided_course"]["issues"], [])

    def test_template_button_recovers_results_on_reopen(self):
        sub = self.captions()
        self.state.update(stage="template", refs=[self.ppt])
        flow.ensure_course(self.state)
        m.save_json(flow.meta_path(self.state["id"]), self.state)
        self.step("choose-template", presentation=self.ppt)
        self.assertEqual(self.state["stage"], "storyboard")
        self.assertEqual(self.state["drafts"]["timing"]["cues"], sub["artifact"]["timing"]["cues"])

    def test_continue_without_style_collects_just_the_style(self):
        sub = self.captions()["artifact"]
        self.send("继续")
        self.assertEqual(self.state["stage"], "template")
        self.assertEqual(set(self.state["approvals"]), {"script", "audio", "timing"})
        self.read.assert_not_called()
        self.send("不用模板")
        self.assertEqual(self.state["stage"], "storyboard")
        self.assertEqual(self.state["template"], "")
        self.assertEqual(self.state["drafts"]["timing"]["cues"], sub["timing"]["cues"])
        self.assertTrue(self.state["drafts"]["storyboard"]["shots"])
        self.read.assert_not_called()

    def test_new_voice_does_not_inherit_other_audio_timestamps(self):
        sub = self.captions()["artifact"]
        other = "upload-" + "b"*18
        m.save_json(m.DATA/"assets"/(other+".json"), {
            **m.read_json(m.DATA/"assets"/(self.voice+".json")), "id": other, "seconds": 13})
        (m.DATA/"assets"/(other+".mp3")).touch()
        flow.add_assets(flow.DEFAULT, [other])
        with patch("production.synthesize_narration", return_value={"asset": other, "script_text": sub["script_text"]}):
            self.send("重新配音", "speech")
        self.send("用这个ppt的模板生成内容。")
        self.assertEqual(self.state["stage"], "timing")
        self.assertEqual(self.state["drafts"]["audio"]["asset"], other)
        self.assertEqual(self.state["drafts"]["timing"]["duration"], 13)
        self.assertNotIn("provided_timing", self.state["guided_course"])
        self.assertNotIn("storyboard", self.state["drafts"])

    def test_retry_board_does_not_restart_course(self):
        sub = self.captions()["artifact"]
        with patch("production.storyboard", side_effect=ValueError("分镜服务暂不可用")):
            self.send("用这个ppt的模板生成内容。", expected_error="分镜服务暂不可用")
        self.assertEqual(self.state["stage"], "storyboard")
        self.assertNotIn("storyboard", self.state["drafts"])
        self.send("继续")
        self.assertTrue(self.state["drafts"]["storyboard"]["shots"])
        self.assertEqual(self.state["drafts"]["timing"]["cues"], sub["timing"]["cues"])
        self.assertEqual(self.state["ppt_binding"]["origin"], self.ppt)

    def test_generate_captions_on_326_second_original_ppt_and_assemble(self):
        path = m.DATA / "assets" / (self.voice + ".json")
        m.save_json(path, {**m.read_json(path), "seconds": 326})
        self.send("按原页制作微课", refs=[self.ppt])
        draft = self.state["drafts"]["script"]
        self.step("approve", text=draft["text"])
        self.step("attach", asset=self.voice)
        self.step("approve")
        self.assertEqual(self.state["stage"], "timing")
        cues = [dict(start=.1, end=142, text=draft["ppt_sections"][0]),
                dict(start=146, end=325.9, text=draft["ppt_sections"][1])]
        with patch("captions.from_narration", return_value=cues):
            self.step("draft")
        self.assertEqual(self.state["drafts"]["timing"]["cuts"], [146])
        self.step("approve")
        self.step("draft")
        board = server.session_memory.public_state(self.state)["drafts"]["storyboard"]
        self.assertEqual(board["provider"], "ppt-pages")
        self.assertFalse(any(shot.get("review_note") for shot in board["shots"]))
        self.step("approve")
        self.step("approve")
        self.assertEqual(m.project_duration(self.project), 326)
        self.assertEqual(self.project["captions"], cues)
        self.assertEqual(self.project["audio"][0]["asset"], self.voice)
        self.assertEqual([s["duration"] for s in self.project["scenes"]], [146, 180])

    def test_long_voice_asr_can_end_after_five_minutes_in_guided_timing(self):
        path = m.DATA / "assets" / (self.voice + ".json")
        m.save_json(path, {**m.read_json(path), "seconds": 326})
        self.send("把 PPT 提炼成微课，保持原来的风格", refs=[self.ppt])
        self.step("approve", text="明确客户需求。最后复核输入。")
        self.step("attach", asset=self.voice)
        self.step("approve")
        self.assertEqual(self.state["stage"], "timing")
        transcript = [{"start": .1, "end": 5.6, "text": "明确客户需求"},
                      {"start": 321, "end": 325.95, "text": "最后复核输入"}]
        with (patch("providers.capabilities", return_value={"asr": True}),
              patch("providers.transcribe", return_value=transcript) as asr):
            self.step("draft")
        self.assertEqual(asr.call_args.kwargs["seconds"], 326)
        timing = self.state["drafts"]["timing"]
        self.assertEqual(timing["source"], "asr")
        self.assertEqual(timing["duration"], 326)
        self.assertGreater(timing["cues"][-1]["end"], 325)
        self.step("approve")
        self.assertEqual(self.state["stage"], "storyboard")

    def test_subtitle_card_free_text_reaches_timeline_without_demo_or_rewriting(self):
        captions = self.captions()
        timing = captions["artifact"]["timing"]
        choice = self.send("用这些字幕生成分镜", "storyboard", source=captions["id"])
        self.assertEqual(choice["artifact"]["presentations"], [self.ppt])
        self.read.assert_not_called()
        self.route.return_value = {"action": "storyboard", "intent": "request",
                                   "course_template": {"template": "demo-template", "evidence": "用ppt自己的模板"}}
        board = self.send("用ppt自己的模板。", clarification_reply=choice["id"])
        self.assertEqual(board["artifact"]["ppt_binding"]["origin"], self.ppt)
        self.assertNotIn("template", self.state)
        self.assertTrue(all(s.get("ppt_source_page") for s in board["artifact"]["shots"]))
        self.send("用这份分镜制作视频", "video", source=board["id"])
        self.assertEqual(self.state["drafts"]["audio"]["asset"], self.voice)
        self.assertEqual(self.state["drafts"]["timing"]["cues"], timing["cues"])
        self.assertEqual(self.state["drafts"]["storyboard"]["provider"], "provided")
        self.assertEqual(self.state["guided_course"]["template_project"]["ppt_origin"], self.ppt)
        self.read.assert_called_once()
        self.step("approve")
        self.step("approve")
        self.assertEqual(self.state["stage"], "edit")
        self.assertNotIn("mg_style", self.project)
        self.assertTrue(all(row["ppt"]["mode"] == "source" for row in self.state["drafts"]["roles"]["composition"]))

    def test_inline_pick_and_repeat_use_one_parse_and_preserve_scoped_selection(self):
        captions = self.captions()
        card = self.send("用这些字幕生成分镜", "storyboard", source=captions["id"])
        self.send("入库培训.pptx", "storyboard-template-pick", source=card["id"], template_choice="ppt:"+self.ppt)
        again = self.send("用这些字幕生成分镜", "storyboard", source=captions["id"])
        self.assertEqual(again["artifact"]["ppt_binding"]["origin"], self.ppt)
        self.read.assert_called_once()
        other = self.send("用这些字幕生成分镜，不用模板", "storyboard", source=captions["id"])
        self.assertEqual(other["artifact"]["template"], "")
        self.assertNotIn("ppt_binding", self.state)

    def test_switch_from_project_template_after_board_is_preserved_on_video_button(self):
        captions = self.captions()
        self.state["template"] = "demo-template"
        m.save_json(flow.meta_path(self.state["id"]), self.state)
        board = self.send("用这些字幕生成分镜", "storyboard", source=captions["id"])
        self.assertEqual(board["artifact"]["template"], "demo-template")
        self.read.assert_not_called()
        self.send("用 PPT 自己的模板。")
        self.send("用这份分镜制作视频", "video", source=board["id"])
        self.assertNotIn("template", self.state)
        self.assertEqual(self.state["ppt_binding"]["origin"], self.ppt)
        self.assertEqual(self.state["drafts"]["storyboard"]["provider"], "provided")
        self.assertEqual(self.state["drafts"]["timing"]["cues"], captions["artifact"]["timing"]["cues"])
        self.read.assert_called_once()

    def test_guide_template_stage_accepts_text_and_overrules_model_guess(self):
        self.captions()
        state = self.state
        state.update(stage="template", refs=[self.ppt])
        flow.ensure_course(state)
        m.save_json(flow.meta_path(state["id"]), state)
        self.route.return_value = {"intent": "request", "action": "select-template",
                                   "course_template": {"template": "demo-template", "evidence": "用ppt自己的模板"}}
        self.send("用ppt自己的模板。")
        self.assertEqual(self.state["guided_course"]["template_project"]["ppt_origin"], self.ppt)
        self.assertNotIn("template", self.state)
        self.assertEqual(self.state["stage"], "storyboard")
        self.assertEqual(self.state["drafts"]["audio"]["asset"], self.voice)

    def test_direct_course_aligns_original_pages_and_uses_no_automatic_assets(self):
        self.send("直接把这个 PPT 变成微课。", refs=[self.ppt])
        self.assertEqual(self.state["ppt_binding"]["mode"], "pages")
        script = self.state["drafts"]["script"]
        self.assertEqual(len(script["ppt_sections"]), 2)
        self.step("approve", text=script["text"])
        self.step("attach", asset=self.voice)
        self.step("approve")
        parts = script["ppt_sections"]
        cues = [dict(start=.2, end=3.1, text=parts[0]), dict(start=3.82, end=9.8, text=parts[1])]
        with patch("captions.from_narration", return_value=cues):
            self.step("draft", mode="script")
        self.assertEqual(self.state["drafts"]["timing"]["cuts"], [3.82])
        self.step("approve")
        self.step("draft")
        self.assertEqual([r["ppt_source_page"] for r in self.state["drafts"]["storyboard"]["shots"]], [1, 2])
        with patch("visual_assets.prepare", side_effect=AssertionError("原页不应调用通用补图")):
            self.step("approve")
            self.step("approve")
        self.assertEqual(self.state["stage"], "edit")
        slides = self.project["scenes"]
        self.assertEqual([s["ppt_page"]["number"] for s in slides], [1, 2])
        self.assertEqual([s["duration"] for s in slides], [3.82, 6.18])
        self.assertTrue(any(v.get("type") == "image" for v in slides[0]["layers"]))
        self.assertTrue(any(v.get("text") == "第二页要点" for v in slides[1]["layers"]))
        bad = deepcopy(self.state)
        bad["drafts"]["roles"]["template"] = "demo-template"
        with self.assertRaisesRegex(ValueError, "不一致"):
            flow.assemble(bad, self.project, {}, m.asset_index())

    def test_ambiguous_decks_wait_for_explicit_choice_and_do_not_parse_either(self):
        buf = BytesIO(template_pptx())
        with ZipFile(buf, "a") as archive:
            archive.writestr("docProps/custom.xml", "<properties/>")
        second = m.register_asset("另一份.pptx", buf.getvalue())["id"]
        flow.add_assets(flow.DEFAULT, [second])
        reply = self.send("直接把PPT变成微课", refs=[self.ppt, second])
        self.assertEqual(reply["artifact"]["kind"], "ppt-source")
        self.read.assert_not_called()
        self.send("另一份.pptx", "ppt-source-pick", source=reply["id"], template_choice=second)
        self.assertEqual(self.state["ppt_binding"]["origin"], second)
        self.assertEqual(self.state["ppt_binding"]["mode"], "pages")
        self.read.assert_called_once()

    def test_upload_and_reference_are_lazy_even_with_course_recommendation(self):
        self.route.return_value = {"action": "microcourse", "intent": "request", "material_summary": "入库培训"}
        card = self.send("", refs=[self.ppt])
        self.assertIn("input-ppt-course", [o["action"] for o in card["artifact"]["options"]])
        self.send("任务参考资料", "input-reference", source=card["id"])
        self.read.assert_not_called()
        self.assertNotIn("ppt_binding", self.state)
        self.assertNotIn("guided_course", self.state)

    def test_style_rewrite_and_direct_intake_are_different_branches(self):
        writer = self.mock("production.script_draft", return_value={"text": "精简的内容。", "provider": "fixture"})
        self.send("把 PPT 内容提炼成 5 分钟微课，保持原来的风格", refs=[self.ppt])
        writer.assert_called_once()
        self.assertEqual(self.state["ppt_binding"]["mode"], "style")
        self.assertNotIn("ppt_sections", self.state["drafts"]["script"])
        self.assertEqual(self.state["guided_course"]["ppt_layout"]["opening"], 1)
