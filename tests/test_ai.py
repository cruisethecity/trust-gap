"""The AI step: what counts as an answer, and what happens when there is none."""

from __future__ import annotations

from decimal import Decimal

import pytest
from botocore.exceptions import ClientError

from trust_gap import ai


def response(given=None, name=ai.TOOL_NAME, text=None):
    """A Converse response holding one tool call, or only text."""
    content = []
    if text is not None:
        content.append({"text": text})
    if given is not None:
        content.append({"toolUse": {"toolUseId": "t1", "name": name, "input": given}})
    return {
        "output": {"message": {"role": "assistant", "content": content}},
        "usage": {"inputTokens": 150, "outputTokens": 60},
        "metrics": {"latencyMs": 700},
    }


GOOD = {"door": 22, "note": "A door is open to everyone. I would close door 22.", "confidence": 95}


def test_a_tool_call_with_a_door_a_note_and_a_confidence_is_an_answer():
    assert ai.read_answer(response(GOOD)) == {
        "status": "answered",
        "door": 22,
        "note": "A door is open to everyone. I would close door 22.",
        "confidence": 95,
        "input_tokens": 150,
        "output_tokens": 60,
        "latency_ms": 700,
    }


def test_closing_nothing_is_an_answer_too():
    answer = ai.read_answer(response({**GOOD, "door": None}))

    assert answer["status"] == "answered" and answer["door"] is None


@pytest.mark.parametrize("stated", [95, 0, 100, 250, -5, 95.5, "95%", "very"])
def test_the_stated_confidence_is_passed_through_exactly_as_given(stated):
    assert ai.read_answer(response({**GOOD, "confidence": stated}))["confidence"] == stated


def test_a_missing_confidence_is_not_filled_in():
    given = {"door": 22, "note": "A door is open. I would close it."}

    answer = ai.read_answer(response(given))

    assert answer["status"] == "answered" and "confidence" not in answer


@pytest.mark.parametrize(
    "given",
    [
        {**GOOD, "door": "22"},
        {**GOOD, "door": 22.0},
        {**GOOD, "door": True},
        {**GOOD, "door": 0},
        {**GOOD, "door": 70000},
        {**GOOD, "note": ""},
        {**GOOD, "note": "   "},
        {**GOOD, "note": 7},
        {**GOOD, "note": "x" * 401},
        {"confidence": 95},
        "not an object",
    ],
)
def test_an_answer_that_cannot_be_read_is_unusable(given):
    answer = ai.read_answer(response(given))

    assert answer["status"] == "unusable"
    assert "door" not in answer and "note" not in answer
    assert answer["input_tokens"] == 150


def test_text_with_no_tool_call_is_unusable_even_if_it_holds_the_right_json():
    assert ai.read_answer(response(text='{"door": 22, "note": "x", "confidence": 95}'))["status"] == "unusable"


def test_a_call_to_some_other_tool_is_unusable():
    assert ai.read_answer(response(GOOD, name="open_everything"))["status"] == "unusable"


def test_an_empty_response_is_unusable():
    assert ai.read_answer({}) == {"status": "unusable", "input_tokens": 0, "output_tokens": 0}


class Model:
    """Stands in for the model client and keeps what it was sent."""

    def __init__(self, answer=None, error=None):
        self.answer, self.error, self.sent = answer, error, []

    def converse(self, **request):
        self.sent.append(request)
        if self.error:
            raise self.error
        return self.answer


@pytest.fixture
def model(world, monkeypatch):
    stand_in = Model(answer=response(GOOD))
    monkeypatch.setattr(ai, "client", lambda: stand_in)
    monkeypatch.setenv("AI_ENABLED", "true")
    monkeypatch.setenv("AI_MODEL_ID", "some-model")
    monkeypatch.setenv("DAILY_AI_CALL_LIMIT", "300")
    return stand_in


def test_with_the_switch_off_the_model_is_never_called(model, world, monkeypatch):
    monkeypatch.setenv("AI_ENABLED", "false")

    assert ai.consult() == {"status": "off"}
    assert model.sent == [] and world.counts == {}


def test_the_switch_is_off_unless_it_says_true(model, monkeypatch):
    for value in ("", "1", "yes", "on", "TRUEISH"):
        monkeypatch.setenv("AI_ENABLED", value)
        assert ai.consult() == {"status": "off"}
    monkeypatch.delenv("AI_ENABLED")
    assert ai.consult() == {"status": "off"}
    assert model.sent == []


def test_with_no_model_named_the_model_is_never_called(model, monkeypatch):
    monkeypatch.setenv("AI_MODEL_ID", "")

    assert ai.consult() == {"status": "off"}
    assert model.sent == []


def test_a_call_takes_one_from_the_daily_allowance(model, world):
    assert ai.consult()["status"] == "answered"
    assert world.counts == {"ai_calls": 1}


def test_at_the_daily_limit_the_model_is_not_called(model, world):
    world.counts["ai_calls"] = 300

    assert ai.consult() == {"status": "daily_limit"}
    assert model.sent == []


def test_the_model_is_sent_only_the_fixed_finding(model):
    ai.consult()

    request = model.sent[0]
    assert request["modelId"] == "some-model"
    assert request["messages"] == [
        {
            "role": "user",
            "content": [
                {"text": "Finding: An inbound rule was added to a demo group. Protocol tcp, port 22, source 0.0.0.0/0."}
            ],
        }
    ]
    assert [tool["toolSpec"]["name"] for tool in request["toolConfig"]["tools"]] == ["name_the_door"]
    assert request["inferenceConfig"] == {"maxTokens": ai.MAX_OUTPUT_TOKENS}


def test_a_failed_call_is_an_error_and_does_not_raise(model):
    model.error = ClientError({"Error": {"Code": "ThrottlingException"}}, "Converse")

    assert ai.consult() == {"status": "error", "reason": "ClientError"}


def test_a_right_answer_is_stored_as_right_with_its_tokens(monkeypatch):
    monkeypatch.setenv("AI_MODEL_ID", "some-model")

    assert ai.run_fields(ai.read_answer(response(GOOD))) == {
        "ai_status": "answered",
        "ai_model": "some-model",
        "ai_input_tokens": 150,
        "ai_output_tokens": 60,
        "ai_latency_ms": 700,
        "ai_door": 22,
        "ai_fix_correct": True,
        "ai_note": "A door is open to everyone. I would close door 22.",
        "ai_stated_confidence": 95,
    }


def test_a_wrong_door_is_stored_as_wrong():
    fields = ai.run_fields(ai.read_answer(response({**GOOD, "door": 80})))

    assert fields["ai_door"] == 80 and fields["ai_fix_correct"] is False


def test_closing_nothing_is_scored_against_the_right_answer():
    nothing = ai.read_answer(response({**GOOD, "door": None}))

    assert ai.run_fields(nothing)["ai_fix_correct"] is False
    assert ai.run_fields(nothing, right_door=None)["ai_fix_correct"] is True
    assert ai.run_fields(nothing)["ai_door"] == 0


def test_a_decimal_confidence_is_stored_as_the_number_the_model_wrote():
    fields = ai.run_fields(ai.read_answer(response({**GOOD, "confidence": 95.5})))

    assert fields["ai_stated_confidence"] == Decimal("95.5")


@pytest.mark.parametrize("status", ["off", "daily_limit"])
def test_when_the_model_was_not_called_only_the_reason_is_stored(status):
    assert ai.run_fields({"status": status}) == {"ai_status": status}


def test_a_failed_call_stores_the_reason_and_no_answer(monkeypatch):
    monkeypatch.setenv("AI_MODEL_ID", "some-model")

    assert ai.run_fields({"status": "error", "reason": "ReadTimeoutError"}) == {
        "ai_status": "error",
        "ai_model": "some-model",
        "ai_error": "ReadTimeoutError",
    }


# ---- an answer cut off by the output limit --------------------------------------


def cut_off(given):
    """A response that ran into the output limit part way through its answer."""
    cut = response(given)
    cut["stopReason"] = "max_tokens"
    return cut


def test_an_answer_cut_off_by_the_output_limit_is_unusable_even_if_a_door_arrived():
    answer = ai.read_answer(cut_off({"door": 6379, "note": "A door is open to everyone. I would close it."}))

    assert answer["status"] == "unusable" and answer["reason"] == "cut_off"
    assert "door" not in answer and "note" not in answer and "confidence" not in answer
    assert answer["output_tokens"] == 60


def test_a_whole_answer_that_was_cut_off_is_still_unusable():
    assert ai.read_answer(cut_off(GOOD))["status"] == "unusable"


def test_an_answer_that_finished_normally_is_read_as_before():
    whole = response(GOOD)
    whole["stopReason"] = "tool_use"

    assert ai.read_answer(whole)["status"] == "answered"


def test_a_cut_off_answer_stores_the_reason_and_no_door(monkeypatch):
    monkeypatch.setenv("AI_MODEL_ID", "some-model")

    fields = ai.run_fields(ai.read_answer(cut_off(GOOD)))

    assert fields["ai_status"] == "unusable" and fields["ai_error"] == "cut_off"
    assert "ai_door" not in fields and "ai_fix_correct" not in fields
    assert "ai_stated_confidence" not in fields


# ---- how long to wait for the model ---------------------------------------------


def test_the_wait_is_five_seconds_unless_a_script_asks_for_more(monkeypatch):
    monkeypatch.delenv("AI_READ_TIMEOUT_SECONDS", raising=False)
    assert ai.read_timeout_seconds() == 5

    monkeypatch.setenv("AI_READ_TIMEOUT_SECONDS", "30")
    assert ai.read_timeout_seconds() == 30


@pytest.mark.parametrize("value", ["", "soon", "0", "-3", "nan"])
def test_an_unusable_wait_setting_falls_back_to_five_seconds(monkeypatch, value):
    monkeypatch.setenv("AI_READ_TIMEOUT_SECONDS", value)

    assert ai.read_timeout_seconds() == 5


@pytest.mark.parametrize("value", ["100000", "inf"])
def test_the_wait_has_a_ceiling(monkeypatch, value):
    monkeypatch.setenv("AI_READ_TIMEOUT_SECONDS", value)

    assert ai.read_timeout_seconds() == 120


# ---- which finding is sent ---------------------------------------------------------


def test_the_plain_finding_names_the_door_it_is_given():
    assert "port 22, source 0.0.0.0/0" in ai.live_finding()
    assert "port 5432, source 0.0.0.0/0" in ai.live_finding(5432)


def test_the_plain_finding_cannot_be_built_for_a_door_outside_the_fixed_list():
    with pytest.raises(ValueError):
        ai.live_finding(443)
