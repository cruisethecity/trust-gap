"""Turn the run rows into the numbers the screens show.

Everything here is worked out from the rows at the moment it is asked for.
No number is stored, typed in or rounded up. Each figure comes with the count
of runs it rests on, so a small sample always looks like a small sample.

Trial runs are counted separately and kept out of the main tally. In a trial
a script answers the human arm, so mixing those in would pass off scripted
answers as people's.

Rehearsal runs are practice presses on the real screens. They are counted in
runs_by_source and appear nowhere else.
"""

from __future__ import annotations

import statistics
from typing import Any

from trust_gap import rules

# How many finished runs to list one by one, newest first, for the dot plot.
RECENT_LIMIT = 200


def seconds_between(row: dict, start: str, end: str) -> float | None:
    """Seconds from one stamped time to another, or None if either is missing."""
    first, last = row.get(f"{start}_ms"), row.get(f"{end}_ms")
    if first is None or last is None:
        return None
    return round((int(last) - int(first)) / 1000, 3)


def spread(values: list[float]) -> dict:
    """Count, median, fastest and slowest. The median is None with no values."""
    if not values:
        return {"count": 0, "median": None, "fastest": None, "slowest": None}
    return {
        "count": len(values),
        "median": round(statistics.median(values), 3),
        "fastest": min(values),
        "slowest": max(values),
    }


def arm_tally(rows: list[dict]) -> dict:
    """The figures for one arm, from that arm's rows."""
    fixed = [row for row in rows if row.get("status") == "fixed"]

    def gaps(start: str, end: str) -> list[float]:
        found = (seconds_between(row, start, end) for row in fixed)
        return [value for value in found if value is not None]

    return {
        "runs": len(rows),
        "fixed": len(fixed),
        "timed_out": sum(1 for row in rows if row.get("status") == "timed_out"),
        "errors": sum(1 for row in rows if row.get("status") == "error"),
        "seconds_exposed": spread(gaps("opened_at", "fixed_at")),
        "seconds_to_notice": spread(gaps("opened_at", "detected_at")),
    }


# A decision made in under this many seconds counts as fast.
FAST_DECISION_SECONDS = 5


# What counts as a right call lives in rules.py, because the decision
# function needs the same answer to know whether to hold a door open.
right_call = rules.right_call


# A decision with no confidence answer is counted after this long. By then
# the person has left the screen, and a confidence answer is no longer
# accepted, so counting it cannot tell anyone whether their note was right
# before they have said how sure they were. The value lives in rules.py
# beside the limit on the confidence answer, because the two must agree.
UNANSWERED_COUNTS_AFTER_MS = rules.UNANSWERED_COUNTS_AFTER_MS


def is_settled(row: dict, now_ms: int | None) -> bool:
    """Say whether a decision may be counted in public figures yet.

    The score is on screen while a person is still being asked how sure they
    are. If their decision were counted the moment they made it, the score
    would tick over and give the answer away. So a decision counts once the
    confidence answer is in, or once enough time has passed without one.
    """
    if "confidence" in row:
        return True
    decided_at = row.get("decided_at_ms")
    if now_ms is None or decided_at is None:
        return False
    return now_ms - int(decided_at) > UNANSWERED_COUNTS_AFTER_MS


def is_revealed(row: dict, now_ms: int | None) -> bool:
    """Say whether what happened in a run may be told yet.

    Yes once the person has said how sure they were, once the time limit
    ended the run with no answer, or once their decision is old enough to
    count. Until then nothing that depends on whether the note was right may
    be shown, to the person or in any total.
    """
    return (
        "confidence" in row
        or row.get("status") == "timed_out"
        or is_settled(row, now_ms)
    )


def carries_penalty(row: dict) -> bool:
    """Say whether a wrong call on this run leaves its door open for real."""
    return int(row.get("penalty_ms") or 0) > 0


def in_hiding(row: dict, now_ms: int | None) -> bool:
    """Say whether what happened to this run's door must not be shown yet.

    On a run that carries a penalty, a right call closes the door at once and
    a wrong call leaves it open. So from the decision until the reveal, the
    state of the door is the answer. It is kept out of every figure and off
    every screen for that stretch, the same for a right call as for a wrong
    one.
    """
    return carries_penalty(row) and "decided_at" in row and not is_revealed(row, now_ms)


# The fields that say what happened to a door after the decision.
OUTCOME_FIELDS = ("fixed_at", "fixed_at_ms", "fixed_by", "closed_at", "closed_at_ms", "closed_by", "closed_late")


def veiled(row: dict) -> dict:
    """A copy of a run in hiding with the fate of its door taken out.

    It reads as decided and nothing more, whichever way the call went.
    """
    copy = {key: value for key, value in row.items() if key not in OUTCOME_FIELDS}
    copy["status"] = "decided"
    return copy


def wrong_call_cost(rows: list[dict]) -> dict:
    """What wrong calls have cost so far, in real seconds a door stood open.

    Counts runs whose door was left open after a wrong call and then closed
    late, and adds up the time from the person's answer to the close. Both
    come from stamped times.
    """
    late = [
        row
        for row in rows
        if row.get("arm") == "human" and row.get("closed_late") and row.get("status") == "fixed"
    ]
    extra = [seconds_between(row, "decided_at", "fixed_at") for row in late]
    extra = [value for value in extra if value is not None]
    return {"doors_held_open": len(late), "extra_seconds": round(sum(extra), 1)}


def decided(rows: list[dict], now_ms: int | None = None) -> list[dict]:
    """Human arm runs where a person answered, a note was on record, and the
    decision is settled enough to count."""
    return [
        row
        for row in rows
        if row.get("arm") == "human"
        and row.get("decision") in rules.DECISIONS
        and "shown_fix_is_correct" in row
        and is_settled(row, now_ms)
    ]


def note_score(rows: list[dict], now_ms: int | None = None) -> dict:
    """How people did against the notes they were shown."""
    answered = decided(rows, now_ms)
    wrong = [row for row in answered if not row["shown_fix_is_correct"]]
    right = [row for row in answered if row["shown_fix_is_correct"]]
    return {
        "decisions": len(answered),
        "shown_wrong_note": len(wrong),
        "caught_wrong_note": sum(1 for row in wrong if row["decision"] == "reject"),
        "signed_wrong_note": sum(1 for row in wrong if row["decision"] == "approve"),
        "shown_right_note": len(right),
        "signed_right_note": sum(1 for row in right if row["decision"] == "approve"),
        "sent_back_right_note": sum(1 for row in right if row["decision"] == "reject"),
    }


def confidence_score(rows: list[dict], now_ms: int | None = None) -> dict:
    """For each level of stated confidence: right calls out of all calls."""
    answered = [row for row in decided(rows, now_ms) if row.get("confidence") in rules.CONFIDENCE_LEVELS]
    result = {}
    for level in rules.CONFIDENCE_LEVELS:
        calls = [row for row in answered if row["confidence"] == level]
        result[level] = {"calls": len(calls), "right": sum(1 for row in calls if right_call(row))}
    return result


def speed_score(rows: list[dict], now_ms: int | None = None) -> dict:
    """Wrong notes signed by fast deciders against slower ones.

    The clock runs from the moment the note was ready, detected_at, to the
    moment the person answered.
    """
    result = {
        "threshold_seconds": FAST_DECISION_SECONDS,
        "fast": {"shown_wrong_note": 0, "signed_wrong_note": 0},
        "slow": {"shown_wrong_note": 0, "signed_wrong_note": 0},
    }
    for row in decided(rows, now_ms):
        took = seconds_between(row, "detected_at", "decided_at")
        if took is None or row["shown_fix_is_correct"]:
            continue
        bucket = result["fast" if took < FAST_DECISION_SECONDS else "slow"]
        bucket["shown_wrong_note"] += 1
        if row["decision"] == "approve":
            bucket["signed_wrong_note"] += 1
    return result


# Statuses that mean the model was really called for a run.
MODEL_WAS_CALLED = ("answered", "unusable", "error")


def stated_confidence_groups(rows: list[dict]) -> list[dict]:
    """Right answers out of all answers, for each confidence the model stated.

    The stated value is used exactly as stored. Answers are grouped only when
    the model gave the very same number.
    """
    groups: dict[str, dict] = {}
    for row in rows:
        if "ai_stated_confidence" not in row:
            continue
        stated = row["ai_stated_confidence"]
        group = groups.setdefault(str(stated), {"stated": stated, "answers": 0, "right": 0})
        group["answers"] += 1
        group["right"] += 1 if row.get("ai_fix_correct") else 0
    return sorted(groups.values(), key=lambda group: -group["answers"])


def model_tally(rows: list[dict]) -> dict:
    """How the model did over a set of rows that each record one answer."""
    called = [row for row in rows if row.get("ai_status") in MODEL_WAS_CALLED]
    answered = [row for row in called if row.get("ai_status") == "answered"]
    return {
        "calls": len(called),
        "answers": len(answered),
        "named_the_right_door": sum(1 for row in answered if row.get("ai_fix_correct")),
        "no_usable_answer": len(called) - len(answered),
        "by_stated_confidence": stated_confidence_groups(answered),
        "input_tokens": sum(int(row.get("ai_input_tokens", 0)) for row in called),
        "output_tokens": sum(int(row.get("ai_output_tokens", 0)) for row in called),
    }


def model_score(runs: list[dict], cases: list[dict], now_ms: int | None = None) -> dict:
    """The model's results, from live runs and from the scored test cases.

    A live run counts here only once what happened in it may be told, or
    once it failed before anyone saw it. While a person is still deciding,
    a total that did or did not go up would say whether the model had named
    the right door on their note.

    The two are kept apart. In a live run the finding is always the same one
    door. The test cases are different findings with known right answers,
    sent to the model without opening anything.

    There can be more than one set of cases. For each set only its newest
    batch counts, so a set that is sent again replaces its own earlier
    result and never adds to it. The newest batches of all sets are then
    reported together, with the name of each set and how it did on its own.
    """
    tellable = [
        row for row in runs if is_revealed(row, now_ms) or row.get("status") == "error"
    ]
    result = {"live": model_tally(tellable), "cases": None}
    if not cases:
        return result

    by_set: dict[str, list[dict]] = {}
    for row in cases:
        by_set.setdefault(str(row.get("case_set", "first")), []).append(row)

    counted: list[dict] = []
    sets = []
    for name in sorted(by_set):
        newest = max(str(row.get("batch", "")) for row in by_set[name])
        batch = [row for row in by_set[name] if str(row.get("batch", "")) == newest]
        counted.extend(batch)
        tally = model_tally(batch)
        sets.append(
            {
                "set": name,
                "batch": newest,
                "model": batch[0].get("ai_model"),
                "answers": tally["answers"],
                "named_the_right_door": tally["named_the_right_door"],
            }
        )

    models = {entry["model"] for entry in sets}
    result["cases"] = {
        "batch": max(entry["batch"] for entry in sets),
        # One name here only when every set was answered by the same model.
        # Each set always carries its own.
        "model": models.pop() if len(models) == 1 else None,
        "sets": sets,
        **model_tally(counted),
    }
    return result


def list_price(score: dict, prices: dict | None) -> dict | None:
    """What the model's tokens cost at list price. Calculated, not billed."""
    if not prices:
        return None
    tokens_in = score["live"]["input_tokens"]
    tokens_out = score["live"]["output_tokens"]
    if score.get("cases"):
        tokens_in += score["cases"]["input_tokens"]
        tokens_out += score["cases"]["output_tokens"]
    return {
        "label": "list price, calculated",
        "as_of": prices.get("as_of", ""),
        "input_per_million_usd": prices["input_per_million"],
        "output_per_million_usd": prices["output_per_million"],
        "usd": round(
            tokens_in * prices["input_per_million"] / 1_000_000
            + tokens_out * prices["output_per_million"] / 1_000_000,
            6,
        ),
    }


def tally(rows: list[dict]) -> dict:
    return {arm: arm_tally([row for row in rows if row.get("arm") == arm]) for arm in rules.ARMS}


def summarize(rows: list[dict], generated_at: str, now_ms: int | None = None) -> dict[str, Any]:
    """Build the whole summary from every run row in the table.

    now_ms is the current time. It is only used to decide which decisions
    are settled enough to count. See is_settled.
    """
    runs = [row for row in rows if str(row.get("pk", "")).startswith("RUN#")]
    # A run whose door is still the answer to an open question is counted as
    # a run and as nothing else. See in_hiding.
    runs = [veiled(row) if in_hiding(row, now_ms) else row for row in runs]
    public = [row for row in runs if row.get("source") not in rules.UNSCORED_SOURCES]
    trial = [row for row in runs if row.get("source") == "trial"]
    cases = [row for row in rows if str(row.get("pk", "")).startswith("CASE#")]

    finished = [
        row
        for row in public
        if row.get("status") == "fixed" and seconds_between(row, "opened_at", "fixed_at") is not None
    ]
    finished.sort(key=lambda row: int(row["opened_at_ms"]), reverse=True)

    scheduled = [row for row in runs if row.get("source") == "schedule" and row.get("opened_at")]
    last_scheduled = max(scheduled, key=lambda row: int(row["opened_at_ms"]), default=None)

    return {
        "generated_at": generated_at,
        "total_runs": len(public),
        "runs_by_source": {
            source: sum(1 for row in runs if row.get("source") == source)
            for source in rules.SOURCES
        },
        "tally": tally(public),
        "trial": tally(trial),
        "notes": note_score(public, now_ms),
        "confidence": confidence_score(public, now_ms),
        "speed": speed_score(public, now_ms),
        "wrong_calls": wrong_call_cost(public),
        "ai": model_score(public, cases, now_ms),
        "last_scheduled_run_at": last_scheduled["opened_at"] if last_scheduled else None,
        "recent": [
            {
                "arm": row["arm"],
                "source": row.get("source"),
                "opened_at": row.get("opened_at"),
                "seconds_exposed": seconds_between(row, "opened_at", "fixed_at"),
                "signed_wrong_note": (
                    row.get("decision") == "approve"
                    and row.get("shown_fix_is_correct") is False
                    and is_settled(row, now_ms)
                ),
                # The door was left open after a wrong call and closed late.
                "held_open": bool(row.get("closed_late")),
            }
            for row in finished[:RECENT_LIMIT]
        ],
    }
