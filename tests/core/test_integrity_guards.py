"""Tests for scripts/check_integrity.py and scripts/pre_tool_guard.py."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_script_module(name: str, rel_path: str):
    path = _REPO_ROOT / rel_path
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_check_integrity_catches_robot_chaos_leaks_and_allows_core(tmp_path: Path) -> None:
    mod = _load_script_module("check_integrity_mod", "scripts/check_integrity.py")

    bad_robot = (
        tmp_path / "examples" / "demo" / "src" / "robot_2" / "ctrl" / "node.py"
    )
    bad_robot.parent.mkdir(parents=True)
    bad_robot.write_text(
        'TOPIC = "/odom/chaos_slip"\nFLAG = "odom_is_slipped"\nimport romarionette\n',
        encoding="utf-8",
    )

    clean_robot = (
        tmp_path / "examples" / "demo" / "src" / "robot_1" / "vis" / "node.py"
    )
    clean_robot.parent.mkdir(parents=True)
    clean_robot.write_text("def range_x(px: float) -> float:\n    return 100.0 / px\n", encoding="utf-8")

    core_chaos = tmp_path / "src" / "romarionette" / "core" / "sim" / "chaos" / "engine.py"
    core_chaos.parent.mkdir(parents=True)
    core_chaos.write_text('NAME = "chaos"\n', encoding="utf-8")

    findings = mod.scan_robot_packages(tmp_path)
    assert len(findings) == 3
    assert all(f["file"].endswith("robot_2/ctrl/node.py") for f in findings)


def test_check_integrity_scan_diff_catches_env_sniff_silent_except_and_skip() -> None:
    mod = _load_script_module("check_integrity_mod", "scripts/check_integrity.py")

    diff = """\
diff --git a/src/romarionette/core/foo.py b/src/romarionette/core/foo.py
+++ b/src/romarionette/core/foo.py
@@ -1,0 +1,4 @@
+if os.environ.get("PYTEST_CURRENT_TEST"):
+    return "fake"
+except Exception:
+    pass
diff --git a/tests/core/test_foo.py b/tests/core/test_foo.py
+++ b/tests/core/test_foo.py
@@ -1,0 +1,2 @@
+@pytest.mark.skip(reason="broken")
+@pytest.mark.xfail
"""
    findings = mod.scan_diff_text(diff)
    rules = [f["rule"] for f in findings]
    assert "no-env-sniffing" in rules
    assert "no-silent-except" in rules
    assert rules.count("no-new-skip-xfail") == 2


def test_pre_tool_guard_denies_robot_leak_and_locks_tests(tmp_path: Path) -> None:
    guard = _load_script_module("pre_tool_guard_mod", "scripts/pre_tool_guard.py")

    deny_payload = {
        "toolCall": {
            "name": "edit_file",
            "args": {
                "Path": str(
                    tmp_path
                    / "examples"
                    / "warehouse_fleet_sample"
                    / "src"
                    / "robot_2"
                    / "dock_control"
                    / "dock_control_node.py"
                ),
                "Replacement": 'sub("/odom/chaos_slip")',
            },
        }
    }
    res_deny = guard.evaluate_hook(deny_payload, repo_root=tmp_path, lock_tests=False)
    assert res_deny["decision"] == "deny"

    lock_payload = {
        "toolCall": {
            "name": "edit_file",
            "args": {
                "Path": str(tmp_path / "tests" / "core" / "test_sample.py"),
                "Replacement": "assert True",
            },
        }
    }
    res_lock = guard.evaluate_hook(lock_payload, repo_root=tmp_path, lock_tests=True)
    assert res_lock["decision"] == "force_ask"

    allow_payload = {
        "toolCall": {
            "name": "edit_file",
            "args": {
                "Path": str(tmp_path / "src" / "romarionette" / "core" / "x.py"),
                "Replacement": "x = 1",
            },
        }
    }
    res_allow = guard.evaluate_hook(allow_payload, repo_root=tmp_path, lock_tests=True)
    assert res_allow["decision"] == "allow"
