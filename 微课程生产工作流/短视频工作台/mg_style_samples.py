"""Prepare editable training samples and their gallery previews."""

import argparse
import json
from pathlib import Path
import shutil

import mg_styles
import code_styles
import model as m
import production
import storyboard_visuals


TRAVEL = ("差旅报销", (
    ("差旅报销怎么做？", "focus", ["三步完成一次报销"], [(0, 4, "出差回来，报销从哪一步开始？")]),
    ("先准备两份凭证", "focus", ["发票和付款凭证一一对应"], [(4, 8.2, "一张发票和对应的付款凭证，要放在一起。")]),
    ("三步提交申请", "flow", ["整理凭证", "填写申请", "提交审核"],
     [(8.2, 9.85, "先整理凭证"), (9.85, 11.3, "再填写申请"), (11.3, 13.6, "最后提交审核。")]),
    ("什么情况可以提交？", "compare", ["信息齐全：直接提交", "资料缺失：先补齐"],
     [(13.6, 15.65, "信息齐全就直接提交"), (15.65, 17.85, "资料缺失就先补齐。")]),
    ("费用要按类别填写", "compare", ["打车 30 元", "住宿 240 元"],
     [(17.85, 19.45, "比如打车 30 元"), (19.45, 21.15, "住宿 240 元"), (21.15, 23, "分别填到对应类别。")]),
    ("提交前再核一遍", "list", ["金额", "凭证", "审批人"],
     [(23, 27, "提交前，再核对金额、凭证和审批人。")]),
))

TRAVEL_PREVIEW = (TRAVEL[0], (TRAVEL[1][0], (
    "先准备两份凭证", "flow", ["核对发票", "配对付款凭证"],
    [(4, 5.9, "先核对发票。"), (5.9, 8.2, "再配对付款凭证。")],
), *TRAVEL[1][2:4], (
    "一次通过率", "compare", ["上月 42%", "本月 84%"],
    [(17.85, 19.45, "以演示数据为例，上月一次通过率为 42%。"),
     (19.45, 21.15, "本月为 84%。"), (21.15, 23, "口径一致才可以比较。")],
), TRAVEL[1][5], (
    "到账后完成归档", "flow", ["确认到账", "归档凭证"],
    [(27, 28.9, "先确认到账。"), (28.9, 31, "再归档凭证，把发票和申请单放在一起。")],
)))

GALLERY_SAMPLES = {
    "mg-editorial-data": ("客服指标怎么看", (
        ("客服效率提高了吗？", "focus", ["用同一尺度比较"], [(0, 4, "客服效率提高了吗？先用同一尺度比较。")]),
        ("首次解决率", "compare", ["上月 62%", "本月 78%"],
         [(4, 6.4, "这组演示数据里，上月 62% 的咨询首次得到解决。"),
          (6.4, 9, "本月 78%，比上月提高了十六个百分点。")]),
        ("再看平均等待时长", "compare", ["上月 8 分钟", "本月 5 分钟"],
         [(9, 11.5, "平均等待时长从上月 8 分钟"), (11.5, 14, "缩短到本月 5 分钟。")]),
        ("结论也要看口径", "list", ["咨询的分类", "统计的范围", "统计时段"],
         [(14, 20, "发布结论前，核对咨询的分类、统计的范围和统计时段。")]),
    )),
    "mg-product-demo": ("知识库功能发布", (
        ("工作知识，随手就能找到", "focus", ["新版知识库"], [(0, 4, "新版知识库，把团队的操作手册放到一个地方。")]),
        ("找到对应手册", "flow", ["输入关键词", "按项目筛选", "查看结果"],
         [(4, 6, "先输入关键词。"), (6, 8, "再按项目筛选。"), (8, 10, "最后查看结果。")],
         {"kind": "software"}),
        ("先看摘要，再读原文", "compare", ["摘要速览", "查看原文"],
         [(10, 13, "用摘要速览可以快速定位操作。"), (13, 16, "需要核对细节时，再查看原文。")]),
        ("把常用手册留在手边", "focus", ["收藏常用手册"], [(16, 20, "收藏常用手册，下次可以直接打开。")]),
    )),
    "mg-flow-guide": ("工单该怎么分流", (
        ("收到工单先做什么？", "focus", ["先识别问题类型"], [(0, 4, "收到工单，先识别问题类型。")]),
        ("问题类型决定去向", "hierarchy", ["账号问题", "结算问题", "使用咨询"],
         [(4, 6, "账号问题交给技术支持。"), (6, 8, "结算问题交给财务。"), (8, 10, "使用咨询由客服回答。")]),
        ("信息够不够？", "hierarchy", ["信息齐全：直接分派", "资料不足：请用户补充"],
         [(10, 13, "信息齐全，就直接分派。"), (13, 16, "资料不足，请用户补充。")],
         {"root": "核对工单信息", "conditions": ["信息齐全", "资料不足"]}),
        ("处理后记得反馈", "flow", ["标记完成", "反馈结果"],
         [(16, 18, "处理完就标记完成。"), (18, 20, "再向用户反馈结果。")]),
        ("一次分流，两个原则", "list", ["去向明确", "反馈及时"],
         [(20, 24, "让每张工单去向明确，让每位用户都能及时收到反馈。")]),
    )),
}


for key, entry in code_styles.ART.items():
    # Keep the demo in the same compositor as real work. Editable from the gallery.
    steps = entry["steps"]
    GALLERY_SAMPLES[code_styles.PREFIX + key] = (entry["title"], (
        (entry["title"], "focus", [entry["focus"]], [(0, 4, entry["question"])]),
        (entry["question"], "flow", steps, [(4+i*1.25, 5.25+i*1.25, text) for i, text in enumerate(steps)]),
        (entry["focus"], "focus", [steps[-1]], [(7.75, 11, entry["motion"])]),
    ))


def sample_rows(sample=TRAVEL):
    reference = []
    for index, (title, layout, points, spoken, *details) in enumerate(sample[1]):
        cues = [dict(start=start, end=end, text=text) for start, end, text in spoken]
        start, end = cues[0]["start"], cues[-1]["end"]
        screen, points = (points[0], []) if len(points) == 1 else ("", points)
        row = {"start": start, "end": end, "anchor": start + .42, "title": title, "screen": screen,
               "role": "", "layout": layout, "points": list(points), "cues": cues,
               "point_triggers": [point.split("：")[0] for point in points],
               "spoken": "，".join(cue["text"] for cue in cues)}
        reference.append(row)
        if details and details[0].get("kind"):
            row["shot_spec"] = {"kind": details[0]["kind"], "items": [
                {"label": point, "trigger": trigger} for point, trigger in zip(points, row["point_triggers"])]}
        elif details:
            root, conditions = details[0]["root"], details[0]["conditions"]
            row["root"] = root
            lead_in = reference[-2]["cues"][-1]["text"]
            links = [{"kind": "condition", "from_shot": index, "point": i + 1, "condition": condition,
                      "from": lead_in, "to": cue["text"], "trigger": condition}
                     for i, (cue, condition) in enumerate(zip(cues, conditions))]
            row["relations"] = storyboard_visuals.relations(links, reference, index, len(points))
            storyboard_visuals.apply_relations(row)
        yield row


def sample_project(style_id, ratio="16:9", *, sample=None):
    sample = sample or GALLERY_SAMPLES.get("mg-editorial-data" if style_id == "mg-blueprint" else style_id, TRAVEL_PREVIEW)
    rows = list(sample_rows(sample))
    style = mg_styles.STYLES[style_id]
    component_counts = {}
    scenes = [production.make_scene(row, None, None, ratio, style=style, opening=i == 0,
                                    closing=i == len(rows) - 1, component_counts=component_counts)
              for i, row in enumerate(rows)]
    return m.normalize_project({"name": sample[0] + " · " + style["title"], "ratio": ratio, "scenes": scenes,
                                "mg_style": style_id,
                                "captions": [cue for row in rows for cue in row["cues"]]}, {})


def prepare(output, release, styles):
    for key in styles:
        folder = output / key
        folder.mkdir(parents=True, exist_ok=True)
        for name in ("render.html", "scene.js", "scene.css", "code-art.js"):
            shutil.copyfile(m.HERE / name, folder / name)
        shutil.copyfile(m.FONT, folder / "font.ttf")
        (folder / "snapshot.json").write_text(json.dumps({"project": sample_project(key), "assets": {},
            "asset_sha256": {}, "workflow_release": release}, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--release", required=True)
    parser.add_argument("--style", action="append", choices=mg_styles.STYLES)
    args = parser.parse_args()
    prepare(args.output, args.release, args.style or mg_styles.STYLES)
