###############################################################################
# The code package
#
# Every function in this project is a different entry point into the same
# small Python package, src/trust_gap. It is zipped once and each Lambda is
# pointed at its own handler inside it.
#
# One package means the fixed facts of the test, in rules.py, exist in exactly
# one place. The function that plants the rule and the function that removes
# it read the same constants, so they cannot drift apart.
#
# The AWS library the code uses, boto3, is already present in the Lambda
# Python runtime, so the zip holds only this project's own files.
###############################################################################

data "archive_file" "functions" {
  type        = "zip"
  source_dir  = "${path.module}/../src"
  output_path = "${path.module}/.build/functions.zip"

  excludes = [
    "__pycache__",
    "**/__pycache__",
    "**/*.pyc",
    ".pytest_cache",
  ]
}

locals {
  # Shared by every function so they are built and run the same way.
  lambda_runtime       = "python3.14"
  lambda_architectures = ["arm64"]

  # Security group ARNs, the full AWS names of the two demo groups. These are
  # what the permissions below are limited to.
  group_arns = [for group in aws_security_group.arm : group.arn]

  # The same groups as a small JSON map, arm name to group id, handed to the
  # functions through their environment.
  group_ids_json = jsonencode({ for arm, group in aws_security_group.arm : arm => group.id })
}

# The one trust statement every function role shares: only the Lambda service
# may use the role.
data "aws_iam_policy_document" "lambda_assume_role" {
  statement {
    sid     = "LambdaServiceAssumeRole"
    effect  = "Allow"
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}
