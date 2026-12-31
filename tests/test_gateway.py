import argparse
import json
import unittest
from unittest.mock import Mock, patch

from agent_playground.agent.chat_model import ChatModel, ModelResponseError, ModelTransportError
from agent_playground.agent.config import ModelConfig, add_model_args, model_args
from agent_playground.agent.gateway import Gateway, structured
from agent_playground.agent.skills import registry
from agent_playground.tools.specs import SPECS
from scripts.chat import Conversation


def completion(content):
    return {"choices": [{"finish_reason": "stop", "message": {"content": content}}],
            "usage": {"prompt_tokens": 7, "completion_tokens": 4}}


class GatewayTests(unittest.TestCase):
    def setUp(self):
        self.cloud = ModelConfig.from_env({
            "AGENT_MODEL_BACKEND": "cloud", "AGENT_MODEL_BASE_URL": "https://example.org/v1",
            "AGENT_MODEL_API_KEY": "dummy-secret", "AGENT_MODEL_NAME": "standard",
            "AGENT_MODEL_PLANNER": "small"})

    def test_native_tool_roundtrip(self):
        fn = {"name": "run_command", "arguments": {"command": "echo ok"}}
        transport = Mock(side_effect=[
            {"done": True, "message": {"tool_calls": [{"function": fn}]}},
            {"done": True, "message": {"content": "ok"}, "prompt_eval_count": 5, "eval_count": 2}])
        model = ChatModel(ModelConfig.from_env({}), transport=transport)
        tools = [SPECS["run_command"]]
        call = model.next_action([], tools)
        self.assertEqual(call["arguments"], fn["arguments"])
        out = model.next_action([{"role": "assistant", "content": call},
                                 {"role": "tool", "content": {"call_id": call["call_id"], "ok": True}}], tools)
        self.assertEqual(out["text"], "ok")
        url, payload, headers, _ = transport.call_args.args
        self.assertEqual(url, "http://127.0.0.1:11434/api/chat")
        self.assertEqual(headers, {})
        self.assertEqual(payload["messages"][1]["tool_name"], fn["name"])
        self.assertEqual(payload["messages"][0]["tool_calls"][0]["function"], fn)
        self.assertEqual(model.gateway.stats["executor"]["input_tokens"], 5)

    def test_cloud_conversation_and_metrics(self):
        plan = {"status":"ready", "steps":[{"name":"chat","argument":""}], "reason":""}
        chat = Conversation(self.cloud)
        send = Mock(side_effect=[completion(json.dumps(plan)), completion("done")])
        chat.model.gateway.transport = send
        chat.route("hello", None)
        self.assertEqual(chat.context.turns[-1]["答"], "done")
        self.assertEqual(send.call_count, 2)
        for req in send.call_args_list:
            url, body, headers, _ = req.args
            self.assertEqual(url, "https://example.org/v1/chat/completions")
            self.assertEqual(headers, {"Authorization":"Bearer dummy-secret"})
            self.assertNotIn("dummy-secret", json.dumps(body))
            self.assertNotIn("think", body)
        plan_body = send.call_args_list[0].args[1]
        self.assertEqual(plan_body["model"], "small")
        self.assertTrue(plan_body["response_format"]["json_schema"]["strict"])
        self.assertEqual(send.call_args.args[1]["model"], "standard")
        self.assertEqual(chat.model.gateway.stats["answer"]["output_tokens"], 4)

    def test_no_fallback_or_key_leak(self):
        send = Mock(side_effect=ModelTransportError("failed"))
        gateway = Gateway(self.cloud, send)
        with self.assertRaises(ModelTransportError), gateway.activate():
            registry.plan("hello", "none")
        send.assert_called_once()
        self.assertEqual(gateway.stats["planner"]["errors"], 1)
        self.assertNotIn("dummy-secret", repr(gateway.stats))

    def test_reject_partial_and_invalid_decisions(self):
        for response in [{"done":False}, {"done":True,"done_reason":"length","message":{"content":"{}"}},
                         {"done":True,"message":{"content":"[]"}}]:
            gateway = Gateway(ModelConfig.from_env({}), Mock(return_value=response))
            with gateway.activate(), self.assertRaises(ModelResponseError):
                structured("evaluator", messages=[], schema={}, limit=20)

    def test_switch_params(self):
        parser = argparse.ArgumentParser()
        add_model_args(parser)
        with patch.dict("os.environ", {"AGENT_MODEL_API_KEY":"hidden"}, clear=True):
            args = parser.parse_args("--backend cloud --model default --base-url https://example.org/v1 --role-model answer=large".split())
            cfg = model_args(parser, args)
            self.assertEqual(cfg.protocol, "openai")
            self.assertEqual(cfg.model_for("answer"), "large")
            self.assertEqual(cfg.model_for("executor"), "default")
            local = model_args(parser, parser.parse_args(["--protocol","openai"]))
            self.assertEqual(local.api_key, "")
            self.assertTrue(local.base_url.endswith("/v1"))

    def test_native_cannot_use_cloud(self):
        with self.assertRaises(ValueError):
            ModelConfig(backend="cloud", protocol="ollama", base_url="https://example.org", api_key="key")
