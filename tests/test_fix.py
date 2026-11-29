"""The one fix: removing the planted rule, and looking again."""

from __future__ import annotations

import pytest
from botocore.exceptions import ClientError

from trust_gap import fix, rules


class Group:
    """Stands in for EC2: one group, its rules, and how a remove call answers."""

    def __init__(self, rule_present=True, remove_answer=None):
        self.rule_present = rule_present
        self.remove_answer = remove_answer
        self.removals = []

    def revoke_security_group_ingress(self, GroupId, IpPermissions):
        self.removals.append((GroupId, IpPermissions))
        if self.remove_answer is not None:
            raise ClientError({"Error": {"Code": self.remove_answer}}, "RevokeSecurityGroupIngress")
        self.rule_present = False

    def get_paginator(self, name):
        assert name == "describe_security_group_rules"
        group = self

        class Pages:
            def paginate(self, Filters):
                rule = {
                    "IsEgress": False,
                    "IpProtocol": rules.RISKY_PROTOCOL,
                    "FromPort": rules.RISKY_PORT,
                    "ToPort": rules.RISKY_PORT,
                    "CidrIpv4": rules.RISKY_CIDR,
                }
                return [{"SecurityGroupRules": [rule] if group.rule_present else []}]

        return Pages()


@pytest.fixture
def group(monkeypatch):
    def install(**settings):
        stand_in = Group(**settings)
        monkeypatch.setattr(fix, "ec2", lambda: stand_in)
        return stand_in

    return install


def test_removing_the_rule_removes_only_the_fixed_rule_and_reports_it_gone(group):
    ec2 = group()

    assert fix.remove_planted_rule("sg-human") is True
    assert ec2.removals == [("sg-human", [rules.fix_permission()])]


def test_a_rule_that_is_already_gone_is_the_result_that_was_wanted(group):
    # Two things closed the same door at the same moment. The second one is
    # told the rule is not there, which is fine.
    group(rule_present=False, remove_answer="InvalidPermission.NotFound")

    assert fix.remove_planted_rule("sg-human") is True


def test_already_gone_is_still_checked_by_looking_again(group):
    # EC2 says there was nothing to remove, yet the rule is listed. The
    # second look decides, so this is reported as not fixed.
    group(rule_present=True, remove_answer="InvalidPermission.NotFound")

    assert fix.remove_planted_rule("sg-human") is False


def test_any_other_refusal_is_still_an_error(group):
    group(remove_answer="UnauthorizedOperation")

    with pytest.raises(ClientError):
        fix.remove_planted_rule("sg-human")
