# Warehouse Fleet Sample (`examples/warehouse_fleet_sample`)

A minimal, public-safe multi-robot ROS 2 + Gazebo sample workspace demonstrating every RoMarionette feature end-to-end.

## Quickstart

```bash
romarionette ready --ci --path examples/warehouse_fleet_sample
romarionette audit --path examples/warehouse_fleet_sample
romarionette coverage --path examples/warehouse_fleet_sample
romarionette test --dry-run --path examples/warehouse_fleet_sample
romarionette replay examples/warehouse_fleet_sample/recordings/beacon_clip.jsonl
romarionette export --robot rover_alpha --format docker --path examples/warehouse_fleet_sample
romarionette export --robot rover_beta --format bundle --path examples/warehouse_fleet_sample
```
