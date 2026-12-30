"""Non-streaming Chat Completions adapter for Ollama and compatible cloud APIs."""

import json
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .config import ModelConfig
from .loop import validate_action

MAX_RESPONSE_BYTES = 1024 * 1024


class ModelTransportError(RuntimeError):
    pass


class ModelResponseError(ValueError):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def post_json(url, payload, headers, timeout):
    """No redirects, inherited proxies, retries, or response-body error logging."""
    request = Request(url, data=json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8"),
                      headers={"Content-Type": "application/json", **headers}, method="POST")
    try:
        with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=timeout) as response:
            raw = response.read(MAX_RESPONSE_BYTES + 1)
        if len(raw) > MAX_RESPONSE_BYTES:
            raise ModelResponseError("Model response exceeds 1 MiB")
        return json.loads(raw)
    except HTTPError as exc:
        status = exc.code
        exc.close()
        raise ModelTransportError(f"Model HTTP status {status}") from None
    except (URLError, OSError):
        raise ModelTransportError("Model connection failed or timed out") from None
    except (UnicodeError, ValueError) as exc:
        raise ModelResponseError("Invalid or oversized model JSON response") from None


def wire_messages(messages):
    converted = []
    for message in messages:
        role, content = message["role"], message["content"]
        if role == "context":
            converted.append({"role": "user", "content": json.dumps(content, ensure_ascii=False)})
        elif role == "assistant":
            if content["type"] == "tool_call":
                converted.append({"role": "assistant", "content": None, "tool_calls": [{
                    "id": content["call_id"], "type": "function", "function": {
                        "name": content["name"],
                        "arguments": json.dumps(content["arguments"], ensure_ascii=False)}}]})
            else:
                converted.append({"role": "assistant", "content": content["text"]})
        elif role == "tool":
            converted.append({"role": "tool", "tool_call_id": content["call_id"],
                              "content": json.dumps(content, ensure_ascii=False)})
        elif role in {"system", "user"}:
            converted.append({"role": role, "content": content})
        else:
            raise ValueError("Unsupported internal message role")
    return converted


class ChatModel:
    def __init__(self, config: ModelConfig, *, transport=post_json):
        self.config = config
        self._transport = transport

    def next_action(self, messages, tools):
        payload = {"model": self.config.model, "messages": wire_messages(messages),
                   "stream": False, "tools": [{"type": "function", "function": spec} for spec in tools],
                   "parallel_tool_calls": False}
        headers = {}
        if self.config.backend == "cloud":
            headers["Authorization"] = "Bearer " + self.config.api_key
        response = self._transport(self.config.base_url.rstrip("/") + "/chat/completions",
                                   payload, headers, self.config.timeout_seconds)
        try:
            choices = response["choices"]
            if not isinstance(choices, list) or len(choices) != 1:
                raise ValueError("Expected one choice")
            choice = choices[0]
            if choice["finish_reason"] not in {"stop", "tool_calls"}:
                raise ValueError("Incomplete or refused response")
            message = choice["message"]
            calls = message.get("tool_calls")
            if calls:
                if not isinstance(calls, list) or len(calls) != 1 or calls[0]["type"] != "function":
                    raise ValueError("Expected one function call")
                call = calls[0]
                action = {"type": "tool_call", "call_id": call["id"],
                          "name": call["function"]["name"],
                          "arguments": json.loads(call["function"]["arguments"])}
            else:
                if choice["finish_reason"] != "stop":
                    raise ValueError("Missing tool call")
                action = {"type": "final", "text": message["content"]}
            return validate_action(action)
        except (KeyError, TypeError, ValueError, UnicodeError):
            raise ModelResponseError("Invalid model action; nothing executed") from None
