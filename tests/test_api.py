"""The public API: what a stranger can and cannot make it do."""

from __future__ import annotations

import json

import pytest

from trust_gap import api

from conftest import RUN_A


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
