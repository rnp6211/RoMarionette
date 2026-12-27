# RoMarionette

RoMarionette is an external control plane, deterministic sim-time test harness, profiler, static auditor, hardware exporter, and client bridge for ROS 2 robotics. It keeps robot runtime stacks decoupled from orchestration, testing, and field Ground Control Station (GCS) tooling.

## Quickstart

### Local with `uv`

```bash
uv python install 3.11
uv sync --extra dev
uv run romarionette --help
```

### Docker Compose Profiles

| Profile / Service | Command | Purpose |
| --- | --- | --- |
| `dev` | `docker compose -f .docker/docker-compose.yml run --rm dev uv run pytest -q` | Fast Gazebo-free unit test & lint parity |
| `e2e` | `docker compose -f .docker/docker-compose.yml run --rm e2e` | Integration suite + headless Textual TUI pilot tests |
| `mock-agent` | `docker compose -f .docker/docker-compose.yml --profile e2e up mock-agent` | Synthetic/bag replay Agent on `http://localhost:8081` |
| `ros-e2e` | `docker compose -f .docker/docker-compose.yml --profile ros run --build --rm ros-e2e` | Live ROS 2 Humble + Gazebo Fortress Tier 2 & Tier 3 E2E with forensic artifacts |
| `ros-client` | `docker compose -f .docker/docker-compose.yml --profile ros-client up --build` | Live Gazebo Fortress + Agent + pure `tsc` GCS website at `http://localhost:8081` |
| `ros-python-client` | `docker compose -f .docker/docker-compose.yml --profile ros-python-client run --build --rm ros-python-client-e2e` | Live Python GCS Client ↔ Gazebo Fortress interop E2E |
| `client-ci` | `docker compose -f .docker/docker-compose.yml --profile client-ci run --rm client-ci` | Node C0 contract tests for the TypeScript client |

## CLI Commands (`romarionette` / `rmar`)

Running `romarionette` (or `rmar`) with no arguments launches the Textual TUI cockpit.

| Command | Purpose |
| --- | --- |
| `rmar` / `rmar ui` | Launch the Textual cockpit (5-tab Robot or 4-tab Client) |
| `rmar init [--role robot\|client]` | Initialize `marionette.yaml` or `marionette-client.yaml`, patch `.gitignore`, `AGENTS.md`, & `CLAUDE.md` |
| `rmar ready [--ci] [--with-client]` | Idempotently hydrate refs, sync bundled skills to `.agents/skills` + `.claude/skills`, run codegen, and run `doctor` |
| `rmar doctor [--profile sim\|hw]` | Verify Python, ROS, workspace manifests, managed blocks, agent skill freshness, and SSoT freshness |
| `rmar sync` | Compile SSoT manifests into ROS YAMLs, `marionette_topics.py`, MCU `.h`, `marionette.contract.json`, TS bindings, and refresh agent skills |
| `rmar skills list` | List resolved skills with source, `.agents`/`.claude` status, and description |
| `rmar skills sync` | Write bundled `marionette-*` skills to `.agents/skills` and mirror all skills to `.claude/skills` |
| `rmar skills check` | Exit `1` on skill drift, conflicts, or invalid skills (for CI / pre-commit) |
| `rmar refs sync [--target <p>]` | Sync read-only ROS/Gazebo reference mirror and `INDEX.md` |
| `rmar audit [--changed]` | Run static AST, QoS, SDF collision, and 4-bucket package boundary checks |
| `rmar test [--tier ...] [--changed]` | Run deterministic wave-scheduled tests with profiling & artifacts |
| `rmar coverage` | Verify every `marionette.yaml` contract is covered at or below `required_tier` |
| `rmar replay <clip>` | Replay recorded event/MCAP clips with markers |
| `rmar harvest <artifact_dir>` | Deduplicate and copy anomaly snapshots for retraining |
| `rmar agent [--profile sim\|hw]` | Start live Agent HTTP/WS gateway (auto-wires `LiveRos2AgentGateway` when `rclpy` is available) |
| `rmar mock-agent` | Start lightweight synthetic/bag replay Agent for client development |
| `rmar export --robot <id> --format bundle\|docker` | Export isolated single-robot artifact with `udev` rules & checksums |
| `rmar deploy --robot <id> --host <ip>` | Atomic SSH deploy with rollback & remote health check |

## Examples

- **[examples/warehouse_fleet_sample/](examples/warehouse_fleet_sample/):** Two-robot ROS 2 Humble + Gazebo Fortress workspace (`rover_alpha` / `beacon_vision` + `rover_beta` / `dock_control`) with Unit, Tier 1, black-box Tier 2, and Tier 3 full-mission tests.
- **[examples/warehouse_python_client_sample/](examples/warehouse_python_client_sample/):** Default Python client example (`language: python`) using the zero-dep `MarionetteHttpClient` SDK and universal `marionette.contract.json`.
- **[examples/warehouse_client_sample/](examples/warehouse_client_sample/):** TypeScript GCS PWA example (`language: typescript`) compiled with pure `tsc` native ES modules.

## Documentation & Policies

- Architecture overview: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
- Contribution workflow & repo rules: [CONTRIBUTING.md](CONTRIBUTING.md)
- Agent operating guidelines: [AGENTS.md](AGENTS.md)
- License (Apache-2.0): [LICENSE](LICENSE)
