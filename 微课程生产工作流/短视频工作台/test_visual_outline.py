"""Regression coverage for keyword-only storyboards and enacted analogies."""
import unittest
from unittest.mock import patch

import narrative
import production as p
import providers
import storyboard_visuals
import visual_assets
import visual_outline


def state_for(*spoken, template="desk-metaphor", actors=True):
    cues = [{"start":i*4, "end":(i+1)*4, "text":text} for i,text in enumerate(spoken)]
    return {"id":"outline", "brief":"提取关键词，用动作表现逻辑与比喻", "use_library":False,
            "use_characters":actors, "template":template, "drafts":{
                "audio":{"script_text":" ".join(spoken), "asset":"voice"},
                "timing":{"cues":cues, "duration":len(spoken)*4, "cuts":[c["start"] for c in cues[1:]]},
                "roles":{"cast":{}}}}


def assemble(state, reply=None):
    drafts = state["drafts"]
    template = state["template"]
    templates = {template:p.builtin_template(p.DEFAULT, {}, template)} if template else {}
    index = {"voice":{"kind":"音频","seconds":drafts["timing"]["duration"]}}
    with patch("providers.structured", side_effect=reply or (lambda *a, **k:("local",None))), \
            patch("providers.capabilities", return_value={}), patch("session_memory.design_context",return_value=[]):
        drafts["storyboard"] = p.storyboard(state,index)
        rows = drafts["storyboard"]["shots"]
        drafts["storyboard"]["shots"] = p.storyboard_rows(rows, rows)
        project = p.assemble(state, {"ratio":"16:9"}, templates, index)
    return project, drafts["roles"]["composition"]


class VisualOutlineTests(unittest.TestCase):
    def test_diagram_surfaces_are_not_cast_as_people(self):
        def generate(prompt, data, validate, **kwargs):
            return "fixture", validate({"shots":[{
                "shot":1, "title":"序列", "points":["首项","规则","下一个数"],
                "metaphor":{"quote":"接续","change":"延伸"},
                "narrative":{"actions":[
                    {"actor":"操作者","kind":"type","target":"输入框","quote":"给出首项","event":"填写首项"},
                    {"actor":"引擎","kind":"write","target":"文本行","quote":"接续下一个数","event":"自动生成"}]}}]})
        _, (shot,) = assemble(state_for("给出首项，按规则接续下一个数"), generate)
        self.assertEqual(shot["scene"]["roles"], ())
        self.assertFalse(shot["actual"]["characters"])
        self.assertEqual(shot["program"], "chain")

        # A prop can intentionally be a speaking character in the same story.
        story = narrative.normalize({"actions":[
            {"actor":"读者","kind":"request","target":"文档","quote":"问文档","event":"提问"},
            {"actor":"文档","kind":"react","quote":"主动回答","event":"开口"}]}, "读者问文档，文档主动回答")
        self.assertEqual(story["actions"][0]["target"], "文档")

    def test_example_does_not_turn_a_request_into_redundant_text(self):
        calls = []
        def generate(prompt, data, validate, **kwargs):
            if "windows" not in data:
                return "fixture", None
            calls.append(data)
            return "fixture", validate({"shots":[{
                "shot":1, "title":"资料请求", "points":["发起请求","资料"],
                "relations":[{"kind":"example","point":1,"from_shot":1,"from":"举个例子",
                              "to":"比如你让助手提供资料","trigger":"提供资料"}]}]})
        state = state_for("举个例子，比如你让助手提供资料")
        _, (shot,) = assemble(state, generate)
        self.assertEqual(len(calls), 1)
        self.assertEqual(shot["program"], "dialogue")
        row, = state["drafts"]["storyboard"]["shots"]
        self.assertEqual(row["relations"][0]["kind"], "example")
        self.assertFalse(row["screen"])

    def test_implicit_handoff_and_two_checks_use_their_own_action_clocks(self):
        def generate(prompt, data, validate, **kwargs):
            if "windows" not in data:
                return "fixture", None
            return "fixture", validate({"shots":[
                {"shot":1, "title":"助理比喻", "points":["困惑"], "narrative":{"actions":[
                    {"kind":"other","actor":"助理","quote":"感到困惑","event":"发愣"}]}},
                {"shot":2, "title":"交接", "points":["交付","复核"], "narrative":{"actions":[
                    {"kind":"handoff","actor":"助理","target":"主管","quote":"助理交付","object":"草稿","event":"递交"},
                    {"kind":"inspect","actor":"主管","quote":"主管复核","event":"复核"}]}},
                {"shot":3, "title":"核对", "points":["地址","税号"], "narrative":{"actions":[
                    {"kind":"inspect","actor":"主管","quote":"核对地址","event":"检查地址"},
                    {"kind":"inspect","actor":"主管","quote":"核实税号","event":"验证税号"}]},
                 "relations":[{"kind":"parallel","from_shot":3,"point":2,"from_point":1,
                               "from":"核对地址","to":"核实税号","trigger":"税号"}]}]})
        state = state_for("把它当成一个偶尔会感到困惑的助理","助理交付后主管复核","核对地址，再核实税号")
        project, log = assemble(state, generate)
        self.assertEqual([s["program"] for s in log], ["ponder","exchange","search"])
        self.assertIn("助理", log[0]["actual"]["labels"])
        self.assertNotIn("助理比喻", log[0]["actual"]["labels"])
        self.assertEqual(project["captions"],state["drafts"]["timing"]["cues"])
        _, hand, check = project["scenes"]
        self.assertIn("交付页", [t["name"] for t in hand["layers"]])
        self.assertNotIn("草稿", log[1]["actual"]["labels"])
        sheet = next(t for t in hand["layers"] if t["name"] == "交接物件")
        grips = [g["rig"]["contacts"] for g in hand["groups"] if g.get("rig")]
        self.assertEqual(len(grips), 2)
        meeting = sheet["keys"][2]
        hands = [x for grip in grips for t,x,_ in grip if t == meeting["t"]]
        self.assertEqual(len(hands), 2)
        self.assertLess(abs(sum(hands)/2 - (meeting["x"]+sheet["w"]/2)), 15)
        self.assertTrue(any(grip[-1][0] == sheet["keys"][-1]["t"] for grip in grips))
        lens = next(t for t in check["layers"] if t["name"] == "查证镜片")
        self.assertGreaterEqual(len(lens["keys"]), 6)
        self.assertFalse({"动作反馈","不符标记"} & {t["name"] for t in check["layers"]})

    def test_failed_batch_has_real_keywords_and_timed_actions_instead_of_placeholders(self):
        state = state_for("你给它一个开头 它就根据概率去猜下一个词是什么",
                          "大多数时候它猜得很准 但有时候 它会顺着一条错误的路径一路狂奔",
                          "越编越离谱 而且它自己完全没有意识到自己在犯错",
                          "比如你让它推荐一本书 它可能会给你捏造一个听起来")
        def broken(prompt, data, validate):
            raise providers.StructuredError("invalid", invalid_response=True)
        project, log = assemble(state, broken)
        self.assertEqual(["chain","drift","amplify","dialogue"], [r["program"] for r in log])
        self.assertTrue(all(r["actual"]["labels"] for r in log))
        self.assertTrue(all("本地提取" in r["review_note"] for r in state["drafts"]["storyboard"]["shots"]))
        self.assertTrue(all(not visual_outline.placeholder(t) for r in log for t in r["actual"]["labels"]))
        self.assertEqual(project["captions"],state["drafts"]["timing"]["cues"])
        self.assertGreater(len(log[-1]["actual"]["characters"]),0)

    def test_model_repairs_missing_number_and_short_sentence_only(self):
        state = state_for("入库时核查货物数量","你可以直接查找订单","客户填写退货原因","交付之前打印凭证")
        requests = []
        def generate(prompt, data, validate):
            requests.append([v["shot"] for v in data["windows"]])
            self.assertIn("关键词",prompt)
            if "repair" in data:
                self.assertNotIn("library",data)
                return "fixture",validate({"shots":[{"shot":"2","title":"查询","points":["订单"]},
                                                    {"shot":3,"title":"退货","points":["原因"]}]})
            return "fixture",validate({"shots":[{"shot":"4","title":"交付","points":["凭证"]},
                {"shot":1,"title":"入库","points":["数量"]},{"shot":2,"title":"查询","points":["你可以直接查找订单"]}]})
        _,log = assemble(state,generate)
        self.assertEqual(requests,[[1,2,3,4],[2,3]])
        self.assertEqual([r["scene"]["title"] for r in log],["入库","查询","退货","交付"])
        self.assertFalse(any("你可以直接查找订单" in r["actual"]["labels"] for r in log))

    def test_prefer_enacted_metaphor_across_styles_without_forcing_a_character(self):
        for style in ("desk-metaphor","mg-code-curve","mg-frosted-glass",None):
            for actors in (False,True):
                with self.subTest(style=style,actors=actors):
                    s = state_for("把它当成一个很努力但偶尔会犯迷糊的实习生",template=style,actors=actors)
                    _, (shot,) = assemble(s)
                    self.assertEqual(len(shot["actual"]["characters"]), int(actors))
                    if actors:
                        self.assertEqual(shot["program"],"ponder")
                        self.assertEqual(shot["scene"]["roles"],("实习生",))
                        self.assertIn("迷糊", shot["scene"]["actions"][0]["quote"])
                        if style == "mg-code-curve":
                            self.assertTrue(shot["actual"]["art"])

    def test_keep_source_out_of_screen_and_reject_a_rhetorical_cause(self):
        spoken = "为什么会这样呢 因为计算机可以逐个做预测"
        window = {"spoken":spoken,"start":0,"end":4,"cues":[],"anchor":0}
        link = {"kind":"cause","from_shot":1,"from":"为什么会这样呢","to":"计算机可以逐个做预测","point":2}
        self.assertEqual(storyboard_visuals.relations([link],[window],0,2),[])
        old = {"title":"要点 9", "review_note":"模型未补齐", **window}
        fresh = storyboard_visuals.review_copy(old,8)
        self.assertFalse(visual_outline.placeholder(fresh["title"]))
        self.assertNotEqual(old["title"],fresh["title"])
        self.assertIsNone(visual_outline.metaphor({"quote":"不存在","change":"偏离"},spoken))

    def test_model_metaphor_changes_the_program_without_topic_matching(self):
        def generate(prompt,data,validate):
            return "fixture",validate({"shots":[{"shot":1,"title":"协作","points":["上游","下游"],
                "point_triggers":["上游","下游"],"metaphor":{"quote":"接棒","change":"延伸"}}]})
        state = state_for("上游交付，下游接棒", template="mg-flat-cartoon")
        _,(shot,) = assemble(state,generate)
        self.assertEqual(shot["program"],"chain")
        self.assertTrue(any(t["name"]=="接续字块" and t.get("keys") for t in _["scenes"][0]["layers"]))

    def test_automatic_illustration_must_not_replace_logic_or_suppress_explicit_requests(self):
        row = {"title":"选择","visual":"按条件展开分支","spoken":"分叉","metaphor":{"quote":"分叉","change":"分歧"}}
        proposal = {1:{"shot":1,"kind":"illustration","name":"场景","prompt":"示意图"}}
        self.assertEqual(visual_assets.plan_images({}, [row],{},True,planned=proposal)[0],[None])
        row["visual"] = "需要插画表现本地风景"
        self.assertIsNotNone(visual_assets.plan_images({},[row],{},True,planned=proposal)[0][0])

    def test_animated_character_does_not_get_a_negated_illustration(self):
        row = {"title":"校对员","role":"校对员","narrative_cast":[{"role":"校对员"}],
               "visual":"用角色动画表演核对，而非生成整幅插画。"}
        state = {"brief":"用代码动画，不要生成整幅图片。"}
        for proposal in ({}, {1:{"kind":"illustration","name":"校对员"}}):
            self.assertEqual(visual_assets.plan_images(state,[row],{},True,planned=proposal)[0],[None])
        row["visual"] = "不要整幅插画，背景需要实拍照片"
        self.assertEqual(visual_assets.plan_images({},[row],{},True,planned={})[0][0]["kind"],"photo")

    def test_duplicate_edges_do_not_trigger_repair_but_a_fabricated_one_does(self):
        link = {"kind":"parallel","point":"2","from_point":"1","from_shot":"1","from":"工号","to":"姓名"}
        refs = [{"spoken":"检查工号与姓名","cues":[]}]
        valid = storyboard_visuals.relations([link, link],refs,0,2)
        self.assertEqual(len(valid),1)
        self.assertFalse(storyboard_visuals.unmatched_relations([link,link],valid))
        self.assertTrue(storyboard_visuals.unmatched_relations([link,{**link,"to":"年龄"}],valid))

    def test_no_model_keeps_qualifiers_and_does_not_invent_cause(self):
        self.assertEqual(visual_outline.short_label("你可以不用检查就直接放行","你可以不用检查就直接放行",["检查"]), "")
        _, shots = assemble(state_for("先核验凭证，再更新库存","因为库存不足所以暂停发货"))
        self.assertEqual([s["scene"]["intent"] for s in shots],["sequence","cause"])

    def test_grounded_missing_and_accumulation_beats_survive_the_video_style(self):
        def generate(prompt, data, validate):
            return "fixture", validate({"shots":[
                {"shot":1, "title":"入场券", "keywords":["姓名","日期"],
                 "metaphor":{"quote":"空着","change":"缺口"}},
                {"shot":2, "title":"资料包", "points":["照片","文档"],
                 "metaphor":{"quote":"摞起来","change":"累积"}}]})
        _, log = assemble(state_for("姓名和日期都填了，地址空着", "照片与文档摞起来",
                                    template="mg-code-curve"), generate)
        self.assertEqual([v["program"] for v in log], ["missing","accumulate"])
        self.assertTrue(all(not s["actual"]["characters"] for s in log))

    def test_no_subject_blocks_assembly_but_legacy_condition_is_recoverable(self):
        with self.assertRaisesRegex(ValueError, "第 1 镜缺少可用关键词"):
            assemble(state_for("嗯"))
        prior = {"title":"要点 7", "spoken":"如果库存不足，就暂停发货"}
        restored = storyboard_visuals.review_copy(prior, 6)
        self.assertEqual(restored["relations"][0]["from_shot"], 7)
        self.assertEqual(restored["root"], "库存不足")
        self.assertFalse(visual_outline.infer("库存不足不会导致下架")[0])
