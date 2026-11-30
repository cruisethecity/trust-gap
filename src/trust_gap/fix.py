"""The one fix, and the check that it worked.

The detector, the decision function and the sweeper all close a rule through
this module, so there is a single place where a security group is ever
changed back.

The only thing it can remove is a rule the test could have planted: one of
the fixed doors in rules.py, open to every address, on a group the caller
names from its own settings.
"""

from __future__ import annotations

import json
import os

import boto3
from botocore.exceptions import ClientError

from trust_gap import rules

# What EC2 answers when asked to remove a rule that is not there. Checked
# against a real call on 29 November 2026.
RULE_ALREADY_GONE = "InvalidPermission.NotFound"

_EC2 = None


def ec2():
    global _EC2
    if _EC2 is None:
        _EC2 = boto3.client("ec2")
    return _EC2


def reset_clients() -> None:
    """Drop the cached client. Used by the tests."""
    global _EC2
    _EC2 = None


def group_ids() -> dict[str, str]:
    """Map each arm to its security group id, from the environment."""
    return json.loads(os.environ["GROUP_IDS"])


def planted_rules(group_id: str) -> list[dict]:
    """Ask AWS for the group's rules and return only the planted ones."""
    found = []
    pages = ec2().get_paginator("describe_security_group_rules").paginate(
        Filters=[{"Name": "group-id", "Values": [group_id]}]
    )
    for page in pages:
        found.extend(rule for rule in page["SecurityGroupRules"] if rules.is_risky(rule))
    return found


def ports_of(found: list[dict]) -> list[int]:
    """The doors a list of planted rules holds open, each once, lowest first."""
    return sorted({int(rule["FromPort"]) for rule in found})


def _close(group_id: str, ports: list[int]) -> None:
    """Ask AWS to remove the planted rule for each of these doors.

    One call per door. If a door's rule is already gone, that is the result
    that was wanted and not a failure. It happens when two things close the
    same door at the same moment, such as a person's answer and the time
    limit, or one event that is delivered twice.
    """
    for port in ports:
        try:
            ec2().revoke_security_group_ingress(
                GroupId=group_id,
                # Built from the fixed list. A port that is not on it is
                # refused here, before anything is sent to AWS.
                IpPermissions=[rules.fix_permission(port)],
            )
        except ClientError as error:
            if error.response["Error"]["Code"] != RULE_ALREADY_GONE:
                raise


def remove_planted_rule(group_id: str, ports: list[int] | None = None) -> bool:
    """Remove what the test planted on a group, then look again.

    `ports` are the doors the caller already knows are open, so they can be
    closed without first asking AWS what is there. A caller that does not
    know passes nothing, and the group is read first.

    Returns True only when AWS, asked afterwards, lists no planted rule on
    the group. The answer to the remove call itself is not treated as proof.
    If the look afterwards still finds a planted rule, on a door nobody
    named, that one is removed too and a last look decides the answer.
    """
    if ports is None:
        ports = ports_of(planted_rules(group_id))
    _close(group_id, ports)

    left = planted_rules(group_id)
    if left:
        _close(group_id, ports_of(left))
        left = planted_rules(group_id)
    return not left
