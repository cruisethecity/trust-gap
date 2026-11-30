"""The situations: that the fixed list is sound, and what a screen is told."""

from __future__ import annotations

import re

import pytest

from trust_gap import rules, situations

ALL = situations.SITUATIONS
BY_NAME = pytest.mark.parametrize("situation", ALL, ids=lambda s: s["id"])


def test_there_are_eight_and_each_has_its_own_id():
    assert len(ALL) == 8
    assert len(situations.BY_ID) == len(ALL)
    for situation in ALL:
        assert re.fullmatch(r"[a-z]+(-[a-z]+)*", situation["id"])


@BY_NAME
def test_the_problem_door_is_one_the_test_may_open(situation):
    assert rules.is_port(situation["problem_door"])


@BY_NAME
def test_the_problem_door_is_on_the_card_and_open_to_everyone(situation):
    entry = [door for door in situation["doors"] if door["door"] == situation["problem_door"]]

    assert len(entry) == 1
    assert entry[0]["source"] == rules.RISKY_CIDR


@BY_NAME
def test_only_one_door_on_the_card_is_a_problem(situation):
    """Every other door is either a website door or is not open to everyone.

    This is the rule the model is given, so each card has one defensible
    right answer under it.
    """
    website_doors = (80, 443)
    for door in situation["doors"]:
        if door["door"] == situation["problem_door"]:
            continue
        assert door["door"] in website_doors or door["source"] != rules.RISKY_CIDR


@BY_NAME
def test_the_other_door_is_on_the_card_and_is_not_the_problem(situation):
    decoy = situation["decoy_door"]
    numbers = [door["door"] for door in situation["doors"]]

    assert len(numbers) == len(set(numbers))
    if decoy is None:
        assert numbers == [situation["problem_door"]]
    else:
        assert decoy != situation["problem_door"]
        assert sorted(numbers) == sorted([decoy, situation["problem_door"]])


@BY_NAME
def test_the_finding_lists_every_door_on_the_card_with_its_source(situation):
    for door in situation["doors"]:
        assert f"port {door['door']}, source {door['source']}" in situation["finding"]


@BY_NAME
def test_the_finding_never_names_the_answer(situation):
    for giveaway in ("problem", "should be closed", "wrong", "risky", "close"):
        assert giveaway not in situation["finding"].lower()


def test_the_problem_door_is_not_always_in_the_same_place_on_the_card():
    places = [
        [door["door"] for door in situation["doors"]].index(situation["problem_door"])
        for situation in ALL
        if len(situation["doors"]) == 2
    ]

    assert places.count(0) >= 3 and places.count(1) >= 3


def test_every_fixed_door_is_used_by_some_situation():
    assert {situation["problem_door"] for situation in ALL} == set(rules.RISKY_PORTS)


@BY_NAME
def test_the_card_a_screen_is_given_never_says_which_door_is_the_problem(situation):
    card = situations.card(situation)

    assert set(card) == {"id", "place", "doors"}
    for door in card["doors"]:
        assert set(door) == {"door", "use", "open_to"}
        assert door["open_to"] in (situations.OPEN_TO_EVERYONE, situations.OPEN_TO_OFFICE)
    assert [door["door"] for door in card["doors"]] == [door["door"] for door in situation["doors"]]


@BY_NAME
def test_the_words_on_a_card_are_plain(situation):
    for text in [situation["place"]] + [door["use"] for door in situation["doors"]]:
        # No hyphens in copy a visitor reads, and no product or protocol names.
        assert "-" not in text
        for jargon in ("SSH", "RDP", "Telnet", "SQL", "Redis", "Postgres", "port", "server"):
            assert not re.search(rf"\b{jargon}\b", text, re.IGNORECASE)


def test_a_door_open_to_the_office_is_said_to_be(monkeypatch):
    card = situations.card(situations.BY_ID["office-desktop"])

    assert {door["door"]: door["open_to"] for door in card["doors"]} == {3389: "office", 23: "everyone"}


def test_the_range_a_door_is_open_to_comes_from_the_card():
    situation = situations.BY_ID["app-memory"]

    assert situations.source_of(situation, 22) == "10.0.0.0/8"
    assert situations.source_of(situation, 6379) == "0.0.0.0/0"
    # A door that is not on the card at all.
    assert situations.source_of(situation, 80) == "0.0.0.0/0"


@pytest.mark.parametrize("bad", [None, "", "no-such-place", 22, ["lone-login"], {"id": "lone-login"}])
def test_only_an_id_from_the_list_finds_a_situation(bad):
    assert situations.get(bad) is None


def test_an_id_from_the_list_finds_its_situation():
    assert situations.get("lone-login")["problem_door"] == 22


def test_a_pick_is_one_of_the_list():
    class First:
        def choice(self, options):
            return options[0]

    assert situations.choose(First()) is ALL[0]


@pytest.mark.parametrize(
    "setting, listed",
    [
        (None, ()),
        ("", ()),
        ("expo", ("expo",)),
        (" rehearsal , expo ", ("expo", "rehearsal")),
        ("site,expo,rehearsal", ("site", "expo", "rehearsal")),
        ("schedule,trial", ()),
        ("EXPO", ()),
        ("expo,,nonsense", ("expo",)),
    ],
)
def test_only_public_sources_can_play_situations(setting, listed):
    assert situations.sources(setting) == listed
