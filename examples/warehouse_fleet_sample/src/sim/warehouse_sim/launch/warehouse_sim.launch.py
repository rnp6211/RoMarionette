"""Launch headless Gazebo Fortress + ros_gz_bridge + sim topic mux for warehouse_fleet_sample."""

from __future__ import annotations

from pathlib import Path

from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, ExecuteProcess
from launch.conditions import IfCondition
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node


def generate_launch_description() -> LaunchDescription:
    pkg_root = Path(__file__).resolve().parents[1]
    world_sdf = str(pkg_root / "worlds" / "warehouse_arena.sdf")
    enable_autonomy_arg = DeclareLaunchArgument("enable_autonomy", default_value="true")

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
            "/rover_alpha/cmd_vel@geometry_msgs/msg/Twist]ignition.msgs.Twist",
            "/cmd_vel@geometry_msgs/msg/Twist]ignition.msgs.Twist",
            "/camera/image_raw@sensor_msgs/msg/Image[ignition.msgs.Image",
            "/world/warehouse_arena/control@ros_gz_interfaces/srv/ControlWorld",
            "/world/warehouse_arena/set_pose@ros_gz_interfaces/srv/SetEntityPose",
        ],
        output="screen",
    )

    topic_mux = Node(
        package="warehouse_sim",
        executable="sim_topic_mux_node",
        parameters=[{"use_sim_time": True}],
        output="screen",
    )

    vision = Node(
        package="beacon_vision",
        executable="beacon_vision_node",
        parameters=[{"use_sim_time": True}],
        remappings=[("/camera/image_raw", "/sim_mux/camera/image_raw")],
        output="screen",
    )

    controller = Node(
        package="dock_control",
        executable="dock_control_node",
        parameters=[{"use_sim_time": True}],
        remappings=[
            ("/odom", "/sim_mux/odom"),
            ("/vision/beacons", "/sim_mux/beacons"),
        ],
        condition=IfCondition(LaunchConfiguration("enable_autonomy")),
        output="screen",
    )

    return LaunchDescription([enable_autonomy_arg, gazebo, bridge, topic_mux, vision, controller])
