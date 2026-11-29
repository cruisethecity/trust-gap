"""The opener: starts one run of the test.

It plants the risky rule on one arm's security group and records when.

Input
-----
    {"arm": "auto" | "human", "source": "schedule" | "trial" | "site" | "expo"}

Both values are checked against fixed lists. Nothing else in the event is
read. The rule itself comes from rules.py and cannot be changed by the caller.

Steps, in this order on purpose
-------------------------------
1. Take the lock for the arm. If another run holds it, stop and say "busy".
   Then, for a run asked for through the public API, take one from today's
   allowance. If none is left, give the lock back and say "capped". Runs from
   the timer and the trial script are not counted.
2. Write the run's row with status "opening". The row exists before the rule
   does, so the detector can never see a rule it has no row for. On the human
   arm the row also records which note the person will be shown. See notes.py.
3. Add the rule.
4. Stamp opened_at from our own clock, read the moment AWS confirmed the
   rule was added, and set status "open".

If step 3 fails, the row is marked "error" and the lock is released, so one
failed run cannot block the arm.
"""

from __future__ import annotations

import json
import logging
import os
import uuid
from typing import Any

import boto3
from botocore.exceptions import BotoCoreError, ClientError

from trust_gap import notes, rules, store

LOGGER = logging.getLogger()
LOGGER.setLevel(os.environ.get("LOG_LEVEL", "INFO"))

_EC2 = None


def ec2():
    global _EC2
    if _EC2 is None:
        _EC2 = boto3.client("ec2")
    return _EC2


def reset_clients() -> None:
    """Drop cached clients. Used by the tests."""
    global _EC2
    _EC2 = None
    store.reset_clients()


def group_ids() -> dict[str, str]:
    """Map each arm to its security group id, from the environment."""
    return json.loads(os.environ["GROUP_IDS"])


def log(message: str, **fields: Any) -> None:
    LOGGER.info(json.dumps({"message": message, **fields}))


def handler(event: dict, context: Any = None) -> dict:
    arm = event.get("arm")
    source = event.get("source")

    if arm not in rules.ARMS or source not in rules.SOURCES:
        log("rejected input", arm=str(arm), source=str(source))
        return {"status": "rejected", "reason": "arm or source not in the fixed list"}

    run_id = uuid.uuid4().hex
    group_id = group_ids()[arm]

    if not store.take_lock(arm, run_id):
        log("arm busy", arm=arm)
        return {"status": "busy", "arm": arm}

    # A daily ceiling on runs started by the public. Checked after the lock so
    # that a press refused as busy does not use up any of the allowance.
    if source in rules.PUBLIC_SOURCES:
        limit = int(os.environ.get("DAILY_PUBLIC_RUN_LIMIT", "0"))
        if not store.take_from_allowance(rules.PUBLIC_RUN_COUNT, limit):
            store.release_lock(arm, run_id)
            log("daily limit reached", arm=arm, source=source)
            return {"status": "capped", "arm": arm}

    # Only the human arm is shown a note. Which note is settled here, before
    # the rule exists, and stored with the run so it cannot change later.
    note = {}
    if arm == "human":
        note = notes.choose_note(source, os.environ.get("PLANTED_RATE", "0"))

    requested_at, requested_at_ms = store.now()
    store.table().put_item(
        Item={
            **store.run_key(run_id),
            "run_id": run_id,
            "arm": arm,
            "source": source,
            "group_id": group_id,
            "status": "opening",
            "open_requested_at": requested_at,
            "open_requested_at_ms": requested_at_ms,
            **note,
        }
    )

    try:
        ec2().authorize_security_group_ingress(
            GroupId=group_id,
            IpPermissions=[rules.risky_permission(run_id)],
        )
    except (ClientError, BotoCoreError) as error:
        store.table().update_item(
            Key=store.run_key(run_id),
            UpdateExpression="SET #status = :error, error_step = :step",
            ExpressionAttributeNames={"#status": "status"},
            ExpressionAttributeValues={":error": "error", ":step": "open"},
        )
        store.release_lock(arm, run_id)
        LOGGER.exception(json.dumps({"message": "open failed", "run_id": run_id}))
        return {"status": "error", "run_id": run_id, "reason": type(error).__name__}

    opened_at, opened_at_ms = store.now()

    _record_opened(run_id, opened_at, opened_at_ms)

    log("opened", run_id=run_id, arm=arm, source=source, opened_at=opened_at)
    return {
        "status": "open",
        "run_id": run_id,
        "arm": arm,
        "source": source,
        "opened_at": opened_at,
    }


def _record_opened(run_id: str, opened_at: str, opened_at_ms: int) -> None:
    """Stamp the open time, and move the status forward if nothing else has.

    The status only ever moves from "opening" to "open" here. If the detector
    has already acted on this run, its status stands and only the time is
    written, so this function can never drag a run backwards.
    """
    try:
        store.table().update_item(
            Key=store.run_key(run_id),
            UpdateExpression="SET opened_at = :at, opened_at_ms = :ms, #status = :open",
            ConditionExpression="#status = :opening",
            ExpressionAttributeNames={"#status": "status"},
            ExpressionAttributeValues={
                ":at": opened_at,
                ":ms": opened_at_ms,
                ":open": "open",
                ":opening": "opening",
            },
        )
    except ClientError as error:
        if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
            raise
        store.table().update_item(
            Key=store.run_key(run_id),
            UpdateExpression="SET opened_at = :at, opened_at_ms = :ms",
            ExpressionAttributeValues={":at": opened_at, ":ms": opened_at_ms},
        )
