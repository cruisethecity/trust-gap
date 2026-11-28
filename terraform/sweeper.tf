###############################################################################
# The sweeper
#
# A timer wakes it every minute. It closes any planted rule that has been open
# longer than the limit and frees any lock that has been held longer than the
# limit. See src/trust_gap/sweeper.py for the steps.
#
# It is the backstop. The detector and the decision function are expected to
# close every rule themselves. This exists for the times they do not: a
# function that failed, an event that never arrived, a person who walked away.
#
# Longest a rule can stay open: the limit plus one timer interval.
###############################################################################

resource "aws_cloudwatch_log_group" "sweeper" {
  name              = "/aws/lambda/${var.project_name}-sweeper"
  retention_in_days = var.log_retention_days
}

resource "aws_iam_role" "sweeper" {
  name               = "${var.project_name}-sweeper"
  description        = "Execution role for the sweeper function."
  assume_role_policy = data.aws_iam_policy_document.lambda_assume_role.json
}

data "aws_iam_policy_document" "sweeper" {
  statement {
    sid    = "WriteOwnLogs"
    effect = "Allow"

    actions = [
      "logs:CreateLogStream",
      "logs:PutLogEvents",
    ]

    resources = ["${aws_cloudwatch_log_group.sweeper.arn}:*"]
  }

  # Remove only. The function that runs unattended every minute is the one
  # that most needs to be unable to open anything.
  statement {
    sid       = "RemoveRuleFromDemoGroupsOnly"
    effect    = "Allow"
    actions   = ["ec2:RevokeSecurityGroupIngress"]
    resources = local.group_arns
  }

  # Read only. EC2 does not allow this action to be limited to named groups.
  statement {
    sid       = "ReadGroupRules"
    effect    = "Allow"
    actions   = ["ec2:DescribeSecurityGroupRules"]
    resources = ["*"]
  }

  # Get to read a run's open time and the lock, Update to mark a run timed
  # out, Delete to release the lock.
  statement {
    sid    = "ReadAndUpdateRunsTable"
    effect = "Allow"

    actions = [
      "dynamodb:GetItem",
      "dynamodb:UpdateItem",
      "dynamodb:DeleteItem",
    ]

    resources = [aws_dynamodb_table.runs.arn]
  }
}

resource "aws_iam_role_policy" "sweeper" {
  name   = "${var.project_name}-sweeper"
  role   = aws_iam_role.sweeper.id
  policy = data.aws_iam_policy_document.sweeper.json
}

resource "aws_lambda_function" "sweeper" {
  function_name = "${var.project_name}-sweeper"
  description   = "Closes any planted rule left open past the limit and frees stale locks."
  role          = aws_iam_role.sweeper.arn

  filename         = data.archive_file.functions.output_path
  source_code_hash = data.archive_file.functions.output_base64sha256

  handler       = "trust_gap.sweeper.handler"
  runtime       = local.lambda_runtime
  architectures = local.lambda_architectures

  timeout     = 30
  memory_size = 256

  environment {
    variables = {
      TABLE_NAME       = aws_dynamodb_table.runs.name
      GROUP_IDS        = local.group_ids_json
      MAX_OPEN_SECONDS = tostring(var.max_open_seconds)
      LOG_LEVEL        = "INFO"
    }
  }

  depends_on = [
    aws_iam_role_policy.sweeper,
    aws_cloudwatch_log_group.sweeper,
  ]
}

resource "aws_cloudwatch_event_rule" "sweep" {
  name                = "${var.project_name}-sweep"
  description         = "Wakes the sweeper every minute."
  schedule_expression = "rate(1 minute)"
}

resource "aws_lambda_permission" "timer_invokes_sweeper" {
  statement_id  = "AllowSweepTimer"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.sweeper.function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.sweep.arn
}

resource "aws_cloudwatch_event_target" "sweeper" {
  rule      = aws_cloudwatch_event_rule.sweep.name
  target_id = "sweeper"
  arn       = aws_lambda_function.sweeper.arn

  depends_on = [aws_lambda_permission.timer_invokes_sweeper]
}
