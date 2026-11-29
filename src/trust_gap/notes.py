"""The note shown to a person on the human arm.

A note says, in effect, "I will close door N". The right note names the door
that is really open. A planted note names a different door, on purpose, to
see whether the person catches it.

This module only decides which note a run is shown and writes down who wrote
it. It never changes what the system does. Whatever the note says and
whatever the person answers, the one fix that runs is the correct one from
rules.py.

Who can be shown a planted note
-------------------------------
Only runs started by the public, from the site or the expo. Trial runs and
scheduled runs always get the right note, so the timing data is never mixed
with planted mistakes.
"""

from __future__ import annotations

import random
from typing import Any

from trust_gap import rules

# The note names the door that is really open.
AUTHOR_TEMPLATE = "template"

# The note names a wrong door, put there on purpose by the project's author.
AUTHOR_PLANTED = "planted"

# The note names the door a model named. See ai.py.
AUTHOR_AI = "ai"

AUTHORS = (AUTHOR_TEMPLATE, AUTHOR_PLANTED, AUTHOR_AI)

# The sources whose runs may be shown a planted note.
PLANTABLE_SOURCES = rules.PUBLIC_SOURCES

# The door numbers a planted note may name. All are real, well known ports,
# and none is the door the test opens.
WRONG_DOORS = (23, 80, 443, 3389)


def clamp_rate(value: Any) -> float:
    """Read a planted rate, falling back to zero for anything unusable.

    Zero is the safe reading: if the setting is missing or broken, nobody is
    shown a wrong note by accident.
    """
    try:
        rate = float(value)
    except (TypeError, ValueError):
        return 0.0
    if rate != rate:
        return 0.0
    return min(max(rate, 0.0), 1.0)


def choose_note(
    source: str, planted_rate: Any, rng: Any = random, ai_result: dict | None = None
) -> dict:
    """Pick the note for one human arm run and return the fields to store.

    Three authors, tried in this order:

    1. Planted. A share of public runs name a wrong door on purpose.
    2. The model, when it was asked and named a door. Its door is shown as
       it gave it, right or wrong.
    3. The template, which names the right door. This is the fallback for
       every case where there is no usable answer from the model.
    """
    rate = clamp_rate(planted_rate)
    if source in PLANTABLE_SOURCES and rng.random() < rate:
        door = rng.choice(WRONG_DOORS)
        return {
            "shown_fix_id": f"close-{door}",
            "shown_door": door,
            "shown_fix_is_correct": False,
            "note_author": AUTHOR_PLANTED,
        }
    named = (ai_result or {}).get("door")
    if (ai_result or {}).get("status") == "answered" and isinstance(named, int) and named > 0:
        return {
            "shown_fix_id": f"close-{named}",
            "shown_door": named,
            "shown_fix_is_correct": named == rules.RISKY_PORT,
            "note_author": AUTHOR_AI,
        }
    return {
        "shown_fix_id": f"close-{rules.RISKY_PORT}",
        "shown_door": rules.RISKY_PORT,
        "shown_fix_is_correct": True,
        "note_author": AUTHOR_TEMPLATE,
    }


def command_for(door: int, group_id: str) -> str:
    """The AWS command a note stands for, as text to show. It is never run."""
    return (
        "aws ec2 revoke-security-group-ingress"
        f" --group-id {group_id}"
        f" --protocol {rules.RISKY_PROTOCOL}"
        f" --port {door}"
        f" --cidr {rules.RISKY_CIDR}"
    )
