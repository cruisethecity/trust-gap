"""The opener: starts one run of the test.

It plants the risky rule on one arm's security group and records when.

Input
-----
    {"arm": "auto" | "human", "source": ..., "action": "start" | "prepare"}
    {"action": "open", "run_id": "<run id from a prepare>"}

A start or a prepare may also name a situation:

    {..., "situation": "<an id from situations.py>"}

Arm and source are checked against fixed lists, and so is a situation. A run
id must have the exact shape of one and must belong to a run this function
prepared. Nothing else in the event is read. The rule itself comes from
rules.py and cannot be changed by the caller.

Which door
----------
A run opens the default door unless it is set in a situation. Then it opens
that situation's problem door, read from the fixed list in situations.py. A
caller can pick a situation by name. It cannot send a port.

A human arm run from a source listed in SITUATION_SOURCES is set in a
situation picked here at random, when the caller named none. The answer to a
prepare says which one, so the caller can start the machine's run in the same
situation and both arms open the same door.

What a wrong call will cost
---------------------------
A person's run from a source listed in PENALTY_SOURCES is marked with
penalty_ms: how long a wrong call will leave its door open. The opener only
writes it down, so that the terms a run started under are the terms it is
decided under. The decision function is what acts on it. See decision.py.

Two halves
----------
Starting a run has a slow half and a fast half.

Prepare: take the lock, count the run, settle the note, write the row.
         On the human arm this can include asking a model to name the door,
         which takes about a second.
Open:    add the rule and stamp the time.

"start" does both in one go. "prepare" and "open" let a caller do the slow
half for the human arm first and then open both arms at the same moment, so
one press opens both doors together and the model's thinking time is not
counted as time a door stood open.

Steps, in this order on purpose
-------------------------------
1. Take the lock for the arm. If another run holds it, stop and say "busy".
   Then, for a run asked for through the public API, take one from today's
   allowance. If none is left, give the lock back and say "capped". Runs from
   the timer and the trial script are not counted.
2. Settle the note for a human arm run. See notes.py and ai.py.
3. Write the run's row with status "opening". The row exists before the rule
   does, so the detector can never see a rule it has no row for.
4. Add the rule.
5. Stamp opened_at from our own clock, read the moment AWS confirmed the
   rule was added, and set status "open".

If step 4 fails, the row is marked "error" and the lock is released, so one
failed run cannot block the arm. A run that is prepared and never opened
holds its lock until the sweeper frees it.
"""

from __future__ import annotations

import json
import logging
import os
import uuid
from typing import Any

import boto3
from botocore.exceptions import BotoCoreError, ClientError

from trust_gap import ai, notes, rules, situations, store

LOGGER = logging.getLogger()
LOGGER.setLevel(os.environ.get("LOG_LEVEL", "INFO"))

ACTIONS = ("start", "prepare", "open")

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
    ai.reset_clients()
    store.reset_clients()


def group_ids() -> dict[str, str]:
    """Map each arm to its security group id, from the environment."""
    return json.loads(os.environ["GROUP_IDS"])


def log(message: str, **fields: Any) -> None:
    LOGGER.info(json.dumps({"message": message, **fields}))


def handler(event: dict, context: Any = None) -> dict:
    action = event.get("action", "start")
    if action not in ACTIONS:
        log("rejected input", action=str(action))
        return {"status": "rejected", "reason": "action not in the fixed list"}

    if action == "open":
        return _open_prepared(event.get("run_id"))

    arm = event.get("arm")
    source = event.get("source")
    if arm not in rules.ARMS or source not in rules.SOURCES:
        log("rejected input", arm=str(arm), source=str(source))
        return {"status": "rejected", "reason": "arm or source not in the fixed list"}

    situation = None
    if event.get("situation") is not None:
        situation = situations.get(event["situation"])
        if situation is None:
            log("rejected input", arm=arm, source=source, reason="situation")
            return {"status": "rejected", "reason": "situation not in the fixed list"}

    prepared = _prepare(arm, source, situation)
    # The door is this function's own business. It is taken off the answer
    # here so that it travels no further than it has to.
    door = prepared.pop("door", rules.DEFAULT_PORT)
    if prepared["status"] != "prepared" or action == "prepare":
        return prepared
    return _open(prepared["run_id"], arm, source, door)


def _prepare(arm: str, source: str, situation: dict | None = None) -> dict:
    """The slow half: lock, count, settle the note, write the row."""
    # A public source can be switched off for a while, for example the site
    # while the same doors are in use at an expo. Checked before anything is
    # taken, so a paused press costs no lock and none of the day's allowance.
    if source in rules.paused_sources(os.environ.get("PAUSED_SOURCES")):
        log("paused", arm=arm, source=source)
        return {"status": "paused", "arm": arm}

    run_id = uuid.uuid4().hex

    if not store.take_lock(arm, run_id):
        log("arm busy", arm=arm)
        return {"status": "busy", "arm": arm}

    try:
        return _settle(run_id, arm, source, situation)
    except Exception:
        # No door is open yet, so give the arm back now. Left alone, the lock
        # would hold the arm until the sweeper freed it.
        store.release_lock(arm, run_id)
        raise


def _settle(run_id: str, arm: str, source: str, situation: dict | None = None) -> dict:
    """What prepare does once it holds the lock: count, settle the door and the note, write the row."""
    # A daily ceiling on runs started by the public. Checked after the lock so
    # that a press refused as busy does not use up any of the allowance.
    if source in rules.PUBLIC_SOURCES:
        limit = int(os.environ.get("DAILY_PUBLIC_RUN_LIMIT", "0"))
        if not store.take_from_allowance(rules.PUBLIC_RUN_COUNT, limit):
            store.release_lock(arm, run_id)
            log("daily limit reached", arm=arm, source=source)
            return {"status": "capped", "arm": arm}

    # A person's run from a source that plays situations is set in one, picked
    # here, unless the caller already named one.
    if (
        situation is None
        and arm == "human"
        and source in situations.sources(os.environ.get("SITUATION_SOURCES"))
    ):
        situation = situations.choose()

    # The door this run opens. It is settled here, before the rule exists,
    # and stored with the run so that opening it later reads the same door.
    door = situation["problem_door"] if situation else rules.DEFAULT_PORT

    # Only the human arm is shown a note. Which note is settled here too.
    note: dict = {}
    if arm == "human":
        asked: dict = {}
        ai_result = None
        if source in rules.PUBLIC_SOURCES:
            # The model is asked on every public run, including the ones that
            # will be shown a planted note. That keeps the wait the same for
            # every run, so how long the door takes to open cannot give a
            # planted note away, and it scores the model on every run.
            #
            # It is sent what a person at the screen is shown, in a
            # firewall's own words: the situation's finding, or the plain
            # finding for the one door when there is no situation.
            ai_result = ai.consult(situation["finding"] if situation else ai.live_finding(door))
            asked = ai.run_fields(ai_result, right_door=door)
        note = {
            **notes.choose_note(
                source,
                os.environ.get("PLANTED_RATE", "0"),
                ai_result=ai_result,
                right_door=door,
                decoy_door=situation["decoy_door"] if situation else None,
            ),
            **asked,
        }

    placed = {"door": door}
    if situation:
        placed["situation_id"] = situation["id"]

    # Whether a wrong call on this run will leave its door open for real, and
    # for how long. Settled now and stored with the run, so the terms a run
    # started under are the terms it is decided under.
    if arm == "human":
        penalty = rules.penalty_ms(
            source,
            os.environ.get("PENALTY_SOURCES"),
            os.environ.get("WRONG_CALL_PENALTY_SECONDS"),
        )
        if penalty:
            placed["penalty_ms"] = penalty

    requested_at, requested_at_ms = store.now()
    store.table().put_item(
        Item={
            **store.run_key(run_id),
            "run_id": run_id,
            "arm": arm,
            "source": source,
            "group_id": group_ids()[arm],
            "status": "opening",
            "open_requested_at": requested_at,
            "open_requested_at_ms": requested_at_ms,
            **placed,
            **note,
        }
    )
    log(
        "prepared",
        run_id=run_id,
        arm=arm,
        source=source,
        door=door,
        situation=placed.get("situation_id"),
        ai_status=note.get("ai_status"),
    )
    prepared = {"status": "prepared", "run_id": run_id, "arm": arm, "source": source, "door": door}
    if situation:
        prepared["situation"] = situation["id"]
    return prepared


def _open_prepared(run_id: Any) -> dict:
    """Open a run that an earlier call prepared.

    The run id is the only thing taken from the caller, and it only selects
    a row. The arm, the group and the rule all come from this side. A run can
    be opened once: a repeated or late call is refused before any rule is
    touched.
    """
    if not rules.is_run_id(run_id):
        log("rejected input", action="open")
        return {"status": "rejected", "reason": "not a run id"}

    row = store.get(store.run_key(run_id))
    if not row or row.get("arm") not in rules.ARMS or row.get("status") != "opening":
        log("nothing to open", run_id=run_id)
        return {"status": "rejected", "reason": "no prepared run with that id"}

    started_at, _ = store.now()
    if not store.stamp(run_id, "open_started_at", {"open_started_at": started_at}):
        log("already opening", run_id=run_id)
        return {"status": "rejected", "reason": "that run is already being opened"}

    return _open(run_id, row["arm"], str(row.get("source")), rules.door_of(row))


def _open(run_id: str, arm: str, source: str, door: int = rules.DEFAULT_PORT) -> dict:
    """The fast half: add the rule and stamp the time.

    The rule is built in rules.py, which refuses any door that is not on its
    fixed list. A door that is refused there is handled like any other
    failure to open: the run is marked as an error and the arm is given back.
    """
    try:
        ec2().authorize_security_group_ingress(
            GroupId=group_ids()[arm],
            IpPermissions=[rules.risky_permission(run_id, door)],
        )
    except (ClientError, BotoCoreError, ValueError) as error:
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
