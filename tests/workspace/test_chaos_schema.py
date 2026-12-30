"""TDD tests for `marionette.yaml` `chaos:` schema and profile hydration."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from romarionette.core.sim.bridge import Pose
from romarionette.core.sim.chaos import (
    ActuationChaosConfig,
    AgentLinkChaosConfig,
    ChaosProfile,
    ComputeStressConfig,
    DetectionChaosConfig,
    ImageChaosConfig,
    ImuChaosConfig,
    LaserScanChaosConfig,
    NetworkFaultConfig,
    ObstacleChaosSpec,
    OdomSlipConfig,
    ProcessFaultSpec,
    SimWindow,
    SkidChaosSpec,
    TimestampChaosConfig,
    TopicRelaySpec,
    WrenchChaosSpec,
    hydrate_chaos_profile,
    resolve_agent_chaos_config,
)
from romarionette.core.workspace.schema import (
    AgentLinkChaosYamlConfig,
    ChaosProfileConfig,
    load_workspace_config,
)


def _write_manifest(tmp_path: Path, extra_yaml: str) -> Path:
    manifest = tmp_path / "marionette.yaml"
    manifest.write_text(
        f"""version: 1
project: chaos-test-bot
target:
  profile: humble-fortress
  ubuntu: "22.04"
  ros_distro: humble
  gazebo: fortress
{extra_yaml}
""",
        encoding="utf-8",
    )
    return manifest


def test_chaos_schema_accepts_all_six_domains_and_compute_stress(tmp_path: Path) -> None:
    """Full 6-domain + compute_stress + relays YAML loads strictly and hydrates cleanly."""
    manifest = _write_manifest(
        tmp_path,
        """
chaos:
  profiles:
    full_storm:
      seed: 101
      network:
        latency_ms: 45.0
        jitter_ms: 10.0
        spike_prob: 0.1
        spike_ms: 120.0
        drop_rate: 0.05
        burst_enter_prob: 0.02
        burst_exit_prob: 0.4
        blackout_windows:
          - start_s: 2.0
            end_s: 4.0
            relative: true
        duplicate_rate: 0.03
        freeze_windows:
          - start_s: 6.0
            end_s: 7.5
            relative: false
      agent_link:
        disconnect_windows:
          - start_s: 1.0
            end_s: 2.5
        drop_rate: 0.1
        heartbeat_drop_rate: 0.25
        delay_ms: 30.0
        duplicate_rate: 0.05
      perception:
        image:
          occluder_count: 2
          occluder_area_frac: 0.15
          occluder_fill: gray
          bar_count: 1
          bar_width_frac: 0.1
          bar_orientation: horizontal
          brightness_scale: 0.8
          contrast_scale: 1.2
          salt_pepper_rate: 0.01
          gaussian_noise_std: 4.0
          blur_radius: 1
          freeze_windows:
            - start_s: 3.0
              end_s: 4.0
          active_windows:
            - start_s: 0.0
              end_s: 10.0
        detection:
          bbox_jitter_px: 3.5
          occlusion_split_rate: 0.1
          occlusion_gap_frac: 0.25
          false_negative_rate: 0.05
          false_positive_rate: 0.02
          fp_classes: ["crate", "cone"]
          image_size: [1280, 720]
          class_flip_rate: 0.05
          id_reset_rate: 0.1
          dropout_windows:
            - start_s: 5.0
              end_s: 5.5
      physics:
        odom_slip:
          linear_scale: 0.9
          angular_scale: 1.1
          skid_offset_xy_yaw: [0.05, -0.02, 0.01]
          drift_std_per_m: 0.02
          slip_windows:
            - start_s: 1.0
              end_s: 3.0
        imu:
          wz_bias_rad_s: 0.03
          wz_noise_std: 0.01
          accel_noise_std: 0.05
          spike_prob: 0.02
          spike_rad_s: 0.4
          active_windows:
            - start_s: 0.5
              end_s: 8.0
        laser_scan:
          range_noise_std_m: 0.02
          ray_drop_rate: 0.05
          drop_value: 0.0
          phantom_spike_rate: 0.01
          phantom_range_m: 0.4
          occluded_sectors_rad: [[-0.5, 0.5]]
          active_windows:
            - start_s: 2.0
              end_s: 6.0
      actuation:
        deadzone_vx: 0.05
        deadzone_wz: 0.02
        velocity_scale: 0.85
        max_vx: 0.7
        max_wz: 1.2
        yaw_bias_per_vx: 0.05
        dropout_windows:
          - start_s: 4.0
            end_s: 4.5
        hold_windows:
          - start_s: 5.0
            end_s: 5.5
      process:
        timestamp:
          stamp_offset_s: -0.15
          stamp_jitter_s: 0.02
          dropped_tf_frames: ["camera_link"]
          active_windows:
            - start_s: 1.0
              end_s: 5.0
        faults:
          - process_name: nav2_controller
            action: freeze
            window:
              start_s: 3.0
              end_s: 4.5
        compute_stress:
          cpu_workers: 2
          cpu_duty_cycle: 0.4
          memory_mb: 32
          allow_high_memory: false
          window:
            start_s: 2.0
            end_s: 6.0
      environment:
        obstacles:
          - name: dropped_pallet
            pose: [2.5, 1.0, 0.0, 1.57]
            size_xyz: [1.0, 0.8, 0.6]
            static: true
            window:
              start_s: 1.0
              end_s: 8.0
        wrenches:
          - entity: robot_base
            force_xyz: [15.0, 0.0, 0.0]
            torque_xyz: [0.0, 0.0, 2.5]
            trigger_s: 3.0
            relative: true
        skids:
          - entity: robot_base
            dx: 0.1
            dy: -0.05
            dyaw: 0.2
            trigger_s: 4.0
            relative: false
      relays:
        - input_topic: /cmd_vel_in
          output_topic: /cmd_vel
          msg_type: geometry_msgs/msg/Twist
          network:
            latency_ms: 20.0
          mutator: cmd_vel
        - input_topic: /scan_raw
          output_topic: /scan
          msg_type: sensor_msgs/msg/LaserScan
          mutator: none
""",
    )

    cfg = load_workspace_config(manifest)
    assert "full_storm" in cfg.chaos.profiles
    profile_cfg = cfg.chaos.profiles["full_storm"]
    assert isinstance(profile_cfg, ChaosProfileConfig)

    profile = hydrate_chaos_profile("full_storm", profile_cfg)
    assert isinstance(profile, ChaosProfile)
    assert profile.name == "full_storm"
    assert profile.seed == 101

    assert isinstance(profile.network, NetworkFaultConfig)
    assert profile.network.latency_ms == 45.0
    assert profile.network.blackout_windows == (SimWindow(2.0, 4.0, True),)
    assert profile.network.freeze_windows == (SimWindow(6.0, 7.5, False),)

    assert isinstance(profile.agent_link, AgentLinkChaosConfig)
    assert profile.agent_link.disconnect_windows == (SimWindow(1.0, 2.5, True),)
    assert profile.agent_link.heartbeat_drop_rate == 0.25

    assert isinstance(profile.image, ImageChaosConfig)
    assert profile.image.occluder_fill == "gray"
    assert profile.image.bar_orientation == "horizontal"

    assert isinstance(profile.detection, DetectionChaosConfig)
    assert profile.detection.fp_classes == ("crate", "cone")
    assert profile.detection.image_size == (1280, 720)

    assert isinstance(profile.odom_slip, OdomSlipConfig)
    assert profile.odom_slip.skid_offset_xy_yaw == (0.05, -0.02, 0.01)

    assert isinstance(profile.imu, ImuChaosConfig)
    assert profile.imu.wz_bias_rad_s == 0.03

    assert isinstance(profile.laser_scan, LaserScanChaosConfig)
    assert profile.laser_scan.occluded_sectors_rad == ((-0.5, 0.5),)

    assert isinstance(profile.actuation, ActuationChaosConfig)
    assert profile.actuation.max_vx == 0.7

    assert isinstance(profile.timestamp, TimestampChaosConfig)
    assert profile.timestamp.dropped_tf_frames == ("camera_link",)

    assert profile.process_faults == (
        ProcessFaultSpec(
            process_name="nav2_controller",
            action="freeze",
            window=SimWindow(3.0, 4.5, True),
        ),
    )
    assert profile.compute_stress == ComputeStressConfig(
        cpu_workers=2,
        cpu_duty_cycle=0.4,
        memory_mb=32,
        allow_high_memory=False,
        window=SimWindow(2.0, 6.0, True),
    )

    assert profile.obstacles == (
        ObstacleChaosSpec(
            name="dropped_pallet",
            pose=Pose(2.5, 1.0, 0.0, 1.57),
            size_xyz=(1.0, 0.8, 0.6),
            static=True,
            window=SimWindow(1.0, 8.0, True),
        ),
    )
    assert profile.wrenches == (
        WrenchChaosSpec(
            entity="robot_base",
            force_xyz=(15.0, 0.0, 0.0),
            torque_xyz=(0.0, 0.0, 2.5),
            trigger_s=3.0,
            relative=True,
        ),
    )
    assert profile.skids == (
        SkidChaosSpec(
            entity="robot_base",
            dx=0.1,
            dy=-0.05,
            dyaw=0.2,
            trigger_s=4.0,
            relative=False,
        ),
    )

    assert len(profile.relays) == 2
    cmd_relay, scan_relay = profile.relays
    assert isinstance(cmd_relay, TopicRelaySpec)
    assert cmd_relay.network is not None
    assert cmd_relay.network.latency_ms == 20.0
    assert cmd_relay.payload_mutator is not None
    twist = SimpleNamespace(linear=SimpleNamespace(x=1.0), angular=SimpleNamespace(z=0.0))
    mutated_twist = cmd_relay.payload_mutator(twist, 1.0)
    assert mutated_twist is twist
    assert twist.linear.x == pytest.approx(0.7)  # 1.0 * 0.85 clamped to max_vx=0.7

    assert scan_relay.network is None
    assert scan_relay.payload_mutator is None


def test_chaos_schema_forbids_unknown_keys(tmp_path: Path) -> None:
    """Unknown keys like `latancy_ms` fail strict validation with ValidationError."""
    manifest = _write_manifest(
        tmp_path,
        """
chaos:
  profiles:
    bad_typo:
      network:
        latancy_ms: 50
""",
    )
    with pytest.raises(ValidationError, match="latancy_ms"):
        load_workspace_config(manifest)


def test_hydrate_chaos_profile_applies_seed_override(tmp_path: Path) -> None:
    """`hydrate_chaos_profile(..., seed_override=...)` overrides profile and sub-config seeds."""
    manifest = _write_manifest(
        tmp_path,
        """
chaos:
  profiles:
    storm:
      seed: 12
      network:
        drop_rate: 0.2
      agent_link:
        drop_rate: 0.3
        seed: 44
      perception:
        image:
          blur_radius: 1
        detection:
          false_negative_rate: 0.1
      physics:
        odom_slip:
          linear_scale: 0.9
        imu:
          wz_bias_rad_s: 0.01
        laser_scan:
          ray_drop_rate: 0.1
      actuation:
        velocity_scale: 0.8
      process:
        timestamp:
          stamp_offset_s: 0.1
      relays:
        - input_topic: /in
          output_topic: /out
          msg_type: std_msgs/msg/String
          network:
            latency_ms: 10.0
""",
    )
    cfg = load_workspace_config(manifest)
    hydrated = hydrate_chaos_profile("storm", cfg.chaos.profiles["storm"], seed_override=999)

    assert hydrated.seed == 999
    assert hydrated.network is not None and hydrated.network.seed == 999
    assert hydrated.agent_link is not None and hydrated.agent_link.seed == 999
    assert hydrated.image is not None and hydrated.image.seed == 999
    assert hydrated.detection is not None and hydrated.detection.seed == 999
    assert hydrated.odom_slip is not None and hydrated.odom_slip.seed == 999
    assert hydrated.imu is not None and hydrated.imu.seed == 999
    assert hydrated.laser_scan is not None and hydrated.laser_scan.seed == 999
    assert hydrated.actuation is not None and hydrated.actuation.seed == 999
    assert hydrated.timestamp is not None and hydrated.timestamp.seed == 999
    assert hydrated.relays[0].network is not None
    assert hydrated.relays[0].network.seed == 999


def test_manifest_without_chaos_section_still_valid(tmp_path: Path) -> None:
    """Existing `marionette.yaml` manifests without a `chaos:` section stay valid."""
    manifest = _write_manifest(tmp_path, "")
    cfg = load_workspace_config(manifest)
    assert cfg.chaos.profiles == {}


def test_resolve_agent_chaos_config_handles_pydantic_and_null_windows(tmp_path: Path) -> None:
    """`resolve_agent_chaos_config` accepts Pydantic models and coerces `disconnect_windows: null`."""
    # 1. JSON spec with null disconnect_windows coerces to empty tuple ()
    resolved_null = resolve_agent_chaos_config(
        '{"disconnect_windows": null, "drop_rate": 0.2}',
        seed=77,
    )
    assert resolved_null == AgentLinkChaosConfig(
        disconnect_windows=(),
        drop_rate=0.2,
        seed=77,
    )

    # 2. Full MarionetteConfig with ChaosProfileConfig
    manifest = _write_manifest(
        tmp_path,
        """
chaos:
  profiles:
    ws_storm:
      seed: 33
      agent_link:
        disconnect_windows:
          - start_s: 1.0
            end_s: 2.0
        heartbeat_drop_rate: 0.4
    network_only:
      network:
        drop_rate: 0.5
""",
    )
    ws_cfg = load_workspace_config(manifest)
    resolved_ws = resolve_agent_chaos_config("ws_storm", workspace_config=ws_cfg)
    assert resolved_ws == AgentLinkChaosConfig(
        disconnect_windows=(SimWindow(1.0, 2.0, True),),
        heartbeat_drop_rate=0.4,
        seed=33,
    )
    resolved_ws_override = resolve_agent_chaos_config(
        "ws_storm",
        seed=888,
        workspace_config=ws_cfg,
    )
    assert resolved_ws_override is not None
    assert resolved_ws_override.seed == 888

    # Profile without agent_link section returns None
    assert resolve_agent_chaos_config("network_only", workspace_config=ws_cfg) is None

    # 3. Direct AgentLinkChaosYamlConfig stored in legacy-style workspace_config.chaos mapping
    direct_ws = SimpleNamespace(
        chaos={
            "direct": AgentLinkChaosYamlConfig(
                drop_rate=0.15,
                delay_ms=25.0,
            )
        }
    )
    resolved_direct = resolve_agent_chaos_config("direct", seed=55, workspace_config=direct_ws)
    assert resolved_direct == AgentLinkChaosConfig(
        disconnect_windows=(),
        drop_rate=0.15,
        delay_ms=25.0,
        seed=55,
    )


def test_hydrate_chaos_profile_builds_all_relay_mutator_types(tmp_path: Path) -> None:
    """All seven TopicRelayYamlConfig mutator types build working payload_mutators."""
    manifest = _write_manifest(
        tmp_path,
        """
chaos:
  profiles:
    relays_all:
      seed: 17
      perception:
        image:
          occluder_count: 1
          occluder_area_frac: 0.25
          occluder_fill: black
      physics:
        odom_slip:
          linear_scale: 0.5
        imu:
          wz_bias_rad_s: 0.25
        laser_scan:
          ray_drop_rate: 1.0
          drop_value: 0.0
      actuation:
        velocity_scale: 0.5
      process:
        timestamp:
          stamp_offset_s: 1.5
      relays:
        - input_topic: /a
          output_topic: /a_out
          msg_type: std_msgs/msg/String
          mutator: none
        - input_topic: /cam
          output_topic: /cam_out
          msg_type: sensor_msgs/msg/Image
          mutator: image
        - input_topic: /odom
          output_topic: /odom_out
          msg_type: nav_msgs/msg/Odometry
          mutator: odom_slip
        - input_topic: /imu
          output_topic: /imu_out
          msg_type: sensor_msgs/msg/Imu
          mutator: imu
        - input_topic: /scan
          output_topic: /scan_out
          msg_type: sensor_msgs/msg/LaserScan
          mutator: laser_scan
        - input_topic: /cmd_vel
          output_topic: /cmd_vel_out
          msg_type: geometry_msgs/msg/Twist
          mutator: cmd_vel
        - input_topic: /hdr
          output_topic: /hdr_out
          msg_type: std_msgs/msg/Header
          mutator: timestamp
""",
    )
    cfg = load_workspace_config(manifest)
    profile = hydrate_chaos_profile("relays_all", cfg.chaos.profiles["relays_all"])
    by_in = {r.input_topic: r for r in profile.relays}

    assert by_in["/a"].payload_mutator is None

    img_msg = SimpleNamespace(width=8, height=8, encoding="mono8", data=bytes([200] * 64))
    assert by_in["/cam"].payload_mutator is not None
    by_in["/cam"].payload_mutator(img_msg, 1.0)
    assert 0 in img_msg.data

    odom_msg = SimpleNamespace(
        pose=SimpleNamespace(
            pose=SimpleNamespace(
                position=SimpleNamespace(x=1.0, y=2.0, z=0.0),
                orientation=SimpleNamespace(x=0.0, y=0.0, z=0.0, w=1.0),
            )
        ),
        twist=SimpleNamespace(
            twist=SimpleNamespace(
                linear=SimpleNamespace(x=2.0, y=0.0, z=0.0),
                angular=SimpleNamespace(x=0.0, y=0.0, z=0.0),
            )
        ),
    )
    assert by_in["/odom"].payload_mutator is not None
    by_in["/odom"].payload_mutator(odom_msg, 1.0)
    assert odom_msg.twist.twist.linear.x == pytest.approx(1.0)

    imu_msg = SimpleNamespace(
        linear_acceleration=SimpleNamespace(x=0.0, y=0.0, z=9.81),
        angular_velocity=SimpleNamespace(x=0.0, y=0.0, z=0.0),
    )
    assert by_in["/imu"].payload_mutator is not None
    by_in["/imu"].payload_mutator(imu_msg, 1.0)
    assert imu_msg.angular_velocity.z == pytest.approx(0.25)

    scan_msg = SimpleNamespace(
        ranges=[1.0, 2.0, 3.0],
        angle_min=0.0,
        angle_increment=0.1,
        range_min=0.1,
        range_max=10.0,
    )
    assert by_in["/scan"].payload_mutator is not None
    by_in["/scan"].payload_mutator(scan_msg, 1.0)
    assert scan_msg.ranges == [0.0, 0.0, 0.0]

    twist_msg = SimpleNamespace(linear=SimpleNamespace(x=1.0), angular=SimpleNamespace(z=2.0))
    assert by_in["/cmd_vel"].payload_mutator is not None
    by_in["/cmd_vel"].payload_mutator(twist_msg, 1.0)
    assert twist_msg.linear.x == pytest.approx(0.5)
    assert twist_msg.angular.z == pytest.approx(1.0)

    hdr_msg = SimpleNamespace(header=SimpleNamespace(stamp=SimpleNamespace(sec=10, nanosec=0)))
    assert by_in["/hdr"].payload_mutator is not None
    by_in["/hdr"].payload_mutator(hdr_msg, 1.0)
    assert hdr_msg.header.stamp.sec == 11
    assert hdr_msg.header.stamp.nanosec == 500_000_000


def test_doctor_validates_chaos_profiles_and_relay_topics(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`run_doctor` emits `chaos_profiles_valid` covering empty, valid, bad relay, and hydration errors."""
    from romarionette.core.workspace import workspace as ws_mod
    from romarionette.core.workspace.workspace import init_workspace, run_doctor

    init_workspace(tmp_path, role="robot", target_profile="humble-fortress")

    # 1. Empty chaos.profiles passes with clear message.
    empty_checks = {c.name: c for c in run_doctor(tmp_path)}
    assert "chaos_profiles_valid" in empty_checks
    assert empty_checks["chaos_profiles_valid"].ok is True
    assert empty_checks["chaos_profiles_valid"].detail == "no chaos profiles declared"

    # 2. Valid chaos profile and valid relay pass.
    _write_manifest(
        tmp_path,
        """
chaos:
  profiles:
    storm:
      seed: 7
      relays:
        - input_topic: /cmd_vel_in
          output_topic: /cmd_vel
          msg_type: geometry_msgs/msg/Twist
          mutator: cmd_vel
""",
    )
    valid_checks = {c.name: c for c in run_doctor(tmp_path)}
    assert valid_checks["chaos_profiles_valid"].ok is True

    # 3. Relay input_topic missing leading '/' fails.
    _write_manifest(
        tmp_path,
        """
chaos:
  profiles:
    bad_in:
      relays:
        - input_topic: cmd_vel_in
          output_topic: /cmd_vel
          msg_type: geometry_msgs/msg/Twist
""",
    )
    bad_in_checks = {c.name: c for c in run_doctor(tmp_path)}
    assert bad_in_checks["chaos_profiles_valid"].ok is False
    assert "input_topic" in bad_in_checks["chaos_profiles_valid"].detail

    # 4. Relay output_topic missing leading '/' fails.
    _write_manifest(
        tmp_path,
        """
chaos:
  profiles:
    bad_out:
      relays:
        - input_topic: /cmd_vel_in
          output_topic: cmd_vel
          msg_type: geometry_msgs/msg/Twist
""",
    )
    bad_out_checks = {c.name: c for c in run_doctor(tmp_path)}
    assert bad_out_checks["chaos_profiles_valid"].ok is False
    assert "output_topic" in bad_out_checks["chaos_profiles_valid"].detail

    # 5. Identical input_topic and output_topic fails.
    _write_manifest(
        tmp_path,
        """
chaos:
  profiles:
    same_topic:
      relays:
        - input_topic: /scan
          output_topic: /scan
          msg_type: sensor_msgs/msg/LaserScan
""",
    )
    same_checks = {c.name: c for c in run_doctor(tmp_path)}
    assert same_checks["chaos_profiles_valid"].ok is False
    assert "/scan" in same_checks["chaos_profiles_valid"].detail

    # 6. Invalid msg_type format (must be pkg/msg/Name) fails.
    for bad_msg_type in ("geometry_msgs/Twist", "geometry_msgs/srv/Trigger", "pkg/msg/"):
        _write_manifest(
            tmp_path,
            f"""
chaos:
  profiles:
    bad_type:
      relays:
        - input_topic: /in
          output_topic: /out
          msg_type: {bad_msg_type}
""",
        )
        type_checks = {c.name: c for c in run_doctor(tmp_path)}
        assert type_checks["chaos_profiles_valid"].ok is False
        assert "msg_type" in type_checks["chaos_profiles_valid"].detail

    # 7. Runtime error from hydrate_chaos_profile fails cleanly with detail.
    _write_manifest(
        tmp_path,
        """
chaos:
  profiles:
    runtime_err:
      seed: 1
""",
    )

    def _boom(_name: str, _cfg: object) -> object:
        raise ValueError("synthetic hydration failure")

    from romarionette.core.workspace import doctor as doctor_mod

    monkeypatch.setattr(doctor_mod, "hydrate_chaos_profile", _boom)
    runtime_checks = {c.name: c for c in run_doctor(tmp_path)}
    assert runtime_checks["chaos_profiles_valid"].ok is False
    assert "synthetic hydration failure" in runtime_checks["chaos_profiles_valid"].detail
