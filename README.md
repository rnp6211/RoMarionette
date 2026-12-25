# RoMarionette

> **Marionette pulls the strings; it is not the puppet.**

RoMarionette is an external, agent-driven robotics control and verification harness for ROS environments. It separates core orchestration, skill execution, and workspace state from the target robot stack so an agent can inspect, drive, and verify ROS systems reproducibly without embedding itself inside the robot runtime.

## Quickstart

### Local with `uv`

```bash
uv python install 3.11
uv sync --extra dev
uv run romarionette --help
```

### Docker Compose (Recommended for Windows/Linux Parity)

```bash
docker compose -f .docker/docker-compose.yml run --rm dev uv run romarionette --help
docker compose -f .docker/docker-compose.yml run --rm dev uv run pytest
```

## CLI Commands (`romarionette` / `rmar`)

Both `romarionette` and its short alias `rmar` expose the same CLI surface:

| Command | Purpose |
| --- | --- |
| `rmar init` | Initialize a `.marionette/` workspace in the current repository |
| `rmar doctor` | Verify Python, ROS, Docker, and workspace toolchain health |
| `rmar status` | Show current Marionette state, active targets, and generated artifacts |
| `rmar --version` | Print installed RoMarionette version |
| `rmar --help` | List available commands and options |

## Roadmap Status

**Current Phase: Phase 0 — Foundation & Bootstrap**

| Phase | Focus | Status |
| --- | --- | --- |
| Phase 0 | Repository bootstrap, packaging, Docker dev env, CI, core scaffolding | In Progress |
| Phase 1 | Core workspace state, config schema, and diagnostics | Planned |
| Phase 2 | ROS introspection and reference extraction | Planned |
| Phase 3 | Skill runtime and generated client interfaces | Planned |
| Phase 4 | Execution engine, telemetry, and artifact capture | Planned |
| Phase 5 | Simulation & verification harness integration | Planned |
| Phase 6 | Multi-target orchestration and safety gates | Planned |
| Phase 7 | Hardening, release automation, and documentation polish | Planned |

## Documentation & Policies

- Architecture overview: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
- Contribution workflow & repo rules: [CONTRIBUTING.md](CONTRIBUTING.md)
- Agent operating guidelines: [AGENTS.md](AGENTS.md)
- License (Apache-2.0): [LICENSE](LICENSE)
