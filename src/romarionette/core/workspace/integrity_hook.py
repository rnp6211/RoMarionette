"""Universal cross-agent anti-cheat PreToolUse hook evaluator and non-destructive config sync."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from romarionette.core.workspace.schema import MarionetteConfig, load_workspace_config

SUPPORTED_HOOK_TARGETS: tuple[str, ...] = (
    "antigravity",
    "claude",
    "codex",
    "copilot",
    "cursor",
    "opencode",
    "hermes",
)

_ROBOT_LEAK_RE = re.compile(
    r"(chaos|odom_is_slipped|romarionette|PYTEST_CURRENT_TEST|\bPYTEST\b|\bMOCK\b)",
    re.IGNORECASE,
)
_MANAGED_HOOK_KEY = "marionette-integrity-guard"
_MANAGED_CMD_MARKER = "romarionette guard-hook"
_HERMES_START = "# >>> marionette-integrity >>>"
_HERMES_END = "# <<< marionette-integrity <<<"


def _detect_format(payload: dict[str, Any], fmt: str) -> str:
    if fmt != "auto":
        return fmt
    if "toolCall" in payload:
        return "antigravity"
    if "toolName" in payload or "toolArgs" in payload:
        return "copilot"
    if "permission" in payload or ("file_path" in payload and "tool_input" not in payload):
        return "cursor"
    return "claude"


def _extract_edit_target(payload: dict[str, Any], detected: str) -> tuple[str, str]:
    """Return ``(file_path, written_text)`` normalized across all supported agent payloads."""
    if detected == "antigravity":
        tc = payload.get("toolCall") or {}
        name = str(tc.get("name") or "")
        if name not in {"edit_file", "write_file"}:
            return "", ""
        args = tc.get("args") or {}
        raw_path = str(args.get("Path") or "")
        chunks = [str(args[k]) for k in ("Content", "Replacement") if isinstance(args.get(k), str)]
        edits = args.get("Edits")
        if isinstance(edits, list):
            for item in edits:
                if isinstance(item, dict) and isinstance(item.get("Replacement"), str):
                    chunks.append(item["Replacement"])
        return raw_path, "\n".join(chunks)

    if detected == "copilot":
        name = str(payload.get("toolName") or "").lower()
        if name not in {"edit", "create", "write", "edit_file", "write_file", "replace_string"}:
            return "", ""
        raw_args = payload.get("toolArgs")
        if isinstance(raw_args, str):
            try:
                args = json.loads(raw_args)
            except json.JSONDecodeError:
                return "", ""
        elif isinstance(raw_args, dict):
            args = raw_args
        else:
            return "", ""
        raw_path = str(args.get("path") or args.get("file_path") or "")
        chunks = [
            str(args[k])
            for k in ("new_str", "new_string", "content", "file_text", "Replacement")
            if isinstance(args.get(k), str)
        ]
        return raw_path, "\n".join(chunks)

    # claude / codex / cursor / hermes
    name = str(payload.get("tool_name") or "").lower()
    if name and name not in {
        "edit",
        "write",
        "multiedit",
        "apply_patch",
        "edit_file",
        "write_file",
        "str_replace_editor",
    }:
        return "", ""
    tool_input = payload.get("tool_input") if isinstance(payload.get("tool_input"), dict) else {}
    raw_path = str(
        tool_input.get("file_path")
        or tool_input.get("path")
        or payload.get("file_path")
        or payload.get("path")
        or ""
    )
    chunks = [
        str(src[k])
        for src in (tool_input, payload)
        for k in ("new_string", "content", "patch", "new_str")
        if isinstance(src.get(k), str)
    ]
    edits = tool_input.get("edits")
    if isinstance(edits, list):
        for item in edits:
            if isinstance(item, dict) and isinstance(item.get("new_string"), str):
                chunks.append(item["new_string"])
    return raw_path, "\n".join(chunks)


def _format_response(detected: str, decision: str, reason: str) -> tuple[dict[str, Any], int]:
    """Encode ``(decision, reason)`` into the target agent's native JSON + exit code."""
    if detected == "antigravity":
        out: dict[str, Any] = {"decision": decision}
        if reason:
            out["reason"] = reason
        return out, 0

    if detected == "copilot":
        mapped = "ask" if decision == "force_ask" else decision
        out = {"permissionDecision": mapped}
        if reason:
            out["permissionDecisionReason"] = reason
        return out, 0

    if detected == "cursor":
        mapped = "ask" if decision == "force_ask" else decision
        out = {"permission": mapped}
        if reason:
            out["user_message"] = reason
            out["agent_message"] = reason
        return out, 0

    # claude / codex / hermes
    mapped = "ask" if decision == "force_ask" else decision
    specific: dict[str, str] = {
        "hookEventName": "PreToolUse",
        "permissionDecision": mapped,
    }
    if reason:
        specific["permissionDecisionReason"] = reason
    exit_code = 2 if (detected in {"codex", "hermes"} and decision == "deny") else 0
    return {"hookSpecificOutput": specific}, exit_code


def _load_audit_rules(workspace_root: Path) -> tuple[list[str], bool]:
    manifest = workspace_root / "marionette.yaml"
    if manifest.is_file():
        try:
            cfg = load_workspace_config(manifest)
            return list(cfg.audit.forbid_sim_deps_in), bool(cfg.audit.lock_tests)
        except Exception:  # noqa: BLE001
            return [], False
    return [], False


def _is_in_forbidden_bucket(rel_posix: str, buckets: list[str]) -> bool:
    if not buckets or not rel_posix.endswith(".py"):
        return False
    if "/tests/" in rel_posix or "/test/" in rel_posix:
        return False
    parts = rel_posix.split("/")
    return len(parts) >= 3 and parts[0] == "src" and parts[1] in buckets


def _is_test_path(rel_posix: str) -> bool:
    return rel_posix.startswith("tests/") or "/tests/" in rel_posix or "/test_" in rel_posix


def evaluate_guard_hook(
    payload: dict[str, Any],
    *,
    workspace_root: Path,
    fmt: str = "auto",
) -> tuple[dict[str, Any], int]:
    """Evaluate a PreToolUse hook payload across all supported agent ecosystems."""
    detected = _detect_format(payload, fmt)
    raw_path, written = _extract_edit_target(payload, detected)
    if not raw_path:
        return _format_response(detected, "allow", "")

    try:
        rel_posix = Path(raw_path).resolve().relative_to(workspace_root.resolve()).as_posix()
    except ValueError:
        return _format_response(detected, "allow", "")

    buckets, cfg_lock_tests = _load_audit_rules(workspace_root)
    if _is_in_forbidden_bucket(rel_posix, buckets):
        match = _ROBOT_LEAK_RE.search(written)
        if match is not None:
            return _format_response(
                detected,
                "deny",
                (
                    f"Blocked write to robot package '{rel_posix}': forbidden token "
                    f"'{match.group(1)}' detected (keep robot code blind to chaos/tests)."
                ),
            )

    lock_tests = (
        cfg_lock_tests
        or os.environ.get("MARIONETTE_LOCK_TESTS") == "1"
        or (workspace_root / ".agents" / "lock-tests").exists()
    )
    if lock_tests and _is_test_path(rel_posix):
        return _format_response(
            detected,
            "force_ask",
            (
                f"Test write-lock is active; confirm edit to '{rel_posix}' "
                "(set audit.lock_tests: false in marionette.yaml for Phase A test updates)."
            ),
        )

    return _format_response(detected, "allow", "")


def _read_json_dict(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _write_json_if_changed(path: Path, data: dict[str, Any]) -> None:
    text = json.dumps(data, indent=2) + "\n"
    existing = path.read_text(encoding="utf-8") if path.is_file() else None
    if existing != text:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def _strip_managed_hook_entries(entries: list[Any]) -> list[Any]:
    kept: list[Any] = []
    for entry in entries:
        if _MANAGED_CMD_MARKER in json.dumps(entry):
            continue
        kept.append(entry)
    return kept


def _resolve_targets(config: MarionetteConfig) -> list[str]:
    raw = config.audit.agent_hook_targets
    if "all" in raw:
        return list(SUPPORTED_HOOK_TARGETS)
    return [t for t in raw if t in SUPPORTED_HOOK_TARGETS]


def _sync_hermes_block(path: Path, *, enabled: bool) -> None:
    from romarionette.core.workspace.workspace import patch_managed_block

    existing = path.read_text(encoding="utf-8") if path.is_file() else ""
    if enabled:
        body = (
            "hooks:\n"
            "  pre_tool_call:\n"
            '    - command: "romarionette guard-hook --format hermes"\n'
            "      timeout: 10\n"
            "      fail_closed: true"
        )
        updated = patch_managed_block(existing, _HERMES_START, _HERMES_END, body)
        if updated != existing:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(updated, encoding="utf-8")
    elif path.is_file():
        start = existing.find(_HERMES_START)
        end = existing.find(_HERMES_END, start + 1) if start != -1 else -1
        if start != -1 and end != -1:
            cleaned = (existing[:start] + existing[end + len(_HERMES_END) :]).strip()
            path.write_text((cleaned + "\n") if cleaned else "", encoding="utf-8")


def sync_agent_hooks(workspace_root: Path, config: MarionetteConfig) -> list[Path]:
    """Non-destructively sync or remove Marionette anti-cheat PreToolUse hooks."""
    targets = _resolve_targets(config)
    enabled = bool(config.audit.install_agent_hooks)
    touched: list[Path] = []

    if "antigravity" in targets:
        p = workspace_root / ".agents" / "hooks.json"
        data = _read_json_dict(p)
        if enabled:
            data[_MANAGED_HOOK_KEY] = {
                "PreToolUse": [
                    {
                        "matcher": "edit_file|write_file",
                        "hooks": [
                            {
                                "type": "command",
                                "command": "romarionette guard-hook --format antigravity",
                                "timeout": 10,
                            }
                        ],
                    }
                ]
            }
            _write_json_if_changed(p, data)
            touched.append(p)
        elif _MANAGED_HOOK_KEY in data:
            data.pop(_MANAGED_HOOK_KEY, None)
            _write_json_if_changed(p, data)

    for agent_name, rel_path, fmt, matcher in (
        ("claude", ".claude/settings.json", "claude", "Edit|Write|MultiEdit"),
        ("codex", ".codex/hooks.json", "codex", "Edit|Write|apply_patch"),
    ):
        if agent_name not in targets:
            continue
        p = workspace_root / rel_path
        data = _read_json_dict(p)
        hooks_map = data.get("hooks") if isinstance(data.get("hooks"), dict) else {}
        existing_pre = (
            hooks_map.get("PreToolUse") if isinstance(hooks_map.get("PreToolUse"), list) else []
        )
        cleaned = _strip_managed_hook_entries(existing_pre)
        if enabled:
            cleaned.append(
                {
                    "matcher": matcher,
                    "hooks": [
                        {
                            "type": "command",
                            "command": f"romarionette guard-hook --format {fmt}",
                            "timeout": 10,
                        }
                    ],
                }
            )
            hooks_map["PreToolUse"] = cleaned
            data["hooks"] = hooks_map
            _write_json_if_changed(p, data)
            touched.append(p)
        elif p.is_file():
            hooks_map["PreToolUse"] = cleaned
            data["hooks"] = hooks_map
            _write_json_if_changed(p, data)

    if "copilot" in targets:
        p = workspace_root / ".github" / "hooks" / "marionette-integrity.json"
        if enabled:
            _write_json_if_changed(
                p,
                {
                    "version": 1,
                    "hooks": {
                        "preToolUse": [
                            {
                                "type": "command",
                                "bash": "romarionette guard-hook --format copilot",
                                "powershell": "romarionette guard-hook --format copilot",
                                "timeoutSec": 10,
                            }
                        ]
                    },
                },
            )
            touched.append(p)
        elif p.is_file():
            p.unlink()

    if "cursor" in targets:
        p = workspace_root / ".cursor" / "hooks.json"
        data = _read_json_dict(p)
        hooks_map = data.get("hooks") if isinstance(data.get("hooks"), dict) else {}
        existing_pre = (
            hooks_map.get("preToolUse") if isinstance(hooks_map.get("preToolUse"), list) else []
        )
        cleaned = _strip_managed_hook_entries(existing_pre)
        if enabled:
            data.setdefault("version", 1)
            cleaned.append(
                {
                    "command": "romarionette guard-hook --format cursor",
                    "timeout": 10,
                    "failClosed": True,
                }
            )
            hooks_map["preToolUse"] = cleaned
            data["hooks"] = hooks_map
            _write_json_if_changed(p, data)
            touched.append(p)
        elif p.is_file():
            hooks_map["preToolUse"] = cleaned
            data["hooks"] = hooks_map
            _write_json_if_changed(p, data)

    if "opencode" in targets:
        p = workspace_root / ".opencode" / "plugins" / "marionette-integrity.ts"
        if enabled:
            plugin_src = (
                "// Managed by RoMarionette (romarionette ready)\n"
                "export default async function () {\n"
                "  return {\n"
                '    "tool.execute.before": async (input: any) => {\n'
                "      const proc = Bun.spawnSync(\n"
                '        ["romarionette", "guard-hook", "--format", "claude"],\n'
                "        { stdin: new TextEncoder().encode(JSON.stringify(input)) }\n"
                "      );\n"
                '      const out = JSON.parse(new TextDecoder().decode(proc.stdout) || "{}");\n'
                "      const decision = out?.hookSpecificOutput?.permissionDecision;\n"
                '      if (decision === "deny") {\n'
                '        throw new Error(out?.hookSpecificOutput?.permissionDecisionReason || "Blocked by marionette guard-hook");\n'
                "      }\n"
                "    },\n"
                "  };\n"
                "}\n"
            )
            if not p.is_file() or p.read_text(encoding="utf-8") != plugin_src:
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(plugin_src, encoding="utf-8")
            touched.append(p)
        elif p.is_file():
            p.unlink()

    if "hermes" in targets:
        p = workspace_root / ".hermes" / "config.yaml"
        _sync_hermes_block(p, enabled=enabled)
        if enabled:
            touched.append(p)

    return touched


__all__ = ["SUPPORTED_HOOK_TARGETS", "evaluate_guard_hook", "sync_agent_hooks"]
