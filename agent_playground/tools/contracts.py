"""Shared request/result types. Runtime validation belongs to the boundary."""

from dataclasses import asdict, dataclass
from enum import Enum
from typing import Any


class ErrorCode(str, Enum):
    UNKNOWN_TOOL = "UNKNOWN_TOOL"
    INVALID_ARGUMENTS = "INVALID_ARGUMENTS"
    COMMAND_FAILED = "COMMAND_FAILED"
    EXECUTION_TIMEOUT = "EXECUTION_TIMEOUT"
    EXECUTOR_ERROR = "EXECUTOR_ERROR"
    CLEANUP_FAILED = "CLEANUP_FAILED"
    PATH_NOT_ALLOWED = "PATH_NOT_ALLOWED"
    FILE_NOT_FOUND = "FILE_NOT_FOUND"
    UNSUPPORTED_FILE_TYPE = "UNSUPPORTED_FILE_TYPE"
    FILE_TOO_LARGE = "FILE_TOO_LARGE"
    FILE_ACCESS_ERROR = "FILE_ACCESS_ERROR"
    OUTPUT_LIMIT_EXCEEDED = "OUTPUT_LIMIT_EXCEEDED"
    NOT_TEXT = "NOT_TEXT"
    INVALID_DOCUMENT = "INVALID_DOCUMENT"
    ENCRYPTED_DOCUMENT = "ENCRYPTED_DOCUMENT"
    DOCUMENT_LIMIT_EXCEEDED = "DOCUMENT_LIMIT_EXCEEDED"
    DOCUMENT_CHANGED = "DOCUMENT_CHANGED"
    NO_EXTRACTABLE_TEXT = "NO_EXTRACTABLE_TEXT"


@dataclass(frozen=True)
class ToolCall:
    call_id: str
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class ToolError:
    code: ErrorCode
    message: str


@dataclass(frozen=True)
class ToolResult:
    # Malformed envelopes may not supply usable correlation fields.
    call_id: str | None
    name: str | None
    ok: bool
    data: dict[str, Any] | None
    error: ToolError | None

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        if self.error is not None:
            result["error"]["code"] = self.error.code.value
        return result
