"""The summary: every figure comes from the rows, with its count."""

from __future__ import annotations

from trust_gap import summary


def run(n, arm, source="expo", status="fixed", opened=0, detected=3000, fixed=4000, **more):
    row = {"pk": f"RUN#{n}", "arm": arm, "source": source, "status": status}
    row.update({"opened_at": f"t{opened}", "opened_at_ms": opened})
    if detected is not None:
        row["detected_at_ms"] = detected
    if fixed is not None:
        row["fixed_at_ms"] = fixed
    row.update(more)
    return row


def test_an_empty_table_gives_zero_counts_and_no_medians():
    result = summary.summarize([], "now")

    assert result["total_runs"] == 0
    assert result["tally"]["auto"]["seconds_exposed"] == {
        "count": 0,
        "median": None,
        "fastest": None,
        "slowest": None,
    }
    assert result["recent"] == []
    assert result["last_scheduled_run_at"] is None


def test_median_fastest_and_slowest_come_from_the_rows():
    rows = [
        run(1, "auto", fixed=2000),
        run(2, "auto", fixed=4000),
        run(3, "auto", fixed=9000),
    ]

    exposed = summary.summarize(rows, "now")["tally"]["auto"]["seconds_exposed"]

    assert exposed == {"count": 3, "median": 4.0, "fastest": 2.0, "slowest": 9.0}


def test_trial_runs_stay_out_of_the_main_tally():
    rows = [run(1, "human", source="trial"), run(2, "human", source="expo")]

    result = summary.summarize(rows, "now")

    assert result["total_runs"] == 1
    assert result["tally"]["human"]["runs"] == 1
    assert result["trial"]["human"]["runs"] == 1
    assert result["runs_by_source"]["trial"] == 1


def test_timed_out_runs_are_counted_but_not_timed():
    rows = [
        run(1, "human", fixed=5000),
        run(2, "human", status="timed_out", fixed=None, closed_at_ms=200000),
    ]

    human = summary.summarize(rows, "now")["tally"]["human"]

    assert human["runs"] == 2
    assert human["timed_out"] == 1
    assert human["seconds_exposed"]["count"] == 1


def test_lock_rows_are_not_runs():
    rows = [{"pk": "LOCK#auto", "arm": "auto", "run_id": "x"}, run(1, "auto")]

    assert summary.summarize(rows, "now")["total_runs"] == 1


def test_recent_is_newest_first_and_holds_no_ids():
    rows = [run(1, "auto", opened=1000, fixed=3000), run(2, "auto", opened=9000, fixed=12000)]

    recent = summary.summarize(rows, "now")["recent"]

    assert [dot["seconds_exposed"] for dot in recent] == [3.0, 2.0]
    assert all("run_id" not in dot and "pk" not in dot for dot in recent)


def test_the_last_scheduled_run_is_reported():
    rows = [
        run(1, "auto", source="schedule", opened=1000),
        run(2, "auto", source="schedule", opened=5000),
        run(3, "auto", source="expo", opened=9000),
    ]

    assert summary.summarize(rows, "now")["last_scheduled_run_at"] == "t5000"
