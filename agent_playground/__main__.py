"""Usage: python -m agent_playground check | run --command ..."""

import argparse
import json
import sys

from .checks import check_sandbox
from .sandbox import SandboxError, run_command


def main():
    parser = argparse.ArgumentParser(description="Agent Playground 隔离执行器（无模型）")
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("check", help="运行无破坏性隔离检查，输出 JSON")
    run = sub.add_parser("run", help="在新容器中执行 Linux shell 命令")
    run.add_argument("--command", required=True)
    run.add_argument("--timeout", type=float, default=10)
    args = parser.parse_args()
    try:
        report = check_sandbox() if args.action == "check" else run_command(args.command, args.timeout)
    except (SandboxError, ValueError) as exc:
        report = {"status": "error", "error": str(exc)}
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["status"] in ("pass", "ok") else 1


if __name__ == "__main__":
    sys.exit(main())
