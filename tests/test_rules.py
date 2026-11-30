"""The fixed facts: what counts as the planted rule, and what the fix removes."""

from __future__ import annotations

import pytest

from trust_gap import rules

from conftest import RUN_A, planted


def test_the_planted_rule_is_recognised():
    assert rules.is_risky(planted())


def test_the_doors_the_test_may_open_are_the_six_listed():
    assert rules.RISKY_PORTS == (22, 23, 3306, 3389, 5432, 6379)
    assert rules.DEFAULT_PORT in rules.RISKY_PORTS


@pytest.mark.parametrize("port", rules.RISKY_PORTS)
def test_each_of_the_fixed_doors_is_recognised_when_planted(port):
    assert rules.is_risky(planted(FromPort=port, ToPort=port))


@pytest.mark.parametrize(
    "change",
    [
        {"IsEgress": True},
        {"IpProtocol": "udp"},
        {"IpProtocol": "-1"},
        {"FromPort": 443, "ToPort": 443},
        {"FromPort": 80, "ToPort": 80},
        {"FromPort": 0, "ToPort": 65535},
        {"FromPort": 22, "ToPort": 23},
        {"FromPort": 22, "ToPort": 3389},
        {"FromPort": "22", "ToPort": "22"},
        {"CidrIpv4": "10.0.0.0/8"},
        {"CidrIpv4": "0.0.0.0/1"},
        {"CidrIpv4": None, "CidrIpv6": "::/0"},
    ],
)
def test_anything_else_is_not_the_planted_rule(change):
    assert not rules.is_risky(planted(**change))


def test_a_rule_with_missing_fields_is_not_the_planted_rule():
    assert not rules.is_risky({})


@pytest.mark.parametrize("port", rules.RISKY_PORTS)
def test_the_fix_removes_exactly_what_the_opener_adds(port):
    added = rules.risky_permission(RUN_A, port)
    removed = rules.fix_permission(port)
    assert added["FromPort"] == added["ToPort"] == port

    for field in ("IpProtocol", "FromPort", "ToPort"):
        assert removed[field] == added[field]
    assert [r["CidrIp"] for r in removed["IpRanges"]] == [
        r["CidrIp"] for r in added["IpRanges"]
    ]


def test_with_no_door_named_the_fix_is_the_default_door():
    assert rules.fix_permission() == {
        "IpProtocol": "tcp",
        "FromPort": 22,
        "ToPort": 22,
        "IpRanges": [{"CidrIp": "0.0.0.0/0"}],
    }


def test_the_fix_for_a_listed_door_is_that_one_rule():
    assert rules.fix_permission(5432) == {
        "IpProtocol": "tcp",
        "FromPort": 5432,
        "ToPort": 5432,
        "IpRanges": [{"CidrIp": "0.0.0.0/0"}],
    }


@pytest.mark.parametrize("port", [80, 443, 0, -22, 65535, 2222, "22", 22.0, None, True, [22]])
def test_no_rule_can_be_built_for_a_door_outside_the_fixed_list(port):
    # Both the rule that is added and the rule that is removed are refused,
    # so nothing in the project can open or close any other port.
    with pytest.raises(ValueError):
        rules.risky_permission(RUN_A, port)
    with pytest.raises(ValueError):
        rules.fix_permission(port)
    assert not rules.is_port(port)


def test_a_run_stored_without_a_door_opened_the_default_one():
    assert rules.door_of({}) == rules.DEFAULT_PORT
    assert rules.door_of({"door": None}) == rules.DEFAULT_PORT


def test_a_stored_door_is_read_back_as_a_whole_number():
    from decimal import Decimal

    door = rules.door_of({"door": Decimal("5432")})
    assert door == 5432 and isinstance(door, int)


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
