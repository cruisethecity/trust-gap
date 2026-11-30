"""The detector: what it acts on, what it ignores, and what it records."""

from __future__ import annotations

import pytest

from trust_gap import detector, rules

from conftest import RUN_A, planted


def event(group_id="sg-auto"):
    return {
        "detail": {
            "eventTime": "2026-11-28T00:00:00Z",
            "requestParameters": {"groupId": group_id},
        }
    }


@pytest.mark.parametrize(
    "bad_event",
    [{}, {"detail": {}}, {"detail": {"requestParameters": {}}}, event("sg-someone-elses")],
)
def test_an_event_for_any_other_group_is_ignored(world, bad_event):
    assert detector.handler(bad_event)["status"] == "ignored"
    assert world.removed_from == []


def test_a_clean_group_needs_nothing(world):
    assert detector.handler(event())["status"] == "clean"
    assert world.removed_from == []


def test_a_rule_that_is_not_the_planted_one_is_left_alone(world):
    other = planted(FromPort=443, ToPort=443)
    world.group_rules["sg-auto"] = [other]

    assert detector.handler(event())["status"] == "clean"
    assert world.group_rules["sg-auto"] == [other]


def test_auto_arm_removes_the_rule_and_records_both_times(world):
    world.add_run(RUN_A, "auto", status="open")
    world.rows["LOCK#auto"] = {"run_id": RUN_A}
    world.group_rules["sg-auto"] = [planted()]

    result = detector.handler(event())

    assert result["status"] == "fixed"
    assert world.group_rules["sg-auto"] == []
    row = world.run(RUN_A)
    assert row["status"] == "fixed"
    assert row["fixed_by"] == "auto"
    assert row["detected_at_ms"] <= row["fixed_at_ms"]
    assert world.released == [("auto", RUN_A)]


def test_auto_arm_leaves_other_rules_on_the_group(world):
    other = planted(FromPort=443, ToPort=443)
    world.add_run(RUN_A, "auto", status="open")
    world.group_rules["sg-auto"] = [other, planted()]

    detector.handler(event())

    assert world.group_rules["sg-auto"] == [other]


def test_human_arm_waits_and_does_not_touch_the_rule(world):
    world.add_run(RUN_A, "human", status="open")
    world.group_rules["sg-human"] = [planted()]

    result = detector.handler(event("sg-human"))

    assert result["status"] == "awaiting_approval"
    assert world.removed_from == []
    assert len(world.group_rules["sg-human"]) == 1
    row = world.run(RUN_A)
    assert row["status"] == "awaiting_approval"
    assert "fixed_at" not in row
    assert world.released == []


def test_a_repeated_event_does_not_restamp_the_times(world):
    world.add_run(RUN_A, "human", status="open")
    world.group_rules["sg-human"] = [planted()]

    detector.handler(event("sg-human"))
    first = world.run(RUN_A)["detected_at_ms"]
    world.now_ms += 5000
    detector.handler(event("sg-human"))

    assert world.run(RUN_A)["detected_at_ms"] == first


def test_a_planted_rule_with_no_run_is_still_closed_on_the_auto_arm(world):
    world.group_rules["sg-auto"] = [planted(run_id=None)]

    assert detector.handler(event())["status"] == "fixed"
    assert world.group_rules["sg-auto"] == []


def test_a_fix_that_did_not_take_is_an_error_not_a_success(world):
    world.fix_works = False
    world.add_run(RUN_A, "auto", status="open")
    world.rows["LOCK#auto"] = {"run_id": RUN_A}
    world.group_rules["sg-auto"] = [planted()]

    with pytest.raises(RuntimeError):
        detector.handler(event())

    row = world.run(RUN_A)
    assert row["status"] == "error"
    assert "fixed_at" not in row
    assert world.released == []


# ---- whichever of the fixed doors is open ------------------------------------------


def event_for(group_id: str) -> dict:
    return {"detail": {"requestParameters": {"groupId": group_id}, "eventTime": "2026-11-29T00:00:00Z"}}


@pytest.mark.parametrize("port", rules.RISKY_PORTS)
def test_the_machine_closes_whichever_fixed_door_is_open(world, port):
    world.add_run(RUN_A, "auto", status="open", door=port)
    world.group_rules["sg-auto"] = [planted(FromPort=port, ToPort=port)]

    result = detector.handler(event_for("sg-auto"))

    assert result["status"] == "fixed"
    assert world.group_rules["sg-auto"] == []
    # It closes the door it just read from AWS, not a door it assumes.
    assert world.removed_ports == [[port]]
    assert world.run(RUN_A)["status"] == "fixed"


def test_a_door_outside_the_fixed_list_is_not_the_machines_to_close(world):
    world.group_rules["sg-auto"] = [planted(FromPort=443, ToPort=443)]

    assert detector.handler(event_for("sg-auto"))["status"] == "clean"
    assert world.removed_from == []
    assert len(world.group_rules["sg-auto"]) == 1


def test_a_person_is_waited_for_on_any_of_the_fixed_doors(world):
    world.add_run(RUN_A, "human", status="open", door=6379)
    world.group_rules["sg-human"] = [planted(FromPort=6379, ToPort=6379)]

    assert detector.handler(event_for("sg-human"))["status"] == "awaiting_approval"
    assert world.removed_from == []
    assert world.run(RUN_A)["status"] == "awaiting_approval"
