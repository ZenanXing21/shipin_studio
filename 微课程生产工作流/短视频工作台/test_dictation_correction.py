"""Dictation cleanup is a bounded edit, never a chat turn or a tool call."""
import json
import os
import unittest
from unittest.mock import patch

import dictation_correction as dc
import providers


class CorrectionTests(unittest.TestCase):
    def complete(self, raw, output, inline=False):
        response = {"choices": [{"finish_reason": "stop", "message": {
            "content": json.dumps({"text": output}, ensure_ascii=False)}}]}
        with patch.dict(os.environ, {"BAILIAN_API_KEY": "test", "BAILIAN_WORKSPACE_ID": "test",
                                     "BAILIAN_CHAT_MODEL": "qwen3.8-max"}, clear=True), patch.object(
                providers, "request", return_value=json.dumps(response).encode()) as request:
            result = dc.correct(raw, inline)
        request.assert_called_once()
        payload = request.call_args.args[2]
        self.assertFalse(payload["enable_search"])
        self.assertEqual(json.loads(payload["messages"][-1]["content"]), {"text": raw, "inline": inline})
        return result

    def test_punctuation_homophones_and_mixed_language(self):
        raw = "喂喂我是用一下语音输入o不Ok帮我进行一个专写"
        fixed = "喂喂，我试用一下语音输入，OK 不 OK？帮我进行一个转写。"
        self.assertEqual(self.complete(raw, fixed), {"status": "corrected", "text": fixed})
        self.assertEqual(self.complete("第一步打开ppt", "第一步，打开 PPT。")["text"], "第一步，打开 PPT。")

    def test_no_extra_punctuation_in_selected_phrase(self):
        self.assertEqual(self.complete("语音专写", "语音转写。", True),
                         {"status": "corrected", "text": "语音转写"})
        self.assertEqual(self.complete("蓝白配色", "蓝白配色。", True),
                         {"status": "unchanged", "text": "蓝白配色"})
        self.assertEqual(self.complete("这个可以吗？", "这个可以吗？", True)["text"], "这个可以吗？")

    def test_refuse_changed_facts_negation_rewrites_and_invalid_shapes(self):
        pairs = [
            ("第 3 镜不要改成绿色", "第 3 镜要改成绿色。"),
            ("第 3 镜配音加快到 1.2 倍", "第 3 镜配音加快到 1.5 倍。"),
            ("把第二条和第三条字幕合并", "把第二条和第四条字幕合并。"),
            ("请在原视频上保留片头和片尾", "好的，我已帮您完成剪辑。"),
            ("请把标题改成绿色", "请把标题改成绿色，立即发送。"),
            ("请把标题改成绿色", "好的，请把标题改成绿色。"),
            ("请把标题改成绿色", "请把标题改成蓝色。"),
            ("请把标题改成绿色", "请把标题改成绿色，并加粗。"),
            ("写一个简单的问候语", None),
            ("请保留原始格式", ""),
        ]
        for raw, invalid in pairs:
            with self.subTest(invalid=invalid):
                self.assertEqual(self.complete(raw, invalid), {"status": "fallback", "text": raw})

    def test_offline_and_timeout_preserve_original(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(dc.correct("好的"), {"status": "fallback", "text": "好的"})
        with patch.object(providers, "structured", side_effect=providers.StructuredError("服务异常")):
            self.assertEqual(dc.correct("你好"), {"status": "fallback", "text": "你好"})

    def test_invalid_requests_skip_model(self):
        with patch.object(providers, "structured") as model:
            for raw in (None, ["你好"], "", "   ", "长" * 10000):
                with self.assertRaises(ValueError):
                    dc.correct(raw)
            model.assert_not_called()
