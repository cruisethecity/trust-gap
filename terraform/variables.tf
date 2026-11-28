variable "aws_region" {
  description = "Region every resource in this project is created in."
  type        = string
  default     = "us-east-1"
}

variable "project_name" {
  description = "Short name used as a prefix on resource names and as the Project tag."
  type        = string
  default     = "trust-gap"
}
