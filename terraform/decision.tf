###############################################################################
# The decision
#
# Records a person's approve or reject on a human arm run, then closes the
# rule. See src/trust_gap/decision.py for the steps.
#
# The public API calls it, and so does the trial script when it answers for
# the human arm.
#
# It also calls itself. On a run where a wrong call leaves the door open for
# a while, the first run of the function records the answer and starts a
# second run without waiting for it. The second one sleeps until the penalty
# is over, closes the door and gives the arm back.
###############################################################################

locals {
  # Written out by name and not read from the function below. The function
  # depends on its role, so a policy on that role cannot depend on the
  # function without the two waiting on each other.
  decision_function_arn = "arn:aws:lambda:${var.aws_region}:${local.account_id}:function:${var.project_name}-decision"
}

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

  # Update to record answers and stamp times, Delete to release the lock,
  # Get so the second run can read back the run it was started for. One
  # table, no scans.
  statement {
    sid    = "UpdateRunsTable"
    effect = "Allow"

    actions = [
      "dynamodb:GetItem",
      "dynamodb:UpdateItem",
      "dynamodb:DeleteItem",
    ]

    resources = [aws_dynamodb_table.runs.arn]
  }

  # Start its own second run, and nothing else. It cannot call the opener or
  # any other function.
  statement {
    sid       = "StartItsOwnSecondRun"
    effect    = "Allow"
    actions   = ["lambda:InvokeFunction"]
    resources = [local.decision_function_arn]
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

  # The second run sleeps for the length of the penalty before it closes the
  # door, so the function has to be allowed to run that long and a little
  # more.
  timeout     = 15 + var.wrong_call_penalty_seconds
  memory_size = 256

  environment {
    variables = {
      TABLE_NAME = aws_dynamodb_table.runs.name
      GROUP_IDS  = local.group_ids_json
      LOG_LEVEL  = "INFO"

      # Read only here, so that a door is never held open past the point
      # where the sweeper's limit would close it anyway.
      MAX_OPEN_SECONDS = tostring(var.max_open_seconds)
    }
  }

  depends_on = [
    aws_iam_role_policy.decision,
    aws_cloudwatch_log_group.decision,
  ]
}

# How the second run is delivered. It is started without being waited for, so
# AWS holds it in a queue. If it cannot be handed over within a minute it is
# dropped, and if it fails it is tried once more. Past that the sweeper is
# what closes the door.
resource "aws_lambda_function_event_invoke_config" "decision" {
  function_name                = aws_lambda_function.decision.function_name
  maximum_event_age_in_seconds = 60
  maximum_retry_attempts       = 1
}
