from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import logical_shots
import model
import motion_sync
import visual_outline
from test_scene_routing import PROJECT, flow, shot, state_for


def timing(parts, step=3):
    return {"duration": len(parts)*step, "cuts": [i*step for i in range(1, len(parts))],
            "cues": [{"start": i*step, "end": (i+1)*step, "text": text} for i, text in enumerate(parts)]}


def projected(phrases):
    state = state_for([shot("片段", text, "concept", start=3*i, duration=3) for i, text in enumerate(phrases)])
    state["drafts"].pop("storyboard")
    state["drafts"]["audio"]["script_text"] = "".join(phrases)
    state["drafts"]["roles"] = {}
    name = state["template"] = flow.desk_explainer.ID
    template = flow.builtin_template(flow.DEFAULT, {}, name)
    board = state["drafts"]["storyboard"] = flow.course_storyboard(state, {})
    project = flow.assemble(state, PROJECT, {name: template}, {"voice": {"kind": "音频", "seconds": 3*len(phrases)}})
    return board["shots"], project


class LogicTests(TestCase):
    def setUp(self):
        root = self.enterContext(TemporaryDirectory())
        self.enterContext(model.use_account_data(Path(root)))

    def test_cuts_line_breaks_and_elapsed_time_do_not_create_shots(self):
        parts = ["只有", "确认订单。", "并核对", "收货地址，", "才能", "安排发货。", "否则", "退回补充信息。"]
        script = "".join(parts)
        for data in (timing(parts), timing([script], 24)):
            original = deepcopy(data)
            row, = logical_shots.windows(data, script, "", use_model=False)
            self.assertEqual((row["start"], row["end"], row["spoken"]), (0, 24, script))
            self.assertEqual(data, original)

    def test_director_sees_only_script_and_splits_inside_a_subtitle_at_measured_word(self):
        first, second = "先确认需求。", "接下来我们看履约。"
        clip = timing([first + second], 12)
        clip["cues"][0]["words"] = [{"text": first, "start": 0}, {"text": second, "start": 7.25}]
        original = deepcopy(clip)

        def plan(instruction, data, validate, **options):
            self.assertEqual(data, {"brief": "课程", "narration": first+second})
            return "stub", validate({"sections": [
                {"begin": "", "title": "确认需求", "goal": "整理"},
                {"begin": second, "title": "履约", "goal": "履约流程"}]})

        with patch("providers.structured", plan), patch("providers.capabilities", return_value={"bailian": True}):
            a, b = logical_shots.windows(clip, "过期稿件", "课程")
        self.assertEqual((a["end"], b["start"], a["cues"][0]["text"], b["cues"][0]["text"]),
                         (7.25, 7.25, first, second))
        self.assertEqual(b["teaching"]["source"], "model")
        self.assertEqual(clip, original)

    def test_ambiguous_or_dependent_anchors_cannot_force_a_cut(self):
        first = {"begin": "", "title": "工作流程", "goal": "前提"}
        with self.assertRaises(ValueError):
            logical_shots.validate_starts({"sections": [first, {**first, "begin": "下单"}]}, "确认后下单，重复下单")
        items = logical_shots.validate_starts({"sections": [first, {**first, "begin": "才能下单"}]},
                                               "只有完成认证，才能下单")
        self.assertEqual(len(items), 1)

    def test_trigger_spans_lines_and_unmatched_label_does_not_play_over_signoff(self):
        data = timing(["先核对", "销售", "订单", "感谢观看", "下期再见"])
        row = {**data, "start": 0, "end": data["duration"], "shot_granularity": "logic"}
        marks = motion_sync.arrange(row, ["核对", "销售订单", "结果"], 0, data["duration"])
        self.assertEqual([v["start"] for v in marks], [1, 3, 3])

    def test_model_repeating_bad_end_card_uses_grounded_focus_and_preserves_captions(self):
        phrases = ["Python可以用于数据分析和办公自动化。", "以上就是对Python的简单介绍。",
                   "欢迎在评论区分享项目。", "我们下期视频再见。"]
        calls = []

        def generate(instruction, data, validate, **options):
            if "windows" not in data:
                return "stub", validate({"sections": [
                    {"begin": "", "title": "Python", "goal": "了解应用", "focus": ["数据分析", "办公自动化", "无依据"]},
                    {"begin": "以上就是", "title": "总结互动", "goal": "互动"}]})
            calls.append(data["windows"])
            return "stub", validate({"shots": [{"shot": 1, "title": "总结互动", "visual": "逐项显示",
                "points": ["简单介绍", "评论区", "下期再见"], "keywords": ["Python", "项目"], "layout": "list"}]})

        with patch("providers.structured", generate), patch("providers.capabilities", return_value={"bailian": True}):
            (row,), project = projected(phrases)
        self.assertEqual(len(calls), 2)
        self.assertTrue(all(len(batch) == 1 and batch[0]["spoken"] == phrases[0] for batch in calls))
        self.assertEqual(row["points"], ["数据分析", "办公自动化"])
        self.assertEqual(row["spoken"], "".join(phrases))
        self.assertEqual([c["text"] for c in project["captions"]], phrases)
        scene, = project["scenes"]
        self.assertEqual(scene["duration"], 12)
        self.assertEqual([v["text"] for v in scene["layers"] if v["type"] == "text"],
                         ["Python", "数据分析", "办公自动化"])

    def test_local_projection_has_no_empty_sheet_or_greeting_page(self):
        lines = ["大家好，今天我们介绍Python。", "首先，Python语法简洁，", "代码接近自然语言。",
                 "其次，Python可以用于数据分析、", "人工智能和办公自动化。", "以上就是我对Python的简单介绍，",
                 "欢迎在评论区留言，", "我们下期视频再见。"]
        with patch("providers.structured", return_value=("local", None)), patch("providers.capabilities", return_value={}):
            rows, p = projected(lines)
        self.assertEqual([row["start"] for row in rows], [0, 3, 9])
        self.assertEqual(rows[-1]["points"], ["数据分析", "人工智能", "办公自动化"])
        self.assertFalse(any(v["name"] == "纸面纹理" for v in p["scenes"][0]["layers"]))
        self.assertEqual(len(p["scenes"]), 3)
        self.assertEqual(p["scenes"][-1]["duration"], 15)
        self.assertEqual(p["captions"][-1]["end"], 24)

    def test_invitation_is_distinct_from_an_operation(self):
        self.assertTrue(visual_outline.housekeeping("评论区", "点击导出。欢迎在评论区留言。"))
        self.assertFalse(visual_outline.housekeeping("评论区", "打开评论区，审核留言。"))
        self.assertEqual(logical_shots.teaching_text("进入评论区，设置留言权限。我们下期再见。"),
                         "进入评论区，设置留言权限。")
        self.assertEqual(logical_shots.teaching_text("无需中心调度。感谢观看。"), "无需中心调度。")
        self.assertEqual(logical_shots.teaching_text("用户登录后可以在评论区留言。"), "用户登录后可以在评论区留言。")
        self.assertEqual(logical_shots.teaching_text("有问题可以在评论区留言，我们下期再见。"), "")

    def test_a_real_conclusion_survives_a_closing_transition(self):
        text = "最后，我们来总结一下。成本下降了30%。好了，以上就是今天的简单介绍。我们下期视频再见。"
        self.assertEqual(logical_shots.teaching_text(text), "成本下降了30%。")
        self.assertEqual(visual_outline.candidates(logical_shots.teaching_text(text)), ["成本下降了30%"])

    def test_technical_clip_limit_continues_the_same_topic(self):
        clip = timing(["核对订单并确认地址。"]*101)
        a, b = logical_shots.windows(clip, "", "", use_model=False)
        self.assertLessEqual(a["end"], model.MAX_SECONDS)
        self.assertEqual(a["end"], b["start"])
        self.assertEqual(b["end"], 303)
        self.assertTrue(b["teaching"]["continuation"])
        self.assertEqual(a["spoken"] + b["spoken"], "核对订单并确认地址。"*101)

    def test_untimed_speech_only_rows_preserve_reference_numbers(self):
        kept = logical_shots.content_rows([
            {"spoken": "大家好。"}, {"spoken": "先确认预算。"}, {"spoken": "再分配资源。", "relations": [{"from_shot": 2}]},
            {"spoken": "请在评论区留言。我们下期再见。"}])
        a, b = kept
        self.assertEqual(a["spoken"], "大家好。先确认预算。")
        self.assertEqual(b["visual_spoken"], "再分配资源。")
        self.assertEqual(b["relations"], [{"from_shot": 1}])
        self.assertTrue(b["spoken"].endswith("下期再见。"))
