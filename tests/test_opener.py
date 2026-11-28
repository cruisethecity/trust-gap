"""The opener: it refuses anything outside the fixed lists before doing anything."""

from __future__ import annotations

import pytest

from trust_gap import opener, store


@pytest.mark.parametrize(
    "bad_event",
    [
        {},
        {"arm": "auto"},
        {"source": "trial"},
        {"arm": "both", "source": "trial"},
        {"arm": "auto", "source": "attacker"},
        {"arm": "AUTO", "source": "trial"},
        {"arm": ["auto"], "source": "trial"},
    ],
)
def test_bad_input_is_refused_before_any_lock_or_rule(world, monkeypatch, bad_event):
    def fail(*args, **kwargs):
        raise AssertionError("nothing should be reached on bad input")

    monkeypatch.setattr(store, "take_lock", fail)
    monkeypatch.setattr(opener, "ec2", fail)

    assert opener.handler(bad_event)["status"] == "rejected"


def test_a_busy_arm_adds_no_rule(world, monkeypatch):
    def fail(*args, **kwargs):
        raise AssertionError("no rule should be added while the arm is busy")

    monkeypatch.setattr(store, "take_lock", lambda arm, run_id: False)
    monkeypatch.setattr(opener, "ec2", fail)

    assert opener.handler({"arm": "auto", "source": "trial"}) == {"status": "busy", "arm": "auto"}
