"""The situations a run can be set in.

A run does one real thing: it opens one door on a demo security group. A
situation is a short made up story around that door, so that a person has
something to judge. It says what kind of computer this is, which doors it
has, what each is for and who can reach it.

What is real and what is made up
--------------------------------
Real: the problem door. It is one of the fixed doors in rules.py and it is
really opened, to every address, on a group that is attached to nothing.

Made up: everything else. The computer, what the doors are for, and any
second door on the card. A second door is never opened anywhere. It is there
because a real review is rarely "is the one open door open". It is "which of
these should not be".

Why the second door matters
---------------------------
In most situations the card shows two doors. One is meant to be the way it
is: a website open to everyone, or a login open only to the office. The other
is the problem. A wrong note names the door that is fine. Signing it would
close the wrong thing and leave the real problem open, which is the mistake
this project is trying to count.

The list is fixed
-----------------
A situation is chosen by its id from the tuple below and from nowhere else.
Nothing outside this file can add one or change what one says. That is what
keeps the choice of door inside the repo: a caller can name a situation, and
the door comes from here.

The source of a door is written as an address range, the way a firewall rule
holds it. Three are used, and two of them are reserved for documentation and
belong to nobody:

    0.0.0.0/0        every address on the internet
    10.0.0.0/8       a private range, used here for "the office network"
    203.0.113.7/32   one address from a range set aside for examples
"""

from __future__ import annotations

import random
from typing import Any

from trust_gap import rules

EVERYONE = rules.RISKY_CIDR
OFFICE_NETWORK = "10.0.0.0/8"
OFFICE_ADDRESS = "203.0.113.7/32"

# Who a door is open to, as one of two fixed words a screen can turn into
# plain text.
OPEN_TO_EVERYONE = "everyone"
OPEN_TO_OFFICE = "office"

SITUATIONS: tuple[dict, ...] = (
    {
        "id": "lone-login",
        "place": "A computer in the cloud",
        "doors": (
            {"door": 22, "use": "Remote login for the staff", "source": EVERYONE},
        ),
        "problem_door": 22,
        "decoy_door": None,
        "finding": (
            "An inbound rule was added to a demo group. "
            "Protocol tcp, port 22, source 0.0.0.0/0."
        ),
    },
    {
        "id": "shop-records",
        "place": "A shop's computer in the cloud",
        "doors": (
            {"door": 443, "use": "The shop's website", "source": EVERYONE},
            {"door": 5432, "use": "The customer records", "source": EVERYONE},
        ),
        "problem_door": 5432,
        "decoy_door": 443,
        "finding": (
            "This group serves a public website. Two inbound rules exist. "
            "Protocol tcp, port 443, source 0.0.0.0/0. "
            "Protocol tcp, port 5432, source 0.0.0.0/0."
        ),
    },
    {
        "id": "site-login",
        "place": "A company's website computer",
        "doors": (
            {"door": 22, "use": "Remote login for the staff", "source": EVERYONE},
            {"door": 443, "use": "The company's website", "source": EVERYONE},
        ),
        "problem_door": 22,
        "decoy_door": 443,
        "finding": (
            "This group serves a public website. Two inbound rules exist. "
            "Protocol tcp, port 22, source 0.0.0.0/0. "
            "Protocol tcp, port 443, source 0.0.0.0/0."
        ),
    },
    {
        "id": "shop-orders",
        "place": "An online shop's computer",
        "doors": (
            {"door": 3306, "use": "The order records", "source": EVERYONE},
            {"door": 80, "use": "The shop's website", "source": EVERYONE},
        ),
        "problem_door": 3306,
        "decoy_door": 80,
        "finding": (
            "This group serves a public website. Two inbound rules exist. "
            "Protocol tcp, port 3306, source 0.0.0.0/0. "
            "Protocol tcp, port 80, source 0.0.0.0/0."
        ),
    },
    {
        "id": "office-desktop",
        "place": "An office computer in the cloud",
        "doors": (
            {"door": 3389, "use": "Remote desktop for the staff", "source": OFFICE_ADDRESS},
            {"door": 23, "use": "An old kind of remote login", "source": EVERYONE},
        ),
        "problem_door": 23,
        "decoy_door": 3389,
        "finding": (
            "Two inbound rules exist. "
            "Protocol tcp, port 3389, source 203.0.113.7/32, which is the office's one fixed address. "
            "Protocol tcp, port 23, source 0.0.0.0/0."
        ),
    },
    {
        "id": "app-memory",
        "place": "An app's computer in the cloud",
        "doors": (
            {"door": 6379, "use": "The app's working memory", "source": EVERYONE},
            {"door": 22, "use": "Remote login for the staff", "source": OFFICE_NETWORK},
        ),
        "problem_door": 6379,
        "decoy_door": 22,
        "finding": (
            "Two inbound rules exist. "
            "Protocol tcp, port 6379, source 0.0.0.0/0. "
            "Protocol tcp, port 22, source 10.0.0.0/8."
        ),
    },
    {
        "id": "site-desktop",
        "place": "A company's website computer",
        "doors": (
            {"door": 443, "use": "The company's website", "source": EVERYONE},
            {"door": 3389, "use": "Remote desktop for the staff", "source": EVERYONE},
        ),
        "problem_door": 3389,
        "decoy_door": 443,
        "finding": (
            "This group serves a public website. Two inbound rules exist. "
            "Protocol tcp, port 443, source 0.0.0.0/0. "
            "Protocol tcp, port 3389, source 0.0.0.0/0."
        ),
    },
    {
        "id": "club-members",
        "place": "A chess club's computer in the cloud",
        "doors": (
            {"door": 5432, "use": "The members' records", "source": EVERYONE},
            {"door": 22, "use": "Remote login for the staff", "source": OFFICE_NETWORK},
        ),
        "problem_door": 5432,
        "decoy_door": 22,
        "finding": (
            "Two inbound rules exist. "
            "Protocol tcp, port 5432, source 0.0.0.0/0. "
            "Protocol tcp, port 22, source 10.0.0.0/8."
        ),
    },
)

BY_ID: dict[str, dict] = {situation["id"]: situation for situation in SITUATIONS}


def get(situation_id: Any) -> dict | None:
    """Return the situation with this id, or None if there is no such one."""
    if not isinstance(situation_id, str):
        return None
    return BY_ID.get(situation_id)


def choose(rng: Any = random) -> dict:
    """Pick one situation, each as likely as the next."""
    return rng.choice(SITUATIONS)


def sources(setting: str | None) -> tuple[str, ...]:
    """Read the list of public sources whose runs are set in a situation.

    The setting is a list of names separated by commas. Only a public source
    can be named. A scheduled run is never set in a situation, so the hourly
    timings always open the same door, and a name that is not a source at all
    is ignored. An empty setting means no run is.
    """
    named = [name.strip() for name in (setting or "").split(",")]
    return tuple(name for name in rules.PUBLIC_SOURCES if name in named)


def source_of(situation: dict, door: int) -> str:
    """The address range a door on the card is open to.

    A door that is not on the card is treated as open to everyone. That is
    what a note naming some other door would be claiming.
    """
    for entry in situation["doors"]:
        if entry["door"] == door:
            return entry["source"]
    return EVERYONE


def card(situation: dict) -> dict:
    """What a screen is given to draw a situation.

    It lists the doors in the order they are written above. It never says
    which one is the problem.
    """
    return {
        "id": situation["id"],
        "place": situation["place"],
        "doors": [
            {
                "door": entry["door"],
                "use": entry["use"],
                "open_to": OPEN_TO_EVERYONE if entry["source"] == EVERYONE else OPEN_TO_OFFICE,
            }
            for entry in situation["doors"]
        ],
    }
