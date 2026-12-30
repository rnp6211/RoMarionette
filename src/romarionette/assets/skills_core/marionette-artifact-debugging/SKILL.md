---
name: marionette-artifact-debugging
description: >-
  Use when triaging failing or slow Marionette runs with diagnosis.json, forensics,
  logs, and flamegraphs
---

# Marionette Artifact Debugging Playbook

Fast, structured triage guide for diagnosing failing or slow Marionette simulation and hardware test runs using the forensic artifact bundle.

## Trigger Scope
- A Tier 1, Tier 2, Tier 3, or HIL test fails, times out, or breaches a performance budget.
- Investigating unexpected robot drift, missed convergence, stale topics, or high CPU/RSS/heap usage.
- Reviewing a run bundle in `.marionette/artifacts/<run>/`.

## Hard Constraints (Do / Don't)
- **Read `diagnosis.json` first:** Always inspect `diagnosis.json` and `summary.json` before digging into raw logs or modifying robot code.
- **Correlate sim-time, not wall-time:** Match entries across `timeline.jsonl`, `forensics.json`, `rosout.log`, and `profiles/telemetry.csv` using `sim_time`.
- **Never weaken assertions to pass:** Fix the underlying robot controller, bridge, or readiness condition—never loosen tolerances or skip failing tests without root-cause evidence.

## Reference Boilerplate

### 1. 60-Second Triage Read Order
1. `diagnosis.json` — Automated failure categories (`EXPECTATION_FAILED`, `INVARIANT_VIOLATION`, `ZERO_EXPECTATIONS`, `TOPIC_MISSING`, `CLOCK_STALL`, `DRIFT_EXCEEDED`, `POSE_CONVERGENCE`, `BUDGET_BREACH`, `ROS_LOG_ERROR`), `bringup_warnings` separated from runtime `ros_log_warnings_errors`, and last transitions.
2. `expectations.json` & `steps.json` — Structured `EXPECTED` vs `ACTUAL` deltas and per-step pass/fail timings.
3. `root_cause_card.txt` — Copy-pasteable `EXPECTED / ACTUAL / DELTA` failure summary and `romarionette replay` command.
4. `evidence_sheet.svg` (plus optional `evidence_sheet.png` / `evidence.mp4` via `romarionette render <bundle_dir>` and honest `media_status.json`) — 2D SDF arena map, robot footprints, green dashed expected tolerance ring, and crimson `#ef4444` error callouts.
5. `summary.json` — Pass/fail, `git_commit`, `model_sha256`, `sim_time_s`, `expectations_summary`, and `budget_breaches`.
6. `forensics.json` — Pre-teardown `poses`, `pose_history` trajectory ring buffer, `last_cmd_vel`, `topic_hz`, `topic_counts`, `stage_timings`, `rtf`, and `rss_mb`.
7. `timeline.jsonl` — Chronological `isolation_scope`, `stage_*`, `step_*`, and 5s `heartbeat` events.
8. `rosout.log` & `sim.log` — ROS 2 node logs and Gazebo/bridge stdout+stderr.
9. `profiles/` — `rss_cpu_timeline.svg`, `cpu_flamegraph.svg`, `cpu_profile.txt`, `heap_summary.json`, `telemetry.csv`, and `summary.json`.

### 2. Symptom -> Root-Cause Matrix
- **`TOPIC_MISSING`:** Check `sim.log` for missing `ros_gz_bridge` mapping or crashed node; verify `topic_counts` in `forensics.json`.
- **`CLOCK_STALL`:** Confirm Gazebo is running (`-r` unpaused) and `/clock` is bridged; check `ros_backend.sync_clock()`.
- **`DRIFT_EXCEEDED`:** Inspect `pose_history` and `last_cmd_vel` in `forensics.json` to see if residual momentum or un-zeroed commands moved the chassis.
- **`POSE_CONVERGENCE`:** Check `stage_timings["approach"]` and `pose_history` to see whether the robot stalled, overshot, or moved in the wrong direction.
- **`BUDGET_BREACH`:** Open `profiles/rss_cpu_timeline.svg`, `profiles/heap_summary.json`, and `profiles/deep_profile_status.json` for RTF dips or memory growth; open `profiles/cpu_flamegraph.svg` for hot functions.
- **Chaos Recovery Verification:** Look for emerald `RECOVER` badges on `evidence_sheet.svg`/`.png` and `recovery_events` in `forensics.json`.

### 3. Replay, Render & A/B Regression Triage
```bash
romarionette replay .marionette/artifacts/<run>/failure_clip.jsonl --limit 30
romarionette render .marionette/artifacts/<run> --format all
romarionette compare --base-dir <base_run> --cand-dir <cand_run>
```

## Required Verification Command
```bash
romarionette audit && pytest --marionette-manifest=marionette.yaml --marionette-progress=on --marionette-artifact-dir=.marionette/artifacts/verify
```
