"""The decision: records a person's answer on the human arm, then closes the rule.

Input
-----
    {"run_id": "<32 hex characters>", "decision": "approve" | "reject"}

Both values are checked against a fixed shape and a fixed list. Nothing else
in the event is read.

What the answer changes, and what it does not
---------------------------------------------
The answer is recorded on the run's row with the time it was given. It does
not choose what happens to the security group. Whichever word arrives, the
one correct fix from rules.py is run and the rule is closed. A person can be
wrong about a fix without anything being left open because of it.

A second, later call records how sure the person says they were:

    {"run_id": "<32 hex characters>", "confidence": "guessing" | "fairly_sure" | "certain"}

That is accepted once, only after the decision, and only for a short while
after it. Whether the note was right is held back until this answer is in.
After two minutes without one, the decision starts to count in the public
figures, and from that point the figures could give the answer away. So the
confidence answer is refused a little before then. See the two time limits
in rules.py.

Steps
-----
1. Record the decision. This only succeeds if the run is on the human arm, is
   waiting for an answer and has none yet, so a run can be decided once.
2. Remove the planted rule and see that it is gone.
3. Stamp fixed_at and release the arm's lock.
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any

from botocore.exceptions import ClientError

from trust_gap import fix, rules, store

LOGGER = logging.getLogger()
LOGGER.setLevel(os.environ.get("LOG_LEVEL", "INFO"))

ARM = "human"


def reset_clients() -> None:
    """Drop cached clients. Used by the tests."""
    fix.reset_clients()
    store.reset_clients()


def log(message: str, **fields: Any) -> None:
    LOGGER.info(json.dumps({"message": message, **fields}))


def handler(event: dict, context: Any = None) -> dict:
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

    # The group comes from this function's own settings, never from the row
    # or the request. The door comes from the run's own row, and the fix
    # refuses it unless it is one of the fixed doors. Whatever it closes, it
    # then looks at the group again and closes any planted door still there.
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
            "fixed_by": "human",
            "status": "fixed",
        },
        # If the time limit ended this run in the same instant, its ending
        # stands and this one is not written over it.
        unless_status=rules.FINISHED,
    )
    store.release_lock(ARM, run_id)

    log("decided and fixed", run_id=run_id, decision=decision, fixed_at=fixed_at)
    return {
        "status": "fixed",
        "run_id": run_id,
        "decision": decision,
        "decided_at": decided_at,
        "fixed_at": fixed_at,
    }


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

    Once, only after they decided, only on a run their decision closed, and
    only while the decision is still being held out of the public figures.
    """
    if not rules.is_run_id(run_id) or confidence not in rules.CONFIDENCE_LEVELS:
        log("rejected input")
        return {"status": "rejected", "reason": "run id or confidence not in the fixed form"}

    at, at_ms = store.now()
    try:
        store.table().update_item(
            Key=store.run_key(run_id),
            UpdateExpression="SET confidence = :confidence, confidence_at = :at, confidence_at_ms = :ms",
            ConditionExpression=(
                "arm = :arm AND attribute_exists(decided_at) AND attribute_not_exists(confidence)"
                " AND #status = :fixed AND decided_at_ms > :earliest"
            ),
            ExpressionAttributeNames={"#status": "status"},
            ExpressionAttributeValues={
                ":confidence": confidence,
                ":at": at,
                ":ms": at_ms,
                ":arm": ARM,
                ":fixed": "fixed",
                # Decisions made before this moment are too old to answer for.
                ":earliest": at_ms - rules.CONFIDENCE_WINDOW_MS,
            },
        )
    except ClientError as error:
        if error.response["Error"]["Code"] == "ConditionalCheckFailedException":
            log("not waiting for a confidence answer", run_id=run_id)
            return {"status": "not_waiting", "run_id": run_id}
        raise

    log("confidence recorded", run_id=run_id, confidence=confidence)
    return {"status": "recorded", "run_id": run_id, "confidence": confidence}
