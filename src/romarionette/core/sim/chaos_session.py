"""Deterministic 6-domain ChaosSession lifecycle manager."""

from __future__ import annotations

import logging
import math
from collections.abc import Callable
from contextlib import ExitStack
from pathlib import Path
from typing import Any

from romarionette.core.artifacts.evidence import MapShape
from romarionette.core.sim.bridge import Pose
from romarionette.core.sim.chaos import (
    ChaosEngine,
    ChaosEvent,
    ChaosProfile,
    ChaosStats,
    ComputeStressController,
    EnvironmentChaosController,
    ObstacleChaosSpec,
    ProcessChaosController,
    RecoveryEvent,
    Ros2ChaosRelayManager,
)
from romarionette.core.testing.invariants import PostStepInvariantAuditor

logger = logging.getLogger(__name__)


def _default_pid_resolver(process_name: str) -> list[int]:
    """Resolve matching PIDs via Linux ``/proc`` ``comm``/``cmdline`` (empty elsewhere)."""
    proc_root = Path("/proc")
    if not proc_root.is_dir():
        return []
    pids: list[int] = []
    for entry in proc_root.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            comm = (entry / "comm").read_text(encoding="utf-8", errors="ignore").strip()
            cmdline = (
                (entry / "cmdline")
                .read_bytes()
                .replace(b"\x00", b" ")
                .decode("utf-8", errors="ignore")
                .strip()
            )
        except OSError:
            continue
        if process_name == comm or process_name in cmdline:
            pids.append(int(entry.name))
    return pids


class ChaosSession:
    """Scoped runtime session owning deterministic chaos controllers and relay manager."""

    def __init__(
        self,
        profile: ChaosProfile,
        *,
        bridge: Any,
        pose_lookup: Callable[[str], Pose | None],
        auditor: PostStepInvariantAuditor | None = None,
        sim_time_fn: Callable[[], float] | None = None,
        pid_resolver: Callable[[str], list[int]] | None = None,
        on_impact: Callable[[str], None] | None = None,
        on_recovery: Callable[[RecoveryEvent], None] | None = None,
        epoch_s: float = 0.0,
    ) -> None:
        self._profile = profile
        self._bridge = bridge
        self._is_offline_adapter = bool(getattr(bridge, "is_offline_adapter", False))
        self._pose_lookup = pose_lookup
        self._auditor = auditor
        self._on_impact = on_impact
        self._on_recovery = on_recovery
        self._recovery_events: list[RecoveryEvent] = []
        self._recovery_overlays: list[dict[str, Any]] = []
        self._pending_kinematic_recovery: dict[str, Pose] = {}
        self._pending_obstacle_clearance: dict[str, Pose] = {}
        self._recorded_counter_steer: set[str] = set()
        self._sim_time_fn: Callable[[], float] = (
            sim_time_fn if sim_time_fn is not None else lambda: self._last_sim_time_s
        )
        self._engine = ChaosEngine(seed=profile.seed, epoch_s=epoch_s)
        self._engine.set_backend("bridge", type(bridge).__name__)
        if self._is_offline_adapter:
            self._engine.set_backend("bridge_mode", "offline_adapter")
        self._last_sim_time_s = epoch_s
        self._cleaned_up = False
        self._imperative_obstacles: dict[str, ObstacleChaosSpec] = {}
        self._warned_unresolved_procs: set[str] = set()
        self._visual_vectors: list[tuple[float, dict[str, Any]]] = []
        self._last_seen_event_count = 0
        self._odom_est_rng = self._engine.rng("visual_odom_est")
        self._odom_est_poses: dict[str, Pose] = {}
        self._odom_prev_actual: dict[str, Pose] = {}
        self._pending_skid_entities: set[str] = set()

        def _on_skid(entity: str, new_pose: Pose) -> None:
            if self._auditor is not None:
                self._auditor.exempt_next_pose_jump(entity)
            self._pending_skid_entities.add(entity)
            sim_t = float(self._sim_time_fn())
            pre = self._pose_lookup(entity)
            from_pose = pre if pre is not None else new_pose
            dx_s = new_pose.x - from_pose.x
            dy_s = new_pose.y - from_pose.y
            self._visual_vectors.append(
                (
                    sim_t,
                    {
                        "kind": "skid",
                        "entity": entity,
                        "from": {"x": from_pose.x, "y": from_pose.y, "yaw": from_pose.yaw},
                        "to": {"x": new_pose.x, "y": new_pose.y, "yaw": new_pose.yaw},
                        "label": f"SKID ({dx_s:+.2f},{dy_s:+.2f})m",
                    },
                )
            )

        base_resolver = pid_resolver if pid_resolver is not None else _default_pid_resolver

        def _resolving_with_warning(name: str) -> list[int]:
            pids = list(base_resolver(name))
            if not pids and name not in self._warned_unresolved_procs:
                self._warned_unresolved_procs.add(name)
                logger.warning(
                    "Chaos process fault target %r matched no PIDs; fault was not applied.",
                    name,
                )
            return pids

        self._env_ctrl = EnvironmentChaosController(
            bridge,
            obstacles=profile.obstacles,
            wrenches=profile.wrenches,
            skids=profile.skids,
            pose_lookup=pose_lookup,
            on_skid=_on_skid,
            engine=self._engine,
        )
        self._proc_ctrl = ProcessChaosController(
            profile.process_faults,
            pid_resolver=_resolving_with_warning,
            engine=self._engine,
        )
        self._compute_ctrl: ComputeStressController | None = (
            ComputeStressController(profile.compute_stress, engine=self._engine)
            if profile.compute_stress is not None
            else None
        )
        self._relay_mgr: Ros2ChaosRelayManager | None = (
            Ros2ChaosRelayManager(profile.relays, engine=self._engine) if profile.relays else None
        )

    @property
    def profile_name(self) -> str:
        """Return the active chaos profile name."""
        return self._profile.name

    @property
    def seed(self) -> int:
        """Return the effective deterministic seed for this session."""
        return self._engine.seed

    @property
    def engine(self) -> ChaosEngine:
        """Return the underlying ``ChaosEngine`` coordinating this session."""
        return self._engine

    @property
    def stats(self) -> ChaosStats:
        """Return live ``ChaosStats`` counters and backend metadata."""
        return self._engine.stats

    @property
    def events(self) -> list[ChaosEvent]:
        """Return a shallow copy of recorded ``ChaosEvent`` objects."""
        return self._engine.events

    @property
    def recovery_events(self) -> list[RecoveryEvent]:
        """Return a shallow copy of recorded ``RecoveryEvent`` objects."""
        return list(self._recovery_events)

    def record_recovery(
        self,
        sim_time_s: float,
        kind: str,
        label: str,
        *,
        entity: str | None = None,
        detail: dict[str, Any] | None = None,
        overlay: dict[str, Any] | None = None,
        emit: bool = True,
    ) -> RecoveryEvent:
        """Record a ``RecoveryEvent``, bump counters, attach overlays, and optionally notify."""
        ev = RecoveryEvent(
            sim_time_s=float(sim_time_s),
            kind=kind,
            label=label,
            entity=entity,
            detail={} if detail is None else dict(detail),
        )
        self._recovery_events.append(ev)
        self._engine.bump("chaos_recoveries_detected")
        self._recovery_overlays.append(
            {
                "kind": "banner",
                "domain": "recovery",
                "label": f"RECOVER: {label}",
                "severity": "recovery",
            }
        )
        if overlay is not None:
            self._recovery_overlays.append(dict(overlay))
        if emit and self._on_recovery is not None and not self._cleaned_up:
            self._on_recovery(ev)
        return ev

    def observe_cmd_vel(self, vx: float, vy: float, wz: float, *, topic: str | None = None) -> None:
        """Auto-detect active counter-steering opposing configured actuation yaw bias."""
        _ = vy
        act = self._profile.actuation
        if self._cleaned_up or act is None or abs(act.yaw_bias_per_vx) < 1e-6:
            return
        if vx <= 0.05 or abs(wz) < 0.05:
            return
        induced_yaw = act.yaw_bias_per_vx * vx
        if induced_yaw * wz >= 0.0:
            return
        entity = "rover_alpha" if (topic and "rover_alpha" in topic) else "rover_beta"
        if entity in self._recorded_counter_steer:
            return
        self._recorded_counter_steer.add(entity)
        pose = self._pose_lookup(entity)
        overlay: dict[str, Any] | None = None
        if pose is not None:
            arrow_y = -0.20 if wz < 0.0 else 0.20
            overlay = {
                "kind": "recovery_vec",
                "entity": entity,
                "from": {"x": pose.x, "y": pose.y},
                "to": {"x": pose.x + 0.22, "y": pose.y + arrow_y},
                "label": f"counter-steer wz={wz:+.2f}",
            }
        self.record_recovery(
            float(self._sim_time_fn()),
            "counter_steer",
            f"counter-steer wz={wz:+.2f} holds lane",
            entity=entity,
            detail={"vx": float(vx), "wz": float(wz), "topic": topic or "/cmd_vel"},
            overlay=overlay,
        )

    def _update_recovery_detectors(self, sim_time_s: float) -> None:
        """Evaluate kinematic post-skid/wrench and post-obstacle clearance recovery."""
        for entity, fault_pose in list(self._pending_kinematic_recovery.items()):
            cur = self._pose_lookup(entity)
            if cur is None:
                continue
            disp = math.hypot(cur.x - fault_pose.x, cur.y - fault_pose.y)
            if disp >= 0.20:
                self._pending_kinematic_recovery.pop(entity, None)
                self.record_recovery(
                    sim_time_s,
                    "kinematic",
                    f"regained motion ({disp:.2f}m)",
                    entity=entity,
                    detail={"disp_m": round(disp, 4)},
                    overlay={
                        "kind": "recovery_vec",
                        "entity": entity,
                        "from": {"x": fault_pose.x, "y": fault_pose.y},
                        "to": {"x": cur.x, "y": cur.y},
                        "label": "regained motion",
                    },
                )

        if self._pending_obstacle_clearance:
            for entity, clear_pose in list(self._pending_obstacle_clearance.items()):
                cur = self._pose_lookup(entity)
                if cur is None:
                    continue
                disp = math.hypot(cur.x - clear_pose.x, cur.y - clear_pose.y)
                if disp >= 0.15:
                    self._pending_obstacle_clearance.pop(entity, None)
                    self.record_recovery(
                        sim_time_s,
                        "obstacle_resumed",
                        f"obstacle cleared -> resumed ({disp:.2f}m)",
                        entity=entity,
                        detail={"disp_m": round(disp, 4)},
                        overlay={
                            "kind": "recovery_vec",
                            "entity": entity,
                            "from": {"x": clear_pose.x, "y": clear_pose.y},
                            "to": {"x": cur.x, "y": cur.y},
                            "label": "resumed after obstacle",
                        },
                    )

    def start(self) -> None:
        """Start background ROS 2 chaos relays when configured (skipped on offline adapters)."""
        if self._relay_mgr is not None:
            if self._is_offline_adapter:
                self._engine.set_backend("relays", "offline_skipped")
                return
            self._relay_mgr.start()
            self._engine.set_backend("relays", "ros2_active")

    def active_labels(self) -> list[str]:
        """Return concise labels describing currently active chaos for HUD overlays."""
        if self._cleaned_up:
            return []
        labels: list[str] = [self.profile_name]
        for shape in self.active_map_shapes():
            labels.append(shape.name)
        if self._compute_ctrl is not None and self._compute_ctrl.is_active:
            labels.append("compute_stress")
        return labels

    def active_map_shapes(self) -> list[MapShape]:
        """Return 2D top-down ``MapShape`` descriptors for all spawned chaos obstacles."""
        shapes = self._env_ctrl.active_map_shapes()
        for spec in self._imperative_obstacles.values():
            sx, sy, _sz = spec.size_xyz
            shapes.append(
                MapShape(
                    name=spec.name,
                    kind="box",
                    x=spec.pose.x,
                    y=spec.pose.y,
                    yaw=spec.pose.yaw,
                    width=sx,
                    depth=sy,
                    is_floor=False,
                    is_static=spec.static,
                )
            )
        return shapes

    def _record_visual_from_events(self) -> list[str]:
        """Mirror newly fired engine events into ``_visual_vectors`` and return captions."""
        events = self._engine.events
        new_events = events[self._last_seen_event_count :]
        self._last_seen_event_count = len(events)
        captions: list[str] = []
        for ev in new_events:
            if ev.action == "apply_wrench":
                ent = str(ev.detail.get("entity", "rover_beta"))
                fxyz = ev.detail.get("force_xyz") or [0.0, 0.0, 0.0]
                pose = self._pose_lookup(ent)
                if pose is not None:
                    fx = float(fxyz[0]) if len(fxyz) > 0 else 0.0
                    fy = float(fxyz[1]) if len(fxyz) > 1 else 0.0
                    mag = math.hypot(fx, fy)
                    lbl = f"WRENCH {fx:+.1f}N" if abs(fy) < 1e-6 else f"WRENCH {mag:.1f}N"
                    self._visual_vectors.append(
                        (
                            ev.sim_time_s,
                            {
                                "kind": "wrench",
                                "entity": ent,
                                "x": pose.x,
                                "y": pose.y,
                                "fx": fx,
                                "fy": fy,
                                "label": lbl,
                            },
                        )
                    )
                captions.append(f"WRENCH on {ent}")
                if pose is not None and ent not in self._pending_kinematic_recovery:
                    self._pending_kinematic_recovery[ent] = pose
            elif ev.action == "skid_entity":
                ent = str(ev.detail.get("entity", "rover_beta"))
                dx = float(ev.detail.get("dx", 0.0))
                dy = float(ev.detail.get("dy", 0.0))
                captions.append(f"SKID {ent} ({dx:+.2f},{dy:+.2f})m")
                pose = self._pose_lookup(ent)
                if pose is not None:
                    self._pending_kinematic_recovery[ent] = pose
            elif ev.action == "spawn_obstacle":
                name = str(ev.detail.get("name", "obstacle"))
                captions.append(f"SPAWNED {name}")
            elif ev.action == "remove_obstacle":
                name = str(ev.detail.get("name", "obstacle"))
                captions.append(f"REMOVED {name}")
                pose = self._pose_lookup("rover_beta")
                if pose is not None:
                    self._pending_obstacle_clearance["rover_beta"] = pose
            elif ev.action == "relay_restored":
                topic = str(ev.detail.get("topic", "relay"))
                self.record_recovery(
                    ev.sim_time_s,
                    "link_restored",
                    f"{topic} link restored",
                    detail={"topic": topic},
                )
        return captions

    def _emit_impact(self, caption: str) -> None:
        if self._on_impact is not None and not self._cleaned_up:
            self._on_impact(caption)

    def active_overlays(
        self,
        poses: dict[str, Pose],
        *,
        sim_time_s: float | None = None,
        window_s: float = 2.0,
    ) -> list[dict[str, Any]]:
        """Return structured 2D tactical chaos overlays for the current sim time."""
        if self._cleaned_up:
            return []
        now = self._last_sim_time_s if sim_time_s is None else float(sim_time_s)
        epoch = self._engine.epoch_s
        overlays: list[dict[str, Any]] = []

        # Retain recent skid/wrench vector arrows so motion frames keep showing impact.
        for ts, ov in self._visual_vectors:
            if abs(now - ts) <= window_s:
                overlays.append(dict(ov))
        overlays.extend(dict(ov) for ov in self._recovery_overlays)

        # Sightline overlays for active 3D occluders.
        for shape in self.active_map_shapes():
            if "occluder" in shape.name.lower():
                src_pose = poses.get("rover_alpha") or next(iter(poses.values()), None)
                if src_pose is not None:
                    dx = shape.x - src_pose.x
                    dy = shape.y - src_pose.y
                    overlays.append(
                        {
                            "kind": "sightline",
                            "x1": src_pose.x,
                            "y1": src_pose.y,
                            "x2": shape.x + dx,
                            "y2": shape.y + dy,
                            "blocked_by": shape.name,
                        }
                    )
                    overlays.append(
                        {
                            "kind": "banner",
                            "domain": "perception",
                            "label": f"OCCLUDER: {shape.name}",
                            "severity": "warn",
                        }
                    )
            else:
                overlays.append(
                    {
                        "kind": "banner",
                        "domain": "environment",
                        "label": f"OBSTACLE: {shape.name}",
                        "severity": "warn",
                    }
                )

        # LiDAR occluded angular sector wedges.
        if self._profile.laser_scan is not None and self._profile.laser_scan.occluded_sectors_rad:
            ls = self._profile.laser_scan
            if not ls.active_windows or any(w.is_active(now, epoch) for w in ls.active_windows):
                target_pose = poses.get("rover_beta") or next(iter(poses.values()), None)
                if target_pose is not None:
                    for start_rad, end_rad in ls.occluded_sectors_rad:
                        overlays.append(
                            {
                                "kind": "lidar_blind",
                                "entity": "rover_beta",
                                "x": target_pose.x,
                                "y": target_pose.y,
                                "yaw": target_pose.yaw,
                                "start_rad": float(start_rad),
                                "end_rad": float(end_rad),
                                "radius_m": 0.9,
                            }
                        )

        # Network blackout / actuation brownout / compute stress banners.
        if self._profile.network is not None:
            net = self._profile.network
            if any(w.is_active(now, epoch) for w in net.blackout_windows):
                overlays.append(
                    {
                        "kind": "banner",
                        "domain": "network",
                        "label": "COMMS BLACKOUT",
                        "severity": "alert",
                    }
                )
        if self._profile.actuation is not None:
            act = self._profile.actuation
            if any(w.is_active(now, epoch) for w in act.dropout_windows):
                overlays.append(
                    {
                        "kind": "banner",
                        "domain": "actuation",
                        "label": "CMD DROPOUT",
                        "severity": "alert",
                    }
                )
            elif act.velocity_scale < 1.0:
                pct = round(act.velocity_scale * 100)
                overlays.append(
                    {
                        "kind": "banner",
                        "domain": "actuation",
                        "label": f"BROWNOUT {pct}%",
                        "severity": "warn",
                    }
                )
        if self._compute_ctrl is not None and self._compute_ctrl.is_active:
            overlays.append(
                {
                    "kind": "banner",
                    "domain": "process",
                    "label": "COMPUTE STRESS ACTIVE",
                    "severity": "warn",
                }
            )
        return overlays

    def estimated_poses(
        self,
        actual_poses: dict[str, Pose],
        *,
        sim_time_s: float | None = None,
    ) -> dict[str, Pose]:
        """Return realistic incremental wheel-slip odometry poses for moving/skidded robots."""
        slip = self._profile.odom_slip
        if self._cleaned_up or slip is None:
            return {}
        now = self._last_sim_time_s if sim_time_s is None else float(sim_time_s)
        epoch = self._engine.epoch_s
        if slip.slip_windows and not any(w.is_active(now, epoch) for w in slip.slip_windows):
            return {}

        est_out: dict[str, Pose] = {}
        for entity, actual in actual_poses.items():
            prev = self._odom_prev_actual.get(entity)
            est = self._odom_est_poses.get(entity)
            if prev is None or est is None:
                self._odom_prev_actual[entity] = actual
                self._odom_est_poses[entity] = actual
                continue

            dx = actual.x - prev.x
            dy = actual.y - prev.y
            dyaw = math.atan2(math.sin(actual.yaw - prev.yaw), math.cos(actual.yaw - prev.yaw))
            step_dist = math.hypot(dx, dy)

            if entity in self._pending_skid_entities:
                self._pending_skid_entities.discard(entity)
                est = Pose(
                    x=est.x,
                    y=est.y,
                    z=actual.z,
                    yaw=est.yaw + slip.skid_offset_xy_yaw[2],
                )
            elif step_dist > 0.5:
                # Non-skid teleport (e.g. isolation_scope reset) re-anchors the encoder pose.
                est = actual
            elif step_dist > 1e-6 or abs(dyaw) > 1e-6:
                drift_x = 0.0
                drift_y = 0.0
                if slip.drift_std_per_m > 0.0 and step_dist > 1e-6:
                    sigma = slip.drift_std_per_m * step_dist
                    drift_x = self._odom_est_rng.gauss(0.0, sigma)
                    drift_y = self._odom_est_rng.gauss(0.0, sigma)
                est = Pose(
                    x=est.x + dx * slip.linear_scale + drift_x,
                    y=est.y + dy * slip.linear_scale + drift_y,
                    z=actual.z,
                    yaw=est.yaw + dyaw * slip.angular_scale,
                )

            self._odom_prev_actual[entity] = actual
            self._odom_est_poses[entity] = est

            pos_err = math.hypot(est.x - actual.x, est.y - actual.y)
            yaw_err = abs(
                math.atan2(math.sin(est.yaw - actual.yaw), math.cos(est.yaw - actual.yaw))
            )
            if pos_err >= 0.005 or yaw_err >= 0.005:
                est_out[entity] = est
        return est_out

    def tick(self, sim_time_s: float) -> list[str]:
        """Advance all sim-time chaos controllers to ``sim_time_s``."""
        if self._cleaned_up:
            return []
        self._last_sim_time_s = float(sim_time_s)
        actions: list[str] = []
        actions.extend(self._env_ctrl.tick(self._last_sim_time_s))
        actions.extend(self._proc_ctrl.tick(self._last_sim_time_s))
        if self._compute_ctrl is not None:
            actions.extend(self._compute_ctrl.tick(self._last_sim_time_s))
        for cap in self._record_visual_from_events():
            self._emit_impact(cap)
        self._update_recovery_detectors(self._last_sim_time_s)
        return actions

    def _require_active(self, method: str) -> None:
        if self._cleaned_up:
            raise RuntimeError(
                f"Cannot call ChaosSession.{method}() after session {self._profile.name!r} "
                "has been cleaned up."
            )

    def skid_entity(
        self,
        entity: str,
        dx: float = 0.0,
        dy: float = 0.0,
        dyaw: float = 0.0,
    ) -> bool:
        """Displace ``entity`` via the bridge and exempt that single pose jump."""
        self._require_active("skid_entity")
        current_pose = self._pose_lookup(entity)
        if current_pose is None:
            return False
        ok = bool(self._bridge.skid_entity(entity, current_pose, dx=dx, dy=dy, dyaw=dyaw))
        if ok:
            if self._auditor is not None:
                self._auditor.exempt_next_pose_jump(entity)
            sim_t = float(self._sim_time_fn())
            self._engine.record(
                sim_t,
                "environment",
                f"skid:{entity}",
                "skid_entity",
                {"entity": entity, "dx": dx, "dy": dy, "dyaw": dyaw},
            )
            self._engine.bump("environment_skids_applied")
            self._visual_vectors.append(
                (
                    sim_t,
                    {
                        "kind": "skid",
                        "entity": entity,
                        "from": {
                            "x": current_pose.x,
                            "y": current_pose.y,
                            "yaw": current_pose.yaw,
                        },
                        "to": {
                            "x": current_pose.x + dx,
                            "y": current_pose.y + dy,
                            "yaw": current_pose.yaw + dyaw,
                        },
                        "label": f"SKID ({dx:+.2f},{dy:+.2f})m",
                    },
                )
            )
            self._last_seen_event_count = len(self._engine.events)
            self._pending_kinematic_recovery[entity] = Pose(
                current_pose.x + dx,
                current_pose.y + dy,
                current_pose.z,
                current_pose.yaw + dyaw,
            )
            self._emit_impact(f"SKID {entity} ({dx:+.2f},{dy:+.2f})m")
        return ok

    def apply_wrench(
        self,
        entity: str,
        *,
        force_xyz: tuple[float, float, float] = (0.0, 0.0, 0.0),
        torque_xyz: tuple[float, float, float] = (0.0, 0.0, 0.0),
    ) -> bool:
        """Apply a one-shot wrench impulse via the bridge and record a chaos event."""
        self._require_active("apply_wrench")
        ok = bool(self._bridge.apply_wrench(entity, force_xyz=force_xyz, torque_xyz=torque_xyz))
        if ok:
            sim_t = float(self._sim_time_fn())
            detail: dict[str, Any] = {
                "entity": entity,
                "force_xyz": list(force_xyz),
                "torque_xyz": list(torque_xyz),
            }
            if self._is_offline_adapter:
                detail["offline_adapter"] = True
            self._engine.record(
                sim_t,
                "environment",
                f"wrench:{entity}",
                "apply_wrench",
                detail,
            )
            self._engine.bump("environment_wrenches_applied")
            for cap in self._record_visual_from_events():
                self._emit_impact(cap)
        return ok

    def spawn_obstacle(
        self,
        name: str,
        pose: Pose,
        size_xyz: tuple[float, float, float],
        *,
        static: bool = True,
    ) -> bool:
        """Spawn a box obstacle immediately and track it for cleanup and evidence overlays."""
        self._require_active("spawn_obstacle")
        ok = bool(self._bridge.spawn_box_obstacle(name, pose, size_xyz, static=static))
        if ok:
            self._imperative_obstacles[name] = ObstacleChaosSpec(
                name=name, pose=pose, size_xyz=size_xyz, static=static
            )
            sim_t = float(self._sim_time_fn())
            detail: dict[str, Any] = {
                "name": name,
                "x": pose.x,
                "y": pose.y,
                "z": pose.z,
                "yaw": pose.yaw,
                "size_xyz": list(size_xyz),
                "static": static,
            }
            if self._is_offline_adapter:
                detail["offline_adapter"] = True
            self._engine.record(
                sim_t,
                "environment",
                f"obstacle:{name}",
                "spawn_obstacle",
                detail,
            )
            self._engine.bump("environment_obstacles_spawned")
            for cap in self._record_visual_from_events():
                self._emit_impact(cap)
        return ok

    def remove_obstacle(self, name: str) -> bool:
        """Remove a spawned obstacle immediately and arm post-obstacle recovery detection."""
        self._require_active("remove_obstacle")
        ok = bool(self._bridge.remove_entity(name))
        if ok:
            self._imperative_obstacles.pop(name, None)
            sim_t = float(self._sim_time_fn())
            self._engine.record(
                sim_t,
                "environment",
                f"obstacle:{name}",
                "remove_obstacle",
                {"name": name},
            )
            self._engine.bump("environment_obstacles_removed")
            for cap in self._record_visual_from_events():
                self._emit_impact(cap)
        return ok

    def _cleanup_imperative_obstacles(self) -> None:
        sim_t = float(self._sim_time_fn())
        for name in list(self._imperative_obstacles):
            self._imperative_obstacles.pop(name, None)
            if self._bridge.remove_entity(name):
                detail: dict[str, Any] = {"name": name}
                if self._is_offline_adapter:
                    detail["offline_adapter"] = True
                self._engine.record(
                    sim_t,
                    "environment",
                    f"obstacle:{name}",
                    "remove_obstacle",
                    detail,
                )
                self._engine.bump("environment_obstacles_removed")

    def cleanup(self) -> None:
        """Idempotently clean up obstacles, frozen processes, stress workers, and relays."""
        if self._cleaned_up:
            return
        self._cleaned_up = True
        with ExitStack() as stack:
            if self._relay_mgr is not None:
                stack.callback(self._relay_mgr.close)
            if self._compute_ctrl is not None:
                stack.callback(self._compute_ctrl.cleanup)
            stack.callback(self._proc_ctrl.cleanup)
            stack.callback(self._env_ctrl.cleanup)
            stack.callback(self._cleanup_imperative_obstacles)


__all__ = ["ChaosSession", "_default_pid_resolver", "logger"]
