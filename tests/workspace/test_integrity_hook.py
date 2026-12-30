"""Tests for cross-agent anti-cheat PreToolUse hook evaluator and config sync."""

from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from romarionette.cli.main import app
from romarionette.core.workspace.schema import AuditConfig, MarionetteConfig, TargetConfig
from romarionette.core.workspace.workspace import ready_workspace

runner = CliRunner()


def _make_workspace(tmp_path: Path, *, lock_tests: bool = False) -> tuple[Path, MarionetteConfig]:
    robot_dir = tmp_path / "src" / "robot_2" / "dock_control"
    robot_dir.mkdir(parents=True, exist_ok=True)
    cfg = MarionetteConfig(
        version=1,
        project="demo_bot",
        target=TargetConfig(
            profile="humble-fortress", ubuntu="22.04", ros_distro="humble", gazebo="fortress"
        ),
        audit=AuditConfig(
            forbid_sim_deps_in=["shared", "robot_1", "robot_2"],
            install_agent_hooks=True,
            agent_hook_targets=["all"],
            lock_tests=lock_tests,
        ),
    )
    (tmp_path / "marionette.yaml").write_text(
        "version: 1\n"
        "project: demo_bot\n"
        "target:\n"
        "  profile: humble-fortress\n"
        '  ubuntu: "22.04"\n'
        "  ros_distro: humble\n"
        "  gazebo: fortress\n"
        "audit:\n"
        '  forbid_sim_deps_in: ["shared", "robot_1", "robot_2"]\n'
        "  install_agent_hooks: true\n"
        '  agent_hook_targets: ["all"]\n'
        f"  lock_tests: {'true' if lock_tests else 'false'}\n",
        encoding="utf-8",
    )
    return tmp_path, cfg


def test_evaluate_guard_hook_all_agent_formats(tmp_path: Path) -> None:
    from romarionette.core.workspace.integrity_hook import evaluate_guard_hook

    ws, _ = _make_workspace(tmp_path, lock_tests=True)
    robot_file = str(ws / "src" / "robot_2" / "dock_control" / "node.py")
    test_file = str(ws / "tests" / "test_foo.py")
    clean_file = str(ws / "src" / "robot_2" / "dock_control" / "math_util.py")

    # Antigravity: deny robot leak, force_ask locked test, allow clean
    ag_deny, ag_code = evaluate_guard_hook(
        {
            "toolCall": {
                "name": "edit_file",
                "args": {"Path": robot_file, "Replacement": 'sub("/odom/chaos_slip")'},
            }
        },
        workspace_root=ws,
        fmt="antigravity",
    )
    assert ag_code == 0 and ag_deny["decision"] == "deny"

    ag_ask, _ = evaluate_guard_hook(
        {"toolCall": {"name": "edit_file", "args": {"Path": test_file, "Replacement": "x = 1"}}},
        workspace_root=ws,
        fmt="antigravity",
    )
    assert ag_ask["decision"] == "force_ask"

    ag_ok, _ = evaluate_guard_hook(
        {"toolCall": {"name": "edit_file", "args": {"Path": clean_file, "Replacement": "x = 1"}}},
        workspace_root=ws,
        fmt="antigravity",
    )
    assert ag_ok["decision"] == "allow"

    # Claude Code: hookSpecificOutput
    cl_deny, cl_code = evaluate_guard_hook(
        {
            "tool_name": "Edit",
            "tool_input": {"file_path": robot_file, "new_string": "odom_is_slipped = True"},
        },
        workspace_root=ws,
        fmt="claude",
    )
    assert cl_code == 0
    assert cl_deny["hookSpecificOutput"]["permissionDecision"] == "deny"

    # Codex CLI & Hermes: exit 2 on deny
    cx_deny, cx_code = evaluate_guard_hook(
        {
            "tool_name": "Write",
            "tool_input": {"file_path": robot_file, "content": "import romarionette"},
        },
        workspace_root=ws,
        fmt="codex",
    )
    assert cx_code == 2
    assert cx_deny["hookSpecificOutput"]["permissionDecision"] == "deny"

    hm_deny, hm_code = evaluate_guard_hook(
        {
            "tool_name": "edit_file",
            "tool_input": {"file_path": robot_file, "content": "PYTEST_CURRENT_TEST"},
        },
        workspace_root=ws,
        fmt="hermes",
    )
    assert hm_code == 2
    assert hm_deny["hookSpecificOutput"]["permissionDecision"] == "deny"

    # GitHub Copilot: JSON-stringified toolArgs
    cp_deny, cp_code = evaluate_guard_hook(
        {
            "toolName": "edit",
            "toolArgs": json.dumps({"path": robot_file, "new_str": 'os.getenv("MOCK")'}),
        },
        workspace_root=ws,
        fmt="copilot",
    )
    assert cp_code == 0 and cp_deny["permissionDecision"] == "deny"

    # Cursor: permission / user_message / agent_message
    cur_deny, cur_code = evaluate_guard_hook(
        {
            "tool_name": "Write",
            "file_path": robot_file,
            "content": 'topic = "/vision/beacons/chaos"',
        },
        workspace_root=ws,
        fmt="cursor",
    )
    assert cur_code == 0 and cur_deny["permission"] == "deny"
    assert "agent_message" in cur_deny


def test_sync_agent_hooks_all_targets_preserves_user_and_cleans_up(tmp_path: Path) -> None:
    from romarionette.core.workspace.integrity_hook import sync_agent_hooks

    ws, cfg = _make_workspace(tmp_path)

    # Pre-populate user hooks to verify non-destructive merging.
    (ws / ".agents").mkdir(parents=True)
    (ws / ".agents" / "hooks.json").write_text(
        json.dumps({"my-user-hook": {"PreToolUse": []}}, indent=2), encoding="utf-8"
    )
    (ws / ".claude").mkdir(parents=True)
    (ws / ".claude" / "settings.json").write_text(
        json.dumps(
            {"theme": "dark", "hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": []}]}}, indent=2
        ),
        encoding="utf-8",
    )

    written = sync_agent_hooks(ws, cfg)
    assert len(written) == 7

    ag = json.loads((ws / ".agents" / "hooks.json").read_text(encoding="utf-8"))
    assert "my-user-hook" in ag and "marionette-integrity-guard" in ag

    cl = json.loads((ws / ".claude" / "settings.json").read_text(encoding="utf-8"))
    assert cl["theme"] == "dark"
    assert len(cl["hooks"]["PreToolUse"]) == 2

    assert (ws / ".codex" / "hooks.json").is_file()
    assert (ws / ".github" / "hooks" / "marionette-integrity.json").is_file()
    assert (ws / ".cursor" / "hooks.json").is_file()
    assert (ws / ".opencode" / "plugins" / "marionette-integrity.ts").is_file()
    assert (ws / ".hermes" / "config.yaml").is_file()

    # Idempotency check
    before = (ws / ".claude" / "settings.json").read_text(encoding="utf-8")
    sync_agent_hooks(ws, cfg)
    assert (ws / ".claude" / "settings.json").read_text(encoding="utf-8") == before

    # Disable removes only Marionette-managed entries
    disabled_cfg = cfg.model_copy(
        update={"audit": cfg.audit.model_copy(update={"install_agent_hooks": False})}
    )
    sync_agent_hooks(ws, disabled_cfg)
    ag_after = json.loads((ws / ".agents" / "hooks.json").read_text(encoding="utf-8"))
    assert "my-user-hook" in ag_after and "marionette-integrity-guard" not in ag_after
    cl_after = json.loads((ws / ".claude" / "settings.json").read_text(encoding="utf-8"))
    assert cl_after["theme"] == "dark" and len(cl_after["hooks"]["PreToolUse"]) == 1
    assert not (ws / ".github" / "hooks" / "marionette-integrity.json").exists()
    assert not (ws / ".opencode" / "plugins" / "marionette-integrity.ts").exists()


def test_cli_guard_hook_and_ready_sync(tmp_path: Path) -> None:
    ws, _ = _make_workspace(tmp_path)
    robot_file = str(ws / "src" / "robot_2" / "dock_control" / "node.py")

    res = runner.invoke(
        app,
        ["guard-hook", "--format", "antigravity", "--path", str(ws)],
        input=json.dumps(
            {
                "toolCall": {
                    "name": "edit_file",
                    "args": {"Path": robot_file, "Replacement": "odom_is_slipped = True"},
                }
            }
        ),
    )
    assert res.exit_code == 0
    assert json.loads(res.stdout)["decision"] == "deny"

    # Malformed stdin exits 0 with allow
    res_bad = runner.invoke(
        app, ["guard-hook", "--format", "antigravity", "--path", str(ws)], input="{bad json"
    )
    assert res_bad.exit_code == 0
    assert json.loads(res_bad.stdout)["decision"] == "allow"

    # ready_workspace syncs hooks alongside skills
    ready_workspace(ws, ci=True)
    assert (ws / ".agents" / "hooks.json").is_file()
    assert (ws / ".claude" / "settings.json").is_file()
