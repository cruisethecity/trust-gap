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
    assert world.run(RUN_A)["status"] == "timed_out"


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
