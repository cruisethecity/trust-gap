"""The fixed facts of the test.

Everything the test is allowed to do to a security group is written here, in
one place, as constants. No function in this project builds a firewall rule
from input. Each one reads the rule from this file.

That is the main safety property of the project. A request from outside can
choose which arm to run, and nothing else. It cannot name a port, an address
range or a group, because no code path accepts one.
"""

from __future__ import annotations

# The two arms of the test. One security group exists for each.
ARMS = ("auto", "human")

# Where a run came from. Stored on the row so the numbers can be split later,
# for example to keep trial runs out of the public tally.
SOURCES = ("schedule", "trial", "site", "expo", "rehearsal")

# The sources a caller on the public API may claim. "schedule" and "trial"
# are reserved for the timer and the trial script, so a stranger cannot file
# their runs under either.
#
# "rehearsal" is for practice presses on the real screens. Those runs are
# real and are stored, but they are left out of every figure the screens
# show, so practising cannot move the score.
PUBLIC_SOURCES = ("site", "expo", "rehearsal")

# Sources whose runs are kept out of the public figures.
UNSCORED_SOURCES = ("trial", "rehearsal")

# The name today's count of runs started by the public is kept under.
PUBLIC_RUN_COUNT = "public_runs"

# Statuses that mean a run is over. A run in one of these is never rewritten.
FINISHED = ("fixed", "timed_out", "error")

# A decision with no confidence answer starts to count in the public figures
# this long after it was made. By then the person has left the screen.
UNANSWERED_COUNTS_AFTER_MS = 120_000

# How long after deciding a person may still say how sure they were. It ends
# before the decision starts to count, so the score can never move while a
# confidence answer can still be given. If it could, someone could wait,
# read whether their note was wrong off the score, and then answer.
CONFIDENCE_WINDOW_MS = 110_000

# The only two answers a person can give on the human arm.
DECISIONS = ("approve", "reject")

# How sure a person can say they were, asked after they decide.
CONFIDENCE_LEVELS = ("guessing", "fairly_sure", "certain")

# The one risky change the test plants: SSH, port 22, open to every IPv4
# address. It is the classic cloud mistake, and it is harmless here because
# the group it lands on is attached to nothing.
RISKY_PROTOCOL = "tcp"
RISKY_PORT = 22
RISKY_CIDR = "0.0.0.0/0"

# Written into the rule's description so the change can be tied back to the
# run that made it. The run id follows this prefix.
DESCRIPTION_PREFIX = "trust-gap run "


def paused_sources(setting: str | None) -> tuple[str, ...]:
    """Read the list of public sources that may not start a run right now.

    The setting is a list of names separated by commas. Only a public source
    can be paused. The timer and the trial script are not public sources, so
    nothing written in this setting can switch them off, and a name that is
    not a source at all is ignored.
    """
    named = [name.strip() for name in (setting or "").split(",")]
    return tuple(name for name in PUBLIC_SOURCES if name in named)


def risky_permission(run_id: str) -> dict:
    """Return the rule in the shape the EC2 API expects.

    The same shape is used to add the rule and, later, to remove it, so the
    fix always targets exactly what the test planted.
    """
    return {
        "IpProtocol": RISKY_PROTOCOL,
        "FromPort": RISKY_PORT,
        "ToPort": RISKY_PORT,
        "IpRanges": [
            {
                "CidrIp": RISKY_CIDR,
                "Description": f"{DESCRIPTION_PREFIX}{run_id}",
            }
        ],
    }


def fix_permission() -> dict:
    """Return the one rule the fix is allowed to remove.

    This is the only fix in the project. It is built from the constants above
    and takes no input, so nothing an event or a caller says can widen it.
    """
    return {
        "IpProtocol": RISKY_PROTOCOL,
        "FromPort": RISKY_PORT,
        "ToPort": RISKY_PORT,
        "IpRanges": [{"CidrIp": RISKY_CIDR}],
    }


def is_risky(rule: dict) -> bool:
    """Say whether a rule read back from AWS is the planted one.

    Takes one entry from EC2's list of a group's rules. Every field has to
    match exactly. A rule on another port, or open to a narrower range, is not
    this test's rule and is left alone.
    """
    return (
        rule.get("IsEgress") is False
        and rule.get("IpProtocol") == RISKY_PROTOCOL
        and rule.get("FromPort") == RISKY_PORT
        and rule.get("ToPort") == RISKY_PORT
        and rule.get("CidrIpv4") == RISKY_CIDR
    )


def run_id_from_description(description: str | None) -> str | None:
    """Pull the run id out of a rule's description, or None if it has none.

    A run id is 32 lowercase hex characters. Anything else is treated as no
    id at all, so a hand written description can never be used as a table key.
    """
    if not description or not description.startswith(DESCRIPTION_PREFIX):
        return None
    candidate = description[len(DESCRIPTION_PREFIX) :]
    return candidate if is_run_id(candidate) else None


def is_run_id(value: object) -> bool:
    """Say whether a value has the exact shape of a run id."""
    return (
        isinstance(value, str)
        and len(value) == 32
        and all(char in "0123456789abcdef" for char in value)
    )
