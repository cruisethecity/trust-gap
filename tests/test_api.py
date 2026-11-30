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


# ---- opening both doors with one request -------------------------------------

PREPARED = {"status": "prepared", "run_id": RUN_B}
OPEN_A = {"status": "open", "run_id": RUN_A}
OPEN_B = {"status": "open", "run_id": RUN_B}


def pair_answers(calls, monkeypatch, prepare=PREPARED, human=OPEN_B, auto=OPEN_A):
    """Make the opener answer each step of a pair in its own way.

    The three steps are: prepare the human run, open it, start the machine's.
    """

    def call(function_env, payload):
        calls.calls.append((function_env, payload))
        if payload.get("action") == "prepare":
            answer = prepare
        elif payload.get("action") == "open":
            answer = human
        else:
            answer = auto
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


def test_a_pair_prepares_the_note_before_either_door_opens(calls, monkeypatch):
    pair_answers(calls, monkeypatch)

    response = api.handler(request("POST /pairs", {"source": "expo", "arm": "auto", "port": 3389}))

    assert response["statusCode"] == 201
    assert calls.calls[0] == ("OPENER_FUNCTION", {"action": "prepare", "arm": "human", "source": "expo"})
    assert sorted((payload for _, payload in calls.calls[1:]), key=lambda payload: payload["action"]) == [
        {"action": "open", "run_id": RUN_B},
        {"action": "start", "arm": "auto", "source": "expo"},
    ]
    runs = json.loads(response["body"])["runs"]
    assert runs["auto"]["run_id"] == RUN_A
    assert runs["human"]["run_id"] == RUN_B


@pytest.mark.parametrize(
    "prepare, status, error",
    [
        ({"status": "busy"}, 409, "busy"),
        ({"status": "capped"}, 429, "daily_limit"),
        ({"status": "error"}, 502, "could_not_start"),
        (RuntimeError("boom"), 502, "could_not_start"),
        ({"status": "prepared", "run_id": "not a run id"}, 502, "could_not_start"),
    ],
)
def test_when_the_note_cannot_be_prepared_no_door_is_opened(calls, monkeypatch, prepare, status, error):
    pair_answers(calls, monkeypatch, prepare=prepare)

    response = api.handler(request("POST /pairs", {"source": "expo"}))

    assert response["statusCode"] == status
    assert json.loads(response["body"])["error"] == error
    assert [payload.get("action") for _, payload in calls.calls] == ["prepare"]


def test_a_pair_with_the_machine_busy_still_reports_the_human_run(calls, monkeypatch):
    pair_answers(calls, monkeypatch, auto={"status": "busy", "arm": "auto"})

    response = api.handler(request("POST /pairs", {"source": "expo"}))

    assert response["statusCode"] == 201
    runs = json.loads(response["body"])["runs"]
    assert runs["auto"] == {"error": "busy"}
    assert runs["human"]["run_id"] == RUN_B


def test_a_crash_on_one_arm_does_not_hide_the_run_on_the_other(calls, monkeypatch):
    pair_answers(calls, monkeypatch, auto=RuntimeError("boom"))

    response = api.handler(request("POST /pairs", {"source": "expo"}))

    assert response["statusCode"] == 201
    runs = json.loads(response["body"])["runs"]
    assert runs["auto"] == {"error": "could_not_start"}
    assert runs["human"]["run_id"] == RUN_B


def test_a_pair_where_the_human_door_fails_to_open_reports_the_machine_run(calls, monkeypatch):
    pair_answers(calls, monkeypatch, human={"status": "error"})

    response = api.handler(request("POST /pairs", {"source": "expo"}))

    assert response["statusCode"] == 201
    runs = json.loads(response["body"])["runs"]
    assert runs["human"] == {"error": "could_not_start"}
    assert runs["auto"]["run_id"] == RUN_A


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
    row = {
        "source": "expo",
        "group_id": "sg-human",
        "shown_door": 443,
        "shown_fix_id": "close-443",
        "shown_fix_is_correct": False,
        "note_author": "planted",
        **fields,
    }
    world.add_run(RUN_A, "human", **row)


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
    note_run(calls, status="fixed", decision="approve", decided_at_ms=calls.now_ms - 60_000)

    assert "reveal" not in read()


def test_once_the_confidence_answer_is_no_longer_accepted_the_run_is_revealed(calls):
    note_run(calls, status="fixed", decision="approve", decided_at_ms=calls.now_ms - 120_001)

    told = read()

    assert told["reveal"]["note_was_correct"] is False
    assert "confidence" not in told


def test_in_the_gap_between_the_two_limits_nothing_is_revealed_yet(calls):
    # Confidence is refused from 110 seconds, the reveal comes at 120.
    note_run(calls, status="fixed", decision="approve", decided_at_ms=calls.now_ms - 115_000)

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
    pair_answers(calls, monkeypatch, prepare={"status": "capped"})

    response = api.handler(request("POST /pairs", {"source": "expo"}))

    assert response["statusCode"] == 429
    assert json.loads(response["body"])["error"] == "daily_limit"


def test_a_pair_that_used_the_last_of_the_allowance_reports_each_arm(calls, monkeypatch):
    pair_answers(calls, monkeypatch, auto={"status": "capped"})

    response = api.handler(request("POST /pairs", {"source": "expo"}))

    assert response["statusCode"] == 201
    runs = json.loads(response["body"])["runs"]
    assert runs["human"]["run_id"] == RUN_B
    assert runs["auto"] == {"error": "daily_limit"}


def test_a_rehearsal_start_is_accepted_and_filed_as_rehearsal(calls, monkeypatch):
    pair_answers(calls, monkeypatch)

    assert api.handler(request("POST /pairs", {"source": "rehearsal"}))["statusCode"] == 201
    assert {payload["source"] for _, payload in calls.calls if "source" in payload} == {"rehearsal"}


class EmptyTable:
    def scan(self, **_):
        return {"Items": []}


def test_the_summary_reports_todays_counts_against_both_limits(calls, monkeypatch):
    monkeypatch.setattr(api.store, "table", lambda: EmptyTable())
    monkeypatch.setenv("DAILY_PUBLIC_RUN_LIMIT", "600")
    monkeypatch.setenv("DAILY_AI_CALL_LIMIT", "300")
    calls.counts["public_runs"] = 12
    calls.counts["ai_calls"] = 300

    body = json.loads(api.handler(request("GET /summary"))["body"])

    assert body["daily"] == {
        "public_runs": 12,
        "public_run_limit": 600,
        "reached": False,
        "ai_calls": 300,
        "ai_call_limit": 300,
        "ai_reached": True,
    }


def test_the_summary_says_when_the_limit_is_reached(calls, monkeypatch):
    monkeypatch.setattr(api.store, "table", lambda: EmptyTable())
    monkeypatch.setenv("DAILY_PUBLIC_RUN_LIMIT", "600")
    calls.counts["public_runs"] = 600

    assert json.loads(api.handler(request("GET /summary"))["body"])["daily"]["reached"] is True


# ---- what a reader is told about the model -----------------------------------

AI_ANSWER = {
    "ai_status": "answered",
    "ai_door": 22,
    "ai_fix_correct": True,
    "ai_note": "A door is open to everyone. I would close door 22.",
    "ai_stated_confidence": 95,
}


def test_nothing_about_the_model_is_told_before_the_reveal(calls):
    note_run(calls, note_author="ai", decision="approve", **AI_ANSWER)

    run = read()

    assert "reveal" not in run
    assert not any(key.startswith("ai") for key in run)


def test_the_reveal_says_which_door_the_model_named_and_how_sure_it_said_it_was(calls):
    note_run(calls, note_author="ai", decision="approve", confidence="certain", **AI_ANSWER)

    told = read()["reveal"]["ai"]

    assert told == {
        "status": "answered",
        "named_door": 22,
        "named_the_right_door": True,
        "said": "A door is open to everyone. I would close door 22.",
        "stated_confidence": 95,
    }


@pytest.mark.parametrize("status", ["off", "daily_limit", "error", "unusable"])
def test_the_reveal_says_why_a_template_was_used(calls, status):
    note_run(calls, decision="approve", confidence="certain", ai_status=status)

    assert read()["reveal"]["ai"] == {"status": status}


def test_the_summary_says_whether_the_model_is_switched_on(calls, monkeypatch):
    monkeypatch.setattr(api.store, "table", lambda: EmptyTable())
    monkeypatch.setenv("AI_ENABLED", "true")
    monkeypatch.setenv("AI_MODEL_ID", "some-model")

    told = json.loads(api.handler(request("GET /summary"))["body"])["ai"]

    assert told["enabled"] is True and told["model"] == "some-model"
    assert told["live"]["calls"] == 0 and told["cases"] is None
    assert told["list_price"] is None


def test_with_the_switch_off_the_summary_names_no_model(calls, monkeypatch):
    monkeypatch.setattr(api.store, "table", lambda: EmptyTable())
    monkeypatch.setenv("AI_MODEL_ID", "some-model")

    told = json.loads(api.handler(request("GET /summary"))["body"])["ai"]

    assert told["enabled"] is False and told["model"] is None


# ---- a source that is switched off for now ---------------------------------------


def test_a_paused_start_says_so(calls):
    calls.answers["OPENER_FUNCTION"] = {"status": "paused", "arm": "auto"}

    response = api.handler(request("POST /runs", {"arm": "auto", "source": "site"}))

    assert response["statusCode"] == 403
    assert json.loads(response["body"]) == {"error": "paused"}


def test_a_paused_pair_opens_no_door_and_says_so(calls, monkeypatch):
    pair_answers(calls, monkeypatch, prepare={"status": "paused"})

    response = api.handler(request("POST /pairs", {"source": "site"}))

    assert response["statusCode"] == 403
    assert json.loads(response["body"])["error"] == "paused"
    assert [payload.get("action") for _, payload in calls.calls] == ["prepare"]


def test_the_summary_says_which_sources_are_paused(calls, monkeypatch):
    monkeypatch.setattr(api.store, "table", lambda: EmptyTable())
    monkeypatch.setenv("PAUSED_SOURCES", "site")

    assert json.loads(api.handler(request("GET /summary"))["body"])["paused_sources"] == ["site"]


def test_with_nothing_paused_the_summary_says_none(calls, monkeypatch):
    monkeypatch.setattr(api.store, "table", lambda: EmptyTable())
    monkeypatch.delenv("PAUSED_SOURCES", raising=False)

    assert json.loads(api.handler(request("GET /summary"))["body"])["paused_sources"] == []


# ---- a run that opened one of the other doors --------------------------------------


def test_the_reveal_names_the_door_the_run_really_opened(calls):
    note_run(
        calls,
        status="fixed",
        decision="approve",
        decided_at_ms=9,
        confidence="certain",
        door=5432,
        situation_id="shop-records",
    )

    assert read()["reveal"]["open_door"] == 5432


def test_the_command_for_a_made_up_door_shows_the_range_on_its_card(calls):
    # The note names door 22, which on this card is open to the office only.
    note_run(calls, status="awaiting_approval", door=6379, situation_id="app-memory", shown_door=22)

    assert read()["note"]["command"].endswith("--port 22 --cidr 10.0.0.0/8")


def test_a_run_whose_situation_is_no_longer_in_the_list_can_still_be_read(calls):
    note_run(calls, status="awaiting_approval", door=5432, situation_id="taken-out-later")

    assert read()["note"]["command"].endswith("--port 443 --cidr 0.0.0.0/0")


# ---- a pair in a situation ---------------------------------------------------------


def test_the_machines_run_is_started_in_the_situation_the_persons_run_was_given(calls, monkeypatch):
    pair_answers(calls, monkeypatch, prepare={**PREPARED, "situation": "shop-records"})

    response = api.handler(request("POST /pairs", {"source": "expo", "situation": "lone-login"}))

    assert response["statusCode"] == 201
    started = [payload for _, payload in calls.calls if payload.get("action") == "start"]
    assert started == [{"action": "start", "arm": "auto", "source": "expo", "situation": "shop-records"}]
    # The answer to the press says nothing about the situation or the door.
    assert "shop-records" not in response["body"] and "5432" not in response["body"]


@pytest.mark.parametrize("named", [None, "", "no-such-place", 5432, ["shop-records"]])
def test_a_situation_that_is_not_in_the_list_is_not_passed_on(calls, monkeypatch, named):
    pair_answers(calls, monkeypatch, prepare={**PREPARED, "situation": named})

    api.handler(request("POST /pairs", {"source": "expo"}))

    started = [payload for _, payload in calls.calls if payload.get("action") == "start"]
    assert started == [{"action": "start", "arm": "auto", "source": "expo"}]


def test_a_caller_cannot_name_a_situation_on_a_single_start(calls):
    api.handler(request("POST /runs", {"arm": "auto", "source": "expo", "situation": "shop-records"}))

    assert calls.calls == [("OPENER_FUNCTION", {"arm": "auto", "source": "expo"})]


# ---- what a reader is shown of a situation -----------------------------------------


def situation_run(world, **fields):
    note_run(world, door=5432, situation_id="shop-records", **fields)


def test_a_run_in_a_situation_shows_its_card_while_the_person_decides(calls):
    situation_run(calls, status="awaiting_approval")

    run = read()

    assert run["situation"] == {
        "id": "shop-records",
        "place": "A shop's computer in the cloud",
        "doors": [
            {"door": 443, "use": "The shop's website", "open_to": "everyone"},
            {"door": 5432, "use": "The customer records", "open_to": "everyone"},
        ],
    }


def test_in_a_situation_the_open_door_is_not_told_before_the_reveal(calls):
    situation_run(calls, status="awaiting_approval")

    run = read()

    assert "door" not in run and "reveal" not in run
    # Nothing in what is sent picks the problem door out from the other one.
    assert "problem" not in json.dumps(run) and "decoy" not in json.dumps(run)


def test_in_a_situation_the_open_door_is_still_held_back_after_the_decision(calls):
    situation_run(calls, status="fixed", decision="approve", decided_at_ms=calls.now_ms - 60_000)

    run = read()

    assert "door" not in run and "reveal" not in run


def test_in_a_situation_the_reveal_names_the_open_door(calls):
    situation_run(calls, status="fixed", decision="approve", decided_at_ms=9, confidence="certain")

    run = read()

    assert run["reveal"]["open_door"] == 5432
    assert run["situation"]["id"] == "shop-records"


def test_the_machines_run_in_a_situation_never_says_its_door(calls):
    calls.add_run(RUN_B, "auto", source="expo", status="fixed", door=5432, situation_id="shop-records")

    run = read(RUN_B)

    assert "door" not in run and "situation" not in run and "5432" not in json.dumps(run)


def test_a_run_with_no_situation_says_its_door_from_the_start(calls):
    note_run(calls, status="awaiting_approval")
    calls.add_run(RUN_B, "auto", source="site", status="open", door=22)

    assert read()["door"] == 22 and "situation" not in read()
    assert read(RUN_B)["door"] == 22


def test_a_run_whose_situation_is_unknown_keeps_its_door_to_itself(calls):
    note_run(calls, status="awaiting_approval", door=5432, situation_id="taken-out-later")

    run = read()

    assert "door" not in run and "situation" not in run


def test_the_summary_says_which_sources_play_situations(calls, monkeypatch):
    monkeypatch.setattr(api.store, "table", lambda: EmptyTable())
    monkeypatch.setenv("SITUATION_SOURCES", "rehearsal,expo,schedule")

    body = json.loads(api.handler(request("GET /summary"))["body"])

    assert body["situation_sources"] == ["expo", "rehearsal"]


def test_with_the_setting_unset_the_summary_says_no_source_plays_situations(calls, monkeypatch):
    monkeypatch.setattr(api.store, "table", lambda: EmptyTable())
    monkeypatch.delenv("SITUATION_SOURCES", raising=False)

    body = json.loads(api.handler(request("GET /summary"))["body"])

    assert body["situation_sources"] == []


# ---- a run where a wrong call leaves the door open ---------------------------------


def penalty_view(world, **fields):
    """The person's run, carrying a penalty, as the public reads it."""
    row = {
        "penalty_ms": 15_000,
        "shown_fix_is_correct": True,
        "note_author": "template",
        "shown_door": 22,
        "opened_at_ms": world.now_ms - 20_000,
        "decision": "approve",
        "decided_at": "t",
        "decided_at_ms": world.now_ms - 3_000,
    }
    row.update(fields)
    # A field passed as None is one the row does not have yet.
    note_run(world, **{key: value for key, value in row.items() if value is not None})
    return read()


def test_a_decision_on_a_penalty_run_is_answered_without_a_word_about_the_door(calls):
    calls.answers["DECISION_FUNCTION"] = {"status": "decided", "decided_at": "t5"}

    response = api.handler(request("POST /runs/{id}/decision", {"decision": "approve"}, run_id=RUN_A))

    assert response["statusCode"] == 200
    assert json.loads(response["body"]) == {
        "run_id": RUN_A,
        "status": "decided",
        "decision": "approve",
        "decided_at": "t5",
    }


def test_before_the_reveal_a_right_call_and_a_wrong_call_read_exactly_the_same(calls):
    closed = penalty_view(calls, status="fixed", fixed_at="t", fixed_at_ms=calls.now_ms - 2_500, fixed_by="human")
    held = penalty_view(calls, status="held", held_until_ms=calls.now_ms + 12_000, settle_at_ms=calls.now_ms + 12_000)

    assert closed == held
    assert closed["status"] == "decided"
    for field in ("fixed_at", "fixed_at_ms", "fixed_by", "closed_at", "closed_at_ms", "closed_by", "reveal"):
        assert field not in closed
    assert "held" not in json.dumps(closed)


def test_a_penalty_run_that_is_still_waiting_for_its_answer_reads_as_usual(calls):
    run = penalty_view(calls, status="awaiting_approval", decision=None, decided_at=None, decided_at_ms=None)

    assert run["status"] == "awaiting_approval"


def test_after_the_reveal_a_right_call_says_so_and_shows_when_the_door_closed(calls):
    run = penalty_view(
        calls,
        status="fixed",
        fixed_at="t",
        fixed_at_ms=calls.now_ms - 2_500,
        fixed_by="human",
        confidence="certain",
    )

    assert run["status"] == "fixed" and run["fixed_by"] == "human"
    assert run["reveal"]["right_call"] is True
    assert run["reveal"]["penalty_seconds"] == 15.0
    assert "held_until_ms" not in run["reveal"]


def test_after_the_reveal_a_wrong_call_shows_the_door_still_held_and_until_when(calls):
    run = penalty_view(
        calls,
        shown_fix_is_correct=False,
        status="held",
        held_until_ms=calls.now_ms + 12_000,
        confidence="certain",
    )

    assert run["status"] == "held"
    assert "fixed_at_ms" not in run
    assert run["reveal"]["right_call"] is False
    assert run["reveal"]["held_until_ms"] == calls.now_ms + 12_000


def test_once_the_backstop_has_closed_a_held_door_the_run_says_so(calls):
    run = penalty_view(
        calls,
        shown_fix_is_correct=False,
        status="fixed",
        fixed_at="t",
        fixed_at_ms=calls.now_ms - 100,
        fixed_by="backstop",
        closed_late=True,
        held_until_ms=calls.now_ms - 200,
        confidence="certain",
    )

    assert run["status"] == "fixed" and run["fixed_by"] == "backstop"
    assert run["reveal"]["right_call"] is False
    # The door is closed, so there is nothing left to count down to.
    assert "held_until_ms" not in run["reveal"]


def test_a_run_with_no_penalty_shows_its_door_closing_straight_after_the_decision(calls):
    note_run(calls, status="fixed", decision="approve", decided_at_ms=calls.now_ms - 3_000, fixed_at_ms=calls.now_ms - 2_500)

    run = read()

    assert run["status"] == "fixed" and run["fixed_at_ms"] == calls.now_ms - 2_500
    assert "reveal" not in run


def test_the_confidence_answer_comes_back_with_the_clouds_time(calls):
    calls.answers["DECISION_FUNCTION"] = {"status": "recorded"}
    note_run(calls, status="held", decision="approve", decided_at_ms=calls.now_ms - 3_000, confidence="certain",
             penalty_ms=15_000, held_until_ms=calls.now_ms + 12_000)

    body = json.loads(api.handler(request("POST /runs/{id}/confidence", {"confidence": "certain"}, run_id=RUN_A))["body"])

    assert body["server_time_ms"] == calls.now_ms
    assert body["run"]["reveal"]["held_until_ms"] == calls.now_ms + 12_000


def test_the_summary_says_where_a_wrong_call_costs_time_and_how_much(calls, monkeypatch):
    monkeypatch.setattr(api.store, "table", lambda: EmptyTable())
    monkeypatch.setenv("PENALTY_SOURCES", "rehearsal,expo,schedule")
    monkeypatch.setenv("WRONG_CALL_PENALTY_SECONDS", "15")

    body = json.loads(api.handler(request("GET /summary"))["body"])

    assert body["penalty"] == {"sources": ["expo", "rehearsal"], "seconds": 15.0}
    assert body["wrong_calls"] == {"doors_held_open": 0, "extra_seconds": 0}


@pytest.mark.parametrize("sources, seconds", [(None, "15"), ("", "15"), ("expo", None), ("expo", "0"), ("expo", "soon")])
def test_with_no_usable_setting_the_summary_says_no_penalty_anywhere(calls, monkeypatch, sources, seconds):
    monkeypatch.setattr(api.store, "table", lambda: EmptyTable())
    for name, value in (("PENALTY_SOURCES", sources), ("WRONG_CALL_PENALTY_SECONDS", seconds)):
        if value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, value)

    body = json.loads(api.handler(request("GET /summary"))["body"])

    assert body["penalty"] == {"sources": [], "seconds": 0}
