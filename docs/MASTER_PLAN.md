# Marionette (`RoMarionette`) — Canonical Master Plan

> **Purpose:** Single authoritative reference for the entire **RoMarionette** project — covering implemented capabilities, in-progress closure work, permanent engineering rules, and planned roadmap features.
> **Rule:** Every capability carries an honest status (`DONE`, `IN PROGRESS`, `PLANNED`). Never mark a partial or mocked capability as `DONE`.

---

## 1. Identity & Canonical Naming

| Concept | Canonical Identifier | Notes |
| --- | --- | --- |
| **Brand** | **Marionette** | Control plane, verification harness, profiler, and hardware exporter for ROS 2 robotics |
| **Repository** | `RoMarionette` | Apache-2.0, public |
| **Python Package** | `romarionette` | `src/romarionette/` |
| **CLI Binary** | `romarionette` | Thin Typer shell |
| **Robot Manifest** | `marionette.yaml` | Committed in robot workspace root |
| **Client Manifest** | `marionette-client.yaml` | Committed in client workspace root (`role: client`, `language: python \| typescript \| generic`) |
| **Hidden Workspace State** | `.marionette/` | Refs, skills manifest, generated outputs, artifacts, ledger (gitignored) |
| **Coverage Decorator** | `@marionette.covers(...)` | Links tests to subsystem contracts |

---

## 2. Non-Negotiable Invariants

1. **Control Plane vs. Data Plane Split:** Marionette owns lifecycle, SSoT config sync, safety leases, Soft E-Stop, observability, verification, and deployment. Target robot nodes own real-time DDS/sensor loops and never import `romarionette`.
2. **Sim-Time Only:** Zero `time.sleep()` in sim/test harnesses; all temporal coordination binds to `/clock` sim-time (with wall-clock watchdogs only as deadlock safety nets).
3. **Zero-Rewrite Pluggability:** Integration via `marionette.yaml` / `marionette-client.yaml` and idempotent managed-block patching (`.gitignore`, `AGENTS.md`).
4. **Thin Views, Shared Core:** All domain logic lives in `src/romarionette/core/`. `cli/`, `tui/`, `agent/`, and `pytest_plugin/` are thin presentation/transport shells.
5. **Potato-Friendly Core Deps:** `pyproject.toml` core `dependencies` stay strictly `typer`, `pydantic`, `ruamel.yaml`, `jinja2`. Heavy libs (`textual`, `fastapi`, `uvicorn`, `websockets`, `msgpack`, `qrcode`, `psutil`, `mcap`, `py-spy`, `memray`) live strictly in optional extras (incl. `[all]`).
6. **Honest Evidence & Anti-False-Positive Policy:** Never label mocked/offline tests as Tier 2/3 or live Gazebo/hardware verification. Never weaken, skip, or hide failing checks.
7. **`0.x` Zero-Versioning:** Pre-1.0 releases keep `0.1.0` until the first tagged release; minor bumps (`0.x.0`) may introduce breaking API/layout changes; patch bumps (`0.x.y`) stay backwards-compatible.

---

## 3. Development Philosophy & Non-Negotiable Verification Discipline

1. **Master Plan as Single Source of Truth:** Read `docs/MASTER_PLAN.md`, `docs/ARCHITECTURE.md`, and `AGENTS.md` first. Keep `docs/MASTER_PLAN.md` updated with honest status for the entire project.
2. **Finish What Was Planned — Zero "Optional" Abandonment:** Never implement a helper halfway and leave CLI/TUI/server/test wiring behind as "optional".
3. **No Selective Testing — Test Everything:** Never cherry-pick a subset of unit tests and call work verified. Before claiming completion, run ruff lint/format, full `pytest -v`, `pytest -m integration -v`, full `test_tui_pilot.py` (pressing every button/action on Robot & Client tabs), live CLI checks on all 3 example workspaces, and all Docker Compose profiles (`dev`, `e2e`, `client-ci`, `ros-python-client-e2e`, `ros-e2e`, and `--profile tui config --quiet`).
4. **Inspect Real Side Effects on Disk:** Exit code `0` is never enough. Inspect generated files (`.gitignore`, `AGENTS.md`, `.marionette/refs/INDEX.md`, `deps/`, `dist/`, artifact bundles) and `git status`.
5. **Test Dirty & Outdated States:** Test upgrade/refresh flows (e.g., `ready` refreshing outdated `.gitignore`/`AGENTS.md`, `refs sync` on robot & client examples, TUI immediate visible feedback on the active tab).
6. **Absolute Honesty on Every Mistake or Failure:** State every mistake, skipped path, or failure plainly with exact command, exit code, and root cause. Plan, fix, and re-verify from scratch.
7. **Public-Repo Confidentiality:** `RoMarionette` is a public Apache-2.0 repository. Never commit private/internal workspace names, local host paths, proprietary robot/competition assets, or external private repository identifiers into docs, code, tests, commits, or PR descriptions.

---

## 4. Complete Project Capability Matrix (Honest Status)

### §4.1 Workspace Lifecycle (`init`, `ready`, `doctor`, `sync`, `configure`)

| Capability | Status | Details |
| --- | --- | --- |
| `marionette.yaml` & `marionette-client.yaml` strict Pydantic schemas | **DONE** | `extra="forbid"`, P0–P3 priority aliases, `refs.sources` (robot & client) |
| `init --role robot\|client --lang python\|typescript\|generic --ready/--no-ready` | **DONE** | Default `--no-ready`; auto-detects ROS packages & worlds |
| `ready` refreshes `.gitignore`, `AGENTS.md`, `CLAUDE.md`, and all 16 bundled `marionette-*` skills in `.agents/skills/` + `.claude/skills/` | **DONE** | Works for both robot and client workspaces; `--ci` skips refs only |
| `sync` SSoT codegen (ROS 2 YAMLs, `marionette_config.h`, `marionette.contract.json`, `marionette.types.ts`, `marionette.client.ts`) | **DONE** | Freshness verified by `doctor` |
| `doctor --profile sim` | **DONE** | Manifest, Python, managed blocks, SSoT freshness |
| `doctor --profile hw` | **DONE** | `/dev/marionette_*`, `/dev/video*`, `latency_timer`, `chronyc`/`timedatectl` |
| Interactive Configuration Wizard (`romarionette configure`) | **PLANNED (M4)** | Schema-driven tuning editor, factory-vs-override diff, atomic save + `.bak`, `--show`/`--defaults`/`--profile`, conflict guard |

### §4.2 Reference Corpus & Core Skills

| Capability | Status | Details |
| --- | --- | --- |
| 3 LTS Target Profiles (`humble-fortress`, `jazzy-harmonic`, `lyrical-jetty`) | **DONE** | Canonical Ubuntu/ROS/Gazebo/EOL table |
| Read-only `.marionette/refs/` mirror + 4-section `INDEX.md` (ROS/Gazebo, `deps/`, `romarionette/` API + `CLI_REFERENCE.md`, Docker & 3 example blueprints) | **DONE** | Auto-extracts `/opt/ros/$ROS_DISTRO` when present + wheel-bundled Docker/examples |
| Project `refs.sources` git sparse-checkout (`deps/`) for robot & client workspaces | **DONE** | `warehouse_fleet_sample` declares `ros2_common_interfaces` (incl. `sensor_msgs/msg`), `ros2_rclpy`, and `ros_gz`; clients inherit via `contract_source` |
| 16 bundled `marionette-*` skills synced to `.agents/skills/<slug>/SKILL.md` (incl. `marionette-hardware`, `marionette-audit-diff`, `marionette-update-tests`) | **DONE** | Frontmatter & Python import integrity verified by unit tests |
| Cross-agent skill discovery: user skills in `.agents/skills/`, manifest-tracked mirrors in `.claude/skills/`, `CLAUDE.md` `@AGENTS.md` import, `romarionette skills list\|sync\|check`, doctor freshness checks, TUI `[k] Sync Skills` | **DONE** | No opt-out list; conflicts with hand-written `.claude` skills are reported, never overwritten |
| Reproducible `repos.json` ref-corpus lockfile & multi-repo ROS mirror presets | **PLANNED (M4)** | Pin exact commit SHAs for full ROS 2 / Nav2 / Gazebo / TF2 reference corpora |

### §4.3 Multi-Tier Testing Engine & `pytest` Plugin

| Capability | Status | Details |
| --- | --- | --- |
| 3-Wave deterministic scheduler (`readonly-parallel` → `mutating-fast` → `mutating-slow`) + priority + alphabetical tie-break | **DONE** | Enforced in `core/runner.py` & `pytest_plugin/plugin.py` |
| `@marionette.covers(...)` + `romarionette coverage` matrix & over-tier/orphan detector | **DONE** | Enforces tier ceiling and contract coverage |
| `--tier`, `--stage`, `--suite`, `--changed`, `--attach`, `--fail-fast`, `--retries`, `--backend`, `--progress`, `--profile` | **DONE** | Absolute-path resolution prevents relative `--output` double-nesting |
| `Ros2SimBackend` + live `tf2_ros` `tf_available()` + `marionette_profiler` fixture | **DONE** | Live-verified against Gazebo Fortress |
| `Tier HIL` deterministic serial/UDP replay harness (`core/hil.py`) | **DONE** | Verified over real `127.0.0.1` UDP loopback + lazy `pyserial` |
| Passive Observe Mode (`romarionette test --attach --observe`) | **PLANNED (M4)** | Monitor a manual/TUI sim without launching/killing Gazebo; flush bundle & ledger on Ctrl-C |
| Rich Evaluation-Only Sim-Harness Primitives (`truth_pose` vs `estimated_pose`, `assert_no_drift`, `assert_no_slip`, `assert_moving`, `assert_rtf_above`, `distance_between`, `spawn_box_obstacle`, `remove_entity`, `get_lifecycle_state`, `call_trigger`, `tf_pose`) | **PLANNED (M4)** | Competition-grade verification without leaking ground truth into robot nodes |
| Expectation-vs-Reality engine (`step()`, `expect.*`, `expect.soft()`, `expectations.json`, `steps.json`, `ZERO_EXPECTATIONS` gate) | **DONE** | Post-step invariants, startup-noise separation, `wait_until` early abort (`fail_log`, `stuck_s`) |
| Interleaved Statistical A/B Runner (`romarionette compare`) | **DONE** | Default 3 interleaved rounds, Student-t 95% CI, single-axis guard, `comparison.json` + `comparison.html` |
| Headless 2D Tactical Visual Evidence (`evidence_sheet.svg`, `raw_frames/frames_meta.json`, optional `[media]` PNG/MP4 + `romarionette render`) | **DONE** | Parses Gazebo `.sdf` map & robot footprints; honest `media_status.json`; 3-beat failure freeze-frame |
| Startup-noise log classification (first 3 sim-seconds bringup warnings separated from runtime errors) | **DONE** | Keeps `diagnosis.json` free of false-positive bringup errors |

### §4.4 Profiler, Chaos & Static Audit

| Capability | Status | Details |
| --- | --- | --- |
| Zero-dep `SessionProfiler` (`cProfile`, `tracemalloc`, `/proc` scanner, SVG flamegraph & RSS/RTF timeline) + `evaluate_budgets()` | **DONE** | Automatic on every `--marionette-artifact-dir` run |
| `DeepProfilerManager` (`--marionette-profile=deep` / `py-spy` live attach + honest `deep_profile_status.json`) | **DONE** | Records explicit `skipped` reason when binary or PIDs absent |
| Full 6-Domain Chaos Engine (`ChaosEngine`, `ChaosProfile`, `ChaosSession`, Network + `AgentLinkChaosConfig`, Perception image/detection, Physics/Sensors odom/IMU/LaserScan, Actuation `cmd_vel`, Process/Timestamps/ComputeStress, Gazebo Environment obstacles/wrenches/skids, `Ros2ChaosRelayManager`, `--chaos`/`--chaos-seed`, `compare --chaos-a/--chaos-b`, `chaos_applied`, `marionette-testing-chaos`) | **DONE** | Reproducible seeded `/clock` sim-time fault injection across Tier 1, Tier 2, Client, Agent, and CLI A/B compare |
| Static `audit` (wall-clock, forbidden imports, 4-bucket boundaries, gated debug pubs, `BEST_EFFORT` QoS, tight spin loops, SDF `<mesh>` collision, topic drift, unthrottled callback logs, `--changed`) | **DONE** | Runs in seconds without Gazebo |

### §4.5 Forensic Artifacts, Native `.mcap`, Perception Eval & Ledger

| Capability | Status | Details |
| --- | --- | --- |
| Self-contained artifact bundle (`diagnosis.json`, `summary.json`, `metrics.json`, `forensics.json`, `timeline.jsonl`, `rosout.log`, `sim.log`, `profiles/*`, `report.html`, `junit.xml`) | **DONE** | Auto-generated on test runs |
| Auto failure-triggered 5s ring-buffer clip flush + Terminal Root-Cause Card in `pytest_sessionfinish` | **DONE** | Writes `failure_clip.jsonl` & `root_cause_card.txt` on failure only |
| Optional native `.mcap` writer/reader (`flush_mcap`, `load_mcap_events`) + `[mcap]` optional extra + `romarionette replay` | **DONE** | JSONL fallback when `mcap` not installed; strict mode raises `RuntimeError` |
| `BaselineDiff` regression gating & append-only `benchmark_ledger.jsonl` | **DONE** | Exit code 3 on regression |
| Perception eval (`evaluate_detections`, 3D→2D projection, SVG snapshots, `harvest`) | **DONE** | Single-camera detection & ID-switch metrics |
| Startup-noise log classification (first 3 sim-seconds bringup warnings separated from runtime errors) | **DONE** | Keeps `diagnosis.json` free of false-positive bringup errors |
| Multi-camera 3D surround-tracking & occluded track-merge evaluation | **PLANNED (M5)** | Extends `perception_eval.py` for multi-camera benchmarks |

### §4.6 Textual TUI Cockpit

| Capability | Status | Details |
| --- | --- | --- |
| Dual Robot (6-tab incl. `Hardware`) & Client (4-tab) Textual cockpits + `[Ctrl+O]` CLI-option modals + 100% keyboard nav + CLI mirror bar + Docker/CLion configs | **DONE** | Standalone `tui` compose services in root + all 3 examples |
| Immediate action clarity across ALL tabs (live spinner + elapsed timer + active-tab activity strip + toast + Dev & Refs visible output) | **DONE** | Eliminates silent/off-tab button feedback |
| Live 2s Profiler refresh timer (auto-pause off-tab + `Text` `[g]` badge) & Dev & Refs `Enter`/`o` audit jump-to-line | **DONE** | Covered by headless Textual pilot tests |

### §4.7 On-Robot Agent & Multi-Language Client Ecosystem

| Capability | Status | Details |
| --- | --- | --- |
| `ControlLease`, 50 ms dead-man watchdog, abrupt WS disconnect auto-zero, priority `SOFT E-STOP`, `LiveRos2AgentGateway` | **DONE** | Live-verified driving Gazebo Fortress |
| Safe read-only multi-topic observation (`BLOCKED_RAW_MSG_TYPES`, `<= 15 Hz`, auto-unsubscribe, no arbitrary `publish_topic`) — WS + HTTP (`GET /topics`, `GET /topics/latest`) | **DONE** | `allowed_topics` wired from `marionette.yaml` |
| Low-FPS `GET /vision/preview.svg` (`TopicThrottle(max_hz=2.0)`) + Multi-Robot Endpoint Switcher & preview toggle in TS GCS | **DONE** | `examples/warehouse_client_sample/` |
| Language-agnostic clients (`python` stdlib SDK + pure `tsc` TypeScript PWA + universal `marionette.contract.json`) | **DONE** | Both Python and TS example clients |
| Idempotent `request_id` command tracking, `expected_revision` optimistic concurrency, one-time LAN pairing (`POST /pair`) & optional TLS (`--cert`/`--key`) | **PLANNED (M5)** | Hardens LAN multi-operator field usage |

### §4.8 Hardware Export, Deploy & Multi-PC DDS

| Capability | Status | Details |
| --- | --- | --- |
| `core/hardware/` isolated 1-to-n robot exporter (`export --all --verify`, `--format bundle\|docker`) | **DONE** | Strict `src/<bucket>/<pkg>` isolation (`hw_bucket_layout` + `hw_robot_isolation`), pre-export gates, model/calibration SHA-256, reboot-stable USB VID/PID/serial udev rules, `start-robot.sh` (`use_sim_time:=false` + `agent --profile hw`), `export-manifest.json` |
| Rootless-default SSH deployer (`deploy --execute --all --rollback`, `remote_root: "~/marionette"`) | **DONE** | Atomic symlink swap, robot-scoped remote `doctor --profile hw --robot <id>`, auto-rollback on failure |
| Optional implementation-driven DDS (`none \| isolated \| shared_domain \| unicast_peers`) | **DONE** | Generates CycloneDDS / FastDDS peer XML + env vars; `doctor --profile hw` peer reachability probe |
| Continuous Sim → HIL → Export → Deploy pipeline (`romarionette pipeline`) & offline bundle merge (`--merge-bundles`) | **DONE** | Emits `pipeline_report.json/.html`, `hw_debug_report.json/.html`, and honest 3-mode `hw_evidence_sheet.svg` |
| Manifest-wired HIL engine (`marionette_hil`, opt-in `config_sha256` handshake, HIL forensic bundles & diagnosis) | **DONE** | Verified over real UDP loopback (disclosed as `is_loopback: true`) + lazy `pyserial` |

---

## 5. Roadmap Summary

| Milestone | Scope | Exit Gate |
| --- | --- | --- |
| **Current Branch (`refactor/modernize-v0.1`)** | Pre-`v0.1.0` modernization: remove `rmar`, add `[all]` extra, split bloated core/CLI/plugin/TUI modules, 16 verified skills, 4-section refs (CLI ref, Docker, 3 examples), expanded fleet `refs.sources`, 6-tab Robot TUI + option modals, refreshed docs & `0.x` versioning | `./scripts/verify.sh`, TUI pilot, all 3 examples, wheel build check, Docker config checks |
| **Milestone 4 (Post-`v0.1.0`)** | `--attach --observe`, extra `MarionetteSimHelper` convenience primitives, `romarionette configure` wizard, `repos.json` lockfile | Full TDD + live Gazebo `ros-e2e` proof |
| **Milestone 5 (Post-`v0.1.0`)** | Agent `request_id` + `expected_revision` + LAN pairing/TLS, multi-camera 3D perception eval | Full TDD + multi-robot Gazebo & client E2E proof |
