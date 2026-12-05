resource "aws_s3_bucket" "backup" {
  count         = var.backup_bucket_name == null ? 0 : 1
  provider      = aws.backup
  bucket        = var.backup_bucket_name
  force_destroy = false
}

resource "aws_s3_bucket_public_access_block" "backup" {
  count    = length(aws_s3_bucket.backup)
  provider = aws.backup
  bucket   = aws_s3_bucket.backup[count.index].id

  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_budgets_budget" "account" {
  count        = var.budget_email == null ? 0 : 1
  provider     = aws.billing
  name         = "decisionops-account-monthly-cost"
  budget_type  = "COST"
  limit_amount = "50"
  limit_unit   = "USD"
  time_unit    = "MONTHLY"

  cost_types {
    include_credit = false
    include_refund = false
  }

  dynamic "notification" {
    for_each = toset([10, 25, 50])
    content {
      comparison_operator        = "GREATER_THAN"
      threshold                  = notification.value
      threshold_type             = "ABSOLUTE_VALUE"
      notification_type          = "ACTUAL"
      subscriber_email_addresses = [var.budget_email]
    }
  }
}
