"""Manifest schemas and priority parsing for Marionette."""

from pathlib import Path
from typing import Annotated, Any, Literal, TypeVar

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, field_validator
from ruamel.yaml import YAML

PRIORITY_ALIASES: dict[str, int] = {"P0": 0, "P1": 10, "P2": 50, "P3": 100}
DEFAULT_PRIORITY: int = 100


def parse_priority(value: int | str) -> int:
    """Parse a priority integer (>= 0) or P-tier alias into an integer priority."""
    if isinstance(value, bool):
        raise ValueError(f"Invalid priority {value!r}: bool is not a valid priority.")  # noqa: TRY004
    if isinstance(value, int):
        if value < 0:
            raise ValueError(f"Invalid priority {value!r}: integer priority must be >= 0.")
        return value
    if isinstance(value, str):
        normalized = value.strip().upper()
        if normalized in PRIORITY_ALIASES:
            return PRIORITY_ALIASES[normalized]
        raise ValueError(
            f"Invalid priority alias {value!r}: expected one of {sorted(PRIORITY_ALIASES)}."
        )
    raise ValueError(f"Invalid priority {value!r}: expected int >= 0 or P-tier string.")


Priority = Annotated[int, BeforeValidator(parse_priority)]
TargetProfileName = Literal["humble-fortress", "jazzy-harmonic", "lyrical-jetty"]
TestTier = Literal["unit", 1, 2, 3, "hil"]


class _StrictModel(BaseModel):
    """Base Pydantic model rejecting unknown configuration keys."""

    model_config = ConfigDict(extra="forbid")


class ContractSpec(_StrictModel):
    """A behavioral contract declared for a subsystem."""

    id: str
    required_tier: TestTier
    priority: Priority = DEFAULT_PRIORITY
    wave: Literal["readonly-parallel", "mutating-fast", "mutating-slow"] = "mutating-fast"
    stage: str | None = None


class SubsystemConfig(_StrictModel):
    """Configuration for a robotics subsystem and its contracts."""

    packages: list[str] = Field(default_factory=list)
    launch_cmd: str | None = None
    inputs: list[str] = Field(default_factory=list)
    outputs: list[str] = Field(default_factory=list)
    contracts: list[ContractSpec] = Field(default_factory=list)


class TestSuiteConfig(_StrictModel):
    """Configuration for a runnable test suite."""

    __test__ = False

    runner: Literal["colcon", "command", "pytest"]
    packages: list[str] = Field(default_factory=list)
    cmd: str | None = None
    profile: str | None = None
    priority: Priority = DEFAULT_PRIORITY


class TargetConfig(_StrictModel):
    """Target OS, ROS 2 distribution, and Gazebo version."""

    profile: TargetProfileName
    ubuntu: str
    ros_distro: str
    gazebo: str


class SimulationConfig(_StrictModel):
    """Simulation world, launch command, and deterministic seed configuration."""

    world_name: str = "field_world"
    launch_cmd: str = ""
    headless_args: list[str] = Field(default_factory=lambda: ["-s", "--headless-rendering"])
    seed: int = 42


class ReadinessConfig(_StrictModel):
    """Simulation readiness probes bound to /clock sim-time."""

    require_clock: bool = True
    topics: list[str] = Field(default_factory=list)
    tf_frames: list[list[str]] = Field(default_factory=list)
    sim_timeout_s: float = 20.0


class ModelArtifactConfig(_StrictModel):
    """Pinned ML model artifact metadata."""

    path: str
    sha256: str
    runtime: str = "onnxruntime"
    input_size: list[int] = Field(default_factory=list)
    classes: dict[int, str] = Field(default_factory=dict)


class NodeBudgetConfig(_StrictModel):
    """Per-node resource and latency budget thresholds."""

    max_rss_mb: float | None = None
    p95_latency_ms: float | None = None
    min_hz: float | None = None


class PerformanceBudgetsConfig(_StrictModel):
    """Workspace-level and per-node performance regression budgets."""

    min_rtf: float | None = None
    max_rss_growth_mb_per_min: float | None = None
    max_idle_cpu_pct: float | None = None
    nodes: dict[str, NodeBudgetConfig] = Field(default_factory=dict)


class AuditConfig(_StrictModel):
    """Static architecture and control-plane hygiene audit rules."""

    forbidden_imports: dict[str, list[str]] = Field(default_factory=dict)
    forbid_sim_deps_in: list[str] = Field(default_factory=list)
    forbid_wall_timers: bool = True
    require_gated_debug_pubs: bool = True


class RobotDeviceConfig(_StrictModel):
    """Hardware device mapping for an exported robot target."""

    path: str
    symlink: str | None = None
    latency_ms: int | None = None


class RobotConfig(_StrictModel):
    """Deployment target specification for a physical robot."""

    board: str
    arch: str = "arm64"
    ros_base: str = "ros-humble-ros-base"
    packages: list[str] = Field(default_factory=list)
    exclude: list[str] = Field(default_factory=list)
    devices: list[RobotDeviceConfig] = Field(default_factory=list)
    gpu: str = "none"
    calibration: str | None = None
    agent_port: int = 8081


class RefSourceConfig(_StrictModel):
    """Upstream git repository providing headers or APIs for `.marionette/refs/deps/`."""

    name: str
    repo_url: str
    ref: str = "main"
    sparse_paths: list[str] = Field(default_factory=list)


class RefsConfig(_StrictModel):
    """Project-declared upstream reference repositories."""

    sources: list[RefSourceConfig] = Field(default_factory=list)


class TestingInvariantsConfig(_StrictModel):
    """Post-step invariant checks run automatically after each scenario step."""

    __test__ = False

    enabled: bool = True
    clock_advancing: bool = True
    no_fatal_ros_logs: bool = True
    bringup_grace_sim_s: float = Field(default=3.0, ge=0.0)
    min_rtf: float | None = Field(default=None, gt=0.0)
    max_pose_jump_m: float | None = Field(default=None, gt=0.0)


class TestingConfig(_StrictModel):
    """Expectation-driven testing, invariant, and evidence sheet configuration."""

    __test__ = False

    require_expectations: Literal["off", "warn", "error"] = "warn"
    evidence_max_tiles: int = Field(default=16, ge=1)
    invariants: TestingInvariantsConfig = Field(default_factory=TestingInvariantsConfig)


class MarionetteConfig(_StrictModel):
    """Root schema for `marionette.yaml`."""

    version: Literal[1]
    project: str
    target: TargetConfig
    simulation: SimulationConfig = Field(default_factory=SimulationConfig)
    readiness: ReadinessConfig = Field(default_factory=ReadinessConfig)
    topics: dict[str, str] = Field(default_factory=dict)
    subsystems: dict[str, SubsystemConfig] = Field(default_factory=dict)
    test_suites: dict[str, TestSuiteConfig] = Field(default_factory=dict)
    models: dict[str, ModelArtifactConfig] = Field(default_factory=dict)
    performance_budgets: PerformanceBudgetsConfig = Field(default_factory=PerformanceBudgetsConfig)
    audit: AuditConfig = Field(default_factory=AuditConfig)
    refs: RefsConfig = Field(default_factory=RefsConfig)
    testing: TestingConfig = Field(default_factory=TestingConfig)
    robots: dict[str, RobotConfig] = Field(default_factory=dict)

    @field_validator("topics")
    @classmethod
    def _validate_topics(cls, value: dict[str, str]) -> dict[str, str]:
        for key, topic in value.items():
            if not topic.startswith("/"):
                raise ValueError(f"Topic {key!r} must start with '/', got {topic!r}.")
        return value


class ClientEndpointsConfig(_StrictModel):
    """Default WebSocket/HTTP endpoints for client applications."""

    sim: list[str] = Field(default_factory=list)
    field: list[str] = Field(default_factory=list)


ClientLanguage = Literal["python", "typescript", "generic"]


class MarionetteClientConfig(_StrictModel):
    """Root schema for `marionette-client.yaml`."""

    version: Literal[1]
    role: Literal["client"]
    language: ClientLanguage = "python"
    contract_source: str
    generated_dir: str = "src/generated"
    dist_dir: str = "dist"
    default_endpoints: ClientEndpointsConfig = Field(default_factory=ClientEndpointsConfig)
    refs: RefsConfig = Field(default_factory=RefsConfig)


_ModelT = TypeVar("_ModelT", bound=_StrictModel)


def _load_yaml_model(path: Path, model_cls: type[_ModelT]) -> _ModelT:
    yaml = YAML(typ="safe")
    with path.open("r", encoding="utf-8") as handle:
        data: Any = yaml.load(handle)
    if not isinstance(data, dict):
        raise ValueError(f"Expected YAML mapping in {path}")  # noqa: TRY004
    return model_cls.model_validate(data)


def load_workspace_config(path: Path) -> MarionetteConfig:
    """Load and validate a `marionette.yaml` workspace manifest."""
    return _load_yaml_model(path, MarionetteConfig)


def load_client_config(path: Path) -> MarionetteClientConfig:
    """Load and validate a `marionette-client.yaml` client manifest."""
    return _load_yaml_model(path, MarionetteClientConfig)


__all__ = [
    "DEFAULT_PRIORITY",
    "PRIORITY_ALIASES",
    "AuditConfig",
    "ClientEndpointsConfig",
    "ContractSpec",
    "MarionetteClientConfig",
    "MarionetteConfig",
    "ModelArtifactConfig",
    "NodeBudgetConfig",
    "PerformanceBudgetsConfig",
    "Priority",
    "ReadinessConfig",
    "RobotConfig",
    "RobotDeviceConfig",
    "SimulationConfig",
    "SubsystemConfig",
    "TargetConfig",
    "TargetProfileName",
    "TestSuiteConfig",
    "TestTier",
    "TestingConfig",
    "TestingInvariantsConfig",
    "load_client_config",
    "load_workspace_config",
    "parse_priority",
]
