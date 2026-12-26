"""Launch headless Gazebo Fortress + ros_gz_bridge for warehouse_fleet_sample."""

from __future__ import annotations

from pathlib import Path

from launch import LaunchDescription
from launch.actions import ExecuteProcess
from launch_ros.actions import Node


def generate_launch_description() -> LaunchDescription:
    pkg_root = Path(__file__).resolve().parents[1]
    world_sdf = str(pkg_root / "worlds" / "warehouse_arena.sdf")

    gazebo = ExecuteProcess(
        cmd=["ign", "gazebo", "-s", "-r", "--headless-rendering", world_sdf],
        output="screen",
    )

    bridge = Node(
        package="ros_gz_bridge",
        executable="parameter_bridge",
        arguments=[
            "/clock@rosgraph_msgs/msg/Clock[ignition.msgs.Clock",
            "/odom@nav_msgs/msg/Odometry[ignition.msgs.Odometry",
            "/rover_alpha/odom@nav_msgs/msg/Odometry[ignition.msgs.Odometry",
            "/cmd_vel@geometry_msgs/msg/Twist]ignition.msgs.Twist",
            "/world/warehouse_arena/control@ros_gz_interfaces/srv/ControlWorld",
            "/world/warehouse_arena/set_pose@ros_gz_interfaces/srv/SetEntityPose",
        ],
        output="screen",
    )

    vision = Node(
        package="beacon_vision",
        executable="beacon_vision_node",
        parameters=[{"use_sim_time": True}],
        output="screen",
    )

    controller = Node(
        package="dock_control",
        executable="dock_control_node",
        parameters=[{"use_sim_time": True}],
        output="screen",
    )

    return LaunchDescription([gazebo, bridge, vision, controller])
