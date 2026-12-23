"""Short on-screen terms, independent of narration, camera directions and subtitles."""
import re

import motion_sync

GUIDE = (
    "先问这个词单独放在大屏幕上，能否帮助观众理解或记住本镜。只展示能回答教学问题的核心概念、区别、关键条件、数据或动作结果。"
    "一件事可以只留一个有意义的词。无需补足列表，不能堆放零散名词。问候、过渡、求关注、评论邀请、告别只保留在声音和字幕里。"
    "禁止把章节用途、导演提示、简单介绍、总结互动之类的制作标签当成标题。最后停留在具体结论或完成的演示上。"
    "先分析叙事逻辑，再做视觉压缩。画面只放关键词，旁白原句仅用于 spoken、引文和触发时间。"
    "title 为具体主题词，通常 2～8 字。points 是画面节点，每项 2～6 字，最多 10 个汉字，"
    "保留必要的专名、否定、单位、适用条件。严禁用口播句子、复述句、疑问句、旁白指代和导演说明当标签。"
    "已有 points 时 screen 留空。只有一个重点时 screen 可放一个关键词。不要把标题重复到节点。"
    "中英文混排的空格不能作为语义分界。修饰成分要跟随中心词，连接词、情态词不要单独上屏。"
    "“只有甲才能乙”是必要条件 prerequisite。分别提取前提和目标两个完整短语，from_point=1、point=2，"
    "从前提连到目标，后半句用原文中的动作触发。不要将必要条件说成充分条件或已经发生的结果。"
    "keywords 只记录本镜画面确实必留的原词。已经能用动作表达的动词不要重复上屏。"
    "例如检查两个项目时，节点只放两个项目名，检查动作用人物表演。抽象变化只描述变化，避免把图解节点当作人物。"
    "标题只点题，避免写‘比喻、举例、分析、讲解’等创作提示。短标签去掉口语修饰，不得改动关键含义。"
    "两个本镜要点之间的联系只写一条边，如并列时 from_point=1、point=2，from_shot=本镜绝对编号。"
    "绝不写自身到自身的边。from、to 必须是 spoken 中不同的连续原文，保留否定词；不能用改写后的标签。"
    "比喻本身由 metaphor 或 narrative 表达，缺少明确连接的镜头 relations 留空数组。"
    "对触发词逐个指定 point_triggers。比较用两侧差异，判断用分叉，因果用状态传导，输入输出用交接，"
    "层级用容器展开，派发任务用 delegation 有向分支，同级讨论用 exchange 双向消息，核验用查找和比对。"
    "派发时 points 放接收者（若只有一类就只写一项），root 放发出方。平级协商时 points 放至少两个实际成员，"
    "从一个成员到另一个的 exchange 要注明 from_point 和 point。只说有多个同级成员时用这些成员的角色或通用名称。"
    "关系的 from、to 引用旁白，主画面只用短 source_label 和 points。"
    "提问与解答、定义、类比均不可标成因果。比喻先找喻体、动作、结果，写成能演出来的 narrative，"
    "有执行者就让角色实际操作或回应，没有人物的比喻用道具状态变化。不要把比喻再写成一行说明。"
    "人物已经操作、交接、核实或思考时，只把被操作的对象填进 points，动作写在 narrative。"
    "例如‘把它当成一位校对员，逐条核对’用校对员和被检查的清单，标签只写‘校对’‘核对项’，"
    "不要把‘把它当成一位校对员’写到画面。动画可完成的图解不申请整幅示意图。"
    '如有具象比喻，用 metaphor={"quote":"本镜原词","change":"延伸/分歧/偏离/累积/缺口/人物互动 选其一"}'
    '描述其变化。延伸表示前一项接出下一项，偏离表示轨迹或结果逐渐偏离预期。人物互动还要给 narrative。'
)
REPAIR = (
    "你是分镜编辑。只修复 windows 给出的绝对镜号，按原顺序返回 {\"shots\":[{\"shot\":1,"
    "\"title\":\"主题词\",\"points\":[\"节点词\"],\"point_triggers\":[\"原词\"],\"keywords\":[\"术语\"],"
    "\"visual\":\"道具或角色的动作与结果\",\"layout\":\"focus 或 list\","
    "\"relations\":[{\"kind\":\"sequence/cause/input/parallel/condition/prerequisite/containment/contrast/delegation/exchange/example 选其一\","
    "\"from_shot\":1,\"from\":\"原句\",\"to\":\"原句\",\"from_point\":1,\"point\":2,"
    "\"trigger\":\"原词\",\"source_label\":\"起点短词\",\"condition\":\"条件原词或空\"}]}]}。"
    "point 从 1 开始。没有关系时 relations 为空数组。禁止省略时段或使用要点编号。"
    "repair 指出了有误的内容。按 windows 的原句逐项修正，不可凭空补写因果、条件和核查结论。"
) + GUIDE

PLACEHOLDER = re.compile(r"^(?:(?:要点|镜头|分镜|画面|场景)\s*#?\d+|第\s*\d+\s*镜|画面方案待补齐|待补齐|待核对|待定)$")
QUESTION = re.compile(r"为什么|怎么会|为何|为什么会|是什么呢|怎么做呢|你有没有|有没有发现|什么意思|[?？]")
NARRATION = re.compile(r"^(?:你(?:要是|可以|觉得|会|问|有没有)|我们(?:来|会|要)|我来|它(?:会|是|自己|就|真的)|"
                       r"这(?:就|也|是)|比如说|简单来说|大多数时候|但(?:是|有时候)|所以|因为|其实|好像|就像|如果|让我们)")
CONNECTOR = re.compile(r"(?:[，,。；;！!？?]|的时候|然后|也就是|的结果是|的话就|就会|才会|以为自己|比喻为)")
WORD = re.compile(r"[A-Za-z][A-Za-z0-9._+#/-]*|\d+(?:\.\d+)?(?:%|万元|元|秒|分钟|小时|人|个|次)?")
STOP = re.compile(r"^(?:接下来|大家|今天|现在|可能|真的|其实|比如|简单来说|所以|这时|但是|大多数时候|"
                  r"特别|就是|我们|一个|那就|很多人|然后|那么|这里|千万|一定|自己|一个|什么|怎么|结果是|的话|比如说|"
                  r"想象一下|一条|一种|一些|一下|这就|知道|记得|你们|请问|这是|可以|如果|还有|或者|因为|就会|"
                  r"为什么|的是|的时候|一样|才是|好像|这个|它会|它的|你的|我的|你|它|我|给|把|从|就|也|很|被|让|在|要|都|和|又|是|但|的)+")
SPLIT = re.compile(r"[\s，。！？：；、,!?:;“”「」‘’（）()]+|(?<!\d)\.|\.(?!\d)|(?:就像|好比|比如|因为|所以|如果|但是|就是|然后|"
                   r"(?:你|我|他|她|它|我们|你们)(?:得|要|应该|必须|可以)|"
                   r"可以|能够|根据|进行|通过|需要|导致|造成|变成|还是|已经|甚至|再去|的时候|以及|并且|或者|同时|以为|还是)")
FILLER = re.compile(r"^(?:什么|怎么|为什么|这样|一下|地方|东西|情况|听起来|很多|一般|一定|特别|一个|一些|结果|很多人|这个|那个|有时候|说白了|比如说|那么|时候|没有|不是|怎么做|大家|几个|而且|如何|然后|这样子|为啥|可能|一样|所以|知道|真的|以为|的话)$")
# Protect complete numeric tokens, named entities, qualifiers and non-Chinese terms.
NUMBER = re.compile(r"\d+(?:\.\d+)?(?:%|万元|分钟|小时|元|秒|天|人|件|次|基点|百分点)?")
NEG = re.compile(r"未|不|无|没有|非|不能|不可|无需|禁止|避免|仅限|只有|必须")
FRAGMENT = re.compile(r"(?:(?:只?有|具备|需要|必须)?(?:良好|正确|合适|完整|好|清晰|明确|有效|足够|高质量)的"
                      r"|只有|才能(?:够)?(?:去|用好?|使用|进行|开始|让|做|把|将)?|才可以(?:用|去)?|才会)")


EDITORIAL = re.compile(
    r"(?:(?:开场|片头|开篇|引入|收尾|结尾|片尾|开头|结语|互动|总结|回顾|课程|内容|视频|本期|话题|过渡|知识点)"
    r"(?:介绍|导入|引入|引导|互动|总结|回顾|小结|收尾|结束|预告|号召|提问|环节|致谢|过渡|开场|回顾与总结)?"
    r"|(?:简单|简要|简短|初步|大致|快速)(?:的)?(?:介绍|回顾|总结|说明|了解|分享)"
    r"|(?:欢迎|感谢|谢谢)(?:大家|观看|收看|聆听|关注|支持|参与)"
    r"|(?:我们|咱们)?下(?:期|节|次|一节|一期)(?:视频|课|课程)?(?:再见|见|再会|预告)"
    r"|(?:欢迎|记得|请)?(?:在)?评论区(?:里|中)?(?:留言|交流|讨论|互动|见|分享)"
    r"|(?:欢迎|请|记得)?(?:点赞|转发|收藏|关注我们|关注我|一键三连|留言互动|点赞关注)|再见|大家好"
    r"|首先|其次|再次|最后|另外|此外|接下来|接着|接下来我们|然后|下面|第一|第二|第三|那就是|以上就是|以上内容|今天我们|总结一下"
    r"|(?:我们|大家)?(?:来|再来|一起)?(?:总结|回顾|小结)(?:一下|一下吧)?"
    r"|(?:总结|回顾|小结|结尾)(?:与|和|及)?(?:互动|致谢|告别|收尾)|(?:邀请|引导|欢迎)(?:评论|关注|互动|留言)|互动交流"
    r"|好啦|好了|好吧|好的|谢谢|我们下期见|评论互动|留言交流|下期再见|片尾互动"
    r"|第[一二三四五六七八九十\d]+(?:种|点|个|部分|个方面|个问题|步|个原因)(?:是|为)?)"
)


def housekeeping(value, spoken=""):
    """Exclude production notes and social prompts, while allowing actual UI instruction."""
    key = motion_sync.spoken_text(value)
    if key in {"评论区", "留言", "关注", "点赞", "收藏", "转发", "评论区留言", "评论区互动"}:
        action = r"(?:点击|打开|进入|管理|关闭|设置|审核|查看|找到|操作|如何|功能|按钮|发布|开启|处理|隐藏|分析|控制|置顶|权限|筛选)"
        # Only an action close to this exact control counts. A click in an unrelated
        # sentence is not evidence for turning an invitation into a UI tutorial.
        return not re.search(action + r"[^，。！？,!?]{0,7}" + key + "|" + key + r"[^，。！？,!?]{0,7}" + action, spoken)
    return bool(EDITORIAL.fullmatch(key))


def placeholder(value):
    return not value or bool(PLACEHOLDER.fullmatch(value.strip()))


def sentence(text):
    if not text:
        return False
    text = text.strip()
    key = motion_sync.spoken_text(text)
    width = len(WORD.sub("X", key))
    dangling = re.search(r"(?:并且|要么|正在做|(?:模式|类型|原因|步骤)有|真正|并|需要|不|才|的|把|将|用来)$", text)
    return (placeholder(text) or bool(FRAGMENT.fullmatch(text)) or bool(dangling) or width > 10 or len(key) > 30 or
            bool(CONNECTOR.search(text)) or
            len(key) >= 5 and bool(NARRATION.search(text) or QUESTION.search(text) or
                                   re.search(r"(?:[了啊呢吧呀吗]|的时候|的东西|的内容)$", text)))


def false_cause(link):
    """A question, definition or metaphor is not a causal premise."""
    return link.get("kind") == "cause" and bool(
        QUESTION.search(link.get("from", "")) or
        re.search(r"^(?:好比|就像|比如|举例|所谓|也就是说|简单来说)", link.get("to", ""))
    )


def candidates(spoken):
    """Extract complete spans when no language model is available. Never truncate a phrase mid-word."""
    text = spoken.strip()
    seen = {}
    def add(token, weight):
        token = token.strip("，。！？：；、,.!?:;“”「」‘’（）() \n")
        if len(token) > 2:
            token = re.sub(r"(?<!需)(?<!重)(?<!主)(?<!必)(?<!摘)要$", "", token)
        if token in {"重要","关键","亲自","有没有","才能","一遍","而且","想象","举例","比如","一下子"}:
            return
        if (not (2 <= len(token) <= 28) or sentence(token) or FILLER.fullmatch(token) or housekeeping(token, text) or
                re.search(r"(?:你|我|它|他|她)(?:会|得|要|能|就|也|的)?$|^(?:而且|但是|亲自|会给)", token) or
                re.search(r"^(?:自己|且|它|有没有|还会|有时|怎么|会这样|大概|顺着|当成|偶尔|完全|意识到|听起|相同)|"
                          r"(?:这样|一个|一样|其实|认为|时候|什么|一条|一组|一个人|特别|可能会|相同|听起|会给|但|猜下|以上|这种情况)$", token)):
            return
        pos = text.find(token)
        if pos < 0 or motion_sync.QUALIFIER.search(text[:pos]) or re.fullmatch(r"[\d.]+", token):
            return
        seen[token] = max(seen.get(token, 0), weight)
    for term in re.finditer(r"[“「《‘]([^”」》’]{2,12})[”」》’]", text):
        add(term[1], 10)
    for term in WORD.finditer(text):
        add(term[0], 7)
    # Extract complete objects of a predicate, not the connective or a dangling modifier.
    for part in re.split(r"[，。！？：；、,!?:;\n]|以及|和|与", text):
        part = re.sub(r"^(?:首先|其次|再次|最后|另外|接着|此外)\s*", "", part.strip())
        if metric := re.fullmatch(r"([\u4e00-\u9fff]{2,5})(?:提升|增长|增加|下降|减少|降低|提高)了?\d+(?:\.\d+)?(?:%|万元|元|秒|天|倍|个百分点)", part):
            add(metric[0], 10)
        if match := re.fullmatch(r".*?(?:用于|适用于|包括|包含|常见的有|主要有|应用于|支持|例如)([^，。]{2,9})", part):
            add(match[1], 8)
        if match := re.fullmatch(r"第[一二三四五六七八九十\d]+(?:种|类|个模式|个方法)(?:叫做|叫|是|为)?(.{2,10})", part.strip()):
            add(match[1], 9)
        if match := re.fullmatch(r"(?:自动|批量|定期|手动|逐一|实时|独立).{2,6}", part):
            add(match[0], 8)
        if match := re.search(r"(?:而)?((?:不必|无需|禁止|不得|不可|不能|不需要).{2,7})$", part):
            add(match[1], 8)
        if match := re.fullmatch(r"[a-zA-Z][a-zA-Z0-9+#.]*\s*(?:的)?([\u4e00-\u9fff]{3,7})", part.strip()):
            if not re.search("用|是|有|可以|能|在|适合", match[1]):
                add(match[1], 6)
    for clause in SPLIT.split(text):
        short = STOP.sub("", clause).removeprefix("亲自")
        short = re.sub(r"(?:了|吗|呢|啊|吧|呀|的话|一样|的时候|是什么|听起来|一遍)$", "", short)
        if not short:
            continue
        if len(short) > 5 or "的" in short:
            for token in re.split(r"的|并且|而且|用来|去|让|把|交给|转交给|传给|给|向|以及|之后|之前|和|与|再|后|先|又|很|完全|一下|各种|"
                                  r"当成|作为|一[个条组种位]|经常|偶尔会|自己在|保存|成为|有没有|遇到过|一路|亲自|一遍", short):
                add(STOP.sub("", token), 5 if len(token) <= 5 else 3)
        if len(short) <= 5 or WORD.fullmatch(short):
            add(short, 6 if len(short) <= 5 else 2)
    for match in re.finditer(r"(?:错误|正确|关键|主要|核心|重要|真实|有效|虚构|不同|可能)的([\u4e00-\u9fff]{2})(?=一路|要|[，。！？\s]|$)", text):
        add(match[0] if match[0].startswith(("错误","正确","真实","虚构","有效")) else match[1], 9)
    for match in re.finditer(r"下一个(?:词|字|步骤|节点|元素|选项)|(?:检查|复核|核验|核对|推荐|预测|检索|捏造|验证|暂停|提交|发送|查询|填写|编写)", text):
        add(match[0], 4)
    result = []
    for k in sorted(seen, key=lambda x: (-seen[x], text.find(x))):
        if not any(k in t or t in k or k.removeprefix("下一个") == t for t in result):
            result.append(k)
    return sorted(result[:4], key=text.find)


def short_label(text, spoken, terms=()):
    if placeholder(text):
        return ""
    if not sentence(text):
        return text
    pool = [t for t in terms if t in text and not sentence(t)] + candidates(text)
    # Dropping "未" or switching the amount is worse than omitting a label.
    for token in pool:
        if (token in spoken and all(n in token for n in NUMBER.findall(text))
                and all(n in token for n in NEG.findall(text))):
            return token
    return ""


def infer(phrase):
    """Only infer a relationship from an explicit connective, or leave it unclassified."""
    for pattern, kind in (
        (r"因为(.+?)(?:所以|因此)(.+)", "cause"),
        (r"(.+?)(?<!不)(?<!未)(?<!不会)(?<!没有)(?:导致|造成|引起)(.+)", "cause"),
        (r"先(.+?)(?:然后|再)(.+)", "sequence"),
        (r"(?:如果|若)(.+?)(?:就|则|那么)(.+)", "condition"),
        (r"(.+?)(?:而是|相比之下|但有时|但是|却)(.+)", "contrast"),
        (r"(.+?)(?:包含|包括)(.+)", "containment"),
        (r"(.+?)(?:转化为|转换为|转化成)(.+)", "input"),
    ):
        match = re.search(pattern, phrase)
        if match:
            sides = [candidates(s) for s in match.groups()]
            if all(sides):
                a, b = sides[0][-1], sides[1][0]
                if a != b and not (kind == "cause" and QUESTION.search(match[1])):
                    return kind, a, b
    return "", "", ""


def prerequisite(spoken, number):
    """Separate one stated precondition from its goal, preserving both source excerpts."""
    text = spoken.strip(" \t\n，,。！!；;“”「」")
    text = re.sub(r"^(?:PPT\s*第\s*\d+\s*页|[^：:\n。！？]{0,40}(?:动效|动画|视频)模板(?:的?内容)?|主题|内容|口播稿)"
                  r"\s*[：:]\s*", "", text, flags=re.I)
    if "才" not in text or QUESTION.search(text) or re.search(r"并非|不是|未必|不一定|不必|无需|难道|否则", text):
        return None
    match = re.fullmatch(
        r"(?P<before>(?:只有|必须|需要|要先|得先|先|拥有|具备|有|没有|通过|完成|满足|确保|准备好|在)"
        r"[^。！？；;，,]{1,32}?)[，,]?\s*(?:才能够?|才可以|才有可能)(?P<after>[^。！？；;，,]{1,32})", text)
    if not match:
        return None
    before, after = (s.strip() for s in match.groups())
    # 才能 can be a noun (e.g. 有音乐才能的学生).
    if after.startswith(("的", "够", "和", "与", "以及", "源于")) or "才能" in after:
        return None
    first = re.sub(r"^(?:只有|必须|需要|要先|得先|先|拥有|有)(?=.{2,})", "", before).strip()
    first = re.sub(r"^在(.+?)(?:的情况下|的前提下|之后|以后|时)$", r"\1", first)
    second = re.sub(r"^用(?=\s*[A-Za-z])", "使用", after)
    # Keep acronyms in their own typographic run within the same node.
    def label(part):
        return re.sub(r"(?<=[\u3400-\u9fff])(?=[a-zA-Z])|(?<=[a-zA-Z])(?=[\u3400-\u9fff])", " ", part)
    points = [label(first), label(second)]
    if (any(sentence(term) or FILLER.fullmatch(term) or not motion_sync.spoken_text(term) for term in points)
            or motion_sync.spoken_text(first) == motion_sync.spoken_text(second)):
        return None
    return {"title": "必要条件", "screen": "", "root": "", "layout": "relations",
            "points": points, "point_triggers": [before, after], "keywords": points.copy(),
            "relations": [{"kind": "prerequisite", "from_shot": number, "from": before, "to": after,
                           "from_point": 1, "point": 2, "trigger": after}],
            "visual": "先呈现前提，沿连接线传递强调，再揭示目标。"}


def logic_outline(spoken, number):
    return evidence_outline(spoken, number) or local_outline(spoken, number)


def evidence_outline(spoken, number):
    """Look for whole explanations before falling back to a connective in one clause."""
    def outline(title, terms, kind, edges):
        words = [word for word, _ in terms]
        quotes = [quote for _, quote in terms]
        links = [{"kind": kind, "from_shot": number, "from_point": a, "point": b,
                  "from": quotes[a-1], "to": quotes[b-1], "trigger": quotes[b-1],
                  "source_label": words[a-1]} for a,b in edges]
        return {"title": title, "screen": "", "points": words, "point_triggers": quotes,
                "relations": links, "layout": "list", "keywords": [],
                "visual": "按原文触发要点，分别展示每组关系" if links else "随讲解展示动作与结果"}

    # A paired analogy describes two ways of doing something, even if the
    # second half also happens to contain a verb an actor could perform.
    contrast = re.search(r"(?:传统|原来|过去|以前|旧版|第一种).{0,36}?(?:就?像是?|如同|好比)"
                         r"(.{2,28}?)(?:而|相比之下|另一种).{0,36}?(?:就?像是?|如同|好比)(.{2,28})", spoken, re.S)
    if contrast:
        sides = [re.search(r"(?:全凭|只靠|依赖|借助|依靠)[\u4e00-\u9fff]{2,6}?(?=的|[，。！？,]|$)"
                           r"|(?:开卷|闭卷|线上|线下|自动|手动|人工|远程)[\u4e00-\u9fff]{2,5}?(?=的|[，。！,]|$)", part)
                 for part in contrast.groups()]
        if all(sides) and sides[0][0] != sides[1][0]:
            return outline("两种方式对比", [(s[0], s[0]) for s in sides], "contrast", [(1,2)])

    # An enumeration is not a chain. Connect each cause to a result inside
    # that clause only. Omit the inference if either premise lacks evidence.
    items = re.split(r"首先|其次|第三[，,、]|最后[，,]", spoken)
    benefits = re.search(r"好处|优势|优点|收益", items[0])
    if benefits and 3 <= len(items) <= 4:
        pairs = []
        for clause in items[1:]:
            premise = re.search(r"(?P<what>[\u4e00-\u9fff]{2,5}?)(?P<verb>有了|可以|能够|支持)"
                                r"(?:随时|实时|自动|直接|实实在在的|可靠的|更多的)?(?P<what_else>[\u4e00-\u9fff]{2,5}?)"
                                r"(?=的|不再|大大|从而|因而|所以|因此|进而|[，,。；\s])", clause)
            if not premise:
                break
            effect = re.search(r"(减少|降低|避免|提高|提升|节约|缩短|省去|不需要|无需)(?:了|花.{1,6}力气?|花.{1,6}气力)?"
                               r"([\u4e00-\u9fff]{2,6}?)(?=的|整个|[，,。；\s]|$)", clause[premise.end():])
            if (not effect or re.search(r"不|未|并非", premise["what"])
                    or re.search(r"不[能会]?|未能|并非", clause[max(0,premise.start()-2):premise.start()])
                    or re.search(r"(?:不[能会]?|未能|没有|并非)$", clause[:premise.end()+effect.start()])):
                break
            subject = re.sub(r"^(?:[这那]?[本项套个份种]|[这那])", "", premise["what"].removesuffix("是").split("的")[-1])
            if len(subject)<2:
                break
            predicate = {"有了":"有","可以":"可"}.get(premise["verb"], premise["verb"])
            outcome = ("无需" if effect[1]=="不需要" else effect[1]) + effect[2]
            pairs.extend([(subject+predicate+premise["what_else"], premise[0]), (outcome, effect[0])])
        if len(pairs) == 2*(len(items)-1) and all(not sentence(label) for label,_ in pairs):
            return outline(("两项" if len(pairs)==4 else "三项")+benefits[0], pairs, "cause",
                           [(i,i+1) for i in range(1,len(pairs),2)])

    # Name the source, locate the evidence and use it. "检索" in a term's
    # definition alone cannot trigger an animated search.
    lookup = re.search(r"(资料册|参考手册|知识库|数据库|文档|档案|报告|文件|目录|记录)"
                       r"[^。！？]{0,12}?(?:快速|首先|先|去|里|中|进行)(?:快速)?(检索|查找|搜索|查阅|筛选|定位)"
                       r".{0,16}?(?:找到|获得|提取|选出).{0,14}?(段落|条目|案例|记录|数据|证据|文件|信息)"
                       r".{0,65}?(给出|生成|输出|形成|提交|整理出)(答案|结果|报告|方案|结论|清单)", spoken, re.S)
    if lookup and not re.search(r"无需|不要|不必|禁止|不能|不需要", lookup[0][:lookup.start(2)-lookup.start()]):
        source, action, found, verb, output = lookup.groups()
        topic = re.search(r"(?:称为|叫做|叫作)([^，,。！？\s]{2,10}?)(?=也就是|简称|[，,。！？\s])", spoken[:lookup.start()])
        terms = [(source,source), (action,action), ("相关"+found if "相关" in lookup[0] else found,found),
                 (verb+output,verb+output)]
        if alias := re.search(r"(?:简称|叫作|叫做|常听到的|也就是)\s*([A-Z][A-Z0-9-]{1,9})\b", spoken[:lookup.start()], re.ASCII):
            terms.insert(0, (alias[1], alias[1]))
        return outline(topic[1] if topic else action+"与"+output, terms, "sequence",
                       [(i,i+1) for i in range(1,len(terms))])

    # A restriction inside a demonstration ("却不让…") is not a second
    # alternative. Keep the constraint, the observed action and its consequence.
    constraint = re.search(r"(?:参加|进行)([\u4e00-\u9fff]{2,6}?)[，,\s]*(?:却|但)(?:不让.|不许|不能|不准)"
                           r"(?:携带|使用|带|看|用)(?:任何)?([\u4e00-\u9fff]{2,7}?)(?=他|她|只|[，,。！\s])", spoken)
    if constraint:
        start = spoken[constraint.end():]
        action = re.search(r"答题|作答|填表|写作|计算|操作|录入|查阅|提交", start)
        result = re.search(r"(?:就|便)(?:只得|只好|只能|可能|会)([\u4e00-\u9fff]{2,6}?)(?=这|[，,。！？\s]|$)", start)
        if action and result and action.end() < result.start():
            label = action[0]
            if re.search(r"(?:靠|凭).{0,12}(?:记忆|记住)", start[:action.start()]):
                label = "凭记忆"+label
            terms = [("禁用"+constraint[2],constraint[2]), (label,action[0])]
            if limit := re.search(r"超出(?:了)?(?:他的|她的|自己的)?([\u4e00-\u9fff]{0,4}范围)",
                                  start[action.end():result.start()]):
                terms.append(("超出"+limit[1],limit[0]))
            terms.append((result[0][1:],result[0]))
            return outline(constraint[1]+"的限制", terms, "", [])
    return None


def local_outline(spoken, number):
    """Return a reviewable keyword plan, independent of any specific course or style."""
    if dependency := prerequisite(spoken, number):
        return dependency
    words = candidates(spoken)
    kind, a, b = infer(spoken)
    title = words[0] if words else ("提问" if QUESTION.search(spoken) else "")
    links = []
    if kind:
        words = [a, b]
        title = {"contrast":"对比", "sequence":"步骤", "input":"输入与输出", "condition":"适用条件",
                 "cause":"原因与结果", "containment":"组成"}[kind]
        links = [{"kind":kind,"from_shot":number,"from":a,"to":b,"from_point":1,"point":2,
                  "source_label":a,"trigger":b}]
        if kind == "condition":
            # Retain the complete premise rather than shorten the scope of a condition.
            whole = re.search(r"(?:如果|若)(.+?)(?:就|则|那么)(.+)", spoken)
            premise = whole[1].strip(" ,，")
            if not sentence(premise) and not NEG.search(premise.replace(a, "")):
                title = premise
                words = [b]
                links = [{"kind":"condition","from_shot":number,"from":premise,
                          "to":whole[0],"point":1,"trigger":b,"condition":premise,"source_label":premise}]
            else:
                links = []
    if not kind and len(words) > 1:
        words = words[1:]
    elif not kind:
        words = []
    if not kind and re.search("好比|当成|就像|如同|比作", spoken) and words:
        title, words = words[-1], [title, *words[:-1]]
    if not kind and words and (check := re.search("核实|核对|查证|核查|检查|复核", spoken)) and not motion_sync.QUALIFIER.search(spoken[:check.start()]):
        fields = [t for t in [title, *words] if t not in {"核实","核对","查证","核查","检查","复核"}]
        if fields:
            title, words = check[0], fields
    return {"title":title, "screen":"", "points":words, "point_triggers":words.copy(),
            "keywords":words.copy(), "relations":links, "layout":"list" if len(words)>1 else "focus",
            "visual":"按语音触发关系动画" if links else "跟随语音依次突出关键词"}


def needs_plan(row):
    return bool(row.get("spoken") and placeholder(row.get("title")) and not any(
        row.get(k) for k in ("screen", "points", "keywords")))


def metaphor(value, spoken):
    if isinstance(value, dict) and isinstance(value.get("quote"), str):
        quote = value["quote"].strip()
        if (2 <= len(quote) <= 50 and value.get("change") in ("延伸", "分歧", "偏离", "累积", "缺口", "人物互动")
                and motion_sync.spoken_text(quote)
                and motion_sync.spoken_text(quote) in motion_sync.spoken_text(spoken)):
            return {"quote":quote, "change":value["change"]}
    for change, pattern in (
            ("偏离", r"越[^，。 ]{1,4}越(?:离谱|偏|远|严重)|偏离(?:航线|方向|轨道|路线|目标)|错误的路径|走偏|误差扩大"),
            ("延伸", r"接龙|接力|[猜选接](?:出)?下一个[词字]|预测下一个[词字]|环环相扣|一个接一个"),
            ("分歧", r"分岔|分叉|岔路口|走错路")):
        match = re.search(pattern, spoken)
        if match and not motion_sync.QUALIFIER.search(spoken[:match.start()]):
            return {"quote":match[0], "change":change}
    return None


def ground_analogy(row):
    """Recover the actor named in a spoken analogy, never a fixed presenter."""
    if row.get("narrative") or row.get("interaction") or row.get("character") or (
        row.get("shot_spec") or {}).get("kind") in ("data", "software"):
        return
    text = row.get("spoken", "")
    if not row.get("role") and all(link["kind"] == "example" for link in row.get("relations", [])):
        request = re.search(r"(你|我|用户|顾客|客户|学员)(?:让|请|要求)(它|他|她|助手|AI|客服|老师|同事)(推荐|提供|查询|查找|帮忙|整理|解释)", text)
        if request:
            import narrative
            event = {"kind":"request","quote":request[0],"actor":request[1],"event":request[3],
                     "focus":"请求内容","feedback":"出现请求气泡"}
            row["narrative"] = narrative.normalize({"actions":[event]},text)
            return
    analogy = re.search(r"好比|就像|如同|比作|当成|想象一下|相当于|打个比方|譬如", text)
    if not analogy:
        return
    # A role must be in the comparison clause. A bare 手 several clauses
    # later is commonly part of 手边 / 手册, not a character's occupation.
    clause = re.split(r"[，。；！？,;!?]|而且|但是|不过|随后", text[analogy.end():], maxsplit=1)[0]
    subject = re.search(r"(?:[一两]?[名位个])?([\u4e00-\u9fff]{1,5}(?:员|师|生|司机|同学|经理|顾客|店主|助手|工人)|"
                        r"同学|老师|学生|司机|顾客|店员|经理|助手|学徒|工人|机器人|选手|歌手|水手|骑手|车手|新手)", clause)
    if not subject:
        return
    role = re.sub(r"^.*(?:的|一个|一位|一名|像|把|你是|有个)", "", subject[1])
    if len(role) < 2 or re.search(r"动手|对手|亲手|产生|发生|先生$|上手|回手|伸手", role):
        return
    import narrative
    story = narrative.from_actor({"role":role, "spoken":text})
    if not story and re.search(r"迷糊|忘记|困惑|发愣|愣住|不懂|犹豫|犯错|不会|迟疑", text):
        cue = re.search(r"迷糊|忘记|困惑|发愣|愣住|不懂|犹豫|犯错|不会|迟疑", text)[0]
        story = narrative.normalize({"actions":[{"kind":"think", "quote":cue, "actor":role,
            "event":"停下思考", "focus":role, "feedback":"停顿，露出困惑的表情"}]}, text)
    if story:
        row.update(role=role, narrative=story)
        row.pop("narrative_cast", None)
