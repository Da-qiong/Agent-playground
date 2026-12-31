"""Application-owned model configuration; never supplied by model output."""

import os
from dataclasses import dataclass, field
from urllib.parse import urlsplit


ROLES = ("planner", "plan_reviewer", "context_resolver", "reranker", "evaluator",
         "news_selector", "executor", "answer")


@dataclass(frozen=True)
class ModelConfig:
    backend: str = "local"
    base_url: str = "http://127.0.0.1:11434/v1"
    model: str = "qwen3:8b"
    api_key: str = field(default="", repr=False)
    timeout_seconds: int = 120

    protocol: str = "openai"
    role_models: tuple[tuple[str, str], ...] = ()

    def model_for(self, role):
        if role not in ROLES:
            raise ValueError("Unknown model role")
        return dict(self.role_models).get(role, self.model)

    def __post_init__(self):
        if self.protocol not in ("ollama", "openai") or (self.backend == "cloud" and self.protocol != "openai"):
            raise ValueError("Cloud requires the openai protocol")
        for role, name in self.role_models:
            if role not in ROLES or not name or len(name) > 200 or any(c.isspace() for c in name):
                raise ValueError("Invalid role model")
        if self.backend not in {"local", "cloud"}:
            raise ValueError("backend must be local or cloud")
        url = urlsplit(self.base_url)
        if (url.username or url.password or url.query or url.fragment or not url.hostname
                or any(c.isspace() for c in self.base_url)):
            raise ValueError("Invalid model base URL")
        # Force port validation before a container is created.
        _ = url.port
        if self.backend == "local":
            if url.scheme != "http" or url.hostname not in {"127.0.0.1", "::1"}:
                raise ValueError("Local backend requires HTTP on a literal loopback address")
            if self.api_key:
                raise ValueError("Local backend does not accept cloud credentials")
        elif url.scheme != "https" or not self.api_key.strip():
            raise ValueError("Cloud backend requires HTTPS and an API key")
        if not self.model.strip() or len(self.model) > 200 or any(c.isspace() for c in self.model):
            raise ValueError("Invalid model name")
        if any(ord(c) < 32 or ord(c) > 126 for c in self.api_key):
            raise ValueError("Invalid API key characters")
        if type(self.timeout_seconds) is not int or not 1 <= self.timeout_seconds <= 300:
            raise ValueError("Model timeout must be an integer from 1 to 300 seconds")

    @classmethod
    def from_env(cls, env=None):
        env = os.environ if env is None else env
        backend = env.get("AGENT_MODEL_BACKEND", "local")
        if backend == "cloud" and not all(env.get(k) for k in
                ("AGENT_MODEL_BASE_URL", "AGENT_MODEL_NAME", "AGENT_MODEL_API_KEY")):
            raise ValueError("Cloud mode requires explicit URL, model and API key")
        protocol = env.get("AGENT_MODEL_PROTOCOL", "ollama" if backend == "local" else "openai")
        default_url = "http://127.0.0.1:11434" + ("/v1" if protocol == "openai" else "")
        return cls(backend=backend, protocol=protocol,
                   base_url=env.get("AGENT_MODEL_BASE_URL", default_url),
                   model=env.get("AGENT_MODEL_NAME", "qwen3:8b"),
                   role_models=tuple((r, env["AGENT_MODEL_" + r.upper()]) for r in ROLES
                                     if "AGENT_MODEL_" + r.upper() in env),
                   api_key=env.get("AGENT_MODEL_API_KEY", "") if backend == "cloud" else "",
                   timeout_seconds=int(env.get("AGENT_MODEL_TIMEOUT", "120")))


def add_model_args(parser):
    parser.add_argument("--backend", choices=["local", "cloud"])
    parser.add_argument("--protocol", choices=["ollama", "openai"])
    parser.add_argument("--model")
    parser.add_argument("--base-url", help="API base without /chat/completions or /api/chat")
    parser.add_argument("--role-model", action="append", default=[], metavar="ROLE=MODEL")


def model_args(parser, args):
    env = dict(os.environ)
    if args.backend == "local" and env.get("AGENT_MODEL_BACKEND") == "cloud":
        # Do not inherit a cloud endpoint or cloud model IDs on an explicit switch back.
        for suffix in ("PROTOCOL", "NAME", "BASE_URL", *(r.upper() for r in ROLES)):
            env.pop("AGENT_MODEL_" + suffix, None)
    for key, value in (("BACKEND", args.backend), ("PROTOCOL", args.protocol),
                       ("NAME", args.model), ("BASE_URL", args.base_url)):
        if value is not None:
            env["AGENT_MODEL_" + key] = value
    for item in args.role_model:
        role, _, name = item.partition("=")
        if role not in ROLES or not name:
            parser.error("Expected ROLE=MODEL for " + ", ".join(ROLES))
        env["AGENT_MODEL_" + role.upper()] = name
    try:
        return ModelConfig.from_env(env)
    except ValueError as exc:
        parser.error(str(exc))
