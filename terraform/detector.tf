###############################################################################
# The detector
#
# Runs each time the watcher rule matches. It reads the changed group back
# from AWS, stamps the time it noticed, and on the auto arm removes the
# planted rule. See src/trust_gap/detector.py for the steps.
###############################################################################

resource "aws_cloudwatch_log_group" "detector" {
  name              = "/aws/lambda/${var.project_name}-detector"
  retention_in_days = var.log_retention_days
}

resource "aws_iam_role" "detector" {
  name               = "${var.project_name}-detector"
  description        = "Execution role for the detector function."
  assume_role_policy = data.aws_iam_policy_document.lambda_assume_role.json
}

data "aws_iam_policy_document" "detector" {
  statement {
    sid    = "WriteOwnLogs"
    effect = "Allow"

    actions = [
      "logs:CreateLogStream",
      "logs:PutLogEvents",
    ]

    resources = ["${aws_cloudwatch_log_group.detector.arn}:*"]
  }

  # The mirror image of the opener. The detector can remove an inbound rule
  # from the two demo groups and cannot add one anywhere.
  statement {
    sid       = "RemoveRuleFromDemoGroupsOnly"
    effect    = "Allow"
    actions   = ["ec2:RevokeSecurityGroupIngress"]
    resources = local.group_arns
  }

  # Listing rules is read only, and EC2 does not allow this action to be
  # limited to named groups, so the resource has to be a wildcard. It means
  # this function can read the rules of any group in the account, though it
  # can change only the two demo groups. The same read is given to the other
  # two functions that close rules, the decision and the sweeper. It is the
  # only kind of wildcard in the project. The code filters to the demo groups.
  statement {
    sid       = "ReadGroupRules"
    effect    = "Allow"
    actions   = ["ec2:DescribeSecurityGroupRules"]
    resources = ["*"]
  }

  # Update to stamp times on a run, Delete to release the lock.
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

resource "aws_iam_role_policy" "detector" {
  name   = "${var.project_name}-detector"
  role   = aws_iam_role.detector.id
  policy = data.aws_iam_policy_document.detector.json
}

resource "aws_lambda_function" "detector" {
  function_name = "${var.project_name}-detector"
  description   = "Notices the planted rule and, on the auto arm, removes it."
  role          = aws_iam_role.detector.arn

  filename         = data.archive_file.functions.output_path
  source_code_hash = data.archive_file.functions.output_base64sha256

  handler       = "trust_gap.detector.handler"
  runtime       = local.lambda_runtime
  architectures = local.lambda_architectures

  # More memory also means more CPU, which shortens the first run after an
  # idle spell. That start up time is part of the measured time to fix.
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
    aws_iam_role_policy.detector,
    aws_cloudwatch_log_group.detector,
  ]
}

# Lets the watcher rule, and only that rule, invoke the detector.
resource "aws_lambda_permission" "watcher_invokes_detector" {
  statement_id  = "AllowWatcherRule"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.detector.function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.group_opened.arn
}

resource "aws_cloudwatch_event_target" "detector" {
  rule      = aws_cloudwatch_event_rule.group_opened.name
  target_id = "detector"
  arn       = aws_lambda_function.detector.arn

  depends_on = [aws_lambda_permission.watcher_invokes_detector]
}
