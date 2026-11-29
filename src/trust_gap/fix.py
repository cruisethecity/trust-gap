"""The one fix, and the check that it worked.

Both the detector and the decision function close the rule through this
module, so there is a single place where a security group is ever changed
back.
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


def remove_planted_rule(group_id: str) -> bool:
    """Remove the planted rule, then look again.

    Returns True only when AWS, asked a second time, no longer lists the
    rule. The answer to the remove call itself is not treated as proof.

    If the rule is already gone, that is the result that was wanted and not
    a failure. It happens when two things close the same door at the same
    moment, such as a person's answer and the time limit, or one event that
    is delivered twice. The second look still decides the answer.
    """
    try:
        ec2().revoke_security_group_ingress(
            GroupId=group_id,
            IpPermissions=[rules.fix_permission()],
        )
    except ClientError as error:
        if error.response["Error"]["Code"] != RULE_ALREADY_GONE:
            raise
    return not planted_rules(group_id)
