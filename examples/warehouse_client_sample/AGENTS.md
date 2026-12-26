# Warehouse Client Sample — Agent Guardrails

- Client workspaces emit **only** TypeScript bindings (`marionette.types.ts`, `marionette.client.ts`) into `src/generated/`. Never add ROS 2, Gazebo, or Python robot code here.
- Respect the single-operator Control Lease, 100–200 ms dead-man's switch heartbeat, and priority Soft E-Stop in all UI controls.
- Verify contract hash parity (`MARIONETTE_CONFIG_SHA256`) against `/preflight` in `tests/test_client_contract.py`.

<!-- MARIONETTE:START -->
## Marionette Workspace Context

- **Active Target Profile:** `humble-fortress`
- **Reference Index:** `.marionette/refs/INDEX.md`

### Skill Routing Table

| Skill | Scope | Path |
| --- | --- | --- |
| `client_web.md` | PWA client, WebSocket lease/heartbeat, and mock-agent | `.marionette/skills/core/client_web.md` |
| `testing.md` | Deterministic contract and integration tests | `.marionette/skills/core/testing.md` |
<!-- MARIONETTE:END -->
