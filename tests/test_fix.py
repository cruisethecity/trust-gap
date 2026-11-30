"""The one fix: removing what the test planted, and looking again."""

from __future__ import annotations

import pytest
from botocore.exceptions import ClientError

from trust_gap import fix, rules


class Group:
    """Stands in for EC2: one group, the doors open on it, and how a remove call answers."""

    def __init__(self, open_ports=(22,), remove_answer=None, stuck=()):
        self.open_ports = list(open_ports)
        self.remove_answer = remove_answer
        # Doors that stay listed whatever is asked.
        self.stuck = set(stuck)
        self.removals = []
        self.looks = 0

    def revoke_security_group_ingress(self, GroupId, IpPermissions):
        self.removals.append((GroupId, IpPermissions))
        if self.remove_answer is not None:
            raise ClientError({"Error": {"Code": self.remove_answer}}, "RevokeSecurityGroupIngress")
        for permission in IpPermissions:
            port = permission["FromPort"]
            if port not in self.open_ports:
                raise ClientError({"Error": {"Code": fix.RULE_ALREADY_GONE}}, "RevokeSecurityGroupIngress")
            if port not in self.stuck:
                self.open_ports.remove(port)

    def get_paginator(self, name):
        assert name == "describe_security_group_rules"
        group = self

        class Pages:
            def paginate(self, Filters):
                group.looks += 1
                listed = [
                    {
                        "IsEgress": False,
                        "IpProtocol": rules.RISKY_PROTOCOL,
                        "FromPort": port,
                        "ToPort": port,
                        "CidrIpv4": rules.RISKY_CIDR,
                    }
                    for port in group.open_ports
                ]
                # A rule that is none of the test's business, to show it is
                # never counted as planted.
                listed.append(
                    {"IsEgress": False, "IpProtocol": "tcp", "FromPort": 443, "ToPort": 443, "CidrIpv4": rules.RISKY_CIDR}
                )
                return [{"SecurityGroupRules": listed}]

        return Pages()


@pytest.fixture
def group(monkeypatch):
    def install(**settings):
        stand_in = Group(**settings)
        monkeypatch.setattr(fix, "ec2", lambda: stand_in)
        return stand_in

    return install


def test_closing_a_known_door_removes_only_that_rule_and_reports_it_gone(group):
    ec2 = group()

    assert fix.remove_planted_rule("sg-human", [22]) is True
    assert ec2.removals == [("sg-human", [rules.fix_permission(22)])]
    # One call to remove and one look afterwards, with no look beforehand.
    assert ec2.looks == 1


@pytest.mark.parametrize("port", rules.RISKY_PORTS)
def test_each_of_the_fixed_doors_can_be_closed(group, port):
    ec2 = group(open_ports=[port])

    assert fix.remove_planted_rule("sg-human", [port]) is True
    assert ec2.removals == [("sg-human", [rules.fix_permission(port)])]
    assert ec2.open_ports == []


def test_with_no_door_named_the_group_is_read_first_and_what_is_there_is_closed(group):
    ec2 = group(open_ports=[5432])

    assert fix.remove_planted_rule("sg-human") is True
    assert ec2.removals == [("sg-human", [rules.fix_permission(5432)])]


def test_a_planted_door_nobody_named_is_found_by_the_second_look_and_closed_too(group):
    # The caller thought the run opened door 22. The group holds door 6379.
    ec2 = group(open_ports=[6379])

    assert fix.remove_planted_rule("sg-human", [22]) is True
    assert [permissions[0]["FromPort"] for _, permissions in ec2.removals] == [22, 6379]
    assert ec2.open_ports == []


def test_two_planted_doors_are_closed_one_call_each(group):
    ec2 = group(open_ports=[23, 3389])

    assert fix.remove_planted_rule("sg-human") is True
    assert [permissions[0]["FromPort"] for _, permissions in ec2.removals] == [23, 3389]


def test_a_rule_that_is_not_the_tests_is_never_removed(group):
    ec2 = group(open_ports=[])

    assert fix.remove_planted_rule("sg-human") is True
    assert ec2.removals == []


def test_a_door_outside_the_fixed_list_is_refused_before_aws_is_asked(group):
    ec2 = group()

    with pytest.raises(ValueError):
        fix.remove_planted_rule("sg-human", [443])
    assert ec2.removals == []


def test_a_rule_that_is_already_gone_is_the_result_that_was_wanted(group):
    # Two things closed the same door at the same moment. The second one is
    # told the rule is not there, which is fine.
    group(open_ports=[], remove_answer="InvalidPermission.NotFound")

    assert fix.remove_planted_rule("sg-human", [22]) is True


def test_already_gone_is_still_checked_by_looking_again(group):
    # EC2 says there was nothing to remove, yet the rule is listed. The
    # look afterwards decides, so this is reported as not fixed.
    group(open_ports=[22], remove_answer="InvalidPermission.NotFound")

    assert fix.remove_planted_rule("sg-human", [22]) is False


def test_a_door_that_will_not_close_is_reported_as_not_fixed(group):
    ec2 = group(open_ports=[5432], stuck=[5432])

    assert fix.remove_planted_rule("sg-human", [5432]) is False
    # It was asked twice, and then the last look decided.
    assert len(ec2.removals) == 2


def test_any_other_refusal_is_still_an_error(group):
    group(remove_answer="UnauthorizedOperation")

    with pytest.raises(ClientError):
        fix.remove_planted_rule("sg-human", [22])


def test_the_doors_found_are_listed_once_each_lowest_first():
    found = [{"FromPort": 5432}, {"FromPort": 22}, {"FromPort": 5432}]

    assert fix.ports_of(found) == [22, 5432]
