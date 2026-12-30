"""Optional implementation-driven ROS 2 DDS XML/environment generator and peer probe."""

from __future__ import annotations

import socket
from collections.abc import Sequence
from dataclasses import dataclass
from xml.sax.saxutils import escape

from romarionette.core.workspace.schema import MarionetteConfig


@dataclass(frozen=True, slots=True)
class RenderedDdsConfig:
    """Generated DDS configuration file (optional) and environment variables."""

    filename: str | None
    xml_content: str | None
    env_vars: dict[str, str]


def _render_cyclonedds_xml(peers: Sequence[str], interface: str | None) -> str:
    iface_block = ""
    if interface and interface.strip():
        iface_name = escape(interface.strip(), {'"': "&quot;"})
        iface_block = (
            "\n      <Interfaces>\n"
            f'        <NetworkInterface name="{iface_name}" priority="default" multicast="default"/>\n'
            "      </Interfaces>"
        )
    peer_lines = "\n".join(
        f'          <Peer address="{escape(p.strip(), {chr(34): "&quot;"})}"/>'
        for p in peers
        if p.strip()
    )
    discovery_block = ""
    if peer_lines:
        discovery_block = (
            "\n    <Discovery>\n"
            "      <Peers>\n"
            f"{peer_lines}\n"
            "      </Peers>\n"
            "    </Discovery>"
        )
    return (
        '<?xml version="1.0" encoding="UTF-8" ?>\n'
        '<CycloneDDS xmlns="https://cdds.io/config">\n'
        '  <Domain id="any">\n'
        f"    <General>{iface_block}\n"
        "      <AllowMulticast>false</AllowMulticast>\n"
        f"    </General>{discovery_block}\n"
        "  </Domain>\n"
        "</CycloneDDS>\n"
    )


def _render_fastdds_xml(peers: Sequence[str]) -> str:
    locator_blocks = "\n".join(
        "          <locator>\n"
        "            <udpv4>\n"
        f"              <address>{escape(p.strip())}</address>\n"
        "            </udpv4>\n"
        "          </locator>"
        for p in peers
        if p.strip()
    )
    return (
        '<?xml version="1.0" encoding="UTF-8" ?>\n'
        '<profiles xmlns="http://www.eprosima.com/XMLSchemas/fastRTPS_Profiles">\n'
        '  <participant profile_name="marionette_unicast_peers" is_default_profile="true">\n'
        "    <rtps>\n"
        "      <builtin>\n"
        "        <initialPeersList>\n"
        f"{locator_blocks}\n"
        "        </initialPeersList>\n"
        "      </builtin>\n"
        "    </rtps>\n"
        "  </participant>\n"
        "</profiles>\n"
    )


def render_dds_config(
    robot_id: str,
    config: MarionetteConfig,
    *,
    remote_dds_dir: str = "~/marionette/current/dds",
) -> RenderedDdsConfig:
    """Render optional DDS XML and env vars according to ``robot.dds.mode``."""
    if robot_id not in config.robots:
        raise KeyError(f"Unknown robot_id {robot_id!r}.")
    dds = config.robots[robot_id].dds

    if dds.mode == "none":
        return RenderedDdsConfig(filename=None, xml_content=None, env_vars={})

    env_vars: dict[str, str] = {}
    if dds.domain_id is not None:
        env_vars["ROS_DOMAIN_ID"] = str(dds.domain_id)

    if dds.mode == "isolated":
        env_vars["ROS_LOCALHOST_ONLY"] = "1"
        return RenderedDdsConfig(filename=None, xml_content=None, env_vars=env_vars)

    rmw_impl = "rmw_cyclonedds_cpp" if dds.rmw == "cyclonedds" else "rmw_fastrtps_cpp"
    env_vars["RMW_IMPLEMENTATION"] = rmw_impl
    dds_dir = remote_dds_dir.rstrip("/")

    if dds.mode == "shared_domain":
        if dds.rmw == "cyclonedds" and dds.interface:
            xml = _render_cyclonedds_xml((), dds.interface)
            env_vars["CYCLONEDDS_URI"] = f"file://{dds_dir}/cyclonedds.xml"
            return RenderedDdsConfig(filename="cyclonedds.xml", xml_content=xml, env_vars=env_vars)
        return RenderedDdsConfig(filename=None, xml_content=None, env_vars=env_vars)

    # dds.mode == "unicast_peers"
    if dds.rmw == "cyclonedds":
        xml = _render_cyclonedds_xml(dds.peers, dds.interface)
        env_vars["CYCLONEDDS_URI"] = f"file://{dds_dir}/cyclonedds.xml"
        return RenderedDdsConfig(filename="cyclonedds.xml", xml_content=xml, env_vars=env_vars)

    xml = _render_fastdds_xml(dds.peers)
    env_vars["FASTRTPS_DEFAULT_PROFILES_FILE"] = f"{dds_dir}/fastdds_peers.xml"
    return RenderedDdsConfig(filename="fastdds_peers.xml", xml_content=xml, env_vars=env_vars)


def probe_dds_peers(
    peers: Sequence[str],
    *,
    port: int = 7400,
    timeout_s: float = 0.25,
) -> dict[str, bool]:
    """Probe reachability of DDS peer addresses using a bounded stdlib TCP connect check."""
    results: dict[str, bool] = {}
    for raw in peers:
        addr = raw.strip()
        if not addr:
            continue
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(max(0.05, float(timeout_s)))
        try:
            sock.connect((addr, int(port)))
        except OSError:
            results[addr] = False
        else:
            results[addr] = True
        finally:
            sock.close()
    return results


__all__ = [
    "RenderedDdsConfig",
    "probe_dds_peers",
    "render_dds_config",
]
