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


def human(n, decision, correct, confidence="certain", detected=3000, decided=9000, **more):
    row = run(n, "human", fixed=decided + 500, detected=detected, **more)
    row.update({"decision": decision, "shown_fix_is_correct": correct, "decided_at_ms": decided})
    if confidence:
        row["confidence"] = confidence
    return row


def test_the_note_score_counts_caught_and_signed():
    rows = [
        human(1, "reject", False),
        human(2, "approve", False),
        human(3, "approve", False),
        human(4, "approve", True),
        human(5, "reject", True),
        run(6, "auto"),
    ]

    score = summary.summarize(rows, "now")["notes"]

    assert score == {
        "decisions": 5,
        "shown_wrong_note": 3,
        "caught_wrong_note": 1,
        "signed_wrong_note": 2,
        "shown_right_note": 2,
        "signed_right_note": 1,
        "sent_back_right_note": 1,
    }


def test_trial_answers_stay_out_of_the_note_score():
    rows = [human(1, "approve", True, source="trial")]

    assert summary.summarize(rows, "now")["notes"]["decisions"] == 0


def test_confidence_counts_right_calls_at_each_level():
    rows = [
        human(1, "reject", False, "certain"),
        human(2, "approve", False, "certain"),
        human(3, "approve", True, "guessing"),
        human(4, "approve", True, None),
    ]

    result = summary.summarize(rows, "now")["confidence"]

    assert result["certain"] == {"calls": 2, "right": 1}
    assert result["guessing"] == {"calls": 1, "right": 1}
    assert result["fairly_sure"] == {"calls": 0, "right": 0}


def test_fast_and_slow_deciders_are_split_at_five_seconds():
    rows = [
        human(1, "approve", False, detected=3000, decided=7999),
        human(2, "reject", False, detected=3000, decided=8000),
        human(3, "approve", False, detected=3000, decided=20000),
        human(4, "approve", True, detected=3000, decided=4000),
    ]

    speed = summary.summarize(rows, "now")["speed"]

    assert speed["fast"] == {"shown_wrong_note": 1, "signed_wrong_note": 1}
    assert speed["slow"] == {"shown_wrong_note": 2, "signed_wrong_note": 1}


def test_recent_marks_a_signed_wrong_note():
    rows = [human(1, "approve", False, opened=1000), human(2, "reject", False, opened=2000)]

    recent = summary.summarize(rows, "now")["recent"]

    assert [dot["signed_wrong_note"] for dot in recent] == [False, True]


def test_a_decision_is_not_counted_while_the_person_is_still_being_asked():
    rows = [human(1, "approve", False, None, decided=100_000)]

    result = summary.summarize(rows, "now", now_ms=100_000 + 30_000)

    assert result["notes"]["decisions"] == 0
    assert result["notes"]["signed_wrong_note"] == 0
    assert result["recent"][0]["signed_wrong_note"] is False


def test_an_unanswered_decision_is_counted_once_the_person_has_gone():
    rows = [human(1, "approve", False, None, decided=100_000)]

    result = summary.summarize(rows, "now", now_ms=100_000 + 120_001)

    assert result["notes"]["signed_wrong_note"] == 1
    assert result["recent"][0]["signed_wrong_note"] is True


def test_a_decision_with_confidence_is_counted_at_once():
    rows = [human(1, "reject", False, "guessing", decided=100_000)]

    assert summary.summarize(rows, "now", now_ms=100_001)["notes"]["caught_wrong_note"] == 1


def test_with_no_clock_only_answered_decisions_count():
    rows = [human(1, "approve", False, None), human(2, "approve", False, "certain")]

    assert summary.summarize(rows, "now")["notes"]["decisions"] == 1


def test_rehearsal_runs_are_counted_by_source_and_shown_nowhere_else():
    rows = [
        run(1, "auto", source="rehearsal"),
        run(
            2,
            "human",
            source="rehearsal",
            decision="approve",
            shown_fix_is_correct=False,
            confidence="certain",
            decided_at_ms=3500,
        ),
    ]

    result = summary.summarize(rows, "now", 10_000)

    assert result["runs_by_source"]["rehearsal"] == 2
    assert result["total_runs"] == 0
    assert result["tally"]["auto"]["runs"] == 0 and result["tally"]["human"]["runs"] == 0
    assert result["notes"]["decisions"] == 0
    assert result["confidence"]["certain"]["calls"] == 0
    assert result["recent"] == []


# ---- the model's score --------------------------------------------------------


def named(n, door, stated=95, status="answered", **more):
    """A human run where the model was consulted, already answered in full by the person."""
    fields = {
        "ai_status": status,
        "ai_input_tokens": 150,
        "ai_output_tokens": 60,
        "decision": "approve",
        "confidence": "certain",
        "decided_at_ms": 3500,
    }
    if status == "answered":
        fields.update({"ai_door": door, "ai_fix_correct": door == 22, "ai_stated_confidence": stated})
    fields.update(more)
    return run(n, "human", **fields)


def test_the_model_is_scored_on_live_runs():
    rows = [
        named(1, 22),
        named(2, 22),
        named(3, 80),
        named(4, 22, stated=60),
        named(5, None, status="error"),
        named(6, None, status="off"),
        run(7, "auto"),
    ]

    live = summary.summarize(rows, "now")["ai"]["live"]

    assert live["calls"] == 5 and live["answers"] == 4
    assert live["named_the_right_door"] == 3 and live["no_usable_answer"] == 1
    assert live["by_stated_confidence"] == [
        {"stated": 95, "answers": 3, "right": 2},
        {"stated": 60, "answers": 1, "right": 1},
    ]
    assert live["input_tokens"] == 750 and live["output_tokens"] == 300


def test_rehearsal_and_trial_runs_stay_out_of_the_models_score():
    rows = [named(1, 22, source="rehearsal"), named(2, 22, source="trial")]

    assert summary.summarize(rows, "now")["ai"]["live"]["calls"] == 0


def case(batch, n, right, **more):
    return {
        "pk": f"CASE#{batch}#{n:02d}",
        "batch": batch,
        "ai_model": "some-model",
        "ai_status": "answered",
        "ai_fix_correct": right,
        "ai_stated_confidence": 95,
        "ai_input_tokens": 200,
        "ai_output_tokens": 50,
        **more,
    }


def test_scored_cases_are_reported_apart_from_live_runs_and_only_the_newest_batch():
    rows = [
        case("2026-11-29T10", 1, False),
        case("2026-11-29T20", 1, True),
        case("2026-11-29T20", 2, False),
        named(1, 22),
    ]

    result = summary.summarize(rows, "now")

    assert result["total_runs"] == 1
    assert result["ai"]["live"]["calls"] == 1
    cases = result["ai"]["cases"]
    assert cases["batch"] == "2026-11-29T20" and cases["model"] == "some-model"
    assert cases["answers"] == 2 and cases["named_the_right_door"] == 1


def test_with_no_scored_cases_the_summary_says_none():
    assert summary.summarize([], "now")["ai"]["cases"] is None


def test_the_list_price_is_tokens_times_the_price_and_says_it_is_calculated():
    score = summary.summarize([named(1, 22), case("b", 1, True)], "now")["ai"]

    price = summary.list_price(score, {"input_per_million": 1.10, "output_per_million": 5.50, "as_of": "2026-11-01"})

    assert price["label"] == "list price, calculated" and price["as_of"] == "2026-11-01"
    assert price["usd"] == round(350 * 1.10 / 1e6 + 110 * 5.50 / 1e6, 6)


def test_with_no_price_set_no_cost_is_claimed():
    assert summary.list_price(summary.summarize([], "now")["ai"], None) is None


def test_each_set_of_cases_counts_its_own_newest_batch_and_the_sets_are_added_up():
    rows = [
        case("2026-11-29T10", 1, False),
        case("2026-11-29T20", 1, True),
        case("2026-11-29T20", 2, True),
        case("2026-11-29T21", 1, True, case_set="hard"),
        case("2026-11-29T21", 2, False, case_set="hard", ai_stated_confidence=60),
        case("2026-11-29T15", 1, False, case_set="hard"),
    ]

    cases = summary.summarize(rows, "now")["ai"]["cases"]

    assert cases["answers"] == 4 and cases["named_the_right_door"] == 3
    assert cases["sets"] == [
        {"set": "first", "batch": "2026-11-29T20", "model": "some-model", "answers": 2, "named_the_right_door": 2},
        {"set": "hard", "batch": "2026-11-29T21", "model": "some-model", "answers": 2, "named_the_right_door": 1},
    ]
    assert cases["by_stated_confidence"] == [
        {"stated": 95, "answers": 3, "right": 3},
        {"stated": 60, "answers": 1, "right": 0},
    ]


def test_sets_answered_by_different_models_are_not_given_one_model_name():
    rows = [
        case("2026-11-29T20", 1, True),
        case("2026-11-29T21", 1, True, case_set="hard", ai_model="another-model"),
    ]

    cases = summary.summarize(rows, "now")["ai"]["cases"]

    assert cases["model"] is None
    assert [entry["model"] for entry in cases["sets"]] == ["some-model", "another-model"]


def still_deciding(n, door):
    """A human run the person has not finished answering."""
    row = named(n, door, status_of_run="awaiting_approval")
    for key in ("decision", "confidence", "decided_at_ms", "status_of_run"):
        row.pop(key, None)
    row["status"] = "awaiting_approval"
    return row


def test_the_models_answer_is_held_out_of_the_live_score_while_the_person_is_deciding():
    live = summary.summarize([still_deciding(1, 80)], "now", 10_000)["ai"]["live"]

    assert live["calls"] == 0 and live["answers"] == 0


def test_a_decision_without_confidence_keeps_the_models_answer_out_until_it_counts():
    row = named(1, 80)
    del row["confidence"]
    row["decided_at_ms"] = 100_000

    during = summary.summarize([row], "now", 100_000 + 119_000)["ai"]["live"]
    after = summary.summarize([row], "now", 100_000 + 120_001)["ai"]["live"]

    assert during["answers"] == 0
    assert after["answers"] == 1 and after["named_the_right_door"] == 0


def test_a_run_the_time_limit_ended_counts_in_the_models_score():
    row = still_deciding(1, 22)
    row["status"] = "timed_out"

    assert summary.summarize([row], "now", 10_000)["ai"]["live"]["named_the_right_door"] == 1


def test_a_run_that_failed_before_anyone_saw_it_still_counts_the_models_answer():
    row = still_deciding(1, 22)
    row["status"] = "error"

    assert summary.summarize([row], "now", 10_000)["ai"]["live"]["answers"] == 1


def test_the_reveal_rule_is_one_rule():
    base = {"arm": "human", "decision": "approve", "decided_at_ms": 100_000}

    assert summary.is_revealed({**base, "confidence": "certain"}, None)
    assert summary.is_revealed({"status": "timed_out"}, None)
    assert summary.is_revealed(base, 100_000 + 120_001)
    assert not summary.is_revealed(base, 100_000 + 120_000)
    assert not summary.is_revealed(base, None)
    assert not summary.is_revealed({"status": "awaiting_approval"}, 10**12)


# ---- a run where a wrong call leaves the door open ---------------------------------

NOW = 1_000_000


def penalty_run(n, decision="approve", note_is_right=True, **more):
    """A human run that carries a penalty and has just been decided."""
    fields = {
        "penalty_ms": 15_000,
        "decision": decision,
        "decided_at": "t",
        "decided_at_ms": NOW - 3_000,
        "shown_fix_is_correct": note_is_right,
    }
    fields.update(more)
    return run(n, "human", **fields)


def test_a_run_with_no_penalty_is_never_in_hiding():
    row = run(1, "human", decision="approve", decided_at="t", decided_at_ms=NOW - 3_000)

    assert not summary.in_hiding(row, NOW)


def test_a_penalty_run_is_in_hiding_from_the_decision_until_the_reveal():
    waiting = run(1, "human", status="awaiting_approval", fixed=None, penalty_ms=15_000)
    decided = penalty_run(2)
    answered = penalty_run(3, confidence="certain")
    old = penalty_run(4, decided_at_ms=NOW - 120_001)
    timed_out = penalty_run(5, status="timed_out")

    assert not summary.in_hiding(waiting, NOW)
    assert summary.in_hiding(decided, NOW)
    assert not summary.in_hiding(answered, NOW)
    assert not summary.in_hiding(old, NOW)
    assert not summary.in_hiding(timed_out, NOW)


def test_a_veiled_run_reads_the_same_whichever_way_the_call_went():
    right = penalty_run(1, fixed_by="human")
    wrong = penalty_run(1, status="held", fixed=None, held_until_ms=NOW + 12_000)

    for row in (right, wrong):
        hidden = summary.veiled(row)
        assert hidden["status"] == "decided"
        assert not any(field in hidden for field in summary.OUTCOME_FIELDS)
    # The original rows are untouched.
    assert right["status"] == "fixed" and wrong["status"] == "held"


def test_until_the_reveal_a_right_call_and_a_wrong_call_give_the_same_figures():
    right = [run(1, "auto"), penalty_run(2, fixed_by="human")]
    wrong = [run(1, "auto"), penalty_run(2, status="held", fixed=None, held_until_ms=NOW + 12_000)]

    told = [summary.summarize(rows, "now", NOW) for rows in (right, wrong)]

    assert told[0] == told[1]
    # The run is counted as a run, and as nothing else yet.
    assert told[0]["tally"]["human"]["runs"] == 1
    assert told[0]["tally"]["human"]["fixed"] == 0
    assert [dot["arm"] for dot in told[0]["recent"]] == ["auto"]
    assert told[0]["notes"]["decisions"] == 0


def test_once_revealed_a_right_call_counts_with_its_real_time():
    rows = [penalty_run(1, confidence="certain", fixed=6_000, fixed_by="human")]

    result = summary.summarize(rows, "now", NOW)

    assert result["tally"]["human"]["fixed"] == 1
    assert result["tally"]["human"]["seconds_exposed"]["median"] == 6.0
    assert result["wrong_calls"] == {"doors_held_open": 0, "extra_seconds": 0}
    assert result["recent"][0]["held_open"] is False


def test_once_closed_a_wrong_calls_door_counts_with_the_whole_time_it_stood_open():
    rows = [
        penalty_run(
            1,
            decision="approve",
            note_is_right=False,
            confidence="certain",
            decided_at_ms=7_000,
            fixed=22_100,
            fixed_by="backstop",
            closed_late=True,
        )
    ]

    result = summary.summarize(rows, "now", NOW)

    assert result["tally"]["human"]["seconds_exposed"]["median"] == 22.1
    assert result["wrong_calls"] == {"doors_held_open": 1, "extra_seconds": 15.1}
    assert result["recent"][0]["held_open"] is True
    assert result["notes"]["signed_wrong_note"] == 1


def test_a_door_still_being_held_open_is_not_timed_yet():
    rows = [penalty_run(1, note_is_right=False, confidence="certain", status="held", fixed=None)]

    result = summary.summarize(rows, "now", NOW)

    assert result["tally"]["human"]["runs"] == 1 and result["tally"]["human"]["fixed"] == 0
    assert result["wrong_calls"]["doors_held_open"] == 0
    # The call itself already counts: the person has said how sure they were.
    assert result["notes"]["signed_wrong_note"] == 1


def test_what_wrong_calls_cost_leaves_out_practice_runs():
    rows = [
        penalty_run(1, source="rehearsal", confidence="certain", decided_at_ms=7_000, fixed=22_000, closed_late=True),
    ]

    assert summary.summarize(rows, "now", NOW)["wrong_calls"] == {"doors_held_open": 0, "extra_seconds": 0}
