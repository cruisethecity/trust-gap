"""The sweeper: the backstop that makes sure no rule stays open.

It runs on a timer and trusts nothing that came before it. Each time, for
each of the two demo groups, it asks AWS what the group holds and asks the
table who holds the arm's lock, then closes whatever has been open too long.

It closes a rule when
---------------------
- the run that planted it opened more than MAX_OPEN_SECONDS ago, or
- the rule matches the planted shape but no run row can be found for it.

It releases a lock when the lock is older than the limit, so one run that
failed part way cannot block its arm for good.

A run closed here is marked "timed_out" with closed_at and closed_by. It is
never marked "fixed": nothing fixed it in time, and the numbers should say so.

The sweeper can remove a rule and cannot add one. It takes no input. The
event that wakes it is ignored.
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any

from trust_gap import fix, rules, store

LOGGER = logging.getLogger()
LOGGER.setLevel(os.environ.get("LOG_LEVEL", "INFO"))

# Statuses that mean a run is over and must not be rewritten.
FINISHED = ("fixed", "timed_out", "error")


def reset_clients() -> None:
    """Drop cached clients. Used by the tests."""
    fix.reset_clients()
    store.reset_clients()


def max_open_ms() -> int:
    return int(os.environ["MAX_OPEN_SECONDS"]) * 1000


def log(message: str, **fields: Any) -> None:
    LOGGER.info(json.dumps({"message": message, **fields}))


def is_expired(started_ms: Any, now_ms: int, limit_ms: int) -> bool:
    """Say whether something that started at started_ms is past the limit.

    A missing start time counts as expired. If there is no record of when a
    rule was opened, the safe reading is that it has been open too long.
    """
    if started_ms is None:
        return True
    return now_ms - int(started_ms) > limit_ms


def handler(event: dict | None = None, context: Any = None) -> dict:
    closed: list[str] = []
    released: list[str] = []

    for arm, group_id in fix.group_ids().items():
        _, now_ms = store.now()
        limit_ms = max_open_ms()

        expired_runs: list[str] = []
        close_group = False

        for rule in fix.planted_rules(group_id):
            run_id = rules.run_id_from_description(rule.get("Description"))
            row = store.get(store.run_key(run_id)) if run_id else None
            started = None
            if row:
                started = row.get("opened_at_ms") or row.get("open_requested_at_ms")
            if is_expired(started, now_ms, limit_ms):
                close_group = True
                if run_id:
                    expired_runs.append(run_id)

        if close_group:
            if not fix.remove_planted_rule(group_id):
                raise RuntimeError(f"rule still present on the {arm} group after the sweep")
            closed.append(arm)
            log("closed a rule left open", arm=arm, run_ids=expired_runs)

        lock = store.get(store.lock_key(arm))
        if lock and is_expired(lock.get("taken_at_ms"), now_ms, limit_ms):
            lock_run = lock.get("run_id")
            if lock_run and lock_run not in expired_runs:
                expired_runs.append(lock_run)

        for run_id in expired_runs:
            _mark_timed_out(run_id)
            store.release_lock(arm, run_id)
            released.append(arm)

    return {"status": "swept", "closed": closed, "released": sorted(set(released))}


def _mark_timed_out(run_id: str) -> None:
    """Mark a run timed out, unless it already reached an end state."""
    row = store.get(store.run_key(run_id))
    if not row or row.get("status") in FINISHED:
        return
    closed_at, closed_at_ms = store.now()
    store.stamp(
        run_id,
        "closed_at",
        {
            "closed_at": closed_at,
            "closed_at_ms": closed_at_ms,
            "closed_by": "sweeper",
            "status": "timed_out",
        },
    )
