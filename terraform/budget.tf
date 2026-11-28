###############################################################################
# The spending alarm
#
# One budget for the whole AWS account. It sends an email when the month's
# real spend passes 80 percent of the limit, and again if AWS forecasts the
# month will end over it.
#
# It covers the account, not only this project, because a surprise bill is a
# surprise wherever it comes from.
#
# The address is passed in as a variable and is never written in this
# repository. Set it in terraform.tfvars, which git ignores.
###############################################################################

resource "aws_budgets_budget" "monthly" {
  name         = "${var.project_name}-monthly"
  budget_type  = "COST"
  limit_amount = tostring(var.monthly_budget_usd)
  limit_unit   = "USD"
  time_unit    = "MONTHLY"

  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 80
    threshold_type             = "PERCENTAGE"
    notification_type          = "ACTUAL"
    subscriber_email_addresses = [var.budget_email]
  }

  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 100
    threshold_type             = "PERCENTAGE"
    notification_type          = "FORECASTED"
    subscriber_email_addresses = [var.budget_email]
  }
}
