# Contributing to RoMarionette

Thank you for contributing to RoMarionette. Please follow the setup, branching, testing, and review conventions below so changes stay clean, reproducible, and verifiable across platforms.

## Development Setup

### Option 1: Docker Compose (Recommended for Windows/Linux Parity)

Docker Compose provides a consistent Linux + Python 3.11 environment for running tests, linting, and ROS-adjacent tooling across Windows and Linux hosts:

```bash
docker compose -f .docker/docker-compose.yml run --rm dev uv sync --extra dev
docker compose -f .docker/docker-compose.yml run --rm dev uv run pytest
```

### Option 2: Local `uv`

```bash
uv python install 3.11
uv sync --extra dev
```

## Branch Policy

- **Never push directly to `main`.** All changes must enter `main` through a pull request.
- Branch off the latest `main` using the naming pattern:
  ```text
  <type>/<scope>-<topic>
  ```
  Examples: `feat/phase0-bootstrap`, `fix/cli-exit-code`, `docs/arch-boundaries`, `chore/ci-ruff-matrix`.

## Commit Convention

Use scoped Conventional Commits:

```text
<type>(<scope>): <summary>
```

Common types: `feat`, `fix`, `docs`, `refactor`, `test`, `chore`, `ci`, `build`.
Examples:
- `feat(core): add workspace config loader`
- `fix(cli): handle missing .marionette directory`
- `chore(repo): add GitHub issue and PR templates`

## Code Quality & Verification

Run `ruff` and `pytest` before opening or updating any pull request:

```bash
uv run ruff check src tests examples
uv run ruff format --check src tests examples
uv run pytest
```

Via Docker Compose:

```bash
docker compose -f .docker/docker-compose.yml run --rm dev uv run ruff check src tests examples
docker compose -f .docker/docker-compose.yml run --rm dev uv run ruff format --check src tests examples
docker compose -f .docker/docker-compose.yml run --rm dev uv run pytest
```

### Versioning & Release Policy (`0.x` Zero-Versioning)

RoMarionette is pre-1.0 (`0.1.0`):
- **Minor bumps (`0.x.0`):** Breaking API, CLI, or module-layout changes are permitted while preparing for `1.0`.
- **Patch bumps (`0.x.y`):** Backwards-compatible fixes and non-breaking additions only.
- **Verification Gate:** Before merging any PR to `main`, run `./scripts/verify.sh` (integrity check, `ruff check`/`format --check`, audit, full `pytest`, fleet sample offline tests, hardware export, and continuous pipeline checks) plus `romarionette skills check` across all 3 examples.
- **Tag Releases:** Pushing a `v*` tag triggers `.github/workflows/release.yml`, which builds `.whl`/`.tar.gz`, generates release notes via `scripts/generate_changelog.py`, publishes the GitHub Release, and opens a `chore/changelog-<tag>` PR updating `CHANGELOG.md` (latest release at the top).

## Cross-Agent Skills

- Bundled skills live in `src/romarionette/assets/skills_core/marionette-<topic>/SKILL.md` with YAML frontmatter
  whose `name` matches the folder and whose `description` says when to use it.
- `romarionette ready`, `romarionette sync`, and `romarionette skills sync` write all bundled `marionette-*`
  folders to `.agents/skills/` and mirror them (plus workspace-owned `.agents/skills/<slug>/` folders) to
  `.claude/skills/`, tracked by `.marionette/skills_manifest.json`.
- Before opening a PR, run `uv run romarionette skills check --path <workspace>` (or `skills sync` to repair drift).
  Add `--path` for each example workspace as well; `doctor` reports the same freshness under
  `skills_agent_freshness`.
- Never commit generated `.agents/skills/marionette-*/`, generated `.claude/skills/` mirrors, or
  `.marionette/skills_manifest.json`; commit your own `.agents/skills/<your-skill>/SKILL.md` instead
  (hand-written `.claude/skills/` skills remain yours).

## Merge Policy

- **Squash-and-merge only.** Regular merge commits and rebase merges are disabled so `main` maintains a linear, single-commit-per-PR history.
- Source branches are automatically deleted on merge.

## GitHub Repository & Branch Protection Setup (`gh api`)

Repository maintainers can enforce squash-only merges and `main` branch protection using the GitHub CLI (`gh`):

```bash
# 1. Enforce squash-and-merge only and delete head branches on merge
gh api \
  --method PATCH \
  -H "Accept: application/vnd.github+json" \
  /repos/rnp6211/RoMarionette \
  -F allow_squash_merge=true \
  -F allow_merge_commit=false \
  -F allow_rebase_merge=false \
  -F delete_branch_on_merge=true

# 2. Protect main branch (no direct pushes, require PR, require linear history)
gh api \
  --method PUT \
  -H "Accept: application/vnd.github+json" \
  /repos/rnp6211/RoMarionette/branches/main/protection \
  --input - <<'EOF'
{
  "required_status_checks": {
    "strict": true,
    "contexts": ["lint", "test"]
  },
  "enforce_admins": true,
  "required_pull_request_reviews": {
    "dismiss_stale_reviews": true,
    "required_approving_review_count": 0
  },
  "restrictions": null,
  "required_linear_history": true,
  "allow_force_pushes": false,
  "allow_deletions": false
}
EOF
```
