"""The sweeper: closes what is past the limit and leaves the rest alone."""

from __future__ import annotations

from trust_gap import sweeper

from conftest import RUN_A, RUN_B, planted

LIMIT_MS = 180_000


def test_expiry_is_strictly_after_the_limit():
    assert not sweeper.is_expired(0, LIMIT_MS, LIMIT_MS)
    assert sweeper.is_expired(0, LIMIT_MS + 1, LIMIT_MS)


def test_an_unknown_start_time_counts_as_expired():
    assert sweeper.is_expired(None, 0, LIMIT_MS)


def test_nothing_open_means_nothing_done(world):
    assert sweeper.handler() == {"status": "swept", "closed": [], "released": []}
    assert world.removed_from == []


def test_a_run_inside_the_limit_is_left_alone(world):
    world.add_run(RUN_A, "human", status="awaiting_approval", opened_at_ms=world.now_ms - 60_000)
    world.rows["LOCK#human"] = {"run_id": RUN_A, "taken_at_ms": world.now_ms - 61_000}
    world.group_rules["sg-human"] = [planted()]

    sweeper.handler()

    assert len(world.group_rules["sg-human"]) == 1
    assert world.run(RUN_A)["status"] == "awaiting_approval"
    assert world.released == []


def test_a_run_past_the_limit_is_closed_and_marked_timed_out(world):
    world.add_run(RUN_A, "human", status="awaiting_approval", opened_at_ms=world.now_ms - 200_000)
    world.rows["LOCK#human"] = {"run_id": RUN_A, "taken_at_ms": world.now_ms - 201_000}
    world.group_rules["sg-human"] = [planted()]

    result = sweeper.handler()

    assert result["closed"] == ["human"]
    assert world.group_rules["sg-human"] == []
    row = world.run(RUN_A)
    assert row["status"] == "timed_out"
    assert row["closed_by"] == "sweeper"
    assert "fixed_at" not in row
    assert ("human", RUN_A) in world.released


def test_a_planted_rule_with_no_run_is_closed_at_once(world):
    world.group_rules["sg-auto"] = [planted(run_id=None)]

    assert sweeper.handler()["closed"] == ["auto"]
    assert world.group_rules["sg-auto"] == []


def test_other_rules_on_a_group_are_never_removed(world):
    other = planted(FromPort=443, ToPort=443)
    world.group_rules["sg-auto"] = [other]

    sweeper.handler()

    assert world.group_rules["sg-auto"] == [other]
    assert world.removed_from == []


def test_a_stale_lock_is_freed_even_with_no_rule(world):
    world.add_run(RUN_A, "auto", status="opening")
    world.rows["LOCK#auto"] = {"run_id": RUN_A, "taken_at_ms": world.now_ms - 200_000}

    result = sweeper.handler()

    assert result["released"] == ["auto"]
    # Its door never opened, so it is an error and not a door that stood
    # open until the limit.
    row = world.run(RUN_A)
    assert row["status"] == "error" and row["error_step"] == "never_opened"


def test_a_finished_run_is_not_rewritten(world):
    world.add_run(RUN_A, "auto", status="fixed", fixed_at_ms=1)
    world.rows["LOCK#auto"] = {"run_id": RUN_A, "taken_at_ms": world.now_ms - 200_000}

    sweeper.handler()

    assert world.run(RUN_A)["status"] == "fixed"
    assert "closed_at" not in world.run(RUN_A)


def test_each_arm_is_judged_separately(world):
    world.add_run(RUN_A, "human", status="awaiting_approval", opened_at_ms=world.now_ms - 200_000)
    world.add_run(RUN_B, "auto", status="open", opened_at_ms=world.now_ms - 5_000)
    world.group_rules["sg-human"] = [planted(RUN_A)]
    world.group_rules["sg-auto"] = [planted(RUN_B)]

    assert sweeper.handler()["closed"] == ["human"]
    assert len(world.group_rules["sg-auto"]) == 1


# ---- the moment between taking the lock and opening the rule ---------------------


def test_a_rule_whose_run_holds_a_dead_lock_is_closed_in_the_same_sweep(world):
    # The lock was taken 181 seconds ago and the rule opened 179 seconds
    # ago, because the model was asked in between. The run is over. Its rule
    # must not be left for the next sweep.
    world.add_run(RUN_A, "human", status="awaiting_approval", opened_at_ms=world.now_ms - 179_000)
    world.rows["LOCK#human"] = {"run_id": RUN_A, "taken_at_ms": world.now_ms - 181_000}
    world.group_rules["sg-human"] = [planted()]

    result = sweeper.handler()

    assert result["closed"] == ["human"]
    assert world.group_rules["sg-human"] == []
    assert world.run(RUN_A)["status"] == "timed_out"
    assert ("human", RUN_A) in world.released


def test_a_young_rule_under_someone_elses_dead_lock_is_left_alone(world):
    # A dead lock only condemns the rule of the run that holds it.
    world.add_run(RUN_A, "human", status="opening")
    world.add_run(RUN_B, "human", status="awaiting_approval", opened_at_ms=world.now_ms - 10_000)
    world.rows["LOCK#human"] = {"run_id": RUN_A, "taken_at_ms": world.now_ms - 181_000}
    world.group_rules["sg-human"] = [planted(run_id=RUN_B)]

    sweeper.handler()

    assert len(world.group_rules["sg-human"]) == 1
    assert world.run(RUN_B)["status"] == "awaiting_approval"


# ---- a run that was prepared and never opened ------------------------------------


def test_a_run_prepared_and_never_opened_gives_the_arm_back_after_half_a_minute(world):
    world.add_run(RUN_A, "human", status="opening")
    world.rows["LOCK#human"] = {"run_id": RUN_A, "taken_at_ms": world.now_ms - 31_000}

    result = sweeper.handler()

    assert result["released"] == ["human"]
    row = world.run(RUN_A)
    assert row["status"] == "error" and row["error_step"] == "never_opened"
    assert row["closed_by"] == "sweeper"


def test_a_run_that_was_only_just_prepared_is_left_alone(world):
    world.add_run(RUN_A, "human", status="opening")
    world.rows["LOCK#human"] = {"run_id": RUN_A, "taken_at_ms": world.now_ms - 29_000}

    assert sweeper.handler()["released"] == []
    assert world.run(RUN_A)["status"] == "opening"


def test_a_run_whose_door_has_started_to_open_is_not_treated_as_never_opened(world):
    world.add_run(RUN_A, "human", status="opening", open_started_at="t1")
    world.rows["LOCK#human"] = {"run_id": RUN_A, "taken_at_ms": world.now_ms - 31_000}

    assert sweeper.handler()["released"] == []
    assert world.run(RUN_A)["status"] == "opening"


def test_a_run_with_its_rule_on_the_group_is_not_treated_as_never_opened(world):
    # The door did open, even though the row never caught up. The ordinary
    # time limit decides, not the half minute.
    world.add_run(RUN_A, "human", status="opening", open_requested_at_ms=world.now_ms - 31_000)
    world.rows["LOCK#human"] = {"run_id": RUN_A, "taken_at_ms": world.now_ms - 31_000}
    world.group_rules["sg-human"] = [planted()]

    assert sweeper.handler() == {"status": "swept", "closed": [], "released": []}
    assert len(world.group_rules["sg-human"]) == 1


def test_an_open_run_is_never_swept_by_the_half_minute_rule(world):
    world.add_run(RUN_A, "human", status="awaiting_approval", opened_at_ms=world.now_ms - 60_000)
    world.rows["LOCK#human"] = {"run_id": RUN_A, "taken_at_ms": world.now_ms - 61_000}
    world.group_rules["sg-human"] = [planted()]

    assert sweeper.handler()["released"] == []


def test_the_sweeper_does_not_write_over_a_run_a_person_just_finished(world, monkeypatch):
    # The person's answer lands between the sweeper reading the row and
    # writing to it.
    world.add_run(RUN_A, "human", status="awaiting_approval", opened_at_ms=world.now_ms - 200_000)
    world.rows["LOCK#human"] = {"run_id": RUN_A, "taken_at_ms": world.now_ms - 201_000}
    world.group_rules["sg-human"] = [planted()]

    from trust_gap import store

    real_stamp = store.stamp

    def answered_first(run_id, once, values, unless_status=()):
        world.run(run_id)["status"] = "fixed"
        return real_stamp(run_id, once, values, unless_status=unless_status)

    monkeypatch.setattr(store, "stamp", answered_first)

    sweeper.handler()

    row = world.run(RUN_A)
    assert row["status"] == "fixed" and "closed_by" not in row


# ---- whichever of the fixed doors is open ------------------------------------------


def test_a_rule_on_any_fixed_door_is_closed_once_it_is_past_the_limit(world):
    world.add_run(RUN_A, "human", status="awaiting_approval", opened_at_ms=world.now_ms - 181_000, door=5432)
    world.group_rules["sg-human"] = [planted(FromPort=5432, ToPort=5432)]

    result = sweeper.handler()

    assert result["closed"] == ["human"]
    assert world.group_rules["sg-human"] == []
    assert world.removed_ports == [[5432]]
    assert world.run(RUN_A)["status"] == "timed_out"
