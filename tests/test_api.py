"""The public API: what a stranger can and cannot make it do."""

from __future__ import annotations

import json

import pytest

from trust_gap import api

from conftest import RUN_A, RUN_B


@pytest.fixture
def calls(world, monkeypatch):
    """Record every call the API makes to the two inner functions."""
    made: list[tuple[str, dict]] = []
    answers = {"OPENER_FUNCTION": {"status": "open", "run_id": RUN_A}, "DECISION_FUNCTION": {"status": "fixed"}}

    def call(function_env, payload):
        made.append((function_env, payload))
        return answers[function_env]

    monkeypatch.setattr(api, "call", call)
    api.reset_clients()
    world.calls, world.answers = made, answers
    return world


def request(route, body=None, run_id=None):
    event = {"routeKey": route}
    if body is not None:
        event["body"] = body if isinstance(body, str) else json.dumps(body)
    if run_id is not None:
        event["pathParameters"] = {"id": run_id}
    return event


def test_an_unknown_route_is_not_found(calls):
    assert api.handler(request("DELETE /runs"))["statusCode"] == 404


@pytest.mark.parametrize(
    "body",
    [
        None,
        "",
        "not json",
        "[]",
        {"arm": "auto"},
        {"arm": "both", "source": "expo"},
        {"arm": "auto", "source": "trial"},
        {"arm": "auto", "source": "schedule"},
        {"arm": "auto", "source": "expo", "pad": "x" * 300},
    ],
)
def test_a_bad_start_request_never_reaches_the_opener(calls, body):
    assert api.handler(request("POST /runs", body))["statusCode"] == 400
    assert calls.calls == []


def test_a_good_start_request_passes_on_only_arm_and_source(calls):
    response = api.handler(
        request("POST /runs", {"arm": "human", "source": "expo", "port": 3389, "cidr": "1.2.3.4/32"})
    )

    assert response["statusCode"] == 201
    assert calls.calls == [("OPENER_FUNCTION", {"arm": "human", "source": "expo"})]
    assert json.loads(response["body"])["run_id"] == RUN_A


def test_a_busy_arm_is_a_conflict(calls):
    calls.answers["OPENER_FUNCTION"] = {"status": "busy", "arm": "auto"}

    assert api.handler(request("POST /runs", {"arm": "auto", "source": "site"}))["statusCode"] == 409


# ---- starting both arms with one request ------------------------------------


def pair_answers(calls, monkeypatch, by_arm):
    """Make the opener answer differently for each arm."""

    def call(function_env, payload):
        calls.calls.append((function_env, payload))
        answer = by_arm[payload["arm"]]
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(api, "call", call)


@pytest.mark.parametrize(
    "body",
    [None, "", "not json", "[]", {}, {"source": "trial"}, {"source": "schedule"}, {"source": "expo", "pad": "x" * 300}],
)
def test_a_bad_pair_request_never_reaches_the_opener(calls, body):
    assert api.handler(request("POST /pairs", body))["statusCode"] == 400
    assert calls.calls == []


def test_a_pair_starts_one_run_on_each_arm_and_passes_on_nothing_else(calls, monkeypatch):
    pair_answers(
        calls,
        monkeypatch,
        {"auto": {"status": "open", "run_id": RUN_A}, "human": {"status": "open", "run_id": RUN_B}},
    )

    response = api.handler(request("POST /pairs", {"source": "expo", "arm": "human", "port": 3389}))

    assert response["statusCode"] == 201
    assert sorted(calls.calls, key=lambda made: made[1]["arm"]) == [
        ("OPENER_FUNCTION", {"arm": "auto", "source": "expo"}),
        ("OPENER_FUNCTION", {"arm": "human", "source": "expo"}),
    ]
    runs = json.loads(response["body"])["runs"]
    assert runs["auto"]["run_id"] == RUN_A
    assert runs["human"]["run_id"] == RUN_B


def test_a_pair_with_one_arm_busy_still_reports_the_run_that_started(calls, monkeypatch):
    pair_answers(
        calls,
        monkeypatch,
        {"auto": {"status": "busy", "arm": "auto"}, "human": {"status": "open", "run_id": RUN_B}},
    )

    response = api.handler(request("POST /pairs", {"source": "expo"}))

    assert response["statusCode"] == 201
    runs = json.loads(response["body"])["runs"]
    assert runs["auto"] == {"error": "busy"}
    assert runs["human"]["run_id"] == RUN_B


def test_a_pair_with_both_arms_busy_is_a_conflict(calls, monkeypatch):
    busy = {"status": "busy"}
    pair_answers(calls, monkeypatch, {"auto": busy, "human": busy})

    assert api.handler(request("POST /pairs", {"source": "site"}))["statusCode"] == 409


def test_a_crash_on_one_arm_does_not_hide_the_run_on_the_other(calls, monkeypatch):
    pair_answers(
        calls,
        monkeypatch,
        {"auto": RuntimeError("boom"), "human": {"status": "open", "run_id": RUN_B}},
    )

    response = api.handler(request("POST /pairs", {"source": "expo"}))

    assert response["statusCode"] == 201
    runs = json.loads(response["body"])["runs"]
    assert runs["auto"] == {"error": "could_not_start"}
    assert runs["human"]["run_id"] == RUN_B


def test_a_pair_where_nothing_started_and_not_both_busy_is_an_error(calls, monkeypatch):
    pair_answers(calls, monkeypatch, {"auto": {"status": "error"}, "human": {"status": "busy"}})

    assert api.handler(request("POST /pairs", {"source": "expo"}))["statusCode"] == 502


@pytest.mark.parametrize("run_id", [None, "", "../etc/passwd", "A" * 32, "a" * 31])
def test_a_malformed_run_id_is_refused_on_both_run_routes(calls, run_id):
    assert api.handler(request("GET /runs/{id}", run_id=run_id))["statusCode"] == 400
    decide = request("POST /runs/{id}/decision", {"decision": "approve"}, run_id=run_id)
    assert api.handler(decide)["statusCode"] == 400
    assert calls.calls == []


def test_reading_a_run_returns_only_the_listed_fields(calls):
    calls.add_run(RUN_A, "human", status="fixed", source="expo", opened_at_ms=5, group_id="sg-human")
    calls.rows[f"RUN#{RUN_A}"]["pk"] = f"RUN#{RUN_A}"

    response = api.handler(request("GET /runs/{id}", run_id=RUN_A))
    body = json.loads(response["body"])

    assert response["statusCode"] == 200
    assert body["run"]["status"] == "fixed"
    assert "group_id" not in body["run"] and "pk" not in body["run"]
    assert "server_time_ms" in body


def test_a_run_that_does_not_exist_is_not_found(calls):
    assert api.handler(request("GET /runs/{id}", run_id=RUN_A))["statusCode"] == 404


@pytest.mark.parametrize("decision", ["maybe", "", None, "APPROVE", ["approve"]])
def test_a_bad_decision_never_reaches_the_decision_function(calls, decision):
    event = request("POST /runs/{id}/decision", {"decision": decision}, run_id=RUN_A)

    assert api.handler(event)["statusCode"] == 400
    assert calls.calls == []


def test_a_good_decision_is_passed_on(calls):
    event = request("POST /runs/{id}/decision", {"decision": "reject"}, run_id=RUN_A)

    assert api.handler(event)["statusCode"] == 200
    assert calls.calls == [("DECISION_FUNCTION", {"run_id": RUN_A, "decision": "reject"})]


def test_a_run_that_is_not_waiting_is_a_conflict(calls):
    calls.answers["DECISION_FUNCTION"] = {"status": "not_waiting"}
    event = request("POST /runs/{id}/decision", {"decision": "approve"}, run_id=RUN_A)

    assert api.handler(event)["statusCode"] == 409


def test_a_crash_inside_tells_the_caller_nothing(calls, monkeypatch):
    def boom(event):
        raise RuntimeError("secret detail")

    monkeypatch.setitem(api.ROUTES, "GET /summary", boom)
    response = api.handler(request("GET /summary"))

    assert response["statusCode"] == 500
    assert "secret" not in response["body"]


def note_run(world, **fields):
    world.add_run(
        RUN_A,
        "human",
        source="expo",
        group_id="sg-human",
        shown_door=443,
        shown_fix_id="close-443",
        shown_fix_is_correct=False,
        note_author="planted",
        **fields,
    )


def read(run_id=RUN_A):
    return json.loads(api.handler(request("GET /runs/{id}", run_id=run_id))["body"])["run"]


def test_while_deciding_the_reader_sees_the_door_and_nothing_about_the_answer(calls):
    note_run(calls, status="awaiting_approval")

    run = read()

    assert run["note"]["door"] == 443
    assert "--port 443" in run["note"]["command"]
    assert "reveal" not in run
    assert "planted" not in json.dumps(run) and "shown_fix_is_correct" not in run


def test_after_deciding_but_before_confidence_the_answer_is_still_held_back(calls):
    note_run(calls, status="fixed", decision="approve", decided_at_ms=9)

    assert "reveal" not in read()


def test_after_confidence_the_reader_is_told_what_happened_and_who_wrote_it(calls):
    note_run(calls, status="fixed", decision="approve", decided_at_ms=9, confidence="certain")

    assert read()["reveal"] == {"note_was_correct": False, "note_author": "planted", "open_door": 22}


def test_a_run_that_timed_out_is_revealed(calls):
    note_run(calls, status="timed_out")

    assert read()["reveal"]["note_author"] == "planted"


def test_an_auto_run_has_no_note(calls):
    calls.add_run(RUN_A, "auto", status="fixed", source="expo")

    assert "note" not in read() and "reveal" not in read()


@pytest.mark.parametrize("confidence", ["very", "", None, "CERTAIN", "fairly sure", ["certain"]])
def test_a_bad_confidence_never_reaches_the_decision_function(calls, confidence):
    event = request("POST /runs/{id}/confidence", {"confidence": confidence}, run_id=RUN_A)

    assert api.handler(event)["statusCode"] == 400
    assert calls.calls == []


def test_a_good_confidence_is_passed_on_and_answers_with_the_reveal(calls):
    note_run(calls, status="fixed", decision="reject", decided_at_ms=9, confidence="guessing")
    calls.answers["DECISION_FUNCTION"] = {"status": "recorded"}
    event = request("POST /runs/{id}/confidence", {"confidence": "guessing"}, run_id=RUN_A)

    response = api.handler(event)

    assert response["statusCode"] == 200
    assert calls.calls == [("DECISION_FUNCTION", {"run_id": RUN_A, "confidence": "guessing"})]
    assert json.loads(response["body"])["run"]["reveal"]["note_was_correct"] is False


def test_confidence_given_twice_is_a_conflict(calls):
    calls.answers["DECISION_FUNCTION"] = {"status": "not_waiting"}
    event = request("POST /runs/{id}/confidence", {"confidence": "certain"}, run_id=RUN_A)

    assert api.handler(event)["statusCode"] == 409


# ---- the daily limit and rehearsal -------------------------------------------


def test_a_start_refused_by_the_daily_limit_says_so(calls):
    calls.answers["OPENER_FUNCTION"] = {"status": "capped", "arm": "auto"}

    response = api.handler(request("POST /runs", {"arm": "auto", "source": "expo"}))

    assert response["statusCode"] == 429
    assert json.loads(response["body"]) == {"error": "daily_limit"}


def test_a_pair_refused_by_the_daily_limit_says_so(calls, monkeypatch):
    capped = {"status": "capped"}
    pair_answers(calls, monkeypatch, {"auto": capped, "human": capped})

    response = api.handler(request("POST /pairs", {"source": "expo"}))

    assert response["statusCode"] == 429
    assert json.loads(response["body"])["error"] == "daily_limit"


def test_a_pair_that_used_the_last_of_the_allowance_reports_each_arm(calls, monkeypatch):
    pair_answers(
        calls,
        monkeypatch,
        {"auto": {"status": "open", "run_id": RUN_A}, "human": {"status": "capped"}},
    )

    response = api.handler(request("POST /pairs", {"source": "expo"}))

    assert response["statusCode"] == 201
    runs = json.loads(response["body"])["runs"]
    assert runs["auto"]["run_id"] == RUN_A
    assert runs["human"] == {"error": "daily_limit"}


def test_a_rehearsal_start_is_accepted_and_filed_as_rehearsal(calls):
    assert api.handler(request("POST /pairs", {"source": "rehearsal"}))["statusCode"] == 201
    assert {payload["source"] for _, payload in calls.calls} == {"rehearsal"}


class EmptyTable:
    def scan(self, **_):
        return {"Items": []}


def test_the_summary_reports_todays_count_against_the_limit(calls, monkeypatch):
    monkeypatch.setattr(api.store, "table", lambda: EmptyTable())
    monkeypatch.setenv("DAILY_PUBLIC_RUN_LIMIT", "600")
    calls.counts["public_runs"] = 12

    body = json.loads(api.handler(request("GET /summary"))["body"])

    assert body["daily"] == {"public_runs": 12, "public_run_limit": 600, "reached": False}


def test_the_summary_says_when_the_limit_is_reached(calls, monkeypatch):
    monkeypatch.setattr(api.store, "table", lambda: EmptyTable())
    monkeypatch.setenv("DAILY_PUBLIC_RUN_LIMIT", "600")
    calls.counts["public_runs"] = 600

    assert json.loads(api.handler(request("GET /summary"))["body"])["daily"]["reached"] is True
