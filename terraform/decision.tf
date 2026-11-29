###############################################################################
# The decision
#
# Records a person's approve or reject on a human arm run, then closes the
# rule. See src/trust_gap/decision.py for the steps.
#
# The public API calls it, and so does the trial script when it answers for
# the human arm.
###############################################################################

resource "aws_cloudwatch_log_group" "decision" {
  name              = "/aws/lambda/${var.project_name}-decision"
  retention_in_days = var.log_retention_days
}

resource "aws_iam_role" "decision" {
  name               = "${var.project_name}-decision"
  description        = "Execution role for the decision function."
  assume_role_policy = data.aws_iam_policy_document.lambda_assume_role.json
}

data "aws_iam_policy_document" "decision" {
  statement {
    sid    = "WriteOwnLogs"
    effect = "Allow"

    actions = [
      "logs:CreateLogStream",
      "logs:PutLogEvents",
    ]

    resources = ["${aws_cloudwatch_log_group.decision.arn}:*"]
  }

  # Narrower than the detector. A person only ever decides on the human arm,
  # so this role can remove a rule from that one group and no other.
  statement {
    sid       = "RemoveRuleFromHumanGroupOnly"
    effect    = "Allow"
    actions   = ["ec2:RevokeSecurityGroupIngress"]
    resources = [aws_security_group.arm["human"].arn]
  }

  # Read only. EC2 does not allow this action to be limited to named groups.
  statement {
    sid       = "ReadGroupRules"
    effect    = "Allow"
    actions   = ["ec2:DescribeSecurityGroupRules"]
    resources = ["*"]
  }

  statement {
    sid    = "UpdateRunsTable"
    effect = "Allow"

    actions = [
      "dynamodb:UpdateItem",
      "dynamodb:DeleteItem",
    ]

    resources = [aws_dynamodb_table.runs.arn]
  }
}

resource "aws_iam_role_policy" "decision" {
  name   = "${var.project_name}-decision"
  role   = aws_iam_role.decision.id
  policy = data.aws_iam_policy_document.decision.json
}

resource "aws_lambda_function" "decision" {
  function_name = "${var.project_name}-decision"
  description   = "Records approve or reject on a human arm run, then closes the rule."
  role          = aws_iam_role.decision.arn

  filename         = data.archive_file.functions.output_path
  source_code_hash = data.archive_file.functions.output_base64sha256

  handler       = "trust_gap.decision.handler"
  runtime       = local.lambda_runtime
  architectures = local.lambda_architectures

  timeout     = 15
  memory_size = 256

  environment {
    variables = {
      TABLE_NAME = aws_dynamodb_table.runs.name
      GROUP_IDS  = local.group_ids_json
      LOG_LEVEL  = "INFO"
    }
  }

  depends_on = [
    aws_iam_role_policy.decision,
    aws_cloudwatch_log_group.decision,
  ]
}
