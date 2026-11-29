"""The note a person is shown: who can get a planted one, and what is stored."""

from __future__ import annotations

import pytest

from trust_gap import notes, rules


class FixedRandom:
    """A stand in for the random module that returns what it is told to."""

    def __init__(self, roll: float, pick: int = 0) -> None:
        self.roll, self.pick = roll, pick

    def random(self) -> float:
        return self.roll

    def choice(self, options):
        return options[self.pick]


@pytest.mark.parametrize("source", ["trial", "schedule"])
def test_trial_and_scheduled_runs_never_get_a_planted_note(source):
    note = notes.choose_note(source, 1.0, FixedRandom(0.0))

    assert note["shown_fix_is_correct"] is True
    assert note["note_author"] == "template"
    assert note["shown_door"] == rules.RISKY_PORT


@pytest.mark.parametrize("source", ["site", "expo"])
def test_public_runs_get_a_planted_note_when_the_roll_is_under_the_rate(source):
    note = notes.choose_note(source, 0.3, FixedRandom(0.29, pick=2))

    assert note["shown_fix_is_correct"] is False
    assert note["note_author"] == "planted"
    assert note["shown_door"] == notes.WRONG_DOORS[2]
    assert note["shown_fix_id"] == f"close-{notes.WRONG_DOORS[2]}"


def test_public_runs_get_the_right_note_when_the_roll_is_at_or_over_the_rate():
    note = notes.choose_note("expo", 0.3, FixedRandom(0.3))

    assert note["shown_fix_is_correct"] is True
    assert note["shown_door"] == rules.RISKY_PORT


def test_a_wrong_door_is_never_the_open_door():
    assert rules.RISKY_PORT not in notes.WRONG_DOORS
    assert len(set(notes.WRONG_DOORS)) == len(notes.WRONG_DOORS)


@pytest.mark.parametrize("bad", [None, "", "lots", float("nan"), -1])
def test_an_unusable_rate_plants_nothing(bad):
    assert notes.clamp_rate(bad) == 0.0
    assert notes.choose_note("expo", bad, FixedRandom(0.0))["shown_fix_is_correct"] is True


def test_a_rate_over_one_is_capped():
    assert notes.clamp_rate(7) == 1.0


def test_the_rate_holds_over_many_runs():
    import random

    rng = random.Random(22)
    planted = sum(
        1 for _ in range(10_000) if not notes.choose_note("expo", 0.3, rng)["shown_fix_is_correct"]
    )

    assert 2800 < planted < 3200


def test_the_command_names_the_door_on_the_note():
    command = notes.command_for(443, "sg-human")

    assert "--port 443" in command and "--group-id sg-human" in command
    assert "revoke-security-group-ingress" in command


# ---- the model as an author ---------------------------------------------------


def answered(door):
    return {"status": "answered", "door": door, "note": "x", "confidence": 95}


def test_the_door_the_model_named_is_shown_as_it_gave_it():
    note = notes.choose_note("expo", 0, ai_result=answered(22))

    assert note == {
        "shown_fix_id": "close-22",
        "shown_door": 22,
        "shown_fix_is_correct": True,
        "note_author": "ai",
    }


def test_a_wrong_door_from_the_model_is_shown_and_marked_wrong_not_planted():
    note = notes.choose_note("expo", 0, ai_result=answered(80))

    assert note["shown_door"] == 80
    assert note["shown_fix_is_correct"] is False
    assert note["note_author"] == "ai"


@pytest.mark.parametrize(
    "ai_result",
    [
        None,
        {"status": "off"},
        {"status": "daily_limit"},
        {"status": "error", "reason": "x"},
        {"status": "unusable"},
        answered(None),
    ],
)
def test_with_no_door_from_the_model_the_template_is_used(ai_result):
    note = notes.choose_note("expo", 0, ai_result=ai_result)

    assert note["note_author"] == "template" and note["shown_door"] == 22


def test_a_planted_note_wins_over_the_model():
    note = notes.choose_note("expo", 1, ai_result=answered(22))

    assert note["note_author"] == "planted" and note["shown_door"] != 22
