###############################################################################
# Tool and provider versions
#
# Terraform stamps the state file with the version that wrote it and refuses
# to read state written by a newer one. So the version here, the version on
# the laptop and the version in any pipeline have to move together.
###############################################################################

terraform {
  required_version = "~> 1.15.8"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
    archive = {
      source  = "hashicorp/archive"
      version = "~> 2.4"
    }
  }
}
