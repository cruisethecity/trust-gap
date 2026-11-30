###############################################################################
# The opener
#
# Starts one run of the test. It plants the risky rule on one arm's security
# group and writes the run's row. See src/trust_gap/opener.py for the steps.
#
# The rule it plants is one of six fixed doors. AWS does not let a permission
# to add a rule be limited by port number, so that list is enforced in the
# code, in src/trust_gap/rules.py, and not in the role below. What the role
# does enforce is where: the two demo groups and nowhere else.
#
# Three things call it: the public API when someone presses the button, the
# hourly schedule, and the trial script run by hand.
###############################################################################

resource "aws_cloudwatch_log_group" "opener" {
  name              = "/aws/lambda/${var.project_name}-opener"
  retention_in_days = var.log_retention_days
}

resource "aws_iam_role" "opener" {
  name               = "${var.project_name}-opener"
  description        = "Execution role for the opener function."
  assume_role_policy = data.aws_iam_policy_document.lambda_assume_role.json
}

# Least privilege. Four statements, each naming exact resources. There is no
# wildcard resource and no managed policy attached.
data "aws_iam_policy_document" "opener" {
  statement {
    sid    = "WriteOwnLogs"
    effect = "Allow"

    actions = [
      "logs:CreateLogStream",
      "logs:PutLogEvents",
    ]

    resources = ["${aws_cloudwatch_log_group.opener.arn}:*"]
  }

  # The opener can add an inbound rule, and only to the two demo groups. It
  # cannot remove rules, cannot touch any other group in the account, and
  # cannot create or change groups.
  statement {
    sid       = "AddRuleToDemoGroupsOnly"
    effect    = "Allow"
    actions   = ["ec2:AuthorizeSecurityGroupIngress"]
    resources = local.group_arns
  }

  # Put for new rows and the lock, Update to stamp times and to add to the
  # day's counts, Delete to release the lock, Get to read back a run it
  # prepared before opening it. One table, no scans.
  statement {
    sid    = "WriteRunsTable"
    effect = "Allow"

    actions = [
      "dynamodb:GetItem",
      "dynamodb:PutItem",
      "dynamodb:UpdateItem",
      "dynamodb:DeleteItem",
    ]

    resources = [aws_dynamodb_table.runs.arn]
  }

  # Ask one model to name the door. This names the one inference profile
  # and the models behind it. The opener cannot call any other model.
  statement {
    sid       = "CallTheOneModel"
    effect    = "Allow"
    actions   = ["bedrock:InvokeModel"]
    resources = local.model_arns
  }
}

resource "aws_iam_role_policy" "opener" {
  name   = "${var.project_name}-opener"
  role   = aws_iam_role.opener.id
  policy = data.aws_iam_policy_document.opener.json
}

resource "aws_lambda_function" "opener" {
  function_name = "${var.project_name}-opener"
  description   = "Plants the risky rule on one demo security group and records the run."
  role          = aws_iam_role.opener.arn

  filename         = data.archive_file.functions.output_path
  source_code_hash = data.archive_file.functions.output_base64sha256

  handler       = "trust_gap.opener.handler"
  runtime       = local.lambda_runtime
  architectures = local.lambda_architectures

  # Long enough to wait for the model once and still open the door. The
  # model client gives up well inside this. See ai.py.
  timeout     = 15
  memory_size = 256

  environment {
    variables = {
      TABLE_NAME = aws_dynamodb_table.runs.name
      GROUP_IDS  = local.group_ids_json
      LOG_LEVEL  = "INFO"

      # Share of public human arm runs shown a planted wrong note.
      PLANTED_RATE = tostring(var.planted_rate)

      # The ceiling on runs started by the public in one day, and the hour
      # of UTC the count starts again.
      DAILY_PUBLIC_RUN_LIMIT = tostring(var.daily_public_run_limit)
      DAY_RESET_UTC_HOUR     = tostring(var.day_reset_utc_hour)

      # The model that names the door, its switch, and its daily ceiling.
      AI_ENABLED          = tostring(var.ai_enabled)
      AI_MODEL_ID         = var.ai_model_id
      DAILY_AI_CALL_LIMIT = tostring(var.daily_ai_call_limit)

      # Public sources that are switched off for now. Empty means none.
      PAUSED_SOURCES = join(",", var.paused_sources)

      # Public sources whose runs are set in a situation. Empty means none,
      # and then every run opens the default door.
      SITUATION_SOURCES = join(",", var.situation_sources)

      # Public sources where a wrong call leaves the door open, and for how
      # long. Empty means nowhere. The opener only writes this on the run.
      # The decision function is what acts on it.
      PENALTY_SOURCES            = join(",", var.penalty_sources)
      WRONG_CALL_PENALTY_SECONDS = tostring(var.wrong_call_penalty_seconds)
    }
  }

  depends_on = [
    aws_iam_role_policy.opener,
    aws_cloudwatch_log_group.opener,
  ]
}
