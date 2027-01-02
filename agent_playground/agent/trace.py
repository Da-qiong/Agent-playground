"""Turn-scoped observations. Never feed trace data back to models or tools."""
import json
import re
from contextlib import contextmanager
from contextvars import ContextVar


_active = ContextVar("agent_trace", default=None)
_sensitive = re.compile(
    r"(?i)authorization|bearer\s+|sk-[\w-]{8,}|(?:api[_-]?key|password|token|secret|密钥|密码)[\"']?\s*[:=]"
)


@contextmanager
def observe(events, echo=False):
    token = _active.set((events, echo))
    try:
        yield
    finally:
        _active.reset(token)


def _snapshot(value, depth=0):
    if depth > 8:
        return "…"
    if isinstance(value, str):
        if _sensitive.search(value):
            return "[已隐藏]"
        text = "".join(c for c in value[:400] if c.isprintable() or c in "\n\t")
        return text + ("…[截断]" if len(value) > 400 else "")
    if isinstance(value, dict):
        return {k: ("[已隐藏]" if _sensitive.search(k + "=") else _snapshot(v, depth + 1))
                for k, v in list(value.items())[:32] if k not in ("thinking", "reasoning_content")}
    if isinstance(value, (tuple, list)):
        return [_snapshot(v, depth + 1) for v in value[:32]]
    return value if value is None or isinstance(value, (bool, int, float)) else type(value).__name__


def record(path, event, **details):
    active = _active.get()
    if active is None:
        return
    events, echo = active
    try:
        row = _snapshot(dict(seq=len(events) + 1, path=path, event=event, **details))
        events.append(row)
        if echo:
            print(format_event(row), flush=True)
    except Exception:
        # A malformed preview or an unavailable console must not change dispatch.
        return


def format_event(row):
    data = {k: v for k, v in row.items() if k not in ("seq", "path", "event")}
    detail = json.dumps(data, ensure_ascii=False) if data else ""
    return f"[LOG] {row['seq']:02} {row['path']} | {row['event']} {detail}".rstrip()


def legacy(*args, **kwargs):
    """Keep existing stdout transcripts for replay scripts, including the Agent> delimiter."""
    active = _active.get()
    if active is None or not active[1]:
        print(*args, **kwargs)


def progress(*args, **kwargs):
    record("ability", "进度", detail=" ".join(map(str, args)).strip())
    legacy(*args, **kwargs)
