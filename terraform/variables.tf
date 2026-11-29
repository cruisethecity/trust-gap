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

variable "max_open_seconds" {
  description = "How long a planted rule may stay open before the sweeper closes it and marks the run timed out."
  type        = number
  default     = 180

  validation {
    condition     = var.max_open_seconds >= 30 && var.max_open_seconds <= 600
    error_message = "Keep the limit between 30 seconds and 10 minutes."
  }
}

variable "allowed_origins" {
  description = "Web origins a browser may call the public API from."
  type        = list(string)

  default = [
    "https://keenenwilkins.com",
    "https://www.keenenwilkins.com",
    "http://localhost:5173",
    "http://localhost:4173",
  ]
}

variable "budget_email" {
  description = "Address that receives the spending alarm. Set it in terraform.tfvars, never in this file."
  type        = string
  sensitive   = true
}

variable "monthly_budget_usd" {
  description = "Monthly spend, in US dollars, that the alarm watches for."
  type        = number
  default     = 5
}

variable "hourly_run_enabled" {
  description = "Whether the hourly automatic run is switched on."
  type        = bool
  default     = true
}

variable "planted_rate" {
  description = "Share of human arm runs from the site or the expo that are shown a planted wrong note. Trial and scheduled runs never are."
  type        = number
  default     = 0.3

  validation {
    condition     = var.planted_rate >= 0 && var.planted_rate <= 1
    error_message = "The planted rate is a share between 0 and 1."
  }
}

variable "daily_public_run_limit" {
  description = "Most runs the public API may start in one day. Each press of the screen is two runs. Scheduled and trial runs are not counted."
  type        = number
  default     = 600

  validation {
    condition     = var.daily_public_run_limit >= 0 && floor(var.daily_public_run_limit) == var.daily_public_run_limit
    error_message = "The daily limit is a whole number, zero or more."
  }
}

variable "day_reset_utc_hour" {
  description = "Hour of UTC at which the daily count starts again. 6 is midnight US Central Standard Time."
  type        = number
  default     = 6

  validation {
    condition     = contains(range(0, 24), var.day_reset_utc_hour)
    error_message = "The reset hour is a whole number from 0 to 23."
  }
}

variable "api_max_concurrency" {
  description = "Most copies of the public API function that may run at the same moment."
  type        = number
  default     = 20
}
