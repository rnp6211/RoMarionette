"""Hydrators converting validated `marionette.yaml` chaos profiles to runtime dataclasses."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from romarionette.core.sim.bridge import Pose
from romarionette.core.sim.chaos.actuation import ActuationChaosConfig, CmdVelChaosMutator
from romarionette.core.sim.chaos.agent_chaos import AgentLinkChaosConfig
from romarionette.core.sim.chaos.engine import SimWindow
from romarionette.core.sim.chaos.environment import (
    ObstacleChaosSpec,
    SkidChaosSpec,
    WrenchChaosSpec,
)
from romarionette.core.sim.chaos.network import NetworkFaultConfig
from romarionette.core.sim.chaos.perception import (
    DetectionChaosConfig,
    ImageChaosConfig,
    ImageChaosMutator,
)
from romarionette.core.sim.chaos.physics import (
    ImuChaosConfig,
    ImuChaosMutator,
    LaserScanChaosConfig,
    LaserScanChaosMutator,
    OdomSlipConfig,
    OdomSlipMutator,
)
from romarionette.core.sim.chaos.process import (
    ComputeStressConfig,
    ProcessFaultSpec,
    TimestampChaosConfig,
    TimestampChaosMutator,
)
from romarionette.core.sim.chaos.ros_relay import TopicRelaySpec

if TYPE_CHECKING:
    from romarionette.core.workspace.schema import (
        ChaosProfileConfig,
        NetworkChaosYamlConfig,
        SimWindowConfig,
        TopicRelayYamlConfig,
    )


@dataclass(frozen=True, slots=True)
class ChaosProfile:
    """Hydrated runtime chaos configuration bundle for a named profile."""

    name: str
    seed: int = 42
    network: NetworkFaultConfig | None = None
    agent_link: AgentLinkChaosConfig | None = None
    image: ImageChaosConfig | None = None
    detection: DetectionChaosConfig | None = None
    odom_slip: OdomSlipConfig | None = None
    imu: ImuChaosConfig | None = None
    laser_scan: LaserScanChaosConfig | None = None
    actuation: ActuationChaosConfig | None = None
    timestamp: TimestampChaosConfig | None = None
    process_faults: tuple[ProcessFaultSpec, ...] = ()
    compute_stress: ComputeStressConfig | None = None
    obstacles: tuple[ObstacleChaosSpec, ...] = ()
    wrenches: tuple[WrenchChaosSpec, ...] = ()
    skids: tuple[SkidChaosSpec, ...] = ()
    relays: tuple[TopicRelaySpec, ...] = ()


def _to_windows(items: Sequence[SimWindowConfig]) -> tuple[SimWindow, ...]:
    return tuple(SimWindow(start_s=w.start_s, end_s=w.end_s, relative=w.relative) for w in items)


def _to_window(win: SimWindowConfig) -> SimWindow:
    return SimWindow(start_s=win.start_s, end_s=win.end_s, relative=win.relative)


def _resolve_seed(model: Any, profile_seed: int, seed_override: int | None) -> int:
    if seed_override is not None:
        return seed_override
    if "seed" in model.model_fields_set:
        return int(model.seed)
    return profile_seed


def _to_pose(coords: Sequence[float]) -> Pose:
    if len(coords) not in (2, 3, 4):
        raise ValueError(f"pose must have 2..4 elements, got {list(coords)!r}")
    return Pose(
        x=float(coords[0]),
        y=float(coords[1]),
        z=float(coords[2]) if len(coords) >= 3 else 0.0,
        yaw=float(coords[3]) if len(coords) >= 4 else 0.0,
    )


def _to_vec3(coords: Sequence[float], field_name: str) -> tuple[float, float, float]:
    if len(coords) != 3:
        raise ValueError(f"{field_name} must have 3 elements, got {list(coords)!r}")
    return (float(coords[0]), float(coords[1]), float(coords[2]))


def _hydrate_network(
    cfg: NetworkChaosYamlConfig,
    profile_seed: int,
    seed_override: int | None,
) -> NetworkFaultConfig:
    return NetworkFaultConfig(
        latency_ms=cfg.latency_ms,
        jitter_ms=cfg.jitter_ms,
        spike_prob=cfg.spike_prob,
        spike_ms=cfg.spike_ms,
        drop_rate=cfg.drop_rate,
        burst_enter_prob=cfg.burst_enter_prob,
        burst_exit_prob=cfg.burst_exit_prob,
        blackout_windows=_to_windows(cfg.blackout_windows),
        duplicate_rate=cfg.duplicate_rate,
        freeze_windows=_to_windows(cfg.freeze_windows),
        seed=_resolve_seed(cfg, profile_seed, seed_override),
    )


def _make_image_payload_mutator(config: ImageChaosConfig) -> Callable[[Any, float], Any]:
    mutator = ImageChaosMutator(config)

    def _mutate(msg: Any, sim_time_s: float) -> Any:
        mutated = mutator.mutate(
            int(msg.width),
            int(msg.height),
            str(msg.encoding),
            bytes(msg.data),
            sim_time_s=sim_time_s,
        )
        if isinstance(msg.data, bytearray):
            msg.data[:] = mutated
        elif isinstance(msg.data, list):
            msg.data[:] = list(mutated)
        else:
            msg.data = mutated
        return msg

    return _mutate


def _build_relay_mutator(
    relay_cfg: TopicRelayYamlConfig,
    *,
    effective_seed: int,
    image_cfg: ImageChaosConfig | None,
    odom_cfg: OdomSlipConfig | None,
    imu_cfg: ImuChaosConfig | None,
    scan_cfg: LaserScanChaosConfig | None,
    actuation_cfg: ActuationChaosConfig | None,
    timestamp_cfg: TimestampChaosConfig | None,
) -> Callable[[Any, float], Any | None] | None:
    kind = relay_cfg.mutator
    if kind == "none":
        return None
    if kind == "image":
        return _make_image_payload_mutator(
            image_cfg if image_cfg is not None else ImageChaosConfig(seed=effective_seed)
        )
    if kind == "odom_slip":
        mut = OdomSlipMutator(
            odom_cfg if odom_cfg is not None else OdomSlipConfig(seed=effective_seed)
        )
        return lambda msg, sim_time_s: mut.mutate_ros_odom(msg, sim_time_s=sim_time_s)
    if kind == "imu":
        mut_imu = ImuChaosMutator(
            imu_cfg if imu_cfg is not None else ImuChaosConfig(seed=effective_seed)
        )
        return lambda msg, sim_time_s: mut_imu.mutate_ros_imu(msg, sim_time_s=sim_time_s)
    if kind == "laser_scan":
        mut_scan = LaserScanChaosMutator(
            scan_cfg if scan_cfg is not None else LaserScanChaosConfig(seed=effective_seed)
        )
        return lambda msg, sim_time_s: mut_scan.mutate_ros_scan(msg, sim_time_s=sim_time_s)
    if kind == "cmd_vel":
        mut_cmd = CmdVelChaosMutator(
            actuation_cfg
            if actuation_cfg is not None
            else ActuationChaosConfig(seed=effective_seed)
        )
        return lambda msg, sim_time_s: mut_cmd.mutate_ros_twist(msg, sim_time_s=sim_time_s)
    if kind == "timestamp":
        mut_ts = TimestampChaosMutator(
            timestamp_cfg
            if timestamp_cfg is not None
            else TimestampChaosConfig(seed=effective_seed)
        )
        return lambda msg, sim_time_s: mut_ts.mutate_ros_header(msg, sim_time_s=sim_time_s)
    raise ValueError(f"Unsupported relay mutator: {kind!r}")


def hydrate_chaos_profile(
    name: str,
    cfg: ChaosProfileConfig,
    *,
    seed_override: int | None = None,
) -> ChaosProfile:
    """Convert a validated ``ChaosProfileConfig`` into runtime chaos dataclasses."""
    effective_seed = cfg.seed if seed_override is None else seed_override

    network = (
        _hydrate_network(cfg.network, effective_seed, seed_override)
        if cfg.network is not None
        else None
    )

    agent_link: AgentLinkChaosConfig | None = None
    if cfg.agent_link is not None:
        al = cfg.agent_link
        agent_link = AgentLinkChaosConfig(
            disconnect_windows=_to_windows(al.disconnect_windows),
            drop_rate=al.drop_rate,
            heartbeat_drop_rate=al.heartbeat_drop_rate,
            delay_ms=al.delay_ms,
            duplicate_rate=al.duplicate_rate,
            seed=_resolve_seed(al, effective_seed, seed_override),
        )

    image: ImageChaosConfig | None = None
    detection: DetectionChaosConfig | None = None
    if cfg.perception is not None:
        if cfg.perception.image is not None:
            im = cfg.perception.image
            image = ImageChaosConfig(
                occluder_count=im.occluder_count,
                occluder_area_frac=im.occluder_area_frac,
                occluder_fill=im.occluder_fill,
                bar_count=im.bar_count,
                bar_width_frac=im.bar_width_frac,
                bar_orientation=im.bar_orientation,
                brightness_scale=im.brightness_scale,
                contrast_scale=im.contrast_scale,
                salt_pepper_rate=im.salt_pepper_rate,
                gaussian_noise_std=im.gaussian_noise_std,
                blur_radius=im.blur_radius,
                freeze_windows=_to_windows(im.freeze_windows),
                active_windows=_to_windows(im.active_windows),
                seed=_resolve_seed(im, effective_seed, seed_override),
            )
        if cfg.perception.detection is not None:
            dt = cfg.perception.detection
            detection = DetectionChaosConfig(
                bbox_jitter_px=dt.bbox_jitter_px,
                occlusion_split_rate=dt.occlusion_split_rate,
                occlusion_gap_frac=dt.occlusion_gap_frac,
                false_negative_rate=dt.false_negative_rate,
                false_positive_rate=dt.false_positive_rate,
                fp_classes=tuple(dt.fp_classes),
                image_size=(int(dt.image_size[0]), int(dt.image_size[1])),
                class_flip_rate=dt.class_flip_rate,
                id_reset_rate=dt.id_reset_rate,
                dropout_windows=_to_windows(dt.dropout_windows),
                seed=_resolve_seed(dt, effective_seed, seed_override),
            )

    odom_slip: OdomSlipConfig | None = None
    imu: ImuChaosConfig | None = None
    laser_scan: LaserScanChaosConfig | None = None
    if cfg.physics is not None:
        if cfg.physics.odom_slip is not None:
            od = cfg.physics.odom_slip
            odom_slip = OdomSlipConfig(
                linear_scale=od.linear_scale,
                angular_scale=od.angular_scale,
                skid_offset_xy_yaw=(
                    float(od.skid_offset_xy_yaw[0]),
                    float(od.skid_offset_xy_yaw[1]),
                    float(od.skid_offset_xy_yaw[2]),
                ),
                drift_std_per_m=od.drift_std_per_m,
                slip_windows=_to_windows(od.slip_windows),
                seed=_resolve_seed(od, effective_seed, seed_override),
            )
        if cfg.physics.imu is not None:
            im_u = cfg.physics.imu
            imu = ImuChaosConfig(
                wz_bias_rad_s=im_u.wz_bias_rad_s,
                wz_noise_std=im_u.wz_noise_std,
                accel_noise_std=im_u.accel_noise_std,
                spike_prob=im_u.spike_prob,
                spike_rad_s=im_u.spike_rad_s,
                active_windows=_to_windows(im_u.active_windows),
                seed=_resolve_seed(im_u, effective_seed, seed_override),
            )
        if cfg.physics.laser_scan is not None:
            ls = cfg.physics.laser_scan
            laser_scan = LaserScanChaosConfig(
                range_noise_std_m=ls.range_noise_std_m,
                ray_drop_rate=ls.ray_drop_rate,
                drop_value=ls.drop_value,
                phantom_spike_rate=ls.phantom_spike_rate,
                phantom_range_m=ls.phantom_range_m,
                occluded_sectors_rad=tuple(
                    (float(a), float(b)) for a, b in ls.occluded_sectors_rad
                ),
                active_windows=_to_windows(ls.active_windows),
                seed=_resolve_seed(ls, effective_seed, seed_override),
            )

    actuation: ActuationChaosConfig | None = None
    if cfg.actuation is not None:
        ac = cfg.actuation
        actuation = ActuationChaosConfig(
            deadzone_vx=ac.deadzone_vx,
            deadzone_wz=ac.deadzone_wz,
            velocity_scale=ac.velocity_scale,
            max_vx=ac.max_vx,
            max_wz=ac.max_wz,
            yaw_bias_per_vx=ac.yaw_bias_per_vx,
            dropout_windows=_to_windows(ac.dropout_windows),
            hold_windows=_to_windows(ac.hold_windows),
            seed=_resolve_seed(ac, effective_seed, seed_override),
        )

    timestamp: TimestampChaosConfig | None = None
    process_faults: tuple[ProcessFaultSpec, ...] = ()
    compute_stress: ComputeStressConfig | None = None
    if cfg.process is not None:
        if cfg.process.timestamp is not None:
            ts = cfg.process.timestamp
            timestamp = TimestampChaosConfig(
                stamp_offset_s=ts.stamp_offset_s,
                stamp_jitter_s=ts.stamp_jitter_s,
                dropped_tf_frames=tuple(ts.dropped_tf_frames),
                active_windows=_to_windows(ts.active_windows),
                seed=_resolve_seed(ts, effective_seed, seed_override),
            )
        process_faults = tuple(
            ProcessFaultSpec(
                process_name=fault.process_name,
                action=fault.action,
                window=_to_window(fault.window),
            )
            for fault in cfg.process.faults
        )
        if cfg.process.compute_stress is not None:
            cs = cfg.process.compute_stress
            compute_stress = ComputeStressConfig(
                cpu_workers=cs.cpu_workers,
                cpu_duty_cycle=cs.cpu_duty_cycle,
                memory_mb=cs.memory_mb,
                allow_high_memory=cs.allow_high_memory,
                window=_to_window(cs.window),
            )

    obstacles: tuple[ObstacleChaosSpec, ...] = ()
    wrenches: tuple[WrenchChaosSpec, ...] = ()
    skids: tuple[SkidChaosSpec, ...] = ()
    if cfg.environment is not None:
        obstacles = tuple(
            ObstacleChaosSpec(
                name=obs.name,
                pose=_to_pose(obs.pose),
                size_xyz=_to_vec3(obs.size_xyz, "size_xyz"),
                static=obs.static,
                window=_to_window(obs.window),
            )
            for obs in cfg.environment.obstacles
        )
        wrenches = tuple(
            WrenchChaosSpec(
                entity=w.entity,
                force_xyz=_to_vec3(w.force_xyz, "force_xyz"),
                torque_xyz=_to_vec3(w.torque_xyz, "torque_xyz"),
                trigger_s=w.trigger_s,
                relative=w.relative,
            )
            for w in cfg.environment.wrenches
        )
        skids = tuple(
            SkidChaosSpec(
                entity=s.entity,
                dx=s.dx,
                dy=s.dy,
                dyaw=s.dyaw,
                trigger_s=s.trigger_s,
                relative=s.relative,
            )
            for s in cfg.environment.skids
        )

    relays = tuple(
        TopicRelaySpec(
            input_topic=relay.input_topic,
            output_topic=relay.output_topic,
            msg_type=relay.msg_type,
            network=(
                _hydrate_network(relay.network, effective_seed, seed_override)
                if relay.network is not None
                else None
            ),
            payload_mutator=_build_relay_mutator(
                relay,
                effective_seed=effective_seed,
                image_cfg=image,
                odom_cfg=odom_slip,
                imu_cfg=imu,
                scan_cfg=laser_scan,
                actuation_cfg=actuation,
                timestamp_cfg=timestamp,
            ),
        )
        for relay in cfg.relays
    )

    return ChaosProfile(
        name=name,
        seed=effective_seed,
        network=network,
        agent_link=agent_link,
        image=image,
        detection=detection,
        odom_slip=odom_slip,
        imu=imu,
        laser_scan=laser_scan,
        actuation=actuation,
        timestamp=timestamp,
        process_faults=process_faults,
        compute_stress=compute_stress,
        obstacles=obstacles,
        wrenches=wrenches,
        skids=skids,
        relays=relays,
    )
