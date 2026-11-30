"""The sweeper: the backstop that makes sure no rule stays open.

It runs on a timer and trusts nothing that came before it. Each time, for
each of the two demo groups, it asks AWS what the group holds and asks the
table who holds the arm's lock, then closes whatever has been open too long.

It closes a rule when
---------------------
- the run that planted it opened more than MAX_OPEN_SECONDS ago, or
- the run that planted it holds a lock that has run out, or
- the rule matches the planted shape but no run row can be found for it.

The second case matters because a run's lock is taken a moment before its
rule is opened. Without it, a sweep landing in that moment would end the run
and free the arm but leave the rule for the next sweep, a minute later.

It releases a lock when
-----------------------
- the lock is older than the limit, so one run that failed part way cannot
  block its arm for good, or
- the run that holds it was prepared and then never opened. Opening follows
  preparing within a second or two, so a run still waiting to open after
  PREPARED_STALE_SECONDS was abandoned by whatever started it.

How a run it ends is marked
---------------------------
A run whose door was open is marked "timed_out" with closed_at and
closed_by. It is never marked "fixed": nothing fixed it in time, and the
numbers should say so. A run whose door never opened is marked "error", so
it is not counted as a door that stood open until the limit.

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
FINISHED = rules.FINISHED

# A run that has been prepared but whose door has not started to open after
# this long will never open. The longest a healthy start can take is well
# under this: the opener is allowed 15 seconds and the API 20.
PREPARED_STALE_SECONDS = 30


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


def never_opened(row: dict | None) -> bool:
    """Say whether a run was prepared and its door never started to open."""
    return (
        bool(row)
        and row.get("status") == "opening"
        and row.get("opened_at_ms") is None
        and "open_started_at" not in row
    )


def handler(event: dict | None = None, context: Any = None) -> dict:
    closed: list[str] = []
    released: list[str] = []

    for arm, group_id in fix.group_ids().items():
        _, now_ms = store.now()
        limit_ms = max_open_ms()

        # The lock is read first. A run whose lock has run out is over,
        # whatever the age of its rule, so both are dealt with in this sweep.
        lock = store.get(store.lock_key(arm))
        lock_run = lock.get("run_id") if lock else None
        lock_expired = bool(lock) and is_expired(lock.get("taken_at_ms"), now_ms, limit_ms)

        expired_runs: list[str] = []
        runs_with_a_rule: set[str] = set()
        close_group = False

        found = fix.planted_rules(group_id)
        for rule in found:
            run_id = rules.run_id_from_description(rule.get("Description"))
            row = store.get(store.run_key(run_id)) if run_id else None
            if run_id:
                runs_with_a_rule.add(run_id)
            started = None
            if row:
                started = row.get("opened_at_ms") or row.get("open_requested_at_ms")
            holds_dead_lock = lock_expired and run_id is not None and run_id == lock_run
            if is_expired(started, now_ms, limit_ms) or holds_dead_lock:
                close_group = True
                if run_id:
                    expired_runs.append(run_id)

        if close_group:
            # Every planted door on the group is closed, whichever of the
            # fixed doors it is.
            if not fix.remove_planted_rule(group_id, fix.ports_of(found)):
                raise RuntimeError(f"rule still present on the {arm} group after the sweep")
            closed.append(arm)
            log("closed a rule left open", arm=arm, run_ids=expired_runs)

        if lock_expired and lock_run and lock_run not in expired_runs:
            expired_runs.append(lock_run)

        # A run that was prepared and never opened holds the arm for nothing.
        # Only when no rule of its own is on the group: if one is, the door
        # did open and the rules above decide.
        if lock_run and lock_run not in expired_runs and lock_run not in runs_with_a_rule:
            stale = is_expired(lock.get("taken_at_ms"), now_ms, PREPARED_STALE_SECONDS * 1000)
            if stale and never_opened(store.get(store.run_key(lock_run))):
                expired_runs.append(lock_run)
                log("freed an arm held by a run that never opened", arm=arm, run_id=lock_run)

        for run_id in expired_runs:
            _mark_over(run_id, had_a_rule=run_id in runs_with_a_rule)
            store.release_lock(arm, run_id)
            released.append(arm)

    return {"status": "swept", "closed": closed, "released": sorted(set(released))}


def _mark_over(run_id: str, had_a_rule: bool) -> None:
    """End a run the sweeper had to end, unless it already reached an end.

    A run that had an open door timed out. A run that was only ever prepared
    is an error: its door never opened, so it must not be counted as one
    that stood open until the limit.
    """
    row = store.get(store.run_key(run_id))
    if not row or row.get("status") in FINISHED:
        return
    closed_at, closed_at_ms = store.now()
    values = {
        "closed_at": closed_at,
        "closed_at_ms": closed_at_ms,
        "closed_by": "sweeper",
    }
    if never_opened(row) and not had_a_rule:
        values.update({"status": "error", "error_step": "never_opened"})
    else:
        values["status"] = "timed_out"
    # The same check again as part of the write, in case a person's answer
    # ended the run between the read above and now.
    store.stamp(run_id, "closed_at", values, unless_status=FINISHED)
