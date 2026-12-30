"""Application-owned model configuration; never supplied by model output."""

import os
from dataclasses import dataclass, field
from urllib.parse import urlsplit


@dataclass(frozen=True)
class ModelConfig:
    backend: str = "local"
    base_url: str = "http://127.0.0.1:11434/v1"
    model: str = "qwen3:8b"
    api_key: str = field(default="", repr=False)
    timeout_seconds: int = 120

    def __post_init__(self):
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
        return cls(backend=backend,
                   base_url=env.get("AGENT_MODEL_BASE_URL", "http://127.0.0.1:11434/v1"),
                   model=env.get("AGENT_MODEL_NAME", "qwen3:8b"),
                   api_key=env.get("AGENT_MODEL_API_KEY", "") if backend == "cloud" else "",
                   timeout_seconds=int(env.get("AGENT_MODEL_TIMEOUT", "120")))
