---
name: marionette-hardware
description: >-
  Export strictly isolated 1-to-n robot hardware bundles, run manifest-wired
  HIL checks, deploy via rootless SSH with rollback, and aggregate unified
  Sim-to-Physical debug reports.
---

# Marionette Hardware CI/CD & HIL Workflow

## Trigger Scope

Use this skill when configuring `robots:` in `marionette.yaml`, exporting hardware bundles or Docker contexts (`--verify-arch`), running Tier HIL tests, deploying to physical boards (Jetson/RPi), or merging post-run hardware debug bundles.

## Hard Constraints (Do / Don't)

- **DO** place every ROS package under `src/shared/`, `src/sim/`, or a robot bucket (`robot.workspace_bucket` or `robot_id`). Loose `src/<pkg>` packages fail `hw_bucket_layout`.
- **DO** keep `remote_root: "~/marionette"` (rootless default) unless an explicit `/opt/marionette` system install is required.
- **DO** keep `dds.mode: "none"` or `"isolated"` for independent robots; enable `"shared_domain"` or `"unicast_peers"` only when physical inter-robot DDS is actually needed.
- **DO** match USB devices with `vendor_id`, `product_id`, and `serial` so `/dev/marionette_*` symlinks survive reboots.
- **DO** keep `hil.verify_config_sha256: false` unless the MCU firmware answers `{"cmd":"config_hash"}`.
- **DO** disclose UDP loopback (`is_loopback: true`) and host-arch Docker builds vs. `linux/arm64` cross-builds honestly.
- **DON'T** bypass `export --verify` gates or deploy when preflight, sim, HIL, or export failed.
- **DON'T** overlay `.sdf` arena walls onto physical runs unless `--arena-sdf` is explicitly confirmed for that field.

## Reference Boilerplate

```yaml
robots:
  rover_alpha:
    board: jetson-orin-nano
    arch: arm64
    remote_root: "~/marionette"
    workspace_bucket: robot_1
    packages: ["beacon_vision"]
    models: ["beacon_detector"]
    hw_launch_cmd: "ros2 launch beacon_vision beacon_hw.launch.py use_sim_time:=false"
    dds:
      mode: unicast_peers
      rmw: cyclonedds
      domain_id: 42
      peers: ["192.168.10.11", "192.168.10.12"]
    hil:
      transport: udp
      port: 9000
      max_latency_ms: 50.0
      verify_config_sha256: false
```

```bash
romarionette doctor --profile hw --robot rover_alpha
romarionette export --all --format bundle --verify
romarionette export --all --format docker --verify --verify-arch
romarionette deploy --all --dry-run
romarionette pipeline --stages preflight,sim,hil,export,deploy --format docker
romarionette pipeline --merge-bundles ./r1_bundle ./r2_bundle --output ./hw_debug
```

## Required Verification Command

```bash
uv run romarionette export --all --verify --path . && uv run romarionette audit --path .
```
