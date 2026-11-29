"""The fixed facts: what counts as the planted rule, and what the fix removes."""

from __future__ import annotations

import pytest

from trust_gap import rules

from conftest import RUN_A, planted


def test_the_planted_rule_is_recognised():
    assert rules.is_risky(planted())


@pytest.mark.parametrize(
    "change",
    [
        {"IsEgress": True},
        {"IpProtocol": "udp"},
        {"IpProtocol": "-1"},
        {"FromPort": 3389, "ToPort": 3389},
        {"FromPort": 0, "ToPort": 65535},
        {"FromPort": 22, "ToPort": 23},
        {"CidrIpv4": "10.0.0.0/8"},
        {"CidrIpv4": "0.0.0.0/1"},
        {"CidrIpv4": None, "CidrIpv6": "::/0"},
    ],
)
def test_anything_else_is_not_the_planted_rule(change):
    assert not rules.is_risky(planted(**change))


def test_a_rule_with_missing_fields_is_not_the_planted_rule():
    assert not rules.is_risky({})


def test_the_fix_removes_exactly_what_the_opener_adds():
    added = rules.risky_permission(RUN_A)
    removed = rules.fix_permission()

    for field in ("IpProtocol", "FromPort", "ToPort"):
        assert removed[field] == added[field]
    assert [r["CidrIp"] for r in removed["IpRanges"]] == [
        r["CidrIp"] for r in added["IpRanges"]
    ]


def test_the_fix_is_one_rule_and_takes_no_input():
    fix = rules.fix_permission()
    assert fix == {
        "IpProtocol": "tcp",
        "FromPort": 22,
        "ToPort": 22,
        "IpRanges": [{"CidrIp": "0.0.0.0/0"}],
    }
    assert rules.fix_permission.__code__.co_argcount == 0


def test_the_run_id_is_written_into_the_rule_description():
    description = rules.risky_permission(RUN_A)["IpRanges"][0]["Description"]
    assert rules.run_id_from_description(description) == RUN_A


@pytest.mark.parametrize(
    "description",
    [
        None,
        "",
        "ssh for the team",
        "trust-gap run ",
        "trust-gap run short",
        "trust-gap run " + "A" * 32,
        "trust-gap run " + "g" * 32,
        "trust-gap run " + "a" * 33,
        "trust-gap run " + "a" * 31 + "/",
        "other " + "a" * 32,
    ],
)
def test_a_description_without_a_well_formed_run_id_gives_none(description):
    assert rules.run_id_from_description(description) is None


@pytest.mark.parametrize("value", [None, 5, "", "a" * 31, "A" * 32, ["a" * 32]])
def test_only_32_lowercase_hex_characters_are_a_run_id(value):
    assert not rules.is_run_id(value)


# ---- which sources are paused ------------------------------------------------------


@pytest.mark.parametrize(
    "setting, paused",
    [
        (None, ()),
        ("", ()),
        ("site", ("site",)),
        (" site , expo ", ("site", "expo")),
        ("expo,site", ("site", "expo")),
        ("site,site", ("site",)),
        ("schedule,trial", ()),
        ("SITE", ()),
        ("everything", ()),
        ("site,,nonsense", ("site",)),
    ],
)
def test_only_public_sources_can_be_paused(setting, paused):
    assert rules.paused_sources(setting) == paused
