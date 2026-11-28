"""Reading and writing the runs table.

One table holds two kinds of row, told apart by the start of the key:

    RUN#<run id>   one row per run of the test
    LOCK#<arm>     present only while a run is using that arm's group
"""

from __future__ import annotations

import os
from datetime import UTC, datetime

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
