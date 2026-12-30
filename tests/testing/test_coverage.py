"""Tests for @marionette.covers marker, AST decorator scanner, and coverage verification."""

from pathlib import Path

import pytest

from romarionette.core.testing.coverage import (
    TIER_ORDER,
    CoverageEntry,
    CoverageGap,
    scan_covers_decorators,
    verify_coverage,
)
from romarionette.core.workspace.schema import (
    ContractSpec,
    MarionetteConfig,
    SubsystemConfig,
    TargetConfig,
)
from romarionette.pytest_plugin.markers import marionette_covers


def _make_config(subsystems: dict[str, SubsystemConfig]) -> MarionetteConfig:
    return MarionetteConfig(
        version=1,
        project="test-rover",
        target=TargetConfig(
            profile="humble-fortress",
            ubuntu="22.04",
            ros_distro="humble",
            gazebo="fortress",
        ),
        subsystems=subsystems,
    )


def test_scan_covers_accepts_omitted_tier_and_wave_stage(tmp_path: Path) -> None:
    test_file = tmp_path / "test_ssot.py"
    test_file.write_text(
        """@marionette_covers("vision", "occlusion_recovery", wave="readonly-parallel", stage="detect")
def test_occlusion():
    pass
""",
        encoding="utf-8",
    )
    entries = scan_covers_decorators(tmp_path)
    assert len(entries) == 1
    assert entries[0].subsystem == "vision"
    assert entries[0].contract == "occlusion_recovery"
    assert entries[0].tier is None
    assert entries[0].wave == "readonly-parallel"
    assert entries[0].stage == "detect"


def test_verify_coverage_inherits_tier_from_manifest() -> None:
    cfg = _make_config(
        {
            "vision": SubsystemConfig(
                contracts=[ContractSpec(id="occlusion_recovery", required_tier=1)]
            )
        }
    )
    entries = [
        CoverageEntry(
            subsystem="vision",
            contract="occlusion_recovery",
            tier=None,
            priority=None,
            wave="readonly-parallel",
            stage="detect",
            file=Path("test_ssot.py"),
            line=1,
        )
    ]
    assert verify_coverage(cfg, entries) == []


def test_no_pytest_collection_warnings_on_schema_and_orchestrator() -> None:
    from romarionette.core.testing.orchestrator import TestRunConfig, TestRunOutcome
    from romarionette.core.workspace.schema import TestSuiteConfig

    assert TestRunConfig.__test__ is False
    assert TestRunOutcome.__test__ is False
    assert TestSuiteConfig.__test__ is False


def test_covers_returns_mark_with_normalized_priority() -> None:
    default_mark = marionette_covers("localization", "loc.odom", 1)
    assert isinstance(default_mark, pytest.MarkDecorator)
    assert default_mark.mark.name == "marionette_covers"
    assert default_mark.mark.kwargs == {
        "subsystem": "localization",
        "contract": "loc.odom",
        "tier": 1,
        "priority": None,
        "wave": None,
        "stage": None,
    }

    p0_mark = marionette_covers("localization", "loc.odom", "unit", priority="p0")
    assert p0_mark.mark.kwargs == {
        "subsystem": "localization",
        "contract": "loc.odom",
        "tier": "unit",
        "priority": 0,
        "wave": None,
        "stage": None,
    }

    int_mark = marionette_covers("navigation", "nav.goal", "hil", 25)
    assert int_mark.mark.kwargs == {
        "subsystem": "navigation",
        "contract": "nav.goal",
        "tier": "hil",
        "priority": 25,
        "wave": None,
        "stage": None,
    }


@pytest.mark.parametrize("bad_priority", [-1, "P9", "urgent", True, False])
def test_covers_rejects_invalid_priority(bad_priority: int | str | bool) -> None:
    with pytest.raises(ValueError):
        marionette_covers("localization", "loc.odom", 1, priority=bad_priority)  # type: ignore[arg-type]


def test_scan_covers_decorators_extracts_and_sorts(tmp_path: Path) -> None:
    sub_dir = tmp_path / "sim"
    sub_dir.mkdir()

    file_a = tmp_path / "test_a.py"
    file_a.write_text(
        """raise RuntimeError("AST scanner must never execute test modules")

@marionette.covers("localization", "loc.odom", 1, priority="P1")
def test_odom():
    pass

@marionette_covers("navigation", "nav.goal", 2)
async def test_nav_default():
    pass

@marionette_covers("localization", "loc.odom", 1, "P1")
def test_odom_second():
    pass
""",
        encoding="utf-8",
    )

    file_b = sub_dir / "test_b.py"
    file_b.write_text(
        """class TestPerception:
    @pytest.mark.marionette_covers(subsystem="perception", contract="perc.det", tier="unit", priority=0)
    def test_detector(self):
        pass

    @marionette_covers(subsystem="localization", contract="loc.bias", tier=1, priority=5)
    def test_bias(self):
        pass
""",
        encoding="utf-8",
    )

    entries = scan_covers_decorators(tmp_path)

    assert entries == [
        CoverageEntry(
            subsystem="perception",
            contract="perc.det",
            tier="unit",
            priority=0,
            file=file_b,
            line=2,
        ),
        CoverageEntry(
            subsystem="localization",
            contract="loc.bias",
            tier=1,
            priority=5,
            file=file_b,
            line=6,
        ),
        CoverageEntry(
            subsystem="localization",
            contract="loc.odom",
            tier=1,
            priority=10,
            file=file_a,
            line=3,
        ),
        CoverageEntry(
            subsystem="localization",
            contract="loc.odom",
            tier=1,
            priority=10,
            file=file_a,
            line=11,
        ),
        CoverageEntry(
            subsystem="navigation",
            contract="nav.goal",
            tier=2,
            priority=100,
            file=file_a,
            line=7,
        ),
    ]

    expected_keys = [(e.priority, e.subsystem, e.contract, str(e.file), e.line) for e in entries]
    assert expected_keys == sorted(expected_keys)


def test_scan_covers_decorators_handles_missing_or_empty_dir(tmp_path: Path) -> None:
    assert scan_covers_decorators(tmp_path / "does_not_exist") == []
    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    assert scan_covers_decorators(empty_dir) == []


@pytest.mark.parametrize(
    "source",
    [
        '@marionette_covers("loc", "c1", 1, priority="INVALID")\ndef test_bad(): pass\n',
        '@marionette_covers("loc", "c1", True)\ndef test_bool_tier(): pass\n',
        '@marionette_covers("loc", "c1", "unknown_tier")\ndef test_bad_tier(): pass\n',
        '@marionette_covers(dynamic_var, "c1", 1)\ndef test_non_literal(): pass\n',
        '@marionette_covers("loc")\ndef test_missing_contract(): pass\n',
    ],
)
def test_scan_covers_decorators_rejects_invalid_decorators(tmp_path: Path, source: str) -> None:
    test_file = tmp_path / "test_invalid.py"
    test_file.write_text(source, encoding="utf-8")
    with pytest.raises(ValueError):
        scan_covers_decorators(tmp_path)


def test_tier_order_constants() -> None:
    assert TIER_ORDER == {"unit": 0, 1: 1, 2: 2, 3: 3, "hil": 4}


def test_verify_coverage_passes_when_covered_at_or_below_required_tier(tmp_path: Path) -> None:
    config = _make_config(
        {
            "localization": SubsystemConfig(
                contracts=[
                    ContractSpec(id="loc.math", required_tier="unit"),
                    ContractSpec(id="loc.odom", required_tier=2),
                    ContractSpec(id="loc.endurance", required_tier="hil"),
                ]
            ),
            "navigation": SubsystemConfig(
                contracts=[
                    ContractSpec(id="nav.plan", required_tier=1),
                ]
            ),
        }
    )

    dummy_file = tmp_path / "test_ok.py"
    entries = [
        CoverageEntry("localization", "loc.math", "unit", 100, dummy_file, 1),
        # Lower tier (1) satisfies required_tier=2 even if a tier=3 test also exists.
        CoverageEntry("localization", "loc.odom", 3, 100, dummy_file, 5),
        CoverageEntry("localization", "loc.odom", 1, 10, dummy_file, 9),
        CoverageEntry("localization", "loc.endurance", 3, 100, dummy_file, 13),
        CoverageEntry("navigation", "nav.plan", "unit", 0, dummy_file, 17),
    ]

    assert verify_coverage(config, entries) == []


def test_verify_coverage_detects_missing_and_over_tiered(tmp_path: Path) -> None:
    config = _make_config(
        {
            "localization": SubsystemConfig(
                contracts=[
                    ContractSpec(id="loc.odom", required_tier=1),
                    ContractSpec(id="loc.missing", required_tier=2),
                    ContractSpec(id="loc.ok", required_tier=2),
                ]
            ),
            "perception": SubsystemConfig(
                contracts=[
                    ContractSpec(id="perc.unit_only", required_tier="unit"),
                ]
            ),
        }
    )

    dummy_file = tmp_path / "test_gaps.py"
    entries = [
        CoverageEntry("localization", "loc.odom", "hil", 100, dummy_file, 1),
        CoverageEntry("localization", "loc.odom", 2, 10, dummy_file, 5),
        CoverageEntry("localization", "loc.odom", 2, 50, dummy_file, 9),
        CoverageEntry("localization", "loc.ok", 2, 100, dummy_file, 13),
        CoverageEntry("perception", "perc.unit_only", 1, 100, dummy_file, 17),
    ]

    gaps = verify_coverage(config, entries)

    assert gaps == [
        CoverageGap(
            subsystem="localization",
            contract="loc.odom",
            reason="over_tiered",
            required_tier=1,
            found_tiers=[2, "hil"],
        ),
        CoverageGap(
            subsystem="localization",
            contract="loc.missing",
            reason="missing",
            required_tier=2,
            found_tiers=[],
        ),
        CoverageGap(
            subsystem="perception",
            contract="perc.unit_only",
            reason="over_tiered",
            required_tier="unit",
            found_tiers=[1],
        ),
    ]
