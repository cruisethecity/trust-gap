###############################################################################
# The hourly run
#
# Once an hour, EventBridge Scheduler starts one run on the auto arm with the
# source "schedule". Nobody has to be watching. This is what builds the data
# set, and it is a standing test that the automatic fix still works.
#
# Only the auto arm is scheduled. A human arm run with no human would just
# sit until the sweeper closed it, and would say nothing about people.
###############################################################################

data "aws_iam_policy_document" "scheduler_assume_role" {
  statement {
    sid     = "SchedulerServiceAssumeRole"
    effect  = "Allow"
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["scheduler.amazonaws.com"]
    }

    # Only schedules in this account may use the role.
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [local.account_id]
    }
  }
}

resource "aws_iam_role" "hourly_run" {
  name               = "${var.project_name}-hourly-run"
  description        = "Lets the hourly schedule start the opener."
  assume_role_policy = data.aws_iam_policy_document.scheduler_assume_role.json
}

# The schedule can start the opener and do nothing else.
data "aws_iam_policy_document" "hourly_run" {
  statement {
    sid       = "StartOpenerOnly"
    effect    = "Allow"
    actions   = ["lambda:InvokeFunction"]
    resources = [aws_lambda_function.opener.arn]
  }
}

resource "aws_iam_role_policy" "hourly_run" {
  name   = "${var.project_name}-hourly-run"
  role   = aws_iam_role.hourly_run.id
  policy = data.aws_iam_policy_document.hourly_run.json
}

resource "aws_scheduler_schedule" "hourly_run" {
  name        = "${var.project_name}-hourly-run"
  description = "Starts one auto arm run every hour."
  state       = var.hourly_run_enabled ? "ENABLED" : "DISABLED"

  schedule_expression = "rate(1 hour)"

  flexible_time_window {
    mode = "OFF"
  }

  target {
    arn      = aws_lambda_function.opener.arn
    role_arn = aws_iam_role.hourly_run.arn

    # The same two fixed words any other caller sends. The opener checks them
    # against its own lists like everyone else's.
    input = jsonencode({
      arm    = "auto"
      source = "schedule"
    })

    # A missed hour is just a missing data point. Do not retry it later and
    # bunch runs together.
    retry_policy {
      maximum_retry_attempts = 0
    }
  }

  depends_on = [aws_iam_role_policy.hourly_run]
}
