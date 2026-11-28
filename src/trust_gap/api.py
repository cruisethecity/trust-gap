"""The public API: the only part of the project a stranger can reach.

Routes
------
    POST /runs                  start a run        {"arm": ..., "source": ...}
    GET  /runs/{id}             read one run
    POST /runs/{id}/decision    answer a human run {"decision": ...}
    GET  /summary               the tally

This function is deliberately weak. Its role has no EC2 permission at all, so
nothing sent to it can change a security group directly. To start a run or
record a decision it calls the opener or the decision function, each of which
checks its input against its own fixed list a second time.

Every value a caller can send is one of a few known words or a run id of an
exact shape. There is no free text anywhere. Anything else is answered with
400 and is not passed on.

Nothing about the caller is read, stored or logged: no address, no browser
string, no headers.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import time
from decimal import Decimal
from typing import Any

import boto3

from trust_gap import rules, store, summary

LOGGER = logging.getLogger()
LOGGER.setLevel(os.environ.get("LOG_LEVEL", "INFO"))

# The largest request body worth reading. A valid one is under 60 bytes.
MAX_BODY_BYTES = 200

# How long a computed summary is reused before the table is read again.
SUMMARY_TTL_SECONDS = 5

# The only run fields that leave the building.
RUN_FIELDS = (
    "run_id",
    "arm",
    "source",
    "status",
    "decision",
    "fixed_by",
    "closed_by",
    "opened_at",
    "opened_at_ms",
    "detected_at",
    "detected_at_ms",
    "decided_at",
    "decided_at_ms",
    "fixed_at",
    "fixed_at_ms",
    "closed_at",
    "closed_at_ms",
)

_LAMBDA = None
_SUMMARY: tuple[float, dict] | None = None


def functions():
    global _LAMBDA
    if _LAMBDA is None:
        _LAMBDA = boto3.client("lambda")
    return _LAMBDA


def reset_clients() -> None:
    """Drop cached clients and the cached summary. Used by the tests."""
    global _LAMBDA, _SUMMARY
    _LAMBDA = None
    _SUMMARY = None
    store.reset_clients()


def call(function_env: str, payload: dict) -> dict:
    """Run one of the two inner functions and return its answer."""
    response = functions().invoke(
        FunctionName=os.environ[function_env],
        Payload=json.dumps(payload).encode(),
    )
    if response.get("FunctionError"):
        return {"status": "error"}
    return json.loads(response["Payload"].read())


def plain(value: Any) -> Any:
    """Make a table value safe to send as JSON."""
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    return value


def reply(status: int, body: dict) -> dict:
    return {
        "statusCode": status,
        "headers": {"content-type": "application/json", "cache-control": "no-store"},
        "body": json.dumps(body),
    }


def read_body(event: dict) -> dict | None:
    """Return the request body as a dict, or None if it is not a small JSON object."""
    raw = event.get("body") or ""
    if event.get("isBase64Encoded"):
        try:
            raw = base64.b64decode(raw).decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            return None
    if len(raw.encode("utf-8")) > MAX_BODY_BYTES:
        return None
    try:
        body = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return body if isinstance(body, dict) else None


def start_run(event: dict) -> dict:
    body = read_body(event)
    if body is None:
        return reply(400, {"error": "bad_request"})
    arm, source = body.get("arm"), body.get("source")
    if arm not in rules.ARMS or source not in rules.PUBLIC_SOURCES:
        return reply(400, {"error": "bad_request"})

    result = call("OPENER_FUNCTION", {"arm": arm, "source": source})
    status = result.get("status")
    if status == "open":
        return reply(
            201,
            {
                "run_id": result["run_id"],
                "arm": arm,
                "status": "open",
                "opened_at": result.get("opened_at"),
            },
        )
    if status == "busy":
        return reply(409, {"error": "busy", "arm": arm})
    return reply(502, {"error": "could_not_start"})


def read_run(event: dict) -> dict:
    run_id = (event.get("pathParameters") or {}).get("id")
    if not rules.is_run_id(run_id):
        return reply(400, {"error": "bad_request"})
    row = store.get(store.run_key(run_id))
    if not row:
        return reply(404, {"error": "not_found"})
    _, now_ms = store.now()
    run = {field: plain(row[field]) for field in RUN_FIELDS if field in row}
    return reply(200, {"run": run, "server_time_ms": now_ms})


def decide(event: dict) -> dict:
    run_id = (event.get("pathParameters") or {}).get("id")
    body = read_body(event)
    if body is None or not rules.is_run_id(run_id):
        return reply(400, {"error": "bad_request"})
    decision = body.get("decision")
    if decision not in rules.DECISIONS:
        return reply(400, {"error": "bad_request"})

    result = call("DECISION_FUNCTION", {"run_id": run_id, "decision": decision})
    status = result.get("status")
    if status == "fixed":
        return reply(
            200,
            {
                "run_id": run_id,
                "status": "fixed",
                "decision": decision,
                "decided_at": result.get("decided_at"),
                "fixed_at": result.get("fixed_at"),
            },
        )
    if status == "not_waiting":
        return reply(409, {"error": "not_waiting"})
    return reply(502, {"error": "could_not_decide"})


def read_summary(event: dict) -> dict:
    global _SUMMARY
    if _SUMMARY and time.monotonic() - _SUMMARY[0] < SUMMARY_TTL_SECONDS:
        return reply(200, _SUMMARY[1])

    rows: list[dict] = []
    scan: dict = {}
    while True:
        page = store.table().scan(**scan)
        rows.extend(page["Items"])
        if "LastEvaluatedKey" not in page:
            break
        scan = {"ExclusiveStartKey": page["LastEvaluatedKey"]}

    generated_at, _ = store.now()
    body = json.loads(json.dumps(summary.summarize(rows, generated_at), default=plain))
    _SUMMARY = (time.monotonic(), body)
    return reply(200, body)


ROUTES = {
    "POST /runs": start_run,
    "GET /runs/{id}": read_run,
    "POST /runs/{id}/decision": decide,
    "GET /summary": read_summary,
}


def handler(event: dict, context: Any = None) -> dict:
    route = ROUTES.get(event.get("routeKey", ""))
    if route is None:
        return reply(404, {"error": "not_found"})
    try:
        return route(event)
    except Exception:
        # Log what broke, tell the caller nothing about it.
        LOGGER.exception(json.dumps({"message": "request failed", "route": event.get("routeKey")}))
        return reply(500, {"error": "server_error"})
