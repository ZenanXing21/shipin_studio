"""Regressions for research before writing and project-scoped tool calls."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from agent_harness import Harness, Tool, ToolError
import model
import production
import providers
import server
from studio_tools import StudioTools, web_topic


RESEARCH_REQUEST = ("多智能体协作相关的视频，我要做一个3分钟以内的口播稿，"
                    "现在互联网上帮我检索相关知识，再帮我写稿。")
SOURCE = {"index": 1, "title": "多智能体论文", "url": "https://example.org/papers/agents"}
RESULT = {"summary": "协调器把任务分给多个角色。[ref_1]", "sources": [SOURCE]}


class HarnessTests(TestCase):
    def test_planner_receives_results_and_cannot_repeat_or_call_private_tools(self):
        run = Harness(Mock())
        read = Mock(return_value={"text": "项目资料"})
        network = Mock()
        run.register(Tool("read", "读取", "读取正文", {}, read))
        run.register(Tool("network", "联网", "联网检索", {}, network, model_visible=False))
        request = {"tool_calls": [{"name": "read", "arguments": {}}]}

        def step(catalog, results):
            self.assertEqual([item["name"] for item in catalog], ["read"])
            return {"intent": "chat", "reply": results[0]["result"]["text"]} if results else request

        self.assertEqual(run.resolve(step)["reply"], "项目资料")
        with self.assertRaisesRegex(ToolError, "重复"):
            run.resolve(lambda *_: request)
        with self.assertRaisesRegex(ToolError, "无法调用"):
            run.call("network", {}, from_model=True)
        read.assert_called_once_with()
        network.assert_not_called()

    def test_web_query_uses_the_user_topic_and_respects_local_only(self):
        self.assertEqual(web_topic(RESEARCH_REQUEST), "多智能体协作")
        self.assertEqual(web_topic("请网上检索多智能体协作，再写一份口播稿。"), "多智能体协作")
        self.assertEqual(web_topic("先联网检索，改一下，不用联网，只用现有资料。"), "")
        self.assertEqual(web_topic("在项目资料里查一下路演安排。"), "")
        self.assertEqual(web_topic("怎么使用联网搜索？"), "")
        with self.assertRaises(ToolError):
            web_topic("请联网检索。")

    def test_search_accepts_sources_only_from_the_service_metadata(self):
        choices = [{"finish_reason": "stop", "message": {
            "content": [{"text": "参阅论文 [ref_4]。https://invented.example.com/paper"}]}}]
        rows = [{"index": 4, "url": SOURCE["url"], "title": SOURCE["title"]},
                {"index": 5, "url": "javascript:alert(1)"},
                {"index": 6, "url": "https://127.0.0.1/admin"},
                {"index": 7, "url": SOURCE["url"]}]
        with (patch.object(providers, "bailian_host", return_value="https://example.org"),
              patch.object(providers, "search_model", return_value="qwen3.8-max"),
              patch.object(providers, "bailian_call",
                           return_value={"choices": choices, "search_info": {"search_results": rows}}) as api):
            result = providers.search_web("多智能体协作")
            options = api.call_args.args[1]["parameters"]["search_options"]
            self.assertTrue(options["forced_search"])
            self.assertTrue(options["enable_source"])
            self.assertEqual(result["sources"], [{**SOURCE, "index": 4}])
            api.return_value["search_info"]["search_results"] = []
            with self.assertRaisesRegex(ValueError, "没有返回可核对的来源"):
                providers.search_web("多智能体协作")


class ToolTurnTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        patcher = patch.dict(os.environ, {"STUDIO_DISABLED_TOOLS": ""})
        patcher.start()
        self.addCleanup(patcher.stop)
        workspace = model.use_account_data(Path(temp.name))
        workspace.__enter__()
        self.addCleanup(workspace.__exit__, None, None, None)
        self.folder = production.add_folder("测试项目")["id"]
        self.video, _ = production.create_video(self.folder, "工具测试", "16:9", conversation=True)

    def send(self, text, *, version=0, request_id="research", **fields):
        return server.chat_turn({"id": self.video["id"], "version": version, "request_id": request_id,
                                 "text": text, **fields}, self.folder, None)["state"]

    def test_research_happens_before_writing_and_persists_sources_on_retry(self):
        calls = []

        def search(query):
            self.assertEqual(query, "多智能体协作")
            calls.append("search")
            return RESULT

        def writer(instruction, args, validate, **kwargs):
            calls.append("write")
            self.assertIn(RESULT["summary"], str(args["documents"]))
            self.assertNotIn("available_tools", args)
            return "fixture", validate({"text": "协调器把任务分给多个角色。[ref_1]\n" + SOURCE["url"]})

        with (patch.object(providers, "search_web", side_effect=search),
              patch.object(providers, "structured", side_effect=writer)):
            state = self.send(RESEARCH_REQUEST)
            duplicate = self.send(RESEARCH_REQUEST)
        self.assertEqual(duplicate["messages"], state["messages"])
        self.assertEqual(calls, ["search", "write"])
        reply = state["messages"][-1]
        self.assertEqual([row["name"] for row in reply["tool_calls"]],
                         ["web_search", "write_script", "estimate_duration"])
        self.assertEqual(reply["sources"], [SOURCE])
        self.assertEqual(reply["artifact"]["script_text"], "协调器把任务分给多个角色。")

        with patch.object(providers, "search_web") as network:
            state = self.send("查看来源", version=state["version"], request_id="source-list")
        network.assert_not_called()
        self.assertIn(SOURCE["url"], state["messages"][-1]["text"])

    def test_overlong_script_is_revised_once_using_the_requested_duration(self):
        with (patch.object(providers, "search_web", return_value=RESULT),
              patch.object(providers, "structured", return_value=("fixture", "协调器接收任务。")) as shorten,
              patch.object(production, "script_draft", return_value={"text": "原稿过长。" * 200, "provider": "fixture"})):
            reply = self.send(RESEARCH_REQUEST)["messages"][-1]
        shorten.assert_called_once()
        self.assertEqual(reply["artifact"]["script_text"], "协调器接收任务。")
        self.assertEqual(reply["tool_calls"][-1]["name"], "shorten_script")

    def test_search_failure_and_disabled_tool_stop_before_writing(self):
        with (patch.object(providers, "search_web", side_effect=ValueError("联网检索没有返回可核对的来源")) as network,
              patch.object(production, "script_draft") as writer):
            failed = self.send(RESEARCH_REQUEST)["messages"][-1]
            with patch.dict(os.environ, {"STUDIO_DISABLED_TOOLS": "web_search"}):
                disabled = self.send(RESEARCH_REQUEST, version=1, request_id="disabled")["messages"][-1]
        network.assert_called_once()
        writer.assert_not_called()
        for reply, status in ((failed, "failed"), (disabled, "disabled")):
            self.assertTrue(reply["error"])
            self.assertNotIn("artifact", reply)
            self.assertEqual(reply["tool_calls"][0]["status"], status)

    def test_reference_only_and_search_only_never_trigger_writing(self):
        with (patch.object(providers, "search_web", return_value=RESULT) as network,
              patch.object(production, "script_draft") as writer):
            reference = self.send("参考资料：\n" + RESEARCH_REQUEST)["messages"][-1]
            self.assertEqual(reference["artifact"]["kind"], "source-material")
            network.assert_not_called()
            found = self.send("请联网检索多智能体协作，先别写稿。", version=1, request_id="look")["messages"][-1]
        network.assert_called_once_with("多智能体协作")
        writer.assert_not_called()
        self.assertEqual(found["artifact"]["kind"], "source-material")
        self.assertEqual(found["sources"], [SOURCE])

    def test_project_lookup_reads_a_named_document_without_leaking_another_project(self):
        other = production.add_folder("别的项目")["id"]
        inside = model.register_asset("路演时间安排.txt", "演示在10点21分开始。".encode())
        outside = model.register_asset("隔壁项目安排.txt", "隔壁项目机密".encode())
        production.add_assets(self.folder, [inside["id"]])
        production.add_assets(other, [outside["id"]])

        def route(instruction, data, validate, **kwargs):
            self.assertNotIn(outside["id"], str(data))
            self.assertNotIn("隔壁项目机密", str(data))
            self.assertEqual(data["tool_results"][0]["result"]["text"], "演示在10点21分开始。")
            return "fixture", validate({"intent": "chat", "reply": "演示在10点21分开始。"})

        with (patch.object(providers, "capabilities", return_value={"bailian": True}),
              patch.object(providers, "structured", side_effect=route),
              patch.object(providers, "search_web") as network):
            reply = self.send("在项目资料里找路演时间安排，演示几点开始？")["messages"][-1]
        network.assert_not_called()
        self.assertEqual(reply["text"], "演示在10点21分开始。")
        self.assertEqual(reply["tool_calls"][0]["name"], "read_file")

        tools = StudioTools(Mock(), production.scoped_index(self.folder, model.asset_index()), self.video)
        tools.bind("搜索项目文档", [], [])
        with self.assertRaisesRegex(ToolError, "本轮授权"):
            tools.call("read_file", {"id": outside["id"]}, from_model=True)
