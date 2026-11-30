###############################################################################
# The public API
#
# The only part of the project reachable from the internet. An API Gateway
# HTTP API with six routes, all handled by one function. See
# src/trust_gap/api.py for what each route accepts.
#
# Four layers limit what a stranger can do here:
#
# 1. Throttling. Each route has its own request rate, set below. Starting a
#    run is the tightest.
# 2. The API function's role has no EC2 permission. It can call the opener
#    and the decision function and read the runs table. Nothing else.
# 3. The opener and the decision function check their input again, and the
#    lock allows one run per arm at a time.
# 4. A ceiling on runs per day, kept by the opener, and a ceiling on how many
#    copies of the API function may run at once.
###############################################################################

locals {
  # route key => requests per second, and how many may arrive in one burst.
  api_routes = {
    "POST /runs"                 = { rate = 1, burst = 2 }
    "POST /pairs"                = { rate = 1, burst = 2 }
    "POST /runs/{id}/decision"   = { rate = 2, burst = 4 }
    "POST /runs/{id}/confidence" = { rate = 2, burst = 4 }
    "GET /runs/{id}"             = { rate = 10, burst = 20 }
    "GET /summary"               = { rate = 5, burst = 10 }
  }
}

resource "aws_cloudwatch_log_group" "api" {
  name              = "/aws/lambda/${var.project_name}-api"
  retention_in_days = var.log_retention_days
}

resource "aws_iam_role" "api" {
  name               = "${var.project_name}-api"
  description        = "Execution role for the public API function."
  assume_role_policy = data.aws_iam_policy_document.lambda_assume_role.json
}

data "aws_iam_policy_document" "api" {
  statement {
    sid    = "WriteOwnLogs"
    effect = "Allow"

    actions = [
      "logs:CreateLogStream",
      "logs:PutLogEvents",
    ]

    resources = ["${aws_cloudwatch_log_group.api.arn}:*"]
  }

  # The public function cannot touch a security group. It can only ask these
  # two functions to do their one job each.
  statement {
    sid     = "CallOpenerAndDecisionOnly"
    effect  = "Allow"
    actions = ["lambda:InvokeFunction"]

    resources = [
      aws_lambda_function.opener.arn,
      aws_lambda_function.decision.arn,
    ]
  }

  # Read only. Get for one run, Scan for the summary. No writes.
  statement {
    sid    = "ReadRunsTable"
    effect = "Allow"

    actions = [
      "dynamodb:GetItem",
      "dynamodb:Scan",
    ]

    resources = [aws_dynamodb_table.runs.arn]
  }
}

resource "aws_iam_role_policy" "api" {
  name   = "${var.project_name}-api"
  role   = aws_iam_role.api.id
  policy = data.aws_iam_policy_document.api.json
}

resource "aws_lambda_function" "api" {
  function_name = "${var.project_name}-api"
  description   = "Public API. Starts runs, records decisions and serves the tally."
  role          = aws_iam_role.api.arn

  filename         = data.archive_file.functions.output_path
  source_code_hash = data.archive_file.functions.output_base64sha256

  handler       = "trust_gap.api.handler"
  runtime       = local.lambda_runtime
  architectures = local.lambda_architectures

  timeout     = 20
  memory_size = 256

  # A hard ceiling on how many copies of this function run at once. However
  # hard the public API is hit, it cannot run more than this, and it cannot
  # crowd out anything else in the account.
  reserved_concurrent_executions = var.api_max_concurrency

  environment {
    variables = {
      TABLE_NAME        = aws_dynamodb_table.runs.name
      OPENER_FUNCTION   = aws_lambda_function.opener.function_name
      DECISION_FUNCTION = aws_lambda_function.decision.function_name
      LOG_LEVEL         = "INFO"

      # Read only here, to report today's count against the ceiling. The
      # opener is what enforces it.
      DAILY_PUBLIC_RUN_LIMIT = tostring(var.daily_public_run_limit)
      DAY_RESET_UTC_HOUR     = tostring(var.day_reset_utc_hour)

      # Read only here too: whether the model is on, today's count of calls
      # to it, and the list prices used to show a calculated cost. This
      # function has no permission to call the model.
      AI_ENABLED                  = tostring(var.ai_enabled)
      AI_MODEL_ID                 = var.ai_model_id
      DAILY_AI_CALL_LIMIT         = tostring(var.daily_ai_call_limit)
      PAUSED_SOURCES              = join(",", var.paused_sources)
      SITUATION_SOURCES           = join(",", var.situation_sources)
      PENALTY_SOURCES             = join(",", var.penalty_sources)
      WRONG_CALL_PENALTY_SECONDS  = tostring(var.wrong_call_penalty_seconds)
      AI_INPUT_PRICE_PER_MILLION  = tostring(var.ai_input_price_per_million)
      AI_OUTPUT_PRICE_PER_MILLION = tostring(var.ai_output_price_per_million)
      AI_PRICE_AS_OF              = var.ai_price_as_of
    }
  }

  depends_on = [
    aws_iam_role_policy.api,
    aws_cloudwatch_log_group.api,
  ]
}

resource "aws_apigatewayv2_api" "public" {
  name          = "${var.project_name}-api"
  description   = "Public API for the trust gap test."
  protocol_type = "HTTP"

  # Which web pages a browser will let call this API. Handled here and not in
  # the function so that a throttled request, which never reaches the
  # function, still carries the headers a browser needs to read the answer.
  cors_configuration {
    # The fixed list, plus the address the two screens are served from. See
    # screens.tf.
    allow_origins = concat(
      var.allowed_origins,
      ["https://${aws_cloudfront_distribution.screens.domain_name}"],
    )
    allow_methods = ["GET", "POST", "OPTIONS"]
    allow_headers = ["content-type"]
    max_age       = 600
  }
}

resource "aws_apigatewayv2_integration" "api" {
  api_id                 = aws_apigatewayv2_api.public.id
  integration_type       = "AWS_PROXY"
  integration_uri        = aws_lambda_function.api.invoke_arn
  payload_format_version = "2.0"
}

resource "aws_apigatewayv2_route" "api" {
  for_each = local.api_routes

  api_id    = aws_apigatewayv2_api.public.id
  route_key = each.key
  target    = "integrations/${aws_apigatewayv2_integration.api.id}"
}

# One line per request: when, which route, what status, how long. Nothing
# about who asked. No address and no browser string are recorded.
resource "aws_cloudwatch_log_group" "api_access" {
  name              = "/aws/apigateway/${var.project_name}-api"
  retention_in_days = var.log_retention_days
}

resource "aws_apigatewayv2_stage" "default" {
  api_id      = aws_apigatewayv2_api.public.id
  name        = "$default"
  auto_deploy = true

  # Applies to anything without its own setting below, including requests to
  # paths that do not exist.
  default_route_settings {
    throttling_rate_limit  = 2
    throttling_burst_limit = 4
  }

  dynamic "route_settings" {
    for_each = local.api_routes

    content {
      route_key              = route_settings.key
      throttling_rate_limit  = route_settings.value.rate
      throttling_burst_limit = route_settings.value.burst
    }
  }

  access_log_settings {
    destination_arn = aws_cloudwatch_log_group.api_access.arn

    format = jsonencode({
      time      = "$context.requestTime"
      requestId = "$context.requestId"
      route     = "$context.routeKey"
      status    = "$context.status"
      latencyMs = "$context.responseLatency"
    })
  }

  depends_on = [aws_apigatewayv2_route.api]
}

resource "aws_lambda_permission" "gateway_invokes_api" {
  statement_id  = "AllowPublicApi"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.api.function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_apigatewayv2_api.public.execution_arn}/*/*"
}
