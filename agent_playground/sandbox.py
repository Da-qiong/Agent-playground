"""Fixed Docker policy. Never execute task text in a host shell."""

from __future__ import annotations

import json
import shutil
import subprocess
import threading
import time
import uuid
from dataclasses import asdict, dataclass

IMAGE = "sha256:498a000f370d8c37927118ed80afe8adc38d1edcbfc071627d17b25c88efcab0"
LABEL = "io.agent-playground.task"
OUTPUT_LIMIT = 65536  # Per stream; excess is drained but never retained.


class SandboxError(RuntimeError):
    pass


@dataclass
class CommandResult:
    exit_code: int | None
    stdout: str
    stderr: str
    timed_out: bool
    stdout_truncated: bool
    stderr_truncated: bool
    duration_seconds: float


def invoke(argv: list[str], timeout: float = 30) -> CommandResult:
    """Bound both captured streams; argv is always passed with shell=False."""
    start = time.monotonic()
    try:
        proc = subprocess.Popen(
            argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, shell=False,
        )
    except OSError as exc:
        raise SandboxError(f"Cannot launch Docker CLI: {exc}") from exc
    buffers = [bytearray(), bytearray()]
    truncated = [False, False]

    def drain(stream, index):
        try:
            while chunk := stream.read(8192):
                remaining = OUTPUT_LIMIT - len(buffers[index])
                buffers[index].extend(chunk[:remaining])
                if len(chunk) > remaining:
                    truncated[index] = True
        finally:
            stream.close()

    readers = [
        threading.Thread(target=drain, args=(stream, i), daemon=True)
        for i, stream in enumerate((proc.stdout, proc.stderr))
    ]
    for reader in readers:
        reader.start()
    timed_out = False
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        proc.kill()  # Caller must additionally remove the task container.
        proc.wait(timeout=5)
    except BaseException:
        proc.kill()
        proc.wait(timeout=5)
        raise
    finally:
        for reader in readers:
            reader.join(timeout=5)
    if any(reader.is_alive() for reader in readers):
        raise SandboxError("Docker CLI output pipe did not close")
    return CommandResult(
        None if timed_out else proc.returncode,
        buffers[0].decode("utf-8", errors="replace"),
        buffers[1].decode("utf-8", errors="replace"),
        timed_out, *truncated, round(time.monotonic() - start, 3),
    )


class Sandbox:
    image = IMAGE
    def __init__(self):
        self.docker = shutil.which("docker")
        if not self.docker:
            raise SandboxError("Docker CLI is not installed; host execution is forbidden")
        self.task_id = uuid.uuid4().hex
        self.name = "agent-playground-" + self.task_id
        self.attempted_create = False
        self.cleaned = False

    def cli(self, *args: str, timeout: float = 30) -> CommandResult:
        return invoke([self.docker, *args], timeout)

    def checked(self, *args: str, timeout: float = 30) -> str:
        result = self.cli(*args, timeout=timeout)
        if result.timed_out or result.exit_code != 0:
            raise SandboxError(
                f"Docker {args[0]} failed (timeout={result.timed_out}): {result.stderr.strip()}"
            )
        if result.stdout_truncated or result.stderr_truncated:
            raise SandboxError(f"Docker {args[0]} metadata exceeded output limit")
        return result.stdout

    def preflight(self):
        info = json.loads(self.checked("info", "--format", "{{json .}}", timeout=60))
        if info.get("OSType") != "linux":
            raise SandboxError("A Linux Docker engine is required")
        if "name=seccomp,profile=builtin" not in info.get("SecurityOptions", []):
            raise SandboxError("Expected builtin seccomp; refusing to run")
        image = json.loads(self.checked("image", "inspect", self.image))[0]
        if image.get("Os") != "linux" or image.get("Config", {}).get("Volumes"):
            raise SandboxError("Expected Linux image without implicit volumes")
        for flag in ("MemoryLimit", "SwapLimit", "CpuCfsQuota", "PidsLimit"):
            if not info.get(flag):
                raise SandboxError(f"Engine does not report required support: {flag}")

    def create(self, command: str):
        self.attempted_create = True
        self.checked(
            "create", "--pull=never", f"--name={self.name}",
            f"--label={LABEL}={self.task_id}", "--network=none",
            "--user=65534:65534", "--read-only",
            "--tmpfs=/workspace:rw,noexec,nosuid,nodev,size=16m,mode=0700,uid=65534,gid=65534",
            "--workdir=/workspace", "--cap-drop=ALL",
            "--security-opt=no-new-privileges=true", "--cgroupns=private",
            "--cpus=1", "--memory=256m", "--memory-swap=256m",
            "--pids-limit=64", "--shm-size=16m", "--ulimit=nofile=256:256",
            "--log-driver=none", "--restart=no", "--no-healthcheck",
            "--entrypoint=/bin/sh", self.image, "-c", command,
        )

    def inspect(self) -> dict:
        return json.loads(self.checked("inspect", self.name))[0]

    def start(self):
        self.checked("start", self.name)

    def execute(self, command: str, timeout: float = 10) -> CommandResult:
        return self.cli("exec", self.name, "/bin/sh", "-c", command, timeout=timeout)

    def cleanup(self):
        if not self.attempted_create:
            self.cleaned = True
            return
        # Query only this unique name; a daemon failure is not mistaken for absence.
        def matching_ids():
            return self.checked(
                "ps", "-aq", "--filter", f"name=^/{self.name}$"
            ).split()

        ids = matching_ids()
        if ids:
            metadata = self.inspect()
            if metadata.get("Config", {}).get("Labels", {}).get(LABEL) != self.task_id:
                raise SandboxError("Cleanup refused: container ownership label mismatch")
            self.checked("rm", "--force", ids[0])
        if matching_ids():
            raise SandboxError(f"Cleanup incomplete: {self.name}")
        self.cleaned = True


def run_command(command: str, timeout: float = 10) -> dict:
    """Commands are trusted test inputs for now, not an exposed public API."""
    if not command.strip() or len(command.encode("utf-8")) > 8192:
        raise ValueError("command must be nonempty and at most 8192 UTF-8 bytes")
    if not 0 < timeout <= 60:
        raise ValueError("timeout must be in (0, 60] seconds")
    sandbox = Sandbox()
    report = {"task_id": sandbox.task_id, "container": sandbox.name,
              "status": "error", "cleanup_ok": False}
    try:
        sandbox.preflight()
        sandbox.create(command)
        result = sandbox.cli("start", "--attach", sandbox.name, timeout=timeout)
        report["result"] = asdict(result)
        if result.timed_out:
            report["status"] = "timeout"
        else:
            state = sandbox.inspect()["State"]
            if state["Running"]:
                raise SandboxError("CLI detached while container was still running")
            if state.get("Error") or result.exit_code != state["ExitCode"]:
                raise SandboxError("Docker attach/start failed; result is not a valid task exit")
            report["result"]["exit_code"] = state["ExitCode"]
            report["oom_killed"] = state.get("OOMKilled", False)
            report["status"] = "ok" if state["ExitCode"] == 0 else "command_failed"
    except (SandboxError, ValueError, KeyError) as exc:
        report["error"] = str(exc)
        report["status"] = "error"
    finally:
        try:
            sandbox.cleanup()
            report["cleanup_ok"] = sandbox.cleaned
        except SandboxError as exc:
            report["cleanup_error"] = str(exc)
            report["status"] = "error"
    return report
