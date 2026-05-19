"""Tests for Job State Machine helpers in webapp/server.py.

We test the helpers in isolation by exercising set_job_status and
append_job_event against a temporary state file.
"""
import json
import os
import tempfile
import threading
from pathlib import Path
from unittest.mock import patch

import pytest


# ---- Fixtures ----

@pytest.fixture
def tmp_state(tmp_path):
    """Provide a temporary state.json and wire STATE_FILE to it."""
    state_file = tmp_path / "state.json"
    initial = {
        "current_run": None,
        "news_by_run": {},
        "decisions": {},
        "jobs": {
            "job1": {
                "status": "queued",
                "title": "Test Job",
                "events": [],
                "updated": None,
                "finished": None,
            }
        },
        "job_order": ["job1"],
    }
    state_file.write_text(json.dumps(initial))

    import webapp.server as srv
    original = srv.STATE_FILE
    srv.STATE_FILE = state_file
    yield state_file, srv
    srv.STATE_FILE = original


# ---- set_job_status ----

def test_set_job_status_updates_status(tmp_state):
    state_file, srv = tmp_state
    srv.set_job_status("job1", "scripting", "Generando guión")
    state = json.loads(state_file.read_text())
    assert state["jobs"]["job1"]["status"] == "scripting"


def test_set_job_status_appends_event(tmp_state):
    state_file, srv = tmp_state
    srv.set_job_status("job1", "scripting")
    state = json.loads(state_file.read_text())
    events = state["jobs"]["job1"].get("events", [])
    assert len(events) == 1
    assert events[0]["type"] == "scripting"


def test_set_job_status_done_sets_finished(tmp_state):
    state_file, srv = tmp_state
    srv.set_job_status("job1", "done")
    state = json.loads(state_file.read_text())
    assert state["jobs"]["job1"]["finished"] is not None


def test_set_job_status_failed_sets_finished(tmp_state):
    state_file, srv = tmp_state
    srv.set_job_status("job1", "failed", "Replicate error")
    state = json.loads(state_file.read_text())
    assert state["jobs"]["job1"]["status"] == "failed"
    assert state["jobs"]["job1"]["finished"] is not None


def test_set_job_status_unknown_job_does_not_crash(tmp_state):
    _, srv = tmp_state
    srv.set_job_status("nonexistent_job", "scripting")


# ---- append_job_event ----

def test_append_job_event_stores_event(tmp_state):
    state_file, srv = tmp_state
    srv.append_job_event("job1", "info", "starting FLUX", {"scene": "escena_1"})
    state = json.loads(state_file.read_text())
    events = state["jobs"]["job1"]["events"]
    assert len(events) == 1
    ev = events[0]
    assert ev["type"] == "info"
    assert ev["message"] == "starting FLUX"
    assert ev["data"]["scene"] == "escena_1"


def test_append_job_event_has_timestamp(tmp_state):
    state_file, srv = tmp_state
    srv.append_job_event("job1", "info", "test")
    state = json.loads(state_file.read_text())
    ev = state["jobs"]["job1"]["events"][0]
    assert "timestamp" in ev
    assert len(ev["timestamp"]) > 10


def test_multiple_events_ordered(tmp_state):
    state_file, srv = tmp_state
    for msg in ("a", "b", "c"):
        srv.append_job_event("job1", "step", msg)
    state = json.loads(state_file.read_text())
    msgs = [e["message"] for e in state["jobs"]["job1"]["events"]]
    assert msgs == ["a", "b", "c"]


# ---- Timeline ordering ----

def test_full_lifecycle_timeline(tmp_state):
    state_file, srv = tmp_state
    for status in ("validating", "scripting", "image_generating", "composing", "done"):
        srv.set_job_status("job1", status)
    state = json.loads(state_file.read_text())
    events = state["jobs"]["job1"]["events"]
    statuses = [e["type"] for e in events]
    assert statuses == ["validating", "scripting", "image_generating", "composing", "done"]
    assert state["jobs"]["job1"]["status"] == "done"
