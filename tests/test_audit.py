"""Tests for static AST and ROS package boundary auditing."""

from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from romarionette.core.audit import (
    AuditViolation,
    audit_package_boundaries,
    audit_python_file,
    audit_workspace,
)
from romarionette.core.schema import AuditConfig, MarionetteConfig, TargetConfig


def _make_config(
    *,
    forbid_wall_timers: bool = True,
    forbidden_imports: dict[str, list[str]] | None = None,
    forbid_sim_deps_in: list[str] | None = None,
) -> MarionetteConfig:
    return MarionetteConfig(
        version=1,
        project="test-rover",
        target=TargetConfig(
            profile="humble-fortress",
            ubuntu="22.04",
            ros_distro="humble",
            gazebo="fortress",
        ),
        audit=AuditConfig(
            forbid_wall_timers=forbid_wall_timers,
            forbidden_imports=forbidden_imports or {},
            forbid_sim_deps_in=forbid_sim_deps_in or [],
        ),
    )


def test_audit_violation_format_and_frozen(tmp_path: Path) -> None:
    target = tmp_path / "node.py"
    violation = AuditViolation(
        file=target,
        line=42,
        rule="wall-clock/sleep",
        message="Forbidden wall-clock call 'time.sleep()'.",
    )
    assert (
        violation.format()
        == f"{target}:42: [wall-clock/sleep] Forbidden wall-clock call 'time.sleep()'."
    )

    with pytest.raises(FrozenInstanceError):
        violation.line = 99  # type: ignore[misc]


def test_clean_python_file_passes_with_zero_violations(tmp_path: Path) -> None:
    clean_file = tmp_path / "clean_node.py"
    clean_file.write_text(
        '''"""Node using sim-time only."""

import math
from pathlib import Path


def step(dt_sim: float) -> float:
    # time.sleep(1.0) in a comment must not be flagged
    doc = "datetime.now() and self.create_wall_timer() in string"
    _ = doc
    return math.sin(dt_sim)
''',
        encoding="utf-8",
    )
    cfg = _make_config(
        forbid_wall_timers=True,
        forbidden_imports={"runtime": ["torch", "ultralytics"]},
    )

    assert audit_python_file(clean_file, cfg) == []


def test_wall_clock_calls_trigger_with_exact_line_numbers(tmp_path: Path) -> None:
    bad_file = tmp_path / "timers.py"
    bad_file.write_text(
        """import time
from datetime import datetime

class MyNode:
    def run(self) -> None:
        time.sleep(0.5)
        now = datetime.now()
        self.create_wall_timer(0.1, self.run)
        _ = now
""",
        encoding="utf-8",
    )
    cfg = _make_config(forbid_wall_timers=True)

    violations = audit_python_file(bad_file, cfg)
    assert [(v.line, v.rule) for v in violations] == [
        (6, "wall-clock/sleep"),
        (7, "wall-clock/sleep"),
        (8, "wall-clock/sleep"),
    ]


def test_forbid_wall_timers_false_disables_wall_clock_rule(tmp_path: Path) -> None:
    file_path = tmp_path / "timers_allowed.py"
    file_path.write_text(
        """import time
from datetime import datetime

def f(node):
    time.sleep(0.1)
    datetime.now()
    node.create_wall_timer(1.0, lambda: None)
""",
        encoding="utf-8",
    )
    cfg = _make_config(forbid_wall_timers=False)

    assert audit_python_file(file_path, cfg) == []


def test_forbidden_imports_flagged(tmp_path: Path) -> None:
    file_path = tmp_path / "runtime_node.py"
    file_path.write_text(
        """import os
import torch
import torch.nn as nn
import torchvision
from ultralytics import YOLO
from .local_mod import helper
""",
        encoding="utf-8",
    )
    cfg = _make_config(forbidden_imports={"runtime": ["torch", "ultralytics"]})

    violations = audit_python_file(file_path, cfg)
    assert [(v.line, v.rule) for v in violations] == [
        (2, "forbidden-import"),
        (3, "forbidden-import"),
        (5, "forbidden-import"),
    ]


def test_syntax_error_emits_violation_gracefully(tmp_path: Path) -> None:
    broken_file = tmp_path / "broken.py"
    broken_file.write_text("def broken(:\n    pass\n", encoding="utf-8")
    cfg = _make_config()

    violations = audit_python_file(broken_file, cfg)
    assert len(violations) == 1
    assert violations[0].file == broken_file
    assert violations[0].line >= 1
    assert violations[0].rule == "syntax-error"


def test_package_boundary_flags_shared_and_allows_sim(tmp_path: Path) -> None:
    shared_pkg = tmp_path / "src" / "shared" / "my_pkg" / "package.xml"
    shared_pkg.parent.mkdir(parents=True)
    shared_pkg.write_text(
        """<?xml version="1.0"?>
<package format="3">
  <name>my_pkg</name>
  <depend>rclpy</depend>
  <exec_depend>ros_gz_sim</exec_depend>
  <build_depend>gazebo_msgs</build_depend>
  <buildtool_depend>sim_tools</buildtool_depend>
</package>
""",
        encoding="utf-8",
    )

    sim_pkg = tmp_path / "src" / "sim" / "my_sim" / "package.xml"
    sim_pkg.parent.mkdir(parents=True)
    sim_pkg.write_text(
        """<?xml version="1.0"?>
<package format="3">
  <name>my_sim</name>
  <exec_depend>ros_gz_sim</exec_depend>
</package>
""",
        encoding="utf-8",
    )

    cfg = _make_config(forbid_sim_deps_in=["shared", "robot", "common"])
    violations = audit_package_boundaries(tmp_path, cfg)

    assert len(violations) == 3
    assert all(v.file == shared_pkg for v in violations)
    assert all(v.line == 1 for v in violations)
    assert any("ros_gz_sim" in v.message for v in violations)
    assert any("gazebo_msgs" in v.message for v in violations)
    assert any("sim_tools" in v.message for v in violations)


def test_audit_workspace_scans_src_skips_ignored_dirs_and_sorts(tmp_path: Path) -> None:
    node_b = tmp_path / "src" / "robot" / "b_pkg" / "node_b.py"
    node_a = tmp_path / "src" / "robot" / "a_pkg" / "node_a.py"
    ignored_test = tmp_path / "src" / "robot" / "a_pkg" / "test" / "test_node.py"
    ignored_tests = tmp_path / "src" / "robot" / "a_pkg" / "tests" / "helper.py"
    ignored_cache = tmp_path / "src" / "robot" / "a_pkg" / "__pycache__" / "cached.py"
    shared_pkg = tmp_path / "src" / "shared" / "common_pkg" / "package.xml"

    for path in (node_a, node_b, ignored_test, ignored_tests, ignored_cache, shared_pkg):
        path.parent.mkdir(parents=True, exist_ok=True)

    node_b.write_text("import time\ntime.sleep(1)\n", encoding="utf-8")
    node_a.write_text("import torch\n", encoding="utf-8")
    ignored_test.write_text("import time\ntime.sleep(1)\n", encoding="utf-8")
    ignored_tests.write_text("import torch\n", encoding="utf-8")
    ignored_cache.write_text("import torch\n", encoding="utf-8")
    shared_pkg.write_text(
        "<package format='3'><name>common_pkg</name><depend>ros_gz_bridge</depend></package>\n",
        encoding="utf-8",
    )

    cfg = _make_config(
        forbid_wall_timers=True,
        forbidden_imports={"runtime": ["torch"]},
        forbid_sim_deps_in=["shared"],
    )

    violations = audit_workspace(tmp_path, cfg)
    assert [(v.file, v.line, v.rule) for v in violations] == sorted(
        [
            (node_a, 1, "forbidden-import"),
            (node_b, 2, "wall-clock/sleep"),
            (shared_pkg, 1, "package-boundary"),
        ],
        key=lambda item: (str(item[0]), item[1], item[2]),
    )


def test_audit_workspace_with_explicit_paths_scopes_only_those_py_files(tmp_path: Path) -> None:
    target_py = tmp_path / "src" / "robot" / "target.py"
    other_py = tmp_path / "src" / "robot" / "other.py"
    shared_pkg = tmp_path / "src" / "shared" / "pkg" / "package.xml"
    for path in (target_py, other_py, shared_pkg):
        path.parent.mkdir(parents=True, exist_ok=True)

    target_py.write_text("import time\ntime.sleep(1)\n", encoding="utf-8")
    other_py.write_text("import torch\n", encoding="utf-8")
    shared_pkg.write_text(
        "<package format='3'><name>pkg</name><depend>ros_gz_sim</depend></package>\n",
        encoding="utf-8",
    )

    cfg = _make_config(
        forbid_wall_timers=True,
        forbidden_imports={"runtime": ["torch"]},
        forbid_sim_deps_in=["shared"],
    )

    violations = audit_workspace(tmp_path, cfg, paths=[target_py, shared_pkg])
    assert len(violations) == 1
    assert violations[0].file == target_py
    assert violations[0].rule == "wall-clock/sleep"
