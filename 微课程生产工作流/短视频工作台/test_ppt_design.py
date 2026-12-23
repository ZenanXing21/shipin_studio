from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import model as m
import ppt_design
import pptx_templates
import production as flow
import server
from test_template_library import template_pptx


class PresentationDesignTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        for name, value in (("DATA", Path(temp.name)), ("LIBRARY", Path(temp.name)/"library")):
            override = patch.object(m, name, value)
            override.start()
            self.addCleanup(override.stop)
        self.source = m.register_asset("课程.pptx", template_pptx())["id"]
        self.index = m.asset_index()
        flow.add_assets(flow.DEFAULT, [self.source])

    def test_visible_order_and_click_effect(self):
        path = m.DATA/"slides.pptx"
        with ZipFile(BytesIO(template_pptx())) as src, ZipFile(path, "w") as dst:
            for name in src.namelist():
                data = src.read(name)
                if name == "ppt/slides/slide2.xml":
                    data = data.replace(b"<p:sld ", b'<p:sld show="0" ')
                if name == "ppt/slides/slide1.xml":
                    data = data.replace(b"<p:cNvPr ", b'<p:cNvPr id="42" ').replace(b"</p:sld>", (
                        b'<p:timing><p:animEffect filter="wipe(right)"><p:cBhvr><p:cTn dur="350"/>'
                        b'<p:tgtEl><p:spTgt spid="42"/></p:tgtEl></p:cBhvr></p:animEffect></p:timing></p:sld>'))
                dst.writestr(name, data)
        script = flow.ppt_source(path)
        self.assertIn("第 2 页", script)
        self.assertNotIn("模板封面", script)
        draft, pictures, _ = pptx_templates.read(path, path.name)
        deck, _ = pptx_templates.materialize(draft, pictures, self.index)
        shot, = deck["scenes"]
        self.assertEqual(shot["ppt_page"]["number"], 2)
        self.assertEqual(shot["ppt_page"]["effects"], 1)
        label = next(v for v in shot["layers"] if v.get("text") == "第二页要点")
        self.assertEqual(label["motion"], "reveal")
        self.assertAlmostEqual(label["motion_duration"], .35)
        with self.assertRaisesRegex(ValueError, "已隐藏"):
            ppt_design.configure(deck, {"opening": 1})

    @patch("conversation.semantic_route", return_value=None)
    @patch("providers.capabilities", return_value={})
    def test_chat_preview_selection_and_reuse(self, *_):
        state, _ = flow.create_video(flow.DEFAULT, "课件模板", "16:9", conversation=True)
        def turn(action, text, **extra):
            return server.chat_turn({"id": state["id"], "version": state["version"], "action": action,
                                     "text": text, "request_id": "check-"+action, **extra}, flow.DEFAULT, None)["state"]
        state = turn("draft-motion-template", "用这份 PPT 设计动效模板", refs=[self.source])
        message = state["messages"][-1]
        deck = message["artifact"]["project"]
        self.assertEqual(deck["ppt_origin"], self.source)
        self.assertEqual(deck["ppt_style"], dict(mode="source", opening=1, body=0, closing=0))
        self.assertNotIn("模板封面", str(ppt_design.brief(deck)))
        opts = {**deck["ppt_style"], "body": 2, "closing": -1}
        state = turn("select-template", "采用这套 PPT 版式", source=message["id"], ppt_options=opts)
        selected = state["guided_course"]["template_project"]
        self.assertEqual(selected["ppt_style"], opts)
        self.assertTrue(state["guided_course"]["template_confirmed"])
        self.index = m.asset_index()
        tid = flow.save_template(flow.DEFAULT, "参考课", selected, self.index, animated=True)["id"]
        template = flow.read_template(flow.DEFAULT, tid, self.index)
        self.assertEqual(template["project"]["ppt_style"], opts)
        titles = ["新课入门", "准备材料", "提交申请", "办理须知"]
        rows = flow.storyboard_rows(
            [dict(title=t, points=[t], keywords=[t], visual=t, layout="focus") for t in titles],
            [dict(start=i*3, end=i*3+3, anchor=i*3, spoken=t, cues=[]) for i, t in enumerate(titles)],
            generated=True)
        other = {"folder": flow.DEFAULT, "template": tid, "brief": "新课", "refs": [], "drafts": {
            "audio": {"asset": "voice"}, "storyboard": {"shots": rows}, "roles": {"cast": {}}, "timing": {"cues": []}}}
        self.index["voice"] = {"kind": "音频", "seconds": 12}
        project = flow.assemble(other, {"name": "新课", "ratio": "16:9"}, {tid: template}, self.index)
        pages = [r["ppt"] for r in other["drafts"]["roles"]["composition"]]
        self.assertEqual([p["number"] for p in pages], [1, 2, 2, 1])
        self.assertEqual([p["phase"] for p in pages], ["opening", "body", "body", "closing"])
        layers = [v for s in project["scenes"] for v in s["layers"]]
        self.assertEqual(len(layers), len({v["id"] for v in layers}))
        text = " ".join(v.get("text", "") for v in layers)
        self.assertNotIn("模板封面", text)
        self.assertNotIn("第二页要点", text)
        self.assertIn("办理须知", text)

    def test_compare_only_the_narrated_records(self):
        data = [["任务", "评分", "结论"], ["调研客户", "21", "通过"], ["采购", "16", "暂停"], ["沟通反馈", "18", "复核"]]
        shot = {"duration": 5, "ppt_page": {"number": 8, "role": "table"}, "layers": [
            dict(type="text", text=text, w=320, ppt_cell=[1, r, c], start=0, end=5, ppt_fill="#aa3322" if r==3 else "#ffffff")
            for r, line in enumerate(data) for c, text in enumerate(line)]}
        self.assertFalse(ppt_design.evidence(shot, "申请审批"))
        hits = ppt_design.evidence(shot, "对比沟通反馈和调研客户")
        self.assertEqual(hits, [3, 1])
        detail = ppt_design.matrix_detail(shot, {"title": "评价差异"}, 6, hits)
        labels = {v["text"]: v for v in detail["layers"]}
        self.assertEqual(set(labels), set(data[0]+data[1]+data[3]))
        self.assertEqual(labels["18"]["ppt_fill"], "#aa3322")
        self.assertLess(labels["18"]["start"], labels["21"]["start"])
        self.assertEqual(len(shot["layers"]), 12)

    def test_path_and_options_are_bounded(self):
        for opts in [{"opening": -1}, {"body": True}, {"closing": -2}, {"mode": "unknown"}]:
            with self.assertRaises(ValueError):
                m.ppt_options(opts)
        with self.assertRaisesRegex(ValueError, "路径"):
            m.normalize_shot({"duration": 5, "layers": [
                {"type": "shape", "shape": "rect", "ppt_path": "M0 0<bad/>"}]}, {}, set())

    def test_topic_warnings_use_the_current_deck_without_rewriting_it(self):
        def page(number, title, body):
            return {"ppt_page": {"number": number}, "layers": [
                {"template_field": "title", "text": title, "ppt_part": "body"},
                {"text": body, "ppt_part": "body"}]}
        slides = [page(2, "售前工作指南", "售前调研"), page(4, "售后工作指南", "售后支持"),
                  page(7, "售后工作流程", "仅讨论售前调研")]
        note = "售前需要调研客户需求，准备相关材料。"
        checks = pptx_templates.check_topics(slides, {2: note, 4: note})
        self.assertTrue(any("第 4 页与第 2 页" in text for text in checks))
        self.assertTrue(any("第 4 页标题" in text and "讲者备注" in text for text in checks))
        self.assertTrue(any("第 7 页标题" in text and "正文" in text for text in checks))
        self.assertEqual(slides[-1]["layers"][0]["text"], "售后工作流程")
        self.assertEqual(pptx_templates.check_topics(slides[:2], {}), [])

    def test_single_shot_keeps_the_body_instead_of_diverting_to_cover(self):
        from types import SimpleNamespace
        deck = dict(ppt_style=dict(opening=1, closing=-1, body=0), scenes=[
            {"ppt_page": {"number": n, "role": role}, "layers": []}
            for n, role in enumerate(("cover", "content"), 1)])
        shot, phase = ppt_design.choose(deck, SimpleNamespace(number=1, intent="focus"), 1, False)
        self.assertEqual((shot["ppt_page"]["number"], phase), (2, "body"))

