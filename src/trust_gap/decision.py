"""The decision: records a person's answer on the human arm, then closes the rule.

Input
-----
    {"run_id": "<32 hex characters>", "decision": "approve" | "reject"}

Both values are checked against a fixed shape and a fixed list. Nothing else
in the event is read.

What the answer changes, and what it does not
---------------------------------------------
The answer is recorded on the run's row with the time it was given. It never
chooses which rule is removed. The only rule this function can remove is the
one the run planted, from rules.py, and that is the rule it removes whichever
word arrives. A wrong note can never close a wrong door.

What the answer can change is when. Most runs are closed the moment the
answer is in. A run that carries a penalty is different, and is described
below.

A second, later call records how sure the person says they were:

    {"run_id": "<32 hex characters>", "confidence": "guessing" | "fairly_sure" | "certain"}

That is accepted once, only after the decision, and only for a short while
after it. Whether the note was right is held back until this answer is in.
After two minutes without one, the decision starts to count in the public
figures, and from that point the figures could give the answer away. So the
confidence answer is refused a little before then. See the two time limits
in rules.py.

Steps for a run with no penalty
-------------------------------
1. Record the decision. This only succeeds if the run is on the human arm, is
   waiting for an answer and has none yet, so a run can be decided once.
2. Remove the planted rule and see that it is gone.
3. Stamp fixed_at and release the arm's lock.

A run that carries a penalty
----------------------------
The opener marks some runs with penalty_ms: how long a wrong call leaves the
door open. A wrong call is signing a wrong note or sending back a right one.
In real work either mistake leaves the real problem in place until somebody
notices, and this is that, in seconds a visitor can watch.

Right call:  the rule is removed at once, as above.
Wrong call:  the rule is left in place and the run is marked "held". A second
             run of this function, started here and not waited for, sleeps
             until the penalty is over, removes the rule and marks the run
             fixed by "backstop".

The cost is real. The door is open on AWS for those seconds, and the time
stored for the run is the time it really stood open.

Not giving the answer away
--------------------------
Until the person has said how sure they were, nothing may tell them whether
their call was right. On a run with a penalty, three things could:

- What this function answers. So it answers "decided" either way, with no
  word about the door.
- How long it takes to answer. Removing a rule takes longer than leaving it.
  So both paths make the same kind of calls, and the answer is held back
  until a fixed time has passed since the request arrived.
- Whether the arm is free. If a right call freed the arm at once and a wrong
  call kept it, trying to start another run would tell the two apart. So
  the arm is kept either way, until the confidence answer arrives or the
  penalty time has passed, whichever is first.

The API and the summary hold back the rest. See api.public_view and
summary.in_hiding.

If anything about the delayed close fails, the door is still closed. If the
second run cannot be started, this one closes the door itself, at once. If
the second run never arrives, the sweeper closes the door at its time limit.
"""

from __future__ import annotations

import json
import logging
import os
import time
from typing import Any

import boto3
from botocore.exceptions import BotoCoreError, ClientError

from trust_gap import fix, rules, store

LOGGER = logging.getLogger()
LOGGER.setLevel(os.environ.get("LOG_LEVEL", "INFO"))

ARM = "human"

# On a run that carries a penalty, the answer to a decision is not sent until
# this long after the request arrived. Both a right call and a wrong call
# finish their work well inside it, so how long the answer took says nothing
# about which it was.
ANSWER_FLOOR_SECONDS = 1.0

# A door is never held open so long that the sweeper's time limit would get
# there first. The hold ends at least this long before that limit.
SWEEP_MARGIN_MS = 20_000

# A hold shorter than this is not worth leaving a door open for. The door is
# closed at once instead.
SHORTEST_HOLD_MS = 1_000

_LAMBDA = None


def functions():
    global _LAMBDA
    if _LAMBDA is None:
        _LAMBDA = boto3.client("lambda")
    return _LAMBDA


def reset_clients() -> None:
    """Drop cached clients. Used by the tests."""
    global _LAMBDA
    _LAMBDA = None
    fix.reset_clients()
    store.reset_clients()


def log(message: str, **fields: Any) -> None:
    LOGGER.info(json.dumps({"message": message, **fields}))


def clock() -> float:
    """Seconds on a clock that only runs forward. Used to time this function's own work."""
    return time.monotonic()


def wait(seconds: float) -> None:
    """Do nothing for a while. Its own function so the tests can stand in for it."""
    time.sleep(seconds)


def handler(event: dict, context: Any = None) -> dict:
    arrived = clock()

    # The second run of this function, started by the first. See _settle.
    if event.get("action") == "settle":
        return _settle(event.get("run_id"))

    run_id = event.get("run_id")

    if "confidence" in event:
        return _confidence(run_id, event.get("confidence"))

    decision = event.get("decision")

    if not rules.is_run_id(run_id) or decision not in rules.DECISIONS:
        log("rejected input")
        return {"status": "rejected", "reason": "run id or decision not in the fixed form"}

    decided_at, decided_at_ms = store.now()
    row = _record_decision(run_id, decision, decided_at, decided_at_ms)
    if row is None:
        log("not waiting for a decision", run_id=run_id)
        return {"status": "not_waiting", "run_id": run_id}

    penalty_ms = int(row.get("penalty_ms") or 0)
    if penalty_ms > 0:
        return _decide_with_penalty(run_id, decision, row, decided_at, decided_at_ms, penalty_ms, arrived)

    fixed_at = _close(run_id, row, "human")
    store.release_lock(ARM, run_id)

    log("decided and fixed", run_id=run_id, decision=decision, fixed_at=fixed_at)
    return {
        "status": "fixed",
        "run_id": run_id,
        "decision": decision,
        "decided_at": decided_at,
        "fixed_at": fixed_at,
    }


def _close(run_id: str, row: dict, fixed_by: str, **also: Any) -> str:
    """Remove the run's rule, see that it is gone, and stamp the run fixed.

    The group comes from this function's own settings, never from the row or
    the request. The door comes from the run's own row, and the fix refuses
    it unless it is one of the fixed doors. Whatever it closes, it then looks
    at the group again and closes any planted door still there.
    """
    group_id = fix.group_ids()[ARM]

    if not fix.remove_planted_rule(group_id, [rules.door_of(row)]):
        store.stamp(run_id, "error_step", {"error_step": "fix", "status": "error"})
        raise RuntimeError("rule still present after the fix")

    fixed_at, fixed_at_ms = store.now()
    store.stamp(
        run_id,
        "fixed_at",
        {
            "fixed_at": fixed_at,
            "fixed_at_ms": fixed_at_ms,
            "fixed_by": fixed_by,
            "status": "fixed",
            **also,
        },
        # If the time limit ended this run in the same instant, its ending
        # stands and this one is not written over it.
        unless_status=rules.FINISHED,
    )
    return fixed_at


# ---- a run that carries a penalty ---------------------------------------------------


def _decide_with_penalty(
    run_id: str,
    decision: str,
    row: dict,
    decided_at: str,
    decided_at_ms: int,
    penalty_ms: int,
    arrived: float,
) -> dict:
    """Act on a decision where a wrong call leaves the door open.

    A right call closes the door now. A wrong call leaves it open and marks
    the run held. Either way the arm is kept and a second run of this
    function is started to finish up when the penalty time has passed.
    """
    hold_ms = 0 if rules.right_call(row) else _hold_ms(row, decided_at_ms, penalty_ms)

    if hold_ms:
        # Look at the group without changing it. This is the same kind of
        # call the other path ends with, and it is also the check that there
        # is really a door there to hold.
        if not fix.planted_rules(fix.group_ids()[ARM]):
            hold_ms = 0

    if hold_ms:
        store.stamp(
            run_id,
            "settle_at_ms",
            {
                "settle_at_ms": decided_at_ms + hold_ms,
                "held_until_ms": decided_at_ms + hold_ms,
                "status": rules.HELD,
            },
            unless_status=rules.FINISHED,
        )
    else:
        _close(run_id, row, "human", settle_at_ms=decided_at_ms + penalty_ms)

    if not _start_settle(run_id):
        # The second run could not be started. Nothing may be left waiting on
        # it, so finish here: close the door if it was being held, and give
        # the arm back.
        if hold_ms:
            _close(run_id, row, "human", hold_skipped="could_not_start_the_second_run")
        store.release_lock(ARM, run_id)

    log("decided", run_id=run_id, decision=decision, held_ms=hold_ms)

    remaining = ANSWER_FLOOR_SECONDS - (clock() - arrived)
    if remaining > 0:
        wait(remaining)

    # The same answer whichever way the call went.
    return {
        "status": "decided",
        "run_id": run_id,
        "decision": decision,
        "decided_at": decided_at,
    }


def _hold_ms(row: dict, decided_at_ms: int, penalty_ms: int) -> int:
    """How long to leave the door open after a wrong call made at this moment.

    The penalty, unless the sweeper's time limit is near. A door that is
    about to be closed by the limit anyway is not held past it: the hold is
    shortened to end before the limit, and if that leaves almost nothing the
    door is closed at once.
    """
    limit_ms = int(os.environ.get("MAX_OPEN_SECONDS", "0") or 0) * 1000
    if limit_ms <= 0:
        return penalty_ms
    opened = row.get("opened_at_ms") or row.get("open_requested_at_ms")
    if opened is None:
        return 0
    room = int(opened) + limit_ms - SWEEP_MARGIN_MS - decided_at_ms
    hold = min(penalty_ms, room)
    return hold if hold >= SHORTEST_HOLD_MS else 0


def _start_settle(run_id: str) -> bool:
    """Start the second run of this function, without waiting for it.

    Returns False if it could not be started, so the caller can finish the
    job itself.
    """
    try:
        functions().invoke(
            FunctionName=os.environ["AWS_LAMBDA_FUNCTION_NAME"],
            InvocationType="Event",
            Payload=json.dumps({"action": "settle", "run_id": run_id}).encode(),
        )
    except (ClientError, BotoCoreError, KeyError):
        LOGGER.exception(json.dumps({"message": "could not start the second run", "run_id": run_id}))
        return False
    return True


def _settle(run_id: Any) -> dict:
    """The second run: wait out the penalty, close a held door, free the arm.

    The run id is the only thing read from the event, and it only selects a
    row. When to act and what to close are read from the row and from this
    function's own settings. All it can ever do to a security group is what
    the first run does: remove the run's planted rule from the human group.
    """
    if not rules.is_run_id(run_id):
        log("rejected input", action="settle")
        return {"status": "rejected", "reason": "not a run id"}

    row = store.get(store.run_key(run_id))
    if not row or row.get("arm") != ARM or "settle_at_ms" not in row:
        log("nothing to settle", run_id=run_id)
        return {"status": "not_waiting", "run_id": run_id}

    # Look at the group once before waiting. Nothing is changed by it. It is
    # there so the connection to AWS is already up when the wait ends, and
    # the door closes at the end of the penalty and not a second after it.
    if row.get("status") == rules.HELD:
        fix.planted_rules(fix.group_ids()[ARM])

    _, now_ms = store.now()
    wait_ms = int(row["settle_at_ms"]) - now_ms
    # Never longer than the longest penalty there can be, whatever the row says.
    wait_ms = min(max(wait_ms, 0), rules.LONGEST_PENALTY_SECONDS * 1000)
    if wait_ms:
        wait(wait_ms / 1000)

    # Read again. The time limit may have ended the run while this one slept.
    row = store.get(store.run_key(run_id)) or {}
    closed = False
    if row.get("status") == rules.HELD:
        _close(run_id, row, "backstop", closed_late=True)
        closed = True

    # A no-op if the confidence answer already freed the arm, or if a newer
    # run holds it by now.
    store.release_lock(ARM, run_id)

    log("settled", run_id=run_id, closed_a_held_door=closed)
    return {"status": "settled", "run_id": run_id, "closed": closed}


# ---- the two writes ---------------------------------------------------------------


def _record_decision(run_id: str, decision: str, decided_at: str, decided_at_ms: int) -> dict | None:
    """Write the decision if, and only if, the run is waiting for one.

    Returns the run's row as it stands after the write, or None if the run
    was not waiting.
    """
    try:
        written = store.table().update_item(
            Key=store.run_key(run_id),
            UpdateExpression="SET decision = :decision, decided_at = :at, decided_at_ms = :ms",
            ConditionExpression=(
                "arm = :arm AND #status = :waiting AND attribute_not_exists(decided_at)"
            ),
            ExpressionAttributeNames={"#status": "status"},
            ExpressionAttributeValues={
                ":decision": decision,
                ":at": decided_at,
                ":ms": decided_at_ms,
                ":arm": ARM,
                ":waiting": "awaiting_approval",
            },
            ReturnValues="ALL_NEW",
        )
    except ClientError as error:
        if error.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return None
        raise
    return written.get("Attributes") or {}


def _confidence(run_id: Any, confidence: Any) -> dict:
    """Record how sure the person was.

    Once, only after they decided, only on a run their decision closed or is
    holding open, and only while the decision is still being held out of the
    public figures.
    """
    if not rules.is_run_id(run_id) or confidence not in rules.CONFIDENCE_LEVELS:
        log("rejected input")
        return {"status": "rejected", "reason": "run id or confidence not in the fixed form"}

    at, at_ms = store.now()
    try:
        written = store.table().update_item(
            Key=store.run_key(run_id),
            UpdateExpression="SET confidence = :confidence, confidence_at = :at, confidence_at_ms = :ms",
            ConditionExpression=(
                "arm = :arm AND attribute_exists(decided_at) AND attribute_not_exists(confidence)"
                " AND (#status = :fixed OR #status = :held) AND decided_at_ms > :earliest"
            ),
            ExpressionAttributeNames={"#status": "status"},
            ExpressionAttributeValues={
                ":confidence": confidence,
                ":at": at,
                ":ms": at_ms,
                ":arm": ARM,
                ":fixed": "fixed",
                ":held": rules.HELD,
                # Decisions made before this moment are too old to answer for.
                ":earliest": at_ms - rules.CONFIDENCE_WINDOW_MS,
            },
            ReturnValues="ALL_NEW",
        )
    except ClientError as error:
        if error.response["Error"]["Code"] == "ConditionalCheckFailedException":
            log("not waiting for a confidence answer", run_id=run_id)
            return {"status": "not_waiting", "run_id": run_id}
        raise

    # On a run with a penalty the arm was kept after the decision so that
    # nothing could be read from whether it was free. The answer is in now,
    # so there is nothing left to protect. If the door is already closed the
    # arm goes back at once. If it is being held open, the arm goes back when
    # the door closes.
    row = (written or {}).get("Attributes") or {}
    if int(row.get("penalty_ms") or 0) > 0 and row.get("status") == "fixed":
        store.release_lock(ARM, run_id)

    log("confidence recorded", run_id=run_id, confidence=confidence)
    return {"status": "recorded", "run_id": run_id, "confidence": confidence}
