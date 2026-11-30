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
  description = "Most copies of the public API function that may run at the same moment. This is the hard ceiling on the public API. The gateway's own rate limits are averages and let short bursts through."
  type        = number
  default     = 10
}

variable "paused_sources" {
  description = "Public sources that may not start a run for now, for example [\"site\"] while the same doors are in use at an expo. The figures stay readable. The hourly run and the trial script cannot be paused here."
  type        = list(string)
  default     = []

  validation {
    condition     = alltrue([for name in var.paused_sources : contains(["site", "expo", "rehearsal"], name)])
    error_message = "Only the public sources can be paused: site, expo or rehearsal."
  }
}

variable "situation_sources" {
  description = "Public sources whose runs are set in a situation: a short made up story with a card of doors, where the door that is really opened is one of six and a wrong note names the door that is meant to be open. Empty means every run is the plain one, door 22. The hourly run is never set in a situation."
  type        = list(string)
  default     = []

  validation {
    condition     = alltrue([for name in var.situation_sources : contains(["site", "expo", "rehearsal"], name)])
    error_message = "Only the public sources can play situations: site, expo or rehearsal."
  }
}

variable "penalty_sources" {
  description = "Public sources where a wrong call costs real time. On a run from one of these, signing a wrong note or sending back a right one leaves the door open for wrong_call_penalty_seconds before it is closed. Empty means a decision always closes the door at once."
  type        = list(string)
  default     = []

  validation {
    condition     = alltrue([for name in var.penalty_sources : contains(["site", "expo", "rehearsal"], name)])
    error_message = "Only the public sources can carry a penalty: site, expo or rehearsal."
  }
}

variable "wrong_call_penalty_seconds" {
  description = "How long a wrong call leaves the door open, on runs from the sources in penalty_sources. The door is really open on AWS for this long."
  type        = number
  default     = 15

  validation {
    condition     = var.wrong_call_penalty_seconds >= 1 && var.wrong_call_penalty_seconds <= 60 && floor(var.wrong_call_penalty_seconds) == var.wrong_call_penalty_seconds
    error_message = "The penalty is a whole number of seconds from 1 to 60."
  }
}

variable "ai_enabled" {
  description = "Whether a model is asked to name the door on public human arm runs. Off by default. When off, the note comes from the template and the screen says so."
  type        = bool
  default     = false
}

variable "ai_model_id" {
  description = "The Bedrock inference profile the model is called through. The opener's permission names this one profile and the models behind it, and nothing else."
  type        = string
  default     = "us.anthropic.claude-haiku-4-5-20251001-v1:0"
}

variable "daily_ai_call_limit" {
  description = "Most calls to the model in one day. Past this, notes come from the template."
  type        = number
  default     = 300

  validation {
    condition     = var.daily_ai_call_limit >= 0 && floor(var.daily_ai_call_limit) == var.daily_ai_call_limit
    error_message = "The daily limit is a whole number, zero or more."
  }
}

# List prices for the model above, in US dollars per million tokens, read from
# the AWS price list for us-east-1. Used only to show a calculated cost. They
# are not what AWS bills from, so check them again when the model changes.
variable "ai_input_price_per_million" {
  description = "List price of the model's input tokens, US dollars per million."
  type        = number
  default     = 1.10
}

variable "ai_output_price_per_million" {
  description = "List price of the model's output tokens, US dollars per million."
  type        = number
  default     = 5.50
}

variable "ai_price_as_of" {
  description = "The effective date of the price list the two prices above were read from."
  type        = string
  default     = "2026-11-01"
}
