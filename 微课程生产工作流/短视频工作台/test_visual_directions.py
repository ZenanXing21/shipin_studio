"""Explicit visual constraints and non-modal casting decisions."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

import asset_library
import character_quality
import model as m
import production as flow
import server
import session_memory
import visual_chat
import visual_directions as vd
from test_scene_routing import shot, state_for, PROJECT


def example():
    intro = shot("咨询", "客户提出需求，随后收到答复。", "concept")
    stats = shot("转化率", "首轮转化率45%，次轮转化率70%。", "data", start=4,
                 layout="compare", points=["首轮45%", "次轮70%"],
                 shot_spec={"kind": "data", "unit": "%", "items": [
                     {"label": "首轮", "value": 45, "trigger": "首轮"},
                     {"label": "次轮", "value": 70, "trigger": "次轮"}]})
    state = state_for([intro, stats])
    state["generation"]["shot_granularity"] = "logic"
    return state


class DirectionTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        context = m.use_account_data(Path(temp.name))
        context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)
        self.state = example()
        self.index = {"voice": {"kind": "音频", "seconds": 8}}
        self.rows = self.state["drafts"]["storyboard"]["shots"]
        self.templates = server.library(self.index, flow.DEFAULT)

    def send(self, text, **options):
        return visual_chat.handle(self.state, PROJECT, {"text": text, **options}, self.index,
                                  self.templates, Mock(), Mock(), "base")

    def test_all_styles_use_real_vertical_columns_only_for_data(self):
        self.state["visual_requirements"] = vd.parse("数据要用柱状图表示")
        for tid in [None, *[key for key in self.templates if not self.templates[key].get("motion")]]:
            with self.subTest(tid=tid):
                st = deepcopy(self.state)
                st["drafts"]["roles"] = {"template": tid}
                project = flow.assemble(st, PROJECT, self.templates, self.index)
                first, second = st["drafts"]["roles"]["composition"][:2]
                self.assertNotIn("requested", first)
                self.assertEqual(second["program"], "columns")
                self.assertEqual(len([p for p in project["scenes"][1]["layers"] if p["name"]=="数值柱"]), 2)

    def test_scope_and_action_survive_rerouting(self):
        self.state["visual_requirements"] = vd.parse("讲到咨询时，让顾客把合同递给店员。第2镜要用柱状图")
        for _ in range(2):
            self.assertEqual(asset_library.route_scenes(self.state, self.rows, {}), [])
            self.assertEqual([r["screen_type"] for r in self.rows], ["character", "data"])
            first = self.rows[0]["narrative"]["actions"][0]
            self.assertEqual([first[k] for k in ("actor","target","object")], ["顾客","店员","合同"])
        self.state["visual_requirements"] = []
        asset_library.route_scenes(self.state, self.rows, {})
        self.assertNotIn("narrative", self.rows[0])

    def test_missing_data_waits_for_supplement_and_stale_button_fails(self):
        self.send("第1镜用柱状图")
        old = self.state["visual_review"]
        self.assertTrue(old["blocked"])
        with self.assertRaisesRegex(ValueError,"画面要求"):
            flow.transition(self.state, {"action":"approve"}, self.index, self.templates, project=PROJECT)
        self.send("本月45%，上月30%")
        new = self.state["visual_review"]
        self.assertFalse(new["blocked"])
        with self.assertRaisesRegex(ValueError, "过期"):
            self.send("确认", action="visual-apply", source=old["id"])
        self.send("确认", action="visual-apply", source=new["id"])
        self.assertEqual(self.state["stage"], "storyboard")
        self.assertNotIn("visual_review", self.state)
        self.state["drafts"]["roles"] = {}
        project = flow.assemble(self.state, PROJECT, self.templates, self.index)
        self.assertEqual(sum(p["name"]=="数值柱" for p in project["scenes"][0]["layers"]), 2)

    def test_explicit_interaction_cannot_silently_fall_back(self):
        self.state["visual_requirements"] = vd.parse("第一镜必须有人物进行交互。")
        self.state["drafts"]["roles"] = {}
        with self.assertRaisesRegex(vd.Unmet, "互动"):
            flow.assemble(self.state, PROJECT, self.templates, self.index)
        self.state["stage"] = "roles"
        asset_library.route_scenes(self.state, self.rows, self.index)
        with patch("providers.capabilities", return_value={}):
            updated, _ = flow.transition(self.state, {"action":"prepare"}, self.index, self.templates, project=PROJECT)
        self.assertTrue(updated["visual_review"]["blocked"])
        self.assertEqual(updated["stage"],"roles")

    def test_no_directive_from_material_or_optional_example(self):
        for text in ("口播稿：请用柱状图展示数据", "可以出现人物互动", "什么是柱状图？", "不要用柱状图"):
            self.assertEqual(vd.parse(text), [])
        self.state["messages"] = [{"role":"assistant", "text":"请用柱状图"}]
        self.assertEqual(vd.requirements(self.state), [])

    def test_same_turn_conflict_requires_choice_then_latest_direction_wins(self):
        self.send("第2镜用柱状图，同时要有人物交互")
        self.assertTrue(self.state["visual_review"]["blocked"])
        self.send("第2镜改用条形图")
        review = self.state["visual_review"]
        self.assertFalse(review["blocked"])
        self.assertEqual(review["affected"], [{"shot":2, "label":"条形图"}])

    def test_edit_rebuilds_only_selected_scene(self):
        self.state.update(stage="edit")
        roles = self.state["drafts"]["roles"] = {}
        project = flow.assemble(self.state, PROJECT, self.templates, self.index)
        project["scenes"][0]["name"] = "手动修改的镜头名"
        requested = "条形图" if roles["composition"][1]["program"] == "columns" else "柱状图"
        self.send("第2镜换成" + requested)
        choice = self.state["visual_review"]
        with self.assertRaisesRegex(ValueError, "时间线"):
            visual_chat.handle(self.state, project, {"text":"应用","action":"visual-apply","source":choice["id"]},
                               self.index, self.templates, Mock(), Mock(), "stale")
        result = visual_chat.handle(self.state, project, {"text":"应用","action":"visual-apply","source":choice["id"]},
                                    self.index, self.templates, Mock(), Mock(), "base")
        changed = result["_candidate"]["project"]
        self.assertEqual(changed["scenes"][0], project["scenes"][0])
        self.assertEqual(changed["audio"], project["audio"])
        self.assertEqual(changed["captions"], project["captions"])
        self.assertEqual(changed["scenes"][1]["id"], project["scenes"][1]["id"])
        self.assertEqual(self.state["drafts"]["roles"]["composition"][1]["program"], vd.CHARTS[requested])

    def test_missing_target_can_be_reassigned_without_repeating_the_prompt(self):
        self.send("第8镜一定要用柱状图")
        self.assertTrue(self.state["visual_review"]["blocked"])
        self.send("是第二镜")
        pending = self.state["visual_review"]
        self.assertEqual(pending["affected"], [{"shot":2, "label":"柱状图"}])
        self.assertFalse(pending["blocked"])
        self.send("撤回", action="visual-cancel", source=pending["id"])
        self.assertNotIn("visual_review", self.state)
        self.assertNotIn("directed", self.rows[1])

    def test_editor_and_main_share_one_decision(self):
        video,_ = flow.create_video(flow.DEFAULT, "咨询", "16:9", conversation=True)
        self.state.update(id=video["id"], messages=[])
        m.save_json(flow.meta_path(video["id"]), self.state)
        def send(channel, request, text, version, **kwargs):
            return server.chat_turn({"id":video["id"], "request_id":request, "text":text, "version":version,
                                     "chat_channel":channel, **kwargs}, flow.DEFAULT, None)["state"]
        a = send("editor","set-visual","第二镜用柱状图",0)
        main = flow.read_state(video["id"])
        self.assertEqual(main["visual_review"], a["visual_review"])
        b = send("main","apply-visual","应用",main["version"],action="visual-apply",source=a["visual_review"]["id"])
        self.assertNotIn("visual_review", b)
        self.assertNotIn("visual_review", flow.read_chat(video["id"],"editor"))
        self.assertEqual(b["visual_requirements"][0]["kind"], "columns")

    def test_new_portrait_rechecked_and_never_installed_before_choice(self):
        self.state["stage"] = "roles"
        old = {"id":"rig1", "preview":"before", "look":{"mesh":{"asset":"before"}}}
        roles = self.state["drafts"]["roles"] = {"rigs":{"店员":deepcopy(old)}}
        self.index["after"] = {"kind":"图片"}
        checks = {"version":character_quality.VERSION, "trial":{"poses":32}}
        with patch("character_art.generate", return_value={"checks":checks}) as generate, \
             patch("character_art.register",return_value=({"mesh":{"asset":"after"}, "images":{}}, "after", {})):
            self.send("重新生成店员形象，穿米色衬衫")
            self.assertIn("米色",generate.call_args.args[2])
            pending = self.state["visual_review"]
            self.assertEqual(pending["new"], "after")
            self.assertNotIn("_portrait", session_memory.public_state(self.state))
            self.assertEqual(roles["rigs"]["店员"], old)
            self.send("保留原形象", action="portrait-keep", source=pending["id"])
            self.assertEqual(roles["rigs"]["店员"], old)
            self.send("重新生成店员形象，穿米色衬衫")
            self.send("使用新形象", action="portrait-use", source=self.state["visual_review"]["id"])
            self.assertEqual(roles["rigs"]["店员"]["preview"], "after")
            self.assertEqual(roles["rigs"]["店员"]["id"], "rig1")
            with self.assertRaises(ValueError):
                self.send("旧卡片",action="portrait-use",source=pending["id"])

    def test_recheck_failure_never_offers_adopt(self):
        self.state["stage"] = "roles"
        old = {"id":"rig1","preview":"before","look":{"mesh":{"asset":"before"}}}
        self.state["drafts"]["roles"] = {"rigs":{"店员":deepcopy(old)}}
        with patch("character_art.generate", side_effect=ValueError("关节未通过")):
            self.send("重新生成店员形象")
            card = self.state["visual_review"]
            self.assertNotIn("new", card)
            self.assertEqual(self.state["drafts"]["roles"]["rigs"]["店员"],old)
            with self.assertRaises(ValueError):
                self.send("使用新形象",action="portrait-use",source=card["id"])
