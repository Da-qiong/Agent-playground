"""One task owns one sandbox. Calls are sequential, not thread-safe."""

from copy import deepcopy
import base64
import subprocess
import uuid
from dataclasses import asdict
from enum import Enum

from ..sandbox import Sandbox, SandboxError
from ..tools.command import validate_arguments
from .imports import FileImportError, read_selected_text


class SessionState(str, Enum):
    NEW = "new"
    ACTIVE = "active"
    CLOSED = "closed"
    ABORTED = "aborted"


class SessionStateError(SandboxError):
    pass


class SessionCleanupError(SandboxError):
    pass


class TaskSession:
    def _make_sandbox(self):
        return Sandbox()

    def _read_import(self, source):
        return read_selected_text(source)

    def __init__(self):
        self._state = SessionState.NEW
        self._sandbox = None
        self._close_report = None
        self._commands_started = False
        self._imports = []

    @property
    def state(self):
        return self._state

    @property
    def close_report(self):
        """None until closing; return a copy so callers cannot rewrite history."""
        return deepcopy(self._close_report)

    @property
    def imported_files(self):
        return deepcopy(self._imports)

    def import_file(self, source):
        """Host-controlled setup only. The model never supplies a source path."""
        if self._state != SessionState.ACTIVE or self._commands_started:
            raise SessionStateError("Files may only be imported before the first task command")
        if len(self._imports) >= 4:
            raise FileImportError("每个任务最多导入 4 个文件")
        snapshot = self._read_import(source)
        file_id = "file_" + uuid.uuid4().hex
        relative = file_id + snapshot.suffix
        target = "/workspace/" + relative  # Generated ASCII path, never a user filename.
        box = self._sandbox

        def transfer(command):
            result = box.execute(command, timeout=10)
            if result.timed_out or result.exit_code != 0 or result.stdout_truncated or result.stderr_truncated:
                raise SandboxError("File transfer failed or timed out")
            return result.stdout

        try:
            if not box.inspect()["State"]["Running"]:
                raise SandboxError("Session container is no longer running")
            transfer(f"set -C; umask 077; : > {target}")
            # Each command stays below the existing command/Windows argument limits.
            # Base64 contains no shell syntax; no plaintext file content is executed.
            if snapshot.suffix == ".pdf" and len(snapshot.content) > 32768:
                # Pass bytes over stdin, never through host paths or command arguments.
                subprocess.run([box.docker, "exec", "-i", box.name, "/bin/sh", "-c",
                                f"cat > {target}"], input=snapshot.content, timeout=20,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
            else:
                self._transfer_chunks(snapshot.content, target, transfer)
            digest = transfer(f"sha256sum {target}").split()
            if not digest or digest[0] != snapshot.sha256:
                raise SandboxError("Imported content checksum did not match")
            transfer(f"chmod 400 {target}")
        except BaseException:
            self._finish(aborted=True)
            raise
        return self._record_import(snapshot, file_id, relative)

    @staticmethod
    def _transfer_chunks(content, target, transfer):
        for offset in range(0, len(content), 3072):
            encoded = base64.b64encode(content[offset:offset + 3072]).decode("ascii")
            transfer(f"set -o pipefail; printf %s '{encoded}' | base64 -d >> {target}")

    def _record_import(self, snapshot, file_id, relative):
        metadata = {"file_id": file_id, "path": relative, "display_name": snapshot.name,
                    "size_bytes": len(snapshot.content), "sha256": snapshot.sha256,
                    "encoding": None if snapshot.suffix == ".pdf" else "utf-8",
                    "media_type": "application/pdf" if snapshot.suffix == ".pdf" else "text/plain"}
        self._imports.append(metadata)
        return deepcopy(metadata)

    def __enter__(self):
        if self._state != SessionState.NEW:
            raise SessionStateError(f"Cannot enter session in state {self._state.value}")
        try:
            self._sandbox = self._make_sandbox()
            self._sandbox.preflight()
            # Fixed keepalive, never supplied by the caller. No background restart.
            self._sandbox.create("sleep 3600")
            self._sandbox.start()
            if not self._sandbox.inspect()["State"]["Running"]:
                raise SandboxError("Session container did not start")
            self._state = SessionState.ACTIVE
            return self
        except BaseException:
            self._finish(aborted=True)
            raise

    def __exit__(self, exc_type, exc, traceback):
        self._finish(aborted=exc_type is not None or self._state == SessionState.ABORTED)
        return False  # Do not swallow the task's exception.

    def _finish(self, aborted=False):
        if self._close_report is not None:
            if self._close_report["cleanup_status"] == "failed":
                raise SessionCleanupError(self._close_report["cleanup_error"])
            return
        self._state = SessionState.ABORTED if aborted else SessionState.CLOSED
        report = {"lifecycle": "session", "session_state": self._state.value,
                  "cleanup_status": "pending"}
        if self._sandbox is not None:
            report.update(task_id=self._sandbox.task_id, container=self._sandbox.name)
        try:
            if self._sandbox is not None:
                self._sandbox.cleanup()
                if not self._sandbox.cleaned:
                    raise SandboxError("Sandbox did not confirm cleanup")
            report["cleanup_status"] = "succeeded"
        except Exception as exc:
            self._state = SessionState.ABORTED
            report.update(session_state="aborted", cleanup_status="failed", cleanup_error=str(exc))
            self._close_report = report
            raise SessionCleanupError(f"Session cleanup failed: {exc}") from exc
        self._close_report = report

    def close(self):
        """Idempotent; failed cleanup is reported again, never silently retried."""
        self._finish(aborted=self._state == SessionState.ABORTED)
        return self.close_report

    def run_command(self, command: str, timeout: float = 10) -> dict:
        if self._state != SessionState.ACTIVE:
            raise SessionStateError(f"Cannot execute in state {self._state.value}")
        command, timeout = validate_arguments({"command": command, "timeout_seconds": timeout})
        self._commands_started = True
        box = self._sandbox
        report = {"task_id": box.task_id, "container": box.name, "lifecycle": "session",
                  "session_state": "active", "cleanup_status": "pending", "status": "error"}
        try:
            if not box.inspect()["State"]["Running"]:
                raise SandboxError("Session container is no longer running")
            result = box.execute(command, timeout)
            report["result"] = asdict(result)
            if result.timed_out:
                report["status"] = "timeout"
                self._finish(aborted=True)  # Removes the container and all task children.
            else:
                if not box.inspect()["State"]["Running"]:
                    raise SandboxError("Session container stopped during execution")
                report["status"] = "ok" if result.exit_code == 0 else "command_failed"
        except Exception as exc:
            report["status"] = "error"
            report["error"] = str(exc)
            if self._close_report is None:
                try:
                    self._finish(aborted=True)
                except SessionCleanupError:
                    pass  # Copied into the returned report below, never hidden.
        except BaseException:
            self._finish(aborted=True)
            raise
        if self._close_report is not None:
            report.update(self.close_report)
        return report
