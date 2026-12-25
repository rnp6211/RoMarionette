# Client Web & Teleop Skill

## Trigger Scope

Activate when developing, testing, or verifying the Marionette Client PWA, companion WebSocket/REST control plane, or `romarionette mock-agent` workflows.

## Hard Constraints (Do / Don't)

- **Do** enforce a single-operator `ControlLease` (`READ_ONLY` by default; only one active `holder_id` may send `cmd_vel`).
- **Do** transmit a dead-man heartbeat every 100–200 ms while actively driving so stale leases drop to `SAFE_IDLE` and zero velocity.
- **Do** latch `E_STOP` immediately on trigger, revoking the lease and zeroing velocity without waiting for heartbeat timeout.
- **Do** test Client PWA flows locally against `romarionette mock-agent` before connecting to live hardware or Gazebo.
- **Don't** allow multiple operators to drive concurrently or send `cmd_vel` without a valid lease.
- **Don't** rely solely on browser timers to halt motion; safety zeroing must occur server-side inside the agent.

## Reference Boilerplate

```python
from romarionette.agent.mock_agent import MockAgent

agent = MockAgent(deadman_timeout_s=0.2)
assert agent.lease.acquire("op-1", now=1.0)
assert agent.send_cmd_vel("op-1", vx=0.5, wz=0.1, now=1.1)
```

## Required Verification Command

```bash
uv run pytest -q tests/test_mock_agent.py
```
