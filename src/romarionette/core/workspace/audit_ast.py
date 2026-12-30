"""AST visitor and per-file Python audit rules for Marionette workspaces."""

import ast
from dataclasses import dataclass
from pathlib import Path

from romarionette.core.workspace.schema import MarionetteConfig

_WAIT_CALL_NAMES = frozenset({"wait_sim", "wait_until", "spin_once"})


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


__all__ = [
    "AuditViolation",
    "_PythonAuditVisitor",
    "_audit_unthrottled_callback_logs",
    "audit_python_file",
]
