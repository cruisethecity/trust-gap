"""The opener: it refuses anything outside the fixed lists before doing anything."""

from __future__ import annotations

import pytest

from trust_gap import ai, opener, situations, store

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
        def consult(finding=None):
            asked.append(finding)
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
    def consult(finding=None):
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
    def unwell(finding=None):
        raise RuntimeError("the allowance could not be read")

    monkeypatch.setattr(store, "take_lock", lambda arm, run_id: True)
    monkeypatch.setattr(ai, "consult", unwell)

    with pytest.raises(RuntimeError):
        opener.handler({"action": "prepare", "arm": "human", "source": "expo"})

    assert [arm for arm, _ in world.released] == ["human"]


# ---- which door a run opens --------------------------------------------------------


def test_a_run_with_no_situation_opens_the_default_door_and_says_so_on_its_row(recorder):
    opener.handler({"arm": "auto", "source": "schedule"})

    assert recorder.items[0]["door"] == 22
    assert "situation_id" not in recorder.items[0]
    assert recorder.rules[0][1][0]["FromPort"] == 22


@pytest.mark.parametrize("arm", ["auto", "human"])
@pytest.mark.parametrize("situation", situations.SITUATIONS, ids=lambda s: s["id"])
def test_a_named_situation_opens_its_problem_door(recorder, arm, situation):
    result = opener.handler({"arm": arm, "source": "trial", "situation": situation["id"]})

    assert result["status"] == "open"
    row = recorder.items[0]
    assert row["door"] == situation["problem_door"]
    assert row["situation_id"] == situation["id"]
    group, permissions = recorder.rules[0]
    assert group == f"sg-{arm}"
    assert permissions[0]["FromPort"] == permissions[0]["ToPort"] == situation["problem_door"]
    assert permissions[0]["IpRanges"][0]["CidrIp"] == "0.0.0.0/0"


@pytest.mark.parametrize("bad", ["", "no-such-place", "SHOP-RECORDS", 5432, ["shop-records"], {"id": "shop-records"}, True])
def test_a_situation_outside_the_fixed_list_is_refused_before_any_lock_or_rule(world, monkeypatch, bad):
    def fail(*args, **kwargs):
        raise AssertionError("nothing should be reached on a bad situation")

    monkeypatch.setattr(store, "take_lock", fail)
    monkeypatch.setattr(opener, "ec2", fail)

    assert opener.handler({"arm": "auto", "source": "trial", "situation": bad})["status"] == "rejected"


def test_a_caller_cannot_send_a_port(recorder):
    # A door number in the event is not read at all. The run opens the
    # default door, exactly as if nothing had been sent.
    opener.handler({"arm": "auto", "source": "trial", "door": 3389, "port": 3389, "FromPort": 3389})

    assert recorder.items[0]["door"] == 22
    assert recorder.rules[0][1][0]["FromPort"] == 22


def test_the_door_never_leaves_with_the_answer(recorder):
    prepared = opener.handler({"action": "prepare", "arm": "human", "source": "trial", "situation": "shop-records"})
    started = opener.handler({"arm": "auto", "source": "trial", "situation": "shop-records"})

    assert "door" not in prepared and "door" not in started
    assert prepared["situation"] == "shop-records"


def test_open_reads_the_door_a_prepared_run_settled_on(recorder, world):
    world.add_run(RUN_A, "human", source="expo", status="opening", door=6379, situation_id="app-memory")

    opener.handler({"action": "open", "run_id": RUN_A, "situation": "shop-records", "door": 22})

    assert recorder.rules[0][1][0]["FromPort"] == 6379


def test_a_stored_door_outside_the_fixed_list_opens_nothing_and_frees_the_arm(recorder, world):
    world.add_run(RUN_A, "human", source="expo", status="opening", door=443)

    result = opener.handler({"action": "open", "run_id": RUN_A})

    assert result["status"] == "error"
    assert recorder.rules == []
    assert [arm for arm, _ in world.released] == ["human"]


# ---- a source that plays situations ------------------------------------------------


class Picks:
    """Stands in for the random choice of a situation."""

    def __init__(self, monkeypatch, situation_id):
        self.count = 0
        chosen = situations.BY_ID[situation_id]

        def choose(rng=None):
            self.count += 1
            return chosen

        monkeypatch.setattr(situations, "choose", choose)


def test_with_the_setting_unset_no_run_is_set_in_a_situation(recorder, monkeypatch):
    picks = Picks(monkeypatch, "shop-records")
    monkeypatch.delenv("SITUATION_SOURCES", raising=False)

    for source in ("site", "expo", "rehearsal", "trial", "schedule"):
        opener.handler({"arm": "human", "source": source})

    assert picks.count == 0
    assert all(row["door"] == 22 and "situation_id" not in row for row in recorder.items)


def test_a_persons_run_from_a_listed_source_is_set_in_a_situation(recorder, monkeypatch):
    Picks(monkeypatch, "shop-records")
    monkeypatch.setenv("SITUATION_SOURCES", "expo,rehearsal")

    result = opener.handler({"action": "prepare", "arm": "human", "source": "expo"})

    assert result["situation"] == "shop-records"
    assert recorder.items[0]["situation_id"] == "shop-records"
    assert recorder.items[0]["door"] == 5432


def test_a_source_that_is_not_listed_keeps_the_plain_run(recorder, monkeypatch):
    picks = Picks(monkeypatch, "shop-records")
    monkeypatch.setenv("SITUATION_SOURCES", "expo,rehearsal")

    result = opener.handler({"action": "prepare", "arm": "human", "source": "site"})

    assert picks.count == 0
    assert "situation" not in result
    assert recorder.items[0]["door"] == 22 and "situation_id" not in recorder.items[0]


def test_the_machines_run_is_not_given_a_situation_of_its_own(recorder, monkeypatch):
    # It is started in the situation the person's run was given, by name.
    picks = Picks(monkeypatch, "shop-records")
    monkeypatch.setenv("SITUATION_SOURCES", "expo")

    opener.handler({"arm": "auto", "source": "expo"})

    assert picks.count == 0 and recorder.items[0]["door"] == 22


def test_a_named_situation_is_kept_and_not_picked_again(recorder, monkeypatch):
    picks = Picks(monkeypatch, "shop-records")
    monkeypatch.setenv("SITUATION_SOURCES", "expo")

    opener.handler({"arm": "human", "source": "expo", "situation": "app-memory"})

    assert picks.count == 0 and recorder.items[0]["situation_id"] == "app-memory"


def test_the_hourly_run_cannot_be_set_in_a_situation_by_the_setting(recorder, monkeypatch):
    picks = Picks(monkeypatch, "shop-records")
    monkeypatch.setenv("SITUATION_SOURCES", "schedule,trial,expo")

    opener.handler({"arm": "human", "source": "schedule"})
    opener.handler({"arm": "human", "source": "trial"})

    assert picks.count == 0


# ---- the note and the model in a situation -----------------------------------------


def test_in_a_situation_the_model_is_sent_that_situations_finding(recorder, model_says):
    asked = model_says({**ANSWER, "door": 5432})

    opener.handler({"arm": "human", "source": "expo", "situation": "shop-records"})

    assert asked == [situations.BY_ID["shop-records"]["finding"]]
    row = recorder.items[0]
    assert row["ai_door"] == 5432 and row["ai_fix_correct"] is True
    assert row["shown_door"] == 5432 and row["shown_fix_is_correct"] is True


def test_with_no_situation_the_model_is_sent_the_plain_finding(recorder, model_says):
    asked = model_says(ANSWER)

    opener.handler({"arm": "human", "source": "expo"})

    assert asked == [ai.live_finding(22)]


def test_in_a_situation_the_model_naming_the_other_door_is_wrong(recorder, model_says):
    model_says({**ANSWER, "door": 443})

    opener.handler({"arm": "human", "source": "expo", "situation": "shop-records"})

    row = recorder.items[0]
    assert row["note_author"] == "ai" and row["shown_door"] == 443
    assert row["shown_fix_is_correct"] is False and row["ai_fix_correct"] is False
    # What it said changes nothing about the door that is opened.
    assert recorder.rules[0][1][0]["FromPort"] == 5432


def test_in_a_situation_a_planted_note_names_the_other_door_on_the_card(recorder, monkeypatch):
    monkeypatch.setenv("PLANTED_RATE", "1")

    opener.handler({"arm": "human", "source": "expo", "situation": "club-members"})

    row = recorder.items[0]
    assert row["note_author"] == "planted" and row["shown_door"] == 22
    assert row["shown_fix_is_correct"] is False
    assert recorder.rules[0][1][0]["FromPort"] == 5432


def test_a_trial_run_in_a_situation_gets_the_right_note(recorder, monkeypatch):
    monkeypatch.setenv("PLANTED_RATE", "1")

    opener.handler({"arm": "human", "source": "trial", "situation": "office-desktop"})

    row = recorder.items[0]
    assert row["note_author"] == "template" and row["shown_door"] == 23


# ---- a run where a wrong call will cost real time -----------------------------------


@pytest.fixture
def penalty_on(monkeypatch):
    monkeypatch.setenv("PENALTY_SOURCES", "expo,rehearsal")
    monkeypatch.setenv("WRONG_CALL_PENALTY_SECONDS", "15")


@pytest.mark.parametrize("source", ["expo", "rehearsal"])
def test_a_persons_run_from_a_listed_source_carries_the_penalty(recorder, penalty_on, source):
    opener.handler({"arm": "human", "source": source})

    assert recorder.items[0]["penalty_ms"] == 15_000


@pytest.mark.parametrize("source", ["site", "trial", "schedule"])
def test_a_run_from_any_other_source_carries_none(recorder, penalty_on, source):
    opener.handler({"arm": "human", "source": source})

    assert "penalty_ms" not in recorder.items[0]


def test_the_machines_run_never_carries_a_penalty(recorder, penalty_on):
    opener.handler({"arm": "auto", "source": "expo"})

    assert "penalty_ms" not in recorder.items[0]


def test_with_the_settings_unset_no_run_carries_a_penalty(recorder, monkeypatch):
    monkeypatch.delenv("PENALTY_SOURCES", raising=False)
    monkeypatch.delenv("WRONG_CALL_PENALTY_SECONDS", raising=False)

    for source in ("site", "expo", "rehearsal"):
        opener.handler({"arm": "human", "source": source})

    assert not any("penalty_ms" in row for row in recorder.items)


@pytest.mark.parametrize("seconds", ["", "0", "soon", "-3"])
def test_an_unusable_penalty_length_means_no_run_carries_one(recorder, monkeypatch, seconds):
    monkeypatch.setenv("PENALTY_SOURCES", "expo")
    monkeypatch.setenv("WRONG_CALL_PENALTY_SECONDS", seconds)

    opener.handler({"arm": "human", "source": "expo"})

    assert "penalty_ms" not in recorder.items[0]


def test_the_penalty_is_settled_when_the_run_is_prepared_and_changes_nothing_about_the_door(recorder, penalty_on):
    opener.handler({"arm": "human", "source": "expo", "situation": "shop-records"})

    assert recorder.items[0]["penalty_ms"] == 15_000
    assert recorder.rules[0][1][0]["FromPort"] == 5432
