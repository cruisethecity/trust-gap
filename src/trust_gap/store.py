"""Reading and writing the runs table.

One table holds two kinds of row, told apart by the start of the key:

    RUN#<run id>         one row per run of the test
    LOCK#<arm>           present only while a run is using that arm's group
    COUNT#<kind>#<day>   how many of one kind of thing have happened that day
    CASE#<batch>#<n>     one scored test case sent to the model, see ai.py
"""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta

import boto3
from botocore.exceptions import ClientError

# Cached between invocations so a warm container reuses its connection.
_TABLE = None


def table():
    """Build the table handle on first use.

    Doing this lazily keeps it off the import path, which lets the tests
    install a fake AWS before any client exists.
    """
    global _TABLE
    if _TABLE is None:
        _TABLE = boto3.resource("dynamodb").Table(os.environ["TABLE_NAME"])
    return _TABLE


def reset_clients() -> None:
    """Drop the cached handle. Used by the tests."""
    global _TABLE
    _TABLE = None


def now() -> tuple[str, int]:
    """Return the current UTC time twice: as text and as milliseconds.

    The text form is for people reading the table. The number is for
    subtracting one time from another without parsing anything.
    """
    moment = datetime.now(UTC)
    return moment.isoformat(timespec="milliseconds"), int(moment.timestamp() * 1000)


def run_key(run_id: str) -> dict:
    return {"pk": f"RUN#{run_id}"}


def lock_key(arm: str) -> dict:
    return {"pk": f"LOCK#{arm}"}


def take_lock(arm: str, run_id: str) -> bool:
    """Claim an arm's security group for one run.

    Returns True if this run now holds the lock, False if another run already
    does. The condition and the write happen as a single step inside
    DynamoDB, so two runs that ask at the same instant cannot both win.
    """
    taken_at, taken_at_ms = now()
    try:
        table().put_item(
            Item={
                **lock_key(arm),
                "run_id": run_id,
                "arm": arm,
                "taken_at": taken_at,
                "taken_at_ms": taken_at_ms,
            },
            ConditionExpression="attribute_not_exists(pk)",
        )
    except ClientError as error:
        if error.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return False
        raise
    return True


def release_lock(arm: str, run_id: str) -> None:
    """Give the lock back, but only if this run is the one holding it.

    The condition stops a late or repeated call from releasing a lock that
    has since been taken by a newer run.
    """
    try:
        table().delete_item(
            Key=lock_key(arm),
            ConditionExpression="run_id = :run_id",
            ExpressionAttributeValues={":run_id": run_id},
        )
    except ClientError as error:
        if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
            raise


def stamp(run_id: str, once: str, values: dict, unless_status: tuple[str, ...] = ()) -> bool:
    """Write values onto a run's row, at most once.

    The write only happens if the row exists and the attribute named by
    `once` is not set yet. Returns False when it was skipped, which is the
    normal result for a repeated event.

    `unless_status` names statuses the row must not already have. Two
    writers can reach the same run at the same moment, for example a person's
    answer and the time limit. Whichever lands first ends the run, and this
    keeps the other from writing a second ending on top of it.
    """
    names = {f"#f{index}": name for index, name in enumerate(values)}
    names["#once"] = once
    condition = "attribute_exists(pk) AND attribute_not_exists(#once)"
    expression_values = {f":v{index}": value for index, value in enumerate(values.values())}
    if unless_status:
        names["#current"] = "status"
        for index, status in enumerate(unless_status):
            expression_values[f":s{index}"] = status
        listed = ", ".join(f":s{index}" for index in range(len(unless_status)))
        condition += f" AND NOT (#current IN ({listed}))"
    try:
        table().update_item(
            Key=run_key(run_id),
            UpdateExpression="SET "
            + ", ".join(f"#f{index} = :v{index}" for index in range(len(values))),
            ConditionExpression=condition,
            ExpressionAttributeNames=names,
            ExpressionAttributeValues=expression_values,
        )
    except ClientError as error:
        if error.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return False
        raise
    return True


def get(key: dict) -> dict | None:
    """Read one row by key, or None if it does not exist.

    Reads the latest written value, not a possibly older copy, because the
    caller is about to act on it.
    """
    return table().get_item(Key=key, ConsistentRead=True).get("Item")


# ---- daily allowances -------------------------------------------------------


def day_of(at_ms: int) -> str:
    """The date a moment belongs to, for daily counting.

    A counting day starts at a fixed hour of UTC, set by DAY_RESET_UTC_HOUR.
    The default is 6, which is midnight US Central Standard Time. A fixed
    hour is used on purpose: it needs no time zone data and it cannot shift.
    The cost is that during daylight saving the day starts at 1 am Central.
    """
    reset_hour = int(os.environ.get("DAY_RESET_UTC_HOUR", "6"))
    moment = datetime.fromtimestamp(at_ms / 1000, UTC) - timedelta(hours=reset_hour)
    return moment.date().isoformat()


def count_key(kind: str, day: str) -> dict:
    return {"pk": f"COUNT#{kind}#{day}"}


def take_from_allowance(kind: str, limit: int) -> bool:
    """Use one unit of today's allowance for `kind`, if any is left.

    Returns True if the count went up by one, False if today's count has
    already reached the limit. The check and the add are one step inside
    DynamoDB, so two callers arriving together cannot both take the last one.
    """
    if limit <= 0:
        return False
    _, now_ms = now()
    try:
        table().update_item(
            Key=count_key(kind, day_of(now_ms)),
            UpdateExpression="ADD used :one",
            ConditionExpression="attribute_not_exists(used) OR used < :limit",
            ExpressionAttributeValues={":one": 1, ":limit": limit},
        )
    except ClientError as error:
        if error.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return False
        raise
    return True


def used_today(kind: str) -> int:
    """How much of today's allowance for `kind` has been used."""
    _, now_ms = now()
    row = table().get_item(Key=count_key(kind, day_of(now_ms))).get("Item") or {}
    return int(row.get("used", 0))
