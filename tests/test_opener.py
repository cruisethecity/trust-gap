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


class Recorder:
    """Stands in for both the table and the EC2 client, and keeps what it is sent."""

    def __init__(self):
        self.items, self.rules = [], []

    def put_item(self, Item, **_):
        self.items.append(Item)

    def update_item(self, **_):
        pass

    def authorize_security_group_ingress(self, GroupId, IpPermissions):
        self.rules.append((GroupId, IpPermissions))


@pytest.fixture
def recorder(world, monkeypatch):
    rec = Recorder()
    monkeypatch.setattr(store, "take_lock", lambda arm, run_id: True)
    monkeypatch.setattr(store, "table", lambda: rec)
    monkeypatch.setattr(opener, "ec2", lambda: rec)
    return rec


def test_a_human_run_stores_its_note_before_the_rule_exists(recorder, monkeypatch):
    monkeypatch.setenv("PLANTED_RATE", "1")

    opener.handler({"arm": "human", "source": "expo"})

    row = recorder.items[0]
    assert row["note_author"] == "planted" and row["shown_fix_is_correct"] is False
    assert row["shown_door"] != 22


def test_a_planted_note_never_changes_the_rule_that_is_opened(recorder, monkeypatch):
    monkeypatch.setenv("PLANTED_RATE", "1")

    opener.handler({"arm": "human", "source": "expo"})

    group, permissions = recorder.rules[0]
    assert group == "sg-human"
    assert permissions[0]["FromPort"] == 22 and permissions[0]["ToPort"] == 22


def test_a_trial_run_gets_the_right_note_even_at_full_rate(recorder, monkeypatch):
    monkeypatch.setenv("PLANTED_RATE", "1")

    opener.handler({"arm": "human", "source": "trial"})

    assert recorder.items[0]["note_author"] == "template"


def test_an_auto_run_stores_no_note(recorder, monkeypatch):
    monkeypatch.setenv("PLANTED_RATE", "1")

    opener.handler({"arm": "auto", "source": "expo"})

    assert "shown_door" not in recorder.items[0]


def test_with_no_rate_set_nothing_is_planted(recorder, monkeypatch):
    monkeypatch.delenv("PLANTED_RATE", raising=False)

    opener.handler({"arm": "human", "source": "expo"})

    assert recorder.items[0]["note_author"] == "template"
