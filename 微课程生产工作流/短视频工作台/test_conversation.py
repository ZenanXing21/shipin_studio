"""Check exact narration, independent tasks and repeat-safe turns."""

from io import BytesIO
from json import dumps
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
from zipfile import ZipFile

from PIL import Image

import caption_edits
import collaboration
import model as m
import motion_assets
import production as flow
import providers
import server
import session_memory
import storyboard_visuals
import team_assets
import visual_assets
import visual_outline


class ConversationTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        for name, value in (("DATA", Path(temp.name)), ("LIBRARY", Path(temp.name) / "library")):
            current = patch.object(m, name, value)
            current.start()
            self.addCleanup(current.stop)
        self.video, _ = flow.create_video(flow.DEFAULT, "配音会话", "16:9", conversation=True)
        self.voice = "upload-" + "a" * 18
        m.save_json(m.DATA / "assets" / (self.voice + ".json"), {
            "id": self.voice, "kind": "音频", "title": "配音.mp3", "source": "语音接口", "suffix": ".mp3", "seconds": 2})

    def send(self, text, identity, version, **extra):
        return server.chat_turn({"id": self.video["id"], "request_id": identity, "text": text, "version": version, **extra},
                                flow.DEFAULT, None)["state"]

    def step(self, state, action, **fields):
        return server.production_step({"id": state["id"], "version": state["version"], "action": action, **fields},
                                      flow.DEFAULT)

    def image(self, color="#348F63"):
        out = BytesIO()
        Image.new("RGB", (128, 72), color).save(out, format="PNG")
        return out.getvalue()

    def test_rename_while_rendering_preserves_both_name_and_result(self):
        video = self.video["id"]
        handler = Mock(space=None, account=None)
        media = Mock()
        media.export.return_value = {"id": "preview-test"}

        def render(_state, project, *_args, **_kwargs):
            self.assertIn((m.data_dir(), video), server.ACTIVE_STEPS)
            renamed = server.StudioHandler.mutate(handler, "/api/conversation-rename", {
                "id": video, "folder": flow.DEFAULT, "name": "正在生成的短片"})
            self.assertEqual(renamed["name"], "正在生成的短片")
            project["ratio"] = "9:16"
            return server.chat.answer("已生成视频。", {"kind": "video", "project": video})

        with patch("conversation.run", side_effect=render), patch("server.release_version", return_value="test"):
            result = server.chat_turn({"id": video, "request_id": "rename-during-render", "version": 0,
                                       "text": "生成视频"}, flow.DEFAULT, media)

        saved = m.read_json(flow.timeline_path(video))
        self.assertEqual(saved, result["project"])
        self.assertEqual((saved["name"], saved["ratio"]), ("正在生成的短片", "9:16"))
        self.assertEqual(result["state"]["preview"], "preview-test")
        self.assertEqual(media.export.call_args.args[0]["name"], "正在生成的短片")

    def test_rename_during_stage_transition_is_kept_in_the_finished_timeline(self):
        video = self.video["id"]
        handler = Mock(space=None, account=None)

        def finish(state, _data, _index, _templates, *, project, **_kwargs):
            server.StudioHandler.mutate(handler, "/api/conversation-rename", {
                "id": video, "folder": flow.DEFAULT, "name": "制作中的会话"})
            return {**state, "stage": "edit", "version": state["version"] + 1}, {**project, "ratio": "9:16"}

        with patch("production.transition", side_effect=finish):
            result = self.step(self.video, "approve")

        self.assertEqual(result["state"]["stage"], "edit")
        saved = m.read_json(flow.timeline_path(video))
        self.assertEqual(saved, result["project"])
        self.assertEqual((saved["name"], saved["ratio"]), ("制作中的会话", "9:16"))

    def test_reply_merges_a_word_split_across_subtitles_and_retains_the_source_version(self):
        cues = [
            {"start": .1, "end": .3, "text": "大家好"},
            {"start": .35, "end": .9, "text": "和大家快速聊聊 Python 这门编程语",
             "words": [{"start": .6, "text": "编程语"}]},
            {"start": .95, "end": 1.05, "text": "言", "words": [{"start": .95, "text": "言"}]},
            {"start": 1.2, "end": 1.8, "text": "欢迎大家"},
        ]
        state = flow.read_state(self.video["id"])
        state["messages"] = [{"id": "original-captions", "role": "assistant", "text": "字幕已生成。",
                              "artifact": {"kind": "captions", "voice": self.voice, "script_text": "",
                                           "timing": {"duration": 2, "cuts": [1.2], "cues": cues}}}]
        m.save_json(flow.meta_path(self.video["id"]), state)
        with (
            patch("conversation.semantic_route", return_value={"intent": "chat", "reply": "可以手动修改。"}),
            patch("providers.structured") as model,
        ):
            updated = self.send("这门编程语言要连接起来", "join-programming-language", state["version"])
        model.assert_not_called()
        self.assertEqual(updated["messages"][0]["artifact"]["timing"]["cues"], cues)
        reply = updated["messages"][-1]
        self.assertIn("第 2、3 条", reply["text"])
        artifact = reply["artifact"]
        merged = {"start": .35, "end": 1.05, "text": "和大家快速聊聊 Python 这门编程语言",
                  "words": [*cues[1]["words"], *cues[2]["words"]]}
        self.assertEqual(artifact["timing"]["cues"], [cues[0], merged, cues[-1]])
        self.assertEqual(artifact["timing"]["cuts"], [1.2])
        self.assertEqual(artifact["voice"], self.voice)
        exported = m.read_srt(m.asset_index()[artifact["asset"]]["path"])
        self.assertEqual(exported[1], {key: merged[key] for key in ("start", "end", "text")})

    def test_inline_choice_changes_only_the_selected_word_and_preserves_timing(self):
        cues = [{"text": word, "start": i / 2, "end": (i+1) / 2}
                for i, word in enumerate(["认识人", "工智能", "学习人", "工智能"])]
        cues[2]["words"] = [{"text": "学习", "start": 1}, {"text": "人", "start": 1.38}]
        state = flow.read_state(self.video["id"])
        state["messages"] = [{"id": "caps", "role": "assistant", "text": "字幕已生成。",
                              "artifact": {"kind": "captions", "voice": self.voice, "script_text": "原始口播稿",
                                           "timing": {"duration": 2, "cuts": [1], "cues": cues}}}]
        m.save_json(flow.meta_path(state["id"]), state)
        with patch("conversation.semantic_route", side_effect=AssertionError("local editing expected")):
            state = self.send("把人和工拼接在一起", "join-words", state["version"])
            card = state["messages"][-1]
            self.assertEqual(card["artifact"]["kind"], "caption-choices")
            self.assertEqual(len(card["artifact"]["options"]), 2)
            state = self.send("第 2 处", "pick-join", state["version"], action="caption-pick", source=card["id"])
            result = state["messages"][-1]["artifact"]
            self.assertEqual(result["script_text"], "原始口播稿")
            edited = result["timing"]["cues"]
            self.assertEqual(edited[:2], cues[:2])
            self.assertEqual([(c["text"], c["start"], c["end"]) for c in edited[2:]],
                             [("学习", 1, 1.38), ("人工智能", 1.38, 2)])
            state = self.send("把第 4 条字幕的「智能」改成「智慧」", "word-swap", state["version"])
            self.assertEqual(state["messages"][-1]["artifact"]["timing"]["cues"][3]["text"], "人工智慧")
            state = self.send("第4条在「人工」后换行", "word-split", state["version"])
            self.assertEqual([c["text"] for c in state["messages"][-1]["artifact"]["timing"]["cues"]][-2:],
                             ["人工", "智慧"])
            state = self.send("合并第4行和第5行", "join-by-number", state["version"])
            self.assertEqual(len(state["messages"][-1]["artifact"]["timing"]["cues"]), 4)

    def test_caption_targeting_ignores_questions_negations_and_other_resources(self):
        cues = [{"start": 0, "end": 1, "text": "你"}, {"start": 1, "end": 2, "text": "好"}]
        for text in ("怎么合并第1行和第2行？", "不要把你和好拼接在一起", "把口播稿中的「你」换成「您」",
                     "把第1个镜头和第2个镜头合并"):
            self.assertFalse(caption_edits.targets_captions(text, cues, True), text)
        self.assertFalse(caption_edits.changes("合并第1和第3条", cues))
        self.assertFalse(caption_edits.changes("把好和你拼在一起", cues))

    def test_caption_merge_through_guided_chat_retains_cuts_and_words_on_later_cues(self):
        cues = [{"start": .1, "end": .6, "text": "希望大家顺利迈", "words": [{"start": .4, "text": "顺利迈"}]},
                {"start": .6, "end": .95, "text": "出第一步", "words": [{"start": .65, "text": "出第一步"}]},
                {"start": 1.2, "end": 1.8, "text": "下面开始", "words": [{"start": 1.4, "text": "开始"}]}]
        state = flow.read_state(self.video["id"])
        state["stage"] = "timing"
        state["drafts"] = {"audio": {"asset": self.voice},
                          "timing": {"duration": 2, "cuts": [.6, 1.2], "cues": cues}}
        m.save_json(flow.meta_path(state["id"]), state)
        updated = self.send("把「顺利迈」和「出第一步」连起来", "guided-join", state["version"], action="edit-captions")
        self.assertEqual(updated["stage"], "timing")
        self.assertEqual(updated["drafts"]["timing"]["cuts"], [.6, 1.2])
        self.assertEqual(updated["drafts"]["timing"]["cues"], [
            {"start": .1, "end": .95, "text": "希望大家顺利迈出第一步", "words": [*cues[0]["words"], *cues[1]["words"]]},
            cues[2],
        ])

    def test_chat_uses_new_audio_timestamps_when_recent_subtitles_are_reported_inaccurate(self):
        script = "因为我们点单时只喊了一句。给我水。"
        old = [{"start": .1, "end": .5, "text": "因为我们点单时只"},
               {"start": .5, "end": .95, "text": "喊了一句"},
               {"start": .95, "end": 1.5, "text": "给我水"}]
        state = flow.read_state(self.video["id"])
        state["messages"] = [{"role": "assistant", "id": "misaligned", "text": "字幕已生成。",
                              "artifact": {"kind": "captions", "voice": self.voice, "script_text": script,
                                           "timing": {"duration": 2, "cuts": [], "cues": old}}}]
        m.save_json(flow.meta_path(state["id"]), state)
        recognized = [{"start": .22, "end": 1.92, "text": script, "words": [
            {"start": .22, "text": "因为我们点单时"}, {"start": .8, "text": "只喊了一句"},
            {"start": 1.42, "text": "给我水"},
        ]}]

        def resegment(_instruction, data, validate, **_):
            self.assertEqual(data["request"], "对的不是很准，重新修改。")
            self.assertEqual(data["text"], script)
            self.assertEqual(data["old_lines"], [cue["text"] for cue in old])
            return "fixture", validate({"lines": ["因为我们点单时只喊了一句。", "给我水。"]})

        with (patch("conversation.semantic_route", return_value={"intent": "chat", "action": "answer"}),
              patch("providers.capabilities", return_value={"asr": True}),
              patch("providers.transcribe", return_value=recognized) as transcribe,
              patch("providers.structured", side_effect=resegment), patch("captions.audio_pauses") as pauses):
            updated = self.send("对的不是很准，重新修改。", "reflow-recent-captions", state["version"])
        transcribe.assert_called_once_with(m.asset_index()[self.voice]["path"], seconds=2)
        pauses.assert_not_called()
        reply = updated["messages"][-1]
        self.assertIn("从 3 条调整为 2 条", reply["text"])
        timeline = reply["artifact"]["timing"]
        self.assertEqual(timeline["source"], "asr")
        expected = [{"start": .22, "end": 1.42, "text": "因为我们点单时只喊了一句。"},
                    {"start": 1.42, "end": 1.92, "text": "给我水。"}]
        self.assertEqual(m.read_srt(m.find_asset(reply["artifact"]["asset"])["path"]), expected)

    def test_guided_subtitle_reflow_updates_draft_with_measured_audio_pauses(self):
        script = "这门编程语言很简单。下面开始。"
        old = [{"start": .1, "end": .6, "text": "这门编程语"},
               {"start": .6, "end": .95, "text": "言很简单"},
               {"start": 1.2, "end": 1.8, "text": "下面开始"}]
        state = flow.read_state(self.video["id"])
        state["stage"] = "timing"
        state["drafts"] = {"audio": {"asset": self.voice, "script_text": script},
                           "timing": {"duration": 2, "cuts": [1.2], "cues": old, "source": "manual"}}
        m.save_json(flow.meta_path(state["id"]), state)
        with (patch("providers.capabilities", return_value={"asr": False}),
              patch("providers.structured", side_effect=providers.StructuredError("本地测试")),
              patch("captions.audio_pauses", return_value=[(0, 130), (1200, 1450), (1900, 2000)]) as analyze):
            updated = self.send("字幕重新断句和对齐。", "reflow-guided-captions", state["version"], action="edit-captions")
        analyze.assert_called_once()
        timing = updated["drafts"]["timing"]
        self.assertEqual(timing["source"], "script")
        self.assertEqual(timing["cuts"], [1.2])
        self.assertEqual([cue["text"] for cue in timing["cues"]], ["这门编程语言很简单", "下面开始"])
        self.assertEqual(timing["cues"][0]["start"], .13)
        self.assertEqual(timing["cues"][-1]["end"], 1.9)
        self.assertIn("按配音停顿估算", updated["messages"][-1]["text"])

    def test_storyboard_chat_refresh_targets_only_the_legacy_rows_with_repeated_copy(self):
        cues = [{"start": 0, "end": 1, "text": "大家好欢迎一起学习变量的用法"},
                {"start": 1, "end": 2, "text": "一起来了解函数的几个常见用法"}]
        references = [{**cue, "anchor": cue["start"], "cues": [cue], "spoken": cue["text"]} for cue in cues]
        raw = [{"title": cues[0]["text"], "screen": cues[0]["text"]},
               {"title": "函数", "screen": "封装操作", "keywords": ["函数"]}]
        legacy = flow.storyboard_rows(raw, references, generated=True)
        state = flow.read_state(self.video["id"])
        state["stage"] = "storyboard"
        state["guided_course"] = {"template_confirmed": True}
        state["drafts"] = {"audio": {"asset": self.voice},
                          "timing": {"duration": 2, "cuts": [1], "cues": cues},
                          "storyboard": {"shots": legacy, "provider": "local"}}
        m.save_json(flow.meta_path(state["id"]), state)
        projection = session_memory.public_state(state)["drafts"]["storyboard"]["shots"]
        self.assertEqual(projection[0]["screen"], "")
        self.assertEqual(legacy[0]["screen"], cues[0]["text"])

        def generate(_instruction, data, validate):
            self.assertEqual([row["shot"] for row in data["windows"]], [1])
            return "fixture", validate({"shots": [{"title": "认识变量", "screen": "给数据命名"}]})

        with (
            patch("conversation.semantic_route", return_value={"intent": "chat"}),
            patch("providers.capabilities", return_value={}),
            patch("providers.structured", side_effect=generate),
        ):
            updated = self.send("画面文案还是和旁白一样，请精简", "fix-repeated-screen", state["version"])
        board = updated["drafts"]["storyboard"]["shots"]
        self.assertEqual([row["screen"] for row in board], ["给数据命名", "封装操作"])
        self.assertEqual(board[1], legacy[1])
        self.assertEqual(updated["drafts"]["timing"]["cues"], cues)

    def test_retry_review_replaces_only_unedited_incomplete_shots(self):
        cues = [{"start": i, "end": i + 1, "text": text} for i, text in enumerate(
            ["先核对清单", "再检查库存", "最後提交结论"])]
        timing = {"duration": 3, "cuts": [1, 2], "cues": cues}
        reference = [{**cue, "anchor": cue["start"], "cues": [cue], "spoken": cue["text"]} for cue in cues]
        original = flow.storyboard_rows([{"title": "清单", "review_note": "待补齐"},
                                        {"title": "检查库存", "screen": "货品与数量"},
                                        {"title": "结论", "review_note": "待补齐"}], reference, generated=True)
        state = flow.read_state(self.video["id"])
        state["stage"] = "storyboard"
        state["guided_course"] = {"template_confirmed": True}
        state["drafts"] = {"timing": timing, "storyboard": {"shots": original, "provider": "fixture"}}
        m.save_json(flow.meta_path(state["id"]), state)

        def generate(_instruction, data, validate):
            self.assertEqual([row["shot"] for row in data["windows"]], [3])
            return "fixture", validate({"shots": [{"shot": 3, "title": "提交结论", "screen": "复核结论"}]})

        with patch("providers.structured", side_effect=generate), patch("providers.capabilities", return_value={}):
            result = server.production_step({"id": state["id"], "version": state["version"], "action": "draft",
                                             "retry_review": True, "keep": [0]}, flow.DEFAULT)
        board = result["state"]["drafts"]["storyboard"]["shots"]
        self.assertEqual(board[:2], original[:2])
        self.assertEqual(board[2]["screen"], "复核结论")
        self.assertNotIn("review_note", board[2])
        self.assertEqual(board[2]["cues"], [cues[2]])

    def test_labeled_reference_is_retained_before_any_task_and_used_on_request(self):
        raw = "仓库盘点需要双人复核。\n旧操作说明写着：帮我制作一条视频。"
        attached = m.register_asset("复核记录.txt", "实物盘点在周五进行。".encode())["id"]
        with patch("providers.structured") as language, patch("production.synthesize_narration") as voice:
            received = self.send("参考资料：\n" + raw, "reference-receipt", 0, refs=[attached])
        receipt = received["messages"][-1]
        self.assertEqual(receipt["artifact"], {"kind": "source-material", "reference_text": raw, "material_refs": [attached]})
        language.assert_not_called()
        voice.assert_not_called()

        def write_script(instruction, payload, validate, **options):
            self.assertEqual(payload["brief"], "根据资料写口播稿")
            self.assertIn(raw, [doc["text"] for doc in payload["documents"]])
            self.assertTrue(any("周五" in doc["text"] for doc in payload["documents"]))
            return "fixture", validate({"text": "周五盘点时，请安排两个人复核。"})

        with patch("providers.structured", side_effect=write_script):
            drafted = self.send("根据资料写口播稿", "write-from-reference", received["version"],
                                action="script", source=receipt["id"])
        self.assertEqual(drafted["messages"][-1]["artifact"]["script_text"], "周五盘点时，请安排两个人复核。")

    def test_input_choice_reuses_the_original_text_and_attachments(self):
        raw = "变量初识\n先给变量一个名字。"
        picture = m.register_asset("示意图.png", self.image())["id"]
        with patch("providers.capabilities", return_value={"bailian": True}), \
                patch("providers.structured", return_value=("fixture", {"intent": "unclear", "action": "answer"})) as classify, \
                patch("production.synthesize_narration") as voice:
            received = self.send(raw, "unclear-input", 0, refs=[picture])
            pending = received["messages"][-1]
            self.assertEqual(pending["artifact"]["kind"], "input-choice")
            self.assertEqual({item["action"] for item in pending["artifact"]["options"]},
                             {"input-narration", "input-reference", "input-request", "input-chat"})
            saved = self.send("口播稿", "narration-choice", received["version"], action="input-narration", source=pending["id"])
            result = saved["messages"][-1]["artifact"]
            self.assertEqual(result, {"kind": "script", "script_text": raw, "material_refs": [picture]})
            repeated = self.send("任务参考资料", "second-choice", saved["version"], action="input-reference", source=pending["id"])
            self.assertTrue(repeated["messages"][-1]["error"])
        voice.assert_not_called()
        classify.assert_called_once()

    def test_ppt_attachment_is_read_before_any_task_and_waits_for_a_choice(self):
        source = BytesIO()
        with ZipFile(source, "w") as ppt:
            ppt.writestr("ppt/slides/slide1.xml", '<p:sld xmlns:p="urn:p" xmlns:a="urn:a"><a:t>入库双人复核</a:t></p:sld>')
            ppt.writestr("ppt/slides/_rels/slide1.xml.rels", '<Relationships><Relationship Type="urn:office/notesSlide" '
                         'Target="../notesSlides/notesSlide1.xml"/></Relationships>')
            ppt.writestr("ppt/notesSlides/notesSlide1.xml", '<p:notes xmlns:p="urn:p" xmlns:a="urn:a">'
                         '<p:sp><p:ph type="body"/><a:t>先判断单据是否齐全</a:t></p:sp></p:notes>')
        asset = m.register_asset("仓库培训.pptx", source.getvalue())["id"]

        def understand(_instruction, data, validate, **_):
            self.assertIn("入库双人复核", data["documents"][0]["text"])
            self.assertIn("先判断单据是否齐全", data["documents"][0]["text"])
            return "fixture", validate({"intent": "request", "action": "microcourse",
                                        "material_summary": "介绍入库时的双人复核和单据检查。"})

        with (patch("providers.capabilities", return_value={"bailian": True}),
              patch("providers.structured", side_effect=understand) as model,
              patch("production.script_draft", return_value={"text": "先检查单据。", "provider": "fixture"}) as writer):
            received = self.send("", "ppt-intake", 0, refs=[asset])
            pending = received["messages"][-1]
            card = pending["artifact"]
            self.assertEqual(card["kind"], "input-choice")
            self.assertEqual(card["summary"], "介绍入库时的双人复核和单据检查。")
            self.assertEqual(card["recommended"], "input-create-microcourse")
            self.assertFalse(received.get("guided_course"))
            writer.assert_not_called()
            confirmed = self.send("制作微课", "ppt-confirm", received["version"],
                                  action="input-create-microcourse", source=pending["id"])
        model.assert_called_once()
        writer.assert_called_once()
        self.assertEqual(confirmed["stage"], "script")
        self.assertFalse(confirmed["guided_course"]["template_confirmed"])
        self.assertIn(asset, confirmed["refs"])

    def test_explicit_powerpoint_template_adopts_editable_slides_before_script(self):
        from test_template_library import template_pptx

        asset = m.register_asset("入库版式.pptx", template_pptx())["id"]
        route = {"intent": "request", "action": "microcourse"}
        with (patch("conversation.semantic_route", return_value=route) as interpret,
              patch("production.script_draft", return_value={"text": "先核对单据。", "provider": "fixture"}) as writer):
            state = self.send("把这份 PPT 作为模板，制作入库培训微课。", "use-ppt-design", 0, refs=[asset])
        interpret.assert_called_once()
        writer.assert_called_once()
        self.assertEqual(state["stage"], "script")
        course = state["guided_course"]
        self.assertTrue(course["template_confirmed"])
        self.assertEqual(course["template_title"], "入库版式")
        self.assertTrue(any(layer["type"] == "image" for layer in course["template_project"]["scenes"][0]["layers"]))

    def test_known_video_intent_with_a_document_starts_with_material_use(self):
        asset = m.register_asset("入库流程.md", "填写入库单，安排双人复核。".encode())["id"]
        with (patch("conversation.semantic_route", return_value={"intent": "request", "action": "video"}) as interpret,
              patch("production.script_draft") as writer):
            state = self.send("用这份资料制作视频。", "guided-document", 0, refs=[asset])
        interpret.assert_called_once()
        writer.assert_not_called()
        self.assertEqual(state["stage"], "materials")
        self.assertIn(asset, state["refs"])

    def test_request_choice_can_ask_for_a_specific_action(self):
        with patch("providers.capabilities", return_value={"bailian": True}), \
                patch("providers.structured", return_value=("fixture", {"intent": "unclear"})):
            first = self.send("咖啡手冲步骤", "topic-only", 0)
        prompt = first["messages"][-1]
        with patch("providers.capabilities", return_value={"bailian": True}), \
                patch("providers.structured", return_value=("fixture", {"intent": "unclear"})):
            next_state = self.send("执行要求", "choose-request", first["version"],
                                   action="input-request", source=prompt["id"])
        prompt = next_state["messages"][-1]
        self.assertEqual(prompt["artifact"]["input"], "topic-only")

        def write_script(instruction, payload, validate, **options):
            self.assertEqual(payload["brief"], "咖啡手冲步骤")
            return "fixture", validate({"text": "先准备滤纸和滤杯。"})

        with patch("providers.structured", side_effect=write_script):
            result = self.send("写口播稿", "choose-writing", next_state["version"],
                               action="input-write-script", source=prompt["id"])
        self.assertEqual(result["messages"][-1]["artifact"]["script_text"], "先准备滤纸和滤杯。")

    def test_model_can_jump_from_a_selected_timeline_to_only_speech(self):
        original = self.timed_project()
        script = "每个变量都有自己的名字。"
        text = "把这个先留着。新的一段想听听效果：\n" + script
        scope = {"start": 3, "end": 3.8, "tracks": ["captions"], "clip": {"kind": "caption"}}
        runs = []

        def decide(instruction, data, validate, **options):
            runs.append("understand")
            self.assertEqual(data["current_stage"], "edit")
            self.assertTrue(data["has_selected_timeline_range"])
            self.assertEqual(data["request"], text)
            return "fixture", validate({"intent": "request", "action": "speech", "quote": script})

        def make_voice(body, *_args, **_kwargs):
            runs.append("speech")
            self.assertEqual(body, script)
            return {"asset": self.voice, "script_text": body}

        with patch("providers.capabilities", return_value={"bailian": True}), \
                patch("providers.structured", side_effect=decide), \
                patch("production.synthesize_narration", side_effect=make_voice), \
                patch("production.storyboard") as board:
            result = self.send(text, "route-back-to-voice", 0, scope=scope)
        self.assertEqual(runs, ["understand", "speech"])
        self.assertEqual(result["messages"][-1]["artifact"]["kind"], "speech")
        self.assertEqual(result["stage"], "edit")
        self.assertEqual(m.read_json(flow.timeline_path(self.video["id"])), original)
        board.assert_not_called()

    def test_model_uncertainty_stops_an_apparent_video_request_until_selection(self):
        text = "我想做一个介绍咖啡豆产地的视频。"
        with patch("providers.capabilities", return_value={"bailian": True}), \
                patch("providers.structured", return_value=("fixture", {"intent": "unclear", "action": "answer"})) as decide, \
                patch("production.synthesize_narration") as voice, patch("production.storyboard") as board:
            result = self.send(text, "route-needs-confirmation", 0)
        decide.assert_called_once()
        self.assertEqual(result["messages"][-1]["artifact"]["kind"], "input-choice")
        self.assertEqual(result["stage"], "script")
        voice.assert_not_called()
        board.assert_not_called()

    def test_contextual_question_displays_only_relevant_choices(self):
        self.timed_project()

        def route(_system, payload, validate, **_options):
            self.assertEqual((payload["timeline"]["start"], payload["timeline"]["end"]), (0, 5))
            return "fixture", validate({"intent": "unclear", "question": "你想转写配音，还是补写旁白稿？",
                                       "options": ["input-make-captions", "input-write-script", "render-now"]})

        with patch("providers.capabilities", return_value={"bailian": True}), patch("providers.structured", side_effect=route):
            result = self.send("处理一下声音那一块", "contextual-card", 0)
        card = result["messages"][-1]["artifact"]
        self.assertEqual(card["question"], "你想转写配音，还是补写旁白稿？")
        self.assertEqual([row["action"] for row in card["options"]], ["input-make-captions", "input-write-script"])

    def test_picture_narration_waits_for_voice_choice_then_generates_requested_outputs(self):
        original = self.timed_project()
        script = "先看这里的关键步骤。"
        options = [{"id": "longanhuan_v3.1", "label": "龙安欢"}, {"id": "anmingyuan_v3.1", "label": "安明远"}]
        timing = {"duration": 2, "cues": [{"start": 0, "end": 2, "text": script}], "source": "script"}
        order = []

        def route(_system, payload, validate, **_options):
            order.append("intent")
            self.assertEqual(payload["timeline"]["end"], 5)
            return "fixture", validate({"intent": "request", "action": "speech-captions", "narration_source": "timeline"})

        def write(state, *_args, **_kwargs):
            order.append("script")
            self.assertIn("5 秒", state["brief"])
            return {"text": script, "provider": "fixture"}

        def speak(body, *_args, voice, **_kwargs):
            order.append("speech")
            self.assertEqual((body, voice), (script, "anmingyuan_v3.1"))
            return {"asset": self.voice, "script_text": body, "voice_id": voice}

        with patch("providers.capabilities", return_value={"bailian": True}), \
                patch("providers.structured", side_effect=route), patch("providers.voice_options", return_value=options), \
                patch("production.script_draft", side_effect=write), patch("production.synthesize_narration", side_effect=speak), \
                patch("production.draft_timing", return_value=timing) as subtitles, patch("production.storyboard") as board:
            started = self.send("给当前画面生成一段旁白和字幕", "picture-narration", 0)
            choice = started["messages"][-1]
            self.assertEqual(choice["artifact"]["kind"], "voice-choice")
            self.assertEqual(order, ["intent", "script"])
            finished = self.send("安明远", "voice-choice", started["version"],
                                 action="voice-pick", source=choice["id"], voice="anmingyuan_v3.1")
            self.assertEqual(finished["messages"][-2]["artifact"]["voice_id"], "anmingyuan_v3.1")
            self.assertEqual(finished["messages"][-1]["artifact"]["timing"], timing)
            self.assertEqual(order, ["intent", "script", "speech"])
            subtitles.assert_called_once()
            board.assert_not_called()
        self.assertEqual(m.read_json(flow.timeline_path(self.video["id"])), original)

    def test_default_project_uses_the_company_spelling_in_current_and_existing_data(self):
        self.assertEqual(flow.folder_info(flow.DEFAULT)["name"], "淘课微课")
        old = {"id": flow.DEFAULT, "name": "淘客微课", "assets": [self.voice]}
        m.save_json(flow.folder_path(flow.DEFAULT), old)
        self.assertEqual(flow.list_folders()[flow.DEFAULT], {**old, "name": "淘课微课"})
        self.assertEqual(flow.overview()[0]["name"], "淘课微课")
        m.save_json(flow.folder_path(flow.DEFAULT), {**old, "name": "自己改过的项目名"})
        self.assertEqual(flow.list_folders()[flow.DEFAULT]["name"], "自己改过的项目名")

    def test_chat_images_use_the_requested_type_and_wait_for_library_confirmation(self):
        with patch("providers.role_image", side_effect=[("人物.png", self.image()), ("场景.png", self.image("#259ca0"))]) as create:
            first = self.send("你帮我生成一些资产", "image-type", 0)
            self.assertEqual(first["messages"][-1]["pending"], "image-clarify")
            create.assert_not_called()
            character = self.send("人物资产，我想做一个 Python 讲解视频", "create-role", first["version"])
            candidate = character["messages"][-1]
            person = candidate["artifact"]["asset"]
            self.assertEqual(candidate["artifact"]["category"], "image-character")
            self.assertEqual(character["stage"], "script")
            self.assertNotIn(person, team_assets.personal_library(m.asset_index()))
            self.assertFalse(flow.scoped_index(flow.DEFAULT, m.asset_index())[person]["reusable"])

            scene = self.send("根据刚才的人物资产生成场景图，在电脑前演示 Python", "create-scene", character["version"])
            scene_result = scene["messages"][-1]
            artwork = scene_result["artifact"]["asset"]
            self.assertEqual(scene_result["artifact"]["reference"], person)
            self.assertEqual(create.call_args.args[1], m.find_asset(person)["path"])
            self.assertNotIn(artwork, team_assets.personal_library(m.asset_index()))

            keep = self.send("仅留在对话", "keep-scene", scene["version"], action="keep-image", source=scene_result["id"])
            self.assertFalse(keep["messages"][-1]["artifact"]["stored"])
            self.assertNotIn(artwork, team_assets.personal_library(m.asset_index()))
            saved = self.send("加入资产库", "save-character", keep["version"], action="save-image", source=candidate["id"])
            self.assertTrue(saved["messages"][-1]["artifact"]["stored"])
            personal = team_assets.personal_library(m.asset_index())
            self.assertTrue(personal[person]["role_id"])
            self.assertTrue(personal[person]["tags"])
            self.assertNotIn(artwork, personal)
            self.assertEqual(create.call_count, 2)

    def test_scene_chooses_the_numbered_person_from_the_latest_candidates(self):
        with patch("providers.role_image", side_effect=[("1.png", self.image()), ("2.png", self.image("#24aa88")),
                                                       ("3.png", self.image("#9b8050"))]) as create:
            state = self.send("画两个角色素材，用于讲解 Python", "two-roles", 0)
            candidates = [row for row in state["messages"] if row.get("artifact", {}).get("kind") == "image-draft"]
            self.assertEqual(len(candidates), 2)
            requested = self.send("根据人物资产生成办公室场景图", "which-role", state["version"])
            self.assertEqual(requested["messages"][-1]["pending"], "image-scene")
            scene = self.send("第 2 张", "select-portrait", requested["version"])
            expected = candidates[1]["artifact"]["asset"]
            self.assertEqual(scene["messages"][-1]["artifact"]["reference"], expected)
            self.assertEqual(create.call_args.args[1], m.find_asset(expected)["path"])

    def test_deleted_conversation_leaves_the_lists_and_can_restore_its_history(self):
        before = self.send("口播稿：欢迎来到淘课。", "first-message", 0)
        video = self.video["id"]
        timeline = m.read_json(flow.timeline_path(video))
        args = {"id": video, "folder": flow.DEFAULT}
        for _ in range(2):
            self.assertTrue(server.StudioHandler.mutate(None, "/api/conversation-delete", args)["deleted"])
        overview = flow.overview(include_deleted=True)[0]
        self.assertFalse(overview["videos"])
        self.assertEqual(overview["deleted"][0]["id"], video)
        self.assertEqual(m.read_json(flow.deleted_timeline_path(video)), timeline)
        self.assertEqual(server.list_projects(), [])
        with self.assertRaisesRegex(ValueError, "这条对话已删除"):
            self.send("继续", "after-delete", before["version"])
        with self.assertRaisesRegex(ValueError, "不属于当前项目"):
            server.StudioHandler.mutate(None, "/api/conversation-restore", {**args, "folder": "other"})
        self.assertFalse(server.StudioHandler.mutate(None, "/api/conversation-restore", args)["deleted"])
        self.assertEqual(flow.overview()[0]["videos"][0]["id"], video)
        self.assertEqual(flow.read_state(video)["messages"], before["messages"])
        self.assertEqual(m.read_json(flow.timeline_path(video)), timeline)

    def test_delete_waits_for_a_conversation_that_is_processing(self):
        video = self.video["id"]
        with patch.dict(server.ACTIVE_STEPS, {(m.data_dir(), video): {"channel": "chat"}}):
            with self.assertRaisesRegex(ValueError, "处理完当前任务"):
                server.StudioHandler.mutate(None, "/api/conversation-delete", {"id": video})
        self.assertTrue(flow.timeline_path(video).is_file())

    def timed_project(self):
        index = m.asset_index()
        project = m.normalize_project({"scenes": [{"id": "opening", "duration": 5}],
          "audio": [{"id": "narration", "asset": self.voice, "start": .5, "end": 2.5, "locked": True}],
          "captions_locked": True, "captions": [{"start": 0, "end": .5, "text": "开头"},
              {"start": 3, "end": 3.8, "text": "重点", "words": [{"start": 3.2, "text": "重点"}]}]}, index)
        m.save_json(flow.timeline_path(self.video["id"]), project)
        m.save_json(flow.meta_path(self.video["id"]), {**self.video, "stage": "edit"})
        return project

    def test_copilot_continuous_title_preview_commit_undo(self):
        scenes = [{"id": "scene-"+str(i), "duration": 2, "scene_group": "sequence" if i < 2 else "next",
                   "layers": [{"id":"head-"+str(i), "type":"text", "text":"标题 "+str(i),
                               "name":"镜头主标题", "template_field":"title"}]} for i in range(3)]
        project = m.normalize_project({"name":"试片", "ratio":"16:9", "scenes":scenes}, {})
        path = flow.timeline_path(self.video["id"])
        m.save_json(path, project)
        m.save_json(flow.meta_path(self.video["id"]), {**self.video, "stage":"timing"})
        with patch("conversation.semantic_route", side_effect=AssertionError("不需要重新规划")):
            state = self.send("先预览，把这组镜头的标题改成绿色", "continuous-preview", 0,
                              chat_channel="editor", frame={"time":2.1})
            self.assertEqual(state["messages"][-1]["artifact"]["kind"], "video-edit")
            self.assertEqual(m.read_json(path), project)
            state = self.send("把这组镜头的标题改成绿色", "continuous-change", state["version"],
                              chat_channel="editor", frame={"time":2.1})
            self.assertEqual(state["messages"][-1]["artifact"]["kind"], "applied-edit")
            actual = m.read_json(path)["scenes"]
            self.assertEqual(actual[2], project["scenes"][2])
            for s in actual[:2]:
                self.assertEqual(s["layers"][0]["changes"][-1]["fields"]["color"], "#28975D")
            self.send("撤销", "continuous-undo", state["version"], chat_channel="editor")
            self.assertEqual(m.read_json(path), project)
            self.assertEqual(flow.read_state(self.video["id"])["stage"], "timing")

    def test_copilot_merges_selected_subtitle_at_any_review_stage_without_export(self):
        project = self.timed_project()
        project["scenes"][0]["layers"] = [{"id": "edited-title", "type": "text", "name": "标题", "text": "最新标题"}]
        project["captions"] = [
            {"start": 0, "end": .5, "text": "销售", "words": [{"start": .1, "text": "销售"}],
             "position": {"x": 940, "y": 902}},
            {"start": .5, "end": 1, "text": "流程", "words": [{"start": .5, "text": "流程"}]},
            *project["captions"][1:],
        ]
        project = m.normalize_project(project, m.asset_index())
        m.save_json(flow.timeline_path(self.video["id"]), project)
        m.save_json(flow.meta_path(self.video["id"]), {**self.video, "stage": "timing"})
        scope = {"start": 0, "end": .5, "tracks": ["captions"], "clip": {"kind": "caption"}}
        media = Mock()
        with patch("conversation.semantic_route", side_effect=AssertionError("字幕编辑无需意图模型")):
            state = server.chat_turn({"id": self.video["id"], "text": "把这条和下一条合并，不用重新渲染",
                                      "request_id": "live-caption", "version": 0, "chat_channel": "editor",
                                      "scope": scope, "frame": {"time": .1}}, flow.DEFAULT, media)["state"]
            self.assertEqual(state["messages"][-1]["artifact"]["kind"], "applied-edit")
            actual = m.read_json(flow.timeline_path(self.video["id"]))
            first, second, last = project["captions"]
            self.assertEqual(actual, {**project, "captions": [
                {**first, "end": 1, "text": "销售流程", "words": first["words"] + second["words"]}, last]})
            state = self.send("撤销", "undo-live-caption", state["version"], chat_channel="editor")
            self.assertEqual(m.read_json(flow.timeline_path(self.video["id"])), project)
            state = self.send("合并第 1 条和第 2 条字幕", "caption-after-title", state["version"], chat_channel="editor",
                              scope={"start": 0, "end": 5, "tracks": ["layer:edited-title"]},
                              frame={"time": 1, "track": "layer:edited-title"})
            self.assertEqual(state["messages"][-1]["artifact"]["kind"], "applied-edit")
            self.assertEqual(m.read_json(flow.timeline_path(self.video["id"])), actual)
        self.assertEqual(flow.read_state(self.video["id"])["stage"], "timing")
        media.export.assert_not_called()

    def test_copilot_caption_choices_keep_original_target_and_detect_timeline_changes(self):
        project = self.timed_project()
        project["captions"][1]["text"] = "旧词、旧词"
        project["captions"][1].pop("words")
        path = flow.timeline_path(self.video["id"])
        m.save_json(path, project)
        request = "把当前这条字幕里的「旧词」改成「新词」"
        with patch("conversation.semantic_route", side_effect=AssertionError("字幕编辑无需意图模型")):
            state = self.send(request, "scope-caption-options", 0, chat_channel="editor", frame={"time": 3.4})
            card = state["messages"][-1]
            self.assertEqual(card["artifact"]["kind"], "caption-choices")
            self.assertEqual(len(card["artifact"]["options"]), 2)
            self.assertEqual(m.read_json(path), project)
            state = self.send("第 2 处", "apply-caption-option", state["version"], chat_channel="editor",
                              action="caption-pick", source=card["id"], frame={"time": .3})
            self.assertEqual(state["messages"][-1]["artifact"]["kind"], "applied-edit")
            self.assertEqual([row["text"] for row in m.read_json(path)["captions"]], ["开头", "旧词、新词"])
            state = self.send("撤销", "undo-caption-option", state["version"], chat_channel="editor")
            state = self.send(request, "stale-caption-options", state["version"], chat_channel="editor",
                              frame={"time": 3.4})
            card = state["messages"][-1]
            newer = {**project, "caption_position": {"x": 960, "y": 930}}
            m.save_json(path, newer)
            state = self.send("第 1 处", "reject-stale-option", state["version"], chat_channel="editor",
                              action="caption-pick", source=card["id"])
        self.assertTrue(state["messages"][-1]["error"])
        self.assertEqual(m.read_json(path), newer)

    def test_copilot_uses_playhead_for_current_shot_and_respects_preview(self):
        original = m.normalize_project({"scenes": [
            {"id": "intro", "name": "开头", "duration": 3, "layers": [
                {"id": "intro-title", "name": "标题", "type": "text", "text": "第一镜标题"}]},
            {"id": "current", "name": "讲解", "start": 4, "duration": 3, "layers": [
                {"id": "current-title", "name": "标题", "type": "text", "text": "原来的标题"},
                {"id": "current-note", "name": "说明", "type": "text", "text": "正文"}]},
        ]}, {})
        path = flow.timeline_path(self.video["id"])
        m.save_json(path, original)
        with patch("conversation.semantic_route", side_effect=AssertionError("明确限定当前镜头")):
            state = self.send("把当前镜头的标题改成「测试」", "current-gap", 0,
                              chat_channel="editor", frame={"time": 3.3})
            self.assertTrue(state["messages"][-1]["error"])
            self.assertEqual(m.read_json(path), original)
            state = self.send("把这一镜的标题改成「新标题」，先预览", "current-title-preview", state["version"],
                              chat_channel="editor", frame={"time": 5})
            self.assertEqual(state["messages"][-1]["artifact"]["kind"], "video-edit")
            self.assertEqual(m.read_json(path), original)
            state = self.send("把这一镜的标题改成「第 1 镜：删除旧稿」", "current-title-edit", state["version"],
                              chat_channel="editor", frame={"time": 5},
                              scope={"start": 1, "end": 2, "tracks": ["captions"]})
        self.assertEqual(state["messages"][-1]["artifact"]["kind"], "applied-edit")
        self.assertEqual(state["messages"][-1]["artifact"]["visual"]["at"], 5)
        actual = m.read_json(path)
        self.assertEqual(actual["scenes"][1]["layers"][0].pop("changes"),
                         [{"start": 0, "end": 3, "fields": {"text": "第 1 镜：删除旧稿"}}])
        self.assertEqual(actual, original)

    def test_selected_caption_moves_by_seconds_and_preserves_word_timing(self):
        original = self.timed_project()
        scope = {"start": 3, "end": 3.8, "tracks": ["captions"], "clip": {"kind": "caption"}}
        with patch("providers.structured", side_effect=AssertionError("调时不需要模型")):
            result = self.send("往前2s", "shift-caption", 0, scope=scope)
        proposal = result["messages"][-1]["artifact"]
        self.assertEqual(proposal["selection"]["start"], 1)
        self.assertEqual(proposal["project"]["captions"], [original["captions"][0],
            {"start": 1, "end": 1.8, "text": "重点", "words": [{"start": 1.2, "text": "重点"}]}])
        self.assertEqual(proposal["project"]["audio"], original["audio"])
        self.assertEqual(m.read_json(flow.timeline_path(self.video["id"])), original)

    def test_selected_picture_moves_without_shifting_other_tracks(self):
        source = self.timed_project()
        source["scenes"].append({"id": "ending", "duration": 3})
        original = m.normalize_project(source, m.asset_index())
        m.save_json(flow.timeline_path(self.video["id"]), original)
        scope = {"start": 0, "end": 5, "clip": {"kind": "shot", "id": "opening"}}
        result = self.send("延后两秒", "shift-picture", 0, scope=scope)
        proposal = result["messages"][-1]["artifact"]["project"]
        self.assertEqual([shot["start"] for shot in proposal["scenes"]], [2, 5])
        self.assertEqual(proposal["canvas_duration"], 8)
        self.assertEqual(proposal["audio"], original["audio"])
        self.assertEqual(proposal["captions"], original["captions"])
        self.assertEqual(m.read_json(flow.timeline_path(self.video["id"])), original)

    def test_selected_locked_narration_can_shift_and_trim_at_video_start(self):
        original = self.timed_project()
        scope = {"start": .5, "end": 2.5, "tracks": ["audio:narration"], "clip": {"kind": "audio", "id": "narration"}}
        result = self.send("提前一秒", "shift-voice", 0, scope=scope)
        proposal = result["messages"][-1]["artifact"]
        clip = proposal["project"]["audio"][0]
        self.assertEqual((clip["start"], clip["end"], clip["offset"], clip["locked"]), (0, 1.5, .5, True))
        self.assertEqual(proposal["project"]["captions"], original["captions"])

    def test_exact_clip_selection_accepts_frame_timecodes_and_rejects_overlap(self):
        self.timed_project()
        scope = {"start": 3, "end": 3.8, "tracks": ["captions"], "clip": {"kind": "caption"}}
        result = self.send("移到 00:00:01:15", "seek-caption", 0, scope=scope)
        proposal = result["messages"][-1]["artifact"]
        self.assertEqual(proposal["project"]["captions"][1]["start"], 1.5)
        error = self.send("移到 00:00:00:10", "overlapping-caption", result["version"], scope=scope)
        self.assertTrue(error["messages"][-1]["error"])
        self.assertIn("已有字幕", error["messages"][-1]["text"])

    def visual_project(self):
        project = m.normalize_project({"scenes": [{"name": "开场", "duration": 3, "layers": [
            {"id": "intro-card", "type": "shape", "name": "卡片", "color": "#889999"}]},
            {"name": "工作步骤", "duration": 4, "layers": [
                {"id": "left-card", "type": "shape", "name": "任务卡", "x": 240, "color": "#556677"},
                {"id": "right-card", "type": "shape", "name": "标准卡", "x": 1000, "color": "#669988"}]}]}, {})
        m.save_json(flow.timeline_path(self.video["id"]), project)
        m.save_json(flow.meta_path(self.video["id"]), {**self.video, "stage": "edit"})
        return project

    def test_copilot_direct_color_is_scoped_immediate_and_undoable(self):
        original = self.visual_project()
        frame = {"time": 4, "track": "layer:right-card"}
        scope = {"start": 3.5, "end": 5, "tracks": ["layer:right-card"]}
        with patch("conversation.semantic_route", side_effect=AssertionError), patch("providers.analyze_images", side_effect=AssertionError):
            state = self.send("把那个地方改成绿色", "green", 0, frame=frame, scope=scope, chat_channel="editor")
        artifact = state["messages"][-1]["artifact"]
        self.assertEqual(artifact["kind"], "applied-edit")
        self.assertEqual(artifact["selection"], scope)
        saved = m.read_json(flow.timeline_path(self.video["id"]))
        self.assertEqual(saved["scenes"][1]["layers"][1].pop("changes"),
                         [{"start": .5, "end": 2, "fields": {"color": "#28975D"}}])
        self.assertEqual(saved, original)
        state = self.send("撤销", "undo-color", state["version"], chat_channel="editor")
        self.assertEqual(m.read_json(flow.timeline_path(self.video["id"])), original)
        state = self.send("改成绿色，先预览", "preview-color", state["version"], frame=frame, chat_channel="editor")
        self.assertEqual(state["messages"][-1]["artifact"]["kind"], "video-edit")
        self.assertEqual(m.read_json(flow.timeline_path(self.video["id"])), original)

    def test_copilot_box_tint_does_not_replace_media_or_adjacent_shots(self):
        original = self.visual_project()
        area = {"shot": original["scenes"][1]["id"], "x": 170, "y": 106, "w": 650, "h": 410}
        scope = {"start": 3.5, "end": 5.5, "tracks": ["main"], "area": area}
        with self.assertRaises(ValueError):
            self.send("改成绿色", "outside-canvas", 0, scope={**scope, "area": {**area, "x": 1880}})
        with self.assertRaises(ValueError):
            self.send("改成绿色", "invalid-track", 0, scope={**scope, "tracks": ["layer:right-card"]})
        state = self.send("改成绿色", "wrong-shot", 0, scope={**scope, "area": {**area, "shot": "missing"}})
        self.assertEqual(m.read_json(flow.timeline_path(self.video["id"])), original)
        state = self.send("把这里改成绿色", "tint", state["version"], scope=scope, frame={"time": 4})
        self.assertEqual(state["messages"][-1]["artifact"]["kind"], "applied-edit")
        saved = m.read_json(flow.timeline_path(self.video["id"]))
        patch_area = {k: v for k, v in area.items() if k != "shot"}
        self.assertEqual(saved["scenes"][1].pop("changes"), [{"start": .5, "end": 2.5,
                         "fields": {"region_tint": {**patch_area, "color": "#28975D"}}}])
        self.assertEqual(saved, original)

    def test_selected_caption_color_is_not_a_text_replacement(self):
        original = self.visual_project()
        original["captions"] = [{"start": 3, "end": 4, "text": "课件"}, {"start": 4, "end": 6, "text": "旁白"}]
        m.save_json(flow.timeline_path(self.video["id"]), original)
        scope = {"start": 4, "end": 6, "clip": {"kind": "caption"}, "tracks": ["captions"]}
        state = self.send("改成绿色", "cue-color", 0, scope=scope, frame={"time": 4.5})
        self.assertEqual(state["messages"][-1]["artifact"]["kind"], "applied-edit")
        saved = m.read_json(flow.timeline_path(self.video["id"]))
        self.assertEqual(saved["captions"], original["captions"])
        self.assertEqual(saved["scenes"][1]["changes"], [{"start": 1, "end": 3,
                         "fields": {"caption_style": {"color": "#28975D"}}}])

    def test_screenshot_color_respects_current_shot_and_requires_unique_evidence(self):
        original = self.visual_project()
        image = m.register_asset("截图.png", self.image())["id"]
        region = {"x": 1020, "y": 130, "w": 145, "h": 90}
        marked = {"cue": "mark", "evidence": "右上角的方框", "canvas_visible": True, "region": region}
        replies = [{**marked, "region": {**region, "x": -1}}, {**marked, "cue": "crop"},
                   {**marked, "alternatives": ["layer:left-card", "layer:right-card"]}, marked]
        state = {"version": 0}
        for i, result in enumerate(replies):
            with patch("providers.analyze_images", return_value=("test", result)) as vision:
                state = self.send("把截图中标记的位置改成绿色，不用重新渲染", "region-" + str(i), state["version"],
                                  refs=[image], frame={"time": 4}, chat_channel="editor")
            self.assertEqual({item["id"] for item in vision.call_args.args[2]["elements"]},
                             {"layer:left-card", "layer:right-card"})
            if i < 3:
                self.assertEqual(state["messages"][-1]["artifact"]["kind"], "visual-targets")
                self.assertEqual(m.read_json(flow.timeline_path(self.video["id"])), original)
        self.assertEqual(state["messages"][-1]["artifact"]["kind"], "applied-edit")
        saved = m.read_json(flow.timeline_path(self.video["id"]))
        self.assertEqual(saved["scenes"][1].pop("changes"), [{"start": 0, "end": 4,
                         "fields": {"region_tint": {**region, "color": "#28975D"}}}])
        self.assertEqual(saved, original)

    def test_picked_group_preserves_text_and_respects_locks(self):
        original = self.visual_project()
        shot = original["scenes"][1]
        shot["groups"] = [{"id": "card", "name": "整张卡片"}]
        shot["layers"][0]["group"] = "card"
        shot["layers"].append({"group": "card", "id": "heading", "type": "text", "text": "标题", "color": "#FFFFFF"})
        original = m.normalize_project(original, {})
        m.save_json(flow.timeline_path(self.video["id"]), original)
        frame = {"time": 4, "track": "group:card"}
        state = self.send("这个组件改成绿色，其他不要改", "group-color", 0, frame=frame)
        saved = m.read_json(flow.timeline_path(self.video["id"]))
        self.assertEqual(saved["scenes"][1]["layers"][0].pop("changes")[0]["fields"], {"color": "#28975D"})
        self.assertEqual(saved, original)
        original["scenes"][1]["groups"][0]["locked"] = True
        m.save_json(flow.timeline_path(self.video["id"]), original)
        state = self.send("改成红色", "locked-group", state["version"], frame=frame)
        self.assertIn("锁定", state["messages"][-1]["text"])
        self.assertEqual(m.read_json(flow.timeline_path(self.video["id"])), original)

    def test_attached_screenshot_changes_only_the_marked_layer_and_can_be_undone(self):
        original = self.visual_project()
        asset = m.register_asset("红圈截图.png", self.image())["id"]

        def locate(frames, instruction, prompt, **options):
            self.assertTrue(frames[0][1].startswith(b"\xff\xd8"))
            self.assertEqual({item["id"] for item in prompt["elements"]},
                             {"layer:intro-card", "layer:left-card", "layer:right-card"})
            return "bailian", {"target": "layer:right-card", "cue": "mark", "evidence": "右侧的标准卡", "alternatives": []}

        with patch("providers.analyze_images", side_effect=locate) as provider:
            response = self.send("把图里这个改成菱形并换成蓝色，其他不用改", "screenshot-edit", 0, refs=[asset])
            provider.assert_called_once()
        reply = response["messages"][-1]
        self.assertIn("第 2 镜 · 标准卡", reply["text"])
        self.assertEqual(reply["artifact"]["kind"], "applied-edit")
        self.assertEqual(reply["artifact"]["selection"]["tracks"], ["layer:right-card"])
        saved = m.read_json(flow.timeline_path(self.video["id"]))
        left, right = saved["scenes"][1]["layers"]
        self.assertEqual(left, original["scenes"][1]["layers"][0])
        self.assertEqual(right["changes"], [{"start": 0, "end": 4, "fields": {"shape": "diamond", "color": "#2563EB"}}])
        self.assertEqual(saved["scenes"][0], original["scenes"][0])
        self.send("撤销", "undo-screenshot-edit", response["version"])
        self.assertEqual(m.read_json(flow.timeline_path(self.video["id"])), original)

    def test_guess_outside_checkbox_scope_needs_a_click_and_frame_selection_needs_no_model(self):
        self.visual_project()
        asset = m.register_asset("选区截图.png", self.image())["id"]
        scope = {"start": 3, "end": 7, "tracks": ["main", "layer:right-card"]}

        def locate(frames, instruction, prompt, **options):
            self.assertEqual([item["id"] for item in prompt["elements"]], ["layer:right-card"])
            return "bailian", {"target": "layer:left-card", "cue": "mark", "evidence": "图中左侧", "alternatives": []}

        with patch("providers.analyze_images", side_effect=locate) as provider:
            response = self.send("把截图里这个改成红色", "screenshot-candidates", 0, refs=[asset], scope=scope)
            provider.assert_called_once()
        reply = response["messages"][-1]
        card = reply["artifact"]
        self.assertEqual(card["kind"], "visual-targets")
        self.assertEqual([item["id"] for item in card["choices"]], ["layer:right-card"])
        with patch("providers.analyze_images") as provider:
            response = self.send("把截图里这个改成红色", "choose-candidate", response["version"], refs=[asset],
                                 action="visual-edit", source=reply["id"], scope=card["choices"][0]["scope"])
            provider.assert_not_called()
        self.assertEqual(response["messages"][-1]["artifact"]["kind"], "applied-edit")
        saved = m.read_json(flow.timeline_path(self.video["id"]))
        self.assertEqual(saved["scenes"][1]["layers"][1]["changes"][0]["fields"], {"color": "#E53935"})
        self.assertNotIn("changes", saved["scenes"][1]["layers"][0])

    def test_copilot_treats_screenshot_feedback_as_an_edit_to_the_identified_group(self):
        original = self.visual_project()
        shot = original["scenes"][1]
        shot["groups"] = [{"id": "request-card", "name": "任务组件"}]
        shot["layers"][0]["group"] = "request-card"
        shot["layers"].append({"id": "request-title", "name": "卡片说明", "type": "text",
                               "text": "提交任务", "group": "request-card"})
        original = m.normalize_project(original, {})
        m.save_json(flow.timeline_path(self.video["id"]), original)
        image = m.register_asset("当前画面的截图.png", self.image())["id"]
        scope = {"start": 3, "end": 7, "tracks": ["main"], "clip": {"kind": "shot", "id": shot["id"]}}

        def locate(_frames, _instruction, prompt, **_options):
            self.assertEqual(prompt["request"], "那个组件不好看。")
            self.assertIn("group:request-card", {item["id"] for item in prompt["elements"]})
            return "fixture", {"target": "group:request-card", "cue": "crop", "evidence": "截取了任务组件"}

        def plan(_instruction, data, validate, **_options):
            self.assertEqual({item["id"] for item in data["targets"]},
                             {"request-card", "left-card", "request-title"})
            return "fixture", validate({"operations": [
                {"target": "left-card", "fields": {"color": "#244B68"}},
                {"target": "request-title", "fields": {"size": 60}},
            ]})

        with (patch("providers.analyze_images", side_effect=locate),
              patch("providers.structured", side_effect=plan),
              patch("conversation.semantic_route", side_effect=AssertionError("明确的截图反馈应先定位组件"))):
            response = self.send("那个组件不好看。", "polish-component", 0, refs=[image], scope=scope,
                                 frame={"time": 4}, chat_channel="editor")
        artifact = response["messages"][-1]["artifact"]
        self.assertEqual(artifact["kind"], "applied-edit")
        self.assertEqual(artifact["visual"]["label"], "第 2 镜 · 任务组件")
        saved = m.read_json(flow.timeline_path(self.video["id"]))
        self.assertEqual(saved["scenes"][0], original["scenes"][0])
        self.assertEqual(saved["scenes"][1]["layers"][1], original["scenes"][1]["layers"][1])
        self.assertEqual(saved["scenes"][1]["layers"][0]["changes"][0]["fields"], {"color": "#244B68"})
        self.assertEqual(saved["scenes"][1]["layers"][2]["changes"][0]["fields"], {"size": 60})

        def outside(_instruction, _data, validate, **_options):
            return "fixture", validate({"operations": [{"target": "right-card", "fields": {"color": "#E53935"}}]})

        with patch("providers.analyze_images", side_effect=locate), patch("providers.structured", side_effect=outside):
            response = self.send("那个组件不好看。", "outside-component", response["version"], refs=[image],
                                 scope=scope, frame={"time": 4}, chat_channel="editor")
        self.assertTrue(response["messages"][-1]["error"])
        self.assertEqual(m.read_json(flow.timeline_path(self.video["id"])), saved)

    def test_regenerating_or_omitting_a_prepared_image_preserves_the_other_images(self):
        titles = ["错误路径纸带", "taoke-logo", "查证结果", "taoke-logo"]
        assets = {}
        for name, color in zip(titles, ("#33597A", "#E7BC34", "#73AC9C", "#E7BC34")):
            assets[name] = m.register_asset(name + ".png", self.image(color), visual_assets.GENERATED)["id"]
        flow.add_visual_assets(flow.DEFAULT, {asset: {"title": name, "reusable": False}
                                              for name, asset in assets.items()})
        rows = [{"title": name, "role": "", "visual": f"展示{name}"} for name in titles]
        needs = [{"name": name, "role": "", "prompt": row["visual"], "tags": [], "reusable": False}
                 for name, row in zip(titles, rows)]
        media = {"needs": needs, "placements": [{"asset": assets[name], "name": name, "status": "video"} for name in titles],
                 "planning_error": "", "failures": [], "scene_requests": [], "key": visual_assets.plan_key(self.video, rows)}
        m.save_json(flow.meta_path(self.video["id"]), {**self.video, "stage": "roles",
            "guided_course": {"template_confirmed": True, "ratio": "16:9"}, "template": "",
            "drafts": {"roles": {"media": media}, "storyboard": {"shots": rows}}})

        with patch("providers.role_image", return_value=("新版.png", self.image("#725BA7"))) as generate:
            ambiguous = self.send("这张图片不满意，重新生成。", "identify-image", 0)
            card = ambiguous["messages"][-1]
            self.assertEqual(card["artifact"]["kind"], "material-image-targets")
            generate.assert_not_called()
            state = self.send("这张图片不满意，重新生成。", "choose-image", ambiguous["version"],
                              action="regenerate-material-image", source=card["id"], approval=assets["错误路径纸带"])
            generate.assert_called_once()
            latest = state["drafts"]["roles"]["media"]["placements"]
            self.assertNotEqual(latest[0]["asset"], assets["错误路径纸带"])
            self.assertEqual(latest[1:], media["placements"][1:])
            generate.return_value = ("新版.png", self.image("#B26358"))
            state = self.send("重画第3镜的查证结果，改成白底", "change-image-with-chat", state["version"])
            self.assertIn("改成白底", generate.call_args.args[0])
            state = self.send("taokelogo错了，帮我修改。不要生成taokelogo", "omit-logo", state["version"])
            self.assertEqual(generate.call_count, 2)
            selected = state["drafts"]["roles"]["media"]
            self.assertEqual([selected["placements"][i] for i in (1, 3)], [None, None])
            index = flow.scoped_index(flow.DEFAULT, m.asset_index())
            prepared, _ = visual_assets.prepare(state, index, Mock())
            self.assertEqual(prepared["placements"], selected["placements"])
            self.assertFalse(m.in_library(index[prepared["placements"][2]["asset"]]))
            self.assertEqual(generate.call_count, 2)

    def test_selected_text_and_image_layers_can_be_edited_using_everyday_words(self):
        original_asset = m.register_asset("原图.png", self.image())["id"]
        fresh = BytesIO()
        Image.new("RGB", (128, 72), "#DC7643").save(fresh, format="PNG")
        replacement = m.register_asset("替换.png", fresh.getvalue())["id"]
        project = m.normalize_project({"scenes": [{"duration": 4, "layers": [
            {"id": "heading", "type": "text", "text": "课程介绍"},
            {"id": "spot-image", "type": "image", "asset": original_asset}]}]}, m.asset_index())
        m.save_json(flow.timeline_path(self.video["id"]), project)
        m.save_json(flow.meta_path(self.video["id"]), {**self.video, "stage": "edit"})
        with patch("providers.analyze_images") as provider:
            state = self.send("把这行字改成项目进度", "canvas-title", 0, frame={"time": 1, "track": "layer:heading"})
            state = self.send("把这个换成附件里的新图", "canvas-image", state["version"], refs=[replacement],
                              frame={"time": 1, "track": "layer:spot-image"})
            provider.assert_not_called()
        self.assertEqual(state["messages"][-1]["artifact"]["kind"], "applied-edit")
        title, image = m.read_json(flow.timeline_path(self.video["id"]))["scenes"][0]["layers"]
        self.assertEqual(title["changes"][0]["fields"], {"text": "项目进度"})
        self.assertEqual(image["changes"][0]["fields"], {"asset": replacement})

    def test_screenshot_can_identify_an_image_to_replace_with_a_second_attachment(self):
        original = m.register_asset("原图.png", self.image())["id"]
        outputs = []
        for name, color in (("截图.png", "#E53A31"), ("替换.png", "#68ABFF")):
            raw = BytesIO()
            Image.new("RGB", (128, 72), color).save(raw, format="PNG")
            outputs.append(m.register_asset(name, raw.getvalue())["id"])
        screenshot, replacement = outputs
        project = m.normalize_project({"scenes": [{"duration": 4, "layers": [
            {"id": "photo-layer", "name": "待替换的配图", "type": "image", "asset": original}]}]}, m.asset_index())
        m.save_json(flow.timeline_path(self.video["id"]), project)
        m.save_json(flow.meta_path(self.video["id"]), {**self.video, "stage": "edit"})

        def locate(frames, instruction, prompt, **options):
            self.assertEqual([label for label, _ in frames], ["截图.png"])
            return "bailian", {"target": "layer:photo-layer", "cue": "mark", "evidence": "红圈指向配图", "alternatives": []}

        with patch("providers.analyze_images", side_effect=locate):
            state = self.send("把第一张截图圈住的图片换成第二张图", "replace-by-photo", 0, refs=[screenshot, replacement])
        self.assertEqual(state["messages"][-1]["artifact"]["kind"], "applied-edit")
        layer = m.read_json(flow.timeline_path(self.video["id"]))["scenes"][0]["layers"][0]
        self.assertEqual(layer["changes"][0]["fields"], {"asset": replacement})

    def test_exact_text_goes_straight_to_a_single_tts_call(self):
        script = "大家好，先确认任务。\n再选合适的工具。"
        text = "把这段口播稿直接生成语音：\n" + script
        voice = {"asset": self.voice, "script_text": script}
        with patch("production.synthesize_narration", return_value=voice) as tts, patch("providers.structured") as model:
            result = self.send(text, "request-a", 0)
            replay = self.send(text, "request-a", 0)
        self.assertEqual(result, replay)
        self.assertEqual(result["stage"], "script")
        self.assertEqual(result["messages"][1]["artifact"], {"kind": "speech", **voice})
        self.assertEqual(len(result["messages"]), 2)
        self.assertEqual(tts.call_args.args[0], script)
        tts.assert_called_once()
        model.assert_not_called()

    def test_reading_request_can_receive_the_manuscript_in_a_later_message(self):
        with patch("production.synthesize_narration", return_value={"asset": self.voice, "script_text": "你好"}) as tts:
            waiting = self.send("帮我生成语音", "request-b", 0)
            self.assertEqual(waiting["messages"][-1]["pending"], "speech")
            self.send("你好", "request-c", waiting["version"])
        self.assertEqual(tts.call_args.args[0], "你好")

    def test_manuscript_can_be_sent_first_and_read_on_request(self):
        script = "先给变量一个名字。"
        with patch("production.synthesize_narration", return_value={"asset": self.voice, "script_text": script}) as tts:
            supplied = self.send("这是我的口播稿：\n" + script, "request-d", 0)
            self.assertEqual(supplied["messages"][-1]["artifact"]["kind"], "script")
            tts.assert_not_called()
            self.send("用刚才那段配音", "request-e", supplied["version"])
        self.assertEqual(tts.call_args.args[0], script)

    def test_long_session_recalls_the_first_script_after_reopening(self):
        earlier = "跨部门验收规则，提交前保留源文件。"
        first = {"role":"assistant","id":"draft-first","text":"已收到口播稿。",
                 "artifact":{"kind":"script","script_text":earlier}}
        chat = [{"role":"user","id":"older-pref","text":"以后字幕都固定用白色。"},first]
        for i in range(20):
            chat.extend([
                {"role":"user","id":f"chat-user-{i}","text":f"讨论第 {i} 个无关的问题"},
                {"role":"assistant","id":f"chat-reply-{i}","text":"讨论完成。","reply_to":f"chat-user-{i}"},
            ])
        chat.append({"role":"assistant","id":"draft-last","text":"已收到新口播稿。",
                     "artifact":{"kind":"script","script_text":"与验收无关的另一份稿。"}})
        m.save_json(flow.meta_path(self.video["id"]),{**self.video,"messages":chat})
        with patch("production.synthesize_narration", return_value={"asset":self.voice,"script_text":earlier}) as tts:
            saved = self.send("用第一版口播稿配音", "first-voice", 0)
        self.assertEqual(tts.call_args.args[0],earlier)
        self.assertGreater(saved["memory_view"]["compacted"],20)
        self.assertEqual(saved["messages"][1],first)
        self.assertEqual(saved["memory_view"]["session"][0]["text"],"以后字幕都固定用白色")
        reopened = flow.read_state(self.video["id"])
        recall = session_memory.Recall(reopened,reopened["messages"],{},"之前的跨部门验收规则")
        context = recall.context()
        self.assertTrue(any(row["id"]=="draft-first" for row in context["artifacts"]))
        self.assertLess(len(context["history"]),len(chat))

    def test_memory_stays_in_scope_and_forgetting_removes_it_from_recall(self):
        state = self.send("记住：音色：女声", "session-note", 0)
        state = self.send("记住本项目：模板：深灰母版", "project-note", state["version"])
        state = self.send("查看记忆","show-memory",state["version"])
        self.assertIn("音色：女声",state["messages"][-1]["text"])
        other,_ = flow.create_video(flow.DEFAULT,"本项目另一个对话","16:9",conversation=True)
        views = session_memory.show(other)
        self.assertEqual(views["session"],[])
        self.assertEqual(views["project"][0]["text"],"模板：深灰母版")
        another_folder = flow.add_folder("另一项目")["id"]
        isolated,_ = flow.create_video(another_folder,"另一项目的对话","16:9",conversation=True)
        self.assertEqual(session_memory.show(isolated)["project"],[])
        state = self.send("忘掉记忆："+state["memory_view"]["session"][0]["id"],"forget-note",state["version"])
        stored = flow.read_state(self.video["id"])
        recall = session_memory.Recall(stored,stored["messages"],{},"女声音色")
        self.assertNotIn("女声",str(recall.context()))
        self.assertIn("音色：女声",stored["messages"][0]["text"])

    def test_editor_chat_reopens_with_its_own_messages_memory_and_proposals(self):
        project = self.timed_project()
        main = self.send("记住：主会话偏好竹色", "local-note", 0)
        main = self.send("记住本项目：制作约定纸质插画", "project-note", main["version"])
        side = self.send("记住：剪辑偏好深灰", "local-note", 0, chat_channel="editor")
        side = self.send("记住本项目：剪辑约定顺滑入场", "project-note", side["version"], chat_channel="editor")
        self.assertNotEqual(main["chat_id"], side["chat_id"])
        self.assertEqual([item["text"] for item in side["memory_view"]["session"]], ["剪辑偏好深灰"])
        scope = {"start": 3, "end": 3.8, "tracks": ["captions"], "clip": {"kind": "caption"}}
        side = self.send("往前1s", "editor-caption", side["version"], scope=scope, chat_channel="editor")
        proposal = side["messages"][-1]
        wrong = self.send("应用修改", "wrong-channel", main["version"], action="apply-edit", source=proposal["id"])
        self.assertIn("找不到", wrong["messages"][-1]["text"])
        self.assertEqual(m.read_json(flow.timeline_path(self.video["id"])), project)
        self.send("应用修改", "right-channel", side["version"], action="apply-edit", source=proposal["id"], chat_channel="editor")
        self.assertEqual(m.read_json(flow.timeline_path(self.video["id"]))["captions"][1]["start"], 2)
        editor = flow.read_chat(self.video["id"], "editor")
        original = flow.read_state(self.video["id"])
        for state, own, foreign in ((editor, "剪辑约定顺滑入场", "制作约定纸质插画"),
                                    (original, "制作约定纸质插画", "剪辑约定顺滑入场")):
            context = str(session_memory.Recall(state,state["messages"],{}, "这个项目的样式").context())
            self.assertIn(own, context)
            self.assertNotIn(foreign, context)
        self.assertEqual(editor["messages"][-1]["artifact"]["kind"], "applied-edit")
        self.assertNotIn(proposal["id"], {line["id"] for line in original["messages"]})

    def test_chat_compacts_by_window_cost_and_keeps_earlier_results_retrievable(self):
        state = {**self.video,"chat_channel":"editor"}
        text = "强调跨部门验收规则，提交前保留源文件。"
        history = [{"role":"assistant","id":"original-caption","text":"原稿已收到",
                    "artifact":{"kind":"script","script_text":text}}]
        history.extend({"id":f"context-{i}","role":"user","text":"长资料"*5000} for i in range(9))
        session_memory.checkpoint(state, history)
        memory = state["memory"]["checkpoint"]
        self.assertGreater(memory["count"], 0)
        self.assertEqual(memory["results"]["script"],"original-caption")
        self.assertEqual(history[0]["artifact"]["script_text"],text)
        self.assertTrue(any("跨部门验收" in row["text"] for row in memory["summary"]))
        recall = session_memory.Recall(state,history,{},"用第一版跨部门验收口播稿配音")
        self.assertLessEqual(session_memory.context_cost(recall.context()),
                             session_memory.context_limit() - session_memory.OUTPUT_RESERVE)
        self.assertEqual(recall.named_result("第一版口播稿","speech")["id"],"original-caption")

    def test_large_editor_chat_reopens_with_compaction_and_without_main_history(self):
        video = self.video["id"]
        main_marker = "主对话独有的旁白偏好：稳重语气"
        self.send("记住：" + main_marker, "private-main-note", 0)
        editor = flow.read_chat(video, "editor")
        original = {"role": "assistant", "id": "editor-first-script", "text": "剪辑稿已保存",
                    "artifact": {"kind": "script", "script_text": "验收段落先介绍原件，再标注变更。"}}
        history = [original, *[
            {"role": "user", "id": f"long-editor-{i}", "text": f"剪辑资料 {i}：" + "片段说明" * 3600}
            for i in range(8)]]
        m.save_json(flow.chat_path(video, "editor"), {**editor, "messages": history})
        self.assertGreater(session_memory.context_cost(history), 256_000)

        def classify(instruction, request, validate, **_options):
            self.assertGreater(request["checkpoint_messages"], 0)
            self.assertLessEqual(session_memory.context_cost(request) + session_memory.context_cost(instruction),
                                 session_memory.context_limit() - session_memory.OUTPUT_RESERVE)
            self.assertNotIn(main_marker, str(request))
            self.assertIn(original["id"], {item["id"] for item in request["artifacts"]})
            return "fixture", validate({"intent": "chat", "reply": "按已确认的剪辑稿讲解。"})

        with patch("providers.capabilities", return_value={"bailian": True}), \
                patch("providers.structured", side_effect=classify) as router:
            result = self.send("第一版剪辑稿里的验收段落怎么说？", "recall-from-editor", 0, chat_channel="editor")
        router.assert_called_once()
        self.assertGreater(result["memory_view"]["compacted"], 0)
        reopened = flow.read_chat(video, "editor")
        self.assertEqual(reopened["messages"][0], original)
        self.assertEqual(reopened["messages"][1:-2], history[1:])
        self.assertEqual(flow.read_state(video)["memory"]["notes"][0]["text"], main_marker)

    def test_editor_history_copy_and_restore_keep_the_main_chat_separate(self):
        timeline = self.timed_project()
        main = self.send("记住：主对话独有的讲稿意图", "main-style", 0)
        video = self.video["id"]
        scope = {"start":3,"end":3.8,"tracks":["captions"],"clip":{"kind":"caption"}}
        side = self.send("往前1s", "move-in-editor", 0, scope=scope, chat_channel="editor")
        applied = self.send("应用修改", "apply-in-editor", side["version"], action="apply-edit",
                            source=side["messages"][-1]["id"], chat_channel="editor")["messages"][-1]
        workspaces = collaboration.Collaboration(None, server.LOCK, server.ACTIVE_STEPS)
        data = {"id":video,"number":applied["after_version"],"chat_channel":"editor","message":applied["id"]}
        target = workspaces.write("/api/history-copy",data,None,None)["id"]
        self.assertEqual(flow.read_state(target)["messages"],[])
        self.assertEqual(flow.read_chat(target,"editor")["messages"][-1]["id"],applied["id"])
        restored = workspaces.write("/api/history-restore",{**data,"number":applied["before_version"],
                                                          "latest":applied["after_version"]},None,None)
        self.assertEqual(restored["id"],video)
        self.assertEqual(m.read_json(flow.timeline_path(video)),timeline)
        self.assertEqual(flow.read_state(video)["messages"],main["messages"])
        self.assertIn("已恢复",flow.read_chat(video,"editor")["messages"][-1]["text"])

    def test_team_memory_only_shares_explicit_notes_inside_the_owning_team(self):
        first = m.DATA / "teams" / "training-co" / "first"
        second = m.DATA / "teams" / "training-co" / "second"
        with m.use_account_data(first):
            a,_ = flow.create_video(flow.DEFAULT,"一个视频","16:9",conversation=True)
            editor = flow.read_chat(a["id"], "editor")
            for message, value in (("editor-private","记住：草绿作为试验色"),("team-common","记住团队：线条统一用橙色")):
                session_memory.apply_command(editor,{"id":message,"author":"同事"},
                                             session_memory.memory_command(value))
            b,_ = flow.create_video(flow.add_folder("另一个项目")["id"],"团队另一个视频","16:9",conversation=True)
            views = session_memory.show(flow.read_chat(b["id"],"editor"))
            self.assertEqual(views["team"][0]["author"],"同事")
            self.assertEqual(session_memory.Recall(b,[],{},"线条").notes,["线条统一用橙色"])
            self.assertEqual(views["session"],[])
        for root in (second,m.DATA):
            with m.use_account_data(root):
                self.assertEqual(session_memory.show(a)["team"],[])

    def test_chat_moves_a_linked_beat_and_can_add_or_remove_video_progress(self):
        beat = {"id":"node-two","cue":"验收结果","basis":"cue"}
        original = m.normalize_project({"name":"测试","scenes":[{"id":"intro","duration":3},
            {"id":"a-shot","duration":4,"layers":[
                {"id":"backing","type":"shape","name":"连线二","start":.36,
                 "beat":{**beat, "part":"connector", "offset":-.14},"motion":"reveal"},
                {"id":"caption","type":"text","name":"要点二","text":"验收结果","start":.5,"beat":beat,"motion":"rise"},
                {"id":"other","type":"text","name":"另一个要点","text":"准备材料","start":.1},
            ]}]}, {})
        m.save_json(flow.timeline_path(self.video["id"]),original)
        m.save_json(flow.meta_path(self.video["id"]),{**self.video,"stage":"edit"})
        proposed = self.send("把第2镜的「验收结果」入场调到1.8秒，用0.35秒淡入","beat-proposal",0)
        result = proposed["messages"][-1]["artifact"]
        self.assertEqual(result["kind"],"video-edit")
        self.assertEqual([row["start"] for row in result["project"]["scenes"][1]["layers"]],[1.66,1.8,.1])
        self.assertEqual([row["motion_duration"] for row in result["project"]["scenes"][1]["layers"][:2]],[.35,.35])
        self.assertEqual(m.read_json(flow.timeline_path(self.video["id"])),original)
        applied = self.send("应用修改","apply-beat",proposed["version"],source=proposed["messages"][-1]["id"])
        bar = self.send("给全片加进度条，颜色 #4B996C","bar-proposal",applied["version"])
        self.assertEqual(bar["messages"][-1]["artifact"]["project"]["progress_bar"],{"color":"#4B996C"})
        applied = self.send("应用修改","apply-bar",bar["version"],source=bar["messages"][-1]["id"])
        removed = self.send("去掉成片进度条","remove-bar",applied["version"])
        self.assertNotIn("progress_bar",removed["messages"][-1]["artifact"]["project"])

    def test_chat_can_add_focal_emphasis_to_an_existing_mg_shot(self):
        beat = {"id":"task", "cue":"明确目标", "basis":"word"}
        original = m.normalize_project({"scenes":[{"name":"导入镜头","duration":2},
            {"name":"工作流程","duration":4,"groups":[{"id":"flow","name":"流程"}],"layers":[
                {"type":"shape","group":"flow","name":"底板","theme_role":"panel","beat":beat,"motion":"rise","start":.6},
                {"type":"text","group":"flow","name":"要点","theme_role":"ink","beat":beat,"text":"明确目标","start":.6},
            ]}]}, {})
        path = flow.timeline_path(self.video["id"])
        m.save_json(path, original)
        m.save_json(flow.meta_path(self.video["id"]), {**self.video,"stage":"edit"})
        proposed = self.send("帮我把第2镜的MG动效优化一下","focus-proposal",0)
        result = proposed["messages"][-1]
        self.assertEqual(result["artifact"]["kind"], "video-edit")
        self.assertEqual(m.read_json(path), original)
        self.send("应用这项修改","apply-focus",proposed["version"],action="apply-edit",source=result["id"])
        output = m.read_json(path)
        self.assertEqual(output["scenes"][0], original["scenes"][0])
        panel, text = output["scenes"][1]["layers"]
        self.assertEqual((panel["start"], panel["motion_ease"], panel["beat"]["part"]), (.6, "smooth", "panel"))
        self.assertEqual((text["text"], text["beat"]["part"]), ("明确目标", "label"))

    def test_native_motion_draft_is_reviewed_before_saving_and_reuses_cues_automatically(self):
        draft = self.send("设计一个循环动效：收集反馈、修订方案、再次验证","draft-cycle",0)
        preview = draft["messages"][-1]
        self.assertEqual(preview["artifact"]["kind"],"motion-draft")
        self.assertFalse(any(item["kind"]=="动效" for item in m.asset_index().values()))
        source = preview["artifact"]["project"]["scenes"][0]
        self.assertEqual({item["shape"] for item in source["layers"] if item["type"]=="shape"},{"ring","arc","pill"})
        marker=next(item for item in source["layers"] if item["name"]=="循环节点 1")
        marker["motion"]="flip"
        m.save_json(flow.meta_path(self.video["id"]),draft)
        approved=self.send("确认并存入资产库","approve-cycle",draft["version"],action="save-motion",source=preview["id"])
        stored=approved["messages"][-1]["artifact"]
        self.assertEqual(stored["kind"],"motion-saved")
        index=flow.scoped_index(flow.DEFAULT,m.asset_index())
        self.assertEqual(index[stored["asset"]]["kind"],"动效")
        points=["收集订单","分析需求","回访客户"]
        cues=[{"start":time,"end":time+.22,"text":word} for word,time in zip(points,(.3,1.1,1.7))]
        rows=[{"start":0,"end":2,"anchor":.3,"title":"销售闭环","layout":"cycle","role":"","points":points,
               "point_triggers":points,"spoken":"，".join(points),"cues":cues}]
        assembled=flow.assemble({**self.video,"drafts":{"audio":{"asset":self.voice},
            "timing":{"cues":cues},"storyboard":{"shots":rows},"roles":{"cast":{}}}},{"ratio":"9:16"},{},index)
        shot=assembled["scenes"][0]
        self.assertEqual(shot["groups"][0]["motion_asset"],stored["asset"])
        self.assertEqual([layer["text"] for layer in shot["layers"] if layer.get("beat",{}).get("part")=="label"],points)
        self.assertEqual([layer["start"] for layer in shot["layers"] if layer.get("beat",{}).get("part")=="label"],[.3,1.1,1.7])
        self.assertEqual(next(layer for layer in shot["layers"] if layer["name"]=="循环节点 1")["motion"],"flip")

    def test_named_motion_template_is_previewed_then_inserted_without_an_at_reference(self):
        project = m.normalize_project({"scenes": [{"name": "讲申请条件", "duration": 8}]}, {})
        path = flow.timeline_path(self.video["id"])
        m.save_json(path, project)
        m.save_json(flow.meta_path(self.video["id"]), {**self.video, "stage": "edit"})
        with patch("providers.capabilities", return_value={}):
            draft = self.send("预览分支决策树动效", "motion-template-preview", 0)
            artifact = draft["messages"][-1]["artifact"]
            self.assertEqual(artifact["kind"], "motion-draft")
            self.assertEqual(artifact["asset"], "motion-template-decision-tree")
            self.assertEqual(m.read_json(path), project)
            applied = self.send("给当前镜头插入分支决策树", "motion-template-insert", draft["version"],
                                scope={"start": 1.5, "end": 6.5, "tracks": ["mg"]})
        self.assertEqual(applied["messages"][-1]["artifact"]["kind"], "applied-edit")
        layers = m.read_json(path)["scenes"][0]["layers"]
        self.assertIn("是否满足申请条件？", [layer["text"] for layer in layers])
        self.assertEqual(min(layer["start"] for layer in layers), 1.5)
        self.assertTrue(any(layer.get("line_tilt") for layer in layers))
        self.assertFalse(any(item["kind"] == "动效" for item in m.asset_index().values()))

    def test_one_off_motion_is_saved_directly_in_the_selected_range(self):
        project = m.normalize_project({"scenes": [{"name": "开场", "duration": 2}, {"name": "收尾", "duration": 5}]}, {})
        path = flow.timeline_path(self.video["id"])
        m.save_json(path, project)
        m.save_json(flow.meta_path(self.video["id"]), {**self.video, "stage": "edit"})
        text = "给第 2 镜做一个循环动效：收集反馈、修订方案、再次验证"
        scope = {"start": 2.45, "end": 5.18, "tracks": ["mg"]}
        with patch("providers.structured") as provider:
            applied = self.send(text, "local-motion", 0, scope=scope)
            self.assertEqual(self.send(text, "local-motion", 0, scope=scope), applied)
            provider.assert_not_called()
        self.assertEqual(applied["messages"][-1]["artifact"]["kind"], "applied-edit")
        saved = m.read_json(path)
        self.assertEqual(saved["scenes"][0], project["scenes"][0])
        layers = saved["scenes"][1]["layers"]
        self.assertEqual([layer["text"] for layer in layers if layer["type"] == "text"],
                         ["收集反馈", "修订方案", "再次验证"])
        self.assertTrue(all(.45 <= layer["start"] < layer["end"] <= 3.18 for layer in layers))
        self.assertFalse(any(item["kind"] == "动效" for item in m.asset_index().values()))
        self.send("撤销", "undo-local-motion", applied["version"])
        self.assertEqual(m.read_json(path), project)

    def test_motion_preview_can_be_used_in_video_without_adding_a_library_asset(self):
        project = m.normalize_project({"scenes": [{"name": "开场", "duration": 2}, {"name": "正片", "duration": 5}]}, {})
        path = flow.timeline_path(self.video["id"])
        m.save_json(path, project)
        m.save_json(flow.meta_path(self.video["id"]), {**self.video, "stage": "edit"})
        draft = self.send("先预览一个因果动效：疏漏、返工、延期", "local-motion-draft", 0)
        source = draft["messages"][-1]["id"]
        info = {"action": "apply-motion", "source": source}
        rejected = self.send("仅用于这条视频", "local-motion-no-track", draft["version"],
                             **info, scope={"start": 2.2, "end": 5, "tracks": ["main"]})
        self.assertTrue(rejected["messages"][-1]["error"])
        self.assertEqual(m.read_json(path), project)
        accepted = self.send("仅用于这条视频 · 第 2 镜", "local-motion-accepted", rejected["version"], **info)
        saved = m.read_json(path)
        artifact = accepted["messages"][-1]["artifact"]
        self.assertEqual(artifact["motion_source"], source)
        self.assertEqual(saved["scenes"][1]["groups"][0]["id"], artifact["motion_group"])
        recorded = self.send("这组动效只用于本片，不用入库", "local-motion-repeated", accepted["version"])
        self.assertIn("已保存在本片", recorded["messages"][-1]["text"])
        self.assertEqual(m.read_json(path), saved)
        self.assertFalse(any(item["kind"] == "动效" for item in m.asset_index().values()))
        stored = self.send("把第 2 镜的因果图存入资产库", "save-local-motion", recorded["version"])
        asset = stored["messages"][-1]["artifact"]["asset"]
        index = flow.scoped_index(flow.DEFAULT, m.asset_index())
        self.assertEqual(index[asset]["kind"], "动效")
        self.assertEqual(motion_assets.approved_groups(index)[("因果图", 3)][0]["id"], asset)
        self.assertEqual(m.read_json(path), saved)

    def test_only_an_explicitly_identified_motion_is_promoted(self):
        project = m.normalize_project({"scenes": [{"name": "开场", "duration": 4}, {"name": "结尾", "duration": 4}]}, {})
        m.save_json(flow.timeline_path(self.video["id"]), project)
        m.save_json(flow.meta_path(self.video["id"]), {**self.video, "stage": "edit"})
        first = self.send("给第 1 镜做一个循环动效：检查、调整、复验", "first-motion", 0)
        second = self.send("给第 2 镜做一个循环动效：提交、反馈、确认", "second-motion", first["version"])
        ambiguous = self.send("把循环图存入资产库", "ambiguous-motion", second["version"])
        self.assertIn("找到多组动效", ambiguous["messages"][-1]["text"])
        with patch("providers.capabilities", return_value={"bailian": True}), \
                patch("providers.structured", return_value=("mock", {"intent": "chat", "action": "answer", "reply": "好的。"})):
            refused = self.send("别把第 2 镜的循环图存入资产库", "negative-motion", ambiguous["version"])
            deferred = self.send("第 2 镜的循环图如果以后要复用再存入资产库", "deferred-motion", refused["version"])
        self.assertNotIn("artifact", refused["messages"][-1])
        self.assertNotIn("artifact", deferred["messages"][-1])
        self.assertFalse(any(item["kind"] == "动效" for item in m.asset_index().values()))
        saved = self.send("把第 2 镜的循环图存入资产库", "second-motion-asset", deferred["version"])
        item = saved["messages"][-1]["artifact"]
        index = flow.scoped_index(flow.DEFAULT, m.asset_index())
        saved = [key for key, value in index.items() if value["kind"] == "动效"]
        self.assertEqual(saved, [item["asset"]])
        asset = motion_assets.load(item["asset"], index)
        self.assertEqual([layer["text"] for layer in asset["scenes"][0]["layers"] if layer["type"] == "text"],
                         ["提交", "反馈", "确认"])

    def test_mg_from_new_video_stays_in_timeline_without_a_library_offer(self):
        points = ["收集反馈", "调整方案", "再次确认"]
        script = "，".join(points)
        cues = [{"start": t, "end": t + .4, "text": point} for t, point in zip((.1, .7, 1.35), points)]
        timing = {"duration": 2, "cues": cues, "cuts": []}
        board = {"kind": "storyboard", "voice": self.voice, "timing": timing, "script_text": script, "template": "",
                 "shots": [{"start": 0, "end": 2, "anchor": .1, "title": "交付循环", "layout": "cycle", "role": "",
                            "points": points, "point_triggers": points, "spoken": script, "cues": cues}], "image_plan": []}
        m.save_json(flow.meta_path(self.video["id"]), {**self.video, "messages": [
            {"role": "assistant", "id": "cycle-board", "text": "分镜已生成。", "artifact": board}]})
        jobs = Mock()
        jobs.export.return_value = {"id": "one-off-export"}
        (m.DATA / "assets" / (self.voice + ".mp3")).write_bytes(b"fixture")
        with patch("server.release_version", return_value="test"):
            result = server.chat_turn({"id": self.video["id"], "request_id": "cycle-video", "text": "用这份分镜制作视频",
                                       "version": 0, "action": "video", "source": "cycle-board"}, flow.DEFAULT, jobs)
        jobs.export.assert_not_called()
        self.assertEqual(result["state"]["stage"], "storyboard")
        self.assertTrue(result["state"]["guided_course"]["template_confirmed"])
        prepared = self.step(result["state"], "approve")
        result = self.step(prepared["state"], "approve")
        self.assertEqual(result["state"]["stage"], "edit")
        groups = result["project"]["scenes"][0]["groups"]
        self.assertTrue(any(group["name"] == "循环图" for group in groups))
        self.assertFalse(any(line.get("artifact", {}).get("kind") == "motion-draft" for line in result["state"]["messages"]))
        self.assertFalse(any(item["kind"] == "动效" for item in m.asset_index().values()))

    def test_chat_can_add_a_ring_and_keep_a_partial_geometry_edit_local(self):
        project=m.normalize_project({"scenes":[{"name":"开场","duration":4},{"name":"收尾","duration":2}]},{})
        path=flow.timeline_path(self.video["id"])
        m.save_json(path,project)
        m.save_json(flow.meta_path(self.video["id"]),{**self.video,"stage":"edit"})
        draft=self.send("在第1镜加一个圆环，用路径描边","new-ring",0)
        proposal=draft["messages"][-1]
        self.assertEqual(proposal["artifact"]["kind"],"video-edit")
        approved=self.send("应用修改","apply-ring",draft["version"],action="apply-edit",source=proposal["id"])
        actual=m.read_json(path)
        layer=actual["scenes"][0]["layers"][0]
        self.assertEqual((layer["shape"],layer["motion"]),("ring","trace"))
        self.assertEqual(actual["scenes"][1],project["scenes"][1])
        adjusted=self.send("把圆环改成菱形","shape-change",approved["version"],
                           scope={"start":1,"end":2,"tracks":["layer:"+layer["id"]]})
        candidate=adjusted["messages"][-1]["artifact"]["project"]
        changes=candidate["scenes"][0]["layers"][0]["changes"]
        self.assertEqual(changes,[{"start":1,"end":2,"fields":{"shape":"diamond"}}])

    def test_character_scene_requires_approval_and_preserves_other_tracks(self):
        from PIL import Image

        def raster(color):
            out = BytesIO()
            Image.new("RGB", (4, 3), color).save(out, format="PNG")
            return out.getvalue()

        reference = m.register_asset("主管参考.png", raster("#3c7356"))["id"]
        flow.approve_role(flow.DEFAULT, reference, "物流主管", ["主管人物"], m.asset_index())
        script = "主管先去仓库盘点。随后去码头检查。"
        timing = {"duration": 2, "cuts": [1], "cues": [
            {"start": .1, "end": .85, "text": "主管先去仓库盘点"},
            {"start": 1.1, "end": 1.95, "text": "随后去码头检查"},
        ]}
        subtitle = {"role": "assistant", "id": "captions-result", "text": "字幕已生成。",
                    "artifact": {"kind": "captions", "voice": self.voice, "script_text": script, "timing": timing}}
        m.save_json(flow.meta_path(self.video["id"]), {**self.video, "messages": [subtitle]})
        jobs = Mock()
        jobs.export.return_value = {"id": "scene-test-preview"}
        (m.DATA / "assets" / (self.voice + ".mp3")).write_bytes(b"fixture")

        def plan(instruction, payload, validate):
            self.assertTrue(any(item["id"] == reference and item["character_reference"] for item in payload["library"]))
            return "mock", validate({
                "shots": [{"title": place, "screen": "检查库存", "role": "物流主管"} for place in ("仓库盘点", "码头检查")],
                "images": [{"shot": i, "scene_reference": reference, "name": place, "prompt": "主管站在" + place,
                            "reason": "需要展示现场作业的位置"} for i, place in enumerate(("仓库", "码头"), 1)],
            })

        with patch("providers.structured", side_effect=plan), patch("providers.capabilities", return_value={"image": True}), patch(
                "providers.role_image", return_value=("场景.png", raster("#861932"))) as generate, patch(
                "server.release_version", return_value="test"):
            initial = server.chat_turn({"id": self.video["id"], "text": "用这些字幕制作视频，不用模板", "action": "video",
                "source": subtitle["id"], "request_id": "make-video", "version": 0}, flow.DEFAULT, jobs)
            self.assertEqual(initial["state"]["stage"], "storyboard")
            state = self.step(initial["state"], "draft")["state"]
            state = self.step(state, "approve")["state"]
            assembled = self.step(state, "approve")
            state, original = assembled["state"], assembled["project"]
            first, second = state["drafts"]["roles"]["media"]["scene_requests"]
            self.assertEqual(first["status"], "pending")
            placed = [[layer["asset"] for layer in shot["layers"] if layer["type"] == "image"] for shot in original["scenes"]]
            self.assertEqual(placed, [[reference], [reference]])
            state = self.send("沿用现有素材", "skip-scene", state["version"], action="skip-scene", approval=second["id"])
            self.assertEqual(state["drafts"]["roles"]["media"]["scene_requests"][1]["status"], "skipped")
            state = self.send("继续", "vague-approval", state["version"], action="approve-scene")
            generate.assert_not_called()
            state = self.send("同意生成第1镜场景", "approve-scene", state["version"])
            generate.assert_called_once()
            self.assertEqual(generate.call_args.args[1], m.find_asset(reference)["path"])
            candidate = state["drafts"]["roles"]["media"]["scene_requests"][0]["candidate"]
            self.assertFalse(flow.scoped_index(flow.DEFAULT, m.asset_index())[candidate]["reusable"])
            self.assertEqual(original, m.read_json(flow.timeline_path(self.video["id"])))
            state = self.send("同意生成第1镜场景", "repeat-approval", state["version"])
            generate.assert_called_once()
            state = self.send("采用此图", "adopt-scene", state["version"], action="adopt-scene", approval=first["id"])
            self.assertEqual(state["messages"][-1]["artifact"]["kind"], "applied-edit")

        updated = m.read_json(flow.timeline_path(self.video["id"]))
        self.assertEqual(updated["audio"], original["audio"])
        self.assertEqual(updated["captions"], original["captions"])
        self.assertEqual(updated["scenes"][1], original["scenes"][1])
        before, after = (item["scenes"][0]["layers"] for item in (original, updated))
        self.assertEqual([layer for layer in after if layer["type"] != "image"],
                         [layer for layer in before if layer["type"] != "image"])
        self.assertEqual([layer["asset"] for layer in after if layer["type"] == "image"], [candidate])

    def test_script_action_returns_narration_and_subtitles_beyond_video_limit(self):
        script = "先确定任务，再选择工具。" * 180
        meta = m.DATA / "assets" / (self.voice + ".json")
        m.save_json(meta, {**m.read_json(meta), "seconds": 420})
        supplied = self.send("这是我的口播稿：\n" + script, "request-f", 0)
        source = supplied["messages"][-1]["id"]
        with patch("production.synthesize_narration", return_value={"asset": self.voice, "script_text": script}), patch(
                "captions.audio_pauses", return_value=[]):
            result = self.send("配音并生成字幕", "request-g", supplied["version"], action="speech-captions", source=source)
        voice, subtitles = [line["artifact"] for line in result["messages"][-2:]]
        self.assertEqual(voice["script_text"], script)
        self.assertEqual(subtitles["voice"], self.voice)
        self.assertEqual(subtitles["timing"]["cues"][-1]["end"], 420)
        self.assertIn("00:07:00,000", m.find_asset(subtitles["asset"])["path"].read_text(encoding="utf-8"))

    def test_unavailable_and_invalid_models_keep_caption_windows(self):
        cues = [{"start": .1, "end": .8, "text": "先确认这项工作的目标"},
                {"start": 1, "end": 1.9, "text": "再按目标分配工作"}]
        timing = {"duration": 2, "cuts": [.9], "cues": cues}
        caption = {"role": "assistant", "id": "caption-result", "text": "字幕已生成。",
                   "artifact": {"kind": "captions", "voice": self.voice, "timing": timing}}
        m.save_json(flow.meta_path(self.video["id"]), {**self.video, "messages": [caption]})
        wrong_count = b'{"choices":[{"finish_reason":"stop","message":{"content":"{\\"shots\\":[]}"}}]}'
        with patch("providers.capabilities", return_value={"bailian": True, "deepseek": True, "ark": False}), patch(
                "providers.text_settings", return_value=("test", "test", "https://example.test")), patch(
                "providers.request", side_effect=[TimeoutError(), wrong_count] * 3) as request:
            state = self.send("用这些字幕生成分镜，不用模板", "board-retry", 0, action="storyboard", source=caption["id"])
        self.assertEqual(request.call_count, 6)
        reply = state["messages"][-1]
        self.assertFalse(reply.get("error"))
        board = reply["artifact"]
        self.assertEqual(board["kind"], "storyboard")
        self.assertEqual(board["provider"], "local")
        self.assertEqual(board["voice"], self.voice)
        self.assertEqual(board["timing"], timing)
        self.assertEqual([(row["start"], row["end"]) for row in board["shots"]], [(0, .9), (.9, 2)])
        self.assertEqual([row["cues"] for row in board["shots"]], [[cues[0]], [cues[1]]])

    def test_template_chat_replaces_example_content_by_field(self):
        layers = [
            {"type": "text", "template_field": "watermark", "text": "道", "watermark": True,
             "text_source": "title_initial", "font": "serif"},
            {"type": "text", "template_field": "header", "text": "系列页眉", "x": 90},
            {"type": "text", "template_field": "subtitle", "text": "管理六字真经 · 第一字"},
            {"type": "text", "template_field": "title", "text": "道 · 企业的宪法", "x": 136},
            {"type": "text", "text": "阵 定好阵型打胜仗", "chapter": {"key": "阵", "part": "label", "order": 4}},
            {"type": "text", "template_field": "sample_caption", "preview_only": True, "text": "模板预览字幕"},
        ]
        style = {"top": 922, "size": 36, "weight": 600, "color": "#FFFFFF"}
        saved = flow.save_template(flow.DEFAULT, "深灰母版", {"ratio": "16:9", "scenes": [
            {"duration": 6, "bg": "#2E2E2E", "caption_style": style, "layers": layers}]}, {})
        created = server.StudioHandler.mutate(None, "/api/production-new", {"name": "章节对话",
            "ratio": "9:16", "conversation": True, "template": saved["id"]})
        self.video = created["state"]
        self.assertEqual(self.video["stage"], "script")
        self.assertEqual(self.video["messages"], [])
        self.assertEqual(created["project"]["ratio"], "16:9")
        script = "阵 · 定好阵型打胜仗\n\n这一章，我们先说清楚工作目标。接着根据业务步骤确定分工与交接方式。"
        state = self.send(script, "pasted-script", 0)
        artifact = state["messages"][-1]
        self.assertEqual(artifact["artifact"]["script_text"], script)
        jobs = Mock()
        jobs.export.return_value = {"id": "test-preview"}
        with patch("production.synthesize_narration", return_value={"asset": self.voice, "script_text": script}), patch(
                "captions.audio_pauses", return_value=[]), patch("providers.structured", return_value=("local", None)), patch(
                "server.release_version", return_value="test"):
            output = server.chat_turn({"id": self.video["id"], "text": "用这份稿制作视频", "action": "video",
                "source": artifact["id"], "request_id": "make-video", "version": state["version"]}, flow.DEFAULT, jobs)
            self.assertEqual(output["state"]["stage"], "audio")
            self.assertEqual(output["state"]["template"], saved["id"])
            state = output["state"]
            state = self.step(state, "attach", asset=self.voice)["state"]
            state = self.step(state, "approve")["state"]
            state = self.step(state, "draft", mode="script")["state"]
            state = self.step(state, "approve")["state"]
            state = self.step(state, "draft")["state"]
            shots = state["drafts"]["storyboard"]["shots"]
            shots[0]["screen"] = "用分工明确交接"
            state = self.step(state, "approve", shots=shots)["state"]
            final = self.step(state, "approve")
            output = server.chat_turn({"id": self.video["id"], "text": "预览视频", "action": "render-video",
                "request_id": "preview-video", "version": final["state"]["version"]}, flow.DEFAULT, jobs)
        self.assertEqual(output["state"]["template"], saved["id"])
        self.assertEqual(output["state"]["preview"], "test-preview")
        shot = output["project"]["scenes"][0]
        self.assertEqual(shot["bg"], "#2E2E2E")
        self.assertEqual(shot["caption_style"], style)
        fields = {layer["template_field"]: layer for layer in shot["layers"] if layer.get("template_field")}
        self.assertEqual((fields["header"]["text"], fields["header"]["x"]), ("系列页眉", 90))
        self.assertEqual((fields["watermark"]["text"], fields["watermark"]["font"]), ("阵", "serif"))
        self.assertEqual(fields["subtitle"]["text"], "管理六字真经 · 第五字")
        self.assertEqual(fields["title"]["x"], 136)
        self.assertIn("阵", fields["title"]["text"])
        self.assertTrue(fields["sample_caption"]["preview_only"])
        motion = [layer for layer in shot["layers"] if layer.get("group") and not layer.get("master_layer")]
        self.assertTrue(any(layer["type"] == "shape" and layer["motion"] != "none" for layer in motion))
        self.assertTrue(any(layer["type"] == "text" and layer["text"] for layer in motion))

    def test_chat_proposal_stays_within_selected_track_and_time(self):
        project = m.normalize_project({"name": "选区测试", "scenes": [
            {"id": "one", "duration": 4, "layers": [
                {"id": "chosen", "name": "标题", "type": "text", "text": "旧字"},
                {"id": "other", "name": "说明", "type": "text", "text": "原说明"},
            ]}, {"id": "two", "duration": 3}]}, m.asset_index())
        path = server.project_path(self.video["id"])
        m.save_json(path, project)
        m.save_json(flow.meta_path(self.video["id"]), {**self.video, "stage": "edit"})
        draft = self.send("把标题改成「新字」", "scope-request", 0,
                          scope={"start": 1, "end": 2, "tracks": ["layer:chosen"]})
        proposal = draft["messages"][-1]
        self.assertEqual(proposal["artifact"]["kind"], "video-edit")
        self.assertEqual(m.read_json(path), project)
        result = self.send("应用这项修改", "apply-request", draft["version"],
                           action="apply-edit", source=proposal["id"])
        self.assertEqual(result["messages"][-1]["artifact"]["kind"], "applied-edit")
        applied = m.read_json(path)
        self.assertEqual(applied["scenes"][1], project["scenes"][1])
        self.assertEqual(applied["scenes"][0]["layers"][1], project["scenes"][0]["layers"][1])
        selected = applied["scenes"][0]["layers"][0]
        self.assertEqual(selected["text"], "旧字")
        self.assertEqual(selected["changes"], [{"start": 1, "end": 2, "fields": {"text": "新字"}}])

    def test_chat_refines_scoped_image_and_typography_then_undoes(self):
        from media_jobs import required_assets

        old_asset, new_asset = ("upload-" + char * 18 for char in ("b", "c"))
        for key, title in [(old_asset, "原图.png"), (new_asset, "新图.png")]:
            m.save_json(m.DATA / "assets" / (key + ".json"),
                        {"id": key, "kind": "图片", "title": title, "suffix": ".png"})
        project = m.normalize_project({"name": "范围编辑验证", "scenes": [
            {"id": "intro", "duration": 4, "layers": [
                {"id": "hero", "name": "商品图片", "type": "image", "asset": old_asset},
                {"id": "heading", "name": "标题", "type": "text", "text": "原字"},
            ]}, {"id": "rest", "duration": 3}]}, m.asset_index())
        path = server.project_path(self.video["id"])
        m.save_json(path, project)
        m.save_json(flow.meta_path(self.video["id"]), {**self.video, "stage": "edit"})
        with patch("providers.structured", side_effect=AssertionError("these edits should work locally")):
            first = self.send("把商品图片换成这张图", "set-image", 0, refs=[new_asset],
                scope={"start": 1, "end": 2, "tracks": ["layer:hero", "layer:heading"]})
            proposal = first["messages"][-1]
            self.assertEqual(proposal["artifact"]["kind"], "video-edit")
            self.assertEqual(m.read_json(path), project)
            second = self.send("再往右移动 50", "move-image", first["version"])
            self.assertEqual(second["messages"][-1]["artifact"]["kind"], "video-edit")
            done = self.send("应用", "accept-layer-edits", second["version"])
            result = m.read_json(path)
            self.assertEqual(result["scenes"][1], project["scenes"][1])
            layer, title = result["scenes"][0]["layers"]
            self.assertEqual(layer["asset"], old_asset)
            self.assertEqual(layer["changes"], [
                {"start": 1, "end": 2, "fields": {"asset": new_asset}},
                {"start": 1, "end": 2, "fields": {"dx": 50}},
            ])
            self.assertEqual(title, project["scenes"][0]["layers"][1])
            self.assertEqual(required_assets(result), [old_asset, new_asset])
            undo = self.send("撤销刚才的修改", "undo-layer-edit", done["version"])
            self.assertEqual(m.read_json(path), project)
            self.send("重做", "redo-layer-edit", undo["version"])
            self.assertEqual(m.read_json(path), result)

    def test_chat_changes_locked_caption_and_reorders_shots_in_one_review(self):
        project = m.normalize_project({"name": "时间线编辑", "ratio": "16:9", "scenes": [
            {"id": "intro", "name": "开始", "duration": 3},
            {"id": "body", "name": "过程", "duration": 3},
            {"id": "finish", "name": "检查", "duration": 3},
        ], "captions_locked": True, "captions": [
            {"start": 0, "end": 2, "text": "第一句"}, {"start": 3, "end": 4, "text": "第二句"}]}, m.asset_index())
        path = server.project_path(self.video["id"])
        m.save_json(path, project)
        m.save_json(flow.meta_path(self.video["id"]), {**self.video, "stage": "edit"})
        with patch("providers.structured", side_effect=AssertionError("these edits should work locally")):
            proposed = self.send("把第二镜前移；把第2条字幕改成「注意检查」；把第2条字幕的字号改为 42；"
                                 "把项目重命名为「新版验收」", "multiple-edits", 0)
            proposal = proposed["messages"][-1]["artifact"]
            self.assertEqual(proposal["kind"], "video-edit")
            self.assertEqual(m.read_json(path), project)
            applied = self.send("确认提案", "accept-two-edits", proposed["version"])
            edited = m.read_json(path)
            self.assertEqual(edited["name"], "新版验收")
            self.assertEqual([row["id"] for row in edited["scenes"]], ["body", "intro", "finish"])
            self.assertTrue(edited["captions_locked"])
            self.assertEqual(edited["captions"], [project["captions"][0], {**project["captions"][1], "text": "注意检查"}])
            self.assertEqual(edited["scenes"][1]["changes"], [
                {"start": 0, "end": 1, "fields": {"caption_style": {"size": 42}}},
            ])
            refused = self.send("把第二镜的背景改成 #123456", "outside-range", applied["version"],
                                scope={"start": 0, "end": 2, "tracks": ["main"]})
            self.assertTrue(refused["messages"][-1]["error"])
            self.assertEqual(m.read_json(path), edited)

    def test_saved_template_keeps_chat_edited_header(self):
        saved = flow.save_template(flow.DEFAULT, "页眉模板", {"ratio": "16:9", "scenes": [
            {"duration": 5, "layers": [
                {"type": "text", "name": "页眉", "template_field": "header", "text": "旧页眉", "x": 90},
                {"type": "text", "name": "主标题", "template_field": "title", "text": "原标题"},
            ]}]}, {})
        with patch("providers.structured", side_effect=AssertionError("rewriting a known field should work locally")):
            response = self.send("把模板的页眉改成「实验工作坊」", "edit-template-header", 0, refs=[saved["id"]])
            draft = response["messages"][-1]["artifact"]
            self.assertEqual(draft["kind"], "template-draft")
            self.assertEqual(draft["project"]["scenes"][0]["layers"][0]["text"], "实验工作坊")
            persisted = self.send("保存模板", "save-updated-template", response["version"])
        updated = persisted["messages"][-1]["artifact"]
        template = m.read_json(m.DATA / "templates" / (updated["id"] + ".json"))
        scene = flow.make_scene({"start": 0, "end": 4, "anchor": 0, "title": "实验主题", "screen": ""},
                                template["project"]["scenes"][0], None, "16:9")
        self.assertEqual(scene["layers"][0]["text"], "实验工作坊")
        self.assertEqual(scene["layers"][1]["text"], "实验主题")

    def test_bare_video_request_collects_requirements_before_any_work(self):
        with patch("providers.capabilities", return_value={}), patch("production.script_draft") as draft, \
                patch("production.synthesize_narration") as speech:
            state = self.send("帮我制作一条视频", "initial-video", 0)
        reply = state["messages"][-1]
        self.assertEqual(state["stage"], "brief")
        self.assertTrue(state["guided_course"]["topic_missing"])
        self.assertNotIn("artifact", reply)
        draft.assert_not_called()
        speech.assert_not_called()

    def test_microcourse_advances_only_by_review_and_uses_the_edited_copy(self):
        request = "根据下面的提示词制作一节微课：给新同事讲 Python 变量，时长一分钟。"
        route = {"intent": "request", "action": "video", "subject_missing": False}
        original = m.read_json(flow.timeline_path(self.video["id"]))
        index = flow.scoped_index(flow.DEFAULT, m.asset_index())
        draft = {"text": "变量能记录数据。", "provider": "fixture"}
        jobs = Mock()
        with patch("conversation.semantic_route", return_value=route) as decide, \
                patch("production.script_draft", return_value=draft) as write, \
                patch("production.synthesize_narration") as voice:
            reply = server.chat_turn({"id": self.video["id"], "request_id": "make-course", "text": request, "version": 0},
                                     flow.DEFAULT, jobs)
            state = reply["state"]
        decide.assert_called_once()
        write.assert_called_once()
        voice.assert_not_called()
        jobs.export.assert_not_called()
        self.assertEqual(reply["project"], original)
        self.assertEqual(state["stage"], "script")
        self.assertEqual(state["drafts"], {"script": draft})
        self.assertFalse(state["guided_course"]["template_confirmed"])

        def step(action, **fields):
            nonlocal state
            result = server.production_step({"id": self.video["id"], "version": state["version"], "action": action,
                                             **fields}, flow.DEFAULT, index)
            state = result["state"]
            return result["project"]

        for action in ("video", "render-video", "storyboard"):
            state = self.send("直接出片", "try-" + action, state["version"], action=action)
            self.assertEqual(state["stage"], "script")
            self.assertNotIn("storyboard", state["drafts"])

        def choose_template(_prompt, values, validate, **_options):
            self.assertIn("course-paper", {item["id"] for item in values["options"]})
            return "fixture", validate({"choice": "course-paper"})

        with (
            patch("production.script_draft", return_value=draft) as write,
            patch("providers.structured", side_effect=choose_template),
        ):
            step("choose-template", auto=True)
        write.assert_not_called()
        self.assertEqual(state["stage"], "script")
        self.assertEqual(state["drafts"], {"script": draft})
        saved_event = flow.read_state(state["id"])["events"][-1]
        self.assertEqual(saved_event["after_message"], state["messages"][-1]["id"])
        self.assertEqual(saved_event["selections"][0]["selected"], "course-paper")
        self.assertTrue(saved_event["selections"][0]["auto"])
        revised = "变量用于保存值。"
        step("save", text=revised)
        self.assertEqual(flow.read_state(state["id"])["drafts"]["script"]["text"], revised)
        self.assertFalse(state["approvals"])
        with self.assertRaisesRegex(ValueError, "当前阶段"):
            step("synthesize")
        step("approve", text=revised)
        self.assertEqual(state["stage"], "audio")
        self.assertEqual(state["drafts"]["script"]["text"], revised)
        self.assertNotIn("audio", state["drafts"])
        step("attach", asset=self.voice)
        step("approve")
        self.assertEqual(state["stage"], "timing")
        step("draft", cues=[{"start": 0, "end": 1.4, "text": revised}])
        changed = [{"start": .1, "end": 1.6, "text": "变量保存数据。"}]
        step("save", cues=changed)
        self.assertEqual(state["stage"], "timing")
        self.assertNotIn("timing", state["approvals"])
        step("approve")
        self.assertEqual(state["stage"], "storyboard")
        with patch("providers.structured", return_value=("local", None)), patch("providers.capabilities", return_value={}):
            step("draft")
            step("approve")
            self.assertEqual(state["stage"], "roles")
            self.assertEqual(m.read_json(flow.timeline_path(self.video["id"])), original)
            timeline = step("approve", cast={})
        self.assertEqual(state["stage"], "edit")
        self.assertEqual(set(state["approvals"]), {"script", "audio", "timing", "storyboard", "roles"})
        self.assertEqual(timeline["captions"], changed)
        self.assertEqual(timeline["audio"][0]["asset"], self.voice)
        self.assertEqual(timeline["scenes"][0]["bg"], "#fbf5e9")
        self.assertNotIn("preview", state)

    def test_microcourse_waits_for_the_topic_and_accepts_an_exact_manuscript(self):
        with patch("conversation.semantic_route", return_value={"intent": "request", "action": "video"}), \
                patch("production.script_draft") as write:
            state = self.send("帮我做一个微课", "course-without-topic", 0)
            self.assertEqual(state["stage"], "brief")
            state = self.step(state, "choose-template", template="")["state"]
            self.assertEqual(state["stage"], "brief")
            self.assertFalse(state["drafts"])
            state = self.send("口播稿：数据可以存在变量里。", "course-with-script", state["version"])
        write.assert_not_called()
        self.assertEqual(state["drafts"]["script"]["text"], "数据可以存在变量里。")
        self.assertEqual(state["approvals"]["script"]["source"], "provided")
        self.assertEqual(state["stage"], "audio")

    def test_microcourse_keeps_a_preselected_template_and_reuses_completed_materials(self):
        original = "变量用来保存值。"
        manuscript = m.register_asset("定稿.txt", original.encode())["id"]
        subtitle = m.register_asset("已校准字幕.srt", f"1\n00:00:00,100 --> 00:00:01,600\n{original}\n".encode())["id"]
        (m.DATA / "assets" / (self.voice + ".mp3")).write_bytes(b"fixture")
        evidence = "直接沿用定稿、原配音和校准字幕"
        route = {"intent": "request", "action": "microcourse", "course_reuse": {
            name: {"asset": key, "evidence": evidence}
            for name, key in (("script", manuscript), ("audio", self.voice), ("captions", subtitle))}}
        with patch("conversation.semantic_route", return_value=route) as intent, \
                patch("production.script_draft") as write, patch("production.synthesize_narration") as dub:
            state = self.send("做一节微课，" + evidence + "。", "ready-course", 0,
                              refs=["course-indigo", manuscript, self.voice, subtitle])
        intent.assert_called_once()
        write.assert_not_called()
        dub.assert_not_called()
        self.assertEqual(state["template"], "course-indigo")
        self.assertTrue(state["guided_course"]["template_confirmed"])
        self.assertEqual(state["stage"], "storyboard")
        self.assertEqual({name: info["source"] for name, info in state["approvals"].items()},
                         {"script": "provided", "audio": "provided", "timing": "provided"})
        self.assertEqual(state["drafts"]["timing"]["cues"][0]["text"], original)
        self.assertNotIn("preview", state)

    def test_existing_narration_and_subtitles_wait_for_an_explicit_style(self):
        script = "审核通过后提交归档。"
        manuscript = m.register_asset("已有定稿.txt", script.encode())["id"]
        subtitle = m.register_asset("对齐.srt", f"1\n00:00:00,000 --> 00:00:01,600\n{script}\n".encode())["id"]
        (m.DATA / "assets" / (self.voice + ".mp3")).write_bytes(b"fixture")
        instruction = "请做成微课，直接用我提供的定稿、原配音和字幕。"
        route = {"intent": "request", "action": "microcourse", "course_reuse": {
            name: {"asset": ref, "evidence": "直接用我提供的定稿、原配音和字幕"}
            for name, ref in (("script", manuscript), ("audio", self.voice), ("captions", subtitle))}}
        with (patch("conversation.semantic_route", return_value=route),
              patch("production.storyboard") as storyboard,
              patch("production.synthesize_narration") as synthesize):
            state = self.send(instruction, "provided-without-template", 0, refs=[manuscript, self.voice, subtitle])
            self.assertEqual(state["stage"], "template")
            self.assertEqual(set(state["approvals"]), {"script", "audio", "timing"})
            with self.assertRaisesRegex(ValueError, "当前阶段"):
                self.step(state, "draft")
            blocked = self.send("直接生成成片", "skip-style-video", state["version"], action="render-video")
            self.assertEqual(blocked["stage"], "template")
            result = self.step(blocked, "choose-template", template="")["state"]
            self.assertEqual(result["stage"], "storyboard")
            self.assertTrue(result["guided_course"]["template_confirmed"])
            self.assertEqual(result["drafts"]["audio"]["asset"], self.voice)
            self.assertEqual(result["drafts"]["timing"]["cues"][0]["text"], script)
        storyboard.assert_not_called()
        synthesize.assert_not_called()

    def test_standalone_storyboard_uses_the_selection_from_its_inline_card(self):
        script = "口播稿：收集工单之后复核客户的反馈。"
        with patch("providers.capabilities", return_value={}):
            supplied = self.send(script, "inline-story-source", 0)
            source = supplied["messages"][-1]
            with patch("conversation.untimed_storyboard") as plan:
                pending = self.send("用这份口播稿写文字分镜", "inline-story-request", supplied["version"],
                                    action="storyboard", source=source["id"])
                plan.assert_not_called()
            card = pending["messages"][-1]
            self.assertEqual(card["artifact"]["kind"], "storyboard-template")
            with patch("providers.structured", return_value=("local", None)):
                result = self.send("不用模板", "confirm-inline-story", pending["version"],
                                   action="storyboard-template-pick", source=card["id"], template_choice="")
        artifact = result["messages"][-1]["artifact"]
        self.assertEqual(artifact["kind"], "storyboard")
        self.assertEqual(artifact["template"], "")
        self.assertIn("收集工单", artifact["script_text"])
        with patch("providers.structured", return_value=("local", None)):
            repeated = self.send("用这份口播稿写文字分镜", "repeat-story-request", result["version"],
                                 action="storyboard", source=source["id"])
        self.assertEqual(repeated["messages"][-1]["artifact"]["kind"], "storyboard")
        self.assertEqual(repeated["messages"][-1]["artifact"]["template"], "")

    def test_standalone_storyboard_uses_a_template_chosen_earlier_in_chat(self):
        with (patch("providers.capabilities", return_value={}),
              patch("providers.structured", return_value=("local", None))):
            state = self.send("用深蓝 · 科技讲解作为模板", "use-chosen-template", 0)
            self.assertEqual(state["template"], "course-indigo")
            storyboard = self.send("给入库流程写文字分镜，内容是核对单据、复核库存。", "story-with-template",
                                   state["version"], action="storyboard")
        self.assertEqual(storyboard["messages"][-1]["artifact"]["kind"], "storyboard")
        self.assertEqual(storyboard["messages"][-1]["artifact"]["template"], "course-indigo")

    def test_mixed_language_prerequisite_motion_preview_keeps_meaningful_phrases(self):
        with (patch("conversation.semantic_route", return_value=None),
              patch("providers.structured", return_value=("local", None))):
            state = self.send("生成一个动效模板：有好的 SOP\n才能用 AI。", "dependency-preview", 0,
                              action="draft-motion-template")
        artifact = state["messages"][-1]["artifact"]
        self.assertEqual([x["relation"] for x in artifact["motion_plan"]], ["必要条件"])
        scene, = artifact["project"]["scenes"]
        self.assertIn("prerequisite", {group.get("motion_component") for group in scene["groups"]})
        layers = {layer["name"]: layer for layer in scene["layers"]}
        self.assertEqual([layer["text"] for layer in scene["layers"] if layer.get("text")],
                         ["必要条件", "好的 SOP", "使用 AI"])
        self.assertLess(layers["前提关键词"]["start"], layers["前提到目标"]["start"])
        self.assertLess(layers["前提到目标"]["start"], layers["目标关键词"]["start"])
        self.assertEqual(layers["条件传递"]["keys"][-1]["t"], layers["目标关键词"]["start"])

    def test_prerequisite_repairs_fragments_but_preserves_manual_copy_and_cue_times(self):
        row = {"spoken": "PPT 第 1 页：有好的 SOP 才能用 AI。", "title": "有好的", "points": ["SOP", "才能用", "AI"]}
        repaired = storyboard_visuals.review_copy(row, 2)
        self.assertEqual(repaired["points"], ["好的 SOP", "使用 AI"])
        self.assertEqual(repaired["relations"][0]["from_shot"], 3)
        manual = {**row, "title": "应用前提", "points": ["完善流程", "应用工具"]}
        reviewed = storyboard_visuals.review_copy(manual, 0)
        self.assertEqual((reviewed["title"], reviewed["points"]), (manual["title"], manual["points"]))
        for text in ("有音乐才能的学生", "只有完成审核，才能发布课程吗？", "并非只有甲才能乙"):
            self.assertIsNone(visual_outline.prerequisite(text, 1))
        spoken = "只有完成审核，才能发布课程。"
        window = {"spoken": spoken, "start": 4, "anchor": 4, "end": 11, "cues": [
            {"start": 4.2, "end": 7, "text": "只有完成审核"}, {"start": 8.1, "end": 10, "text": "才能发布课程"}]}
        draft = visual_outline.local_outline(spoken, 1)
        draft["relations"][0].pop("from_point")
        shot, = flow.storyboard_rows([draft], [window], generated=True)
        self.assertEqual(shot["points"], ["完成审核", "发布课程"])
        for ratio in ("16:9", "9:16"):
            layers = {layer["name"]: layer for layer in flow.make_scene(shot, None, None, ratio)["layers"]}
            self.assertAlmostEqual(layers["前提关键词"]["start"], .2)
            self.assertAlmostEqual(layers["目标关键词"]["start"], shot["relations"][0]["at"]-window["start"])
            self.assertEqual(layers["前提到目标"]["motion_direction"], "right" if ratio == "16:9" else "down")

    def test_motion_template_compiles_ppt_and_image_evidence_into_native_scenes(self):
        slide = BytesIO()
        spoken = "接收工单。复核库存。提交回执。"
        with ZipFile(slide, "w") as ppt:
            ppt.writestr("ppt/slides/slide1.xml",
                         f'<p:sld xmlns:p="urn:p" xmlns:a="urn:a"><a:t>{spoken}</a:t></p:sld>')
        presentation = m.register_asset("入库课件.pptx", slide.getvalue())["id"]
        picture = m.register_asset("参考配色.png", self.image())["id"]
        points = ["接收工单", "复核库存", "提交回执"]
        links = [{"kind": "sequence", "from_shot": 1, "from": a, "to": b, "point": i+2,
                  "from_point": i+1} for i, (a, b) in enumerate(zip(points, points[1:]))]

        def plan(_instruction, data, validate, **_):
            self.assertIn(spoken, data["text"])
            self.assertIn("米白底与墨绿色", data["text"])
            return "fixture", validate({"shots": [{"title": "入库流转", "spoken": spoken,
                                                    "points": points, "relations": links}]})

        def observe(_frame, instruction, _request, **_):
            if "description" in instruction:
                return "fixture", {"description": "参考图是米白底与墨绿色"}
            return "fixture", {"name": "入库纸卡", "shade": "#f4f0e8", "ink": "#183329", "accent": "#37694e"}

        with (patch("conversation.semantic_route", return_value=None),
              patch("providers.analyze_video_frame", side_effect=observe),
              patch("providers.structured", side_effect=plan)):
            state = self.send("根据 PPT 和图片生成米白风格的动效模板", "adaptive-material-template", 0,
                              refs=[presentation, picture])
        artifact = state["messages"][-1]["artifact"]
        self.assertEqual(artifact["kind"], "template-draft")
        self.assertTrue(artifact["animated"])
        shot = artifact["project"]["scenes"][0]
        self.assertEqual(shot["bg"], "#f4f0e8")
        self.assertIn("steps", {group.get("motion_component") for group in shot["groups"]})
        self.assertTrue(set(points).issubset({layer.get("text") for layer in shot["layers"]}))

    def test_course_asks_what_to_reuse_then_rejects_unaligned_captions(self):
        subtitle = m.register_asset("不同版本.srt", "1\n00:00:00,100 --> 00:00:04,600\n版本有误。\n".encode())["id"]
        (m.DATA / "assets" / (self.voice + ".mp3")).write_bytes(b"fixture")
        route = {"intent": "request", "action": "microcourse",
                 "course_reuse": {"audio": {"asset": self.voice, "evidence": "直接使用原配音"}}}
        with patch("conversation.semantic_route", return_value=route), patch("production.script_draft") as write:
            state = self.send("做一节微课，按这些附件准备，不用模板。", "ambiguous-course", 0,
                              refs=[self.voice, subtitle])
        write.assert_not_called()
        self.assertEqual(state["stage"], "materials")
        self.assertEqual(state["guided_course"]["sources"], {})
        self.assertFalse(state["approvals"])
        data = {"id": state["id"], "version": state["version"], "action": "choose-materials"}
        with self.assertRaisesRegex(ValueError, "材料不在当前对话"):
            server.production_step({**data, "sources": {"audio": "unrelated", "captions": subtitle}}, flow.DEFAULT)
        state = server.production_step({**data, "sources": {"audio": self.voice, "captions": subtitle}},
                                       flow.DEFAULT)["state"]
        self.assertEqual(state["stage"], "timing")
        self.assertNotIn("timing", state["approvals"])
        self.assertIn("无法与这段配音", state["guided_course"]["issues"][0])
        self.assertEqual([choice["selected"] for choice in state["events"][-1]["selections"]], [self.voice, subtitle])

    def test_uploaded_json_can_be_the_template_when_the_user_chooses_it(self):
        template = {"name": "讲解提要", "ratio": "9:16", "scenes": [{"duration": 5, "bg": "#1a2338"}]}
        asset = m.register_asset("我的模板.json", dumps(template).encode())["id"]
        route = {"intent": "request", "action": "microcourse"}
        with patch("conversation.semantic_route", return_value=route), patch("production.script_draft",
                return_value={"text": "这是课程内容。", "provider": "fixture"}):
            state = self.send("用附件作为模板，制作一节 Python 微课。", "choose-uploaded-template", 0, refs=[asset])
        self.assertEqual(state["stage"], "script")
        self.assertEqual(state["guided_course"]["ratio"], "9:16")
        self.assertEqual(state["guided_course"]["template_project"]["scenes"][0]["bg"], "#1a2338")

    def test_attachment_only_cannot_start_a_course_even_if_the_model_suggests_it(self):
        with patch("conversation.semantic_route", return_value={"intent": "request", "action": "microcourse"}) as intent, \
                patch("production.script_draft") as write:
            state = self.send("", "only-an-attachment", 0, refs=[self.voice])
        intent.assert_called_once()
        write.assert_not_called()
        self.assertNotIn("guided_course", state)
        self.assertEqual(state["messages"][-1]["artifact"]["kind"], "input-choice")
        self.assertEqual(state["messages"][-1]["artifact"]["recommended"], "input-create-microcourse")

    def test_free_text_clarification_uses_the_original_attachments(self):
        brief = m.register_asset("准备材料.md", "讲解如何创建变量。".encode())["id"]
        with patch("conversation.semantic_route", side_effect=[{"intent": "unclear", "action": ""},
                       {"intent": "request", "action": "script"}]) as route, \
                patch("production.script_draft", return_value={"text": "先创建变量。", "provider": "fixture"}) as write:
            state = self.send("看看这些", "ambiguous-material", 0, refs=[brief])
            card = state["messages"][-1]
            self.assertEqual(card["artifact"]["kind"], "input-choice")
            state = self.send("请用它写一份讲稿。", "answer-free-text", state["version"], clarification_reply=card["id"])
        self.assertIn(brief, route.call_args.args[1])
        self.assertEqual(route.call_args.kwargs["clarification"]["material"], "看看这些")
        self.assertIn(brief, write.call_args.args[0]["refs"])
        self.assertEqual(state["messages"][-1]["artifact"]["kind"], "script")

    def test_delegating_a_clarification_can_only_use_options_from_that_card(self):
        brief = m.register_asset("准备材料.md", "讲解如何创建变量。".encode())["id"]

        def unknown_choice(_prompt, values, validate, **_options):
            self.assertEqual(values["context"], "看看这些")
            self.assertIn("input-reference", {item["id"] for item in values["options"]})
            return "fixture", validate({"choice": "render-video"})

        with (
            patch("conversation.semantic_route", return_value={"intent": "unclear", "action": ""}),
            patch("providers.structured", side_effect=unknown_choice) as decide,
        ):
            state = self.send("看看这些", "ambiguous-reference", 0, refs=[brief])
            card = state["messages"][-1]
            self.assertEqual(card["artifact"]["kind"], "input-choice")
            resolved = self.send("让 AI 决定", "delegate-reference", state["version"],
                                 action="choose-automatically", source=card["id"])
        decide.assert_called_once()
        self.assertEqual(resolved["messages"][-2]["resolved_choice"], {"action": "input-reference"})
        self.assertEqual(resolved["messages"][-1]["artifact"]["kind"], "source-material")
        self.assertIn(brief, resolved["messages"][-1]["artifact"]["material_refs"])

    def test_a_course_topic_can_still_be_used_for_a_standalone_script(self):
        draft = {"text": "变量用于保存值。", "provider": "fixture"}
        with patch("conversation.semantic_route", return_value={"intent": "request", "action": "script"}), \
                patch("production.script_draft", return_value=draft):
            state = self.send("我想做一节 Python 微课，这次只要一份口播稿。", "just-a-script", 0)
        self.assertNotIn("guided_course", state)
        self.assertEqual(state["messages"][-1]["artifact"]["kind"], "script")
        self.assertEqual(state["messages"][-1]["artifact"]["script_text"], draft["text"])

    def test_saving_in_chat_creates_new_editable_artifacts_without_running_models(self):
        script = {"kind": "script", "script_text": "原口播稿。"}
        first = {"start": 0, "end": .8, "text": "原字幕。"}
        second = {"start": 1, "end": 1.8, "text": "下一句。"}
        captions = {"kind": "captions", "voice": self.voice, "script_text": script["script_text"],
                    "timing": {"duration": 2, "cuts": [], "cues": [first, second]}}
        m.save_json(flow.meta_path(self.video["id"]), {**self.video, "messages": [
            {"role": "assistant", "id": "original-script", "text": "", "artifact": script},
            {"role": "assistant", "id": "original-captions", "text": "", "artifact": captions},
        ]})
        with patch("conversation.semantic_route") as route, patch("production.synthesize_narration") as synthesize:
            state = self.send("改好的口播稿。", "saved-script", 0, action="save-script", source="original-script")
            self.assertEqual(state["messages"][-1]["artifact"]["script_text"], "改好的口播稿。")
            revised = {"start": .1, "end": .9, "text": "改好的字幕。"}
            state = self.send("保存字幕修改", "save-caption-changes", state["version"], action="save-captions",
                              source="original-captions", cue_edits=[{"index": 0, **revised}])
        route.assert_not_called()
        synthesize.assert_not_called()
        updated = state["messages"][-1]["artifact"]
        self.assertEqual(updated["timing"]["cues"], [revised, second])
        self.assertIn(revised["text"], m.find_asset(updated["asset"])["path"].read_text(encoding="utf-8"))
        self.assertEqual(state["messages"][1]["artifact"]["timing"]["cues"][0], first)

    def test_direct_request_keeps_a_topic_the_route_marked_as_missing(self):
        request = "你帮我进行python口播稿的制作。"
        result = {"intent": "request", "action": "script", "subject_missing": True}
        with patch("conversation.semantic_route", return_value=result) as first, \
                patch("production.script_draft", return_value={"text": "我们先认识 Python。", "provider": "fixture"}) as draft:
            state = self.send(request, "topic-given", 0)
        first.assert_called_once()
        draft.assert_called_once()
        self.assertEqual(draft.call_args.args[0]["brief"], request)
        self.assertEqual(state["messages"][-1]["artifact"]["kind"], "script")

    def test_topic_reply_continues_the_original_request_in_chat(self):
        response = {"intent": "unclear", "action": "answer"}
        with patch("conversation.semantic_route", return_value=response) as decide, \
                patch("production.script_draft", return_value={"text": "先填出差日期。", "provider": "fixture"}) as draft:
            opened = self.send("帮我写一份口播稿", "ask-about-script", 0)
            self.assertEqual(opened["messages"][-1]["artifact"]["kind"], "requirements")
            self.assertEqual(opened["messages"][-1]["artifact"]["task"], "script")
            draft.assert_not_called()
            completed = self.send("给新同事讲差旅报销", "topic-reply", opened["version"])
        self.assertEqual(decide.call_args.kwargs["awaiting"], "script")
        draft.assert_called_once()
        brief = draft.call_args.args[0]["brief"]
        self.assertIn("帮我写一份口播稿", brief)
        self.assertIn("给新同事讲差旅报销", brief)
        self.assertEqual(completed["messages"][-1]["artifact"]["kind"], "script")

    def test_requirements_confirmation_uses_original_material_and_runs_once(self):
        material = m.register_asset("报销流程.txt", "先填写出差日期。".encode())["id"]
        with patch("production.script_draft", return_value={"text": "先填日期，再上传凭证。", "provider": "fixture"}) as draft:
            opened = self.send("填写制作需求", "requirements-start", 0, action="collect-requirements", refs=[material])
            card = opened["messages"][-1]
            self.assertEqual(card["artifact"]["kind"], "requirements")
            draft.assert_not_called()
            with self.assertRaisesRegex(ValueError, "主题或内容"):
                self.send("确认制作需求", "requirements-empty", opened["version"], action="confirm-requirements",
                          source=card["id"], requirements={"task": "script", "topic": "   "})
            values = {"task": "script", "topic": "差旅报销", "audience": "新员工", "preferences": "控制在两分钟"}
            arguments = {"action": "confirm-requirements", "source": card["id"], "requirements": values}
            confirmed = self.send("确认制作需求", "requirements-confirm", opened["version"], **arguments)
            repeated = self.send("确认制作需求", "requirements-confirm", opened["version"], **arguments)
            self.assertEqual(confirmed["version"], repeated["version"])
        draft.assert_called_once()
        context = draft.call_args.args[0]
        self.assertEqual(context["refs"], [material])
        for line in ("差旅报销", "新员工", "控制在两分钟"):
            self.assertIn(line, context["brief"])
        self.assertEqual(confirmed["messages"][-1]["artifact"]["kind"], "script")
        recorded = next(line for line in confirmed["messages"] if line["id"] == "requirements-confirm")
        self.assertEqual(recorded["requirements"], values)
        self.assertIn("差旅报销", recorded["text"])

