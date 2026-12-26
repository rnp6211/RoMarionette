"""Tests for Ros2AgentGateway topic throttling and cmd_vel publishing."""

from romarionette.agent.ros_gateway import Ros2AgentGateway


class _FakePub:
    def __init__(self) -> None:
        self.messages: list[object] = []

    def publish(self, msg: object) -> None:
        self.messages.append(msg)


def test_ros2_agent_gateway_throttles_and_publishes_cmd_vel() -> None:
    gw = Ros2AgentGateway(max_hz=10.0)
    assert gw.on_odom(0.0, 0, {"x": 1.0}) is None
    assert gw.on_odom(0.0, 1, {"x": 1.0}) == {"x": 1.0}
    assert gw.on_odom(0.05, 1, {"x": 2.0}) is None
    assert gw.on_odom(0.10, 1, {"x": 3.0}) == {"x": 3.0}
    assert gw.latest_odom() == {"x": 3.0}

    assert gw.publish_cmd_vel(0.5, 0.1) is False
    pub = _FakePub()
    gw.bind_cmd_vel_publisher(pub)
    assert gw.publish_cmd_vel(0.5, 0.1) is True
    assert pub.messages == [{"linear_x": 0.5, "angular_z": 0.1}]
