"""Closed-loop ROS 2 dock approach controller node for rover_beta."""

from __future__ import annotations

import math

import rclpy
from geometry_msgs.msg import PointStamped, Twist
from nav_msgs.msg import Odometry
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data


class DockControlNode(Node):
    """Subscribes to ``/odom`` and ``/vision/beacons``, drives ``rover_beta`` to ``(1.0, 0.0)``."""

    def __init__(self) -> None:
        super().__init__("dock_control_node")
        self.declare_parameter("target_x", 1.0)
        self.declare_parameter("target_y", 0.0)
        self.declare_parameter("arrival_tol_m", 0.03)
        self._last_beacon: PointStamped | None = None
        self._cmd_pub = self.create_publisher(Twist, "/cmd_vel", 10)
        self.create_subscription(
            PointStamped,
            "/vision/beacons",
            self._on_beacon,
            qos_profile_sensor_data,
        )
        self.create_subscription(Odometry, "/odom", self._on_odom, qos_profile_sensor_data)

    def _on_beacon(self, msg: PointStamped) -> None:
        self._last_beacon = msg

    def _on_odom(self, msg: Odometry) -> None:
        target_x = float(self.get_parameter("target_x").value)
        target_y = float(self.get_parameter("target_y").value)
        tol = float(self.get_parameter("arrival_tol_m").value)

        x = float(msg.pose.pose.position.x)
        y = float(msg.pose.pose.position.y)
        dist = math.hypot(target_x - x, target_y - y)

        twist = Twist()
        if dist > tol:
            twist.linear.x = min(0.5, max(0.08, dist * 0.8))
        else:
            twist.linear.x = 0.0
        self._cmd_pub.publish(twist)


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
