"""Closed-loop ROS 2 dock approach controller node with chaos-relay beacon slip recovery."""

from __future__ import annotations

import rclpy
from geometry_msgs.msg import PointStamped, Twist
from nav_msgs.msg import Odometry
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data

from dock_control.approach_controller import compute_dock_recovery_vx


class DockControlNode(Node):
    """Drives ``rover_beta`` to ``(1.0, 0.0)``, consuming chaos-relayed topics when active."""

    def __init__(self) -> None:
        super().__init__("dock_control_node")
        self.declare_parameter("target_x", 1.0)
        self.declare_parameter("target_y", 0.0)
        self.declare_parameter("arrival_tol_m", 0.03)
        self.declare_parameter("beacon_expected_offset_x", 1.0)
        self.declare_parameter("chaos_odom_timeout_s", 0.5)
        self.declare_parameter("chaos_beacon_active_s", 2.0)
        self.declare_parameter("beacon_fresh_s", 0.4)

        self._clean_beacon_x: float | None = None
        self._last_clean_beacon_t: float | None = None
        self._chaos_beacon_x: float | None = None
        self._last_chaos_beacon_t: float | None = None
        self._last_chaos_slip_t: float | None = None
        self._last_chaos_stamp_t: float | None = None

        self._cmd_pub = self.create_publisher(Twist, "/cmd_vel", 10)
        self.create_subscription(
            PointStamped,
            "/vision/beacons",
            self._on_clean_beacon,
            qos_profile_sensor_data,
        )
        self.create_subscription(
            PointStamped,
            "/vision/beacons/chaos",
            self._on_chaos_beacon,
            qos_profile_sensor_data,
        )
        self.create_subscription(Odometry, "/odom", self._on_clean_odom, qos_profile_sensor_data)
        self.create_subscription(
            Odometry,
            "/odom/chaos_slip",
            self._on_chaos_slip_odom,
            qos_profile_sensor_data,
        )
        self.create_subscription(
            Odometry,
            "/odom/chaos_stamp",
            self._on_chaos_stamp_odom,
            qos_profile_sensor_data,
        )

    def _now_sim_s(self) -> float:
        return self.get_clock().now().nanoseconds * 1e-9

    def _on_clean_beacon(self, msg: PointStamped) -> None:
        self._clean_beacon_x = float(msg.point.x)
        self._last_clean_beacon_t = self._now_sim_s()

    def _on_chaos_beacon(self, msg: PointStamped) -> None:
        self._chaos_beacon_x = float(msg.point.x)
        self._last_chaos_beacon_t = self._now_sim_s()

    def _active_beacon_x(self, now: float) -> float | None:
        active_s = float(self.get_parameter("chaos_beacon_active_s").value)
        fresh_s = float(self.get_parameter("beacon_fresh_s").value)
        if self._last_chaos_beacon_t is not None and (now - self._last_chaos_beacon_t) <= active_s:
            if (now - self._last_chaos_beacon_t) <= fresh_s:
                return self._chaos_beacon_x
            return None
        if self._last_clean_beacon_t is not None and (now - self._last_clean_beacon_t) <= fresh_s:
            return self._clean_beacon_x
        return None

    def _drive_from_odom(self, msg: Odometry, *, odom_is_slipped: bool) -> None:
        now = self._now_sim_s()
        target_x = float(self.get_parameter("target_x").value)
        tol = float(self.get_parameter("arrival_tol_m").value)
        beacon_offset_x = float(self.get_parameter("beacon_expected_offset_x").value)

        odom_x = float(msg.pose.pose.position.x)
        beacon_rel_x = self._active_beacon_x(now)

        twist = Twist()
        twist.linear.x = compute_dock_recovery_vx(
            odom_x,
            target_x=target_x,
            arrival_tol_m=tol,
            beacon_rel_x=beacon_rel_x,
            beacon_expected_offset_x=beacon_offset_x,
            odom_is_slipped=odom_is_slipped,
        )
        self._cmd_pub.publish(twist)

    def _on_chaos_slip_odom(self, msg: Odometry) -> None:
        self._last_chaos_slip_t = self._now_sim_s()
        self._drive_from_odom(msg, odom_is_slipped=True)

    def _on_chaos_stamp_odom(self, msg: Odometry) -> None:
        now = self._now_sim_s()
        self._last_chaos_stamp_t = now
        timeout_s = float(self.get_parameter("chaos_odom_timeout_s").value)
        if self._last_chaos_slip_t is not None and (now - self._last_chaos_slip_t) <= timeout_s:
            return
        self._drive_from_odom(msg, odom_is_slipped=False)

    def _on_clean_odom(self, msg: Odometry) -> None:
        now = self._now_sim_s()
        timeout_s = float(self.get_parameter("chaos_odom_timeout_s").value)
        if self._last_chaos_slip_t is not None and (now - self._last_chaos_slip_t) <= timeout_s:
            return
        if self._last_chaos_stamp_t is not None and (now - self._last_chaos_stamp_t) <= timeout_s:
            return
        self._drive_from_odom(msg, odom_is_slipped=False)


def main(args: list[str] | None = None) -> None:
    rclpy.init(args=args)
    node = DockControlNode()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    main()
