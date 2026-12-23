"""A request-local tool registry and bounded model / tool / observation loop."""
from dataclasses import dataclass
import json
from time import monotonic
from typing import Callable


class ToolError(ValueError):
    """A safe, user-facing reason to stop instead of pretending a tool succeeded."""


@dataclass(frozen=True)
class Tool:
    name: str
    label: str
    description: str
    parameters: dict
    handler: Callable
    # Only read tools are proposed to the model. The host owns network and writes.
    model_visible: bool = True

    def schema(self):
        return {"name": self.name, "description": self.description,
                "parameters": {"type": "object", "additionalProperties": False,
                               "properties": self.parameters,
                               "required": [key for key, field in self.parameters.items() if "default" not in field]}}

    def validate(self, args):
        if not isinstance(args, dict) or args.keys() - self.parameters.keys():
            raise ToolError("工具参数无效，请重新说明要处理的内容。")
        checked = {}
        for name, field in self.parameters.items():
            value = args.get(name, field.get("default"))
            if field["type"] == "string":
                if (not isinstance(value, str) or len(value) > field["maxLength"]
                        or not value.strip() and "default" not in field):
                    raise ToolError(f"请提供有效的{field['description']}。")
            elif field["type"] == "integer":
                if type(value) is not int or not field["minimum"] <= value <= field["maximum"]:
                    raise ToolError(f"{field['description']}超出范围。")
            else:
                raise ToolError("工具参数类型不受支持。")
            checked[name] = value
        return checked


class Harness:
    """One instance per turn. No file paths, credentials or raw arguments in the public trace."""
    MAX_CALLS = 9
    MAX_READS = 6
    MAX_ROUNDS = 3
    MAX_OBSERVATION = 9000

    def __init__(self, report, *, disabled=()):
        self.report = report
        self.disabled = set(disabled)
        self.tools = {}
        self.trace = []
        self.observations = []
        self._seen = set()

    def register(self, tool):
        if tool.name in self.tools:
            raise ValueError("重复注册工具 " + tool.name)
        self.tools[tool.name] = tool

    def catalog(self):
        return [t.schema() for t in self.tools.values() if t.model_visible and t.name not in self.disabled]

    def call(self, name, args, *, from_model=False):
        tool = self.tools.get(name) if isinstance(name, str) else None
        if not tool or from_model and not tool.model_visible:
            raise ToolError("无法调用这项工具，请只使用当前项目提供的操作。")
        if len(self.trace) >= self.MAX_CALLS:
            raise ToolError("本次调用的工具过多，请缩小范围再试。")
        start = monotonic()
        record = {"name": name, "label": tool.label, "status": "failed"}
        self.trace.append(record)
        try:
            if name in self.disabled:
                record["status"] = "disabled"
                raise ToolError(f"管理员已关闭「{tool.label}」。")
            checked = tool.validate(args)
            key = (name, json.dumps(checked, sort_keys=True, ensure_ascii=False))
            if key in self._seen:
                raise ToolError("已停止重复的工具调用，请提供更具体的要求。")
            self._seen.add(key)
            self.report("正在" + tool.label)
            value = tool.handler(**checked)
            if from_model:
                if len(json.dumps(value, ensure_ascii=False)) > self.MAX_OBSERVATION:
                    raise ToolError("工具返回内容过长，请缩小查找范围。")
                self.observations.append({"name": name, "arguments": checked, "result": value})
            record["status"] = "done"
            return value
        except ToolError:
            raise
        except (OSError, ValueError, TypeError, KeyError, ImportError) as exc:
            raise ToolError(f"{tool.label}失败，请检查资料或稍后重试。") from exc
        finally:
            record["elapsed_ms"] = round((monotonic() - start) * 1000)

    def resolve(self, step):
        """A tool request is never a final answer. Feed its observation back to the planner."""
        for turn in range(self.MAX_ROUNDS + 1):
            left = self.MAX_READS - len(self.observations)
            choices = self.catalog() if turn < self.MAX_ROUNDS and left > 0 else []
            result = step(choices, list(self.observations))
            if not isinstance(result, dict) or "tool_calls" not in result:
                return result
            calls = result["tool_calls"]
            if calls == []:
                return result
            if (not choices or not isinstance(calls, list)
                    or not 1 <= len(calls) <= min(3, left, self.MAX_CALLS - len(self.trace))):
                raise ToolError("工具调用超出本轮范围，请缩小任务再试。")
            for call in calls:
                if not isinstance(call, dict) or set(call) != {"name", "arguments"}:
                    raise ToolError("未能解析工具调用，请重新说明要查找的内容。")
                self.call(call["name"], call["arguments"], from_model=True)
