"""The fixed facts of the test.

Everything the test is allowed to do to a security group is written here, in
one place, as constants. No function in this project builds a firewall rule
from input. Each one reads the rule from this file.

That is the main safety property of the project. A request from outside can
choose which arm to run, and nothing else. It cannot name a port, an address
range or a group, because no code path accepts one.

The test can open one of a few doors, listed below. Which one a run opens is
decided by the situation the run is set in, and a situation is picked by name
from the fixed list in situations.py. So even the choice of door is a choice
between entries written in this repo, never a number that arrives from
outside.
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

# The status of a run whose person made a wrong call, while its door is being
# left open as the cost of that call. It is not an ending: the door is still
# open, and the run ends when the door is closed.
HELD = "held"

# The longest a wrong call may ever hold a door open, whatever a setting
# says. It is well inside the sweeper's limit.
LONGEST_PENALTY_SECONDS = 60

# How sure a person can say they were, asked after they decide.
CONFIDENCE_LEVELS = ("guessing", "fairly_sure", "certain")

# The risky change the test plants: one door, open to every IPv4 address. It
# is the classic cloud mistake, and it is harmless here because the group it
# lands on is attached to nothing.
RISKY_PROTOCOL = "tcp"
RISKY_CIDR = "0.0.0.0/0"

# The doors the test may open, and no others. Each is a real, well known port
# that should not be reachable from the whole internet:
#
#   22    remote login (SSH)
#   23    an old kind of remote login (Telnet)
#   3306  a database (MySQL)
#   3389  remote desktop (RDP)
#   5432  a database (PostgreSQL)
#   6379  a cache (Redis)
RISKY_PORTS = (22, 23, 3306, 3389, 5432, 6379)

# The door a run opens when it is not set in a situation. Every scheduled
# run opens this one, so the hourly timings stay like for like.
DEFAULT_PORT = 22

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


def penalty_sources(setting: str | None) -> tuple[str, ...]:
    """Read the list of public sources where a wrong call costs real time.

    Same shape as the other source lists: names separated by commas, public
    sources only, anything else ignored. Empty means nowhere.
    """
    named = [name.strip() for name in (setting or "").split(",")]
    return tuple(name for name in PUBLIC_SOURCES if name in named)


def penalty_ms(source: str, sources_setting: str | None, seconds_setting: object) -> int:
    """How long a wrong call on a run from this source leaves its door open.

    In milliseconds. Zero means no penalty, and zero is the answer for a
    source that is not listed and for a setting that is missing, broken or
    not above zero. The result never exceeds LONGEST_PENALTY_SECONDS.
    """
    if source not in penalty_sources(sources_setting):
        return 0
    try:
        seconds = float(seconds_setting)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0
    if not seconds > 0:
        return 0
    return int(min(seconds, LONGEST_PENALTY_SECONDS) * 1000)


def right_call(row: dict) -> bool:
    """A right call is signing a right note or sending back a wrong one."""
    correct = bool(row.get("shown_fix_is_correct"))
    return (row.get("decision") == "approve") == correct


def is_port(value: object) -> bool:
    """Say whether a value is one of the doors the test may open."""
    return isinstance(value, int) and not isinstance(value, bool) and value in RISKY_PORTS


def checked_port(port: object) -> int:
    """Return the port if it is one of the fixed doors, and refuse anything else.

    Every rule this project adds or removes is built through here, so no
    mistake elsewhere in the code can produce a rule for any other port.
    """
    if not is_port(port):
        raise ValueError("not one of the doors the test may open")
    return int(port)


def door_of(row: dict) -> int:
    """The door a stored run opened.

    Runs stored before the test could open more than one door have no door
    on record. Every one of them opened the default door.
    """
    door = row.get("door")
    return DEFAULT_PORT if door is None else int(door)


def risky_permission(run_id: str, port: int = DEFAULT_PORT) -> dict:
    """Return the rule a run plants, in the shape the EC2 API expects."""
    port = checked_port(port)
    return {
        "IpProtocol": RISKY_PROTOCOL,
        "FromPort": port,
        "ToPort": port,
        "IpRanges": [
            {
                "CidrIp": RISKY_CIDR,
                "Description": f"{DESCRIPTION_PREFIX}{run_id}",
            }
        ],
    }


def fix_permission(port: int = DEFAULT_PORT) -> dict:
    """Return the rule the fix removes for one of the fixed doors.

    This is the only kind of fix in the project: take one of the listed
    doors, open to every address, off a demo group. The port is checked
    against the fixed list here, so nothing an event or a caller says can
    widen the fix to any other rule.
    """
    port = checked_port(port)
    return {
        "IpProtocol": RISKY_PROTOCOL,
        "FromPort": port,
        "ToPort": port,
        "IpRanges": [{"CidrIp": RISKY_CIDR}],
    }


def is_risky(rule: dict) -> bool:
    """Say whether a rule read back from AWS is one the test planted.

    Takes one entry from EC2's list of a group's rules. Every field has to
    match exactly. A rule on a port outside the fixed list, a range of ports,
    or a rule open to a narrower range of addresses is not this test's rule
    and is left alone.
    """
    return (
        rule.get("IsEgress") is False
        and rule.get("IpProtocol") == RISKY_PROTOCOL
        and is_port(rule.get("FromPort"))
        and rule.get("ToPort") == rule.get("FromPort")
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
