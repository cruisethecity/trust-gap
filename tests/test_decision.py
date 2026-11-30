"""The decision: what it accepts, and that either answer closes the rule."""

from __future__ import annotations

import pytest

from trust_gap import decision, rules

from conftest import RUN_A, RUN_B, planted


@pytest.fixture
def waiting(world, monkeypatch):
    """A human run waiting for an answer, with its rule open."""
    world.add_run(RUN_A, "human", status="awaiting_approval")
    world.rows["LOCK#human"] = {"run_id": RUN_A}
    world.group_rules["sg-human"] = [planted()]

    def record(run_id, answer, at, at_ms):
        row = world.rows.get(f"RUN#{run_id}")
        if (
            row is None
            or row["arm"] != "human"
            or row["status"] != "awaiting_approval"
            or "decided_at" in row
        ):
            return None
        row.update({"decision": answer, "decided_at": at, "decided_at_ms": at_ms})
        return row

    monkeypatch.setattr(decision, "_record_decision", record)
    return world


@pytest.mark.parametrize(
    "bad_event",
    [
        {},
        {"run_id": RUN_A},
        {"run_id": RUN_A, "decision": "maybe"},
        {"run_id": RUN_A, "decision": "APPROVE"},
        {"run_id": RUN_A, "decision": ["approve"]},
        {"run_id": "../etc", "decision": "approve"},
        {"run_id": None, "decision": "approve"},
    ],
)
def test_anything_but_a_run_id_and_one_of_two_words_is_refused(waiting, bad_event):
    assert decision.handler(bad_event)["status"] == "rejected"
    assert waiting.removed_from == []
    assert len(waiting.group_rules["sg-human"]) == 1


@pytest.mark.parametrize("answer", ["approve", "reject"])
def test_either_answer_is_recorded_and_the_rule_is_closed(waiting, answer):
    result = decision.handler({"run_id": RUN_A, "decision": answer})

    assert result["status"] == "fixed"
    assert waiting.group_rules["sg-human"] == []
    row = waiting.run(RUN_A)
    assert row["decision"] == answer
    assert row["status"] == "fixed"
    assert row["fixed_by"] == "human"
    assert waiting.released == [("human", RUN_A)]


def test_a_run_can_be_decided_once(waiting):
    decision.handler({"run_id": RUN_A, "decision": "approve"})
    second = decision.handler({"run_id": RUN_A, "decision": "reject"})

    assert second["status"] == "not_waiting"
    assert waiting.run(RUN_A)["decision"] == "approve"


def test_an_unknown_run_is_not_waiting(waiting):
    assert decision.handler({"run_id": RUN_B, "decision": "approve"})["status"] == "not_waiting"
    assert len(waiting.group_rules["sg-human"]) == 1


def test_an_auto_run_cannot_be_decided(waiting):
    waiting.add_run(RUN_B, "auto", status="detected")
    waiting.group_rules["sg-auto"] = [planted(RUN_B)]

    result = decision.handler({"run_id": RUN_B, "decision": "approve"})

    assert result["status"] == "not_waiting"
    assert len(waiting.group_rules["sg-auto"]) == 1


def test_only_the_human_group_is_ever_touched(waiting):
    waiting.group_rules["sg-auto"] = [planted(RUN_B)]

    decision.handler({"run_id": RUN_A, "decision": "approve"})

    assert waiting.removed_from == ["sg-human"]


class FakeTable:
    """Enough of a table to check the one conditional write confidence makes."""

    def __init__(self, world):
        self.world = world

    def update_item(self, Key, ExpressionAttributeValues, **_):
        from botocore.exceptions import ClientError

        row = self.world.rows.get(Key["pk"])
        if (
            row is None
            or row["arm"] != "human"
            or "decided_at" not in row
            or "confidence" in row
            or row.get("status") != ExpressionAttributeValues[":fixed"]
            or not row["decided_at_ms"] > ExpressionAttributeValues[":earliest"]
        ):
            raise ClientError({"Error": {"Code": "ConditionalCheckFailedException"}}, "UpdateItem")
        row["confidence"] = ExpressionAttributeValues[":confidence"]
        row["confidence_at_ms"] = ExpressionAttributeValues[":ms"]


@pytest.fixture
def decided(waiting, monkeypatch):
    from trust_gap import store

    decision.handler({"run_id": RUN_A, "decision": "approve"})
    monkeypatch.setattr(store, "table", lambda: FakeTable(waiting))
    return waiting


def test_confidence_is_recorded_after_a_decision(decided):
    result = decision.handler({"run_id": RUN_A, "confidence": "fairly_sure"})

    assert result["status"] == "recorded"
    assert decided.run(RUN_A)["confidence"] == "fairly_sure"


def test_confidence_is_recorded_once(decided):
    decision.handler({"run_id": RUN_A, "confidence": "certain"})
    second = decision.handler({"run_id": RUN_A, "confidence": "guessing"})

    assert second["status"] == "not_waiting"
    assert decided.run(RUN_A)["confidence"] == "certain"


def test_confidence_before_a_decision_is_refused(waiting, monkeypatch):
    from trust_gap import store

    monkeypatch.setattr(store, "table", lambda: FakeTable(waiting))

    assert decision.handler({"run_id": RUN_A, "confidence": "certain"})["status"] == "not_waiting"
    assert "confidence" not in waiting.run(RUN_A)


@pytest.mark.parametrize("bad", ["very", None, "", "CERTAIN", 3])
def test_a_confidence_outside_the_list_is_refused(decided, bad):
    assert decision.handler({"run_id": RUN_A, "confidence": bad})["status"] == "rejected"
    assert "confidence" not in decided.run(RUN_A)


def test_recording_confidence_never_touches_the_group(decided):
    before = list(decided.removed_from)

    decision.handler({"run_id": RUN_A, "confidence": "certain"})

    assert decided.removed_from == before


# ---- the confidence answer has a time limit ---------------------------------------


def test_confidence_is_still_accepted_just_inside_the_window(decided):
    decided.now_ms += rules.CONFIDENCE_WINDOW_MS - 1

    assert decision.handler({"run_id": RUN_A, "confidence": "certain"})["status"] == "recorded"


def test_confidence_is_refused_once_the_window_has_passed(decided):
    decided.now_ms += rules.CONFIDENCE_WINDOW_MS

    result = decision.handler({"run_id": RUN_A, "confidence": "certain"})

    assert result["status"] == "not_waiting"
    assert "confidence" not in decided.run(RUN_A)


def test_the_window_closes_before_the_decision_starts_to_count():
    # If this ever fails, the score could move while an answer about
    # confidence is still being accepted, which is the leak this closes.
    assert rules.CONFIDENCE_WINDOW_MS < rules.UNANSWERED_COUNTS_AFTER_MS


def test_confidence_is_refused_on_a_run_the_time_limit_ended(decided):
    decided.run(RUN_A)["status"] = "timed_out"

    assert decision.handler({"run_id": RUN_A, "confidence": "certain"})["status"] == "not_waiting"


def test_a_decision_does_not_write_over_a_run_the_time_limit_already_ended(waiting, monkeypatch):
    # The time limit lands between the decision being recorded and the fix
    # being stamped.
    real_remove = decision.fix.remove_planted_rule

    def remove_then_time_out(group_id, ports=None):
        done = real_remove(group_id, ports)
        waiting.run(RUN_A).update({"status": "timed_out", "closed_by": "sweeper"})
        return done

    monkeypatch.setattr(decision.fix, "remove_planted_rule", remove_then_time_out)

    decision.handler({"run_id": RUN_A, "decision": "approve"})

    row = waiting.run(RUN_A)
    assert row["status"] == "timed_out"
    assert "fixed_at" not in row and "fixed_by" not in row


def test_the_real_write_carries_the_time_limit_and_the_status_check(world, monkeypatch):
    """The stand in table above imitates the condition. This reads the real one."""
    from trust_gap import store

    sent = {}

    class Recorder:
        def update_item(self, **request):
            sent.update(request)

    monkeypatch.setattr(store, "table", lambda: Recorder())

    decision.handler({"run_id": RUN_A, "confidence": "certain"})

    condition = sent["ConditionExpression"]
    assert "attribute_exists(decided_at)" in condition
    assert "attribute_not_exists(confidence)" in condition
    assert "#status = :fixed" in condition
    assert "decided_at_ms > :earliest" in condition
    assert sent["ExpressionAttributeNames"] == {"#status": "status"}
    assert sent["ExpressionAttributeValues"][":fixed"] == "fixed"
    assert sent["ExpressionAttributeValues"][":earliest"] == world.now_ms - rules.CONFIDENCE_WINDOW_MS


# ---- which door is closed ---------------------------------------------------------


def test_the_door_that_is_closed_is_the_one_the_run_opened(waiting):
    waiting.run(RUN_A)["door"] = 5432
    waiting.group_rules["sg-human"] = [planted(FromPort=5432, ToPort=5432)]

    assert decision.handler({"run_id": RUN_A, "decision": "approve"})["status"] == "fixed"

    assert waiting.removed_ports == [[5432]]
    assert waiting.group_rules["sg-human"] == []


def test_a_run_stored_without_a_door_closes_the_default_one(waiting):
    decision.handler({"run_id": RUN_A, "decision": "reject"})

    assert waiting.removed_ports == [[22]]


def test_the_decision_is_written_once_and_the_row_is_read_back_in_the_same_call(world, monkeypatch):
    """The stand in above imitates the write. This reads the real one."""
    from decimal import Decimal

    from trust_gap import store

    sent = {}

    class Recorder:
        def update_item(self, **request):
            sent.update(request)
            return {"Attributes": {"run_id": RUN_A, "arm": "human", "door": Decimal("3389")}}

    monkeypatch.setattr(store, "table", lambda: Recorder())

    row = decision._record_decision(RUN_A, "approve", "t1", 1)

    assert row["door"] == 3389
    assert sent["ReturnValues"] == "ALL_NEW"
    condition = sent["ConditionExpression"]
    assert "arm = :arm" in condition
    assert "#status = :waiting" in condition
    assert "attribute_not_exists(decided_at)" in condition
