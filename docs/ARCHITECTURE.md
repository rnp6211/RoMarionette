# Marionette (`RoMarionette`) — Architecture Overview

> **Canonical Project Reference:** See [MASTER_PLAN.md](MASTER_PLAN.md) for the complete capability matrix, permanent development discipline, and roadmap.

## 1. Identity & Canonical Naming

| Concept | Canonical Identifier |
| --- | --- |
| **Brand** | **Marionette** |
| **Repository** | `RoMarionette` |
| **Python Package** | `romarionette` (`src/romarionette/`) |
| **CLI Binary** | `romarionette` |
| **Robot Manifest** | `marionette.yaml` (committed in robot workspace root) |
| **Client Manifest** | `marionette-client.yaml` (committed in client workspace root) |
| **Hidden Workspace State** | `.marionette/` (refs, skills manifest, generated outputs, artifacts — gitignored) |
| **Coverage Decorator** | `@marionette.covers(...)` |

## 2. Non-Negotiable Invariants

1. **Control Plane vs. Data Plane Split:** Marionette handles lifecycle, config sync, safety leases, Soft E-Stop, telemetry observation, and assertions. Target robot nodes own real-time DDS/sensor loops and never import `romarionette`.
2. **Sim-Time Only:** Zero `time.sleep()` in sim/test harnesses; coordinate on `/clock`.
3. **Zero-Rewrite Pluggability:** Integrates via `marionette.yaml` / `marionette-client.yaml` and managed-block patching (`# >>> marionette >>> ... # <<< marionette <<<` in `.gitignore`, `<!-- MARIONETTE:START --> ... <!-- MARIONETTE:END -->` in `AGENTS.md`).
4. **Thin Views, Shared Core:** All domain logic lives in `src/romarionette/core/`. `cli/`, `tui/`, `agent/`, and `pytest_plugin/` are thin shells.
5. **Potato-Friendly Core Deps:** `pyproject.toml` core `dependencies` stay strictly `typer`, `pydantic`, `ruamel.yaml`, `jinja2`. Heavy libs live strictly in optional extras (`[tui]`, `[profiler]`, `[agent]`, `[dev]`).

## 3. Repository Layout

```text
RoMarionette/
├── pyproject.toml
├── AGENTS.md
├── README.md
├── docs/ARCHITECTURE.md
├── .docker/
│   ├── Dockerfile
│   ├── Dockerfile.ros
│   └── docker-compose.yml
├── .github/workflows/ci.yml
├── examples/
│   ├── warehouse_fleet_sample/          # Two-robot ROS 2 Humble + Gazebo Fortress fleet
│   ├── warehouse_python_client_sample/  # Default Python GCS client (MarionetteHttpClient)
│   └── warehouse_client_sample/         # TypeScript GCS PWA (pure tsc ES modules)
├── src/romarionette/
│   ├── core/
│   │   ├── workspace/ # schema, patching, doctor, workspace, audit_ast, audit_rules, audit, codegen, refs, skills, integrity_hook
│   │   ├── hardware/  # isolation, dds, gates, packager, deployer, session, arm64_parity, pipeline
│   │   ├── sim/       # bridge, ros_backend, backends, chaos_session, sim_helper, sessions, chaos/, hil
│   │   ├── testing/   # expectation_models, expectations, invariants, coverage, runner, orchestrator, compare_stats, compare, perception_eval
│   │   ├── artifacts/ # recorder, reporter, profiler, ledger, evidence/{models,svg_perception,svg_sheet,raster_perception,raster,video}
│   │   └── client/    # sdk, harness
│   ├── agent/         # safety, mock_agent, ros_gateway (LiveRos2AgentGateway), protocol, server
│   ├── pytest_plugin/ # plugin, assertions, markers (--marionette-tier/backend/progress/artifact-dir)
│   ├── cli/           # Thin Typer shell: main, common, workspace, testing, agent, hardware
│   ├── tui/           # Optional Textual cockpit (app, modals, robot_app, client_app, client_tabs, theme, tabs/{control,tests,profiler,artifacts,hardware,dev_refs})
│   └── assets/        # skills_core/<slug>/SKILL.md (16 skills) + Jinja2 templates/
└── tests/             # workspace/, sim/, testing/, artifacts/, agent/, cli/, tui/, e2e/, integration/
```

## 4. Client Contract & Multi-Language Design

- `marionette-client.yaml` declares `role: client`, `language: python | typescript | generic` (default `python`), `generated_dir: "src/generated"`, and `contract_source`.
- `romarionette sync` always emits universal **`marionette.contract.json`** (`config_sha256`, `topics`, `models`, `robots`, `subsystems`), plus `marionette.types.ts` + `marionette.client.ts` when `language == "typescript"`.
- Python clients use the stdlib-only `MarionetteHttpClient` (`src/romarionette/core/client/sdk.py`).
- Web clients run strict TypeScript compiled directly with `tsc` into gitignored `dist/` ES modules.

## 5. Agent Safety & Live ROS 2 Gateway

- Single-operator `ControlLease` (`READ_ONLY` by default).
- 50 ms background dead-man watchdog trips `SAFE_IDLE` and zeros `/cmd_vel` on heartbeat expiry.
- Abrupt WebSocket disconnect immediately revokes the active lease and zeros `/cmd_vel`.
- Priority `SOFT E-STOP` from any operator latches `E_STOP` and zeros `/cmd_vel`.
- Under `--profile sim|hw`, `server.py` automatically wires `LiveRos2AgentGateway` when `rclpy` is available (graceful fallback when absent).

## 6. Verification, Profiling & Forensic Artifact Bundles

Every `pytest` run with `--marionette-artifact-dir <dir>` produces a self-contained bundle:
- `diagnosis.json` — Automated failure classification (`HEALTHY`, `EXPECTATION_FAILED`, `INVARIANT_VIOLATION`, `ZERO_EXPECTATIONS`, `TOPIC_MISSING`, `CLOCK_STALL`, `DRIFT_EXCEEDED`, `POSE_CONVERGENCE`, `BUDGET_BREACH`, `ROS_LOG_ERROR`), plus `bringup_warnings` separated from runtime logs.
- `expectations.json` & `steps.json` — Structured `EXPECTED` vs `ACTUAL` expectation ledger and step timings.
- `evidence_sheet.svg` & `raw_frames/frames_meta.json` — Zero-dependency 4-column 2D tactical map + oriented robot footprints (parsed from `.sdf`), HUD overlays, and crimson failure callouts.
- `evidence_sheet.png`, `evidence.mp4`, `comparison.mp4` & `media_status.json` — Optional `[media]` (`pillow`) + `ffmpeg` renders via `--render-media` or offline `romarionette render <bundle_dir>`.
- `summary.json`, `metrics.json`, `forensics.json` (with `pose_history` ring buffer, `last_cmd_vel`, `topic_counts`, `topic_hz`).
- `timeline.jsonl` — Sim-time ordered stage/step/heartbeat events (5s default wall heartbeat).
- `rosout.log` & `sim.log` — Live ROS 2 `/rosout` logs and Gazebo/bridge stdout+stderr.
- `profiles/` — `telemetry.csv`, `summary.json`, `heap_summary.json`, `cpu_profile.txt`, `cpu_flamegraph.svg`, `rss_cpu_timeline.svg`.
- `report.html` & `junit.xml`.

## 7. Cross-Agent Skills (`src/romarionette/assets/skills_core/<slug>/SKILL.md`)

Every bundled skill lives in `src/romarionette/assets/skills_core/marionette-<topic>/SKILL.md` with YAML
frontmatter (`name` must equal the folder name, `description` says when to use it). On `romarionette ready`,
`romarionette sync`, and `romarionette skills sync`:

- All 16 bundled `marionette-*` folders are written to `.agents/skills/` (read by Antigravity, Codex, Cursor,
  Copilot, Gemini CLI) and overwritten on every sync; unbundled `marionette-*` folders are pruned.
- User skills live in `.agents/skills/<slug>/SKILL.md` (any name without the `marionette-` prefix) and are never
  deleted by Marionette.
- Every resolved skill is mirrored to `.claude/skills/<slug>/SKILL.md` (Claude Code). Mirrors Marionette created
  are tracked in `.marionette/skills_manifest.json`; hand-written `.claude/skills/` folders are never pruned and
  same-name conflicts are reported instead of overwritten.
- `CLAUDE.md` gets a managed block importing `@AGENTS.md`, and the `AGENTS.md` routing table is generated from
  skill frontmatter (including user skills).
- `romarionette skills list|sync|check`, `doctor` (`skills_agent_freshness`, `claude_md_managed`), and the TUI
  (`[k] Sync Skills`) report or repair drift.

Bundled skills (16): `marionette-artifact-debugging`, `marionette-audit-diff`, `marionette-client-web`,
`marionette-control`, `marionette-dev`, `marionette-guide`, `marionette-hardware`, `marionette-missions`,
`marionette-models-inspo`, `marionette-movement`, `marionette-navigation`, `marionette-refs-lookup`,
`marionette-testing`, `marionette-testing-chaos`, `marionette-update-tests`, `marionette-vision`.
