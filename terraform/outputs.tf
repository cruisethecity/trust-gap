output "demo_vpc_id" {
  description = "ID of the empty demo VPC."
  value       = aws_vpc.demo.id
}

output "security_group_ids" {
  description = "ID of the demo security group for each arm of the test."
  value       = { for arm, group in aws_security_group.arm : arm => group.id }
}

output "runs_table_name" {
  description = "Name of the table that stores one row per run."
  value       = aws_dynamodb_table.runs.name
}

output "opener_function_name" {
  description = "Name of the function that starts a run."
  value       = aws_lambda_function.opener.function_name
}

output "trail_bucket_name" {
  description = "Bucket the audit trail writes its log files to."
  value       = aws_s3_bucket.trail.id
}

output "watcher_log_group" {
  description = "Log group holding every event the watcher matched."
  value       = aws_cloudwatch_log_group.watcher.name
}

output "detector_function_name" {
  description = "Name of the function that notices the rule and closes it."
  value       = aws_lambda_function.detector.function_name
}

output "decision_function_name" {
  description = "Name of the function that records a person's decision."
  value       = aws_lambda_function.decision.function_name
}

output "sweeper_function_name" {
  description = "Name of the function that closes anything left open."
  value       = aws_lambda_function.sweeper.function_name
}

output "api_url" {
  description = "Base address of the public API."
  value       = aws_apigatewayv2_api.public.api_endpoint
}

output "play_screen_url" {
  description = "Web address of the play view, for the touch screen. Add ?rehearsal to practise without moving the score."
  value       = "https://${aws_cloudfront_distribution.screens.domain_name}/play.html"
}

output "big_screen_url" {
  description = "Web address of the big view, for the second screen."
  value       = "https://${aws_cloudfront_distribution.screens.domain_name}/big.html"
}
