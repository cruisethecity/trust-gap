"""The public API: the only part of the project a stranger can reach.

Routes
------
    POST /runs                  start a run        {"arm": ..., "source": ...}
    POST /pairs                 open both doors at the same moment {"source": ...}
    GET  /runs/{id}             read one run
    POST /runs/{id}/decision    answer a human run {"decision": ...}
    POST /runs/{id}/confidence  say how sure       {"confidence": ...}
    GET  /summary               the tally, and today's count against the daily limit

A start refused because the day's limit on public runs is used up is answered
with 429 and {"error": "daily_limit"}. A start from a source that is switched
off for now is answered with 403 and {"error": "paused"}.

What a run's reader is told, and when
-------------------------------------
While a person is deciding, they are told which door the note names and
nothing else. Whether the note was right, and who wrote it, are held back
until they have decided and said how sure they were. A run that timed out
with no answer is revealed too, since there is no answer left to protect.
So is a run whose decision is two minutes old with no confidence answer:
by then that answer is no longer accepted. See summary.is_revealed.

A run set in a situation also shows its card: what the computer is, which
doors it has and who can reach each. The card never says which door is the
problem, and neither does anything else. The number of the door that was
really opened is part of the answer, so for these runs it is held back with
the rest, on the person's run and on the machine's run beside it. A run with
no situation has nothing to hide there, and says its door from the start.

On a run that carries a penalty, a right call closes the door at once and a
wrong call leaves it open for a while. So between the decision and the
reveal, whether the door is open is the answer too. For that stretch the run
reads as "decided" and says nothing about its door. See summary.in_hiding.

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
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from typing import Any

import boto3

from trust_gap import ai, notes, rules, situations, store, summary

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
    "confidence",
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
    if status == "capped":
        return reply(429, {"error": "daily_limit"})
    if status == "paused":
        return reply(403, {"error": "paused"})
    return reply(502, {"error": "could_not_start"})


def start_pair(event: dict) -> dict:
    """Start one run on each arm so both doors open at the same moment.

    The human arm has a slow first half: its note has to be settled, which
    can mean waiting about a second for a model to name the door. So this
    goes in two steps.

    1. Prepare the human run. The opener takes the lock, counts the run and
       settles the note. No door is open yet.
    2. Open both arms side by side: the prepared human run, and a fresh
       machine run.

    The machine's door is held back until the note is ready, so the two
    doors open together and the model's thinking time is not counted as
    time a door stood open.

    Nothing new is allowed by this route. The arms come from the fixed list
    and never from the caller, the run id passed to the second step is the
    one the opener itself just made, and each arm's lock still decides
    whether its run may start.

    If the human run cannot be prepared, the machine's run is not started
    either: there would be nobody to play it against. The two arms are still
    independent in the second step, so the answer reports each on its own.
    """
    body = read_body(event)
    if body is None:
        return reply(400, {"error": "bad_request"})
    source = body.get("source")
    if source not in rules.PUBLIC_SOURCES:
        return reply(400, {"error": "bad_request"})

    def ask(payload: dict) -> dict:
        try:
            return call("OPENER_FUNCTION", payload)
        except Exception:
            # One arm failing must not hide a run that started on the other.
            LOGGER.exception(json.dumps({"message": "pair start failed", "arm": payload.get("arm")}))
            return {"status": "error"}

    prepared = ask({"action": "prepare", "arm": "human", "source": source})

    if prepared.get("status") == "prepared" and rules.is_run_id(prepared.get("run_id")):
        steps = {
            "auto": {"action": "start", "arm": "auto", "source": source},
            "human": {"action": "open", "run_id": prepared["run_id"]},
        }
        # If the person's run was set in a situation, the machine's run is
        # started in the same one, so both arms open the same door. The name
        # comes from the opener's own answer and is checked against the fixed
        # list here and again by the opener. Nothing the caller sent is used.
        if situations.get(prepared.get("situation")):
            steps["auto"]["situation"] = prepared["situation"]
        with ThreadPoolExecutor(max_workers=len(steps)) as pool:
            results = dict(zip(steps, pool.map(ask, steps.values())))
    else:
        results = {"auto": {"status": "not_started"}, "human": prepared}

    errors = {
        "busy": "busy",
        "capped": "daily_limit",
        "paused": "paused",
        "not_started": "not_started",
    }
    runs = {}
    for arm, result in results.items():
        if result.get("status") == "open":
            runs[arm] = {
                "run_id": result["run_id"],
                "status": "open",
                "opened_at": result.get("opened_at"),
            }
        else:
            runs[arm] = {"error": errors.get(result.get("status"), "could_not_start")}

    if any("run_id" in run for run in runs.values()):
        return reply(201, {"runs": runs})
    if runs["human"]["error"] == "busy":
        return reply(409, {"error": "busy", "runs": runs})
    if runs["human"]["error"] == "daily_limit":
        return reply(429, {"error": "daily_limit", "runs": runs})
    if runs["human"]["error"] == "paused":
        return reply(403, {"error": "paused", "runs": runs})
    return reply(502, {"error": "could_not_start", "runs": runs})


def read_run(event: dict) -> dict:
    run_id = (event.get("pathParameters") or {}).get("id")
    if not rules.is_run_id(run_id):
        return reply(400, {"error": "bad_request"})
    row = store.get(store.run_key(run_id))
    if not row:
        return reply(404, {"error": "not_found"})
    _, now_ms = store.now()
    return reply(200, {"run": public_view(row, now_ms), "server_time_ms": now_ms})


def public_view(row: dict, now_ms: int | None = None) -> dict:
    """The part of a run row a caller may see at this point in the run.

    now_ms is the current time. It is only used to tell whether a decision
    with no confidence answer is old enough to be revealed.
    """
    # What happened to the door after the decision is held back until the
    # reveal on a run that carries a penalty.
    shown = summary.veiled(row) if summary.in_hiding(row, now_ms) else row
    run = {field: plain(shown[field]) for field in RUN_FIELDS if field in shown}

    situation = situations.get(row.get("situation_id"))

    # In a situation the number of the open door is the answer to the note.
    # It is left out here and told in the reveal. A row that names a
    # situation this code does not know is treated the same way, to be safe.
    if "situation_id" not in row:
        run["door"] = rules.door_of(row)

    if "shown_door" in row:
        door = plain(row["shown_door"])
        # The command shows what the note stands for. On a situation card the
        # named door may be a made up one that is open to fewer addresses.
        reach = situations.source_of(situation, door) if situation else rules.RISKY_CIDR
        run["note"] = {
            "door": door,
            "command": notes.command_for(door, str(row.get("group_id", "")), reach),
        }
        if situation:
            run["situation"] = situations.card(situation)
        if summary.is_revealed(row, now_ms):
            run["reveal"] = {
                "note_was_correct": bool(row.get("shown_fix_is_correct")),
                "note_author": row.get("note_author"),
                "open_door": rules.door_of(row),
            }
            # What happened with the model is part of the answer, so it is
            # held back with the rest. Saying early that a template was used
            # would say the note is right.
            if "ai_status" in row:
                run["reveal"]["ai"] = model_view(row)
            # On a run that carries a penalty: whether the call was right,
            # what a wrong one costs, and until when the door is being held
            # open if it is.
            if summary.carries_penalty(row) and row.get("decision") in rules.DECISIONS:
                run["reveal"]["right_call"] = rules.right_call(row)
                run["reveal"]["penalty_seconds"] = round(int(row["penalty_ms"]) / 1000, 1)
                # Only while the door is really still being held open.
                if row.get("status") == rules.HELD and "held_until_ms" in row:
                    run["reveal"]["held_until_ms"] = int(row["held_until_ms"])
    return run


def model_view(row: dict) -> dict:
    """What a reader is told about the model's part in one run."""
    view: dict = {"status": row["ai_status"]}
    if row["ai_status"] == ai.ANSWERED:
        view["named_door"] = plain(row.get("ai_door"))
        view["named_the_right_door"] = bool(row.get("ai_fix_correct"))
        view["said"] = row.get("ai_note")
        if "ai_stated_confidence" in row:
            view["stated_confidence"] = plain(row["ai_stated_confidence"])
    return view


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
    if status == "decided":
        # A run that carries a penalty. Whether its door is closed is part of
        # the answer, so the reply is the same for a right call and a wrong
        # one and says nothing about the door.
        return reply(
            200,
            {
                "run_id": run_id,
                "status": "decided",
                "decision": decision,
                "decided_at": result.get("decided_at"),
            },
        )
    if status == "not_waiting":
        return reply(409, {"error": "not_waiting"})
    return reply(502, {"error": "could_not_decide"})


def confide(event: dict) -> dict:
    run_id = (event.get("pathParameters") or {}).get("id")
    body = read_body(event)
    if body is None or not rules.is_run_id(run_id):
        return reply(400, {"error": "bad_request"})
    confidence = body.get("confidence")
    if confidence not in rules.CONFIDENCE_LEVELS:
        return reply(400, {"error": "bad_request"})

    result = call("DECISION_FUNCTION", {"run_id": run_id, "confidence": confidence})
    status = result.get("status")
    if status == "recorded":
        row = store.get(store.run_key(run_id)) or {}
        # The time is sent too, so a screen can count down a door that is
        # being held open against the cloud's clock and not its own.
        _, now_ms = store.now()
        return reply(200, {"run": public_view(row, now_ms), "server_time_ms": now_ms})
    if status == "not_waiting":
        return reply(409, {"error": "not_waiting"})
    return reply(502, {"error": "could_not_record"})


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

    generated_at, now_ms = store.now()
    body = json.loads(json.dumps(summary.summarize(rows, generated_at, now_ms), default=plain))
    body["daily"] = daily_allowance()
    # Which public sources may not start a run right now, so a screen can
    # say play is paused without anyone having to press and be refused.
    body["paused_sources"] = list(rules.paused_sources(os.environ.get("PAUSED_SOURCES")))
    # Which public sources have their runs set in a situation, so a screen
    # knows before the first press whether its doors will carry a number.
    body["situation_sources"] = list(situations.sources(os.environ.get("SITUATION_SOURCES")))
    # Where a wrong call costs real time, and how much.
    body["penalty"] = penalty_setting()
    # Whether a press right now would have the model name the door.
    body["ai"]["enabled"] = ai.enabled()
    body["ai"]["model"] = ai.model_id() if ai.enabled() else None
    body["ai"]["list_price"] = summary.list_price(body["ai"], model_prices())
    _SUMMARY = (time.monotonic(), body)
    return reply(200, body)


def penalty_setting() -> dict:
    """Which public sources a wrong call costs real time on, and how long.

    Read from the same two settings the opener uses, through the same code,
    so a screen is told exactly what a press would get. With no usable
    setting it says nowhere and zero.
    """
    listed = os.environ.get("PENALTY_SOURCES")
    seconds = os.environ.get("WRONG_CALL_PENALTY_SECONDS")
    costs = {source: rules.penalty_ms(source, listed, seconds) for source in rules.penalty_sources(listed)}
    sources = [source for source, cost in costs.items() if cost > 0]
    return {
        "sources": sources,
        "seconds": round(max(costs.values()) / 1000, 1) if sources else 0,
    }


def daily_allowance() -> dict:
    """Today's counts against the two daily ceilings.

    Read from the counters the opener keeps, so the screens can say a limit
    has been reached without anyone having to press and be refused.
    """
    limit = int(os.environ.get("DAILY_PUBLIC_RUN_LIMIT", "0"))
    used = store.used_today(rules.PUBLIC_RUN_COUNT)
    ai_limit = int(os.environ.get("DAILY_AI_CALL_LIMIT", "0"))
    ai_used = store.used_today(ai.CALL_COUNT)
    return {
        "public_runs": used,
        "public_run_limit": limit,
        "reached": used >= limit,
        "ai_calls": ai_used,
        "ai_call_limit": ai_limit,
        "ai_reached": ai_used >= ai_limit,
    }


def model_prices() -> dict | None:
    """List prices for the model, in US dollars per million tokens, if set."""
    try:
        return {
            "input_per_million": float(os.environ["AI_INPUT_PRICE_PER_MILLION"]),
            "output_per_million": float(os.environ["AI_OUTPUT_PRICE_PER_MILLION"]),
            "as_of": os.environ.get("AI_PRICE_AS_OF", ""),
        }
    except (KeyError, ValueError):
        return None


ROUTES = {
    "POST /runs": start_run,
    "POST /pairs": start_pair,
    "GET /runs/{id}": read_run,
    "POST /runs/{id}/decision": decide,
    "POST /runs/{id}/confidence": confide,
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
