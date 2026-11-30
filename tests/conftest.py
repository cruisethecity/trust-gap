"""Shared test setup.

No test here talks to AWS. The two modules that would, fix.py and store.py,
are replaced with small in memory stand ins, so what gets tested is each
function's own decisions: what it accepts, what it refuses, what it closes
and what it writes down.
"""

from __future__ import annotations

import json

import pytest

from trust_gap import fix, rules, store

GROUPS = {"auto": "sg-auto", "human": "sg-human"}
RUN_A = "a" * 32
RUN_B = "b" * 32


def planted(run_id: str | None = RUN_A, **changes) -> dict:
    """One rule as EC2 would list it, matching the planted shape by default.

    The default door is the one a run opens when it is not set in a
    situation. Pass FromPort and ToPort for any other.
    """
    rule = {
        "IsEgress": False,
        "IpProtocol": rules.RISKY_PROTOCOL,
        "FromPort": rules.DEFAULT_PORT,
        "ToPort": rules.DEFAULT_PORT,
        "CidrIpv4": rules.RISKY_CIDR,
        "Description": f"{rules.DESCRIPTION_PREFIX}{run_id}" if run_id else "",
    }
    rule.update(changes)
    return rule


class World:
    """A pretend AWS: the rules on each group, the table rows, and a clock."""

    def __init__(self) -> None:
        self.group_rules: dict[str, list[dict]] = {"sg-auto": [], "sg-human": []}
        self.rows: dict[str, dict] = {}
        self.removed_from: list[str] = []
        # The doors each fix was told to close, in the order the fixes ran.
        # None means the caller named none and the group was read first.
        self.removed_ports: list[list[int] | None] = []
        self.released: list[tuple[str, str]] = []
        self.now_ms = 1_000_000
        self.fix_works = True
        self.counts: dict[str, int] = {}

    def add_run(self, run_id: str, arm: str, **fields) -> None:
        self.rows[f"RUN#{run_id}"] = {"run_id": run_id, "arm": arm, **fields}

    def run(self, run_id: str) -> dict:
        return self.rows[f"RUN#{run_id}"]


@pytest.fixture
def world(monkeypatch) -> World:
    world = World()
    monkeypatch.setenv("GROUP_IDS", json.dumps(GROUPS))
    monkeypatch.setenv("TABLE_NAME", "test-table")
    monkeypatch.setenv("MAX_OPEN_SECONDS", "180")
    monkeypatch.setenv("DAILY_PUBLIC_RUN_LIMIT", "600")

    def planted_rules(group_id):
        return [rule for rule in world.group_rules[group_id] if rules.is_risky(rule)]

    def remove_planted_rule(group_id, ports=None):
        world.removed_from.append(group_id)
        world.removed_ports.append(ports)
        if world.fix_works:
            world.group_rules[group_id] = [
                rule for rule in world.group_rules[group_id] if not rules.is_risky(rule)
            ]
        return not planted_rules(group_id)

    def stamp(run_id, once, values, unless_status=()):
        row = world.rows.get(f"RUN#{run_id}")
        if row is None or once in row or row.get("status") in unless_status:
            return False
        row.update(values)
        return True

    def now():
        return f"t{world.now_ms}", world.now_ms

    def take_from_allowance(kind, limit):
        if world.counts.get(kind, 0) >= limit:
            return False
        world.counts[kind] = world.counts.get(kind, 0) + 1
        return True

    monkeypatch.setattr(store, "take_from_allowance", take_from_allowance)
    monkeypatch.setattr(store, "used_today", lambda kind: world.counts.get(kind, 0))
    monkeypatch.setattr(fix, "planted_rules", planted_rules)
    monkeypatch.setattr(fix, "remove_planted_rule", remove_planted_rule)
    monkeypatch.setattr(store, "stamp", stamp)
    monkeypatch.setattr(store, "now", now)
    monkeypatch.setattr(store, "get", lambda key: world.rows.get(key["pk"]))
    monkeypatch.setattr(
        store,
        "release_lock",
        lambda arm, run_id: (
            world.released.append((arm, run_id)),
            world.rows.pop(f"LOCK#{arm}", None),
        ),
    )
    return world
