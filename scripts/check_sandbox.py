"""Run from the repository: python scripts/check_sandbox.py"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent_playground.checks import check_sandbox
from agent_playground.sandbox import SandboxError

try:
    result = check_sandbox()
except (SandboxError, ValueError) as exc:
    result = {"status": "fail", "error": str(exc)}
print(json.dumps(result, ensure_ascii=False, indent=2))
sys.exit(0 if result["status"] == "pass" else 1)
