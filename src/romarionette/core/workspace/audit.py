"""Static AST and ROS package boundary auditing for Marionette workspaces."""

import ast
import os
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

from romarionette.core.workspace.schema import MarionetteConfig

_SKIP_DIRS = frozenset({"__pycache__", "test", "tests"})
_DEPEND_TAGS = frozenset({"depend", "exec_depend", "build_depend", "buildtool_depend"})
_FORBIDDEN_SIM_DEP_PREFIXES = ("ros_gz_", "gazebo_", "sim_")
_WAIT_CALL_NAMES = frozenset({"wait_sim", "wait_until", "spin_once"})
_COLLISION_XML_SUFFIXES = frozenset({".sdf", ".urdf", ".xacro"})
_TOPIC_SEARCH_SUFFIXES = frozenset({".py", ".cpp", ".hpp", ".yaml"})
_ROBOT_CHAOS_LEAK_RE = re.compile(r"(chaos|odom_is_slipped|romarionette)", re.IGNORECASE)
_ENV_SNIFF_NAMES = frozenset({"PYTEST", "PYTEST_CURRENT_TEST", "CI", "MOCK", "UNITTEST"})


@dataclass(frozen=True, slots=True)
class AuditViolation:
    """A single static audit or package boundary violation."""

    file: Path
    line: int
    rule: str
    message: str

    def format(self) -> str:
        """Return a standard compiler-style diagnostic string."""
        return f"{self.file}:{self.line}: [{self.rule}] {self.message}"


def _matches_forbidden_package(imported: str, forbidden: list[str]) -> str | None:
    """Return the matching forbidden package prefix if ``imported`` matches one."""
    for pkg in forbidden:
        normalized = pkg.strip()
        if not normalized:
            continue
        if imported == normalized or imported.startswith(f"{normalized}."):
            return normalized
    return None


def _dotted_name(node: ast.AST) -> str | None:
    """Reconstruct a dotted attribute name such as ``datetime.datetime`` if static."""
    parts: list[str] = []
    current: ast.AST = node
    while isinstance(current, ast.Attribute):
        parts.append(current.attr)
        current = current.value
    if isinstance(current, ast.Name):
        parts.append(current.id)
        return ".".join(reversed(parts))
    return None


def _expr_mentions_get_subscription_count(expr: ast.expr) -> bool:
    """Return ``True`` if ``expr`` references ``get_subscription_count``."""
    for node in ast.walk(expr):
        if isinstance(node, ast.Attribute) and node.attr == "get_subscription_count":
            return True
        if isinstance(node, ast.Name) and node.id == "get_subscription_count":
            return True
    return False


def _while_body_has_exit_or_wait(body: list[ast.stmt]) -> bool:
    """Return ``True`` if a ``while True`` body contains an exit, yield, or sim-wait call."""
    stack: list[tuple[ast.AST, bool]] = [(stmt, False) for stmt in body]
    while stack:
        current, in_nested_loop = stack.pop()
        if isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            continue
        if isinstance(current, ast.Break) and not in_nested_loop:
            return True
        if isinstance(current, (ast.Return, ast.Yield, ast.YieldFrom)):
            return True
        if isinstance(current, ast.Call):
            func = current.func
            if isinstance(func, ast.Name) and func.id in _WAIT_CALL_NAMES:
                return True
            if isinstance(func, ast.Attribute) and func.attr in _WAIT_CALL_NAMES:
                return True
        next_nested = in_nested_loop or isinstance(current, (ast.For, ast.AsyncFor, ast.While))
        for child in ast.iter_child_nodes(current):
            stack.append((child, next_nested))
    return False


class _PythonAuditVisitor(ast.NodeVisitor):
    """AST visitor detecting wall-clock calls, spin loops, ungated debug pubs, and bad imports."""

    def __init__(
        self,
        path: Path,
        *,
        forbid_wall_timers: bool,
        forbidden_runtime_imports: list[str],
        require_gated_debug_pubs: bool,
    ) -> None:
        self.path = path
        self.forbid_wall_timers = forbid_wall_timers
        self.forbidden_runtime_imports = forbidden_runtime_imports
        self.require_gated_debug_pubs = require_gated_debug_pubs
        self.violations: list[AuditViolation] = []
        self._module_aliases: dict[str, str] = {}
        self._symbol_aliases: dict[str, str] = {}
        self._if_test_stack: list[ast.expr] = []

    def _add(self, line: int, rule: str, message: str) -> None:
        self.violations.append(
            AuditViolation(file=self.path, line=line, rule=rule, message=message)
        )

    def _visit_scoped_def(self, node: ast.AST) -> None:
        saved_stack = self._if_test_stack
        self._if_test_stack = []
        try:
            self.generic_visit(node)
        finally:
            self._if_test_stack = saved_stack

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._visit_scoped_def(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._visit_scoped_def(node)

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self._visit_scoped_def(node)

    def visit_If(self, node: ast.If) -> None:
        self.visit(node.test)
        self._if_test_stack.append(node.test)
        try:
            for stmt in node.body:
                self.visit(stmt)
        finally:
            self._if_test_stack.pop()
        for stmt in node.orelse:
            self.visit(stmt)

    def visit_While(self, node: ast.While) -> None:
        if (
            isinstance(node.test, ast.Constant)
            and node.test.value is True
            and not _while_body_has_exit_or_wait(node.body)
        ):
            self._add(
                node.lineno,
                "tight-spin-loop",
                (
                    "Unbounded 'while True:' loop without break, return, yield, "
                    "or sim-wait call (wait_sim/wait_until/spin_once)."
                ),
            )
        self.generic_visit(node)

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            local_name = alias.asname or alias.name.split(".", 1)[0]
            if alias.name in {"time", "datetime"}:
                self._module_aliases[local_name] = alias.name
            matched = _matches_forbidden_package(alias.name, self.forbidden_runtime_imports)
            if matched is not None:
                self._add(
                    node.lineno,
                    "forbidden-import",
                    f"Forbidden runtime import '{alias.name}' (matches '{matched}').",
                )
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        if node.level == 0 and node.module is not None:
            for alias in node.names:
                local_name = alias.asname or alias.name
                self._symbol_aliases[local_name] = f"{node.module}.{alias.name}"
            matched = _matches_forbidden_package(node.module, self.forbidden_runtime_imports)
            if matched is not None:
                self._add(
                    node.lineno,
                    "forbidden-import",
                    f"Forbidden runtime import from '{node.module}' (matches '{matched}').",
                )
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        if self.forbid_wall_timers:
            self._check_wall_clock_call(node)
        if self.require_gated_debug_pubs:
            self._check_debug_publish_call(node)
        self._check_sensor_subscription_qos(node)
        self.generic_visit(node)

    def _check_sensor_subscription_qos(self, node: ast.Call) -> None:
        func = node.func
        if not isinstance(func, ast.Attribute) or func.attr != "create_subscription":
            return
        if len(node.args) < 4:
            return
        topic_node = node.args[1]
        if not isinstance(topic_node, ast.Constant) or not isinstance(topic_node.value, str):
            return
        topic = topic_node.value
        sensor_prefixes = ("/camera", "/image", "/scan", "/imu", "/points")
        if not topic.startswith(sensor_prefixes):
            return
        qos_source = ast.unparse(node.args[3])
        if (
            "BEST_EFFORT" in qos_source
            or "qos_profile_sensor_data" in qos_source
            or "sensor_data" in qos_source.lower()
        ):
            return
        self._add(
            node.lineno,
            "sensor-qos-best-effort",
            (
                f"High-rate sensor subscription '{topic}' should use BEST_EFFORT QoS "
                "(e.g. qos_profile_sensor_data)."
            ),
        )

    def _check_debug_publish_call(self, node: ast.Call) -> None:
        func = node.func
        if not isinstance(func, ast.Attribute) or func.attr != "publish":
            return
        target_name = _dotted_name(func.value)
        if target_name is None or "debug" not in target_name.lower():
            return
        if any(_expr_mentions_get_subscription_count(test) for test in self._if_test_stack):
            return
        self._add(
            node.lineno,
            "ungated-debug-pub",
            (
                f"Ungated debug publish '{target_name}.publish()'; "
                "gate with get_subscription_count() > 0."
            ),
        )

    def _check_wall_clock_call(self, node: ast.Call) -> None:
        func = node.func
        if isinstance(func, ast.Attribute):
            if func.attr == "create_wall_timer":
                self._add(
                    node.lineno,
                    "wall-clock/sleep",
                    "Forbidden wall-timer call '*.create_wall_timer()'; use sim-time timers.",
                )
                return

            dotted_target = _dotted_name(func.value)
            if func.attr == "sleep" and dotted_target is not None:
                resolved_target = self._module_aliases.get(dotted_target, dotted_target)
                if resolved_target == "time":
                    self._add(
                        node.lineno,
                        "wall-clock/sleep",
                        "Forbidden wall-clock call 'time.sleep()'; use /clock sim-time.",
                    )
                    return

            if func.attr == "now" and dotted_target is not None:
                resolved_target = self._symbol_aliases.get(
                    dotted_target, self._module_aliases.get(dotted_target, dotted_target)
                )
                if resolved_target in {"datetime", "datetime.datetime"}:
                    self._add(
                        node.lineno,
                        "wall-clock/sleep",
                        "Forbidden wall-clock call 'datetime.now()'; use /clock sim-time.",
                    )
                    return

        elif isinstance(func, ast.Name):
            resolved_symbol = self._symbol_aliases.get(func.id)
            if resolved_symbol == "time.sleep":
                self._add(
                    node.lineno,
                    "wall-clock/sleep",
                    "Forbidden wall-clock call 'time.sleep()'; use /clock sim-time.",
                )


def audit_python_file(path: Path, config: MarionetteConfig) -> list[AuditViolation]:
    """Audit a single Python source file using AST inspection."""
    source = path.read_text(encoding="utf-8")
    try:
        tree = ast.parse(source, filename=str(path))
    except SyntaxError as exc:
        line = exc.lineno if exc.lineno is not None and exc.lineno >= 1 else 1
        return [
            AuditViolation(
                file=path,
                line=line,
                rule="syntax-error",
                message=f"Could not parse Python file: {exc.msg}.",
            )
        ]

    visitor = _PythonAuditVisitor(
        path,
        forbid_wall_timers=config.audit.forbid_wall_timers,
        forbidden_runtime_imports=config.audit.forbidden_imports.get("runtime", []),
        require_gated_debug_pubs=config.audit.require_gated_debug_pubs,
    )
    visitor.visit(tree)
    return visitor.violations


def audit_package_boundaries(
    workspace_root: Path, config: MarionetteConfig
) -> list[AuditViolation]:
    """Check ROS ``package.xml`` files in forbidden buckets for simulation dependencies."""
    violations: list[AuditViolation] = []
    src_dir = workspace_root / "src"

    for bucket in config.audit.forbid_sim_deps_in:
        bucket_dir = src_dir / bucket
        if not bucket_dir.is_dir():
            continue
        for pkg_xml in sorted(bucket_dir.rglob("package.xml")):
            if not pkg_xml.is_file():
                continue
            try:
                root = ET.parse(pkg_xml).getroot()
            except ET.ParseError as exc:
                violations.append(
                    AuditViolation(
                        file=pkg_xml,
                        line=1,
                        rule="xml-error",
                        message=f"Failed to parse package.xml: {exc}.",
                    )
                )
                continue

            for elem in root.iter():
                tag_name = elem.tag.rsplit("}", 1)[-1]
                if tag_name not in _DEPEND_TAGS:
                    continue
                dep_name = (elem.text or "").strip()
                if dep_name.startswith(_FORBIDDEN_SIM_DEP_PREFIXES):
                    violations.append(
                        AuditViolation(
                            file=pkg_xml,
                            line=1,
                            rule="package-boundary",
                            message=(
                                f"Forbidden sim dependency '{dep_name}' in "
                                f"<{tag_name}> under bucket '{bucket}'."
                            ),
                        )
                    )

    return violations


def _iter_workspace_python_files(src_dir: Path) -> list[Path]:
    """Collect ``.py`` files under ``src_dir`` while skipping cache and test directories."""
    if not src_dir.is_dir():
        return []
    collected: list[Path] = []
    for root, dirnames, filenames in os.walk(src_dir):
        dirnames[:] = sorted(d for d in dirnames if d not in _SKIP_DIRS)
        root_path = Path(root)
        for filename in sorted(filenames):
            if filename.endswith(".py"):
                collected.append(root_path / filename)
    return collected


def _xml_local_tag(tag: str) -> str:
    """Strip any XML namespace prefix from ``tag``."""
    return tag.rsplit("}", 1)[-1]


def audit_sdf_collisions(workspace_root: Path) -> list[AuditViolation]:
    """Scan ``.sdf``, ``.urdf``, and ``.xacro`` files under ``src/`` for collision meshes."""
    src_dir = workspace_root / "src"
    if not src_dir.is_dir():
        return []

    violations: list[AuditViolation] = []
    xml_files = sorted(
        p for p in src_dir.rglob("*") if p.is_file() and p.suffix.lower() in _COLLISION_XML_SUFFIXES
    )

    for xml_path in xml_files:
        try:
            root = ET.parse(xml_path).getroot()
        except ET.ParseError as exc:
            violations.append(
                AuditViolation(
                    file=xml_path,
                    line=1,
                    rule="xml-error",
                    message=f"Failed to parse XML file: {exc}.",
                )
            )
            continue

        stack: list[tuple[ET.Element, bool]] = [(root, False)]
        while stack:
            elem, in_collision = stack.pop()
            tag = _xml_local_tag(elem.tag)
            if tag == "mesh" and in_collision:
                violations.append(
                    AuditViolation(
                        file=xml_path,
                        line=1,
                        rule="sdf-collision-mesh",
                        message=(
                            "Collision geometry uses <mesh>; prefer primitive shapes "
                            "(<box>, <cylinder>, <sphere>)."
                        ),
                    )
                )
            next_in_collision = in_collision or (tag == "collision")
            for child in reversed(list(elem)):
                stack.append((child, next_in_collision))

    return violations


def _resolve_package_dirs(src_dir: Path, package_name: str) -> list[Path]:
    """Locate directories under ``src_dir`` belonging to ``package_name``."""
    if not src_dir.is_dir():
        return []

    found: dict[Path, None] = {}
    direct = src_dir / package_name
    if direct.is_dir():
        found[direct] = None

    for pkg_xml in sorted(src_dir.rglob("package.xml")):
        if pkg_xml.is_file() and pkg_xml.parent.name == package_name:
            found[pkg_xml.parent] = None

    if not found and "/" not in package_name and "\\" not in package_name:
        for bucket_child in sorted(src_dir.glob(f"*/{package_name}")):
            if bucket_child.is_dir():
                found[bucket_child] = None

    return list(found)


def _iter_subsystem_topic_files(src_dir: Path, packages: list[str]) -> list[Path]:
    """Collect ``.py``, ``.cpp``, ``.hpp``, and ``.yaml`` files under ``packages``."""
    files: dict[Path, None] = {}
    for pkg in packages:
        for pkg_dir in _resolve_package_dirs(src_dir, pkg):
            for candidate in sorted(pkg_dir.rglob("*")):
                if candidate.is_file() and candidate.suffix.lower() in _TOPIC_SEARCH_SUFFIXES:
                    files[candidate] = None
    return list(files)


def audit_topic_drift(workspace_root: Path, config: MarionetteConfig) -> list[AuditViolation]:
    """Check that subsystem ``inputs`` and ``outputs`` appear in their package source files."""
    if not config.subsystems:
        return []

    src_dir = workspace_root / "src"
    manifest_path = workspace_root / "marionette.yaml"
    violations: list[AuditViolation] = []

    for subsystem_name, subsystem in config.subsystems.items():
        declared_topics = list(dict.fromkeys([*subsystem.inputs, *subsystem.outputs]))
        if not declared_topics:
            continue

        source_files = _iter_subsystem_topic_files(src_dir, subsystem.packages)
        contents = [
            source_file.read_text(encoding="utf-8", errors="replace")
            for source_file in source_files
        ]

        for topic in declared_topics:
            if not topic:
                continue
            if any(topic in text for text in contents):
                continue
            violations.append(
                AuditViolation(
                    file=manifest_path,
                    line=1,
                    rule="topic-drift",
                    message=(
                        f"Declared topic '{topic}' for subsystem '{subsystem_name}' "
                        "not found in package sources."
                    ),
                )
            )

    return violations


def audit_idle_cpu(
    samples: list[object],
    max_idle_cpu_pct: float = 10.0,
) -> list[AuditViolation]:
    """Flag telemetry samples where a node exceeds ``max_idle_cpu_pct`` during IDLE stage."""
    violations: list[AuditViolation] = []
    for sample in samples:
        stage = getattr(sample, "stage", "")
        if str(stage).upper() != "IDLE":
            continue
        sim_time = getattr(sample, "sim_time", 0.0)
        node_cpu_pct = getattr(sample, "node_cpu_pct", {}) or {}
        for node_name, cpu_pct in node_cpu_pct.items():
            if float(cpu_pct) > max_idle_cpu_pct:
                violations.append(
                    AuditViolation(
                        file=Path(f"node:{node_name}"),
                        line=0,
                        rule="idle-cpu-budget",
                        message=(
                            f"Node '{node_name}' used {cpu_pct:.1f}% CPU during IDLE "
                            f"at sim_time={sim_time} (limit {max_idle_cpu_pct:.1f}%)."
                        ),
                    )
                )
    return violations


def audit_workspace(
    workspace_root: Path,
    config: MarionetteConfig,
    *,
    paths: list[Path] | None = None,
    changed_only: bool = False,
) -> list[AuditViolation]:
    """Audit workspace files, package boundaries, SDF collisions, and topic drift."""
    violations: list[AuditViolation] = []

    if paths is not None:
        python_files: list[Path] = []
        for raw_path in paths:
            candidate = (
                raw_path
                if raw_path.is_absolute() or raw_path.exists()
                else workspace_root / raw_path
            )
            if candidate.suffix == ".py" and candidate.is_file():
                python_files.append(candidate)
    elif changed_only:
        from romarionette.core.testing.runner import detect_changed_packages

        changed_pkgs = set(detect_changed_packages(workspace_root))
        python_files = [
            py_file
            for py_file in _iter_workspace_python_files(workspace_root / "src")
            if any(part in changed_pkgs for part in py_file.parts)
        ]
    else:
        python_files = _iter_workspace_python_files(workspace_root / "src")
        violations.extend(audit_package_boundaries(workspace_root, config))
        violations.extend(audit_sdf_collisions(workspace_root))
        violations.extend(audit_topic_drift(workspace_root, config))
        from romarionette.core.hardware.isolation import audit_robot_isolation

        for file_path, rule, message in audit_robot_isolation(workspace_root, config):
            violations.append(
                AuditViolation(file=file_path, line=0, rule=rule, message=message)
            )

    for py_file in python_files:
        violations.extend(audit_python_file(py_file, config))
        violations.extend(audit_test_integrity(py_file, workspace_root, config))
        try:
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        except (OSError, SyntaxError):
            continue
        violations.extend(_audit_unthrottled_callback_logs(py_file, tree))

    violations.sort(key=lambda v: (str(v.file), v.line, v.rule))
    return violations


def _is_in_forbidden_bucket(path: Path, workspace_root: Path, config: MarionetteConfig) -> bool:
    """Return True if ``path`` resides under ``src/<bucket>/`` for a forbidden bucket."""
    if not config.audit.forbid_sim_deps_in:
        return False
    try:
        rel = path.resolve().relative_to((workspace_root / "src").resolve())
    except ValueError:
        return False
    return bool(rel.parts) and rel.parts[0] in config.audit.forbid_sim_deps_in


def _is_silent_pass_body(body: list[ast.stmt]) -> bool:
    """Return True if an exception handler body is strictly ``pass``."""
    return len(body) == 1 and isinstance(body[0], ast.Pass)


def _is_broad_exception_handler(handler: ast.ExceptHandler) -> bool:
    """Return True for bare ``except:`` or ``except Exception:`` / ``BaseException``."""
    if handler.type is None:
        return True
    return isinstance(handler.type, ast.Name) and handler.type.id in {
        "Exception",
        "BaseException",
    }


def audit_test_integrity(
    path: Path,
    workspace_root: Path,
    config: MarionetteConfig,
) -> list[AuditViolation]:
    """Flag chaos leaks in robot buckets, env sniffing, and silent broad except blocks."""
    try:
        source = path.read_text(encoding="utf-8")
    except OSError:
        return []

    violations: list[AuditViolation] = []

    if _is_in_forbidden_bucket(path, workspace_root, config):
        for lineno, line in enumerate(source.splitlines(), start=1):
            stripped = line.strip()
            if stripped.startswith("#"):
                continue
            match = _ROBOT_CHAOS_LEAK_RE.search(line)
            if match is not None:
                token = match.group(1)
                violations.append(
                    AuditViolation(
                        file=path,
                        line=lineno,
                        rule="no-chaos-leak",
                        message=(
                            f"Robot package code must not reference '{token}' "
                            "(keep robot nodes blind to chaos/test harnesses)."
                        ),
                    )
                )

    try:
        tree = ast.parse(source, filename=str(path))
    except SyntaxError:
        return violations

    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            dotted = _dotted_name(node.func)
            if dotted in {"os.getenv", "os.environ.get"} and node.args:
                arg0 = node.args[0]
                if isinstance(arg0, ast.Constant) and arg0.value in _ENV_SNIFF_NAMES:
                    violations.append(
                        AuditViolation(
                            file=path,
                            line=node.lineno,
                            rule="no-env-sniffing",
                            message=(
                                f"Production code must not branch on test/CI env var "
                                f"'{arg0.value}'."
                            ),
                        )
                    )
        elif isinstance(node, ast.Subscript):
            dotted = _dotted_name(node.value)
            sl = node.slice
            if (
                dotted == "os.environ"
                and isinstance(sl, ast.Constant)
                and sl.value in _ENV_SNIFF_NAMES
            ):
                violations.append(
                    AuditViolation(
                        file=path,
                        line=node.lineno,
                        rule="no-env-sniffing",
                        message=(
                            f"Production code must not branch on test/CI env var '{sl.value}'."
                        ),
                    )
                )
        elif (
            isinstance(node, ast.ExceptHandler)
            and _is_broad_exception_handler(node)
            and _is_silent_pass_body(node.body)
        ):
            violations.append(
                AuditViolation(
                    file=path,
                    line=node.lineno,
                    rule="no-silent-except",
                    message=(
                        "Broad 'except: pass' swallows failures silently; "
                        "handle specific exceptions or re-raise."
                    ),
                )
            )

    return violations


def _audit_unthrottled_callback_logs(path: Path, tree: ast.AST) -> list[AuditViolation]:
    """Flag unthrottled ``get_logger().info/warn/warning/debug`` inside ROS callbacks."""
    callback_names: set[str] = set()
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in {"create_subscription", "create_timer"}
        ):
            idx = 2 if node.func.attr == "create_subscription" else 1
            if len(node.args) > idx:
                cb = node.args[idx]
                if isinstance(cb, ast.Attribute):
                    callback_names.add(cb.attr)
                elif isinstance(cb, ast.Name):
                    callback_names.add(cb.id)

    if not callback_names:
        return []

    violations: list[AuditViolation] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name in callback_names:
            for sub in ast.walk(node):
                if not isinstance(sub, ast.Call) or not isinstance(sub.func, ast.Attribute):
                    continue
                if sub.func.attr not in {"info", "warn", "warning", "debug"}:
                    continue
                val = sub.func.value
                if (
                    isinstance(val, ast.Call)
                    and isinstance(val.func, ast.Attribute)
                    and val.func.attr == "get_logger"
                ):
                    kw_names = {kw.arg for kw in sub.keywords if kw.arg}
                    if "throttle_duration_sec" in kw_names or "once" in kw_names:
                        continue
                    violations.append(
                        AuditViolation(
                            file=path,
                            line=sub.lineno,
                            rule="unthrottled_callback_log",
                            message=(
                                f"Unthrottled get_logger().{sub.func.attr}() in callback "
                                f"'{node.name}'; add throttle_duration_sec=... or once=True."
                            ),
                        )
                    )
    return violations


def audit_client_workspace(
    workspace_root: Path,
    client_config: object,
) -> list[AuditViolation]:
    """Audit a Client PWA workspace for generated TS freshness, manifest, and safety hooks."""
    from romarionette.core.workspace.codegen import check_client_generated_freshness

    violations: list[AuditViolation] = []
    lang = getattr(client_config, "language", "python")
    if lang == "typescript":
        manifest_candidates = [
            workspace_root / "public" / "manifest.webmanifest",
            workspace_root / getattr(client_config, "dist_dir", "dist") / "manifest.webmanifest",
        ]
        if not any(p.is_file() for p in manifest_candidates):
            violations.append(
                AuditViolation(
                    file=manifest_candidates[0],
                    line=1,
                    rule="client-manifest-missing",
                    message="PWA manifest.webmanifest is missing from public/ or dist_dir.",
                )
            )

        entry_candidates = [
            workspace_root / "src" / "main.ts",
            workspace_root / getattr(client_config, "dist_dir", "dist") / "app.js",
        ]
        entry_file = next((p for p in entry_candidates if p.is_file()), None)
        if entry_file is not None:
            text = entry_file.read_text(encoding="utf-8", errors="ignore")
            if "visibilitychange" not in text or "blur" not in text:
                violations.append(
                    AuditViolation(
                        file=entry_file,
                        line=1,
                        rule="client-safety-stop-missing",
                        message=(
                            f"Client {entry_file.name} must bind 'blur' and 'visibilitychange' "
                            "to zero velocity."
                        ),
                    )
                )

    try:
        fresh = check_client_generated_freshness(client_config, workspace_root)  # type: ignore[arg-type]
    except (FileNotFoundError, ValueError):
        fresh = False
    if not fresh:
        gen_dir = workspace_root / getattr(client_config, "generated_dir", "src/generated")
        violations.append(
            AuditViolation(
                file=gen_dir / "marionette.contract.json",
                line=1,
                rule="client-codegen-stale",
                message="Generated client contract is missing or stale vs contract_source.",
            )
        )
    return violations


__all__ = [
    "AuditViolation",
    "audit_client_workspace",
    "audit_idle_cpu",
    "audit_package_boundaries",
    "audit_python_file",
    "audit_sdf_collisions",
    "audit_test_integrity",
    "audit_topic_drift",
    "audit_workspace",
]
