"""Sim-side transparent topic mux isolating robot nodes from chaos relay names."""

from __future__ import annotations

import rclpy
from geometry_msgs.msg import PointStamped
from nav_msgs.msg import Odometry
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import Image


class SimTopicMuxNode(Node):
    """Routes clean or chaos-relayed streams to neutral ``/sim_mux/*`` topics."""

    def __init__(self) -> None:
        super().__init__("sim_topic_mux_node")
        self.declare_parameter("override_timeout_s", 0.5)
        self.declare_parameter("beacon_override_active_s", 2.0)

        self._last_slip_odom_t: float | None = None
        self._last_stamp_odom_t: float | None = None
        self._last_chaos_image_t: float | None = None
        self._last_chaos_beacon_t: float | None = None

        self._odom_pub = self.create_publisher(Odometry, "/sim_mux/odom", 10)
        self._image_pub = self.create_publisher(Image, "/sim_mux/camera/image_raw", 10)
        self._beacon_pub = self.create_publisher(PointStamped, "/sim_mux/beacons", 10)

        self.create_subscription(Odometry, "/odom", self._on_clean_odom, qos_profile_sensor_data)
        self.create_subscription(
            Odometry, "/odom/chaos_slip", self._on_slip_odom, qos_profile_sensor_data
        )
        self.create_subscription(
            Odometry, "/odom/chaos_stamp", self._on_stamp_odom, qos_profile_sensor_data
        )

        self.create_subscription(
            Image, "/camera/image_raw", self._on_clean_image, qos_profile_sensor_data
        )
        self.create_subscription(
            Image, "/camera/image_raw/chaos", self._on_chaos_image, qos_profile_sensor_data
        )

        self.create_subscription(
            PointStamped, "/vision/beacons", self._on_clean_beacon, qos_profile_sensor_data
        )
        self.create_subscription(
            PointStamped,
            "/vision/beacons/chaos",
            self._on_chaos_beacon,
            qos_profile_sensor_data,
        )

    def _now_sim_s(self) -> float:
        return self.get_clock().now().nanoseconds * 1e-9

    def _on_slip_odom(self, msg: Odometry) -> None:
        self._last_slip_odom_t = self._now_sim_s()
        self._odom_pub.publish(msg)

    def _on_stamp_odom(self, msg: Odometry) -> None:
        now = self._now_sim_s()
        self._last_stamp_odom_t = now
        timeout_s = float(self.get_parameter("override_timeout_s").value)
        if self._last_slip_odom_t is not None and (now - self._last_slip_odom_t) <= timeout_s:
            return
        self._odom_pub.publish(msg)

    def _on_clean_odom(self, msg: Odometry) -> None:
        now = self._now_sim_s()
        timeout_s = float(self.get_parameter("override_timeout_s").value)
        if self._last_slip_odom_t is not None and (now - self._last_slip_odom_t) <= timeout_s:
            return
        if self._last_stamp_odom_t is not None and (now - self._last_stamp_odom_t) <= timeout_s:
            return
        self._odom_pub.publish(msg)

    def _on_chaos_image(self, msg: Image) -> None:
        self._last_chaos_image_t = self._now_sim_s()
        self._image_pub.publish(msg)

    def _on_clean_image(self, msg: Image) -> None:
        now = self._now_sim_s()
        timeout_s = float(self.get_parameter("override_timeout_s").value)
        if self._last_chaos_image_t is not None and (now - self._last_chaos_image_t) <= timeout_s:
            return
        self._image_pub.publish(msg)

    def _on_chaos_beacon(self, msg: PointStamped) -> None:
        self._last_chaos_beacon_t = self._now_sim_s()
        self._beacon_pub.publish(msg)

    def _on_clean_beacon(self, msg: PointStamped) -> None:
        now = self._now_sim_s()
        active_s = float(self.get_parameter("beacon_override_active_s").value)
        if (
            self._last_chaos_beacon_t is not None
            and (now - self._last_chaos_beacon_t) <= active_s
        ):
            return
        self._beacon_pub.publish(msg)


def main(args: list[str] | None = None) -> None:
    rclpy.init(args=args)
    node = SimTopicMuxNode()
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
