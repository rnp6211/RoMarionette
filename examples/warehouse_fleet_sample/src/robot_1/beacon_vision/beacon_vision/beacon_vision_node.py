"""ROS 2 beacon detection publisher node for rover_alpha."""

from __future__ import annotations

import rclpy
from geometry_msgs.msg import PointStamped
from nav_msgs.msg import Odometry
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data


class BeaconVisionNode(Node):
    """Subscribes to ``/rover_alpha/odom`` and publishes relative beacon lock on ``/vision/beacons``."""

    def __init__(self) -> None:
        super().__init__("beacon_vision_node")
        self.declare_parameter("beacon_x", 2.0)
        self.declare_parameter("beacon_y", 0.0)
        self.declare_parameter("beacon_z", 0.75)
        self._beacon_pub = self.create_publisher(PointStamped, "/vision/beacons", 10)
        self._debug_pub = self.create_publisher(PointStamped, "/vision/beacons/debug", 10)
        self.create_subscription(
            Odometry,
            "/rover_alpha/odom",
            self._on_odom,
            qos_profile_sensor_data,
        )

    def _on_odom(self, msg: Odometry) -> None:
        bx = float(self.get_parameter("beacon_x").value)
        by = float(self.get_parameter("beacon_y").value)
        bz = float(self.get_parameter("beacon_z").value)

        pos = msg.pose.pose.position
        out = PointStamped()
        out.header.stamp = self.get_clock().now().to_msg()
        out.header.frame_id = "base_link"
        out.point.x = bx - float(pos.x)
        out.point.y = by - float(pos.y)
        out.point.z = bz - float(pos.z)
        self._beacon_pub.publish(out)
        if self._debug_pub.get_subscription_count() > 0:
            self._debug_pub.publish(out)


def main(args: list[str] | None = None) -> None:
    rclpy.init(args=args)
    node = BeaconVisionNode()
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
