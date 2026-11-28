###############################################################################
# The watcher
#
# An EventBridge rule. EventBridge is a message router: AWS services publish
# events to it, and a rule picks out the ones that match a pattern and passes
# them on to a target.
#
# This rule matches exactly one thing: a successful call that adds an inbound
# rule to one of the two demo security groups. Changes to any other group in
# the account do not match and go nowhere.
#
# The pattern only narrows what arrives. It is not the safety check. The
# detector reads the group back from AWS and decides for itself.
###############################################################################

resource "aws_cloudwatch_event_rule" "group_opened" {
  name        = "${var.project_name}-group-opened"
  description = "An inbound rule was added to one of the two demo security groups."

  event_pattern = jsonencode({
    source      = ["aws.ec2"]
    detail-type = ["AWS API Call via CloudTrail"]

    detail = {
      eventSource = ["ec2.amazonaws.com"]
      eventName   = ["AuthorizeSecurityGroupIngress"]

      # A call that AWS refused still gets recorded, with an error code. Those
      # changed nothing, so they are left out.
      errorCode = [{ exists = false }]

      requestParameters = {
        groupId = [for group in aws_security_group.arm : group.id]
      }
    }
  })
}

# Every matched event is also written to a log, as received. This is the
# evidence that the watcher saw the change, and it is how the delay between
# the change and the notice gets measured.
resource "aws_cloudwatch_log_group" "watcher" {
  name              = "/aws/events/${var.project_name}-watcher"
  retention_in_days = var.log_retention_days
}

data "aws_iam_policy_document" "watcher_log" {
  statement {
    sid    = "EventBridgeWritesWatcherLog"
    effect = "Allow"

    actions = [
      "logs:CreateLogStream",
      "logs:PutLogEvents",
    ]

    resources = ["${aws_cloudwatch_log_group.watcher.arn}:*"]

    principals {
      type = "Service"

      identifiers = [
        "events.amazonaws.com",
        "delivery.logs.amazonaws.com",
      ]
    }
  }
}

resource "aws_cloudwatch_log_resource_policy" "watcher" {
  policy_name     = "${var.project_name}-watcher"
  policy_document = data.aws_iam_policy_document.watcher_log.json
}

resource "aws_cloudwatch_event_target" "watcher_log" {
  rule      = aws_cloudwatch_event_rule.group_opened.name
  target_id = "watcher-log"
  arn       = aws_cloudwatch_log_group.watcher.arn

  depends_on = [aws_cloudwatch_log_resource_policy.watcher]
}
