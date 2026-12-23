"""Character design notes shared by the director and the native vector rigs.

Only match records in the active project's library. A matching title isn't
needed for a renamed original, and no paths to local artwork are persisted.
"""

import re
from math import atan2, degrees, hypot


# form, role, casting cues, personality, delivery, fingerprints of retained v2/v1
DESIGNS = (
    ("speech-bubble", "对话气泡伙伴", r"对话气泡|气泡伙伴|问答助手|回复助手",
     "热情，好奇，先听问题，组织语言后开口回应", "snappy", ("3923b3801d6da1df", "8b482548c59fdc28")),
    ("network", "神经网络星团", r"神经网络星团|星团伙伴|预测助手",
     "活泼，边推演边点亮相关节点", "neutral", ("b0960d40248a6bd0", "8458ac42d9cea31d")),
    ("open-book", "知识检索小书灵", r"小书灵|书精灵|拟人书|检索伙伴|查证助手",
     "谨慎，先检索出处，看到依据后再回应", "calm", ("28ffaedab996983b", "35b7f6671575411b")),
    ("task-agent", "智能体任务搭子", r"任务搭子|任务伙伴|执行助手",
     "专注，接到任务立刻动手，交付时伸手示意", "snappy", ("6989e193623202de", "22ecf175d9ee03d6")),
    ("prompt-key", "提示词指令胶囊", r"指令胶囊|提示词伙伴|提示词精灵",
     "俏皮，先展示输入，再按键发送", "snappy", ("0ee29ee78c94acf7", "77ba35e230299fd3")),
    ("perception", "多模态感知精灵", r"感知精灵|多模态精灵|多模态伙伴",
     "好奇，抬眼观察图像，侧耳分辨声音", "neutral", ("21e916e04eef60d8", "66f29f8cd98c2a2d")),
)
FORMS = {item[0] for item in DESIGNS}


def identify(item):
    digest = str(item.get("sha256", "")).lower()
    labels = " ".join(filter(None, (item.get("title"), item.get("role_name"), *item.get("tags", []))))
    for form, name, cue, personality, tempo, fingerprints in DESIGNS:
        if digest.startswith(fingerprints) or re.search(cue, labels):
            return {"form": form, "name": name, "personality": personality, "tempo": tempo}
    return {}


def for_role(role, events, profiles):
    """Fallback for uncast agents. Ordinary people never become AI mascots."""
    if not re.fullmatch(r"(?i)(?:AI|人工智能|模型|大模型|智能体|AI助手|助手|机器人|智能助手|小助手|对话助手|检索助手|AI助理)", role):
        return None
    verbs = {event["kind"] for event in events if event["actor"] == role}
    words = "".join(event["quote"] for event in events if event["actor"] == role)
    if verbs & {"inspect", "reject"} or re.search("检索|核对|核实|查证", words):
        form = "open-book"
    elif re.search("图片|图像|声音|视频|音频", words):
        form = "perception"
    elif verbs & {"choose"} or re.search("预测|概率|下一个词", words):
        form = "network"
    elif verbs & {"handoff", "write"}:
        form = "task-agent"
    elif "type" in verbs:
        form = "prompt-key"
    else:
        form = "speech-bubble"
    return next((key for key, profile in profiles.items() if profile.get("form") == form and profile.get("asset")), None)


def mascot(part, form):
    """Paper cut-outs, in a 240 unit rig. Left arm is the acting hand."""
    pine, ink, jade, mint = "#23544b", "#193b33", "#52aa8c", "#a8dfbf"
    cream, white, orange = "#ffecd0", "#fff7e8", "#ed9250"
    part("脚下阴影", 51, 213, 141, 11, "#856949", shape="ellipse", opacity=.18)
    if form in ("task-agent", "prompt-key", "perception"):
        part("左脚", 72, 171, 29, 38, pine, rotation=25)
        part("右脚", 141, 169, 29, 38, pine, rotation=-22)
    if form == "network":
        for i, (x, y) in enumerate(((36, 61), (24, 124), (43, 180), (142, 36), (203, 80), (200, 164))):
            length = hypot(x-120, y-120)
            part("突触", (120+x-length)/2, (y+120)/2-3, length, 6, "#79b79e",
                 rotation=degrees(atan2(y-120, x-120)))
            part(f"神经节点{i+1}", x-16, y-16, 32, 32, (jade, mint, cream)[i//2], shape="ellipse")
        part("星团核心", 66, 67, 108, 109, mint, shape="ellipse")
    elif form == "speech-bubble":
        part("气泡背衬", 49, 66, 148, 124, jade, shape="ellipse", rotation=-12)
        part("气泡尾", 48, 146, 54, 59, cream, shape="triangle", rotation=-136)
        part("对话轮廓", 32, 44, 172, 139, cream, shape="ellipse", rotation=-10)
        for i in range(3):
            part(f"应答点{i+1}", 94+i*23, 145-i*2, 12, 12, jade, shape="ellipse")
    elif form == "task-agent":
        part("执行器", 64, 125, 115, 63, pine, radius=22, shape="rect")
        part("护罩", 46, 43, 150, 125, jade, shape="hexagon")
        part("内衬", 56, 51, 130, 108, mint, shape="hexagon")
        part("面罩", 63, 57, 116, 96, white, shape="hexagon")
        part("胸章", 104, 158, 34, 22, cream, shape="diamond")
    elif form == "prompt-key":
        part("指令胶囊", 15, 65, 210, 115, jade)
        part("输入面板", 24, 72, 192, 94, white)
        part("命令提示符上", 175, 105, 23, 8, pine, rotation=-42)
        part("命令提示符下", 175, 116, 23, 8, pine, rotation=42)
        part("输入光标", 51, 95, 7, 39, orange)
    elif form == "perception":
        part("感知外壳", 24, 9, 192, 178, jade, shape="triangle")
        part("感知面板", 39, 28, 162, 147, cream, shape="triangle")
        part("感知信号", 108, 32, 24, 24, orange, shape="ellipse")
        for i, height in enumerate((16, 28, 12, 24)):
            part(f"声波{i+1}", 95+i*14, 153-height/2, 8, height, jade)
    part("右臂", 171, 122, 23, 50, jade, rotation=-43)
    part("右手", 188, 151, 26, 24, mint, shape="ellipse")
    face = []
    eyes = []
    for side, x, sign in (("左", 93, -1), ("右", 145, 1)):
        face.append(part(side+"眉", x-9, 82, 18, 5, pine, rotation=7*sign))
        eyes.append(part(side+"眼", x-7, 94, 14, 20, ink, shape="ellipse"))
        eyes.append(part(side+"眼高光", x-4, 96, 5, 5, white, shape="ellipse"))
        face.append(part(side+"脸颊", x+9*sign-9, 114, 17, 9, "#f8ab78", shape="ellipse"))
    face.extend(eyes)
    face.append(part("笑嘴", 108, 116, 22, 13, "#914431", shape="ellipse"))
    face.append(part("嘴部高光", 113, 123, 12, 5, "#ffb588", shape="ellipse"))
    arm = [part("左臂", 40, 123, 23, 45, jade, rotation=36),
           part("左手", 17, 146, 30, 27, mint, shape="ellipse")]
    return arm, (56, 128), face, (120, 122), eyes
