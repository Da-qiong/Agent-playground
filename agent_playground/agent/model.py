"""No vendor SDK or network calls. ScriptedModel is a test double, not an LLM."""

from copy import deepcopy
from typing import Protocol


class Model(Protocol):
    def next_action(self, messages: list[dict], tools: list[dict]) -> dict:
        """Return tool_call or final. A future adapter must enforce its own timeout."""
        ...


class ScriptedModel:
    def __init__(self, actions):
        self._actions = iter(deepcopy(actions))

    def next_action(self, messages, tools):
        try:
            return next(self._actions)
        except StopIteration as exc:
            raise RuntimeError("Script ended without a final action") from exc
