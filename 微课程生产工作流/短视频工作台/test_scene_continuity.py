"""Exercise the actual preview timeline across cuts, not only the storyboard metadata."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import asset_library
import casting
import character_runtime
import continuity_edits
import model as m
import motion_layout
import scene_composer
import scene_continuity as continuity
import visual_assets
from test_scene_routing import FLAT, PROJECT, flow, illustrated, mg_styles, png, shot, state_for


def sales():
    result = []
    for i, words in enumerate((["获取商机", "确认需求"], ["制定方案", "签约"], ["履约", "回款"])):
        start = i*4
        result.append(shot("销售流程", "接着"+"，再".join(words), "process", layout="flow", start=start,
                           points=words, keywords=words, point_triggers=words,
                           cues=[dict(start=start+n, end=start+n+1, text=word) for n, word in zip((0, 2), words)],
                           shot_spec={"kind": "process", "items": [dict(label=w, trigger=w) for w in words]}))
    return result


class ContinuityTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        context = m.use_account_data(Path(directory.name))
        context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)

    def assemble(self, rows, ratio="16:9"):
        state = state_for(rows)
        state["drafts"]["roles"] = {}
        state["generation"]["shot_granularity"] = "paragraph"
        self.index = {**flow.scoped_index(flow.DEFAULT, m.asset_index()), "voice": {"kind": "音频", "seconds": rows[-1]["end"]}}
        project = flow.assemble(state, {**PROJECT, "ratio": ratio}, {FLAT: mg_styles.item(FLAT, flow.DEFAULT)}, self.index)
        self.records = state["drafts"]["roles"]["composition"]
        self.assertEqual(m.normalize_project(project, self.index), project)
        return project

    def test_path_grows_by_real_cues_and_preserves_layout_and_shot_windows(self):
        for ratio in ("16:9", "9:16"):
            rows = sales()
            project = self.assemble(rows, ratio)
            self.assertEqual([x["program"] for x in self.records], ["continuous-path"]*3)
            self.assertEqual([s["start"] for s in project["scenes"]], [0, 4, 8])
            self.assertEqual(len({s["scene_group"] for s in project["scenes"]}), 1)
            previous = {}
            for i, s in enumerate(project["scenes"]):
                self.assertNotIn("transition_in", s)
                layers = [l for l in s["layers"] if l["name"] == "步骤内容"]
                self.assertEqual([l["text"] for l in layers], [word for r in rows[:i+1] for word in r["points"]])
                self.assertEqual(layers[-1]["start"], 2)
                for l in layers:
                    key = l["continuity_key"]
                    if key in previous:
                        self.assertEqual(previous[key], (l["x"], l["y"], l["text"]))
                        self.assertEqual((l["motion"], l["start"]), ("none", 0))
                    previous[key] = l["x"], l["y"], l["text"]

    def test_forced_cut_topic_switch_and_gap_stop_inheritance(self):
        for fields in ({"scene_link": "cut"}, {"spoken": "换一个案例"}, {"start": 7}):
            rows = sales()
            rows[1].update(fields)
            continuity.plan(rows)
            self.assertNotIn("continuity", rows[0])
        rows = sales()
        rows[1]["title"] = "签单"
        rows[1]["spoken"] = "制定方案再签约"
        rows[1]["relations"] = [{"kind": "sequence", "from_shot": 1, "from": "确认需求", "point": 1}]
        continuity.plan(rows)
        self.assertEqual(rows[1]["continuity"]["reason"], "承接前镜关系")
        rows[1]["relations"][0]["kind"] = "condition"
        self.assertFalse(continuity.chain(rows[1]))

    def test_long_path_carries_endpoint_and_never_recycles_ids(self):
        rows = sales()
        for words in (["跟进", "回访"], ["复购", "续签"]):
            rows.append(shot("销售流程", "再"+"，再".join(words), "process", layout="flow", start=4*len(rows),
                             points=words, keywords=words, point_triggers=words,
                             shot_spec={"kind": "process", "items": [dict(label=w, trigger=w) for w in words]}))
        scenes = self.assemble(rows)["scenes"]
        labels = [[l for l in s["layers"] if l["name"] == "步骤内容"] for s in scenes]
        self.assertEqual([l["text"] for l in labels[4]], ["回访", "复购", "续签"])
        self.assertEqual(labels[3][-1]["continuity_key"], labels[4][0]["continuity_key"])
        self.assertEqual(len({l["continuity_key"] for row in labels for l in row}), 10)

    def test_explicit_source_can_start_diagram_but_a_branch_cannot(self):
        rows = [shot("商机", "获取商机", "concept"), *sales()[1:]]
        rows[1]["relations"] = [dict(kind="sequence", from_shot=1, source_label="商机", point=1)]
        continuity.plan(rows)
        continuity.plan_paths([(r, None) for r in rows])
        self.assertEqual(rows[1]["_path"]["previous"], ["商机"])
        rows[1]["relations"].append(dict(kind="sequence", from_shot=1, source_label="商机", point=2))
        continuity.plan(rows)
        continuity.plan_paths([(r, None) for r in rows])
        self.assertFalse(any("_path" in row for row in rows))

    def test_repeated_illustration_shares_one_generation_and_keeps_independent_bindings(self):
        rows = [illustrated(i*4) for i in range(3)]
        rows[1].update(scene_link="continue", spoken="好比整理工具箱，工具分层收纳，节省空间。")
        rows[2]["scene_link"] = "cut"
        state = state_for(rows)
        asset_library.route_scenes(state, rows, {})
        with (patch("providers.wan_image_model", return_value="test-model"),
              patch("providers.wan_image", side_effect=[png("#123abc"), png("#ffaacc")]) as wan):
            plan, added = visual_assets.prepare_routed(state, {}, lambda *_: None, lambda _: mg_styles.STYLES[FLAT]["palette"])
        self.assertEqual(wan.call_count, 2)
        a, b, c = plan["placements"]
        self.assertEqual(a["asset"], b["asset"])
        self.assertNotEqual(a["asset"], c["asset"])
        self.assertEqual(added[a["asset"]]["illustration_bindings"], [visual_assets.illustration_binding(r) for r in rows[:2]])

    def test_confirmed_order_is_not_replayed_or_carried_to_another_customer(self):
        rows = [shot(title, words, "concept", start=4*i) for i, (title, words) in enumerate([
            ("点单", "一杯奶茶，去冰半糖"), ("加料", "还要加珍珠"), ("完成", "做好后递给顾客"),
            ("另一单", "另一杯奶茶要少冰")])]
        scenes = self.assemble(rows)["scenes"]
        self.assertEqual([r["program"] for r in self.records], ["drink"]*4)
        self.assertTrue(self.records[2]["continuity"]["props"]["sealed"])
        self.assertEqual(self.records[2]["continuity"]["props"]["extra"], "加珍珠")
        self.assertFalse(next(l for l in scenes[1]["layers"] if l["name"]=="茶面")["keys"])
        self.assertTrue(all(not l["keys"] for l in scenes[2]["layers"] if l["name"]=="配料颗粒"))
        self.assertNotIn("加珍珠", [l["text"] for l in scenes[-1]["layers"]])
        self.assertNotIn("scene_group", scenes[-1])

    def test_same_screenshot_moves_outline_at_word_without_reentering(self):
        asset = m.register_asset("界面截图.png", png("#ffccee"))
        flow.add_assets(flow.DEFAULT, [asset["id"]])
        rows = [shot("操作", "点击"+target, "software", start=i*4, layout="software", screenshot_ref=asset["id"],
                     highlight_box=dict(x=.1+i*.25, y=.1+i*.1, w=.23+i*.1, h=.2, trigger=target),
                     cues=[dict(start=i*4+1, end=i*4+3, text=target)]) for i,target in enumerate(("设置", "保存"))]
        a,b = self.assemble(rows)["scenes"]
        self.assertEqual(a["scene_group"], b["scene_group"])
        image = next(l for l in b["layers"] if l["type"]=="image")
        self.assertFalse(image["keys"])
        old, new = [next(l for l in s["layers"] if l["name"]=="截图高亮框") for s in (a,b)]
        self.assertEqual([k["t"] for k in new["keys"]], [0, 1, 1.25])
        self.assertEqual(new["keys"][0]["w"], old["w"])
        self.assertEqual(new["keys"][-1]["w"], new["w"])

    def test_real_actor_identity_and_handoff_timeline(self):
        people = []
        for name in ("甲", "乙"):
            people.append({"character": "", "name": name, "role": name, "rig_id": m.uid(),
                           "look": casting.design({"role":name},"group-test"),
                           "performance": {"beats":[{"event":1, "action":"present","quote":"奶茶","face":"neutral"}]}})
        rows = []
        for i, line in enumerate(("一杯奶茶要半糖", "把奶茶递给甲")):
            actor,target = ("甲","乙") if i==0 else ("乙","甲")
            event = {"kind":"request" if not i else "handoff","event":line,"quote":line,"object":"奶茶",
                     "actor":actor,"target":target}
            rows.append(shot("点单",line,"character",start=4*i,narrative={"location":"同一家店","actions":[event]},
                             screen_type="character", performers=people[::-1] if i else people))
        state = state_for(rows)
        state["drafts"]["roles"] = {}
        with patch.object(asset_library,"resolve",return_value=[(r,None) for r in rows]):
            scenes,records = scene_composer.compose(state,rows,PROJECT,{},master=None,chapter=None,
                                                    style=mg_styles.STYLES[FLAT],tabletop=False)
        self.assertEqual(records[1]["continuity"]["props"]["owner"],"甲")
        self.assertEqual(records[1]["continuity"]["owners"]["奶茶"],"甲")
        self.assertEqual(set(records[1]["continuity"]["rigs"]),{person["rig_id"] for person in people})
        first, second = [m.normalize_shot(s,{},set()) for s in scenes]
        cup = next(l for l in second["layers"] if l["name"]=="杯壁")
        self.assertEqual((cup["start"], cup["motion"]), (0, "none"))
        self.assertEqual(next(l for l in second["layers"] if l["name"]=="注入饮品")["motion"], "none")
        self.assertLess(cup["keys"][-1]["x"],cup["keys"][0]["x"])
        for g in second["groups"]:
            if g.get("rig"):
                self.assertTrue(g["rig"]["contacts"])
                prior = next(p for p in first["groups"] if p.get("rig_id")==g["rig_id"])
                arm = next(l for l in second["layers"] if l.get("group")==g["id"] and l["name"]=="左手")
                old = next(l for l in first["layers"] if l.get("group")==prior["id"] and l["name"]=="左手")
                self.assertAlmostEqual(character_runtime.pose_at(old,4)["x"], character_runtime.pose_at(arm,0)["x"],places=2)

        p = self.assemble(sales()[:2])
        p["scenes"] = [first, second]
        proposal, _ = continuity_edits.propose(p, {"text":"第1镜到第2镜让角色甲固定在左边"}, self.index)
        for before, after in zip(p["scenes"], proposal["project"]["scenes"]):
            selected = next(g["rig"] for g in after["groups"] if g.get("rig",{}).get("role")=="甲")
            self.assertEqual(selected["bounds"][0], 0)
            other = next(g["id"] for g in before["groups"] if g.get("rig",{}).get("role")=="乙")
            self.assertEqual(*[[l for l in s["layers"] if l.get("group")==other] for s in (before, after)])

    def test_copilot_can_join_existing_steps_or_hold_a_selected_object(self):
        rows = sales()
        for r in rows:
            r["scene_link"] = "cut"
        p = self.assemble(rows)
        joined, _ = continuity_edits.propose(p, {"text":"第1镜到第3镜流程图继续展开"}, self.index)
        final = joined["project"]["scenes"][-1]
        self.assertEqual(len([l for l in final["layers"] if l["name"] == "步骤内容"]), 6)
        layer = motion_layout.main_title(p["scenes"][0]["layers"])
        msg = {"text":"把选中的物件保留到第2镜", "frame":{"time":1,"track":"layer:"+layer["id"]}}
        held, _ = continuity_edits.propose(p, msg, self.index)
        a,b,c = held["project"]["scenes"]
        key = next(l["continuity_key"] for l in a["layers"] if l["id"] == layer["id"])
        self.assertTrue(any(l.get("continuity_key")==key and l["motion"]=="none" for l in b["layers"]))
        self.assertEqual(c, p["scenes"][2])

    def test_copilot_scope_does_not_touch_other_chapter_or_source(self):
        p = self.assemble(sales()+[shot("小结", "今天的内容到这里", "concept", start=12, scene_link="cut")])
        saved = deepcopy(p)
        res,_ = continuity_edits.propose(p, {"text":"把这组镜头的标题改成绿色","frame":{"time":4.4}},self.index)
        self.assertEqual(p, saved)
        self.assertEqual(res["project"]["scenes"][-1], p["scenes"][-1])
        for shot_data in res["project"]["scenes"][:3]:
            title = motion_layout.main_title(shot_data["layers"])
            self.assertEqual(title["changes"][-1]["fields"]["color"],"#28975D")
        self.assertIsNone(continuity_edits.propose(p,{"text":"这组镜头怎么改成绿色？"},self.index))
        p["scenes"][1]["locked"] = True
        with self.assertRaisesRegex(ValueError,"锁定"):
            continuity_edits.propose(p,{"text":"第1镜到第3镜不要转场"},self.index)
