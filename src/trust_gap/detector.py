"""The detector: reacts when a rule is added to a demo group.

The watcher rule sends it one event per change. The event says which group
changed, and that is all it is trusted for. Everything else is read back from
AWS, so the decision is made on what the group holds right now and not on
what a message claims.

Steps
-----
1. Take the group id from the event. If it is not one of the two demo groups,
   stop.
2. List the group's rules and keep only the planted one, matched field by
   field against rules.py.
3. Stamp detected_at on the run's row.
4. Auto arm only: remove the rule, list the group again to see that it is
   gone, then stamp fixed_at and release the arm's lock.

The human arm stops after step 3. Its rule stays open, to be closed by a
person's decision.

EventBridge can deliver the same event more than once. Every write below is
conditional, so a repeat changes nothing and no time is stamped twice.
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any

import boto3
from botocore.exceptions import ClientError

from trust_gap import rules, store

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


def arm_for_group(group_id: Any) -> str | None:
    """Return the arm a group belongs to, or None if it is not a demo group."""
    for arm, known_id in json.loads(os.environ["GROUP_IDS"]).items():
        if known_id == group_id:
            return arm
    return None


def log(message: str, **fields: Any) -> None:
    LOGGER.info(json.dumps({"message": message, **fields}))


def planted_rules(group_id: str) -> list[dict]:
    """Ask AWS for the group's rules and return only the planted ones."""
    found = []
    pages = ec2().get_paginator("describe_security_group_rules").paginate(
        Filters=[{"Name": "group-id", "Values": [group_id]}]
    )
    for page in pages:
        found.extend(rule for rule in page["SecurityGroupRules"] if rules.is_risky(rule))
    return found


def handler(event: dict, context: Any = None) -> dict:
    received_at, received_at_ms = store.now()

    detail = event.get("detail") or {}
    group_id = (detail.get("requestParameters") or {}).get("groupId")
    arm = arm_for_group(group_id)
    if arm is None:
        log("ignored, not a demo group")
        return {"status": "ignored"}

    found = planted_rules(group_id)
    if not found:
        log("nothing to do, group already clean", arm=arm)
        return {"status": "clean", "arm": arm}

    run_ids = [rules.run_id_from_description(rule.get("Description")) for rule in found]
    run_ids = [run_id for run_id in run_ids if run_id]

    for run_id in run_ids:
        _stamp(
            run_id,
            "detected_at",
            {
                "detected_at": received_at,
                "detected_at_ms": received_at_ms,
                "trail_event_time": str(detail.get("eventTime", "")),
                "status": "detected",
            },
        )

    if arm != "auto":
        log("detected, waiting for a decision", arm=arm, run_ids=run_ids)
        return {"status": "detected", "arm": arm, "run_ids": run_ids}

    ec2().revoke_security_group_ingress(
        GroupId=group_id,
        IpPermissions=[rules.fix_permission()],
    )

    # Do not take the API's word for it. Look again.
    if planted_rules(group_id):
        for run_id in run_ids:
            _stamp(run_id, "error_step", {"error_step": "fix", "status": "error"})
        raise RuntimeError("rule still present after the fix")

    fixed_at, fixed_at_ms = store.now()
    for run_id in run_ids:
        _stamp(
            run_id,
            "fixed_at",
            {
                "fixed_at": fixed_at,
                "fixed_at_ms": fixed_at_ms,
                "fixed_by": "auto",
                "status": "fixed",
            },
        )
        store.release_lock(arm, run_id)

    log("fixed", arm=arm, run_ids=run_ids, fixed_at=fixed_at)
    return {"status": "fixed", "arm": arm, "run_ids": run_ids}


def _stamp(run_id: str, once: str, values: dict) -> bool:
    """Write values onto a run's row, at most once.

    The write only happens if the row exists and the attribute named by
    `once` is not set yet. Returns False when it was skipped, which is the
    normal result for a repeated event.
    """
    names = {f"#f{index}": name for index, name in enumerate(values)}
    names["#once"] = once
    try:
        store.table().update_item(
            Key=store.run_key(run_id),
            UpdateExpression="SET "
            + ", ".join(f"#f{index} = :v{index}" for index in range(len(values))),
            ConditionExpression="attribute_exists(pk) AND attribute_not_exists(#once)",
            ExpressionAttributeNames=names,
            ExpressionAttributeValues={
                f":v{index}": value for index, value in enumerate(values.values())
            },
        )
    except ClientError as error:
        if error.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return False
        raise
    return True
