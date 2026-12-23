"""Regression cases for subtitle fragments, teaching boundaries and visual relations."""
from unittest import TestCase
from unittest.mock import patch

import captions
import casting
import lesson_structure
import model
import production
import storyboard_visuals


def cue(start, end, text):
    return {"start": start, "end": end, "text": text}


def board_state():
    cues = [
        cue(.1, 2.1, "第一种是串行处理"), cue(2.4, 6, "设计岗完成草稿后交接给复核岗"),
        cue(7.2, 8.9, "第二种是层级管理"), cue(9.0, 11.8, "主管先拆解任务"),
        cue(11.9, 14.1, "并分发给执行岗"),
        cue(14.5, 17, "第三种是平级讨论"), cue(17.2, 21, "设计岗和复核岗通过多轮讨论达成共识"),
    ]
    timing = {"cues": cues, "duration": 21.6, "cuts": [7.2, 14.5]}
    return {"brief": "介绍三种协作方式", "template": "desk-metaphor",
            "drafts": {"audio": {"asset": "voice"}, "timing": timing, "roles": {"cast": {}}}}


class LessonPacingTests(TestCase):
    def test_full_word_does_not_span_two_generated_subtitles(self):
        script = "由一个主管智能体负责拆解任务并分发给底层的员工智能体"
        lines = captions.split_script(script)
        self.assertEqual(lines, ["由一个主管智能体负责拆解任务", "并分发给底层的员工智能体"])
        recognition = [cue(1, 3.5, "由一个主管智能体负责拆解任"), cue(3.6, 6, "务并分发给底层的员工智能体")]
        aligned = captions.align_recognized(lines, recognition, 6, minimum_coverage=.94)
        self.assertEqual([r["text"] for r in aligned], lines)
        self.assertGreaterEqual(aligned[1]["start"], 3.6)
        self.assertEqual(aligned[-1]["end"], 6)

    def test_semantic_cuts_skip_a_dependent_clause(self):
        state = board_state()
        timing = state["drafts"]["timing"]
        suggestions = {"sections": [
            {"first": 1, "title": "串行处理", "goal": "理解交接"}, {"first": 3, "title": "层级管理", "goal": "理解派发",
                                                            "relation": "delegation"},
            {"first": 5, "title": "执行岗", "goal": "继续讲分派"},
            {"first": 6, "title": "平级讨论", "goal": "理解讨论", "relation": "exchange"}]}
        with (patch("providers.capabilities", return_value={"bailian": True}),
              patch("providers.structured", side_effect=lambda _, payload, validate, **kw: ("fixture", validate(suggestions)))):
            group = lesson_structure.plan(timing, state["brief"], 30)
        self.assertEqual(group["cuts"], [7.2, 14.5])
        timing["lesson_structure"] = group
        windows = production.storyboard_windows(timing)
        self.assertEqual(windows[1]["teaching"]["title"], "层级管理")
        self.assertIn("执行岗", windows[1]["spoken"])
        self.assertNotIn("执行岗", windows[2]["spoken"])
        self.assertTrue(storyboard_visuals.early_title({**windows[1],"title":"平级讨论"}, windows[2]))
        reviewed = production.reviewed_timing({"cuts": [7.2, 15.6]}, state, {"voice": {"seconds": 21.6}})
        self.assertEqual(reviewed["cuts"], [7.2, 15.6])
        self.assertNotIn("lesson_structure", reviewed)

    def test_approved_relations_compile_to_three_distinct_programs_and_a_tail(self):
        state = board_state()
        windows = production.storyboard_windows(state["drafts"]["timing"])
        rows = [
            {"title": "串行处理", "points": ["草稿", "复核岗"],
             "relations": [{"kind": "input","from_shot": 1,"from": "设计岗完成草稿",
                            "to": "交接给复核岗","trigger": "交接","point": 2,"from_point": 1}]},
            {"title": "层级管理", "points": ["执行岗"], "root": "主管",
             "relations": [{"kind": "delegation","from_shot": 2,"from": "主管先拆解任务",
                            "to": "并分发给执行岗","trigger": "分发","point": 1,"source_label": "主管"}]},
            {"title": "平级讨论", "points": ["设计岗", "复核岗"],
             "relations": [{"kind": "exchange","from_shot": 3,"from": "设计岗",
                            "to": "复核岗通过多轮讨论达成共识","trigger": "多轮讨论","point": 2,"from_point": 1}]},
        ]
        state["drafts"]["storyboard"] = {"shots": production.storyboard_rows(rows, windows)}
        index = {"voice": {"kind": "音频", "seconds": 21.6}}
        template = production.desk_explainer.template(production.DEFAULT)
        project = production.assemble(state, {"ratio": "16:9"}, {template["id"]: template}, index)
        first, second, third, recap = project["scenes"]
        self.assertIn("paper-handoff", {g.get("motion_component") for g in first["groups"]})
        assignment = next(l for l in second["layers"] if l["name"] == "任务派发箭头")
        self.assertEqual(assignment["motion_direction"], "down")
        arrows = [l for l in third["layers"] if l["name"] == "同级双向消息"]
        self.assertEqual([layer["motion_direction"] for layer in arrows], ["right", "left"])
        self.assertTrue(all(not layer.get("rotation") for layer in arrows))
        self.assertEqual({shot["caption_style"]["top"] for shot in (first, second, third)}, {929})
        self.assertIn("transition_in", second)
        self.assertEqual(recap["name"], "小结")
        self.assertEqual(project["audio"][0]["end"], 21.6)
        self.assertGreater(model.project_duration(project), project["audio"][0]["end"])

    def test_technical_diagram_keeps_only_explicitly_requested_actors(self):
        spoken = "主管先拆解任务，并分发给各岗位"
        row = {"role": "主管", "spoken": spoken, "relations": [{"kind": "delegation"}],
               "teaching": {"purpose": "definition", "relation": "delegation"}}
        state = board_state()
        default = dict(row)
        casting.clean(default, casting.policy(state), {}, state=state)
        self.assertEqual(default["role"], "")
        state["drafts"]["roles"]["cast"]["主管"] = "__new__"
        casting.clean(row, casting.policy(state), {}, state=state)
        self.assertEqual(row["role"], "主管")
