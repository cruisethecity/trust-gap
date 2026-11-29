###############################################################################
# Where Terraform keeps its state
#
# Terraform's state file is its record of every resource it built. It is kept
# in an S3 bucket and not on a laptop, so losing the laptop does not mean
# losing track of what is running. The bucket keeps earlier versions of the
# file, and a lock file written beside it stops two applies from running at
# the same moment.
#
# The bucket is created once by the small root in bootstrap/. Its name holds
# the account id, so it is not written in this repo. It is passed in when the
# root is initialized, from backend.hcl, which git ignores:
#
#     terraform init -backend-config=backend.hcl
#
# See backend.hcl.example.
###############################################################################

terraform {
  backend "s3" {}
}
