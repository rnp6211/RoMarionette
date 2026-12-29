"""Unit tests for the sim-time rolling event ring buffer."""

import json
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from romarionette.core.artifacts.recorder import (
    MARKER_TOPIC,
    RecordedEvent,
    RollingRingBuffer,
    load_recorded_events,
)


def test_recorded_event_is_frozen_and_stores_fields() -> None:
    event = RecordedEvent(sim_time=1.25, topic="/odom", payload={"x": 2.0, "y": -0.5})

    assert event.sim_time == 1.25
    assert event.topic == "/odom"
    assert event.payload == {"x": 2.0, "y": -0.5}

    with pytest.raises(FrozenInstanceError):
        event.sim_time = 2.0  # type: ignore[misc]


def test_ring_buffer_validates_window_s() -> None:
    default_buf = RollingRingBuffer()
    assert default_buf.window_s == 5.0

    zero_buf = RollingRingBuffer(window_s=0.0)
    assert zero_buf.window_s == 0.0

    with pytest.raises(ValueError, match="window_s"):
        RollingRingBuffer(window_s=-0.1)

    with pytest.raises(ValueError, match="window_s"):
        RollingRingBuffer(window_s=float("nan"))


def test_push_evicts_events_older_than_sim_time_window() -> None:
    buf = RollingRingBuffer(window_s=5.0)

    e0 = RecordedEvent(sim_time=0.0, topic="/clock", payload={"seq": 0})
    e2 = RecordedEvent(sim_time=2.0, topic="/odom", payload={"seq": 1})
    e4 = RecordedEvent(sim_time=4.0, topic="/odom", payload={"seq": 2})
    e5 = RecordedEvent(sim_time=5.0, topic="/odom", payload={"seq": 3})

    for event in (e0, e2, e4, e5):
        buf.push(event)

    # At sim_time=5.0, cutoff is 0.0; event at exact boundary 0.0 is retained.
    assert buf.events() == [e0, e2, e4, e5]

    # At sim_time=5.5, cutoff is 0.5; e0 is evicted.
    e55 = RecordedEvent(sim_time=5.5, topic="/scan", payload={"seq": 4})
    buf.push(e55)
    assert buf.events() == [e2, e4, e5, e55]

    # Large sim-time jump evicts all prior events outside the 5.0s window.
    e12 = RecordedEvent(sim_time=12.0, topic="/cmd_vel", payload={"seq": 5})
    buf.push(e12)
    assert buf.events() == [e12]


def test_mark_records_marionette_marker_and_evicts_old_events() -> None:
    buf = RollingRingBuffer(window_s=5.0)
    buf.push(RecordedEvent(sim_time=1.0, topic="/odom", payload={"x": 0.0}))

    buf.mark(sim_time=2.5, label="stage_start")
    metadata: dict[str, object] = {"severity": "warn", "attempt": 2}
    buf.mark(sim_time=7.0, label="fault_injected", metadata=metadata)
    metadata["severity"] = "mutated_later"

    events = buf.events()
    assert len(events) == 2
    assert events[0] == RecordedEvent(
        sim_time=2.5,
        topic=MARKER_TOPIC,
        payload={"label": "stage_start"},
    )
    assert events[1] == RecordedEvent(
        sim_time=7.0,
        topic="/marionette/marker",
        payload={"label": "fault_injected", "metadata": {"severity": "warn", "attempt": 2}},
    )

    with pytest.raises(ValueError, match="label"):
        buf.mark(sim_time=8.0, label="   ")


def test_events_returns_snapshot_copy() -> None:
    buf = RollingRingBuffer(window_s=5.0)
    event = RecordedEvent(sim_time=1.0, topic="/imu", payload={"az": 9.81})
    buf.push(event)

    snapshot = buf.events()
    snapshot.clear()
    snapshot.append(RecordedEvent(sim_time=99.0, topic="/fake", payload={}))

    assert buf.events() == [event]


def test_flush_jsonl_creates_parent_dirs_and_writes_json_lines(tmp_path: Path) -> None:
    buf = RollingRingBuffer(window_s=5.0)
    buf.push(RecordedEvent(sim_time=1.0, topic="/odom", payload={"vx": 0.4}))
    buf.mark(sim_time=2.0, label="checkpoint", metadata={"stage": "nav"})

    output_path = tmp_path / "artifacts" / "run_001" / "blackbox.jsonl"
    returned = buf.flush_jsonl(output_path)

    assert returned == output_path
    assert output_path.is_file()

    lines = output_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    parsed = [json.loads(line) for line in lines]
    assert parsed == [
        {"sim_time": 1.0, "topic": "/odom", "payload": {"vx": 0.4}},
        {
            "sim_time": 2.0,
            "topic": "/marionette/marker",
            "payload": {"label": "checkpoint", "metadata": {"stage": "nav"}},
        },
    ]
    # Flushing is non-destructive to the rolling window.
    assert len(buf.events()) == 2


def test_flush_jsonl_empty_buffer_writes_empty_file(tmp_path: Path) -> None:
    buf = RollingRingBuffer(window_s=5.0)
    output_path = tmp_path / "empty" / "trace.jsonl"

    returned = buf.flush_jsonl(output_path)

    assert returned == output_path
    assert output_path.read_text(encoding="utf-8") == ""


def test_load_recorded_events_round_trip(tmp_path: Path) -> None:
    buf = RollingRingBuffer(window_s=10.0)
    ev1 = RecordedEvent(sim_time=1.0, topic="/odom", payload={"x": 1.5, "y": -0.2})
    ev2 = RecordedEvent(sim_time=2.5, topic="/scan", payload={"ranges": [1.0, 2.0]})
    buf.push(ev1)
    buf.push(ev2)
    buf.mark(sim_time=3.0, label="fault_injected", metadata={"code": 7})

    output_path = tmp_path / "run" / "events.jsonl"
    buf.flush_jsonl(output_path)

    loaded = load_recorded_events(output_path)
    assert loaded == buf.events()


def test_load_recorded_events_skips_blank_lines_and_handles_empty(tmp_path: Path) -> None:
    jsonl_path = tmp_path / "with_blanks.jsonl"
    jsonl_path.write_text(
        '\n   \n{"sim_time": 1.5, "topic": "/clock", "payload": {"seq": 1}}\n\t\n',
        encoding="utf-8",
    )

    assert load_recorded_events(jsonl_path) == [
        RecordedEvent(sim_time=1.5, topic="/clock", payload={"seq": 1}),
    ]

    empty_path = tmp_path / "empty.jsonl"
    empty_path.write_text("", encoding="utf-8")
    assert load_recorded_events(empty_path) == []


def test_load_recorded_events_raises_file_not_found_when_missing(tmp_path: Path) -> None:
    missing = tmp_path / "does_not_exist.jsonl"
    with pytest.raises(FileNotFoundError):
        load_recorded_events(missing)
