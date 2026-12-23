"""Integration contracts for code art in both the gallery and storyboard path."""
import re
import unittest

import code_styles
import mg_edit
import mg_style_samples
import mg_styles
import model as m
import motion_library
import motion_templates
import production
import scene_library
import scene_schema


class CodeStyles(unittest.TestCase):
    def test_every_style_has_a_renderer_editor_insert_and_packaged_preview(self):
        artists = re.findall(r"^define\('([-a-z]+)'", (m.HERE / "code-art.js").read_text("utf-8"), re.M)
        self.assertCountEqual(artists, list(code_styles.ART))
        self.assertEqual(set(k for k, _ in code_styles.CONCEPTS), set(code_styles.ART))
        library = motion_library.catalogue()
        for key, style in code_styles.STYLES.items():
            slug = style["art"]
            with self.subTest(key=key):
                self.assertIn("art-" + slug, library["components"])
                self.assertEqual(mg_edit.request("换成" + style["title"]), key)
                self.assertIn("motion-template-art-" + slug, motion_templates.named("插入" + code_styles.ART[slug]["motion"]))
                self.assertTrue((mg_styles.PREVIEW_DIR / (key+".jpg")).read_bytes().startswith(b"\xff\xd8"))
                self.assertEqual((mg_styles.PREVIEW_DIR / (key+".mp4")).read_bytes()[4:8], b"ftyp")
                for ratio in ("16:9", "9:16"):
                    preset = motion_templates.item("motion-template-art-" + slug, production.DEFAULT, ratio)
                    project = preset["project"]
                    self.assertEqual(project["ratio"], ratio)
                    self.assertEqual([l["code_art"] for l in project["scenes"][0]["layers"] if "code_art" in l], [slug])
                    self.assertTrue(preset["text_fields"])

    def test_storyboard_picks_the_program_only_for_appropriate_shots(self):
        for key in code_styles.STYLES:
            rows = list(mg_style_samples.sample_rows(mg_style_samples.GALLERY_SAMPLES[key]))
            cues = [cue for row in rows for cue in row["cues"]]
            state = {"folder": production.DEFAULT, "template": key,
                     "drafts": {"storyboard":{"shots":rows}, "audio":{"asset":"voice"},
                                "timing":{"cues":cues}, "roles":{"cast":{}}}}
            with self.subTest(key=key):
                result = production.assemble(state, {"ratio":"16:9"}, {key:mg_styles.item(key,production.DEFAULT)},
                                             {"voice":{"kind":"音频","seconds":cues[-1]["end"]}})
                program = [e["program"] for e in state["drafts"]["roles"]["composition"]]
                self.assertEqual(program[0], "art-"+code_styles.STYLES[key]["art"])
                self.assertEqual(program[1], "steps")
                self.assertNotEqual(program[0], program[2])
                self.assertEqual(result["captions"], cues)
                self.assertFalse(any("rig" in g for s in result["scenes"] for g in s["groups"]))
                self.assertEqual(result["scenes"][0]["layers"][2]["code_art"], code_styles.STYLES[key]["art"])

    def test_style_free_semantic_motion_and_explicit_media_priority(self):
        row = {"start": 0, "end": 4, "title": "观察行星轨道", "screen": "围绕恒星公转",
               "spoken": "行星围绕恒星公转", "layout": "focus", "points":[]}
        def choice(row):
            return scene_library.Library().choose(scene_schema.describe(row,1), row, free=True, tabletop=False,
                    style=None, image=None, ratio="16:9", background={}).component
        self.assertEqual(choice(row), "art-space")
        self.assertFalse(choice({**row, "layout":"compare", "points":["自转", "公转"]}).startswith("art-"))
        self.assertFalse(choice({**row, "vector":"arrow"}).startswith("art-"))
        style = mg_styles.STYLES["mg-code-space"]
        shot = production.make_scene({**row, "anchor":.3}, None, {"asset":"planet","name":"实拍"}, "16:9", style=style)
        self.assertTrue(any(l.get("asset")=="planet" for l in shot["layers"]))
        self.assertFalse(any(l.get("code_art") for l in shot["layers"]))

    def test_editable_animation_speed_and_closed_set_of_programs(self):
        for slug in ("type", "map"):
            sample = mg_style_samples.sample_project("mg-code-"+slug, "9:16")
            layer = next(l for l in sample["scenes"][0]["layers"] if l.get("code_art"))
            layer["art_speed"] = 1.75
            self.assertEqual(m.normalize_project(sample,{})["scenes"][0]["layers"][2]["art_speed"], 1.75)
            layer["code_art"] = "not-a-program"
            self.assertNotIn("code_art", m.normalize_project(sample,{})["scenes"][0]["layers"][2])

    def test_title_only_still_has_art_and_no_second_copy(self):
        for slug in ("type", "map"):
            shot = production.make_scene({"start":0, "end":2, "layout":"focus", "anchor":0,
                "title":"出发", "spoken":"从这里出发"}, None, None, "16:9", style=mg_styles.STYLES["mg-code-"+slug])
            self.assertEqual([l["text"] for l in shot["layers"] if l["type"]=="text"], ["出发"])
            self.assertEqual(motion_library.audit(shot)["art"][0]["program"], slug)
