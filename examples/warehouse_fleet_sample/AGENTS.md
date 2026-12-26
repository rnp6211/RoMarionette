# Warehouse Fleet Sample — Agent Guardrails

- Keep the 4-bucket layout (`src/shared/`, `src/robot_1/`, `src/robot_2/`, `src/sim/`). Never add `sim/` or `ros_gz_*` deps to `shared/` or robot packages.
- Use `/clock` sim-time only — no `time.sleep()` or `create_wall_timer()` in robot nodes or tests.
- Keep `tests/test_tier2_control.py` 100% black-box via `marionette_sim` (zero direct controller imports or manual `.step()` loops). Put direct object tests in `tests/test_unit_fleet.py`.

<!-- MARIONETTE:START -->
## Marionette Workspace Context

- **Active Target Profile:** `humble-fortress`
- **Reference Index:** `.marionette/refs/INDEX.md`

### Skill Routing Table

| Skill | Scope | Path |
| --- | --- | --- |
| `testing.md` | Deterministic tests, tiers, and `@covers` matrix | `.marionette/skills/core/testing.md` |
| `vision.md` | Perception, tracking, and occlusion recovery | `.marionette/skills/core/vision.md` |
| `control.md` | Control loops, safety leases, and E-Stop | `.marionette/skills/core/control.md` |
<!-- MARIONETTE:END -->
