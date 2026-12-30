"""Minimal tool interface; importing this package does not contact Docker."""

from .contracts import ErrorCode, ToolCall, ToolError, ToolResult
from .registry import ToolRegistry

__all__ = ["ErrorCode", "ToolCall", "ToolError", "ToolResult", "ToolRegistry"]
