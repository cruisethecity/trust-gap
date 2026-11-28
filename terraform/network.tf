###############################################################################
# The demo network
#
# This is the thing that gets broken on purpose. It is built so that breaking
# it harms nothing:
#
#   * The VPC has no internet gateway, so nothing inside it can be reached
#     from the internet and nothing inside it can reach out.
#   * It has no subnets, so no machine can ever be placed in it.
#   * The two security groups are attached to nothing.
#
# A security group is a list of firewall rules. The test adds one risky rule
# to one of these groups, port 22 open to every address, and then times how
# long it takes to be removed. Because the group guards nothing, the rule
# exposes nothing.
#
# One group per arm of the test. Keeping them apart means an automatic run
# and a human run can never be mistaken for each other.
###############################################################################

locals {
  # The two arms of the test. Every later piece loops over this same list.
  arms = toset(["auto", "human"])
}

resource "aws_vpc" "demo" {
  # A small private range. Nothing routes to it, so the choice only has to
  # avoid the account's default VPC range.
  cidr_block = "10.99.0.0/24"

  enable_dns_support   = false
  enable_dns_hostnames = false

  tags = {
    Name = "${var.project_name}-demo"
  }
}

resource "aws_security_group" "arm" {
  for_each = local.arms

  name        = "${var.project_name}-${each.key}"
  description = "Demo group for the ${each.key} arm. Attached to nothing and protects nothing."
  vpc_id      = aws_vpc.demo.id

  # No ingress or egress blocks, on purpose.
  #
  # Rules written here would be owned by Terraform, and the next apply would
  # treat the test's own rule as drift and fight it. Leaving both out means
  # Terraform creates the group empty and then leaves its rules alone, so the
  # only things that add or remove rules are the test's own functions.

  tags = {
    Name = "${var.project_name}-${each.key}"
    Arm  = each.key
  }
}
