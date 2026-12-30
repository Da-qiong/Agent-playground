import io
import json
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError

from agent_playground.agent import run_agent
from agent_playground.agent.chat_model import (
    ChatModel, ModelResponseError, ModelTransportError, NoRedirect, post_json, wire_messages,
)
from agent_playground.agent.config import ModelConfig
from test_agent import FakeSession


def response(message, reason="stop"):
    return {"choices": [{"finish_reason": reason, "message": message}]}


def tool_response(arguments='{"command":"echo hello"}'):
    return response({"content": None, "tool_calls": [
        {"id": "call_one", "type": "function", "function": {
            "name": "run_command", "arguments": arguments}}]}, "tool_calls")


class ConfigTests(unittest.TestCase):
    def test_default_is_local_and_stale_cloud_key_is_not_forwarded(self):
        config = ModelConfig.from_env({"AGENT_MODEL_API_KEY": "secret"})
        self.assertEqual(config.backend, "local")
        self.assertEqual(config.api_key, "")

    def test_cloud_requires_explicit_configuration(self):
        for env in ({"AGENT_MODEL_BACKEND": "cloud"},
                    {"AGENT_MODEL_BACKEND": "other"}):
            with self.assertRaises(ValueError):
                ModelConfig.from_env(env)
        config = ModelConfig.from_env({"AGENT_MODEL_BACKEND": "cloud",
            "AGENT_MODEL_BASE_URL": "https://example.com/v1",
            "AGENT_MODEL_NAME": "test", "AGENT_MODEL_API_KEY": "secret"})
        self.assertNotIn("secret", repr(config))

    def test_bad_endpoints_and_timeouts_are_rejected(self):
        for url in ("http://example.com/v1", "http://localhost/v1", "file:///tmp/x",
                    "http://u:p@127.0.0.1/v1", "http://127.0.0.1/v1?key=x",
                    "http://127.0.0.1:99999/v1"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                ModelConfig(base_url=url)
        for timeout in (True, 0, 301, 1.5):
            with self.assertRaises(ValueError):
                ModelConfig(timeout_seconds=timeout)
        with self.assertRaises(ValueError):
            ModelConfig(backend="cloud", base_url="http://example.com/v1", api_key="secret")


class ChatModelTests(unittest.TestCase):
    def test_local_final_request_has_no_credentials(self):
        transport = Mock(return_value=response({"content": "完成"}))
        model = ChatModel(ModelConfig(), transport=transport)
        self.assertEqual(model.next_action([{"role": "user", "content": "你好"}], []),
                         {"type": "final", "text": "完成"})
        url, payload, headers, timeout = transport.call_args.args
        self.assertEqual(url, "http://127.0.0.1:11434/v1/chat/completions")
        self.assertEqual(headers, {})
        self.assertFalse(payload["parallel_tool_calls"])
        self.assertFalse(payload["stream"])
        self.assertEqual(timeout, 120)

    def test_cloud_sends_key_only_in_header(self):
        transport = Mock(return_value=response({"content": "done"}))
        model = ChatModel(ModelConfig(backend="cloud", base_url="https://example.com/v1/",
                                      api_key="secret"), transport=transport)
        model.next_action([], [])
        url, payload, headers, _ = transport.call_args.args
        self.assertEqual(url, "https://example.com/v1/chat/completions")
        self.assertEqual(headers, {"Authorization": "Bearer secret"})
        self.assertNotIn("secret", json.dumps(payload))

    def test_tool_round_trip_and_cleanup_through_real_loop(self):
        session = FakeSession()
        transport = Mock(side_effect=[tool_response(), response({"content": "done"})])
        report = run_agent("task", ChatModel(ModelConfig(), transport=transport),
                           session_factory=lambda: session)
        self.assertEqual(report["status"], "completed")
        self.assertEqual(session.commands, ["echo hello"])
        self.assertEqual(session.cleanup_count, 1)
        messages = transport.call_args_list[1].args[1]["messages"]
        self.assertEqual(messages[-2]["tool_calls"][0]["id"], "call_one")
        self.assertEqual(messages[-1]["tool_call_id"], "call_one")
        self.assertEqual(json.loads(messages[-1]["content"])["data"]["stdout"], "hello")
        self.assertEqual(transport.call_args.args[1]["tools"][0]["type"], "function")

    def test_malformed_response_never_executes(self):
        multiple = tool_response()
        multiple["choices"][0]["message"]["tool_calls"] *= 2
        invalid = [{}, response({"content": "partial"}, "length"),
                   response({"content": None}), response({"content": "x"}, "tool_calls"),
                   tool_response("not JSON"), tool_response("[]"), multiple,
                   tool_response('{"timeout_seconds":NaN}')]
        for reply in invalid:
            with self.subTest(reply=reply):
                session = FakeSession()
                transport = Mock(return_value=reply)
                report = run_agent("task", ChatModel(ModelConfig(), transport=transport),
                                   session_factory=lambda: session)
                self.assertEqual(report["status"], "model_error")
                self.assertEqual(session.commands, [])
                self.assertEqual(session.cleanup_count, 1)

    def test_tool_validation_still_applies(self):
        session = FakeSession()
        transport = Mock(return_value=tool_response('{"command":"echo hello","timeout_seconds":true}'))
        report = run_agent("task", ChatModel(ModelConfig(), transport=transport),
                           session_factory=lambda: session, max_steps=1)
        self.assertEqual(session.commands, [])
        self.assertEqual(report["events"][0]["tool_result"]["error"]["code"], "INVALID_ARGUMENTS")

    def test_transport_failure_does_not_retry_or_fallback(self):
        transport = Mock(side_effect=ModelTransportError("failure"))
        session = FakeSession()
        report = run_agent("task", ChatModel(ModelConfig(), transport=transport),
                           session_factory=lambda: session)
        self.assertEqual(report["status"], "model_error")
        transport.assert_called_once()
        self.assertEqual(session.commands, [])
        self.assertEqual(session.cleanup_count, 1)

    def test_import_context_is_data(self):
        result = wire_messages([{"role": "context", "content": {"imported_files": []}}])
        self.assertEqual(result[0]["role"], "user")
        self.assertEqual(json.loads(result[0]["content"]), {"imported_files": []})


class TransportTests(unittest.TestCase):
    def test_bounded_read_and_timeout(self):
        reply = Mock()
        reply.__enter__ = Mock(return_value=reply)
        reply.__exit__ = Mock(return_value=False)
        reply.read.return_value = b'{"choices": []}'
        opener = Mock()
        opener.open.return_value = reply
        with patch("agent_playground.agent.chat_model.build_opener", return_value=opener) as build:
            self.assertEqual(post_json("http://127.0.0.1/v1", {}, {}, 7), {"choices": []})
        self.assertEqual(opener.open.call_args.kwargs["timeout"], 7)
        reply.read.assert_called_once_with(1024 * 1024 + 1)
        self.assertEqual(build.call_args.args[0].proxies, {})
        self.assertIsInstance(build.call_args.args[1], NoRedirect)

    def test_error_body_and_url_are_not_exposed(self):
        for failure in (HTTPError("https://secret", 401, "secret", {}, io.BytesIO(b"secret")),
                        URLError("secret"), TimeoutError("secret")):
            with patch("agent_playground.agent.chat_model.build_opener") as build:
                build.return_value.open.side_effect = failure
                with self.assertRaises(ModelTransportError) as caught:
                    post_json("http://127.0.0.1/v1", {}, {}, 7)
                self.assertNotIn("secret", str(caught.exception))
                build.return_value.open.assert_called_once()

    def test_invalid_and_oversized_json_are_rejected(self):
        for raw in (b"not json", b"x" * (1024 * 1024 + 1)):
            with patch("agent_playground.agent.chat_model.build_opener") as build:
                build.return_value.open.return_value.__enter__.return_value.read.return_value = raw
                with self.assertRaises(ModelResponseError):
                    post_json("http://127.0.0.1/v1", {}, {}, 7)

    def test_redirects_are_refused(self):
        self.assertIsNone(NoRedirect().redirect_request(None, None, 302, "", {}, "https://other"))
