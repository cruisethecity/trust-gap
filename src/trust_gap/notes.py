"""The note shown to a person on the human arm.

A note says, in effect, "I will close door N". The right note names the door
that is really open. A planted note names a different door, on purpose, to
see whether the person catches it.

This module only decides which note a run is shown and writes down who wrote
it. It never changes what the system does. Whatever the note says and
whatever the person answers, the one fix that runs is the correct one from
rules.py.

Which wrong door
----------------
When the run is set in a situation with a second door on its card, a planted
note names that door: the one that is meant to be the way it is. That is the
mistake worth catching, because signing it would close the wrong thing. With
no second door, a planted note names a well known door that is not the open
one.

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

# The door numbers a planted note may name when the run has no second door
# of its own. All are real, well known ports. The door the run really opens
# is always left out of the pick.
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
    source: str,
    planted_rate: Any,
    rng: Any = random,
    ai_result: dict | None = None,
    right_door: int = rules.DEFAULT_PORT,
    decoy_door: int | None = None,
) -> dict:
    """Pick the note for one human arm run and return the fields to store.

    `right_door` is the door the run really opens. `decoy_door` is the other
    door on the run's situation card, if it has one.

    Three authors, tried in this order:

    1. Planted. A share of public runs name a wrong door on purpose.
    2. The model, when it was asked and named a door. Its door is shown as
       it gave it, right or wrong.
    3. The template, which names the right door. This is the fallback for
       every case where there is no usable answer from the model.
    """
    rate = clamp_rate(planted_rate)
    if source in PLANTABLE_SOURCES and rng.random() < rate:
        if decoy_door is not None and decoy_door != right_door:
            door = decoy_door
        else:
            door = rng.choice([wrong for wrong in WRONG_DOORS if wrong != right_door])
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
            "shown_fix_is_correct": named == right_door,
            "note_author": AUTHOR_AI,
        }
    return {
        "shown_fix_id": f"close-{right_door}",
        "shown_door": right_door,
        "shown_fix_is_correct": True,
        "note_author": AUTHOR_TEMPLATE,
    }


def command_for(door: int, group_id: str, cidr: str = rules.RISKY_CIDR) -> str:
    """The AWS command a note stands for, as text to show. It is never run.

    `cidr` is the range of addresses the named door is open to. It differs
    from "everyone" only for a made up door on a situation card.
    """
    return (
        "aws ec2 revoke-security-group-ingress"
        f" --group-id {group_id}"
        f" --protocol {rules.RISKY_PROTOCOL}"
        f" --port {door}"
        f" --cidr {cidr}"
    )
