"""Manifest schemas and priority parsing for Marionette."""

import math
from pathlib import Path
from typing import Annotated, Any, Literal, TypeVar

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, field_validator, model_validator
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
    install_agent_hooks: bool = True
    agent_hook_targets: list[str] = Field(default_factory=lambda: ["antigravity", "claude"])
    lock_tests: bool = False


class RobotDeviceConfig(_StrictModel):
    """Hardware device mapping for an exported robot target."""

    path: str
    symlink: str | None = None
    latency_ms: int | None = None
    vendor_id: str | None = None
    product_id: str | None = None
    serial: str | None = None
    baudrate: int | None = Field(default=None, gt=0)


class RobotDdsConfig(_StrictModel):
    """Optional implementation-driven ROS 2 DDS networking configuration."""

    mode: Literal["none", "isolated", "shared_domain", "unicast_peers"] = "none"
    rmw: Literal["cyclonedds", "fastdds"] = "cyclonedds"
    domain_id: int | None = Field(default=None, ge=0, le=232)
    interface: str | None = None
    peers: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_peers(self) -> "RobotDdsConfig":
        if self.mode == "unicast_peers" and not any(p.strip() for p in self.peers):
            raise ValueError("DDS mode 'unicast_peers' requires at least one non-empty peer.")
        return self


class RobotHilConfig(_StrictModel):
    """Hardware-in-the-loop transport and deadline verification configuration."""

    transport: Literal["udp", "serial", "fake"] = "udp"
    device: str | None = None
    baudrate: int = Field(default=115200, gt=0)
    host: str | None = None
    port: int = Field(default=9000, gt=0, le=65535)
    max_latency_ms: float = Field(default=50.0, gt=0.0)
    verify_config_sha256: bool = False


class RobotConfig(_StrictModel):
    """Deployment target specification for a physical robot."""

    board: str
    arch: str = "arm64"
    ros_base: str = "ros-humble-ros-base"
    host: str | None = None
    remote_root: str = "~/marionette"
    workspace_bucket: str | None = None
    hw_launch_cmd: str | None = None
    models: list[str] = Field(default_factory=list)
    packages: list[str] = Field(default_factory=list)
    exclude: list[str] = Field(default_factory=list)
    devices: list[RobotDeviceConfig] = Field(default_factory=list)
    gpu: str = "none"
    calibration: str | None = None
    agent_port: int = 8081
    dds: RobotDdsConfig = Field(default_factory=RobotDdsConfig)
    hil: RobotHilConfig | None = None

    @field_validator("remote_root")
    @classmethod
    def _validate_remote_root(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("remote_root must be a non-empty path.")
        return stripped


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


class SimWindowConfig(_StrictModel):
    """Sim-time fault window declared in ``marionette.yaml``."""

    start_s: float
    end_s: float
    relative: bool = True

    @model_validator(mode="after")
    def _validate_bounds(self) -> "SimWindowConfig":
        if not math.isfinite(self.start_s) or not math.isfinite(self.end_s):
            raise ValueError(
                f"SimWindow bounds must be finite, got ({self.start_s!r}, {self.end_s!r})."
            )
        if self.end_s < self.start_s:
            raise ValueError(
                f"SimWindow end_s ({self.end_s!r}) must be >= start_s ({self.start_s!r})."
            )
        return self


class NetworkChaosYamlConfig(_StrictModel):
    """Network and ROS topic packet fault injection configuration."""

    latency_ms: float = 0.0
    jitter_ms: float = 0.0
    spike_prob: float = 0.0
    spike_ms: float = 0.0
    drop_rate: float = 0.0
    burst_enter_prob: float = 0.0
    burst_exit_prob: float = 0.5
    blackout_windows: list[SimWindowConfig] = Field(default_factory=list)
    duplicate_rate: float = 0.0
    freeze_windows: list[SimWindowConfig] = Field(default_factory=list)
    seed: int = 42


class AgentLinkChaosYamlConfig(_StrictModel):
    """Robot-Agent <-> GCS WebSocket link chaos configuration."""

    disconnect_windows: list[SimWindowConfig] = Field(default_factory=list)
    drop_rate: float = 0.0
    heartbeat_drop_rate: float = 0.0
    delay_ms: float = 0.0
    duplicate_rate: float = 0.0
    seed: int = 42

    @field_validator("disconnect_windows", mode="before")
    @classmethod
    def _coerce_null_windows(cls, value: Any) -> Any:
        return [] if value is None else value


class ImageChaosYamlConfig(_StrictModel):
    """Raw camera image fault injection configuration."""

    occluder_count: int = 0
    occluder_area_frac: float = 0.0
    occluder_fill: Literal["black", "gray", "noise"] = "black"
    bar_count: int = 0
    bar_width_frac: float = 0.05
    bar_orientation: Literal["vertical", "horizontal", "both"] = "vertical"
    brightness_scale: float = 1.0
    contrast_scale: float = 1.0
    salt_pepper_rate: float = 0.0
    gaussian_noise_std: float = 0.0
    blur_radius: int = 0
    freeze_windows: list[SimWindowConfig] = Field(default_factory=list)
    active_windows: list[SimWindowConfig] = Field(default_factory=list)
    seed: int = 42


class DetectionChaosYamlConfig(_StrictModel):
    """2D object detection and tracking fault injection configuration."""

    bbox_jitter_px: float = 0.0
    occlusion_split_rate: float = 0.0
    occlusion_gap_frac: float = 0.2
    false_negative_rate: float = 0.0
    false_positive_rate: float = 0.0
    fp_classes: list[str] = Field(default_factory=lambda: ["beacon"])
    image_size: tuple[int, int] = (640, 480)
    class_flip_rate: float = 0.0
    id_reset_rate: float = 0.0
    dropout_windows: list[SimWindowConfig] = Field(default_factory=list)
    seed: int = 42


class PerceptionChaosYamlConfig(_StrictModel):
    """Perception-domain chaos configurations (raw image and 2D detections)."""

    image: ImageChaosYamlConfig | None = None
    detection: DetectionChaosYamlConfig | None = None


class OdomSlipYamlConfig(_StrictModel):
    """Wheel slip, skid offset, and random-walk odometry drift configuration."""

    linear_scale: float = 1.0
    angular_scale: float = 1.0
    skid_offset_xy_yaw: tuple[float, float, float] = (0.0, 0.0, 0.0)
    drift_std_per_m: float = 0.0
    slip_windows: list[SimWindowConfig] = Field(default_factory=list)
    seed: int = 42


class ImuChaosYamlConfig(_StrictModel):
    """IMU gyro bias, Gaussian noise, and angular-rate spike configuration."""

    wz_bias_rad_s: float = 0.0
    wz_noise_std: float = 0.0
    accel_noise_std: float = 0.0
    spike_prob: float = 0.0
    spike_rad_s: float = 0.0
    active_windows: list[SimWindowConfig] = Field(default_factory=list)
    seed: int = 42


class LaserScanChaosYamlConfig(_StrictModel):
    """2D LiDAR LaserScan occlusion, ray drop, phantom, and noise configuration."""

    range_noise_std_m: float = 0.0
    ray_drop_rate: float = 0.0
    drop_value: float = float("inf")
    phantom_spike_rate: float = 0.0
    phantom_range_m: float = 0.35
    occluded_sectors_rad: list[tuple[float, float]] = Field(default_factory=list)
    active_windows: list[SimWindowConfig] = Field(default_factory=list)
    seed: int = 42


class PhysicsChaosYamlConfig(_StrictModel):
    """Physics and sensor-domain chaos configurations."""

    odom_slip: OdomSlipYamlConfig | None = None
    imu: ImuChaosYamlConfig | None = None
    laser_scan: LaserScanChaosYamlConfig | None = None


class ActuationChaosYamlConfig(_StrictModel):
    """Actuation and ``cmd_vel`` velocity command fault configuration."""

    deadzone_vx: float = 0.0
    deadzone_wz: float = 0.0
    velocity_scale: float = 1.0
    max_vx: float | None = None
    max_wz: float | None = None
    yaw_bias_per_vx: float = 0.0
    dropout_windows: list[SimWindowConfig] = Field(default_factory=list)
    hold_windows: list[SimWindowConfig] = Field(default_factory=list)
    seed: int = 42


class TimestampChaosYamlConfig(_StrictModel):
    """Timestamp skew, jitter, and TF frame dropout configuration."""

    stamp_offset_s: float = 0.0
    stamp_jitter_s: float = 0.0
    dropped_tf_frames: list[str] = Field(default_factory=list)
    active_windows: list[SimWindowConfig] = Field(default_factory=list)
    seed: int = 42


class ProcessFaultYamlConfig(_StrictModel):
    """Process freeze/terminate fault configuration targeting a named process."""

    process_name: str
    action: Literal["freeze", "terminate"] = "freeze"
    window: SimWindowConfig


class ComputeStressYamlConfig(_StrictModel):
    """Bounded CPU duty-cycle and memory pressure stress configuration."""

    cpu_workers: int = 0
    cpu_duty_cycle: float = 0.5
    memory_mb: int = 0
    allow_high_memory: bool = False
    window: SimWindowConfig = Field(default_factory=lambda: SimWindowConfig(start_s=1.0, end_s=2.0))


class ProcessChaosYamlConfig(_StrictModel):
    """Process, clock/TF timestamp, and compute-stress chaos configuration."""

    timestamp: TimestampChaosYamlConfig | None = None
    faults: list[ProcessFaultYamlConfig] = Field(default_factory=list)
    compute_stress: ComputeStressYamlConfig | None = None


class ObstacleChaosYamlConfig(_StrictModel):
    """Gazebo box obstacle spawn/removal perturbation specification."""

    name: str
    pose: list[float]
    size_xyz: list[float]
    static: bool = True
    window: SimWindowConfig

    @field_validator("pose")
    @classmethod
    def _validate_pose_len(cls, value: list[float]) -> list[float]:
        if len(value) not in (2, 3, 4):
            raise ValueError(f"pose must have 2..4 floats [x, y, z?, yaw?], got {value!r}.")
        return value

    @field_validator("size_xyz")
    @classmethod
    def _validate_size_len(cls, value: list[float]) -> list[float]:
        if len(value) != 3:
            raise ValueError(f"size_xyz must have 3 floats [sx, sy, sz], got {value!r}.")
        return value


class WrenchChaosYamlConfig(_StrictModel):
    """Gazebo entity wrench impulse specification."""

    entity: str
    force_xyz: list[float] = Field(default_factory=lambda: [0.0, 0.0, 0.0])
    torque_xyz: list[float] = Field(default_factory=lambda: [0.0, 0.0, 0.0])
    trigger_s: float = 1.0
    relative: bool = True

    @field_validator("force_xyz", "torque_xyz")
    @classmethod
    def _validate_vec3_len(cls, value: list[float]) -> list[float]:
        if len(value) != 3:
            raise ValueError(f"Expected 3 floats [x, y, z], got {value!r}.")
        return value


class SkidChaosYamlConfig(_StrictModel):
    """Gazebo entity discrete pose skid specification."""

    entity: str
    dx: float = 0.0
    dy: float = 0.0
    dyaw: float = 0.0
    trigger_s: float = 1.0
    relative: bool = True


class EnvironmentChaosYamlConfig(_StrictModel):
    """Gazebo environment chaos configurations (obstacles, wrenches, skids)."""

    obstacles: list[ObstacleChaosYamlConfig] = Field(default_factory=list)
    wrenches: list[WrenchChaosYamlConfig] = Field(default_factory=list)
    skids: list[SkidChaosYamlConfig] = Field(default_factory=list)


class TopicRelayYamlConfig(_StrictModel):
    """Declarative ROS 2 chaos topic relay specification."""

    input_topic: str
    output_topic: str
    msg_type: str
    network: NetworkChaosYamlConfig | None = None
    mutator: Literal[
        "none",
        "image",
        "odom_slip",
        "imu",
        "laser_scan",
        "cmd_vel",
        "timestamp",
    ] = "none"


class ChaosProfileConfig(_StrictModel):
    """Named multi-domain chaos profile declared under ``chaos.profiles``."""

    seed: int = 42
    network: NetworkChaosYamlConfig | None = None
    agent_link: AgentLinkChaosYamlConfig | None = None
    perception: PerceptionChaosYamlConfig | None = None
    physics: PhysicsChaosYamlConfig | None = None
    actuation: ActuationChaosYamlConfig | None = None
    process: ProcessChaosYamlConfig | None = None
    environment: EnvironmentChaosYamlConfig | None = None
    relays: list[TopicRelayYamlConfig] = Field(default_factory=list)


class ChaosWorkspaceConfig(_StrictModel):
    """Workspace-level chaos profile catalog under ``marionette.yaml`` ``chaos:``."""

    profiles: dict[str, ChaosProfileConfig] = Field(default_factory=dict)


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
    chaos: ChaosWorkspaceConfig = Field(default_factory=ChaosWorkspaceConfig)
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
    "ActuationChaosYamlConfig",
    "AgentLinkChaosYamlConfig",
    "AuditConfig",
    "ChaosProfileConfig",
    "ChaosWorkspaceConfig",
    "ClientEndpointsConfig",
    "ComputeStressYamlConfig",
    "ContractSpec",
    "DetectionChaosYamlConfig",
    "EnvironmentChaosYamlConfig",
    "ImageChaosYamlConfig",
    "ImuChaosYamlConfig",
    "LaserScanChaosYamlConfig",
    "MarionetteClientConfig",
    "MarionetteConfig",
    "ModelArtifactConfig",
    "NetworkChaosYamlConfig",
    "NodeBudgetConfig",
    "ObstacleChaosYamlConfig",
    "OdomSlipYamlConfig",
    "PerceptionChaosYamlConfig",
    "PerformanceBudgetsConfig",
    "PhysicsChaosYamlConfig",
    "Priority",
    "ProcessChaosYamlConfig",
    "ProcessFaultYamlConfig",
    "ReadinessConfig",
    "RobotConfig",
    "RobotDdsConfig",
    "RobotDeviceConfig",
    "RobotHilConfig",
    "SimWindowConfig",
    "SimulationConfig",
    "SkidChaosYamlConfig",
    "SubsystemConfig",
    "TargetConfig",
    "TargetProfileName",
    "TestSuiteConfig",
    "TestTier",
    "TestingConfig",
    "TestingInvariantsConfig",
    "TimestampChaosYamlConfig",
    "TopicRelayYamlConfig",
    "WrenchChaosYamlConfig",
    "load_client_config",
    "load_workspace_config",
    "parse_priority",
]
