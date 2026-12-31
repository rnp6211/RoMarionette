## Summary

<!-- Concise summary of what this PR changes and why. -->

## Scope

- **Milestone / Area:**
- **Subsystem / Module:**
- **Out of Scope:**

## Linked Issue

Closes #

## Verification Evidence

| Command | Exit Code | Output / Summary |
| --- | --- | --- |
| `uv run ruff check .` | `0` | |
| `uv run ruff format --check .` | `0` | |
| `uv run pytest` | `0` | |

## Checklist

- [ ] Branched off `main` (`<type>/<scope>-<topic>`)
- [ ] Tests added or updated for new/changed behavior
- [ ] `ruff` lint and format checks are clean
- [ ] Core logic is isolated in `core/`
- [ ] No unapproved core dependencies added
- [ ] Squash-and-merge ready (clean title matching `<type>(<scope>): <summary>`)
