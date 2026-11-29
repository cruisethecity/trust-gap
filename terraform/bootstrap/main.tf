###############################################################################
# Bootstrap: the bucket that holds the main root's Terraform state
#
# Terraform keeps a state file: its record of every resource it built. If
# that file lives only on one laptop and the laptop is lost, the resources
# are still running in AWS but Terraform no longer knows they are its own.
#
# This small root creates one S3 bucket to keep that file in. It is applied
# once, by hand, before the main root can use it. Its own state is tiny,
# stays local, and can be rebuilt by importing the one bucket.
#
# The bucket keeps every earlier version of the state, so a bad write can be
# rolled back. It is encrypted, and it refuses all public access.
###############################################################################

terraform {
  required_version = "~> 1.15.8"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }
}

provider "aws" {
  region = var.aws_region

  default_tags {
    tags = {
      Project   = var.project_name
      ManagedBy = "terraform"
    }
  }
}

variable "aws_region" {
  description = "Region the state bucket is created in."
  type        = string
  default     = "us-east-1"
}

variable "project_name" {
  description = "Short name used as a prefix on the bucket name and as the Project tag."
  type        = string
  default     = "trust-gap"
}

data "aws_caller_identity" "current" {}

# Bucket names are shared by every AWS customer, so the account id is added
# to make this one unique.
resource "aws_s3_bucket" "state" {
  bucket = "${var.project_name}-tfstate-${data.aws_caller_identity.current.account_id}"

  # A state bucket should never be removed by accident.
  lifecycle {
    prevent_destroy = true
  }
}

resource "aws_s3_bucket_versioning" "state" {
  bucket = aws_s3_bucket.state.id

  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "state" {
  bucket = aws_s3_bucket.state.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_public_access_block" "state" {
  bucket = aws_s3_bucket.state.id

  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

# Old versions of the state are kept for 90 days, then removed.
resource "aws_s3_bucket_lifecycle_configuration" "state" {
  bucket = aws_s3_bucket.state.id

  rule {
    id     = "expire-old-state-versions"
    status = "Enabled"

    filter {}

    noncurrent_version_expiration {
      noncurrent_days = 90
    }
  }

  depends_on = [aws_s3_bucket_versioning.state]
}

output "state_bucket" {
  description = "Name of the bucket to put in backend.hcl."
  value       = aws_s3_bucket.state.bucket
}
