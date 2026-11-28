output "demo_vpc_id" {
  description = "ID of the empty demo VPC."
  value       = aws_vpc.demo.id
}

output "security_group_ids" {
  description = "ID of the demo security group for each arm of the test."
  value       = { for arm, group in aws_security_group.arm : arm => group.id }
}
