# Marionette (`RoMarionette`) — Master Architecture & Implementation Plan

> **Core Rule:** *"Marionette pulls the strings; it is not the puppet."*

---

## 1. Identity & Canonical Naming

| Concept | Canonical Identifier | Notes |
| --- | --- | --- |
| **Brand** | **Marionette** | Robotics orchestration, verification, and sim-harness platform |
| **Repository** | `RoMarionette` | Source repository |
| **Python Package** | `romarionette` | Importable package under `src/romarionette/` |
| **CLI Binary** | `romarionette` (alias `rmar`) | Thin Typer CLI entrypoint |
| **Project Manifest** | `marionette.yaml` | Committed in target robotics repository root |
| **Client Override Manifest** | `marionette-client.yaml` | Local/machine-specific overrides (typically gitignored) |
| **Runtime / State Directory** | `.marionette/` | Hidden state, ledgers, caches, reports (never committed) |
| **Coverage Marker / Decorator** | `@marionette.covers(...)` | Links tests to subsystem contracts |

---

## 2. Non-Negotiable Invariants

Every design decision, PR, and plugin extension MUST preserve these five invariants:

1. **Control Plane vs. Data Plane Split**
   Marionette operates strictly on the **control plane** (orchestrating processes, managing simulation sessions, injecting scenarios, subscribing to observability streams, evaluating contracts, and recording ledgers). Target robot stacks own the **data plane** and must never depend on `romarionette` at runtime or import it inside onboard nodes.
2. **Sim-Time Only (Zero `time.sleep()`)**
   Wall-clock sleeps (`time.sleep()`, fixed polling sleeps) are forbidden in simulation harnesses, scenario sequences, and test synchronization. All temporal coordination binds to `/clock` simulation time (with explicit wall-clock watchdog timeouts only as deadlock safety nets).
3. **Zero-Rewrite Pluggability**
   Adopting Marionette in an existing ROS 2 / Gazebo / robotics codebase requires zero rewrites of robot nodes or launch files. Integration happens declaratively via `marionette.yaml`, `marionette-client.yaml`, and idempotent managed-block patching for host files (`.gitignore`, `AGENTS.md`).
4. **Thin Views / Shared Core (`src/romarionette/core/`)**
   All business logic—manifest parsing, contract graphs, priority sorting, sim-time clocks, harness supervision, regression diffing, and ledger I/O—lives in `src/romarionette/core/`. `cli/`, `tui/`, and any future web/IDE adapters are thin presentation shells with zero domain logic.
5. **Potato-Friendly by Default**
   Core dependencies in `pyproject.toml` stay minimal (`typer`, `pydantic`, `ruamel.yaml`, `jinja2`). Heavy or specialized packages (`textual`, `fastapi`, `torch`, `py-spy`, `memray`) are never added to core `dependencies`; they live strictly behind optional extras. `RoMarionette`'s own unit test suite mocks subprocess/ROS calls and runs in seconds without Gazebo.

---

## 3. System Architecture & Repository Layout

```text
RoMarionette/
├── pyproject.toml                  # Minimal core deps + optional extras
├── AGENTS.md                       # AI/contributor guardrails & exact commands
├── docs/
│   └── ARCHITECTURE.md             # Canonical architecture & implementation plan
├── .docker/
│   └── docker-compose.yml          # Cross-platform dev env (dev + optional ros profile)
├── .github/
│   ├── pull_request_template.md    # Scoped PR summary + command evidence
│   └── workflows/                  # CI: lint, test, pr-check
├── src/romarionette/
│   ├── core/                       # ALL domain & orchestration logic
│   │   ├── manifest/               # marionette.yaml & marionette-client.yaml schemas
│   │   ├── workspace/              # Discovery, .marionette/ layout, managed-block patching
│   │   ├── sim/                    # Managed vs. attached harness, /clock sim-time driver
│   │   ├── testing/                # Waves, priority ordering, ScenarioSequence, BaselineDiff
│   │   └── ledger/                 # Append-only benchmark_ledger.jsonl & artifact capture
│   ├── pytest_plugin/              # Thin pytest integration delegating to core/testing/
│   ├── cli/                        # Thin Typer shell (romarionette / rmar)
│   └── tui/                        # Optional thin Textual shell (extra only)
└── tests/                          # Fast mocked unit & integration tests (no Gazebo needed)
```

### Runtime `.marionette/` Layout (in Target Repos)

- `.marionette/benchmark_ledger.jsonl` — append-only performance and metric history.
- `.marionette/baselines/` — pinned baseline snapshots for `BaselineDiff`.
- `.marionette/runs/<run-id>/` — per-run logs, scenario traces, and test reports.
- `.marionette/cache/` — cached dependency/change-impact graphs.

---

## 4. Declarative Manifests & Integration

### 4A. `marionette.yaml`

`marionette.yaml` is the declarative contract between a robotics repository and Marionette. It defines simulation profiles, stages, subsystems, contracts, and test suites without altering robot source code.

```yaml
version: 1
project:
  name: my-rover
  workspace_type: ros2_colcon

sim:
  default_mode: managed          # managed | attached
  clock_topic: /clock
  launch_cmd: "ros2 launch rover_sim sim.launch.py"
  ready_probe:
    topic: /clock
    timeout_sim_s: 30.0

stages:
  - bringup
  - perception
  - navigation

subsystems:
  localization:
    paths: ["src/rover_localization/**"]
    depends_on: ["sensors"]
    contracts:
      - id: loc.odom_continuity
        description: "Odometry publishes monotonically without NaN poses"
        tier: 1
        wave: readonly-parallel
        priority: P0             # Optional: int >= 0 or P0|P1|P2|P3 (default 100)
        stage: navigation
      - id: loc.ekf_covariance_bound
        description: "EKF covariance stays within nominal envelope under slip"
        tier: 2
        wave: mutating-fast
        priority: 25             # Integer priorities interleave cleanly with P-tiers

test_suites:
  smoke:
    tier: 1
    priority: P1                 # Optional: int >= 0 or P0|P1|P2|P3 (default 100)
    tags: ["smoke", "ci"]
    selectors: ["tests/sim/test_smoke.py"]
  nav_stress:
    tier: 3
    priority: P2
    stage: navigation
    tags: ["stress"]
    selectors: ["tests/sim/test_nav_stress.py"]
```

#### `priority` Field Specification

- **Locations:** Optional on `subsystems.<name>.contracts[]` and `test_suites.<name>`.
- **Accepted values:** Non-negative integer (`int >= 0`) or symbolic tier `P0`, `P1`, `P2`, `P3`.
- **Default:** `100` (`P3`).
- **Normalization:** `P0 -> 0`, `P1 -> 10`, `P2 -> 50`, `P3 -> 100`.
- **Semantics:** Ordering-only (see Section 5.3).

### 4B. `marionette-client.yaml`

`marionette-client.yaml` provides machine-local overrides (hardware budget, attached sim endpoints, local container/ROS paths, potato-mode resource caps) without dirtying the committed `marionette.yaml`.

### 4C. Managed-Block Patching

When `romarionette init` or `romarionette sync` updates user-owned files (such as `.gitignore` or `AGENTS.md`), Marionette MUST only insert or update content inside explicit sentinel markers:

```text
# >>> MARIONETTE MANAGED BLOCK >>>
...
# <<< MARIONETTE MANAGED BLOCK <<<
```

Content outside those markers is never modified or reformatted.

---

## 5. Verification, Simulation & Deterministic Testing

### 5.1 Managed vs. Attached Simulation Harness

- **Managed mode:** Marionette spawns, monitors, health-checks, and tears down the simulation process group and ROS domain (`ROS_DOMAIN_ID` isolation), guaranteeing clean startup and exit.
- **Attached mode:** Marionette connects to an already-running simulation or hardware-in-the-loop stack via `/clock` and declared probes, leaving process ownership external.

### 5.2 Coverage Mapping (`@marionette.covers`)

Tests declare contract ownership via `@marionette.covers("loc.odom_continuity")`. Marionette builds a bidirectional matrix between `subsystems.<name>.contracts[]` and executed tests so missing coverage and `--changed` blast-radius targets are immediately computable.

### 5.3 Multi-Tier Deterministic Testing & `pytest` Plugin

Marionette's `pytest` plugin (thin wrapper over `src/romarionette/core/testing/`) executes simulation and verification suites deterministically around a warm simulation session.

#### Execution Waves (Per Warm Sim Session)

To maximize reuse of an expensive simulation boot while preventing cross-test state contamination, tests run in three strict sequential waves:

1. **`readonly-parallel`** — Read-only observers, topic/TF/contract inspectors, and static invariants that do not mutate world state; eligible for parallel execution within the warm sim.
2. **`mutating-fast`** — Deterministic short state-perturbing scenarios (e.g., transient fault injection, waypoint re-plan, sensor dropout) that reset cleanly in sim-time.
3. **`mutating-slow`** — Long-horizon stress scenarios, world resets, or heavy navigation/endurance runs.

#### Ordering-Only Test Priority

- Priority values normalize as `P0 = 0`, `P1 = 10`, `P2 = 50`, `P3 = 100`, or any explicit integer `>= 0` (default `100`).
- **Within each wave**, lower numeric priority runs first (`0` before `10` before `50` before `100`).
- Ties break deterministically in **alphabetical order by test/contract ID**.
- **Priority NEVER filters tests:** Priority only determines execution order inside a wave. Selection and filtering are performed **strictly via**:
  - Tiering (`--tier unit | 1 | 2 | 3 | hil`)
  - Change-impact selection (`--changed`)
  - Stage selection (`--stage <name>`)
  - Suite and tag selectors (`--suite <name>`, `--tag <tag>`)

#### Marionette-Native Verification Primitives

Inspired by proven robotics verification patterns (implemented natively under Marionette abstractions):

- **Fluent Sim-Time `ScenarioSequence`:** Declarative, chainable step builder bound strictly to `/clock` sim-time (`after_sim(dt)`, `wait_until(predicate, timeout_sim_s=...)`, `inject(...)`, `assert_within(...)`), emitting structured stage-timing telemetry per step.
- **`BaselineDiff` Regression Gating:** Compares current run metrics (latency, pose error, CPU/memory footprint, stage durations) against pinned baselines in `.marionette/baselines/` using explicit tolerances and fails the gate on regressions.
- **Append-Only `benchmark_ledger.jsonl`:** Every gated run appends an immutable JSON-lines record to `.marionette/benchmark_ledger.jsonl` capturing commit SHA, tier, stage, sim duration, scenario stage timings, and `BaselineDiff` verdicts for longitudinal trend analysis.

---

## 6. Toolchain, Packaging & Potato-Friendly Policy

- **Package manager / runner:** `uv` (`uv run ...`) with `pyproject.toml` and `uv.lock`.
- **Lint & format:** `ruff check` and `ruff format --check`.
- **Core `dependencies` (strict ceiling):** `typer`, `pydantic`, `ruamel.yaml`, `jinja2`.
- **Optional extras:** `[tui]` (`textual`), `[web]` (`fastapi`), `[profile]` (`py-spy`, `memray`), `[ml]` (`torch`). Core commands and tests must import cleanly when no extras are installed.

---

## 7. Cross-Platform Dev Environment & 8-Phase Roadmap

### Cross-Platform Dev Environment (`.docker/docker-compose.yml`)

To guarantee identical behavior across Linux, macOS, and Windows hosts:

- **`dev` (default service):** Lightweight Python + `uv` + `ruff` + `pytest` container for fast, Gazebo-free development and CI parity (`docker compose -f .docker/docker-compose.yml run --rm dev uv run pytest -q`).
- **`ros` (optional profile `--profile ros`):** Full ROS 2 + Gazebo environment for end-to-end simulation harness verification without bloating the default `dev` image.

### 8-Phase Roadmap (Phase 0 – Phase 7)

| Phase | Name | Primary Deliverables | Acceptance Gate |
| --- | --- | --- | --- |
| **Phase 0** | **Bootstrap & Guardrails** | `docs/ARCHITECTURE.md`, `AGENTS.md`, `pyproject.toml`, `.docker/docker-compose.yml`, `.github/` CI & PR template, skeleton CLI/core | `ruff` + `pytest` pass locally and in Docker `dev` service; CI green |
| **Phase 1** | **Manifests & Workspace Engine** | `marionette.yaml` / `marionette-client.yaml` Pydantic schemas (incl. `priority`), `.marionette/` init, `romarionette init`/`doctor`, managed-block patcher | Schema validation, round-trip YAML, and idempotent patching tests pass |
| **Phase 2** | **Sim Harness & Sim-Time Clock** | Managed vs. attached harness controller, `/clock` sim-time driver (zero `time.sleep()`), process-group supervision & readiness probes | Mocked ROS/subprocess lifecycle and sim-time timeout tests pass |
| **Phase 3** | **Deterministic `pytest` Plugin & Waves** | 3-wave scheduler (`readonly-parallel` → `mutating-fast` → `mutating-slow`), priority ordering + alphabetical tie-break, `--tier`/`--changed`/`--stage`/suite/tag filters, `@marionette.covers` | Wave order, priority sorting, and filter isolation tests pass |
| **Phase 4** | **ScenarioSequence, BaselineDiff & Ledger** | Fluent sim-time `ScenarioSequence` with stage timings, `BaselineDiff` gating, append-only `.marionette/benchmark_ledger.jsonl` | Deterministic stage-timing, regression fail/pass, and ledger append tests pass |
| **Phase 5** | **Change-Impact & Contract Coverage** | Subsystem dependency graph, `--changed` blast-radius resolver, contract coverage matrix & orphan detector | Impact graph and coverage matrix unit tests pass |
| **Phase 6** | **Thin Views (`tui` & Optional Reports)** | Optional `[tui]` (`textual`) live wave/ledger viewer + HTML/JSON summary export, strictly delegating to `core/` | Optional-import isolation verified; core tests pass without extras |
| **Phase 7** | **HIL Tier, Profiling Extras & Hardening** | `--tier hil` attached-target workflows, optional `[profile]` hooks, `ros` Docker profile E2E smoke suite, v1.0 stabilization | Full mocked suite + `ros` profile E2E smoke verification pass |

---

## 8. The 5 Operating Rules

1. **Pull the strings, never be the puppet:** Keep Marionette strictly on the control plane; never couple robot runtime code to `romarionette`.
2. **Sim-time and determinism first:** Never use `time.sleep()` in sim/test harnesses; use `/clock` sim-time, deterministic waves, and priority + alphabetical ordering.
3. **One core, thin shells:** Put every rule, schema, planner, and metric engine in `src/romarionette/core/`; keep `cli/` and `tui/` free of business logic.
4. **Stay potato-friendly:** Guard the minimal core dependency list (`typer`, `pydantic`, `ruamel.yaml`, `jinja2`) and keep `RoMarionette`'s own test suite fast and Gazebo-free via mocks.
5. **Small, verified, reversible increments:** Work one phase/task at a time on a scoped branch from `main`, write failing tests first, never weaken checks, and verify with exact command evidence before claiming completion.
