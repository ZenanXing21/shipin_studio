"""Scene templates own the motion program. Video styles only constrain its presentation."""
from dataclasses import dataclass
from collections import Counter
import re

import mg_components
import code_styles
import mg_specs
import paper_story
import scene_routing
import scene_continuity


LOGIC_LAYOUTS = (
    ("prerequisite", "hierarchy"),
    ("delegation", "hierarchy"), ("exchange", "relations"),
    ("cause", "cause"), ("contrast", "compare"), ("containment", "containment"),
    ("input", "transfer"), ("sequence", "flow"), ("parallel", "parallel"),
)

# Different component ids can produce the same picture. In particular, a
# timeline, a cause chain and a sequence all use the same pin-and-line builder.
MOTION_FAMILY = {
    name: family for family, names in (
        ("node-path", ("steps", "timeline", "cause", "continuous-path")),
        ("paper-cards", ("paper-focus", "paper-flow", "paper-contrast", "paper-stack")),
        ("relation-rows", ("relations", "transfer", "handoff")),
        ("headline", ("highlight", "routed-text", "type-poster")),
        ("comparison", ("contrast", "comparison-cards")),
        ("bar-chart", ("bars", "ruler", "editorial", "icons")),
        ("peer-grid", ("parallel", "containment")),
    ) for name in names
}


def family(program):
    return MOTION_FAMILY.get(program, program)


def causal_pairs(links, count):
    """Each result depends on its own premise. Never invent a path between pairs."""
    if not 2 <= len(links) <= 3 or any(link["kind"] != "cause" for link in links):
        return False
    positions = [edge.get(key) or 0 for edge in links for key in ("from_point", "point")]
    return (min(positions) >= 1 and max(positions) <= count and len(set(positions)) == len(positions)
            and count-len(positions) <= 1)


def retrieval(row, spec):
    """A lookup and its downstream use need both a source and a search action."""
    if not 2 <= len(spec["items"]) <= 5 or row.get("layout") in {"compare", "cycle", "hierarchy", "timeline"}:
        return False
    text = row.get("visual_spoken") or row.get("spoken", "")
    return (re.search(r"资料|手册|原文|文件|知识库|文档|数据库|档案|记录|报告|书籍|目录|清单", text)
            and re.search(r"检索(?!增强|系统|技术|模型|工具)|查阅|翻阅|搜索(?!引擎)|查找|定位|查证|筛选|提取", text)
            and not re.search(r"(?:不必|禁止|不要|无需|不能|不需要|不再)(?:再|去|进行|重新)?(?:检索|查阅|翻阅|搜索|查找|定位|查证|筛选|提取)", text))


@dataclass(frozen=True)
class Template:
    name: str
    component: str = ""
    stage: str = ""
    prop: str = ""
    allow_saved: bool = False


# Strong constraints are handled before layout variation. The state belongs to one film.
class Library:
    def __init__(self):
        self.recent = []
        self.uses = Counter()
        self.family_uses = Counter()
        self.task = self.last_task = None
        self.prop = {}
        self.continuing = False

    def vary(self, preferred, options):
        if self.continuing and self.recent and self.task == self.last_task and self.recent[-1] in options:
            return self.recent[-1]
        if len(options) < 2 or preferred in {"paper-verification", "paper-stack", "paper-handoff"}:
            return preferred
        # The caller supplies only semantically compatible alternatives. Rank
        # across the film, then use template preference for deterministic ties.
        nearby = [family(name) for name in self.recent[-3:]]
        def score(name):
            group = family(name)
            return (group in nearby, name in self.recent[-3:], self.family_uses[group],
                    self.uses[name], name != preferred)
        return min(options, key=score)

    def routed(self, schema, row, spec, image, style, tabletop, native_stage):
        screen = schema.screen_type
        if screen == "illustration" and image and image.get("kind") == screen:
            return Template("插画镜头", component=screen)
        if screen == "illustration" and schema.metaphor and native_stage:
            if kind := paper_story.blocking(row, spec):
                return Template("场景演示 · " + kind, stage=kind)
        if screen == "character" and scene_routing.uses_character(row) and row.get("performers"):
            if native_stage and (kind := paper_story.blocking(row, spec)):
                return Template("场景表演 · " + kind, component="mascot", stage=kind)
            return Template("分层角色", component="mascot")

        layout = row.get("layout")
        links = {link["kind"] for link in schema.relations}
        if (not image and spec["kind"] not in {"data", "software"} and not row.get("performers")
                and links <= {"sequence", "input", "example"} and retrieval(row, spec)):
            return Template("检索与引用", component="reference-search")
        if spec["kind"] == "data" and (screen == "data" or (
                screen == "diagram" and layout in ("compare", "list") and links <= {"contrast", "parallel"})):
            has_meter = spec.get("unit") == "%" and len(spec["items"]) <= 3
            options = ("gauges", "bars") if has_meter else ("bars",)
            options += tuple(option for option in mg_components.FAMILIES["data"]
                             if option not in options and option != "gauges")
            choices = mg_components.prefer_style(style, "data", options)
            return Template("数据图表", component=self.vary(choices[0], choices))
        if screen == "diagram" or screen == "character" and not row.get("performers") and links:
            if "condition" in links:
                return Template("条件分支", component="branches")
            if layout == "cycle":
                return Template("循环图解")
            # Respect the validated graph even when a model called everything
            # a cause. Two independent benefits are not consecutive steps.
            count = len(spec["items"])
            if causal_pairs(schema.relations, count):
                return Template("独立因果对照", component="cause-pairs")
            if (layout == "relations" and links & {"cause", "sequence"} or
                    len(links) > 1 and "example" not in links):
                return Template("分组关系", component="relations")
            fallback = "flow" if spec["kind"] == "process" and layout in (None, "", "focus", "list") else layout
            structure = next((diagram for relation, diagram in LOGIC_LAYOUTS if relation in links), fallback)
            if layout != "timeline" or structure != "flow":
                layout = structure if structure not in (None, "", "focus") else "relations"
            options = mg_components.component_options(style, {**spec, "kind": "concept"},
                                                       {**row, "layout": layout}, tabletop=tabletop)
            choices = tuple(option for option in options if option not in code_styles.COMPONENTS) or ("relations",)
            if layout == "cause" and 2 <= count <= 6:
                choices += ("impact-chain",)
            return Template("内容图解", component=self.vary(choices[0], choices))

        if (style and (art := style.get("art")) and not (image or links or schema.actions)
                and len(spec["items"]) == 1):
            program = "art-" + art
            if art in ("type", "glitch") or code_styles.for_concept(row) == program:
                return Template("概念关键词", component=program)
        if image:
            return Template("图文讲解", component="routed-text")
        choices = mg_components.prefer_style(style, "concept", ("highlight", "type-poster", "stacked", "routed-text"))
        return Template("文字讲解", component=self.vary(choices[0], choices))

    def choose(self, schema, row, *, free, tabletop, style, image, ratio, background):
        spec = mg_specs.for_shot(row)
        self.task = (schema.intent, (row.get("teaching") or {}).get("purpose"),
                     tuple(sorted({edge["kind"] for edge in schema.relations})))
        self.continuing = row.get("continuity", {}).get("mode") == "continue"
        requested = row.get("directed", {}).get("kind")
        if requested in ("columns", "bars"):
            return Template("指定数据图表", component=requested)
        if requested == "interaction":
            import visual_directions
            if ratio != "16:9" or len(row.get("performers", ())) != 2:
                raise visual_directions.Unmet(f"第{schema.number}镜需要横版画幅和两位通过复检的角色，互动尚未完成。")
            return Template("指定人物互动", stage=paper_story.blocking(row, spec), component="mascot")
        if row.get("screen_type") and not self.continuing:
            self.prop.clear()
        native_stage = (ratio == "16:9" and free and not (image or (background or {}).get("asset"))
                        and schema.end-schema.start >= .7 and not row.get("vector"))
        if schema.component:
            if image and image.get("type") == "screenshot":
                return Template("真实界面截图", component="screenshot-card")
            return Template("软件操作演示", component="interface")
        if row.get("screen_type"):
            if image and image.get("kind") == "video":
                return Template("视频素材", component="routed-text")
            if row.get("_path") and not image:
                return Template("连续图解", component="continuous-path")
            if native_stage and not schema.relations and spec["kind"] not in ("data", "process"):
                # Explicit media and logical structures always win over inferred prop actions.
                if scene_continuity.drink_step(schema.spoken, bool(self.prop.get("cup"))):
                    return Template("按要求制作饮品", stage="drink", prop="cup")
                if (row.get("interaction") and row.get("performers") and len(row["performers"]) <= 2
                        and any(action["kind"] == "request" for action in schema.actions)):
                    return Template("服务台对话", stage="counter")
            return self.routed(schema, row, spec, image, style, tabletop, native_stage)
        if spec["kind"] == "character":
            spec = {**spec, "kind": "concept"}
        intent, spoken = schema.intent, schema.spoken
        interaction = row.get("interaction")
        links = {link["kind"] for link in row.get("relations", [])}
        graph = bool(links & {"input", "delegation", "exchange", "sequence"})
        if native_stage and intent not in ("data", "software", "condition") and (interaction or not graph):
            if (interaction and row.get("performers") and len(row["performers"]) <= 2 and
                    any(a["kind"] == "request" for a in schema.actions) and
                    re.search("愣住|什么|不清楚|模糊|问你|随便|追问", spoken) and not re.search("去冰|少冰|半糖", spoken)):
                self.prop = {}
                return Template("服务台对话", stage="counter")
            if scene_continuity.drink_step(spoken):
                return Template("按要求制作饮品", stage="drink", prop="cup")
            if (self.prop.get("cup") and re.search("奶茶|咖啡|饮品|交给|递给|做好|接过", spoken)):
                return Template("完成饮品", stage="drink", prop="cup")
            if not interaction:
                if kind := paper_story.blocking(row, spec):
                    return Template("场景表演 · " + kind, stage=kind)
                if not row.get("performers") and not row.get("character") and not style:
                    # Continue a checklist only while adjacent shots introduce real fields.
                    fields = [k for k in row.get("keywords", []) if k in spoken and len(k) <= 10]
                    if (fields and intent in {"parallel", "focus", "example", "accumulate"} and
                            (re.search("交代|补充|说清楚|填写|依次列出|提供以下", spoken)
                             or self.prop.get("fields") and re.search("再给|还要|另外|同时|也要|以及|还有|一次性", spoken))):
                        return Template("逐项补齐要求", stage="checklist", prop="fields")
                    if (len(fields) >= 2 and intent not in {"cause", "sequence", "input", "containment"}
                            and re.search(r"所谓|说白了|指的是|也就是说|换句话说", spoken)):
                        return Template("把术语还原成一句话", stage="definition")
                    if not row.get("relations") and re.search(r"只\s*(?:说|写|发|喊|给|提).{0,5}[“「]", spoken):
                        return Template("原话缺少条件", stage="missing")
                if not row.get("performers") and not row.get("relations") and (not style or schema.metaphor):
                    if intent == "missing" and 1 <= len(spec["items"]) <= 4:
                        return Template("未决信息", stage="missing")
                    if intent == "accumulate" and 2 <= len(spec["items"]) <= 5:
                        return Template("递增组合", stage="accumulate")
                    if intent == "verify" and len(spec["items"]) <= 2 and not mg_components.is_verification(row, spec):
                        return Template("核查证据", stage="evidence")
        # Scene templates select one concrete implementation, never a pool of motions.
        options = mg_components.component_options(style, spec, row, tabletop=tabletop)
        if image or schema.actions:
            options = tuple(k for k in options if k not in code_styles.COMPONENTS)
        if not options:
            return Template(row.get("layout") or "focus", allow_saved=row.get("layout") == "cycle" and not schema.actions)
        preferred = options[0]
        count = len(spec["items"])
        if preferred not in ("paper-verification", "paper-stack", "paper-handoff") and not style:
            if intent == "data":
                if spec.get("unit") == "%" and count <= 3:
                    preferred = "gauges"
                elif count >= 4:
                    preferred = "bars"
            elif intent == "sequence" and count > 3:
                preferred = "process-rail"
            elif intent == "parallel" and any(len(item["label"]) > 9 for item in spec["items"]):
                preferred = "peer-rows"
            elif (intent == "focus" and count == 1 and schema.end-schema.start < 3.2
                  and preferred not in code_styles.COMPONENTS):
                preferred = "type-poster"
            if preferred not in options:
                preferred = options[0]
        preferred = self.vary(preferred, options)
        return Template(intent + " · " + preferred, component=preferred,
                        allow_saved=not interaction and not schema.actions and not style and not tabletop
                        and intent in {"sequence", "parallel", "contrast", "input", "cause", "containment"})

    def remember(self, template, *, executed=""):
        program = executed or template.stage or template.component
        self.recent.append(program)
        self.last_task = self.task
        self.uses[program] += 1
        self.family_uses[family(program)] += 1
        for key in list(self.prop):
            if key != template.prop:
                del self.prop[key]
