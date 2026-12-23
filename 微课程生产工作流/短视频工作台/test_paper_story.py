"""Exercise the animated explainer through the actual Studio project format."""

from unittest import TestCase
from unittest.mock import patch

import character_designs as designs
import character_motion
import character_skills as skills
import desk_explainer
import model
import narrative
import production
import visual_assets


class PaperStoryTests(TestCase):
    def setUp(self):
        self.images = {f"upload-{i:018x}": {"title": name + ".png", "kind": "图片",
                       "library_approved": True} for i, (_, name, *_) in enumerate(designs.DESIGNS)}
        self.profiles = skills.index_profiles(self.images)

    def stage(self, events, *, keywords=()):
        fragments = [{"start": n*2+.25, "end": n*2+1.75, "text": text} for n, (text, *_) in enumerate(events)]
        timing = {"duration": 2*len(events), "cuts": [], "cues": fragments}
        board = {"title": "工作流", "screen": "", "points": [event[0] for event in events], "keywords": list(keywords),
                 "layout": "list", "point_triggers": [event[0] for event in events],
                 "narrative": {"actions": [{"quote": text, "kind": kind, "actor": actor, "target": target,
                                             "event": text, "object": obj} for text, kind, actor, target, obj in events]}}
        rows = production.storyboard_rows([board], production.storyboard_windows(timing), generated=True)
        skills.bind(rows[0], self.profiles, tabletop=True)
        with patch("providers.structured", side_effect=ValueError):
            skills.plan_motion(rows, self.profiles)
        state = {"template": desk_explainer.ID, "drafts": {"storyboard": {"shots": rows}, "timing": timing,
                 "roles": {"cast": {}}, "audio": {"asset": "audio"}}}
        index = {**self.images, "audio": {"kind": "音频", "seconds": timing["duration"]}}
        with patch("providers.vision_settings", return_value=[]):
            project = production.assemble(state, {"name": "验收", "ratio": "16:9"},
                                          {desk_explainer.ID: desk_explainer.template("team")}, index)
        self.assertEqual(model.normalize_project(project, index), project)
        shot, = project["scenes"]
        self.assertFalse(any(layer["type"] == "image" for layer in shot["layers"]))
        self.assertLessEqual(len(shot["layers"]), 60)
        return shot

    def test_six_cast_members_survive_rename_and_use_editable_joints(self):
        for form, name, _, _, _, fingerprints in designs.DESIGNS:
            with self.subTest(name=name):
                renamed = {"title": "伙伴.png", "sha256": fingerprints[0]+"0"*48}
                self.assertEqual(visual_assets.image_usage(renamed), "character")
                look = character_motion.recognize(renamed, "character", False)
                self.assertEqual(look["form"], form)
                layers, _ = character_motion.draw(name, look, (130, 180, 520, 600), {
                    "performance": {"beats": [{"action": "react", "event": 1, "face": "surprised"}]},
                    "event_clock": [(1, 3)]}, .2, 4)
                eye = next(p for p in layers if p["name"] == "左眼")
                self.assertGreater(max(k["scale"] for k in eye["keys"]), 1)
                self.assertLess(min(k["scale"] for k in eye["keys"]), .20)
                self.assertTrue(all(p["type"] == "shape" for p in layers))
        self.assertEqual(visual_assets.image_usage({"title": "小书灵", "tags": ["场景背景"]}), "scene")

    def test_choose_visible_assets_and_honor_personal_references(self):
        recent = {"title": "知识检索小书灵_v2.png", "kind": "图片", "library_approved": True}
        profiles = skills.index_profiles({**self.images, "v2": recent, "hidden": {**recent, "library_hidden": True}})
        event = dict(actor="AI", kind="inspect", quote="核对出处")
        self.assertEqual(designs.for_role("AI", [event], profiles), "v2")
        self.assertIsNone(designs.for_role("讲师", [event], profiles))
        self.assertNotIn("hidden", profiles)
        first = list(self.images)[2]
        self.assertEqual(designs.for_role("AI", [event], skills.index_profiles({**self.images, "v2": recent}, [first])), first)

    def test_question_response_waits_and_uses_the_two_speakers(self):
        shot = self.stage([("请推荐好书", "request", "提示词指令胶囊", "AI", ""),
                           ("推荐一本", "react", "AI", "提示词指令胶囊", "")])
        self.assertIn("paper-dialogue", [g.get("motion_component") for g in shot["groups"]])
        self.assertEqual(next(p["start"] for p in shot["layers"] if p["name"] == "回应"), 2.25)
        self.assertEqual(len([p for p in shot["layers"] if p["name"].startswith("应答点")]), 3)

    def test_missing_action_track_can_recover_a_real_question_and_response(self):
        row = {"spoken": "你问AI一个问题，它回答得特别自信。", "role": ""}
        skills.bind(row, self.profiles, tabletop=True)
        cast = skills.narrative_cast(row, self.profiles, {})
        self.assertEqual([actor["role"] for actor in cast], ["你", "AI"])
        self.assertEqual(cast[1]["name"], "对话气泡伙伴")
        self.assertIsNone(narrative.dialogue({"spoken": "你问AI一个问题。"}))

    def test_mixing_variants_preserves_layout_and_uses_compatible_components(self):
        counts = {}
        row = {"start": 0, "end": 5, "anchor": .25, "spoken": "注意核实", "title": "注意",
               "points": ["核实出处"], "layout": "focus", "screen": "核实出处", "role": ""}
        shots = [production.make_scene(row, None, None, "16:9", tabletop=True, component_counts=counts)
                 for _ in range(3)]
        selected = {group.get("motion_component") for shot in shots for group in shot["groups"]}
        self.assertIn("paper-focus", selected)
        self.assertGreater(len(selected-{None, "paper-focus"}), 0)
        for shot in shots:
            self.assertTrue(any(layer.get("text") == "核实出处" for layer in shot["layers"]))

    def test_inspection_is_not_a_verdict(self):
        inspect = ("查询目录", "inspect", "知识检索小书灵", "", "目录")
        shot = self.stage([inspect])
        self.assertFalse(any(p.get("shape") == "check" or p["name"] == "不符标记" for p in shot["layers"]))
        self.assertEqual([p["name"] for p in shot["layers"] if p.get("shape") == "ring"], ["查证镜片"])
        for result, name in [("查无记录", "不符标记"), ("核对无误", "动作反馈")]:
            shot = self.stage([inspect, (result, "reject" if name == "不符标记" else "acknowledge", "知识检索小书灵", "", "")])
            self.assertEqual(next(p["start"] for p in shot["layers"] if p["name"] == name), 2.25)

    def test_verification_of_an_ai_answer_uses_a_prop_and_withholds_the_result(self):
        cues = [
            {"start": .25, "end": 1.8, "text": "条理清晰"},
            {"start": 1.8, "end": 2.4, "text": "引经据典"},
            {"start": 2.4, "end": 3.2, "text": "结果你一查"},
            {"start": 3.2, "end": 5.0, "text": "发现它一本正经地胡说八道"},
        ]
        row = {"title": "查证发现错误", "screen": "", "points": ["表面条理清晰", "查证发现胡说八道"],
               "point_triggers": ["条理清晰", "一查"], "layout": "compare", "start": 0, "end": 5.4,
               "anchor": .25, "spoken": " ".join(cue["text"] for cue in cues), "cues": cues,
               "keywords": ["放大镜"], "performers": [{"role": role} for role in ("用户", "核对者", "AI")]}
        shot = production.make_scene(row, None, None, "16:9", tabletop=True)
        self.assertIn("paper-verification", [group.get("motion_component") for group in shot["groups"]])
        layers = shot["layers"]
        self.assertFalse(any(layer.get("text") == "放大镜" for layer in layers))
        lens = next(layer for layer in layers if layer["name"] == "核验焦点")
        title = next(layer for layer in layers if layer.get("text") == "查证发现错误")
        verdict = next(layer for layer in layers if layer.get("text") == "查证发现胡说八道")
        self.assertGreaterEqual(lens["start"], 2.4)
        self.assertLess(lens["start"], verdict["start"])
        self.assertGreaterEqual(verdict["start"], 3.2)
        self.assertEqual(title["start"], verdict["start"])

    def test_handwriting_is_bound_to_each_utterance(self):
        shot = self.stage([(text, "write", "智能体任务搭子", "", "") for text in ("写下姓名", "填写单位", "补充日期")])
        layers = shot["layers"]
        self.assertEqual([p["start"] for p in layers if p["name"] == "手写内容"], [.25, 2.25, 4.25])
        ticks = lambda label: [k["t"] for k in next(p["keys"] for p in layers if p["name"] == label)]
        self.assertEqual(ticks("铅笔"), ticks("左手"))

    def test_route_exchange_and_decision_have_distinct_choreography(self):
        for kind, events in (
            ("path", [("预测下一个词", "choose", "AI", "", ""), ("接着推演", "choose", "AI", "", "")]),
            ("exchange", [("交给同事清单", "handoff", "多模态感知精灵", "智能体任务搭子", "清单")]),
            ("decision", [("核对出处", "inspect", "编辑", "", ""), ("暂缓引用", "reject", "编辑", "", "")]),
        ):
            with self.subTest(kind=kind):
                shot = self.stage(events)
                self.assertIn("paper-"+kind, [g.get("motion_component") for g in shot["groups"]])

    def test_legacy_quoted_actions_and_no_unrequested_role(self):
        event = {"role": "小书灵", "spoken": "先核对，再查证，暂时不用输入。"}
        self.assertEqual([e["quote"] for e in narrative.from_actor(event)["actions"]], ["核对"])
        self.assertIsNone(narrative.from_actor({**event, "role": ""}))
        row = {**event, "spoken": "写下姓名，再写下单位。", "start": 0, "end": 5,
               "cues": [{"start": .3, "end": 1, "text": "写下姓名"}, {"start": 3, "end": 4, "text": "写下单位"}],
               "narrative": {"actions": [{"quote": "写下"}, {"quote": "写下"}]}}
        self.assertEqual(narrative.clock(row), [(.3, 3), (3, 5)])

    def test_adopting_a_joined_board_keeps_the_cast_and_validates_the_cuts(self):
        timing = {"duration": 4, "cuts": [2], "cues": [
            {"start": .2, "end": 1.8, "text": "提问"}, {"start": 2.1, "end": 3.7, "text": "回答"}]}
        story = narrative.normalize({"actions": [{"kind": "request", "actor": "提问者",
                                     "quote": "提问", "event": "提问"}]}, "提问回答")
        row = {"title": "一次问答", "start": 0, "end": 4, "narrative": story,
               "narrative_cast": skills.narrative_cast({"narrative": story}, self.profiles, {})}
        state = {"approvals": {"timing": {}}, "drafts": {"timing": timing},
                 "guided_course": {"provided_board": [row], "template_confirmed": True, "provided_timing": timing}}
        self.assertEqual(production.course_resume(state), "storyboard")
        saved = state["drafts"].pop("storyboard")
        self.assertEqual(saved["provider"], "provided")
        self.assertEqual(saved["shots"][0]["narrative_cast"], row["narrative_cast"])
        state["drafts"]["timing"] = {**timing, "cuts": [1.9]}
        production.course_resume(state)
        self.assertNotIn("storyboard", state["drafts"])

    def test_editor_mirror_roundtrip_does_not_reverse_text(self):
        shot = {"duration": 3, "layers": [{"type": kind, "flip_x": True} for kind in ("shape", "text")]}
        first, last = model.normalize_project({"scenes": [shot]}, {})["scenes"][0]["layers"]
        self.assertTrue(first["flip_x"])
        self.assertNotIn("flip_x", last)
