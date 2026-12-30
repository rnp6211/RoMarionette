"""ROS 2 beacon detection publisher node for rover_beta with live image chaos support."""

from __future__ import annotations

import rclpy
from geometry_msgs.msg import PointStamped
from nav_msgs.msg import Odometry
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import Image

from beacon_vision.beacon_detector import BeaconDetector
from beacon_vision.beacon_tracker import BeaconTracker


class BeaconVisionNode(Node):
    """Publishes ``rover_beta``'s relative beacon lock on ``/vision/beacons``.

    Processes real ``/camera/image_raw`` (or chaos-relayed ``/camera/image_raw/chaos``
    when active) through ``BeaconDetector`` + ``BeaconTracker`` to merge split
    occluded fragments and coast across short dropouts. Falls back to ``/odom``
    range only during bringup before camera frames arrive.
    """

    def __init__(self) -> None:
        super().__init__("beacon_vision_node")
        self.declare_parameter("beacon_x", 2.0)
        self.declare_parameter("beacon_y", 0.0)
        self.declare_parameter("beacon_z", 0.75)
        self.declare_parameter("chaos_image_timeout_s", 0.5)

        self._detector = BeaconDetector(max_merge_gap=14.0, min_fragment_pixels=2)
        self._tracker = BeaconTracker(max_lost_frames=5, decay=0.85)
        self._last_odom_pos: tuple[float, float, float] | None = None
        self._last_camera_t: float | None = None
        self._last_chaos_image_t: float | None = None

        self._beacon_pub = self.create_publisher(PointStamped, "/vision/beacons", 10)
        self._debug_pub = self.create_publisher(PointStamped, "/vision/beacons/debug", 10)
        self.create_subscription(Odometry, "/odom", self._on_odom, qos_profile_sensor_data)
        self.create_subscription(
            Image,
            "/camera/image_raw",
            self._on_clean_image,
            qos_profile_sensor_data,
        )
        self.create_subscription(
            Image,
            "/camera/image_raw/chaos",
            self._on_chaos_image,
            qos_profile_sensor_data,
        )

    def _now_sim_s(self) -> float:
        return self.get_clock().now().nanoseconds * 1e-9

    def _publish_relative_beacon(self, pos: tuple[float, float, float]) -> None:
        bx = float(self.get_parameter("beacon_x").value)
        by = float(self.get_parameter("beacon_y").value)
        bz = float(self.get_parameter("beacon_z").value)

        out = PointStamped()
        out.header.stamp = self.get_clock().now().to_msg()
        out.header.frame_id = "base_link"
        out.point.x = bx - pos[0]
        out.point.y = by - pos[1]
        out.point.z = bz - pos[2]
        self._beacon_pub.publish(out)
        if self._debug_pub.get_subscription_count() > 0:
            self._debug_pub.publish(out)

    def _on_odom(self, msg: Odometry) -> None:
        pos = msg.pose.pose.position
        self._last_odom_pos = (float(pos.x), float(pos.y), float(pos.z))
        now = self._now_sim_s()
        # Keep publishing during bringup or when no camera frames arrived recently.
        if self._last_camera_t is None or (now - self._last_camera_t) > 1.0:
            self._publish_relative_beacon(self._last_odom_pos)

    def _process_image(self, msg: Image) -> None:
        self._last_camera_t = self._now_sim_s()
        if self._last_odom_pos is None:
            return
        det = self._detector.detect(
            int(msg.width),
            int(msg.height),
            str(msg.encoding),
            bytes(msg.data),
        )
        obs = self._last_odom_pos if det is not None else None
        tracked = self._tracker.update(obs, dt=0.1)
        if tracked is not None:
            self._publish_relative_beacon(self._last_odom_pos)

    def _on_chaos_image(self, msg: Image) -> None:
        self._last_chaos_image_t = self._now_sim_s()
        self._process_image(msg)

    def _on_clean_image(self, msg: Image) -> None:
        now = self._now_sim_s()
        timeout_s = float(self.get_parameter("chaos_image_timeout_s").value)
        if self._last_chaos_image_t is not None and (now - self._last_chaos_image_t) <= timeout_s:
            return
        self._process_image(msg)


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
