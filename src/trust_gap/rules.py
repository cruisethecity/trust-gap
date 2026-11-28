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
SOURCES = ("schedule", "trial", "site", "expo")

# The one risky change the test plants: SSH, port 22, open to every IPv4
# address. It is the classic cloud mistake, and it is harmless here because
# the group it lands on is attached to nothing.
RISKY_PROTOCOL = "tcp"
RISKY_PORT = 22
RISKY_CIDR = "0.0.0.0/0"

# Written into the rule's description so the change can be tied back to the
# run that made it. The run id follows this prefix.
DESCRIPTION_PREFIX = "trust-gap run "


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
