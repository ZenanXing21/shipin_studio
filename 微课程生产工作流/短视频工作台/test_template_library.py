from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from PIL import Image

import model as m
import desk_explainer
import production as flow
import pptx_templates
import server


def template_png():
    raw = BytesIO()
    Image.new("RGB", (24, 12), "#187450").save(raw, "PNG")
    return raw.getvalue()


def template_docx():
    out = BytesIO()
    with ZipFile(out, "w") as archive:
        archive.writestr("word/document.xml", '''
            <w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
              <w:body>
                <w:p><w:r><w:t>新员工安全培训</w:t></w:r></w:p>
                <w:p><w:r><w:t>识别风险，规范操作</w:t></w:r></w:p>
              </w:body>
            </w:document>'''.strip())
    return out.getvalue()


def template_pptx():
    ns = " ".join(f'xmlns:{prefix}="{uri}"' for prefix, uri in pptx_templates.NS.items())
    transform = '<a:xfrm><a:off x="914400" y="457200"/><a:ext cx="4572000" cy="914400"/></a:xfrm>'
    picture_transform = '<a:xfrm><a:off x="914400" y="2100000"/><a:ext cx="4572000" cy="2286000"/></a:xfrm>'
    picture = (f'<p:pic><p:nvPicPr><p:cNvPr name="示例图片"/></p:nvPicPr>'
               f'<p:blipFill><a:blip r:embed="pic"/></p:blipFill><p:spPr>{picture_transform}</p:spPr></p:pic>')

    def relationships(*items):
        return '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">' + "".join(
            f'<Relationship Id="{identifier}" Type="{pptx_templates.NS["r"]}/{kind}" Target="{target}"/>'
            for identifier, kind, target in items) + '</Relationships>'

    def slide(title, more=""):
        placeholder = "<p:nvPr><p:ph type=\"title\"/></p:nvPr>" if more else ""
        return (f'<p:sld {ns}><p:cSld><p:spTree><p:sp><p:nvSpPr><p:cNvPr name="页标题"/>{placeholder}'
                f'</p:nvSpPr><p:spPr>{"" if more else transform}<a:prstGeom prst="roundRect"/>'
                '<a:solidFill><a:srgbClr val="B7DFCA"/></a:solidFill></p:spPr>'
                '<p:txBody><a:bodyPr lIns="0" tIns="0"/><a:p><a:r><a:rPr sz="2400" b="1">'
                '<a:solidFill><a:srgbClr val="123456"/></a:solidFill></a:rPr>'
                f'<a:t>{title}</a:t></a:r></a:p></p:txBody></p:sp>{more}</p:spTree></p:cSld></p:sld>')

    out = BytesIO()
    with ZipFile(out, "w") as archive:
        archive.writestr("ppt/presentation.xml", f'<p:presentation {ns}><p:sldIdLst><p:sldId r:id="cover"/>'
                         '<p:sldId r:id="body"/></p:sldIdLst><p:sldSz cx="12192000" cy="6858000"/></p:presentation>')
        archive.writestr("ppt/_rels/presentation.xml.rels", relationships(
            ("cover", "slide", "slides/slide2.xml"), ("body", "slide", "slides/slide1.xml")))
        archive.writestr("ppt/slides/slide2.xml", slide("模板封面", picture))
        archive.writestr("ppt/slides/slide1.xml", slide("第二页要点"))
        archive.writestr("ppt/slides/_rels/slide2.xml.rels", relationships(
            ("layout", "slideLayout", "../slideLayouts/slideLayout1.xml"), ("pic", "image", "../media/image1.png")))
        archive.writestr("ppt/slideLayouts/slideLayout1.xml", f'<p:sldLayout {ns}><p:cSld><p:spTree><p:sp>'
                         '<p:nvSpPr><p:nvPr><p:ph type="title"/></p:nvPr></p:nvSpPr>'
                         f'<p:spPr>{transform}</p:spPr></p:sp></p:spTree><p:bg><p:bgPr>'
                         '<a:solidFill><a:srgbClr val="F8FAF7"/></a:solidFill></p:bgPr></p:bg></p:cSld></p:sldLayout>')
        archive.writestr("ppt/media/image1.png", template_png())
    return out.getvalue()


class TemplateLibraryTests(unittest.TestCase):
    def setUp(self):
        data = TemporaryDirectory()
        self.addCleanup(data.cleanup)
        override = patch.object(m, "DATA", Path(data.name))
        override.start()
        self.addCleanup(override.stop)

    def test_edit_updates_one_template_and_stale_delete_cannot_remove_newer_edit(self):
        folder = flow.DEFAULT
        draft = {"scenes": [{"duration": 2, "layers": [{"type": "text", "text": "修改前"}]}]}
        original = flow.save_template(folder, "模板", draft, {})
        key = original["id"]
        project = flow.read_template(folder, key, {})["project"]
        project["scenes"][0]["layers"][0].update(text="修改后", x=432)
        edited = flow.save_template(folder, "新名字", project, {}, template=key, revision=original["revision"])
        self.assertEqual(edited["id"], key)
        self.assertNotEqual(edited["revision"], original["revision"])
        saved = flow.read_template(folder, key, {})
        self.assertEqual(saved["project"]["name"], "新名字")
        self.assertEqual(saved["project"]["scenes"][0]["layers"][0]["x"], 432)
        with self.assertRaisesRegex(ValueError, "模板已更新"):
            flow.archive_template(folder, key, {}, original["revision"])
        with self.assertRaisesRegex(ValueError, "不存在"):
            flow.archive_template("other", key, {}, edited["revision"])
        flow.archive_template(folder, key, {}, edited["revision"])
        self.assertNotIn(key, server.library({}, folder))
        self.assertIsNone(flow.read_template(folder, key, {}))
        self.assertEqual(server.library({}, folder, applied=key)[key]["title"], "新名字")

    def test_builtin_template_edits_and_deletion_are_project_scoped(self):
        key = flow.BUILTIN_TEMPLATE
        default, other = flow.DEFAULT, flow.add_folder("另一项目")["id"]
        sample = flow.read_template(default, key, {})["project"]
        edited = flow.save_template(default, "我的内置版式", sample, {}, template=key, revision="")
        self.assertEqual(flow.read_template(default, key, {})["title"], "我的内置版式")
        self.assertEqual(flow.read_template(other, key, {})["title"], "深绿 · 信息开场")
        flow.archive_template(default, key, {}, edited["revision"])
        layouts = {item["id"] for item in server.template_list({}, default)
                   if not (item.get("motion") or item.get("animated") or item.get("style_pack"))}
        self.assertEqual(layouts, set(flow.COURSE_STYLES))
        self.assertEqual(server.template_list({}, other)[0]["id"], key)

    def test_tabletop_explainer_links_a_key_constraint_across_editable_scenes(self):
        handler = object.__new__(server.StudioHandler)
        item = handler.mutate("/api/template", {"id": desk_explainer.ID, "detail": True})
        project = item["project"]
        self.assertEqual((item["animated"], item["immutable"], len(project["scenes"])), (True, True, 6))
        layers = {layer["id"]: layer for shot in project["scenes"] for layer in shot["layers"]}
        key_condition = next(slot for slot in item["text_slots"] if slot["label"] == "关键条件")
        linked = set(key_condition["layers"])
        self.assertTrue(all(linked.intersection(layer["id"] for layer in shot["layers"]) for shot in project["scenes"]))
        self.assertTrue(all(layers[key]["text"] == desk_explainer.LIMIT for key in key_condition["layers"]))
        self.assertTrue(all(not shot.get("asset") for shot in project["scenes"]))
        for name in ("放大镜 · 轮廓", "本次带入 · 纸卡", "信封 · 封面"):
            with self.subTest(layer=name):
                layer = next(layer for layer in layers.values() if layer["name"] == name)
                self.assertGreater(len({key["x"] for key in layer["keys"]}), 1)
                self.assertGreater(len({key["rotation"] for key in layer["keys"]}), 1)
                self.assertTrue({key["easing"] for key in layer["keys"]}.intersection({"smooth", "out"}))
        final_card = next(layer for layer in project["scenes"][-1]["layers"] if layer["name"] == "接收条件 · 纸卡")
        self.assertLess(final_card["keys"][1]["y"], final_card["keys"][0]["y"])
        self.assertEqual(m.normalize_project(project, {}), project)

    def test_powerpoint_draft_can_edit_and_save_each_slide_independently(self):
        folder = flow.add_folder("模板测试")["id"]
        source = m.register_asset("模板源稿.pptx", template_pptx())["id"]
        flow.add_assets(folder, [source])
        handler = object.__new__(server.StudioHandler)
        with self.assertRaisesRegex(ValueError, "文档素材"):
            handler.mutate("/api/template-markdown", {"presentation": source, "folder": flow.DEFAULT})
        response = handler.mutate("/api/template-markdown", {"presentation": source, "folder": folder})
        project = response["project"]
        self.assertEqual(project["name"], "模板源稿")
        self.assertEqual(project["ratio"], "16:9")
        first, second = project["scenes"]
        self.assertEqual(first["bg"], "#F8FAF7")
        self.assertEqual([layer["type"] for layer in first["layers"]], ["shape", "text", "image"])
        image = first["layers"][2]["asset"]
        self.assertIn(image, flow.scoped_index(folder, m.asset_index()))
        self.assertNotIn(image, flow.scoped_index(flow.DEFAULT, m.asset_index()))
        cover = first["layers"][1]
        self.assertEqual((cover["text"], cover["x"], cover["y"], cover["color"], cover["size"]),
                         ("模板封面", 144.0, 72.0, "#123456", 48.0))
        self.assertEqual(second["layers"][1]["text"], "第二页要点")
        self.assertFalse(list((m.data_dir() / "templates").glob("*.json")))
        cover["text"] = "更新封面"
        saved = handler.mutate("/api/template-save", {"name": "保存后的模板", "folder": folder, "project": project})
        restored = handler.mutate("/api/template", {"id": saved["id"], "folder": folder})
        self.assertEqual([shot["layers"][1]["text"] for shot in restored["scenes"]], ["更新封面", "第二页要点"])

    def test_invalid_powerpoint_returns_readable_error(self):
        source = m.register_asset("坏文件.pptx", b"invalid zip")["id"]
        handler = object.__new__(server.StudioHandler)
        with self.assertRaisesRegex(ValueError, "无法解析这个 PPTX 文件"):
            handler.mutate("/api/template-markdown", {"presentation": source})

    def test_workspace_template_browsing_is_read_only_and_apply_only_links_referenced_assets(self):
        a = flow.add_folder("销售课")["id"]
        b = flow.add_folder("入职课")["id"]
        c = flow.add_folder("第三个项目")["id"]
        handler = object.__new__(server.StudioHandler)
        deck = m.register_asset("课件.pptx", template_pptx())["id"]
        notes = m.register_asset("内部笔记.txt", b"private notes")["id"]
        flow.add_assets(a, [deck, notes], "内部课件")
        source = handler.mutate("/api/template-markdown", {"presentation": deck, "folder": a})["project"]
        used = set(server.required_assets(source))
        self.assertTrue(used)
        self.assertTrue(used.isdisjoint({deck, notes}))
        saved = handler.mutate("/api/template-save", {"folder": a, "name": "工作区封面", "project": source})
        key = saved["id"]
        self.assertIn(key, {row["id"] for row in server.template_list({}, b) if not row["builtin"]})
        params = {"folder": b, "id": key, "revision": saved["revision"]}
        self.assertEqual(handler.mutate("/api/template", params)["name"], "工作区封面")
        with self.assertRaisesRegex(ValueError, "已更新"):
            handler.mutate("/api/template-use", {**params, "revision": "stale"})
        self.assertFalse(flow.scoped_index(b, m.asset_index()))
        first = handler.mutate("/api/template-use", params)
        self.assertEqual({asset["id"] for asset in first["assets"]}, used)
        self.assertEqual(set(flow.scoped_index(b, m.asset_index())), used)
        self.assertFalse(flow.folder_info(b).get("asset_directories"))
        self.assertFalse(handler.mutate("/api/template-use", params)["assets"])
        legacy = handler.mutate("/api/import", {"source": a, "folder": b, "kind": "template", "id": key})
        self.assertEqual(legacy["id"], key)
        self.assertEqual(len(list((m.data_dir() / "templates").glob("*.json"))), 1)
        self.assertFalse(flow.scoped_index(c, m.asset_index()))
        handler.mutate("/api/production-new", {"folder": c, "name": "新课", "template": key})
        self.assertEqual(set(flow.scoped_index(c, m.asset_index())), used)
        edited = handler.mutate("/api/template-save", {**params, "project": source, "name": "新版封面"})
        self.assertEqual(flow.read_template(a, key, {})["title"], "新版封面")
        with self.assertRaisesRegex(ValueError, "已更新"):
            flow.archive_template(a, key, {}, saved["revision"])
        flow.archive_template(b, key, {}, edited["revision"])
        self.assertNotIn(key, server.library({}, a))
        self.assertIn(key, server.library({}, c, applied=key))
        self.assertEqual(set(flow.scoped_index(b, m.asset_index())), used)

    def test_word_draft_uses_document_body_as_editable_text(self):
        handler = object.__new__(server.StudioHandler)
        source = m.register_asset("培训资料.docx", template_docx())["id"]
        with patch.object(server.template_design.providers, "structured", return_value=("local", None)):
            draft = handler.mutate("/api/template-markdown", {"documents": [source], "ratio": "16:9"})
        fields = {layer.get("template_field"): layer["text"] for layer in draft["project"]["scenes"][0]["layers"]}
        self.assertEqual(fields["title"], "新员工安全培训")
        self.assertEqual(fields["subtitle"], "识别风险，规范操作")
        self.assertFalse(list((m.data_dir() / "templates").glob("*.json")))

    def test_invalid_word_returns_readable_error(self):
        handler = object.__new__(server.StudioHandler)
        source = m.register_asset("坏文件.docx", b"invalid zip")["id"]
        with self.assertRaisesRegex(ValueError, "无法解析 DOCX 文件"):
            handler.mutate("/api/template-markdown", {"documents": [source], "ratio": "16:9"})

    def test_text_and_image_drafts_remain_editable_without_model(self):
        handler = object.__new__(server.StudioHandler)
        source = m.register_asset("参考画面.png", template_png())["id"]
        with (patch.object(server.template_design.providers, "structured", return_value=("local", None)),
              patch.object(server.template_design.providers, "analyze_video_frame", return_value=("local", None))):
            text = handler.mutate("/api/template-markdown", {"markdown": "课程开场\n开始学习", "ratio": "16:9"})
            image = handler.mutate("/api/template-markdown", {"reference": source, "ratio": "9:16"})
        text_layers = {layer.get("template_field"): layer["text"] for layer in text["project"]["scenes"][0]["layers"]}
        self.assertEqual((text_layers["title"], text_layers["subtitle"]), ("课程开场", "开始学习"))
        self.assertTrue(any(layer.get("asset") == source for layer in image["project"]["scenes"][0]["layers"]))
