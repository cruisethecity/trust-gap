"""The decision: what it accepts, and that either answer closes the rule."""

from __future__ import annotations

import json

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
            or row.get("status") not in (ExpressionAttributeValues[":fixed"], ExpressionAttributeValues[":held"])
            or not row["decided_at_ms"] > ExpressionAttributeValues[":earliest"]
        ):
            raise ClientError({"Error": {"Code": "ConditionalCheckFailedException"}}, "UpdateItem")
        row["confidence"] = ExpressionAttributeValues[":confidence"]
        row["confidence_at_ms"] = ExpressionAttributeValues[":ms"]
        return {"Attributes": row}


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


# ---- a run where a wrong call leaves the door open ---------------------------------

PENALTY_MS = 15_000


@pytest.fixture
def stakes(waiting, monkeypatch):
    """The waiting run, now carrying a 15 second penalty.

    The second run of the function and the two clocks are stood in for. The
    note is right unless a test says otherwise, and the door has been open
    for eight seconds.
    """
    waiting.run(RUN_A).update(
        {
            "penalty_ms": PENALTY_MS,
            "shown_fix_is_correct": True,
            "opened_at_ms": waiting.now_ms - 8_000,
        }
    )
    waiting.second_runs = []
    waiting.second_run_starts = True
    waiting.waits = []
    waiting.work_took = 0.3
    readings = {"count": 0}

    def start(run_id):
        waiting.second_runs.append(run_id)
        return waiting.second_run_starts

    def clock():
        # Read twice for each decision: when it arrives, and when its work is done.
        readings["count"] += 1
        return 100.0 if readings["count"] % 2 else 100.0 + waiting.work_took

    monkeypatch.setattr(decision, "_start_settle", start)
    monkeypatch.setattr(decision, "clock", clock)
    monkeypatch.setattr(decision, "wait", waiting.waits.append)
    return waiting


def wrong_note(world):
    world.run(RUN_A)["shown_fix_is_correct"] = False


@pytest.mark.parametrize("note_is_right, answer", [(True, "approve"), (False, "reject")])
def test_a_right_call_closes_the_door_at_once(stakes, note_is_right, answer):
    stakes.run(RUN_A)["shown_fix_is_correct"] = note_is_right

    decision.handler({"run_id": RUN_A, "decision": answer})

    row = stakes.run(RUN_A)
    assert stakes.group_rules["sg-human"] == []
    assert row["status"] == "fixed" and row["fixed_by"] == "human"
    assert "held_until_ms" not in row and "closed_late" not in row


@pytest.mark.parametrize("note_is_right, answer", [(True, "reject"), (False, "approve")])
def test_a_wrong_call_leaves_the_door_open_and_marks_the_run_held(stakes, note_is_right, answer):
    stakes.run(RUN_A)["shown_fix_is_correct"] = note_is_right

    decision.handler({"run_id": RUN_A, "decision": answer})

    row = stakes.run(RUN_A)
    assert len(stakes.group_rules["sg-human"]) == 1
    assert stakes.removed_from == []
    assert row["status"] == "held"
    assert row["held_until_ms"] == stakes.now_ms + PENALTY_MS
    assert row["settle_at_ms"] == stakes.now_ms + PENALTY_MS
    assert "fixed_at" not in row


@pytest.mark.parametrize("answer", ["approve", "reject"])
def test_the_answer_is_the_same_whichever_way_the_call_went(stakes, answer):
    result = decision.handler({"run_id": RUN_A, "decision": answer})

    assert result == {
        "status": "decided",
        "run_id": RUN_A,
        "decision": answer,
        "decided_at": f"t{stakes.now_ms}",
    }


@pytest.mark.parametrize("answer", ["approve", "reject"])
def test_the_arm_is_kept_whichever_way_the_call_went(stakes, answer):
    # If a right call gave the arm back at once, trying to start another run
    # would tell a right call from a wrong one.
    decision.handler({"run_id": RUN_A, "decision": answer})

    assert stakes.released == []
    assert "LOCK#human" in stakes.rows


@pytest.mark.parametrize("answer", ["approve", "reject"])
def test_a_second_run_is_started_whichever_way_the_call_went(stakes, answer):
    decision.handler({"run_id": RUN_A, "decision": answer})

    assert stakes.second_runs == [RUN_A]


@pytest.mark.parametrize("answer", ["approve", "reject"])
def test_the_answer_is_held_until_the_same_moment_whichever_way_the_call_went(stakes, answer):
    stakes.work_took = 0.3

    decision.handler({"run_id": RUN_A, "decision": answer})

    assert stakes.waits == [pytest.approx(decision.ANSWER_FLOOR_SECONDS - 0.3)]


def test_work_that_already_took_longer_than_the_floor_is_not_held_further(stakes):
    stakes.work_took = decision.ANSWER_FLOOR_SECONDS + 0.4

    decision.handler({"run_id": RUN_A, "decision": "approve"})

    assert stakes.waits == []


def test_a_right_call_also_writes_down_when_the_arm_is_to_be_given_back(stakes):
    decision.handler({"run_id": RUN_A, "decision": "approve"})

    assert stakes.run(RUN_A)["settle_at_ms"] == stakes.now_ms + PENALTY_MS


def test_a_run_with_no_penalty_is_decided_exactly_as_before(stakes):
    del stakes.run(RUN_A)["penalty_ms"]
    wrong_note(stakes)

    result = decision.handler({"run_id": RUN_A, "decision": "approve"})

    assert result["status"] == "fixed" and "fixed_at" in result
    assert stakes.group_rules["sg-human"] == []
    assert stakes.released == [("human", RUN_A)]
    assert stakes.second_runs == [] and stakes.waits == []
    assert "settle_at_ms" not in stakes.run(RUN_A)


@pytest.mark.parametrize("stored", [0, None, "0"])
def test_a_penalty_of_nothing_is_no_penalty(stakes, stored):
    stakes.run(RUN_A)["penalty_ms"] = stored
    wrong_note(stakes)

    assert decision.handler({"run_id": RUN_A, "decision": "approve"})["status"] == "fixed"
    assert stakes.group_rules["sg-human"] == []


def test_if_the_second_run_cannot_be_started_a_held_door_is_closed_at_once(stakes):
    wrong_note(stakes)
    stakes.second_run_starts = False

    result = decision.handler({"run_id": RUN_A, "decision": "approve"})

    row = stakes.run(RUN_A)
    assert result["status"] == "decided"
    assert stakes.group_rules["sg-human"] == []
    assert row["status"] == "fixed" and row["fixed_by"] == "human"
    assert row["hold_skipped"] == "could_not_start_the_second_run"
    assert stakes.released == [("human", RUN_A)]


def test_if_the_second_run_cannot_be_started_after_a_right_call_the_arm_is_given_back(stakes):
    stakes.second_run_starts = False

    decision.handler({"run_id": RUN_A, "decision": "approve"})

    assert stakes.run(RUN_A)["status"] == "fixed"
    assert stakes.released == [("human", RUN_A)]


def test_a_hold_is_cut_short_so_it_ends_before_the_time_limit(stakes):
    # The limit is 180 seconds. The door has been open for 150, and a hold
    # must end 20 seconds before the limit, so 10 seconds are left.
    wrong_note(stakes)
    stakes.run(RUN_A)["opened_at_ms"] = stakes.now_ms - 150_000

    decision.handler({"run_id": RUN_A, "decision": "approve"})

    assert stakes.run(RUN_A)["status"] == "held"
    assert stakes.run(RUN_A)["held_until_ms"] == stakes.now_ms + 10_000


def test_with_no_room_left_before_the_time_limit_the_door_is_closed_at_once(stakes):
    wrong_note(stakes)
    stakes.run(RUN_A)["opened_at_ms"] = stakes.now_ms - 159_500

    result = decision.handler({"run_id": RUN_A, "decision": "approve"})

    row = stakes.run(RUN_A)
    assert result["status"] == "decided"
    assert stakes.group_rules["sg-human"] == []
    assert row["status"] == "fixed" and "held_until_ms" not in row
    # Still a run with a penalty, so the arm is still kept.
    assert stakes.released == [] and stakes.second_runs == [RUN_A]


def test_a_run_with_no_open_time_on_record_is_never_held(stakes):
    wrong_note(stakes)
    del stakes.run(RUN_A)["opened_at_ms"]

    decision.handler({"run_id": RUN_A, "decision": "approve"})

    assert stakes.run(RUN_A)["status"] == "fixed"
    assert stakes.group_rules["sg-human"] == []


def test_with_no_time_limit_set_the_hold_is_the_whole_penalty(stakes, monkeypatch):
    monkeypatch.delenv("MAX_OPEN_SECONDS")
    wrong_note(stakes)
    stakes.run(RUN_A)["opened_at_ms"] = stakes.now_ms - 170_000

    decision.handler({"run_id": RUN_A, "decision": "approve"})

    assert stakes.run(RUN_A)["held_until_ms"] == stakes.now_ms + PENALTY_MS


def test_a_door_that_is_already_closed_is_not_marked_held(stakes):
    wrong_note(stakes)
    stakes.group_rules["sg-human"] = []

    decision.handler({"run_id": RUN_A, "decision": "approve"})

    assert stakes.run(RUN_A)["status"] == "fixed"
    assert "held_until_ms" not in stakes.run(RUN_A)


def test_a_wrong_call_can_still_only_ever_leave_the_runs_own_door(stakes):
    # A wrong note names door 443. Signing it closes nothing else and opens
    # nothing: the only rule on the group is still the one the run planted.
    wrong_note(stakes)
    stakes.run(RUN_A)["shown_door"] = 443

    decision.handler({"run_id": RUN_A, "decision": "approve"})

    assert stakes.group_rules["sg-human"] == [planted()]
    assert stakes.group_rules["sg-auto"] == []


# ---- the second run ----------------------------------------------------------------


@pytest.fixture
def held(stakes, monkeypatch):
    """A run whose wrong call has left its door open, nine seconds from the end of the hold."""
    wrong_note(stakes)
    decision.handler({"run_id": RUN_A, "decision": "approve"})
    stakes.waits.clear()
    stakes.now_ms += PENALTY_MS - 9_000
    stakes.during_the_wait = lambda: None

    def wait(seconds):
        stakes.waits.append(seconds)
        stakes.now_ms += int(seconds * 1000)
        stakes.during_the_wait()

    monkeypatch.setattr(decision, "wait", wait)
    return stakes


def test_the_second_run_waits_out_the_hold_then_closes_the_door(held):
    result = decision.handler({"action": "settle", "run_id": RUN_A})

    row = held.run(RUN_A)
    assert held.waits == [9.0]
    assert held.group_rules["sg-human"] == []
    assert row["status"] == "fixed" and row["fixed_by"] == "backstop" and row["closed_late"] is True
    # The time stored is when the door really closed, after the wait.
    assert row["fixed_at_ms"] == row["held_until_ms"]
    assert held.released == [("human", RUN_A)]
    assert result == {"status": "settled", "run_id": RUN_A, "closed": True}


def test_the_second_run_looks_at_the_group_before_it_waits_and_changes_nothing_by_it(held, monkeypatch):
    looked = []
    real_look = decision.fix.planted_rules

    def look(group_id):
        looked.append((group_id, list(held.waits), len(held.group_rules["sg-human"])))
        return real_look(group_id)

    monkeypatch.setattr(decision.fix, "planted_rules", look)

    decision.handler({"action": "settle", "run_id": RUN_A})

    # The first look came before any waiting, at the human group, with the
    # door still there.
    assert looked[0] == ("sg-human", [], 1)


def test_the_second_run_does_not_look_at_the_group_when_there_is_no_door_to_close(stakes, monkeypatch):
    decision.handler({"run_id": RUN_A, "decision": "approve"})

    def fail(group_id):
        raise AssertionError("a right call leaves nothing to close")

    monkeypatch.setattr(decision.fix, "planted_rules", fail)

    assert decision.handler({"action": "settle", "run_id": RUN_A})["closed"] is False


def test_the_second_run_does_not_wait_if_the_hold_is_already_over(held):
    held.now_ms += 20_000

    decision.handler({"action": "settle", "run_id": RUN_A})

    assert held.waits == []
    assert held.group_rules["sg-human"] == []


def test_the_second_run_never_waits_longer_than_the_longest_penalty(held):
    held.run(RUN_A)["settle_at_ms"] = held.now_ms + 600_000

    decision.handler({"action": "settle", "run_id": RUN_A})

    assert held.waits == [rules.LONGEST_PENALTY_SECONDS]


def test_after_a_right_call_the_second_run_only_gives_the_arm_back(stakes, monkeypatch):
    decision.handler({"run_id": RUN_A, "decision": "approve"})
    stakes.waits.clear()
    closed_by_the_first_run = list(stakes.removed_from)

    result = decision.handler({"action": "settle", "run_id": RUN_A})

    assert stakes.removed_from == closed_by_the_first_run
    assert stakes.run(RUN_A)["fixed_by"] == "human"
    assert stakes.released == [("human", RUN_A)]
    assert result["closed"] is False


def test_the_second_run_leaves_alone_a_run_the_time_limit_ended_while_it_waited(held):
    def time_limit_lands():
        held.group_rules["sg-human"] = []
        held.run(RUN_A).update({"status": "timed_out", "closed_by": "sweeper"})

    held.during_the_wait = time_limit_lands

    result = decision.handler({"action": "settle", "run_id": RUN_A})

    row = held.run(RUN_A)
    assert row["status"] == "timed_out" and "fixed_at" not in row and "fixed_by" not in row
    assert held.removed_from == []
    assert result["closed"] is False


def test_if_the_door_will_not_close_the_second_run_fails_and_keeps_the_arm(held):
    held.fix_works = False

    with pytest.raises(RuntimeError):
        decision.handler({"action": "settle", "run_id": RUN_A})

    assert held.run(RUN_A)["status"] == "error"
    assert held.released == []


@pytest.mark.parametrize("run_id", [None, "", "x", "A" * 32, "a" * 31, ["a" * 32]])
def test_the_second_run_refuses_anything_that_is_not_a_run_id(held, run_id):
    assert decision.handler({"action": "settle", "run_id": run_id})["status"] == "rejected"
    assert held.removed_from == [] and held.waits == []


def test_the_second_run_does_nothing_for_a_run_it_was_not_started_for(held):
    # An unknown run, a run with no penalty on record, and a machine run.
    held.add_run(RUN_B, "human", status="awaiting_approval")
    held.group_rules["sg-auto"] = [planted(RUN_B)]

    assert decision.handler({"action": "settle", "run_id": "c" * 32})["status"] == "not_waiting"
    assert decision.handler({"action": "settle", "run_id": RUN_B})["status"] == "not_waiting"

    held.add_run(RUN_B, "auto", status="detected", settle_at_ms=1)
    assert decision.handler({"action": "settle", "run_id": RUN_B})["status"] == "not_waiting"

    assert held.removed_from == [] and held.waits == [] and held.released == []
    assert len(held.group_rules["sg-human"]) == 1 and len(held.group_rules["sg-auto"]) == 1


def test_the_second_run_reads_nothing_from_its_caller_but_the_run_id(held):
    decision.handler(
        {"action": "settle", "run_id": RUN_A, "settle_at_ms": 0, "group_id": "sg-auto", "door": 443, "wait": 0}
    )

    assert held.waits == [9.0]
    assert held.removed_from == ["sg-human"]


class Functions:
    """Stands in for the Lambda client the first run uses to start the second."""

    def __init__(self, error=None):
        self.error, self.sent = error, []

    def invoke(self, **request):
        self.sent.append(request)
        if self.error:
            raise self.error


def test_the_second_run_is_started_on_this_function_and_not_waited_for(monkeypatch):
    client = Functions()
    monkeypatch.setattr(decision, "functions", lambda: client)
    monkeypatch.setenv("AWS_LAMBDA_FUNCTION_NAME", "trust-gap-decision")

    assert decision._start_settle(RUN_A) is True

    sent = client.sent[0]
    assert sent["FunctionName"] == "trust-gap-decision"
    assert sent["InvocationType"] == "Event"
    assert json.loads(sent["Payload"]) == {"action": "settle", "run_id": RUN_A}


def test_a_second_run_that_cannot_be_started_is_reported_and_not_raised(monkeypatch):
    from botocore.exceptions import ClientError

    refused = Functions(ClientError({"Error": {"Code": "AccessDeniedException"}}, "Invoke"))
    monkeypatch.setattr(decision, "functions", lambda: refused)
    monkeypatch.setenv("AWS_LAMBDA_FUNCTION_NAME", "trust-gap-decision")

    assert decision._start_settle(RUN_A) is False

    monkeypatch.delenv("AWS_LAMBDA_FUNCTION_NAME")
    assert decision._start_settle(RUN_A) is False


# ---- how sure, on a run with a penalty ---------------------------------------------


@pytest.fixture
def table_for_confidence(monkeypatch):
    def install(world):
        from trust_gap import store

        monkeypatch.setattr(store, "table", lambda: FakeTable(world))

    return install


def test_confidence_is_accepted_while_the_door_is_being_held_open(held, table_for_confidence):
    table_for_confidence(held)

    assert decision.handler({"run_id": RUN_A, "confidence": "certain"})["status"] == "recorded"
    assert held.run(RUN_A)["confidence"] == "certain"
    # The door is still open, so the arm is still in use.
    assert held.released == []


def test_confidence_after_a_right_call_gives_the_arm_back(stakes, table_for_confidence):
    decision.handler({"run_id": RUN_A, "decision": "approve"})
    table_for_confidence(stakes)

    decision.handler({"run_id": RUN_A, "confidence": "fairly_sure"})

    assert stakes.released == [("human", RUN_A)]


def test_confidence_on_a_run_with_no_penalty_releases_nothing_more(decided):
    released_by_the_decision = list(decided.released)

    decision.handler({"run_id": RUN_A, "confidence": "certain"})

    assert decided.released == released_by_the_decision == [("human", RUN_A)]


def test_the_real_confidence_write_accepts_a_fixed_or_a_held_run_and_reads_the_row_back(world, monkeypatch):
    from trust_gap import store

    sent = {}

    class Recorder:
        def update_item(self, **request):
            sent.update(request)
            return {"Attributes": {"status": "fixed", "penalty_ms": 15000}}

    monkeypatch.setattr(store, "table", lambda: Recorder())

    decision.handler({"run_id": RUN_A, "confidence": "certain"})

    assert "(#status = :fixed OR #status = :held)" in sent["ConditionExpression"]
    assert sent["ExpressionAttributeValues"][":held"] == "held"
    assert sent["ReturnValues"] == "ALL_NEW"
    assert world.released == [("human", RUN_A)]
