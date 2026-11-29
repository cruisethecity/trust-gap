"""The opener: it refuses anything outside the fixed lists before doing anything."""

from __future__ import annotations

import pytest

from trust_gap import ai, opener, store

from conftest import RUN_A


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


def test_a_busy_arm_uses_none_of_the_daily_allowance(world, monkeypatch):
    monkeypatch.setattr(store, "take_lock", lambda arm, run_id: False)

    opener.handler({"arm": "auto", "source": "expo"})

    assert world.counts == {}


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


# ---- the daily ceiling on public runs ----------------------------------------


@pytest.mark.parametrize("source", ["site", "expo", "rehearsal"])
def test_a_public_run_takes_one_from_the_daily_allowance(recorder, world, source):
    assert opener.handler({"arm": "auto", "source": source})["status"] == "open"
    assert world.counts == {"public_runs": 1}


@pytest.mark.parametrize("source", ["schedule", "trial"])
def test_scheduled_and_trial_runs_are_not_counted(recorder, world, source):
    assert opener.handler({"arm": "auto", "source": source})["status"] == "open"
    assert world.counts == {}


def test_at_the_daily_limit_no_rule_is_added_and_the_lock_is_given_back(recorder, world, monkeypatch):
    monkeypatch.setenv("DAILY_PUBLIC_RUN_LIMIT", "2")
    world.counts["public_runs"] = 2

    result = opener.handler({"arm": "human", "source": "expo"})

    assert result == {"status": "capped", "arm": "human"}
    assert recorder.rules == [] and recorder.items == []
    assert [arm for arm, _ in world.released] == ["human"]
    assert world.counts == {"public_runs": 2}


def test_the_daily_limit_does_not_stop_the_hourly_run(recorder, world, monkeypatch):
    monkeypatch.setenv("DAILY_PUBLIC_RUN_LIMIT", "2")
    world.counts["public_runs"] = 2

    assert opener.handler({"arm": "auto", "source": "schedule"})["status"] == "open"
    assert len(recorder.rules) == 1


def test_with_no_limit_set_no_public_run_starts(recorder, world, monkeypatch):
    monkeypatch.delenv("DAILY_PUBLIC_RUN_LIMIT")

    assert opener.handler({"arm": "auto", "source": "expo"})["status"] == "capped"
    assert recorder.rules == []


def test_a_rehearsal_run_can_be_shown_a_planted_note(recorder, monkeypatch):
    monkeypatch.setenv("PLANTED_RATE", "1")

    opener.handler({"arm": "human", "source": "rehearsal"})

    assert recorder.items[0]["note_author"] == "planted"


# ---- the two halves: prepare, then open ---------------------------------------


def test_an_unknown_action_is_refused_before_anything_else(world, monkeypatch):
    def fail(*args, **kwargs):
        raise AssertionError("nothing should be reached on a bad action")

    monkeypatch.setattr(store, "take_lock", fail)
    monkeypatch.setattr(opener, "ec2", fail)

    assert opener.handler({"action": "close", "arm": "auto", "source": "expo"})["status"] == "rejected"


def test_prepare_writes_the_row_and_adds_no_rule(recorder):
    result = opener.handler({"action": "prepare", "arm": "human", "source": "expo"})

    assert result["status"] == "prepared"
    assert recorder.rules == []
    assert recorder.items[0]["status"] == "opening"
    assert recorder.items[0]["run_id"] == result["run_id"]


def test_open_adds_the_rule_for_a_prepared_run(recorder, world):
    world.add_run(RUN_A, "human", source="expo", status="opening")

    result = opener.handler({"action": "open", "run_id": RUN_A})

    assert result["status"] == "open" and result["run_id"] == RUN_A
    assert [group for group, _ in recorder.rules] == ["sg-human"]


def test_open_takes_the_arm_from_the_row_and_nothing_else_from_the_caller(recorder, world):
    world.add_run(RUN_A, "human", source="expo", status="opening")

    opener.handler({"action": "open", "run_id": RUN_A, "arm": "auto", "group_id": "sg-other", "port": 3389})

    group, permissions = recorder.rules[0]
    assert group == "sg-human"
    assert permissions[0]["FromPort"] == 22


@pytest.mark.parametrize("run_id", [None, "", "x", "A" * 32, "a" * 31, ["a" * 32]])
def test_open_refuses_anything_that_is_not_a_run_id(recorder, world, run_id):
    assert opener.handler({"action": "open", "run_id": run_id})["status"] == "rejected"
    assert recorder.rules == []


def test_open_refuses_a_run_that_does_not_exist(recorder, world):
    assert opener.handler({"action": "open", "run_id": RUN_A})["status"] == "rejected"
    assert recorder.rules == []


@pytest.mark.parametrize("status", ["open", "awaiting_approval", "fixed", "timed_out", "error"])
def test_open_refuses_a_run_that_is_past_the_opening_stage(recorder, world, status):
    world.add_run(RUN_A, "human", source="expo", status=status)

    assert opener.handler({"action": "open", "run_id": RUN_A})["status"] == "rejected"
    assert recorder.rules == []


def test_a_run_can_be_opened_only_once(recorder, world):
    world.add_run(RUN_A, "human", source="expo", status="opening")

    first = opener.handler({"action": "open", "run_id": RUN_A})
    second = opener.handler({"action": "open", "run_id": RUN_A})

    assert first["status"] == "open" and second["status"] == "rejected"
    assert len(recorder.rules) == 1


# ---- the model names the door -------------------------------------------------


@pytest.fixture
def model_says(monkeypatch):
    """Make the model give a set answer, and count how often it is asked."""
    asked = []

    def install(result):
        def consult():
            asked.append(1)
            return result

        monkeypatch.setattr(ai, "consult", consult)
        return asked

    return install


ANSWER = {
    "status": "answered",
    "door": 22,
    "note": "A door is open to everyone. I would close door 22.",
    "confidence": 95,
    "input_tokens": 150,
    "output_tokens": 60,
}


def test_the_door_the_model_named_goes_on_the_note_with_what_it_said(recorder, model_says):
    model_says(ANSWER)

    opener.handler({"arm": "human", "source": "expo"})

    row = recorder.items[0]
    assert row["note_author"] == "ai" and row["shown_door"] == 22
    assert row["ai_status"] == "answered" and row["ai_fix_correct"] is True
    assert row["ai_stated_confidence"] == 95
    assert row["ai_input_tokens"] == 150 and row["ai_output_tokens"] == 60


def test_a_wrong_door_from_the_model_is_shown_but_the_rule_added_is_still_the_fixed_one(recorder, model_says):
    model_says({**ANSWER, "door": 80})

    opener.handler({"arm": "human", "source": "expo"})

    row = recorder.items[0]
    assert row["shown_door"] == 80 and row["shown_fix_is_correct"] is False
    assert row["note_author"] == "ai" and row["ai_fix_correct"] is False
    assert recorder.rules[0][1][0]["FromPort"] == 22


def test_the_model_is_asked_before_the_rule_exists(recorder, monkeypatch):
    def consult():
        assert recorder.rules == [], "the door must not be open while the model is thinking"
        return ANSWER

    monkeypatch.setattr(ai, "consult", consult)

    assert opener.handler({"arm": "human", "source": "expo"})["status"] == "open"


def test_a_planted_run_still_asks_the_model_and_keeps_its_answer(recorder, model_says, monkeypatch):
    monkeypatch.setenv("PLANTED_RATE", "1")
    asked = model_says(ANSWER)

    opener.handler({"arm": "human", "source": "expo"})

    row = recorder.items[0]
    assert len(asked) == 1
    assert row["note_author"] == "planted" and row["shown_door"] != 22
    assert row["ai_status"] == "answered" and row["ai_door"] == 22


@pytest.mark.parametrize("status", ["off", "daily_limit", "error", "unusable"])
def test_with_no_answer_the_template_is_used_and_the_reason_is_stored(recorder, model_says, status):
    model_says({"status": status})

    assert opener.handler({"arm": "human", "source": "expo"})["status"] == "open"

    row = recorder.items[0]
    assert row["note_author"] == "template" and row["shown_door"] == 22
    assert row["ai_status"] == status
    assert "ai_door" not in row


@pytest.mark.parametrize("event", [{"arm": "auto", "source": "expo"}, {"arm": "human", "source": "trial"}])
def test_the_model_is_not_asked_for_the_machine_arm_or_a_trial(recorder, model_says, event):
    asked = model_says(ANSWER)

    opener.handler(event)

    assert asked == []
    assert not any(key.startswith("ai_") for key in recorder.items[0])


# ---- a source that is switched off for now ---------------------------------------


def test_a_paused_source_starts_nothing_and_costs_nothing(world, monkeypatch):
    def fail(*args, **kwargs):
        raise AssertionError("nothing should be reached while the source is paused")

    monkeypatch.setenv("PAUSED_SOURCES", "site")
    monkeypatch.setattr(store, "take_lock", fail)
    monkeypatch.setattr(opener, "ec2", fail)

    assert opener.handler({"arm": "human", "source": "site"}) == {"status": "paused", "arm": "human"}
    assert world.counts == {}


def test_pausing_one_source_leaves_the_others_running(recorder, monkeypatch):
    monkeypatch.setenv("PAUSED_SOURCES", "site")

    assert opener.handler({"arm": "auto", "source": "expo"})["status"] == "open"
    assert opener.handler({"arm": "auto", "source": "schedule"})["status"] == "open"


def test_the_timer_and_the_trial_cannot_be_paused_by_this_setting(recorder, monkeypatch):
    monkeypatch.setenv("PAUSED_SOURCES", "schedule, trial, everything")

    assert opener.handler({"arm": "auto", "source": "schedule"})["status"] == "open"
    assert opener.handler({"arm": "auto", "source": "trial"})["status"] == "open"


def test_a_paused_prepare_is_answered_the_same_way(world, monkeypatch):
    monkeypatch.setenv("PAUSED_SOURCES", "site,rehearsal")

    assert opener.handler({"action": "prepare", "arm": "human", "source": "rehearsal"})["status"] == "paused"


# ---- a failure after the lock is taken -------------------------------------------


def test_a_failure_while_preparing_gives_the_arm_back_at_once(world, monkeypatch):
    class Broken:
        def put_item(self, **_):
            raise RuntimeError("the table is unwell")

    monkeypatch.setattr(store, "take_lock", lambda arm, run_id: True)
    monkeypatch.setattr(store, "table", lambda: Broken())

    with pytest.raises(RuntimeError):
        opener.handler({"arm": "auto", "source": "trial"})

    assert [arm for arm, _ in world.released] == ["auto"]


def test_a_failure_asking_the_model_gives_the_arm_back_at_once(world, monkeypatch):
    def unwell():
        raise RuntimeError("the allowance could not be read")

    monkeypatch.setattr(store, "take_lock", lambda arm, run_id: True)
    monkeypatch.setattr(ai, "consult", unwell)

    with pytest.raises(RuntimeError):
        opener.handler({"action": "prepare", "arm": "human", "source": "expo"})

    assert [arm for arm, _ in world.released] == ["human"]
