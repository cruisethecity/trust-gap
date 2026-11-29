###############################################################################
# The opener
#
# Starts one run of the test. It plants the risky rule on one arm's security
# group and writes the run's row. See src/trust_gap/opener.py for the steps.
#
# Nothing triggers it yet. Until the schedule and the API exist, it only runs
# when invoked by hand.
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

# Least privilege. Three statements, each naming exact resources. There is no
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
  # day's count of public runs, Delete to release the lock. One table, no reads of other tables, no scans.
  statement {
    sid    = "WriteRunsTable"
    effect = "Allow"

    actions = [
      "dynamodb:PutItem",
      "dynamodb:UpdateItem",
      "dynamodb:DeleteItem",
    ]

    resources = [aws_dynamodb_table.runs.arn]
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

  timeout     = 10
  memory_size = 128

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
    }
  }

  depends_on = [
    aws_iam_role_policy.opener,
    aws_cloudwatch_log_group.opener,
  ]
}
