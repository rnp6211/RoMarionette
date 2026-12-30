"""ROS 2 beacon detection publisher node using pure pinhole camera range estimation."""

from __future__ import annotations

import rclpy
from geometry_msgs.msg import PointStamped
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import Image

from beacon_vision.beacon_detector import (
    BeaconDetector,
    estimate_pinhole_range_x,
    smooth_range_ema,
)
from beacon_vision.beacon_tracker import BeaconTracker


class BeaconVisionNode(Node):
    """Publishes ``rover_beta``'s relative beacon lock on ``/vision/beacons``.

    Processes ``/camera/image_raw`` through ``BeaconDetector`` + pinhole range
    estimation + ``BeaconTracker`` to merge split occluded fragments and coast
    across short dropouts without reading ``/odom``.
    """

    def __init__(self) -> None:
        super().__init__("beacon_vision_node")
        self.declare_parameter("hfov_rad", 1.047)
        self.declare_parameter("beacon_diameter_m", 0.20)
        self.declare_parameter("cam_offset_x", 0.20)
        self.declare_parameter("cam_dz", 0.30)
        self.declare_parameter("range_ema_alpha", 0.35)

        self._detector = BeaconDetector(max_merge_gap=14.0, min_fragment_pixels=2)
        self._tracker = BeaconTracker(max_lost_frames=5, decay=0.85)
        self._smoothed_rel_x: float | None = None
        self._beacon_pub = self.create_publisher(PointStamped, "/vision/beacons", 10)
        self._debug_pub = self.create_publisher(PointStamped, "/vision/beacons/debug", 10)
        self.create_subscription(
            Image,
            "/camera/image_raw",
            self._on_image,
            qos_profile_sensor_data,
        )

    def _publish_relative_beacon(self, rel_xyz: tuple[float, float, float]) -> None:
        out = PointStamped()
        out.header.stamp = self.get_clock().now().to_msg()
        out.header.frame_id = "base_link"
        out.point.x = float(rel_xyz[0])
        out.point.y = float(rel_xyz[1])
        out.point.z = float(rel_xyz[2])
        self._beacon_pub.publish(out)
        if self._debug_pub.get_subscription_count() > 0:
            self._debug_pub.publish(out)

    def _on_image(self, msg: Image) -> None:
        det = self._detector.detect(
            int(msg.width),
            int(msg.height),
            str(msg.encoding),
            bytes(msg.data),
        )
        obs: tuple[float, float, float] | None = None
        if det is not None:
            hfov = float(self.get_parameter("hfov_rad").value)
            diam = float(self.get_parameter("beacon_diameter_m").value)
            cam_x = float(self.get_parameter("cam_offset_x").value)
            cam_dz = float(self.get_parameter("cam_dz").value)
            rel_x = estimate_pinhole_range_x(
                det,
                image_width=int(msg.width),
                hfov_rad=hfov,
                beacon_diameter_m=diam,
                cam_offset_x=cam_x,
                cam_dz=cam_dz,
            )
            ema_alpha = float(self.get_parameter("range_ema_alpha").value)
            rel_x = smooth_range_ema(self._smoothed_rel_x, rel_x, alpha=ema_alpha)
            self._smoothed_rel_x = rel_x
            obs = (rel_x, 0.0, cam_dz)

        tracked = self._tracker.update(obs, dt=1.0 / 15.0)
        if tracked is not None:
            self._publish_relative_beacon(tracked)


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
