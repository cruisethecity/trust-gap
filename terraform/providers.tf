###############################################################################
# AWS provider
#
# Everything in this project lives in one region. Every resource inherits the
# tags below, which is what lets a cost report show this project on its own
# line, apart from anything else in the account.
###############################################################################

provider "aws" {
  region = var.aws_region

  default_tags {
    tags = {
      Project   = var.project_name
      ManagedBy = "terraform"
    }
  }
}
