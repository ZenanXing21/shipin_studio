"""Ground a scene's actions and observable feedback in its spoken material."""

from collections import defaultdict
import re

import motion_sync


KINDS = {"arrive": "进入", "inspect": "发现或核对", "request": "提出请求", "acknowledge": "确认",
         "handoff": "交接", "demonstrate": "展示", "react": "回应", "other": "其他动作",
         "think": "思考", "write": "书写", "type": "输入", "choose": "选择", "reject": "发现不符"}
MAX_ACTIONS = 8
INSTRUCTION = (
    '有真实叙事动作时，为镜头补充 narrative。先判断有几个不同的动作；一个动作应改变位置、信息、对象状态或人物反应。'
    '按实际关系拆动作。同一动作的走位和表情属于同一项，等待、接受和拒绝只有原文讲到才加入。'
    '先描述画面如何表达动作，再拆观看体验：观众视线落在哪里，下一刻能看到什么反馈。'
    'actor 和 target 只能指能主动表演的角色。target 是接收动作的角色，没人接收就留空。'
    '物件、界面、轨迹和容器写进 object 或 staging，绝不能把它们填成角色。'
    '抽象运算、文字生成和路径变化只用图解。原文明确拟人，或有人操作、交接、对话，才写角色。'
    '人物比喻要按真实动作拆解，犹豫或困惑用 think。不要只写 other 或旁观。'
    '示例 narrative={"location":"场所","actions":[{"actor":"发起角色","target":"接收角色或空字符串",'
    '"event":"发生了什么","kind":"' + "/".join(KINDS) + '",'
    '"quote":"本镜旁白原词","object":"相关物件原词或空字符串","staging":"应看见的动作或变化","focus":"视线焦点",'
    '"feedback":"可观察到的结果","emphasis":"actor/target/object"}]}。'
    '按发起者拆问答，request 后另列实际回答者的 react。把思考 think、书写 write、输入 type、'
    '选择路径 choose、核对 inspect、发现不符 reject、确认成功 acknowledge 分开，按原文推进。'
    '核对过程和核对结果是两件事。只出现核对要求时不添加结论。'
    'quote 引用动作本身的词，object 写实际被操作的物件，feedback 写动作造成的状态变化。'
    '受众称呼、岗位名称、软件功能、适用人群和学习路线都可以用图解或标签表达。'
    '只有剧情或实际演示中的人物行动才入镜。站在旁边、摆手和招呼不能代替演示。'
    '没有人物事件的概念、数据或图解镜头继续使用原逻辑，省略 narrative。')


# For a legacy storyboard with a named actor but no action track. These
# verbs produce only the quoted movement, never an invented second person.
VERBS = (
    ("think", r"思考|想了想|犹豫|停笔|遇到不会的题|犯迷糊|困惑|迟疑|发愣|记错|记混|回想|回忆"),
    ("write", r"写下|落笔|提笔|写了|编了一大段|填写|书写|签字|作答|答题|写答案"),
    ("type", r"输入|敲下|键入|打字"),
    ("request", r"提问|发问|询问|问(?:AI|助手|了)"),
    ("react", r"回答|回复|作答|回应"),
    ("choose", r"下一个词|选择路径|选错|走错|错误的路径|分岔"),
    ("inspect", r"检索|查阅|核对|核实|查证|复核|比对|检查一遍|搜索|翻阅|翻一翻|翻开"),
    ("reject", r"查无记录|没有找到|没查到|对不上|不匹配|不一致|不通过|查不到"),
    ("acknowledge", r"确认无误|验证成功|核对通过|核实无误|检查通过|确认收到"),
)

EVENT_WORDS = {
    **dict(VERBS),
    "arrive": r"走近|走进|走到|来到|进门|进店|转身走向",
    "request": r"提问|发问|询问|问了|问(?:文档|AI|助手|同事|店员|老师|柜员|客服)|请求|点单|"
               r"请(?:推荐|提供|查询|查找|帮|给|递|拿)|(?:让|请|要求).{1,12}(?:推荐|提供|查询|查找|帮忙|整理|解释)",
    "react": r"回答|回复|答复|回应|作答|同意|拒绝|愣住|惊讶|反问|笑了|说道",
    "acknowledge": r"确认|通过|点头|答应|收到|无误",
    "handoff": r"递|交给|交付|交接|接过|接住|取走|送到|转交",
    "inspect": r"检索|查询|查阅|核对|核实|查证|复核|比对|查找|查一查|检查|搜索|翻开|翻阅|翻一翻|查看|打开",
    "choose": r"下一个词|选择|点选|挑选|选错|走错|错误的路径|分岔|推演",
    "reject": dict(VERBS)["reject"] + r"|暂缓|不予|退回|暂不|不能引用|停止|撤回",
    "demonstrate": r"(?:展示|演示|示范|打开|合上|点击|拖动|拖拽|移动|翻开|摊开|翻到|切换|把.{1,14}放入)",
}


def grounded_story(row):
    """Keep events with a performed action and discard incidental audience roles."""
    story = row.get("narrative")
    if not story or row.get("interaction"):
        return story
    from character_skills import PHYSICAL

    actions = []
    for event in story["actions"]:
        quote = event["quote"]
        if re.search(r"不要|别去|不必|无需|没有必要", quote):
            continue
        kind = event["kind"]
        physical = kind in ("demonstrate", "other") and any(re.search(pattern, quote) for pattern in PHYSICAL.values())
        depicted = kind in EVENT_WORDS and re.search(EVENT_WORDS[kind], quote, re.I)
        answer = kind == "react" and any(
            earlier["kind"] == "request" and earlier.get("target") == event["actor"] for earlier in actions
        ) and re.search(r"推荐|提供|给出|返回", quote)
        if physical or depicted or answer:
            new_kind = "demonstrate" if kind == "other" else kind
            actions.append({**event, "kind": new_kind})
    speakers = {event["actor"] for event in actions}
    for event in actions:
        if event.get("target") not in speakers and event["kind"] != "handoff":
            event["target"] = ""
            if event.get("emphasis") == "target":
                event["emphasis"] = "object" if event.get("object") else "actor"
    return {**story, "actions": actions} if actions else None


def acted_event(row):
    """Can a real interaction carry this explanation without losing a diagram?"""
    story = row.get("narrative") or {}
    actions = story.get("actions") or []
    if (not actions or (row.get("shot_spec") or {}).get("kind") in {"data", "software"}
            or len(row.get("points") or ()) > (5 if any(a.get("kind") in {"type","write"} for a in actions) else 4)
            or row.get("layout") == "relations" and len(row.get("relations") or ()) > 1
            or row.get("layout") in {"software", "compare", "hierarchy", "cycle", "timeline", "containment"}
            or any(link["kind"] not in {"sequence", "example", "input", "cause", "parallel"}
                   for link in row.get("relations") or ())):
        return False
    spoken = row.get("visual_spoken") or row.get("spoken", "")
    for action in actions:
        actor, kind, phrase = (action.get(k, "") for k in ("actor", "kind", "quote"))
        if (not actor or not phrase or motion_sync.spoken_text(phrase) not in motion_sync.spoken_text(spoken)
                or not re.search(EVENT_WORDS.get(kind, r"(?!)"), phrase, re.I)
                or re.search(r"不要|不必|无需|禁止|并未", phrase)):
            continue
        if kind in {"request", "handoff"} and action.get("target") and (
                action["target"] in spoken or row.get("interaction") or
                any(a.get("actor") == action["target"] for a in actions)):
            return True
        if kind not in {"write", "type", "inspect", "choose", "handoff"}:
            continue
        if (actor in spoken or row.get("character") or row.get("interaction") or
                re.search(rf"(?:一个人|一[个位名].{{0,4}}{HUMAN}|像|比作|扮演|化身|走进|拿起|提笔|递给|接过|翻开|翻阅)", spoken)
                and (action.get("object") or len(actions) > 1)):
            return True
    return False


HUMAN = r"(?:员工|专员|学员|人员|同学|老师|经理|学生|考生|店员|顾客|客户|工程师|设计师|会计|同事|主管|助理)"


def spoken_performance(row):
    """Recover an omitted human demonstration from a quoted subject and action."""
    if (row.get("shot_spec") or {}).get("kind") in {"data", "software"}:
        return None
    text = row.get("visual_spoken") or row.get("spoken", "")
    # Only infer a transfer with explicit people on both ends and a named
    # object. Never assign a recipient to "提交" alone.
    transfer = re.search(rf"({HUMAN})(?:把|将)([\u4e00-\u9fffA-Za-z0-9]{{1,10}}?)(递给|交给|转交给|交付给)({HUMAN})", text)
    if (transfer and transfer[1] != transfer[4] and not row.get("character")
            and not re.search(r"(?:不要|禁止|不能|不准|不让|无需)(?:让|要求)?$", text[:transfer.start()])
            and not re.search("不要|不能|无需|不必|禁止|并未|没有|不准", transfer[2])):
        story = normalize({"actions":[{"kind":"handoff", "actor":transfer[1], "target":transfer[4],
                          "object":transfer[2], "event":transfer[3]+transfer[4], "quote":transfer[0],
                          "emphasis":"object"}]}, text)
        if acted_event({**row, "narrative":story}):
            return story
    if row.get("character"):
        return None
    subject = re.search(
        r"(?:^|[，。！？,：:\s]|如果|假如|让|比如|如同|好比|就像|一位|一名|一个)"
        rf"([\u4e00-\u9fff]{{0,4}}{HUMAN}|一个人)"
        r"(?=正在|在|正|去|先|把|拿|用|会|打开|翻|填|写|核|查|检查|输入|递|提交|参加|收到|接过)", text)
    if not subject:
        return None
    role = re.sub(r"^(?:如果|假如|请|让|有个|一个|一名|一位|比如|就像)", "", subject[1]) if subject[1] != "一个人" else subject[1]
    # Keep only the actions performed by this subject. Never infer a presenter
    # from the audience or assign later abstract operations to the first person.
    fragment = re.split(r"这(?:其实)?就是|(?:而|但|再看)?(?:模型|系统|程序)(?:将|会|可以|自动|开始)",
                        text[subject.end():], maxsplit=1)[0]
    story = from_actor({"role": role, "spoken": fragment})
    if not story or not acted_event({**row, "narrative": story}):
        return None
    return story


def from_actor(row):
    role, spoken = row.get("role"), row.get("spoken", "")
    if not role or row.get("relations") or (row.get("shot_spec") or {}).get("kind") in ("software", "data"):
        return None
    actions = {}
    # The semantic action is anchored in speech. The chosen rig determines the pose.
    from character_skills import PHYSICAL
    for name, pattern in PHYSICAL.items():
        for match in re.finditer(pattern, spoken):
            if not re.search(r"(?:不要|无需|不必|不用|没|未|别|不)$", spoken[:match.start()]):
                actions[match.start()] = {"kind": "demonstrate", "quote": match[0], "actor": role,
                                          "event": match[0], "focus": role, "emphasis": "actor"}
    for kind, pattern in VERBS:
        if match := re.search(pattern, spoken, re.I):
            start = match.start()
            if re.search(r"(?:不要|没有|不必|无需|不用|并未|不|没|未)$", spoken[:start]):
                continue
            actions.setdefault(start, {"kind": kind, "quote": match[0], "actor": role, "event": KINDS[kind],
                                       "focus": role, "emphasis": "actor"})
    return normalize({"actions": [actions[k] for k in sorted(actions)]}, spoken)


def dialogue(row):
    """Ground an omitted speaker pair in an actual question and answer."""
    if row.get("relations") or (row.get("shot_spec") or {}).get("kind") in ("data", "software"):
        return None
    spoken = row.get("spoken", "")
    ask = re.search(r"(你|我|用户|学员|客户)(?:向|去问|问了?|请)(AI助手|AI|助手|客服|老师|模型)(?:提问|一个问题)?", spoken, re.I)
    if not ask:
        return None
    reply = re.search(r"(?:它|对方|他|她|AI|客服|老师)?(?:回答|回复|答复|给出答复)", spoken[ask.end():], re.I)
    if not reply:
        return None
    person, helper = ask[1], ask[2]
    events = [dict(actor=person, target=helper, quote=ask[0], kind="request", event="提出问题", focus=person),
              dict(actor=helper, target=person, quote=reply[0], kind="react", event="回应提问", focus=helper)]
    story = normalize({"actions": events}, spoken)
    return story if story and len(story["actions"]) == 2 else None


def text(value, limit):
    return " ".join(value.split())[:limit] if isinstance(value, str) else ""


# Older model replies often put the object being operated on in the listener slot.
# Keep an explicitly acting or personified object, e.g. a talking book.
SURFACE = re.compile(r"(?:输入框|文本框|文本行|文本区域|对话框|气泡|画面|屏幕|界面|屏幕区域|面板|"
                     r"按钮|进度条|窗口|表单|文档|文字|页面|纸张|表格|图表|清单|轨迹|路径|空白处|流程图|"
                     r"白板|黑板|键盘|鼠标|菜单|杯子|柜台)$")
PERSONIFIED = re.compile(r"拟人|精灵|机器人|吉祥物|小助手|化身")


def normalize(value, spoken):
    if not isinstance(value, dict) or not isinstance(value.get("actions"), list):
        return None
    narration = motion_sync.spoken_text(spoken)
    found, repeated = {}, defaultdict(int)
    for item in value["actions"][:MAX_ACTIONS]:
        if not isinstance(item, dict):
            continue
        action = {key: text(item.get(key), limit) for key, limit in (
            ("actor", 40), ("target", 40), ("event", 60), ("quote", 60), ("object", 35),
            ("staging", 120), ("focus", 65), ("feedback", 100))}
        quote = motion_sync.spoken_text(action["quote"])
        if not (quote and action["actor"] and action["event"]):
            continue
        offsets = list(motion_sync.excerpt_occurrences(narration, quote))
        if not offsets:
            continue
        offset = offsets[min(repeated[quote], len(offsets)-1)]
        repeated[quote] += 1
        if motion_sync.spoken_text(action["object"]) not in narration:
            action["object"] = ""
        kind = text(item.get("kind"), 25)
        if kind not in KINDS or kind == "other":
            kind = next((name for name, pattern in VERBS if re.search(pattern, action["quote"], re.I)
                         and not re.search(r"不要|不必|没有|无需|禁止|并未", action["quote"])), "other")
        emphasis = item.get("emphasis")
        action.update(kind=kind,
                      emphasis=emphasis if emphasis in ("actor", "target", "object") else "actor")
        key = (offset, action["actor"], motion_sync.spoken_text(action["event"]))
        found.setdefault(key, action)
    if not found:
        return None
    actions = [action for _, action in sorted(found.items(), key=lambda pair: pair[0][0])]
    speakers = {a["actor"] for a in actions}
    for action in actions:
        target = action["target"]
        if target and target not in speakers and not PERSONIFIED.search(target) and (
                target == action["object"] or SURFACE.search(target)):
            action["target"] = ""
            if not action["object"] and motion_sync.spoken_text(target) in narration:
                action["object"] = target
            if action["emphasis"] == "target":
                action["emphasis"] = "object" if action["object"] else "actor"
    return {"location": text(value.get("location"), 60), "actions": actions}


def retail_story(interaction, spoken):
    if not interaction:
        return None
    data = {
        "enter": ("arrive", "顾客", "", "进店", "人物从门外走到店内", "门口和人物走位", "门扇打开，人物跨过门槛", "object"),
        "order": ("request", "顾客", "店员", "点单", "顾客转向柜台并提出请求", "顾客和点单小票", "柜台出现请求内容", "object"),
        "receive": ("handoff", "店员", "顾客", "交付饮品", "店员把杯子交到顾客手边", "杯子与两人的手", "杯子换到顾客一侧", "object"),
    }
    fields = ("kind", "actor", "target", "event", "staging", "focus", "feedback", "emphasis")
    actions = [{**dict(zip(fields, data[item["action"]])), "quote": item["quote"]} for item in interaction["actions"]
               if item["action"] in data]
    return normalize({"location": interaction["place"], "actions": actions}, spoken)


def roles(story):
    return list(dict.fromkeys(name for action in story["actions"] for name in (action["actor"], action["target"]) if name))


def merge(left, right, spoken):
    stories = [story for story in (left, right) if story]
    if not stories:
        return None
    return normalize({"location": stories[0]["location"],
                      "actions": [action for story in stories for action in story["actions"]]}, spoken)


def clock(row):
    if "start" not in row or "end" not in row:
        return []
    start, end = row["start"], row["end"]
    actions = row["narrative"]["actions"]
    spoken = motion_sync.spoken_text(row.get("spoken", ""))
    anchors = defaultdict(list)
    occurrences = {}
    previous = start
    for i, action in enumerate(actions):
        quote = action["quote"]
        key = motion_sync.spoken_text(quote)
        match = motion_sync.find_quoted_anchor(row.get("cues", []), quote, quote, start, end, after=occurrences.get(key))
        if match:
            occurrences[key] = match[0]+.001
        fraction = max(0, spoken.find(motion_sync.spoken_text(quote))) / max(1, len(spoken))
        anchor = match[0] if match else start + (end-start)*fraction
        previous = max(previous, min(end-.035, anchor))
        anchors[previous].append(i)
    windows = []
    ticks = list(anchors)
    for beginning, following in zip(ticks, [*ticks[1:], end]):
        count = len(anchors[beginning])
        step = (following-beginning)/count
        for index in range(count):
            windows.append((round(beginning+index*step-start, 4), round(beginning+(index+1)*step-start, 4)))
    return windows
