"""Tests for static AST and ROS package boundary auditing."""

from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from romarionette.core.workspace.audit import (
    AuditViolation,
    audit_package_boundaries,
    audit_python_file,
    audit_sdf_collisions,
    audit_topic_drift,
    audit_workspace,
)
from romarionette.core.workspace.schema import (
    AuditConfig,
    MarionetteConfig,
    SubsystemConfig,
    TargetConfig,
)


def _make_config(
    *,
    forbid_wall_timers: bool = True,
    forbidden_imports: dict[str, list[str]] | None = None,
    forbid_sim_deps_in: list[str] | None = None,
    require_gated_debug_pubs: bool = True,
    subsystems: dict[str, SubsystemConfig] | None = None,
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
        subsystems=subsystems or {},
        audit=AuditConfig(
            forbid_wall_timers=forbid_wall_timers,
            forbidden_imports=forbidden_imports or {},
            forbid_sim_deps_in=forbid_sim_deps_in or [],
            require_gated_debug_pubs=require_gated_debug_pubs,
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


def test_tight_spin_loop_flags_unbounded_loops_and_allows_exits_or_waits(tmp_path: Path) -> None:
    spin_file = tmp_path / "spin_loops.py"
    spin_file.write_text(
        """def bad_plain() -> None:
    while True:
        step = 1

def bad_inner_break_only() -> None:
    while True:
        for _ in range(3):
            break

def bad_nested_def_return_only() -> None:
    while True:
        def helper() -> int:
            return 1
        _ = helper()

def good_break(cond: bool) -> None:
    while True:
        if cond:
            break

def good_return() -> int:
    while True:
        return 42

def good_yield():
    while True:
        yield 1

def good_wait_sim(sim) -> None:
    while True:
        sim.wait_sim(0.1)

def good_wait_until(sim) -> None:
    while True:
        sim.wait_until(lambda: True)

def good_spin_once(rclpy, node) -> None:
    while True:
        rclpy.spin_once(node)

def good_non_true_condition(running: bool) -> None:
    while running:
        pass
""",
        encoding="utf-8",
    )
    cfg = _make_config()

    violations = audit_python_file(spin_file, cfg)
    assert [(v.line, v.rule) for v in violations] == [
        (2, "tight-spin-loop"),
        (6, "tight-spin-loop"),
        (11, "tight-spin-loop"),
    ]


def test_ungated_debug_pub_flags_and_respects_gating_and_config(tmp_path: Path) -> None:
    pub_file = tmp_path / "debug_pubs.py"
    pub_file.write_text(
        """class DebugNode:
    def step(self, msg, enabled: bool) -> None:
        debug_pub.publish(msg)
        if enabled:
            self.DEBUG_marker_pub.publish(msg)
        if self.debug_pub.get_subscription_count() > 0:
            self.debug_pub.publish(msg)
            if enabled:
                self.debug_extra_pub.publish(msg)
        self.cmd_pub.publish(msg)
""",
        encoding="utf-8",
    )

    gated_cfg = _make_config(require_gated_debug_pubs=True)
    violations = audit_python_file(pub_file, gated_cfg)
    assert [(v.line, v.rule) for v in violations] == [
        (3, "ungated-debug-pub"),
        (5, "ungated-debug-pub"),
    ]

    ungated_cfg = _make_config(require_gated_debug_pubs=False)
    assert audit_python_file(pub_file, ungated_cfg) == []


def test_audit_sdf_collisions_flags_collision_mesh_and_handles_xml_errors(
    tmp_path: Path,
) -> None:
    sdf_bad = tmp_path / "src" / "sim" / "models" / "rover.sdf"
    urdf_ok = tmp_path / "src" / "robot" / "urdf" / "arm.urdf"
    xacro_bad = tmp_path / "src" / "robot" / "urdf" / "wheel.xacro"
    broken_sdf = tmp_path / "src" / "sim" / "models" / "broken.sdf"
    ignored_xml = tmp_path / "src" / "robot" / "config.xml"

    for path in (sdf_bad, urdf_ok, xacro_bad, broken_sdf, ignored_xml):
        path.parent.mkdir(parents=True, exist_ok=True)

    sdf_bad.write_text(
        """<sdf version="1.7">
  <model name="rover">
    <link name="base">
      <visual name="v"><geometry><mesh><uri>model://body.dae</uri></mesh></geometry></visual>
      <collision name="c"><geometry><mesh><uri>model://body.stl</uri></mesh></geometry></collision>
    </link>
  </model>
</sdf>
""",
        encoding="utf-8",
    )
    urdf_ok.write_text(
        """<robot name="arm">
  <link name="base">
    <visual><geometry><mesh filename="package://arm/body.dae"/></geometry></visual>
    <collision><geometry><box size="1 1 1"/></geometry></collision>
  </link>
</robot>
""",
        encoding="utf-8",
    )
    xacro_bad.write_text(
        """<robot xmlns:xacro="http://www.ros.org/wiki/xacro" name="wheel">
  <link name="w">
    <collision><geometry><mesh filename="package://wheel/w.stl"/></geometry></collision>
  </link>
</robot>
""",
        encoding="utf-8",
    )
    broken_sdf.write_text("<sdf><unclosed></sdf>", encoding="utf-8")
    ignored_xml.write_text("<collision><mesh/></collision>", encoding="utf-8")

    violations = audit_sdf_collisions(tmp_path)
    assert [(v.file, v.line, v.rule) for v in violations] == sorted(
        [
            (broken_sdf, 1, "xml-error"),
            (sdf_bad, 1, "sdf-collision-mesh"),
            (xacro_bad, 1, "sdf-collision-mesh"),
        ],
        key=lambda item: (str(item[0]), item[1], item[2]),
    )


def test_audit_topic_drift_checks_subsystem_package_sources(tmp_path: Path) -> None:
    nav_py = tmp_path / "src" / "robot" / "nav_pkg" / "nav_node.py"
    nav_pkg_xml = tmp_path / "src" / "robot" / "nav_pkg" / "package.xml"
    perc_cpp = tmp_path / "src" / "perc_pkg" / "detector.cpp"
    perc_yaml = tmp_path / "src" / "perc_pkg" / "config.yaml"
    unrelated_txt = tmp_path / "src" / "robot" / "nav_pkg" / "notes.txt"
    other_pkg_py = tmp_path / "src" / "other_pkg" / "other.py"

    for path in (nav_py, nav_pkg_xml, perc_cpp, perc_yaml, unrelated_txt, other_pkg_py):
        path.parent.mkdir(parents=True, exist_ok=True)

    nav_pkg_xml.write_text("<package format='3'><name>nav_pkg</name></package>\n", encoding="utf-8")
    nav_py.write_text("TOPIC = '/odom'\n", encoding="utf-8")
    unrelated_txt.write_text("/cmd_vel\n", encoding="utf-8")
    other_pkg_py.write_text("OTHER = '/cmd_vel'\n", encoding="utf-8")

    perc_cpp.write_text('const char* t = "/camera/image_raw";\n', encoding="utf-8")
    perc_yaml.write_text("output_topic: /detections\n", encoding="utf-8")

    cfg = _make_config(
        subsystems={
            "navigation": SubsystemConfig(
                packages=["nav_pkg"],
                inputs=["/odom"],
                outputs=["/cmd_vel"],
            ),
            "perception": SubsystemConfig(
                packages=["perc_pkg"],
                inputs=["/camera/image_raw"],
                outputs=["/detections", "/missing_debug"],
            ),
        }
    )

    violations = audit_topic_drift(tmp_path, cfg)
    manifest = tmp_path / "marionette.yaml"
    assert len(violations) == 2
    assert all(v.file == manifest and v.line == 1 and v.rule == "topic-drift" for v in violations)
    assert any("/cmd_vel" in v.message and "navigation" in v.message for v in violations)
    assert any("/missing_debug" in v.message and "perception" in v.message for v in violations)


def test_audit_workspace_includes_sdf_collisions_and_topic_drift(tmp_path: Path) -> None:
    sdf_file = tmp_path / "src" / "sim" / "world.sdf"
    sdf_file.parent.mkdir(parents=True)
    sdf_file.write_text(
        "<sdf><model><link><collision><geometry><mesh/></geometry></collision></link></model></sdf>\n",
        encoding="utf-8",
    )
    cfg = _make_config(
        subsystems={
            "nav": SubsystemConfig(packages=["nav_pkg"], inputs=["/odom"], outputs=[]),
        }
    )

    violations = audit_workspace(tmp_path, cfg)
    assert [(v.file, v.line, v.rule) for v in violations] == sorted(
        [
            (tmp_path / "marionette.yaml", 1, "topic-drift"),
            (sdf_file, 1, "sdf-collision-mesh"),
        ],
        key=lambda item: (str(item[0]), item[1], item[2]),
    )


def test_audit_flags_non_best_effort_sensor_subscription(tmp_path: Path) -> None:
    from romarionette.core.workspace.audit import audit_python_file
    from romarionette.core.workspace.schema import MarionetteConfig, TargetConfig

    cfg = MarionetteConfig(
        version=1,
        project="qos_demo",
        target=TargetConfig(
            profile="humble-fortress", ubuntu="22.04", ros_distro="humble", gazebo="fortress"
        ),
    )
    bad = tmp_path / "bad_sub.py"
    bad.write_text(
        'self.create_subscription(Image, "/camera/image_raw", self.cb, 10)\n',
        encoding="utf-8",
    )
    violations = audit_python_file(bad, cfg)
    assert any(v.rule == "sensor-qos-best-effort" for v in violations)

    good = tmp_path / "good_sub.py"
    good.write_text(
        'self.create_subscription(Image, "/camera/image_raw", self.cb, qos_profile_sensor_data)\n',
        encoding="utf-8",
    )
    assert not any(v.rule == "sensor-qos-best-effort" for v in audit_python_file(good, cfg))


def test_audit_idle_cpu_flags_breach() -> None:
    from romarionette.core.artifacts.profiler import TelemetrySample
    from romarionette.core.workspace.audit import audit_idle_cpu

    samples = [
        TelemetrySample(sim_time=1.0, wall_time=1.0, stage="IDLE", node_cpu_pct={"vision": 22.5}),
        TelemetrySample(sim_time=2.0, wall_time=2.0, stage="ACTIVE", node_cpu_pct={"vision": 85.0}),
    ]
    violations = audit_idle_cpu(samples, max_idle_cpu_pct=10.0)
    assert len(violations) == 1
    assert violations[0].rule == "idle-cpu-budget"


def test_audit_catches_chaos_leak_in_robot_bucket(tmp_path: Path) -> None:
    robot_file = tmp_path / "src" / "robot_1" / "ctrl" / "ctrl_node.py"
    robot_file.parent.mkdir(parents=True)
    robot_file.write_text(
        """from romarionette.core.sim.bridge import Pose

def drive(odom_is_slipped: bool = False) -> str:
    topic = "/odom/chaos_slip"
    return topic if odom_is_slipped else "/odom"
""",
        encoding="utf-8",
    )
    sim_file = tmp_path / "src" / "sim" / "sim_pkg" / "mux.py"
    sim_file.parent.mkdir(parents=True)
    sim_file.write_text('TOPIC = "/odom/chaos_slip"\n', encoding="utf-8")

    cfg = _make_config(forbid_sim_deps_in=["shared", "robot_1", "robot_2"])
    violations = audit_workspace(tmp_path, cfg)
    leak_violations = [v for v in violations if v.rule == "no-chaos-leak"]
    assert leak_violations
    assert all(v.file == robot_file for v in leak_violations)
    rules_msg = " ".join(v.message for v in leak_violations)
    assert "romarionette" in rules_msg
    assert "odom_is_slipped" in rules_msg
    assert "chaos" in rules_msg


def test_audit_catches_env_sniffing_and_silent_except(tmp_path: Path) -> None:
    node_file = tmp_path / "src" / "robot_1" / "pkg" / "node.py"
    node_file.parent.mkdir(parents=True)
    node_file.write_text(
        """import os

def helper() -> str:
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return "fake"
    try:
        return os.getenv("CI", "real")
    except Exception:
        pass
    try:
        return "ok"
    except:
        pass
    return "done"
""",
        encoding="utf-8",
    )
    cfg = _make_config(forbid_sim_deps_in=["robot_1"])
    violations = audit_workspace(tmp_path, cfg)
    by_rule = [(v.line, v.rule) for v in violations]
    assert (4, "no-env-sniffing") in by_rule
    assert (7, "no-env-sniffing") in by_rule
    assert (8, "no-silent-except") in by_rule
    assert (12, "no-silent-except") in by_rule
