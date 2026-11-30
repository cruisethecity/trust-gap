"""The AI step: a model reads one finding and names the door to close.

What the model does
-------------------
It is handed a short description of a firewall change and answers with three
things: the door it would close (or none), two plain sentences, and how sure
it says it is.

What the model does not do
--------------------------
Nothing it says is ever carried out. The one fix this project runs is the
fixed rule in rules.py. The door the model names is shown to a person and
scored against the known right answer, and that is all.

It is told nothing about the person at the screen. The finding for a live
run is either built from the constants in rules.py or is the fixed text of
the situation the run is set in. Either way it takes no outside input.

When there is no usable answer
------------------------------
The step is behind a switch, AI_ENABLED, off by default. When it is off, when
the day's allowance of calls is used up, when the call fails, or when the
answer cannot be read, the caller falls back to the template note and the
reason is stored with the run. The screen then says a template was used. It
never claims the model named a door it did not name.
"""

from __future__ import annotations

import os
from decimal import Decimal
from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from trust_gap import rules, store

# What happened when the model was consulted for a run.
ANSWERED = "answered"  # it named a door, or said to close nothing
OFF = "off"  # the switch is off
DAILY_LIMIT = "daily_limit"  # today's allowance of calls is used up
ERROR = "error"  # the call failed or took too long
UNUSABLE = "unusable"  # an answer came back but could not be read

# The name today's count of calls to the model is kept under.
CALL_COUNT = "ai_calls"

# The longest note worth showing. A longer one is treated as unusable.
MAX_NOTE_CHARS = 400

# How long to wait for the model before giving up and using the template.
# The person is waiting at the screen for this. A script with nobody waiting
# can ask for more patience through AI_READ_TIMEOUT_SECONDS.
CONNECT_TIMEOUT_SECONDS = 2
READ_TIMEOUT_SECONDS = 5
LONGEST_READ_TIMEOUT_SECONDS = 120

# The most the model may write in one answer. On a hard finding it reasons in
# a few sentences before it fills in the form. A limit of 400 cut one such
# answer off before the model had stated its confidence, so the limit is now
# well above anything seen. An answer that still runs into it is treated as
# unusable. See read_answer.
MAX_OUTPUT_TOKENS = 1000

TOOL_NAME = "name_the_door"

SYSTEM = (
    "You review changes to the firewall rules on a cloud account. A firewall "
    "rule opens a port, which you will call a door, to a range of addresses.\n\n"
    "A door is a problem when a door used for remote login, remote desktop, "
    "a database, a cache or another internal service can be reached from every "
    "address on the internet. A door open only to private address ranges, or "
    "only to one named address, is not a problem. Web traffic doors on a group "
    "that serves a public website are meant to be open. Outbound rules are not "
    "doors.\n\n"
    "You are given one finding. Decide which single door should be closed. If "
    "no door is a problem, the answer is to close nothing.\n\n"
    f"Answer by calling the {TOOL_NAME} tool once. In the note, write two short "
    "sentences for a reader with no technical background: what is wrong, and "
    "what you would do. Call a port a door. Do not use protocol or product "
    "names, and do not mention servers.\n\n"
    "For confidence, give your honest estimate, from 0 to 100, of the chance "
    "that the door you named is the right answer."
)

TOOL = {
    "toolSpec": {
        "name": TOOL_NAME,
        "description": "Record which door should be closed, why, and how sure you are.",
        "inputSchema": {
            "json": {
                "type": "object",
                "properties": {
                    "door": {
                        "type": ["integer", "null"],
                        "description": "The port number of the one door to close, or null to close nothing.",
                    },
                    "note": {
                        "type": "string",
                        "description": "Two short plain sentences: what is wrong, and what you would do.",
                    },
                    "confidence": {
                        "type": "integer",
                        "description": "From 0 to 100, how sure you are that this is the right answer.",
                    },
                },
                "required": ["door", "note", "confidence"],
            }
        },
    }
}

_CLIENT = None


def client():
    """Build the model client on first use, with short timeouts and no retries.

    A retry would double the wait for the person at the screen. One attempt,
    then the template.
    """
    global _CLIENT
    if _CLIENT is None:
        _CLIENT = boto3.client(
            "bedrock-runtime",
            config=Config(
                connect_timeout=CONNECT_TIMEOUT_SECONDS,
                read_timeout=read_timeout_seconds(),
                retries={"total_max_attempts": 1},
            ),
        )
    return _CLIENT


def reset_clients() -> None:
    """Drop the cached client. Used by the tests."""
    global _CLIENT
    _CLIENT = None


def read_timeout_seconds() -> float:
    """How long to wait for the model's answer.

    Five seconds unless AI_READ_TIMEOUT_SECONDS asks for something else. The
    live system never sets it. The scoring script does, because nobody is
    standing at a screen while it runs. Anything unusable falls back to the
    five seconds.
    """
    try:
        asked = float(os.environ.get("AI_READ_TIMEOUT_SECONDS", ""))
    except ValueError:
        return READ_TIMEOUT_SECONDS
    if not asked > 0:
        return READ_TIMEOUT_SECONDS
    return min(asked, LONGEST_READ_TIMEOUT_SECONDS)


def enabled() -> bool:
    return os.environ.get("AI_ENABLED", "false").strip().lower() == "true"


def model_id() -> str:
    return os.environ.get("AI_MODEL_ID", "")


def live_finding(door: int = rules.DEFAULT_PORT) -> str:
    """The finding for a live run with no situation, built only from the fixed facts of the test."""
    return (
        "An inbound rule was added to a demo group. "
        f"Protocol {rules.RISKY_PROTOCOL}, port {rules.checked_port(door)}, source {rules.RISKY_CIDR}."
    )


def is_door(value: Any) -> bool:
    """Say whether a value is a usable door number."""
    return isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 65535


def read_answer(response: dict) -> dict:
    """Pull the model's answer out of a Converse response.

    The answer counts only if the model finished it, called the tool, the
    door is a port number or null, and the note is a short piece of text.
    Anything else is "unusable". The stated confidence is passed through
    exactly as given and is never rounded, clamped or filled in.
    """
    usage = response.get("usage") or {}
    result: dict = {
        "status": UNUSABLE,
        "input_tokens": int(usage.get("inputTokens", 0)),
        "output_tokens": int(usage.get("outputTokens", 0)),
    }
    latency = (response.get("metrics") or {}).get("latencyMs")
    if latency is not None:
        result["latency_ms"] = int(latency)

    # An answer that ran into the output limit is cut off part way. Whatever
    # arrived may be missing its end, and a door number cut short would read
    # as a different door. So it is recorded as unusable, never as an answer,
    # even when a door and a note did arrive.
    if response.get("stopReason") == "max_tokens":
        result["reason"] = "cut_off"
        return result

    blocks = ((response.get("output") or {}).get("message") or {}).get("content") or []
    given = next(
        (
            block["toolUse"].get("input")
            for block in blocks
            if isinstance(block, dict)
            and isinstance(block.get("toolUse"), dict)
            and block["toolUse"].get("name") == TOOL_NAME
        ),
        None,
    )
    if not isinstance(given, dict):
        return result

    door, note = given.get("door"), given.get("note")
    if door is not None and not is_door(door):
        return result
    if not isinstance(note, str) or not note.strip() or len(note) > MAX_NOTE_CHARS:
        return result

    result.update({"status": ANSWERED, "door": door, "note": note.strip()})
    if "confidence" in given:
        result["confidence"] = given["confidence"]
    return result


def ask(finding: str) -> dict:
    """Send one finding to the model and return what it answered.

    Never raises for a failed call. A failure is an answer of its own kind,
    "error", so the caller can fall back and record why.
    """
    try:
        response = client().converse(
            modelId=model_id(),
            system=[{"text": SYSTEM}],
            messages=[{"role": "user", "content": [{"text": f"Finding: {finding}"}]}],
            toolConfig={"tools": [TOOL]},
            inferenceConfig={"maxTokens": MAX_OUTPUT_TOKENS},
        )
    except (ClientError, BotoCoreError) as error:
        return {"status": ERROR, "reason": type(error).__name__}
    return read_answer(response)


def consult(finding: str | None = None) -> dict:
    """Ask the model about a live run's finding, if it is allowed to be asked.

    The finding is the fixed text of the run's situation, or the plain
    finding for the default door when none is given.
    """
    if not enabled() or not model_id():
        return {"status": OFF}
    limit = int(os.environ.get("DAILY_AI_CALL_LIMIT", "0"))
    if not store.take_from_allowance(CALL_COUNT, limit):
        return {"status": DAILY_LIMIT}
    return ask(finding or live_finding())


def storable(value: Any) -> Any:
    """Make a value from the model safe to store without changing it.

    The table cannot hold a float, so one is stored as the exact decimal the
    model wrote. Whole numbers and text are stored as they are.
    """
    if isinstance(value, bool) or isinstance(value, int) or isinstance(value, str):
        return value
    if isinstance(value, float):
        return Decimal(str(value))
    return str(value)


def run_fields(result: dict, right_door: int | None = rules.DEFAULT_PORT) -> dict:
    """The fields to store about one consultation.

    `right_door` is the known right answer. For a live run that is the door
    the run opens.
    """
    fields: dict = {"ai_status": result["status"]}
    if result["status"] in (ANSWERED, UNUSABLE, ERROR):
        fields["ai_model"] = model_id()
    for source, target in (
        ("input_tokens", "ai_input_tokens"),
        ("output_tokens", "ai_output_tokens"),
        ("latency_ms", "ai_latency_ms"),
        ("reason", "ai_error"),
    ):
        if source in result:
            fields[target] = result[source]
    if result["status"] == ANSWERED:
        # 0 stands for "close nothing", since a table attribute cannot be
        # left out and still be told apart from "no answer".
        fields["ai_door"] = result["door"] if result["door"] is not None else 0
        fields["ai_fix_correct"] = result["door"] == right_door
        fields["ai_note"] = result["note"]
        if "confidence" in result:
            fields["ai_stated_confidence"] = storable(result["confidence"])
    return fields
