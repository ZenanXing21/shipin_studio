"""Regression coverage for opt-in paragraph shots and their speech clock."""
from copy import deepcopy
from unittest import TestCase
from unittest.mock import patch

import model as m
import motion_sync
import production as flow


def cue(start, end, text, **extra):
    return {"start": start, "end": end, "text": text, **extra}


def timing(cues, cuts=(), duration=None):
    return {"cues": cues, "cuts": list(cuts), "duration": duration or cues[-1]["end"]}


def course(transcript):
    return {"id": "paragraph-course", "version": 0, "stage": "timing", "events": [], "brief": "说明交接流程",
            "refs": [], "approvals": {},
            "guided_course": {"template_confirmed": True, "template_title": "自由编排", "ratio": "16:9",
                              "sources": {}, "material_options": {}},
            "drafts": {"audio": {"asset": "voice"}, "timing": transcript}}


PROJECT = {"name": "交接流程", "ratio": "16:9"}


class ParagraphShotTests(TestCase):
    def test_merges_contiguous_short_cues_despite_sentence_endings_and_dense_cuts(self):
        cues = [cue(i, i + 1.8, "每句都结束。") for i in (0, 2, 4, 6)]
        original = timing(cues, (2, 4, 6), 9.2)
        saved = deepcopy(original)
        legacy = flow.storyboard_windows(original)
        grouped = flow.storyboard_windows_paragraph(original)
        self.assertEqual(len(legacy), 4)
        self.assertEqual(grouped, [{"start": 0, "end": 7.8, "anchor": 0, "spoken": "每句都结束。 " * 3 + "每句都结束。",
                                   "cues": cues}])
        self.assertEqual(original, saved)

    def test_teaching_boundary_takes_priority_over_cut_and_carries_to_subshots(self):
        cues = [cue(i, i + 1.9, "教学旁白。") for i in range(0, 22, 2)]
        original = timing(cues, (4, 10, 16), 22)
        first, second = {"title": "章节一", "purpose": "opening"}, {"title": "章节二", "purpose": "process"}
        original["lesson_structure"] = {"cuts": [6], "sections": [first, second]}
        grouped = flow.storyboard_windows_paragraph(original)
        self.assertEqual(grouped[0]["cues"], cues[:3])
        self.assertEqual(grouped[1]["start"], 6)
        self.assertEqual(grouped[0]["teaching"], first)
        self.assertTrue(all(shot["teaching"] == second for shot in grouped[1:]))
        self.assertEqual([caption for shot in grouped for caption in shot["cues"]], cues)

    def test_six_cue_limit_and_directional_boundary_preference(self):
        short = [cue(i / 2, i / 2 + .4, "旁白") for i in range(8)]
        self.assertEqual([len(w["cues"]) for w in flow.storyboard_windows_paragraph(timing(short))], [6, 2])
        cues = [cue(i, i + 1.8, "1、开始" if i == 6 else "解释") for i in range(0, 12, 2)]
        self.assertEqual(flow.storyboard_windows_paragraph(timing(cues))[1]["start"], 6)
        medium = [cue(0, 4.1, "说明前提"), cue(4.2, 8.7, "说明结果")]
        self.assertEqual(len(flow.storyboard_windows_paragraph(timing(medium))), 1)

    def test_long_cue_splits_on_measured_clause_pause_without_rewriting_captions(self):
        source = cue(1, 20, "先收集证据，随后核对条目。最后写下结论。", words=[
            {"start": 1, "text": "先收集证据"}, {"start": 8.15, "text": "随后核对条目"},
            {"start": 15.6, "text": "最后写下结论"},
        ])
        original = timing([source], duration=20.6)
        grouped = flow.storyboard_windows_paragraph(original)
        self.assertEqual([(w["start"], w["end"]) for w in grouped], [(1, 8.15), (8.15, 15.6), (15.6, 20)])
        self.assertEqual("".join(w["spoken"] for w in grouped), source["text"])
        self.assertEqual([part for w in grouped for part in w["cues"][0]["words"]], source["words"])
        self.assertEqual(original["cues"], [source])
        plain = cue(0, 22, "先输入数据，再计算得出指标，最后检查所有输出。")
        estimated = flow.storyboard_windows_paragraph(timing([plain]))
        self.assertTrue(all(w["end"] - w["start"] <= 10 for w in estimated))
        self.assertEqual("".join(w["spoken"] for w in estimated), plain["text"])
        self.assertTrue(estimated[0]["spoken"].endswith("，"))
        unpunctuated = cue(2, 31, "字幕没有标点但是旁白可能持续很长时间")
        hard = flow.storyboard_windows_paragraph({"cues": [unpunctuated]})
        self.assertEqual([w["start"] for w in hard], [2, 10, 18, 26])
        self.assertEqual("".join(w["spoken"] for w in hard), unpunctuated["text"])

    def test_generation_setting_round_trips_and_keeps_legacy_and_ppt_pages(self):
        original = timing([cue(.2, 2, "检查素材"), cue(2.4, 4.3, "校对字幕"), cue(4.6, 7.4, "合成视频")],
                          (2.4, 4.6), 8)
        state = course(original)
        index = {"voice": {"kind": "音频", "seconds": 8}}
        with self.assertRaisesRegex(ValueError, "镜头粒度"):
            flow.transition(state, {"action": "approve", "shot_granularity": "line"}, index, {}, project=PROJECT)
        changed, _ = flow.transition(state, {"action": "approve", "shot_granularity": "paragraph"},
                                     index, {}, project=PROJECT)
        self.assertEqual(changed["stage"], "storyboard")
        self.assertEqual(changed["generation"], {"shot_granularity": "paragraph"})
        self.assertEqual(changed["approvals"]["timing"]["value"]["cues"], original["cues"])
        with (patch("providers.structured", return_value=("local", None)),
              patch("providers.capabilities", return_value={})):
            drafted, _ = flow.transition(changed, {"action": "draft"}, index, {}, project=PROJECT)
            self.assertEqual(len(drafted["drafts"]["storyboard"]["shots"]), 1)
            legacy, _ = flow.transition(drafted, {"action": "draft", "shot_granularity": "sentence"},
                                        index, {}, project=PROJECT)
        self.assertEqual([(w["start"], w["end"]) for w in legacy["drafts"]["storyboard"]["shots"]],
                         [(w["start"], w["end"]) for w in flow.storyboard_windows(original)])
        with (patch("ppt_course.check"),
              patch("ppt_course.page_board", side_effect=lambda state, windows, only: windows)):
            self.assertEqual(flow.storyboard({**changed, "ppt_binding": {"mode": "pages"}}, index),
                             flow.storyboard_windows(original))

    def test_motion_uses_measured_words_and_cue_starts_and_does_not_fill_pauses(self):
        cues = [cue(1, 1.8, "先收集证据", words=[{"start": 1, "text": "先收集"}, {"start": 1.32, "text": "证据"}]),
                cue(4.8, 5.5, "接着核对条目"), cue(8.1, 8.9, "最后写下结论")]
        row = {"start": 1, "end": 8.9, "cues": cues, "shot_granularity": "paragraph",
               "point_triggers": ["证据", "", "条目", "结论"]}
        beats = motion_sync.arrange(row, ["证据", "未校准标签", "条目", "结论"], 0, 7.9)
        self.assertEqual([b["start"] for b in beats], [.32, 3.8, 3.8, 7.1])
        self.assertEqual([b["basis"] for b in beats], ["word", "estimated", "cue", "cue"])
        self.assertTrue(all(beat["lead"] == 0 for beat in beats))
        self.assertLessEqual(beats[0]["start"] + beats[0]["motion_duration"], .8)

    def test_scene_bounds_every_entrance_and_uses_the_next_cue_for_a_delayed_beat(self):
        scene = {"duration": 4, "layers": [
            {"motion": "rise", "start": .8, "motion_duration": 1.2},
            {"motion": "reveal", "start": 2.4, "motion_duration": 2},
            {"motion": "pop", "start": 3.97, "motion_duration": .42},
        ]}
        row = {"start": 10, "cues": [cue(10, 11, "前置"), cue(13, 14, "后续")]}
        motion_sync.bound_scene(scene, row)
        self.assertEqual([(x["start"], x.get("motion_duration")) for x in scene["layers"]],
                         [(.8, .2), (3, 1), (3.97, None)])
        self.assertEqual(scene["layers"][-1]["motion"], "none")
        short = {"duration": .5, "layers": [{"motion": "pop"}, {"motion": "rise"}, {"motion": "reveal"}]}
        motion_sync.bound_scene(short, {"start": 0, "cues": [cue(0, .5, "出现")]})
        self.assertTrue(all(layer["motion_duration"] == .15 for layer in short["layers"]))

    def test_assembly_keeps_absolute_gaps_audio_and_caption_times_after_save(self):
        cues = [cue(.4, 1.6, "整理输入"), cue(4.2, 7.1, "校对字幕"), cue(9.3, 12.2, "检查结果")]
        state = course(timing(cues, duration=14.2))
        state["generation"] = {"shot_granularity": "paragraph"}
        windows = flow.storyboard_windows_paragraph(state["drafts"]["timing"])
        rows = flow.storyboard_rows([{"title": "流程", "points": ["整理输入", "校对字幕"], "layout": "list",
                                      "point_triggers": ["整理输入", "校对字幕"]},
                                     {"title": "检查结果", "points": ["检查结果"]}], windows)
        state["drafts"].update(storyboard={"shots": rows}, roles={"cast": {}})
        index = {"voice": {"kind": "音频", "seconds": 14.2}}
        project = flow.assemble(state, PROJECT, {}, index)
        self.assertEqual([(a, b) for _, a, b in m.shot_windows(project)], [(.4, 7.1), (9.3, 12.2)])
        self.assertEqual(project["captions"], cues)
        self.assertEqual(project["audio"][0]["end"], 14.2)
        self.assertEqual(m.project_duration(project), 14.2)
        self.assertEqual(project, m.normalize_project(project, index))
        for shot in project["scenes"]:
            for layer in shot["layers"]:
                self.assertLessEqual(round(layer["start"] + layer.get("motion_duration", 0), 3), shot["duration"])

    def test_paragraph_board_over_30_remains_editable_in_the_existing_gate(self):
        cues = [cue(i * 9, i * 9 + 7, "整理输入。") for i in range(35)]
        original = timing(cues, duration=320)
        original["lesson_structure"] = {"cuts": [], "sections": [], "takeaway": "整理输入"}
        state = course(original)
        state.update(stage="storyboard", generation={"shot_granularity": "paragraph"})
        windows = flow.storyboard_windows_paragraph(original)
        row, = flow.storyboard_rows([{"title": "整理输入", "visual": "展示资料卡"}], windows[:1])
        state["drafts"]["storyboard"] = {"shots": [{**row, **w} for w in windows]}
        index = {"voice": {"kind": "音频", "seconds": 320}}
        with (patch("providers.capabilities", return_value={}), patch("providers.structured", return_value=("local", None))):
            approved, _ = flow.transition(state, {"action": "approve"}, index, {}, project=PROJECT)
        self.assertEqual(approved["stage"], "roles")
        self.assertEqual(len(approved["approvals"]["storyboard"]["value"]["shots"]), 35)
        project = flow.assemble(approved, PROJECT, {}, index)
        self.assertEqual(len(project["scenes"]), 36)
        self.assertEqual([scene["episode_chapter"] for scene in project["scenes"][33:35]], ["section-1", "section-2"])
        self.assertEqual(project["scenes"][-1]["start"], 320)
        self.assertEqual(project["canvas_duration"], 321.55)
