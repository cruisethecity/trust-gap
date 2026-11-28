"""Turn the run rows into the numbers the screens show.

Everything here is worked out from the rows at the moment it is asked for.
No number is stored, typed in or rounded up. Each figure comes with the count
of runs it rests on, so a small sample always looks like a small sample.

Trial runs are counted separately and kept out of the main tally. In a trial
a script answers the human arm, so mixing those in would pass off scripted
answers as people's.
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


def tally(rows: list[dict]) -> dict:
    return {arm: arm_tally([row for row in rows if row.get("arm") == arm]) for arm in rules.ARMS}


def summarize(rows: list[dict], generated_at: str) -> dict[str, Any]:
    """Build the whole summary from every run row in the table."""
    runs = [row for row in rows if str(row.get("pk", "")).startswith("RUN#")]
    public = [row for row in runs if row.get("source") != "trial"]
    trial = [row for row in runs if row.get("source") == "trial"]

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
        "last_scheduled_run_at": last_scheduled["opened_at"] if last_scheduled else None,
        "recent": [
            {
                "arm": row["arm"],
                "source": row.get("source"),
                "opened_at": row.get("opened_at"),
                "seconds_exposed": seconds_between(row, "opened_at", "fixed_at"),
            }
            for row in finished[:RECENT_LIMIT]
        ],
    }
