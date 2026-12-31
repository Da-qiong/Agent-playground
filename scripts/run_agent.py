"""Run with an explicitly configured local or cloud model. No automatic fallback."""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent_playground.agent import run_agent
from agent_playground.agent.chat_model import ChatModel
from agent_playground.agent.config import add_model_args, model_args


def main():
    parser = argparse.ArgumentParser(description="本地/云端模型 + 受限 Docker 工具")
    parser.add_argument("task")
    parser.add_argument("--max-steps", type=int, default=8)
    add_model_args(parser)
    args = parser.parse_args()
    config = model_args(parser, args)
    model = ChatModel(config)
    result = run_agent(args.task, model, max_steps=args.max_steps)
    result["llm_stats"] = model.gateway.stats
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["status"] == "completed" else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
