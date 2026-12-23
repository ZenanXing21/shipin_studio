from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from PIL import Image, ImageDraw

import model as m
import production as flow
import server
import video_chat


class VideoChatTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        for name, path in (("DATA", Path(temp.name)), ("LIBRARY", Path(temp.name) / "library")):
            override = patch.object(m, name, path)
            override.start()
            self.addCleanup(override.stop)
        self.chat, self.original = flow.create_video(flow.DEFAULT, "上传视频的对话", "16:9", conversation=True)
        self.first, self.second = ("upload-" + number * 18 for number in ("1", "2"))
        for key, title in ((self.first, "开场示例.mp4"), (self.second, "产品介绍.mp4")):
            m.save_json(m.DATA / "assets" / (key + ".json"), {
                "id": key, "title": title, "kind": "视频", "suffix": ".mp4", "seconds": 40})

    def send(self, text, identity, refs=(), **options):
        latest = flow.read_state(self.chat["id"])
        return server.chat_turn({"id": latest["id"], "request_id": identity, "text": text,
                                 "refs": list(refs), "version": latest["version"], **options}, flow.DEFAULT, None)

    def motion_frame(self, source, at, ratio, shot):
        image = Image.new("RGB", (192, 108), "#15191c")
        x = 8 + round(at * 3)
        ImageDraw.Draw(image).rectangle((x, 46, x + 20, 67), fill="#fba05c")
        buffer = BytesIO()
        image.save(buffer, "JPEG")
        return buffer.getvalue()

    def test_attachment_asks_its_purpose_and_explicit_reference_is_saved(self):
        with patch("server.open_editable_video") as upload, patch("providers.structured") as language:
            for i, (command, kind) in enumerate((("", "input-choice"), ("这个只做参考，先不改", "source-material"))):
                response = self.send(command, f"hold-{i}", [self.first])
                self.assertEqual(response["state"]["messages"][-1]["artifact"]["kind"], kind)
                self.assertEqual(response["state"]["stage"], "script")
                self.assertEqual(response["project"], self.original)
            upload.assert_not_called()
            language.assert_not_called()

    def test_natural_follow_up_opens_the_right_attached_video(self):
        self.send("", "attach", [self.first, self.second])
        with patch("server.open_editable_video", return_value={"id": "new", "mode": "snapshot"}) as upload:
            uncertain = self.send("帮我剪一下", "uncertain")
            self.assertIn("请指定", uncertain["state"]["messages"][-1]["text"])
            upload.assert_not_called()
            opened = self.send("第二个帮我剪一下", "selected")
        self.assertEqual(upload.call_args.args[1]["id"], self.second)
        self.assertEqual(opened["state"]["messages"][-1]["artifact"],
                         {"kind": "editable-video", "project": "new", "mode": "snapshot", "copilot": False})

    def test_intent_model_can_select_a_source_from_two_attachments(self):
        def route(_instruction, data, validate, **_options):
            self.assertEqual([item["id"] for item in data["candidate_videos"]], [self.first, self.second])
            return "fixture", validate({"intent": "request", "action": "open-source-video", "video_ids": [self.second]})

        with patch("providers.capabilities", return_value={"bailian": True}), \
                patch("providers.structured", side_effect=route) as model, \
                patch("server.open_editable_video", return_value={"id": "new", "mode": "recreated"}) as upload:
            self.send("第二份我要把里面的字和卡片都拆出来自己调", "semantic-open", [self.first, self.second])
        model.assert_called_once()
        self.assertEqual(upload.call_args.args[1]["id"], self.second)

    def test_concrete_edit_arrives_as_a_proposal_in_copilot(self):
        timeline = m.normalize_project({"scenes": [{"name": "开场", "duration": 4}]}, {})
        request = "帮我给这个视频加一个全片进度条，其他镜头不用改"
        with patch("video_recreate.recreate", return_value=(timeline, [], "snapshot", [])):
            result = self.send(request, "progress-edit", [self.first])
        self.assertEqual(result["project"], self.original)
        target = result["state"]["messages"][-1]["artifact"]
        self.assertTrue(target["copilot"])
        self.assertEqual(flow.read_state(target["project"])["messages"], [])
        opened = flow.read_chat(target["project"], "editor")
        self.assertEqual(opened["messages"][0]["text"], request)
        edit = opened["messages"][-1]["artifact"]
        self.assertEqual(edit["kind"], "video-edit")
        self.assertIn("progress_bar", edit["project"])
        self.assertEqual(edit["project"]["scenes"], timeline["scenes"])
        self.assertNotIn("progress_bar", m.read_json(flow.timeline_path(opened["id"])))

    def test_reference_reads_images_and_feeds_observations_into_new_storyboard(self):
        def interpret(frames, instruction, data, **options):
            self.assertEqual(len(frames), 4)
            self.assertTrue(all(0 <= at <= 12 for at in data["videos"][0]["frames_at"]))
            return "bailian", {"reply": "开场先显示标题", "design": "橙字标题，深灰底；先定格再逐项进入"}

        def storyboard(instruction, data, validate, **options):
            self.assertIn("深灰底", data["video_reference"])
            return "bailian", validate({"shots": [{"title": "项目启动", "screen": "先明确目标", "visual": "橙色标题出现"}]})

        with patch("providers.vision_settings", return_value=[("test",)]), \
             patch("video_import.sample_frame", return_value=b"frame"), patch("video_import.embedded_captions", return_value=None), \
             patch("providers.analyze_images", side_effect=interpret), patch("providers.structured", side_effect=storyboard), \
             patch("server.open_editable_video") as edit:
            result = self.send("参考这个片头的节奏，帮我写一版新分镜，不用模板", "reference-board", [self.first])
            edit.assert_not_called()
        self.assertEqual(result["project"], self.original)
        artifact = result["state"]["messages"][-1]["artifact"]
        self.assertEqual(artifact["kind"], "storyboard")
        self.assertIn(self.first, artifact["material_refs"])

    def test_analysis_can_use_subtitles_when_visual_model_is_unavailable(self):
        srt = m.register_asset("开场示例.srt", b"1\n00:00:00,000 --> 00:00:02,000\nHello Studio\n")
        with patch("providers.vision_settings", return_value=[]), patch("providers.structured", return_value=("local", None)), \
             patch("server.open_editable_video") as edit:
            self.send("", "with-subtitles", [self.first, srt["id"]])
            result = self.send("分析一下刚才的视频讲了什么", "review-clip")
            edit.assert_not_called()
        text = result["state"]["messages"][-1]["text"]
        self.assertIn("Hello Studio", text)
        self.assertIn("已有字幕", text)

    def test_video_analysis_then_template_creation_editing_and_saving_in_one_chat(self):
        frames = [{"t": 0, "x": 100, "y": 320, "opacity": 0}, {"t": 1, "x": 100, "y": 200, "opacity": 1}]

        def interpret(images, instruction, data, **options):
            if "videos" in data:
                return "fixture", {"reply": "标题向上滑入", "design": "标题向上滑入"}
            self.assertEqual(data["sample_end"], 4)
            self.assertEqual(len(images), len(data["frame_offsets"]))
            return "fixture", {"name": "开场动效", "summary": "标题向上滑入", "scenes": [{
                "name": "片头", "duration": 2, "bg": "#15191c", "layers": [{
                    "type": "text", "name": "主标题", "text": "输入标题", "template_field": "title", "keys": frames}]}]}

        with patch("providers.capabilities", return_value={}), patch("providers.vision_settings", return_value=[("test",)]), \
             patch("video_import.sample_frame", side_effect=self.motion_frame), patch("video_import.embedded_captions", return_value=None), \
             patch("providers.analyze_images", side_effect=interpret), patch("server.open_editable_video") as open_video:
            analyzed = self.send("看看它的动效怎么做的，先别生成模板", "analysis", [self.first])
            self.assertEqual(analyzed["state"]["messages"][-1]["artifact"]["kind"], "source-material")
            drafted = self.send("把前 4 秒的转场封装成可以换内容的模板", "animation")
            artifact = drafted["state"]["messages"][-1]["artifact"]
            self.assertEqual(artifact["kind"], "template-draft")
            self.assertEqual(artifact["motion_reference"]["asset"], self.first)
            self.assertEqual(artifact["project"]["scenes"][0]["layers"][0]["keys"], frames)
            self.assertEqual(drafted["project"], self.original)
            self.send("把主标题改成「新同事入门」", "revise-motion")
            stored = self.send("把这个模板存入模板库", "save-motion")
        open_video.assert_not_called()
        item = stored["state"]["messages"][-1]["artifact"]
        self.assertTrue(item["animated"])
        saved = flow.read_template(flow.DEFAULT, item["id"], {})["project"]
        layer = saved["scenes"][0]["layers"][0]
        self.assertEqual((layer["text"], layer["keys"]), ("新同事入门", frames))

    def test_video_template_choice_keeps_confirmed_source_and_can_estimate_motion_locally(self):
        with patch("providers.capabilities", return_value={}), patch("video_import.sample_frame", side_effect=self.motion_frame), \
             patch("providers.analyze_images", side_effect=ValueError("视觉服务暂不可用")):
            added = self.send("", "attach", [self.first, self.second])["state"]["messages"][-1]
            self.assertIn("input-video-template", {item["action"] for item in added["artifact"]["options"]})
            clarified = self.send("提取视频动效模板", "use-template", action="input-video-template", source=added["id"])
            card = clarified["state"]["messages"][-1]["artifact"]
            self.assertEqual(card["kind"], "video-template-source")
            self.assertEqual([row["id"] for row in card["choices"]], [self.first, self.second])
            chosen = self.send("第二条", "choose-video")["state"]["messages"][-1]["artifact"]
        self.assertEqual(chosen["motion_reference"]["asset"], self.second)
        self.assertIn("估算", chosen["motion_reference"]["summary"])
        layer = chosen["project"]["scenes"][0]["layers"][0]
        self.assertGreater(len({key["x"] for key in layer["keys"]}), 1)

    def test_video_attachment_does_not_start_a_suggested_template_without_user_intent(self):
        with patch("providers.capabilities", return_value={"bailian": True}), \
             patch("providers.structured", return_value=("fixture", {"intent": "request", "action": "draft-video-template"})), \
             patch("video_import.sample_frame") as extract:
            reply = self.send("", "attach-suggestion", [self.first])["state"]["messages"][-1]["artifact"]
        self.assertEqual(reply["kind"], "input-choice")
        self.assertEqual(reply["recommended"], "input-video-template")
        extract.assert_not_called()

    def test_template_request_can_be_followed_by_a_video_without_repeating_the_prompt(self):
        with patch("providers.capabilities", return_value={}), patch("video_import.sample_frame", side_effect=self.motion_frame), \
             patch("providers.analyze_images", side_effect=ValueError("视觉服务暂不可用")):
            request = self.send("把视频的前 3 秒做成动效模板", "template-before-file")
            self.assertEqual(request["state"]["messages"][-1]["artifact"]["choices"], [])
            draft = self.send("", "provide-video", [self.first])["state"]["messages"][-1]["artifact"]
        self.assertEqual(draft["kind"], "template-draft")
        self.assertEqual(draft["motion_reference"]["end"], 3)

    def test_semantic_fallback_can_distinguish_an_edit_from_a_description(self):
        index = {self.first: m.find_asset(self.first)}
        with patch("providers.structured", side_effect=[("bailian", {"intent": "edit", "ids": [self.first]}),
                                                       ("bailian", {"intent": "analyze", "ids": [self.first]})]):
            self.assertEqual(video_chat.resolve("这一版有点拖，节奏能紧凑一点吗", [self.first], [], index),
                             ("edit", [self.first]))
            self.assertEqual(video_chat.resolve("这节的表达最值得学什么", [self.first], [], index),
                             ("analyze", [self.first]))
        with patch("providers.structured") as language:
            self.assertEqual(video_chat.resolve("视频怎么裁剪？", [self.first], [], index), ("normal", []))
            language.assert_not_called()
