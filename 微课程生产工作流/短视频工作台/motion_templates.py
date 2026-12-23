"""Built-in editable motion templates for the Studio library."""

from copy import deepcopy
from dataclasses import dataclass
from functools import lru_cache
from functools import partial
import code_styles
from math import cos, pi, sin
from typing import Callable
import re

import model as m
import motion_layout
from motion_canvas import Canvas, INK, PANEL

MUTED = "#a7b8ce"
CARD = "#243750"
LIME = "#cef174"
BLUE = "#7bbcff"
TEAL = "#68dfbe"
PURPLE = "#b8a2fc"


def decision_tree(canvas):
    canvas.plate()
    canvas.text("主问题", "是否满足申请条件？", (450, 220, 1020, 105), 63, align="center", motion="rise")
    canvas.shape("问题标记", (942, 363, 36, 36), LIME, .48, shape="diamond", motion="pop")
    canvas.link("向左分支", (955, 402), (570, 552), BLUE, 1.1)
    canvas.link("向右分支", (965, 402), (1350, 552), TEAL, 2.55)
    for x, time, tag, text, color in [
        (310, 1.55, "满足", "进入审批", BLUE), (1090, 3, "待补充", "完善材料", TEAL),
    ]:
        canvas.shape(text+"卡片", (x, 548, 520, 208), CARD, time, radius=22, motion="rise")
        canvas.text("分支标签", tag, (x+35, 573, 450, 54), 29, color, time+.18)
        canvas.text("后续动作", text, (x+35, 632, 450, 87), 50, INK, time+.22, motion="rise")


def trend_graph(canvas):
    canvas.plate((200, 143, 1520, 746), "#f5efe4")
    canvas.text("图表标题", "每月学习完成率", (290, 185, 1330, 96), 62, "#1e2a2a", motion="rise")
    canvas.text("图表单位", "按月统计 · %", (294, 283, 780, 50), 27, "#4b6763")
    for i, y in enumerate((405, 495, 585, 675, 765)):
        canvas.shape("参考网格", (420, y, 1150, 2), "#ccd3c7")
        canvas.text("纵轴刻度", str(100-i*25), (309, y-20, 90, 42), 25, "#4b6763", align="right", replaceable=False)
    values = (38, 53, 51, 66, 71, 83)
    points = [(464+i*208, 765-v*3.6) for i, v in enumerate(values)]
    for i, (x, y) in enumerate(points):
        time = 1.4 + i*.68
        if i:
            canvas.link("趋势线段", points[i-1], (x,y), "#257967", time-.52, .48, 16)
        canvas.shape("数据点", (x-10, y-10, 20, 20), "#257967", time, shape="ellipse", motion="pop")
        canvas.text("月份", f"{i+1}月", (x-52, 784, 104, 48), 27, "#4b6763", align="center", replaceable=False)
    canvas.text("末点数值", "83%", (1405, 356, 205, 94), 64, "#196b58", 5, motion="rise", align="center",
                replaceable=False)


def product_promo(canvas):
    canvas.plate()
    canvas.text("栏目", "产品演示", (300, 238, 780, 61), 35, TEAL, .2, motion="reveal")
    canvas.text("主卖点", "快速找到\n需要的信息", (300, 329, 710, 215), 78, INK, .6, motion="rise")
    canvas.text("副说明", "用一次搜索打开常用资源", (302, 588, 745, 82), 36, MUTED, 1.35, motion="rise")
    canvas.shape("产品展示面板", (1080, 220, 550, 548), CARD, .52, radius=30, motion="flip", motion_duration=.72)
    for i, title in enumerate(("输入关键词", "查看匹配结果", "打开对应内容")):
        t = 2 + i*.56
        canvas.shape("操作步骤背景", (1125, 320+i*118, 460, 90), "#304a65", t, radius=14, motion="rise")
        canvas.text("操作步骤", title, (1152, 333+i*118, 410, 63), 34, INK, t+.08, motion="reveal")
    canvas.replace_with_image("展示图片", "产品展示面板", "操作步骤背景", "操作步骤")


def welcome(canvas):
    canvas.plate(color="#182725")
    for i, (shape, color, x, y) in enumerate([
        ("diamond", TEAL, 350, 330), ("ring", LIME, 1270, 286), ("hexagon", BLUE, 1140, 570),
    ]):
        t = .1+i*.32
        canvas.shape("开场几何图形", (x, y, 286, 286), color, t, shape=shape, opacity=.45,
                     motion="pop", end=2.35, keys=[{"t":t,"x":x+75,"y":y+46,"opacity":0},
                         {"t":t+.52,"x":x,"y":y,"opacity":.45},{"t":2.35,"x":x-55,"y":y-42,"opacity":0}])
    canvas.shape("标题分割线", (455, 535, 1010, 4), TEAL, 2, motion="reveal", motion_duration=.65)
    canvas.text("片头标题", "开始这一课", (440, 360, 1040, 166), 106, INK, 2.1, motion="rise", align="center")
    canvas.text("片头副标题", "把复杂的问题讲清楚", (530, 586, 860, 95), 48, MUTED, 2.7, motion="rise", align="center")


def presenter_highlight(canvas):
    canvas.plate((1020, 258, 670, 486))
    canvas.shape("标注竖线", (1074, 318, 7, 331), TEAL, .25, motion="reveal", motion_direction="down")
    canvas.text("提示标签", "定义", (1110, 342, 530, 58), 31, BLUE, .45, motion="reveal")
    canvas.text("讲解关键词", "明确目标", (1106, 425, 520, 114), 72, INK, .85, motion="rise")
    canvas.text("补充说明", "先说清楚要达到什么结果", (1112, 565, 485, 110), 34, MUTED, 1.15, motion="rise")


def presenter_list(canvas):
    canvas.plate((1010, 223, 688, 538))
    canvas.text("列表标题", "按三步做", (1064, 267, 580, 87), 47, motion="rise")
    for i, title in enumerate(("明确目标", "检查材料", "确认结果")):
        t = .72+i*1.08
        canvas.shape("步骤卡片", (1066, 382+105*i, 578, 85), CARD, t, radius=13, motion="rise")
        canvas.text("步骤编号", f"{i+1:02d}", (1090, 394+105*i, 79, 59), 31, TEAL, t)
        canvas.text("讲解步骤", title, (1180, 394+105*i, 430, 62), 38, INK, t+.14, motion="reveal")


def presenter_compare(canvas):
    canvas.plate((751, 218, 956, 533))
    canvas.text("比较标题", "两种处理方式", (813, 257, 827, 102), 60, motion="rise")
    for x, t, heading, text, accent in [
        (807, .65, "方式 A", "逐条手动检查", BLUE), (1250, 1.95, "方式 B", "按规则集中检查", TEAL),
    ]:
        canvas.shape("对照面板", (x, 405, 398, 279), CARD, t, radius=18, motion="rise")
        canvas.text("对照标题", heading, (x+30, 452, 344, 70), 38, accent, t+.12)
        canvas.text("对照内容", text, (x+30, 548, 344, 100), 37, INK, t+.28, motion="reveal")


def presenter_takeaway(canvas):
    canvas.plate((329, 375, 1262, 362), "#203742")
    canvas.shape("总结短线", (412, 444, 104, 6), TEAL, .22, motion="reveal")
    canvas.text("总结标题", "记住这一点", (410, 469, 1088, 91), 60, INK, .55, motion="rise")
    canvas.text("关键结论", "把结果写清楚，再决定下一步。", (410, 599, 1088, 79), 42, TEAL, 1.05, motion="rise")


def app_showcase(canvas):
    canvas.plate((270, 152, 1380, 731))
    canvas.text("界面演示标题", "在一个面板里完成检查", (345, 207, 1240, 112), 62, motion="rise")
    canvas.shape("模拟界面", (344, 345, 1232, 456), "#213754", .35, radius=18, motion="rise")
    canvas.shape("侧栏", (364, 372, 254, 401), "#16263c", .45, radius=12)
    for i, title in enumerate(("待处理", "正在检查", "已完成")):
        y = 424+i*101
        canvas.text("导航标签", title, (388, y, 203, 65), 31, MUTED, .65)
        canvas.shape("步骤演示卡", (650, y-5, 878, 74), "#395474", 1.1+i*.58, radius=12, motion="reveal")
    canvas.shape("操作焦点", (660, 423, 18, 58), LIME, 1.25, radius=8, keys=[
        {"t":1.25,"x":660,"y":423},{"t":2.65,"x":660,"y":423},
        {"t":3.08,"x":660,"y":524},{"t":4.3,"x":660,"y":524},{"t":4.73,"x":660,"y":625}])
    canvas.text("当前重点", "状态变化随操作推进", (727, 660, 720, 70), 40, INK, 4.75, motion="rise")
    canvas.replace_with_image("界面截图", "模拟界面", "侧栏", "导航标签", "步骤演示卡", "操作焦点", "当前重点")


def glass_shard(canvas):
    canvas.plate(color="#20233e")
    for i, (x, y, size, color, spread) in enumerate([
        (493, 325, 165, "#7a8ce0", -175), (658, 230, 206, "#c0adfc", -110),
        (1140, 334, 231, "#707dbd", 170), (1270, 474, 169, "#68caba", 225),
        (530, 581, 187, "#6962a2", -145), (1050, 568, 180, "#a6b9fa", 143),
    ]):
        t = i*.12
        canvas.shape("晶面碎片", (x,y,size,size), color, t, shape="diamond", keys=[
            {"t":t,"x":x+spread,"y":y-70,"scale":.57,"opacity":0},
            {"t":1.25+i*.08,"x":x,"y":y,"scale":1,"opacity":.46},
            {"t":3.5,"x":x+spread*.17,"y":y+22,"scale":.88,"opacity":.28},
        ])
    canvas.text("晶面标题", "聚焦一个主题", (415, 421, 1090, 158), 86, INK, 1.55, motion="rise", align="center")
    canvas.text("晶面副标题", "让关键信息先出现", (497, 597, 925, 78), 46, "#d0d9ff", 2.06, motion="rise", align="center")


def flight_route(canvas):
    canvas.plate((241, 196, 1438, 630), "#193241")
    canvas.text("路线标题", "把两个地点连起来", (327, 251, 1300, 95), 57, motion="rise")
    points = [(424, 635), (620, 569), (830, 500), (1040, 475), (1250, 499), (1478, 572)]
    for i, (first, last) in enumerate(zip(points, points[1:])):
        canvas.link("路径描边", first, last, TEAL, .9+i*.57, .6, 16)
    canvas.shape("出发标记", (408, 619, 32, 32), BLUE, .62, shape="ellipse", motion="pop")
    canvas.shape("到达标记", (1464, 558, 28, 28), LIME, 3.72, shape="ellipse", motion="pop")
    canvas.shape("移动指示点", (412, 623, 24, 24), INK, .9, shape="ellipse", keys=[
        {"t":.9+i*.57,"x":x-12,"y":y-12} for i,(x,y) in enumerate(points)])
    canvas.text("出发地", "起点", (355, 684, 200, 68), 40, BLUE, .67, motion="rise")
    canvas.text("到达地", "目的地", (1310, 621, 252, 68), 40, LIME, 3.78, motion="rise", align="right")


def aurora(canvas):
    canvas.plate(color="#14243b")
    for i, color in enumerate((BLUE, TEAL, PURPLE, "#69d4ef", "#94adee", "#83ebc2", "#bbaaf7")):
        x = 360+i*144
        y = 326+(i%3)*56
        canvas.shape("极光色带", (x,y,218,337), color, .14*i, shape="ellipse", opacity=.20,
                     keys=[{"t":.14*i,"x":x,"y":y+32,"scale":.85,"opacity":.08},
                           {"t":2.3+i*.13,"x":x-78,"y":y-66,"scale":1.18,"opacity":.26},
                           {"t":6.5,"x":x+80,"y":y-15,"scale":.96,"opacity":.18}])
    canvas.text("极光标题", "沿着光看见重点", (395, 411, 1130, 156), 83, INK, .74, motion="rise", align="center")
    canvas.text("极光说明", "用于出场、章节或结尾", (483, 589, 954, 76), 37, INK, 1.4, motion="fade", align="center")


def orbit(canvas):
    canvas.plate(color="#161f31")
    center=(626, 510)
    for size in (416, 325, 232):
        canvas.shape("同心轨道", (center[0]-size/2,center[1]-size/2,size,size),
                     "#496279", .17, shape="ring", stroke_width=2, motion="trace", motion_duration=.85)
    radius=144
    points=[]
    for i in range(21):
        angle = -pi*.72+pi*1.55*i/20
        points.append({"t":.30+1.74*i/20,"x":center[0]+radius*cos(angle)-16,
                       "y":center[1]+radius*sin(angle)-16})
    canvas.shape("绕轨信号", (points[0]["x"],points[0]["y"],32,32), LIME, .30, shape="ellipse", keys=points)
    canvas.shape("聚焦标识", (593,477,66,66), LIME, 2.02, shape="diamond", motion="pop", motion_duration=.36)
    canvas.text("轨道片头文字", "开启新一课", (939, 367, 705, 141), 79, INK, 2.24, motion="rise")
    canvas.text("轨道副标题", "静止几秒，让观众读完", (947, 538, 630, 107), 39, MUTED, 2.55, motion="rise")


def circle_focus(canvas):
    canvas.plate(color="#282135")
    center = (633, 505)
    for name, size, color, shape, width in (
        ("聚焦圆形", 330, "#743c66", "ellipse", 3),
        ("聚焦外框", 413, "#e99dcb", "ring", 4),
    ):
        x, y = center[0] - size / 2, center[1] - size / 2
        canvas.shape(name, (x, y, size, size), color, shape=shape, stroke_width=width, keys=[
            {"t": time, "x": x, "y": y, "scale": scale, "opacity": opacity}
            for time, scale, opacity in ((0, .24, .75), (1.45, 1.39, 1), (4.15, 1.39, 1), (5.55, .24, .75))
        ])
    for i, height in enumerate((52, 101, 166, 126, 61)):
        canvas.shape("声音标记", (527+i*45, center[1]-height/2, 24, height), "#ffe0f2", .65+i*.09,
                     radius=12, end=4.13, motion="reveal", motion_direction="up")
    canvas.text("聚焦标题", "先听一个例子", (995, 372, 650, 136), 76, INK, 1.55, motion="rise")
    canvas.text("聚焦说明", "把注意力留给此刻的声音", (1000, 530, 610, 78), 36, "#e6bfda", 2, motion="fade")


def geometric_rhythm(canvas):
    canvas.plate(color="#382b29")
    center = (613, 510)
    for i, color in enumerate(("#efb45a", "#e17d62", "#76c2a7", "#efb45a", "#e17d62", "#76c2a7")):
        size = 104
        start = .15+i*.06
        keys = []
        for t, radius, turn, scale in (
            (start, 38, 0, .38), (1.65, 166, .52, 1), (3, 98, 1.02, .62), (4.05, 182, 1.5, 1.02),
        ):
            angle = i*pi/3 + turn
            keys.append({"t": t, "x": center[0]+radius*cos(angle)-size/2,
                         "y": center[1]+radius*sin(angle)-size/2, "scale": scale})
        canvas.shape("节奏图形", (keys[0]["x"], keys[0]["y"], size, size), color, start,
                     shape="ellipse" if i % 2 else "diamond", keys=keys, motion="pop")
    canvas.shape("节奏中心", (579, 476, 68, 68), "#fce6c7", .9, shape="ring", motion="trace", stroke_width=7)
    canvas.text("节奏标题", "跟着节奏练一遍", (936, 390, 721, 139), 72, INK, 1.85, motion="rise")
    canvas.text("节奏说明", "每个动作都有自己的落点", (944, 555, 671, 82), 40, "#e9bd9f", 2.35, motion="rise")


def floating_cards(canvas):
    canvas.plate(color="#193138")
    canvas.text("系列标题", "从概览看细节", (309, 237, 1240, 110), 64, motion="rise")
    canvas.shape("概览面板", (327, 382, 721, 369), "#2b4a54", .3, radius=30, motion="rise")
    canvas.text("概览名称", "学习进度", (374, 420, 559, 70), 42, INK, .48, motion="fade")
    for i, width in enumerate((467, 392, 377)):
        canvas.shape("概览摘要", (377, 529+i*64, width, 19), "#5c7e83", .72+i*.12, radius=9, motion="reveal")
    canvas.shape("浮动圆角卡", (1132, 446, 458, 264), "#487578", .9, radius=23, keys=[
        {"t": .9, "x": 621, "y": 520, "scale": .56, "opacity": .55},
        {"t": 2.7, "x": 1132, "y": 446, "scale": 1, "opacity": .96},
    ])
    canvas.shape("细节卡高光", (1181, 507, 81, 6), TEAL, 2.52, radius=3, motion="reveal")
    canvas.text("细节说明", "本周完成 4 节", (1180, 540, 372, 81), 47, INK, 2.6, motion="rise")


def connected_workflow(canvas):
    canvas.plate(color="#1e2c43")
    canvas.text("流程标题", "一条需求，三步处理", (308, 224, 1308, 106), 64, motion="rise")
    steps = [("触发", "收到材料"), ("处理", "提炼重点"), ("交付", "整理成卡片")]
    for i, (tag, label) in enumerate(steps):
        x = 304+i*463
        start = .65+i*1.06
        if i:
            canvas.link("步间连线", (x-112, 559), (x-16, 559), TEAL, start-.5, .45)
        canvas.shape("处理步骤", (x, 435, 376, 245), CARD, start, radius=23, motion="rise")
        canvas.text("步骤标记", f"0{i+1}  {tag}", (x+32, 470, 304, 62), 30, LIME, start+.09, motion="fade")
        canvas.text("步骤内容", label, (x+32, 559, 314, 80), 43, INK, start+.24, motion="reveal")


def layered_passage(canvas):
    canvas.plate(color="#252b49")
    canvas.text("穿行主题", "让信息走完一程", (300, 226, 1240, 104), 65, motion="rise")
    centers = [(535, 606), (920, 557), (1355, 497)]
    for i, (x, y) in enumerate(centers):
        start = .28+i*.2
        canvas.shape("界面平面", (x-216, y-118, 432, 236), ("#354773", "#3e4976", "#375274")[i],
                     start, radius=20, motion="rise", motion_duration=.6, opacity=.88)
        canvas.shape("平面参考线", (x-169, y+32, 286, 8), "#7a8bb5", start+.35, radius=4, motion="reveal")
    for i, ((x, y), label) in enumerate(zip(centers, ("收集", "处理", "交付"))):
        if i:
            canvas.link("信息路径", centers[i-1], (x, y), "#a1e9cd", 1+i*.8, .82, 8)
        canvas.text("节点名称", label, (x-148, y-88, 296, 61), 45, INK, 1.16+i*.82,
                    motion="fade", align="center")
    canvas.shape("移动信号", (516, 587, 38, 38), LIME, 1.17, shape="ellipse", keys=[
        {"t": t, "x": x-19, "y": y-19, "scale": scale}
        for (x, y), t, scale in zip(centers, (1.2, 2.62, 3.51), (.7, 1, 1.26))
    ])


def shared_across_screens(canvas):
    canvas.plate(color="#263c4a")
    canvas.text("协作标题", "同一份计划，随处接着做", (306, 217, 1320, 117), 60, motion="rise")
    for i, (x, y, w, h, label) in enumerate([
        (328, 430, 474, 300, "大屏"), (752, 370, 450, 350, "平板"), (1220, 460, 293, 322, "手机"),
    ]):
        start = .56+i*.75
        canvas.shape("终端外框", (x, y, w, h), "#172f49", start, radius=23, motion="rise")
        canvas.shape("终端屏幕", (x+17, y+16, w-34, h-45), "#365272", start+.14, radius=15, motion="fade")
        canvas.text("终端名称", label, (x+38, y+35, w-76, 55), 30, BLUE, start+.27)
    canvas.shape("同一份工作卡", (382, 542, 248, 77), "#306567", 1.13, radius=13, keys=[
        {"t": 1.13, "x": 382, "y": 542}, {"t": 2.46, "x": 841, "y": 491}, {"t": 3.86, "x": 1242, "y": 587},
    ])
    canvas.text("工作卡名称", "培训计划", (395, 551, 222, 55), 37, INK, 1.13, align="center", keys=[
        {"t": 1.13, "x": 395, "y": 551}, {"t": 2.46, "x": 854, "y": 500}, {"t": 3.86, "x": 1255, "y": 596},
    ])


def voice_typing(canvas):
    canvas.plate(color="#303043")
    canvas.text("输入标题", "把说的话记下来", (303, 228, 1330, 112), 63, motion="rise")
    for i, glyph in enumerate(("听", "说", "写")):
        x = 732+i*150
        start = .4+i*.17
        end = 2.42
        canvas.shape("落下的键帽", (x, 397, 126, 102), "#505473", start, radius=17,
                     motion="pop", end=end)
        canvas.text("键帽文字", glyph, (x, 407, 126, 76), 42, INK, start+.09, align="center", end=end)
    canvas.shape("声音状态底板", (665, 406, 590, 86), "#385752", 2.12, shape="pill", motion="zoom")
    for i, height in enumerate((19, 38, 56, 29, 51, 32, 17)):
        canvas.shape("声波线", (825+i*41, 449-height/2, 14, height), "#b0f4d8", 2.42+i*.09,
                     radius=7, motion="reveal", motion_direction="up")
    canvas.shape("转录底板", (474, 554, 979, 146), "#47455f", 2.91, radius=24, motion="rise")
    canvas.text("转录示例", "今天的复盘从三个问题开始。", (533, 589, 861, 84), 51, INK, 3.13,
                motion="reveal", motion_duration=1.23)


def reference_prompt(canvas):
    canvas.plate(color="#3b2a38")
    canvas.text("提示标题", "把参考资料带进任务", (312, 221, 1298, 111), 62, motion="rise")
    canvas.shape("请求面板", (518, 604, 880, 151), "#553e54", .58, radius=23, motion="reveal")
    for i, label in enumerate(("讲稿", "课程大纲", "旧版视频")):
        x = 556+i*211
        t = 1+i*.22
        canvas.shape("参考资料标签", (x, 682, 185, 49), "#704a65", t, radius=11, motion="rise")
        canvas.text("参考资料名称", label, (x+13, 684, 159, 43), 27, INK, t+.12, align="center")
    canvas.text("请求文字", "用这三份资料做一页课程概览", (570, 621, 750, 56), 36, INK, 1.58, motion="reveal")
    canvas.shape("提交标记", (1323, 630, 45, 45), "#f0b3ce", 1.9, shape="arrow", motion="pop")
    canvas.shape("结果面板", (590, 382, 739, 173), "#684a60", 2.3, radius=20, motion="rise")
    canvas.text("结果标题", "课程概览", (647, 408, 638, 63), 41, INK, 2.59, motion="fade")
    canvas.text("结果摘要", "学习目标 · 关键概念 · 练习任务", (647, 486, 638, 54), 31, "#f0c4de", 2.85, motion="reveal")


def theme_comparison(canvas):
    canvas.plate(color="#232c40")
    canvas.text("对照主题", "让规范应用到页面", (310, 220, 1296, 107), 62, motion="rise")
    for i, (tag, fill, accent) in enumerate([
        ("原样式", "#4c536f", "#a7b5cc"), ("应用统一配色", "#2e625e", "#aff0d0"),
    ]):
        x = 325+i*690
        start = .65+i*1.75
        canvas.shape("样式预览", (x, 378, 577, 372), fill, start, radius=20, motion="reveal")
        canvas.text("对照标签", tag, (x+33, 402, 509, 61), 30, accent, start+.17, motion="fade")
        canvas.text("界面主标题", "课程概览", (x+35, 482, 506, 88), 57, INK, start+.34, motion="rise")
        canvas.shape("摘要线", (x+40, 600, 443, 11), accent, start+.46, radius=6, motion="reveal")
        canvas.shape("摘要线", (x+40, 651, 337, 11), accent, start+.56, radius=6, motion="reveal")
    canvas.shape("应用箭头", (921, 537, 78, 57), TEAL, 2.14, shape="arrow", motion="pop")


@dataclass(frozen=True)
class Preset:
    slug: str
    title: str
    aliases: tuple[str, ...]
    category: str
    duration: float
    draw: Callable[[Canvas], None]

    @property
    def id(self):
        return "motion-template-" + self.slug


PRESETS = (
    Preset("decision-tree", "分支决策树", ("Decision Tree", "分支决策树"), "流程", 10, decision_tree),
    Preset("nyt-graph", "趋势图表", ("NYT Graph", "趋势图表"), "数据", 10, trend_graph),
    Preset("product-promo", "产品卖点揭示", ("Product Promo", "产品卖点揭示"), "演示", 8, product_promo),
    Preset("welcome", "几何开场字卡", ("几何开场字卡",), "片头", 7, welcome),
    Preset("presenter-highlight", "口播关键词", ("口播关键词",), "口播", 6, presenter_highlight),
    Preset("presenter-list", "口播步骤卡", ("口播步骤卡",), "口播", 7, presenter_list),
    Preset("presenter-compare", "口播双栏对照", ("口播双栏对照",), "口播", 7, presenter_compare),
    Preset("presenter-takeaway", "口播总结卡", ("口播总结卡",), "口播", 6, presenter_takeaway),
    Preset("app-showcase", "界面分步聚焦", ("App Showcase", "界面分步聚焦"), "演示", 8, app_showcase),
    Preset("glass-shard", "晶面聚合标题", ("Glass Shard Title", "晶面聚合标题"), "片头", 6, glass_shard),
    Preset("flight", "跨城路线描边", ("NYC Paris Flight", "跨城路线描边"), "流程", 7, flight_route),
    Preset("aurora", "极光流动标题", ("Aurora", "极光流动标题"), "片头", 7, aurora),
    Preset("orbit-launch", "轨道汇聚片头", ("Orbit Launch", "轨道汇聚片头"), "片头", 6, orbit),
    Preset("circle-focus", "圆形聚焦转场", ("Voice Circle Reveal", "圆形聚焦转场"), "转场", 6, circle_focus),
    Preset("geometric-rhythm", "几何节奏卡", ("Salsa through instruments and dance", "几何节奏卡"), "转场", 6, geometric_rhythm),
    Preset("floating-cards", "界面卡片浮出", ("界面卡片浮出",), "演示", 6, floating_cards),
    Preset("connected-workflow", "三步任务流", ("三步任务流",), "流程", 6, connected_workflow),
    Preset("layered-passage", "分层界面穿行", ("分层界面穿行",), "演示", 6, layered_passage),
    Preset("shared-screens", "多屏协作演示", ("多屏协作演示",), "演示", 6, shared_across_screens),
    Preset("voice-typing", "语音转录演示", ("语音转录演示",), "演示", 6, voice_typing),
    Preset("reference-prompt", "资料引用演示", ("资料引用演示",), "演示", 6, reference_prompt),
    Preset("theme-comparison", "配色前后对照", ("配色前后对照",), "对照", 6, theme_comparison),
    *(Preset("art-" + key, row["motion"], (row["motion"],), "代码动画", 5,
             partial(code_styles.single, key)) for key, row in code_styles.ART.items()),
)
BY_ID = {preset.id: preset for preset in PRESETS}


def canonical_id(asset):
    # Published chat attachments from the first migration still resolve.
    if isinstance(asset, str) and asset.startswith("openmotion-"):
        candidate = "motion-template-" + asset.removeprefix("openmotion-")
        if candidate in BY_ID:
            return candidate
    return asset


@lru_cache(maxsize=len(PRESETS) * 2)
def _render_source(asset, ratio):
    preset = BY_ID[asset]
    canvas = Canvas(preset.title, preset.duration)
    preset.draw(canvas)
    project = m.normalize_project(canvas.project(), {})
    if ratio == "9:16":
        for shot in project["scenes"]:
            motion_layout.fit_layers(shot["layers"], project["ratio"], ratio, (72, 180, 1848, 900))
        project = m.normalize_project({**project, "ratio": ratio}, {})
    return {"project": project, "text_fields": canvas.text_fields, "image_slot": canvas.image_slot}


def item(asset, folder, ratio="16:9"):
    preset = BY_ID[asset]
    if ratio not in ("16:9", "9:16"):
        raise ValueError("画幅须为横版或竖版")
    return {"id": asset, "folder": folder, "title": preset.title, "motion": True,
            "category": preset.category, "seconds": preset.duration, **deepcopy(_render_source(asset, ratio))}


def project(asset):
    return deepcopy(_render_source(asset, "16:9")["project"])


def named(text):
    normalized = re.sub(r"[\s_-]+", "", text.casefold())
    return [preset.id for preset in PRESETS if any(re.sub(r"[\s_-]+", "", alias.casefold()) in normalized
                                                  for alias in preset.aliases)]
