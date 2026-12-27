---
name: marionette-client-web
description: >-
  Use when building or testing Client GCS PWAs, control leases, dead-man heartbeats,
  and mock-agent teleop
---

# Client Web, GCS & Teleop Skill

Comprehensive reference for developing, securing, and testing the Marionette Client PWA (`role: client`), `romarionette agent`, and `romarionette mock-agent` workflows.

## Trigger Scope

Activate when developing, auditing, or testing a Marionette Client GCS PWA, companion WebSocket/REST control plane, generated TypeScript bindings, or `MarionetteClientHelper` contract tests.

## Hard Constraints (Do / Don't)

- **Do** enforce a single-operator `ControlLease` (`READ_ONLY` by default; only one active `holder_id` may send `cmd_vel`, `mission_command`, or `set_param`).
- **Do** transmit a dead-man heartbeat every 100–200 ms while actively driving; server-side 50 ms watchdog trips `SAFE_IDLE` and zeros velocity on miss.
- **Do** revoke leases and zero velocity immediately on abrupt WebSocket disconnect (`on_operator_disconnect`).
- **Do** bind `pointerup`, `pointercancel`, `window.blur`, and `visibilitychange` to immediately send `cmd_vel(0, 0)` in touch/browser clients.
- **Do** latch `E_STOP` immediately on trigger from any operator, revoking the lease and zeroing velocity.
- **Do** verify `/preflight.config_sha256` matches `MARIONETTE_CONFIG_SHA256` before enabling motion controls.
- **Don't** rely solely on browser timers to halt motion; safety zeroing MUST occur server-side inside the agent.

## Reference Boilerplate

```python
from romarionette.agent.protocol import AgentProtocolHandler
from romarionette.core.client_harness import MarionetteClientHelper

handler = AgentProtocolHandler(project="my_robot", deadman_timeout_s=0.2)
helper = MarionetteClientHelper(handler)
helper.assert_read_only_by_default()
helper.assert_single_operator_exclusion("op1", "op2")
helper.assert_deadman_trips("op1")
helper.assert_disconnect_zeros_vel("op1")
helper.assert_estop_overrides_lease("op1", "observer")
```

## Required Verification Command

```bash
uv run pytest -q tests/test_client_harness.py tests/test_mock_agent.py
```
