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

variable "log_retention_days" {
  description = "How long function logs are kept before AWS deletes them."
  type        = number
  default     = 30
}

variable "trail_retention_days" {
  description = "How long audit trail log files are kept in the bucket before they are deleted."
  type        = number
  default     = 90
}
