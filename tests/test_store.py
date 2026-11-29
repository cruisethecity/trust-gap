"""The daily count: which day a moment belongs to, and when it refuses."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from botocore.exceptions import ClientError

from trust_gap import store


def ms(*when) -> int:
    return int(datetime(*when, tzinfo=UTC).timestamp() * 1000)


def test_the_day_starts_at_six_utc_which_is_midnight_central_standard(monkeypatch):
    monkeypatch.delenv("DAY_RESET_UTC_HOUR", raising=False)

    # Sunday 29 November, 11:59 pm Central is 05:59 UTC on the 30th.
    assert store.day_of(ms(2026, 11, 30, 5, 59)) == "2026-11-29"
    # One minute later it is Monday in Kansas City.
    assert store.day_of(ms(2026, 11, 30, 6, 0)) == "2026-11-30"
    assert store.day_of(ms(2026, 12, 1, 5, 59)) == "2026-11-30"


def test_the_reset_hour_is_a_setting(monkeypatch):
    monkeypatch.setenv("DAY_RESET_UTC_HOUR", "0")

    assert store.day_of(ms(2026, 11, 30, 0, 0)) == "2026-11-30"


class Counter:
    """A table that refuses the update once the stored count reaches the limit."""

    def __init__(self, used=0):
        self.used, self.keys = used, []

    def update_item(self, Key, ExpressionAttributeValues, **_):
        self.keys.append(Key["pk"])
        if self.used >= ExpressionAttributeValues[":limit"]:
            raise ClientError({"Error": {"Code": "ConditionalCheckFailedException"}}, "UpdateItem")
        self.used += 1


@pytest.fixture
def counter(monkeypatch):
    table = Counter()
    monkeypatch.setattr(store, "table", lambda: table)
    monkeypatch.setattr(store, "now", lambda: ("t", ms(2026, 11, 30, 15, 0)))
    return table


def test_the_allowance_is_given_out_up_to_the_limit_and_no_further(counter):
    assert [store.take_from_allowance("public_runs", 3) for _ in range(5)] == [True, True, True, False, False]
    assert counter.used == 3


def test_each_day_and_each_kind_has_its_own_row(counter):
    store.take_from_allowance("public_runs", 3)

    assert counter.keys == ["COUNT#public_runs#2026-11-30"]


def test_a_limit_of_zero_gives_nothing_and_writes_nothing(counter):
    assert store.take_from_allowance("public_runs", 0) is False
    assert counter.keys == []
