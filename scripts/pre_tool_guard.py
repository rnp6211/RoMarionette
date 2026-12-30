"""Antigravity PreToolUse hook enforcing robot purity and optional test write-lock."""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Any

_ROBOT_LEAK_RE = re.compile(
    r"(chaos|odom_is_slipped|romarionette|PYTEST_CURRENT_TEST|\bPYTEST\b|\bMOCK\b)",
    re.IGNORECASE,
)


def _is_robot_package_path(rel_posix: str) -> bool:
    parts = rel_posix.split("/")
    if len(parts) < 5 or parts[0] != "examples" or parts[2] != "src":
        return False
    bucket = parts[3]
    if not (bucket.startswith("robot_") or bucket == "shared"):
        return False
    return rel_posix.endswith(".py") and "/tests/" not in rel_posix and "/test/" not in rel_posix


def _is_test_path(rel_posix: str) -> bool:
    return (
        rel_posix.startswith("tests/")
        or "/tests/" in rel_posix
        or rel_posix.startswith("examples/")
        and "/test_" in rel_posix
    )


def _collect_written_text(args: dict[str, Any]) -> str:
    chunks: list[str] = []
    for key in ("Content", "Replacement"):
        val = args.get(key)
        if isinstance(val, str):
            chunks.append(val)
    edits = args.get("Edits")
    if isinstance(edits, list):
        for item in edits:
            if isinstance(item, dict) and isinstance(item.get("Replacement"), str):
                chunks.append(item["Replacement"])
    return "\n".join(chunks)


def evaluate_hook(
    payload: dict[str, Any],
    *,
    repo_root: Path,
    lock_tests: bool | None = None,
) -> dict[str, str]:
    """Evaluate a PreToolUse JSON payload and return a strict camelCase decision dict."""
    tool_call = payload.get("toolCall") or {}
    tool_name = str(tool_call.get("name") or "")
    if tool_name not in {"edit_file", "write_file"}:
        return {"decision": "allow"}

    args = tool_call.get("args") or {}
    raw_path = args.get("Path")
    if not isinstance(raw_path, str) or not raw_path:
        return {"decision": "allow"}

    try:
        rel_posix = Path(raw_path).resolve().relative_to(repo_root.resolve()).as_posix()
    except ValueError:
        return {"decision": "allow"}

    if _is_robot_package_path(rel_posix):
        written = _collect_written_text(args)
        match = _ROBOT_LEAK_RE.search(written)
        if match is not None:
            return {
                "decision": "deny",
                "reason": (
                    f"Blocked write to robot package '{rel_posix}': forbidden token "
                    f"'{match.group(1)}' detected (keep robot code blind to chaos/tests)."
                ),
            }

    tests_locked = (
        lock_tests
        if lock_tests is not None
        else (
            os.environ.get("MARIONETTE_LOCK_TESTS") == "1"
            or (repo_root / ".agents" / "lock-tests").exists()
        )
    )
    if tests_locked and _is_test_path(rel_posix):
        return {
            "decision": "force_ask",
            "reason": (
                f"Test write-lock is active; confirm edit to '{rel_posix}' "
                "(remove .agents/lock-tests or unset MARIONETTE_LOCK_TESTS for Phase A updates)."
            ),
        }

    return {"decision": "allow"}


def main() -> int:
    repo_root = Path(__file__).resolve().parents[1]
    raw = sys.stdin.read().strip()
    if not raw:
        print(json.dumps({"decision": "allow"}))
        return 0
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        print(json.dumps({"decision": "allow"}))
        return 0
    if not isinstance(payload, dict):
        print(json.dumps({"decision": "allow"}))
        return 0
    decision = evaluate_hook(payload, repo_root=repo_root)
    print(json.dumps(decision))
    return 0


if __name__ == "__main__":
    sys.exit(main())
