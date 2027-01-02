"""One transport boundary for dialogue, tool selection and structured decisions."""
import json
from contextlib import contextmanager
from contextvars import ContextVar
from time import monotonic
from uuid import uuid4

from .chat_model import ModelResponseError, post_json
from .config import ModelConfig
from .trace import record

_active = ContextVar("llm_gateway", default=None)


def structured(role, *, messages, schema, limit, transport=None):
    gateway = _active.get() or Gateway(ModelConfig.from_env())
    return gateway.request(role, messages, schema=schema, limit=limit, transport=transport)


def native_messages(messages):
    names = {}
    for message in messages:
        row = dict(message)
        if row.get("tool_calls"):
            call = row["tool_calls"][0]
            fn = call["function"]
            names[call["id"]] = fn["name"]
            row["content"] = ""
            row["tool_calls"] = [{"function": {"name": fn["name"],
                                              "arguments": json.loads(fn["arguments"])}}]
        if row["role"] == "tool":
            row["tool_name"] = names[row.pop("tool_call_id")]
        yield row


def normalize(data, native, structured_request):
    if native:
        reason = data.get("done_reason", "stop")
        if data.get("done") is not True or reason not in ("stop", "tool_calls"):
            raise ValueError
        message = data["message"]
    else:
        choices = data["choices"]
        if not isinstance(choices, list) or len(choices) != 1:
            raise ValueError
        message = choices[0]["message"]
        reason = choices[0]["finish_reason"]
        if reason not in ("stop", "tool_calls") or message.get("refusal"):
            raise ValueError
    if not isinstance(message, dict):
        raise ValueError
    calls = message.get("tool_calls")
    if structured_request:
        if calls or reason != "stop" or not isinstance(json.loads(message["content"]), dict):
            raise ValueError
        return {"done": True, "message": message}
    if native and calls:
        if not isinstance(calls, list) or len(calls) != 1:
            raise ValueError
        fn = calls[0]["function"]
        if not isinstance(fn["arguments"], dict):
            raise ValueError
        message = {"tool_calls": [{"id": "call_" + uuid4().hex, "type": "function",
                                  "function": {"name": fn["name"],
                                               "arguments": json.dumps(fn["arguments"])}}]}
        reason = "tool_calls"
    return {"choices": [{"message": message, "finish_reason": reason}]}


class Gateway:
    def __init__(self, config, transport=post_json):
        self.config = config
        self.transport = transport
        self.stats = {}

    @contextmanager
    def activate(self):
        token = _active.set(self)
        try:
            yield self
        finally:
            _active.reset(token)

    def request(self, role, messages, *, tools=None, schema=None, limit=None, transport=None):
        cfg = self.config
        native = cfg.protocol == "ollama"
        base = cfg.base_url.rstrip("/")
        if native:
            base = base.removesuffix("/v1")
        url = base + ("/api/chat" if native else "/chat/completions")
        headers = {"Authorization": "Bearer " + cfg.api_key} if cfg.backend == "cloud" else {}
        payload = {"model": cfg.model_for(role), "stream": False,
                   "messages": list(native_messages(messages)) if native else messages}
        if native:
            payload["think"] = False
        if schema is not None:
            if native:
                payload.update(format=schema, options={"temperature": 0, "num_predict": limit})
            else:
                payload["response_format"] = {"type": "json_schema", "json_schema": {
                    "name": role, "strict": True, "schema": schema}}
                # OpenAI-compatible reasoning models may count reasoning tokens too.
                payload["max_completion_tokens"] = max(1024, limit)
        elif tools or (not native and cfg.backend == "local"):
            payload["tools"] = [{"type": "function", "function": spec} for spec in tools or []]
            if not native:
                payload["parallel_tool_calls"] = False
        stat = self.stats.setdefault(role, dict(model=payload["model"], calls=0, errors=0,
                                                elapsed_ms=0, input_tokens=0, output_tokens=0,
                                                usage_missing=0))
        stat["calls"] += 1
        path = "model." + role
        record(path, "请求", model=payload["model"],
               tools=[t.get("name") for t in tools or [] if isinstance(t, dict)])
        start = monotonic()
        try:
            data = (transport or self.transport)(url, payload, headers, cfg.timeout_seconds)
            try:
                result = normalize(data, native, schema is not None)
            except (KeyError, IndexError, TypeError, ValueError, AttributeError):
                raise ModelResponseError("Incomplete or invalid model response") from None
            usage = data if native else data.get("usage") or {}
            keys = ("prompt_eval_count", "eval_count") if native else ("prompt_tokens", "completion_tokens")
            info = {"ms": round((monotonic() - start) * 1000)}
            if isinstance(usage, dict) and all(type(usage.get(k)) is int for k in keys):
                stat["input_tokens"] += usage[keys[0]]
                stat["output_tokens"] += usage[keys[1]]
                info.update(input_tokens=usage[keys[0]], output_tokens=usage[keys[1]])
            else:
                stat["usage_missing"] += 1
            if schema is not None:
                info["decision"] = json.loads(result["message"]["content"])
            record(path, "返回", **info)
            return result
        except Exception as exc:
            stat["errors"] += 1
            record(path, "请求失败", error=type(exc).__name__,
                   ms=round((monotonic() - start) * 1000))
            raise
        finally:
            stat["elapsed_ms"] += round((monotonic() - start) * 1000)
