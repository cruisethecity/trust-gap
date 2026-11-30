"""The detector: reacts when a rule is added to a demo group.

The watcher rule sends it one event per change. The event says which group
changed, and that is all it is trusted for. Everything else is read back from
AWS, so the decision is made on what the group holds right now and not on
what a message claims.

Steps
-----
1. Take the group id from the event. If it is not one of the two demo groups,
   stop.
2. List the group's rules and keep only the planted ones, matched field by
   field against rules.py. The test can open one of a few doors, and this
   finds whichever one is open.
3. Stamp detected_at on the run's row.
4. Auto arm: remove the rule, see that it is gone, stamp fixed_at and release
   the arm's lock.
   Human arm: set the run to "awaiting_approval" and stop. The rule stays
   open until a person decides, or until the time limit closes it.

EventBridge can deliver the same event more than once. Every write below is
conditional, so a repeat changes nothing and no time is stamped twice.
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any

from trust_gap import fix, rules, store

LOGGER = logging.getLogger()
LOGGER.setLevel(os.environ.get("LOG_LEVEL", "INFO"))


def reset_clients() -> None:
    """Drop cached clients. Used by the tests."""
    fix.reset_clients()
    store.reset_clients()


def arm_for_group(group_id: Any) -> str | None:
    """Return the arm a group belongs to, or None if it is not a demo group."""
    for arm, known_id in fix.group_ids().items():
        if known_id == group_id:
            return arm
    return None


def log(message: str, **fields: Any) -> None:
    LOGGER.info(json.dumps({"message": message, **fields}))


def handler(event: dict, context: Any = None) -> dict:
    received_at, received_at_ms = store.now()

    detail = event.get("detail") or {}
    group_id = (detail.get("requestParameters") or {}).get("groupId")
    arm = arm_for_group(group_id)
    if arm is None:
        log("ignored, not a demo group")
        return {"status": "ignored"}

    found = fix.planted_rules(group_id)
    if not found:
        log("nothing to do, group already clean", arm=arm)
        return {"status": "clean", "arm": arm}

    run_ids = [rules.run_id_from_description(rule.get("Description")) for rule in found]
    run_ids = [run_id for run_id in run_ids if run_id]

    for run_id in run_ids:
        store.stamp(
            run_id,
            "detected_at",
            {
                "detected_at": received_at,
                "detected_at_ms": received_at_ms,
                "trail_event_time": str(detail.get("eventTime", "")),
                "status": "detected" if arm == "auto" else "awaiting_approval",
            },
            # An event that arrives after the run has ended must not put it
            # back into a waiting state.
            unless_status=rules.FINISHED,
        )

    if arm != "auto":
        log("detected, waiting for a decision", arm=arm, run_ids=run_ids)
        return {"status": "awaiting_approval", "arm": arm, "run_ids": run_ids}

    # The doors were just read from AWS, so they are closed without asking a
    # second time what is there.
    if not fix.remove_planted_rule(group_id, fix.ports_of(found)):
        for run_id in run_ids:
            store.stamp(run_id, "error_step", {"error_step": "fix", "status": "error"})
        raise RuntimeError("rule still present after the fix")

    fixed_at, fixed_at_ms = store.now()
    for run_id in run_ids:
        store.stamp(
            run_id,
            "fixed_at",
            {
                "fixed_at": fixed_at,
                "fixed_at_ms": fixed_at_ms,
                "fixed_by": "auto",
                "status": "fixed",
            },
            unless_status=rules.FINISHED,
        )
        store.release_lock(arm, run_id)

    log("fixed", arm=arm, run_ids=run_ids, fixed_at=fixed_at)
    return {"status": "fixed", "arm": arm, "run_ids": run_ids}
