"""Scripted workflow demo: not a real language model, no paid API calls."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent_playground.agent import ScriptedModel, run_agent

sys.stdout.reconfigure(encoding="utf-8")

model = ScriptedModel([
    {"type": "tool_call", "call_id": "create", "name": "run_command",
     "arguments": {"command": "printf 'agent playground\\n' > /workspace/note.txt"}},
    {"type": "tool_call", "call_id": "read", "name": "read_file", "arguments": {"path": "note.txt"}},
    {"type": "final", "text": "脚本演示结束；创建和读取结果请查看工具事件。这不是实际模型生成的回答。"},
])
result = run_agent("在任务工作区创建并读取一个文本文件。", model)
print(json.dumps(result, ensure_ascii=False, indent=2))
sys.exit(0 if result["status"] == "completed" else 1)
