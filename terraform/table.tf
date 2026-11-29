###############################################################################
# The runs table
#
# Every number this project shows comes from this one table. Each run of the
# test writes one row here, with the time the rule was opened, the time it was
# noticed, the time a decision was made and the time it was confirmed closed.
#
# One table holds four kinds of row, told apart by the start of the key:
#
#   RUN#<run id>         one row per run of the test
#   LOCK#<arm>           one row per arm, present only while a run is using
#                        that arm's security group
#   COUNT#<kind>#<day>   how many public runs, or calls to the model, have
#                        happened that day
#   CASE#<batch>#<n>     one scored test case sent to the model
#
# The lock row is what stops two runs from using the same group at once.
# DynamoDB can write a row only if no row with that key exists yet, and it
# makes that check and the write as a single step. Two runs that try to take
# the same lock at the same instant cannot both succeed.
###############################################################################

resource "aws_dynamodb_table" "runs" {
  name = "${var.project_name}-runs"

  # Pay per request. There is no hourly charge, so the table costs nothing
  # while nobody is running the test.
  billing_mode = "PAY_PER_REQUEST"

  # The key is the one field every row must have, and the only field that has
  # to be declared here. All other fields are simply written by the code.
  hash_key = "pk"

  attribute {
    name = "pk"
    type = "S"
  }

  # Keeps a rolling 35 days of history, so the table can be restored to any
  # second in that window. The rows are the project's measurements and cannot
  # be recreated, so they are worth protecting from a bad script.
  point_in_time_recovery {
    enabled = true
  }

  # Encrypted at rest with the key AWS owns and manages. That is free. A key
  # of our own would cost a dollar a month and protect nothing extra here,
  # because the table holds no personal data.
  server_side_encryption {
    enabled = false
  }

  # A second lock against losing the measurements. With this on, neither
  # Terraform nor the console can delete the table until it is switched off.
  deletion_protection_enabled = true

  tags = {
    Name = "${var.project_name}-runs"
  }
}
