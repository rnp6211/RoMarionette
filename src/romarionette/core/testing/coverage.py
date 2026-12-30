"""Static AST contract coverage scanning and verification against manifest specs."""

import ast
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from romarionette.core.workspace.schema import (
    DEFAULT_PRIORITY,
    MarionetteConfig,
    parse_priority,
)

TIER_ORDER: dict[int | str, int] = {"unit": 0, 1: 1, 2: 2, 3: 3, "hil": 4}

_COVER_DECORATOR_NAMES: frozenset[tuple[str, ...]] = frozenset(
    {
        ("marionette_covers",),
        ("marionette", "covers"),
        ("pytest", "mark", "marionette_covers"),
    }
)
_PARAM_NAMES: tuple[str, ...] = ("subsystem", "contract", "tier", "priority", "wave", "stage")
_REQUIRED_PARAMS: tuple[str, ...] = ("subsystem", "contract")


@dataclass(frozen=True, slots=True)
class CoverageEntry:
    """A statically discovered ``@covers`` contract annotation on a test function."""

    subsystem: str
    contract: str
    tier: int | str | None
    priority: int | None
    file: Path
    line: int
    wave: str | None = None
    stage: str | None = None


@dataclass(frozen=True, slots=True)
class CoverageGap:
    """A missing or over-tiered contract detected during coverage verification."""

    subsystem: str
    contract: str
    reason: str
    required_tier: int | str
    found_tiers: list[int | str]


def _get_dotted_name(node: ast.AST) -> tuple[str, ...] | None:
    """Resolve an attribute/name AST chain into a tuple of identifiers."""
    if isinstance(node, ast.Name):
        return (node.id,)
    if isinstance(node, ast.Attribute):
        prefix = _get_dotted_name(node.value)
        if prefix is not None:
            return (*prefix, node.attr)
    return None


def _eval_literal(node: ast.AST, file_path: Path, line: int) -> Any:
    """Safely evaluate a static AST literal without executing module code."""
    try:
        return ast.literal_eval(node)
    except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError) as exc:
        raise ValueError(
            f"Coverage decorator argument must be a static literal at {file_path}:{line}"
        ) from exc


def _parse_covers_call(call: ast.Call, file_path: Path) -> CoverageEntry:
    """Extract and validate a ``CoverageEntry`` from a coverage decorator AST call."""
    bound: dict[str, Any] = {}
    for idx, arg_node in enumerate(call.args):
        if idx >= len(_PARAM_NAMES):
            raise ValueError(
                f"Too many positional arguments in coverage decorator at {file_path}:{call.lineno}"
            )
        if isinstance(arg_node, ast.Starred):
            raise ValueError(  # noqa: TRY004
                f"Starred arguments are not supported in coverage decorator at "
                f"{file_path}:{call.lineno}"
            )
        bound[_PARAM_NAMES[idx]] = _eval_literal(arg_node, file_path, call.lineno)

    for kw in call.keywords:
        if kw.arg is None:
            raise ValueError(
                f"**kwargs is not supported in coverage decorator at {file_path}:{call.lineno}"
            )
        if kw.arg not in _PARAM_NAMES:
            raise ValueError(
                f"Unexpected keyword argument {kw.arg!r} in coverage decorator at "
                f"{file_path}:{call.lineno}"
            )
        if kw.arg in bound:
            raise ValueError(
                f"Multiple values for argument {kw.arg!r} in coverage decorator at "
                f"{file_path}:{call.lineno}"
            )
        bound[kw.arg] = _eval_literal(kw.value, file_path, call.lineno)

    for required in _REQUIRED_PARAMS:
        if required not in bound:
            raise ValueError(
                f"Missing required argument {required!r} in coverage decorator at "
                f"{file_path}:{call.lineno}"
            )

    subsystem = bound["subsystem"]
    contract = bound["contract"]
    tier = bound.get("tier")
    raw_priority = bound.get("priority", DEFAULT_PRIORITY)
    wave = bound.get("wave")
    stage = bound.get("stage")

    if not isinstance(subsystem, str):
        raise TypeError(
            f"Invalid subsystem {subsystem!r} at {file_path}:{call.lineno}: expected str."
        )
    if not isinstance(contract, str):
        raise TypeError(
            f"Invalid contract {contract!r} at {file_path}:{call.lineno}: expected str."
        )
    # Exclude bool before checking TIER_ORDER because bool subclasses int (True == 1).
    if tier is not None and (
        isinstance(tier, bool) or not isinstance(tier, (int, str)) or tier not in TIER_ORDER
    ):
        raise ValueError(
            f"Invalid tier {tier!r} at {file_path}:{call.lineno}: "
            f"expected one of {list(TIER_ORDER)}."
        )
    if wave is not None and not isinstance(wave, str):
        raise TypeError(f"Invalid wave {wave!r} at {file_path}:{call.lineno}: expected str.")
    if stage is not None and not isinstance(stage, str):
        raise TypeError(f"Invalid stage {stage!r} at {file_path}:{call.lineno}: expected str.")

    parsed_priority = None if raw_priority is None else parse_priority(raw_priority)
    return CoverageEntry(
        subsystem=subsystem,
        contract=contract,
        tier=tier,
        priority=parsed_priority,
        wave=wave,
        stage=stage,
        file=file_path,
        line=call.lineno,
    )


def scan_covers_decorators(tests_dir: Path) -> list[CoverageEntry]:
    """Scan ``*.py`` files under ``tests_dir`` via AST for coverage decorators."""
    if not tests_dir.exists():
        return []

    entries: list[CoverageEntry] = []
    for py_file in sorted(tests_dir.rglob("*.py")):
        source = py_file.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(py_file))
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for decorator in node.decorator_list:
                if not isinstance(decorator, ast.Call):
                    continue
                dotted = _get_dotted_name(decorator.func)
                if dotted in _COVER_DECORATOR_NAMES:
                    entries.append(_parse_covers_call(decorator, py_file))

    return sorted(
        entries,
        key=lambda entry: (
            entry.priority if entry.priority is not None else DEFAULT_PRIORITY,
            entry.subsystem,
            entry.contract,
            str(entry.file),
            entry.line,
        ),
    )


def verify_coverage(config: MarionetteConfig, entries: list[CoverageEntry]) -> list[CoverageGap]:
    """Check declared subsystem contracts against discovered coverage entries."""
    gaps: list[CoverageGap] = []
    for subsystem_name, subsystem_cfg in config.subsystems.items():
        for spec in subsystem_cfg.contracts:
            matching = [
                entry
                for entry in entries
                if entry.subsystem == subsystem_name and entry.contract == spec.id
            ]
            if not matching:
                gaps.append(
                    CoverageGap(
                        subsystem=subsystem_name,
                        contract=spec.id,
                        reason="missing",
                        required_tier=spec.required_tier,
                        found_tiers=[],
                    )
                )
                continue

            resolved_tiers = [
                entry.tier if entry.tier is not None else spec.required_tier for entry in matching
            ]
            min_found_order = min(TIER_ORDER[tier] for tier in resolved_tiers)
            if min_found_order > TIER_ORDER[spec.required_tier]:
                sorted_tiers = sorted(
                    set(resolved_tiers),
                    key=lambda tier: TIER_ORDER[tier],
                )
                gaps.append(
                    CoverageGap(
                        subsystem=subsystem_name,
                        contract=spec.id,
                        reason="over_tiered",
                        required_tier=spec.required_tier,
                        found_tiers=sorted_tiers,
                    )
                )

    return gaps


__all__ = [
    "TIER_ORDER",
    "CoverageEntry",
    "CoverageGap",
    "scan_covers_decorators",
    "verify_coverage",
]
