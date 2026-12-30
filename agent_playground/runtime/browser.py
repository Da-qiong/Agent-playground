"""A disposable offline renderer. Host mediates bounded same-origin GETs."""
import json
import subprocess
import threading
from urllib.parse import urlsplit

from ..sandbox import Sandbox, SandboxError, LABEL
from .web import fetch


class BrowserBox(Sandbox):
    image = "agent-playground-browser:0.1"

    def create(self, command):
        self.attempted_create = True
        self.checked("create", "--pull=never", f"--name={self.name}",
                     f"--label={LABEL}={self.task_id}", "--network=none",
                     "--user=65534:65534", "--read-only", "--cap-drop=ALL",
                     "--security-opt=no-new-privileges=true", "--cgroupns=private",
                     "--tmpfs=/workspace:rw,noexec,nosuid,nodev,size=64m,mode=0700,uid=65534,gid=65534",
                     "--tmpfs=/tmp:rw,noexec,nosuid,nodev,size=32m,mode=1777",
                     "--cpus=1", "--memory=512m", "--memory-swap=512m",
                     "--pids-limit=192", "--shm-size=64m", "--ulimit=nofile=1024:1024",
                     "--log-driver=none", "--restart=no", "--no-healthcheck",
                     "--entrypoint=/bin/sh", self.image, "-c", command)


def origin(url):
    u = urlsplit(url)
    if (u.scheme != "https" or not u.hostname or u.port not in (443, None)
            or "@" in u.netloc or "\\" in url or len(url) > 2048):
        raise ValueError("只允许公开 HTTPS 网页")
    return u.hostname.encode("idna").decode().lower()


def render(url, loader=fetch):
    host = origin(url)
    html, mime = loader(url)
    if mime != b"text/html":
        raise ValueError("浏览器只处理 HTML 页面")
    box = BrowserBox()
    try:
        box.preflight()
        box.create("sleep 60")
        box.start()
        with subprocess.Popen([box.docker, "exec", "-i", box.name, "node", "/opt/browser/reader.cjs"],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
            timer = threading.Timer(30, proc.kill)
            timer.start()
            try:
                def send(obj):
                    proc.stdin.write((json.dumps(obj, ensure_ascii=False) + "\n").encode())
                    proc.stdin.flush()

                send({"url": url})
                remaining = 3 * 1024 * 1024
                for i in range(14):
                    line = proc.stdout.readline(65537)
                    if not line or len(line) > 65536:
                        raise ValueError("浏览器超时、退出或输出超限")
                    msg = json.loads(line)
                    if "text" in msg:
                        text = " ".join(msg["text"].split())
                        if not text or not i:
                            raise ValueError("动态页面没有可读正文")
                        return url + "\n" + text[:4500] + (" [已截断]" if len(text) > 4500 else "")
                    if i == 0:
                        if msg["type"] != "document" or origin(msg["request"]) != host:
                            raise ValueError("浏览器首个请求与目标不符")
                        send({"body": html, "mime": "text/html"})
                        continue
                    if i > 12:
                        break
                    try:
                        target = msg["request"]
                        if (msg["type"] not in ("script", "stylesheet", "xhr", "fetch")
                                or origin(target) != host or remaining <= 0):
                            raise ValueError("资源不允许")
                        body, kind = loader(target, resource=True)
                        remaining -= len(body.encode())
                        if remaining < 0:
                            raise ValueError("资源总量超限")
                        reply = {"body": body, "mime": kind.decode("ascii")}
                    except (ValueError, OSError, subprocess.TimeoutExpired):
                        reply = {}
                    send(reply)
                raise ValueError("浏览器资源请求次数超限")
            finally:
                timer.cancel()
                if proc.poll() is None:
                    proc.kill()
    except (OSError, SandboxError, subprocess.TimeoutExpired) as exc:
        raise ValueError("浏览器不可用，请检查 Docker 和浏览器镜像") from exc
    finally:
        box.cleanup()
