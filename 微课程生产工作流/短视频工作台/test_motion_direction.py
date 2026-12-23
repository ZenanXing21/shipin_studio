"""Film-wide motion choices, semantic beats and grounded demonstrations."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import logical_shots
import model
import motion_sync
import narrative
import providers
import scene_continuity
import scene_library
import scene_routing
import scene_schema
import storyboard_visuals
import visual_outline
from test_scene_routing import FLAT, PROJECT, flow, mg_styles, shot, state_for


def diagram(number, points, edges, *, layout="cause", kind="cause"):
    links = [{"kind":kind, "from_shot":number, "from_point":a, "point":b,
              "from":points[a-1], "to":points[b-1], "trigger":points[b-1],
              "condition":"", "source_label":points[a-1]} for a,b in edges]
    row = shot("处理方案", "。".join(points), "concept", start=6*(number-1), duration=6,
               layout=layout, relations=links, keywords=[], points=points, point_triggers=points,
               shot_spec={"kind":"concept", "items":[]})
    row["screen_type"] = scene_routing.route(row)
    return row


class DirectionTests(TestCase):
    def setUp(self):
        self.enterContext(model.use_account_data(Path(self.enterContext(TemporaryDirectory()))))

    def assemble(self, rows, *, ratio="16:9"):
        state = state_for(rows)
        state["generation"]["shot_granularity"] = "logic"
        state["drafts"]["roles"] = {}
        project = flow.assemble(state,{**PROJECT,"ratio":ratio}, {FLAT:mg_styles.item(FLAT,flow.DEFAULT)},
                                {"voice":{"kind":"音频","seconds":rows[-1]["end"]}})
        return project["scenes"], state["drafts"]["roles"]["composition"]

    def test_first_and_third_shots_vary_by_structure_even_in_one_style(self):
        rows = [diagram(1, ["负载增加","服务过慢"], [(1,2)]),
                diagram(2, ["录入信息","复核材料"], [(1,2)], layout="flow",kind="sequence"),
                diagram(3, ["并行执行","缩短工期","双人审核","减少漏项"], [(1,2),(3,4)])]
        for ratio in ("16:9","9:16"):
            with self.subTest(ratio=ratio):
                scenes, record = self.assemble(rows, ratio=ratio)
                self.assertEqual(len(set(r["motion_family"] for r in record)), 3)
                self.assertEqual(record[2]["program"], "cause-pairs")
                self.assertEqual(record[2]["style"], FLAT)
                arrows = [p for p in scenes[2]["layers"] if p["name"] == "独立因果箭头"]
                self.assertEqual(len(arrows), 2)
                self.assertLess(arrows[0]["start"], arrows[1]["start"])
                self.assertEqual(scene_continuity.chain(rows[2]), "")

    def test_repeated_path_gets_a_different_compatible_renderer(self):
        rows = [diagram(1, ["账户异常","无法登录"], [(1,2)]),
                diagram(2, ["桌面","手机"], [(1,2)],layout="compare",kind="contrast"),
                diagram(3, ["带宽不足","下载缓慢"], [(1,2)])]
        scenes, record = self.assemble(rows)
        self.assertEqual([r["program"] for r in record[::2]], ["cause","impact-chain"])
        self.assertTrue(any(p["name"] == "影响传导" for p in scenes[-1]["layers"]))
        self.assertEqual(self.assemble(rows)[1][0]["program"], "cause")

    def test_matching_continuation_can_repeat_but_renamed_path_is_still_a_repeat(self):
        library = scene_library.Library()
        library.task = ("sequence","process")
        library.remember(scene_library.Template("实际执行", component="step-cards"), executed="steps")
        library.continuing = True
        self.assertEqual(library.vary("timeline", ("timeline","steps","step-cards")), "steps")
        library.task = ("cause","why")
        self.assertEqual(library.vary("cause", ("cause","impact-chain")), "impact-chain")
        self.assertEqual(library.vary("timeline", ("timeline","step-cards")), "step-cards")

    def test_branch_or_shared_source_is_not_two_independent_pairs(self):
        row = diagram(1, ["天气变化","道路积水","拥堵","延误"], [(1,2),(1,3)])
        self.assertFalse(scene_library.causal_pairs(row["relations"], 4))
        row["relations"][1].update(kind="condition",from_point=3)
        self.assertFalse(scene_library.causal_pairs(row["relations"],4))

    def test_unique_spoken_anchor_survives_condensed_screen_copy(self):
        row = diagram(1, ["信息核查","结果准确"],[(1,2)])
        row.update(shot_granularity="logic",cues=[
            {"text":"信息核查","start":0,"end":1},{"text":"更加可靠","start":4.4,"end":6}])
        row["relations"][0]["trigger"] = "更加可靠"
        self.assertEqual(motion_sync.arrange(row,row["points"],0,6)[1]["start"],4.4)
        row["cues"][0]["text"] += "更加可靠"
        self.assertEqual(motion_sync.arrange(row,row["points"],0,6)[1]["start"],0)

    def test_retrieval_requires_a_real_action_and_tracks_its_time(self):
        row = diagram(1, ["报告","检索","摘录","结论"],[(1,2),(2,3),(3,4)],layout="flow",kind="sequence")
        scenes, record = self.assemble([row])
        self.assertEqual(record[0]["program"],"reference-search")
        scan = next(p for p in scenes[0]["layers"] if p["name"] == "定位段落")
        result = next(p for p in scenes[0]["layers"] if p["name"] == "输出结果")
        self.assertTrue(0 < scan["start"] < scan["keys"][-1]["t"] < result["start"] < 6)
        row["spoken"] = "报告无需检索，摘录结论"
        self.assertNotEqual(self.assemble([row])[1][0]["program"],"reference-search")

    def test_omitted_comparison_is_recovered_even_after_model_planning(self):
        before = "这样做有几个明显的好处。首先能节省成本，其次能保证质量。"
        after = "所以你可以这样理解，传统的方法要靠人工。\n而现在可以借助工具完成工作。"
        with patch.object(providers, "capabilities", return_value={providers.TEXT_ORDER[0]: True}), \
                patch.object(providers, "structured", return_value=("model",[(0,{"source":"model"})])):
            sections = logical_shots.sections(before+after,"")
        self.assertEqual([at for at, _ in sections],[0,len(before)])
        self.assertEqual(len(logical_shots.sections(before+"所以你可以这样理解。","",use_model=False)),1)

    def test_recovered_action_needs_a_person_and_a_rig(self):
        row = shot("核查记录","一名员工翻阅报告，核对信息。","concept",layout="list")
        row["narrative"] = narrative.spoken_performance(row)
        row["screen_type"] = scene_routing.route(row)
        self.assertEqual(row["screen_type"],"character")
        with patch("casting.design",side_effect=AssertionError("no stock character")):
            scenes, record = self.assemble([row])
        self.assertEqual(record[0]["assets"]["actors"],[])
        self.assertTrue(any(l.get("text") for l in scenes[0]["layers"]))
        self.assertIsNone(narrative.spoken_performance({"spoken":"系统读取记录，模型给出答复。"}))
        self.assertIsNone(narrative.spoken_performance({"spoken":"一名员工不要翻阅资料。"}))
        self.assertEqual(scene_schema.describe({**row,"layout":"compare"},1).screen_type,"diagram")

    def test_full_local_board_uses_logic_not_line_breaks(self):
        lines = ["如果让一个人去参加考试，却不让他带参考资料，他只能凭记忆答题，记错了就只能猜测。",
                 "为了解决这个问题，我们可以先去文档中快速搜索，找到相关的段落，最后整理出结论。",
                 "这样做有几个明显的好处。首先，记录可以自动归档，减少遗漏。其次，文档可以随时更新，避免重复录入。",
                 "所以你可以这样理解，传统方法像一个全凭记忆力的人，而新方法就像一个允许开卷考试的人。"]
        text = "".join(lines)
        for parts in (lines, [text]):
            state = state_for([shot("材料",s,"concept",start=24*i/len(parts),duration=24/len(parts))
                               for i,s in enumerate(parts)])
            state["generation"]["shot_granularity"] = "logic"
            state["drafts"]["audio"]["script_text"] = text
            state["drafts"].pop("storyboard")
            with patch("providers.structured",return_value=("local",None)),patch("providers.capabilities",return_value={}):
                board = flow.course_storyboard(state,{})
            self.assertEqual([r["screen_type"] for r in board["shots"]],["character","diagram","diagram","diagram"])
            self.assertEqual(board["shots"][0]["narrative"]["actions"][0]["kind"],"write")
            self.assertEqual([r["layout"] for r in board["shots"][1:]],["flow","relations","compare"])
            self.assertTrue(scene_library.causal_pairs(board["shots"][2]["relations"],4))

    def test_benefits_are_not_causal_without_evidence(self):
        plan = visual_outline.logic_outline("好处有两种。首先，支持文件。其次，支持图片。",1)
        self.assertFalse(any(r["kind"]=="cause" for r in plan.get("relations", ())))

    def test_generated_diagram_and_alias_do_not_erase_spoken_action(self):
        text = "如果让一个人去参加考试，却不让他带参考资料，他只能凭记忆答题，记错了就只能猜测。"
        for alias in ("", "模拟考生"):
            row = diagram(1,["准备","失误","猜测","考试"],[(2,3),(1,4)],layout="relations")
            row.update(spoken=text,visual_spoken=text,role=alias)
            row["relations"][1]["kind"] = "example"
            storyboard_visuals.direct_logic(row,0,actors=True)
            self.assertEqual(scene_routing.route(row),"character")
            self.assertIn("凭记忆答题",row["points"])
            self.assertEqual([a["kind"] for a in row["narrative"]["actions"]],["write","think"])
            # Every extracted step must still be grounded after the approval round trip.
            approved, = flow.storyboard_rows([row],[row])
            self.assertEqual(scene_routing.route(approved),"character")
        row.pop("narrative")
        storyboard_visuals.direct_logic(row,0,actors=False)
        self.assertNotIn("narrative",row)

    def test_director_preserves_two_independent_results_as_one_task(self):
        a = "这样做有两个好处。首先，记录可以自动归档，减少遗漏。"
        b = "其次，文档可以随时更新，避免重复录入。"
        c = "下面我们看另一个案例。"
        starts = [(0,{}),(len(a),{}),(len(a+b),{})]
        self.assertEqual([i for i,_ in logical_shots.keep_paired_benefits(a+b+c,starts)],[0,len(a+b)])
        no_evidence = "其次，我们去看看其他内容。"
        self.assertEqual(logical_shots.keep_paired_benefits(a+no_evidence,starts[:2]),starts[:2])

    def test_named_transfer_recovers_both_people_and_the_correct_prop(self):
        row = shot("流转", "员工把合同递给主管。", "concept", layout="flow")
        row["narrative"] = narrative.spoken_performance(row)
        self.assertEqual(scene_routing.route(row),"character")
        action = row["narrative"]["actions"][0]
        self.assertEqual((action["actor"], action["object"], action["target"]), ("员工","合同","主管"))
        self.assertIsNone(narrative.spoken_performance({"spoken":"员工把合同交给系统。"}))
        self.assertIsNone(narrative.spoken_performance({"spoken":"不要让员工把合同递给主管。"}))
        self.assertIsNone(narrative.spoken_performance({"spoken":"员工把合同递给主管。","layout":"compare"}))
        self.assertIsNone(narrative.spoken_performance({"spoken":"员工把合同递给主管。","layout":"software"}))

    def test_analogy_never_turns_a_handbook_into_a_performer(self):
        row = {"spoken":"就像是一个允许开卷考试的学霸 它不仅聪明 而且手边有一本参考手册 遇到问题翻一翻"}
        visual_outline.ground_analogy(row)
        self.assertNotIn("narrative", row)
        row["spoken"] = "就像一位选手，先核对号码。"
        visual_outline.ground_analogy(row)
        self.assertEqual(row["role"], "选手")
