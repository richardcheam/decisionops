resource "aws_lightsail_instance" "app" {
  name              = "decisionops"
  availability_zone = var.instance_availability_zone
  blueprint_id      = "ubuntu_24_04"
  bundle_id         = "medium_3_0"
  ip_address_type   = "ipv4"
  key_pair_name     = var.ssh_key_pair_name

  add_on {
    type          = "AutoSnapshot"
    snapshot_time = "04:00"
    status        = "Enabled"
  }
}

resource "aws_lightsail_static_ip" "app" {
  name = "decisionops"
}

resource "aws_lightsail_static_ip_attachment" "app" {
  static_ip_name = aws_lightsail_static_ip.app.name
  instance_name  = aws_lightsail_instance.app.name

  # Do not advertise the stable IP before the restrictive firewall is in place.
  depends_on = [aws_lightsail_instance_public_ports.app]
}

resource "aws_lightsail_instance_public_ports" "app" {
  instance_name = aws_lightsail_instance.app.name

  dynamic "port_info" {
    for_each = toset([80, 443])
    content {
      protocol  = "tcp"
      from_port = port_info.value
      to_port   = port_info.value
      cidrs     = ["0.0.0.0/0"]
    }
  }

  port_info {
    protocol          = "tcp"
    from_port         = 22
    to_port           = 22
    cidrs             = var.ssh_ipv4_cidrs
    cidr_list_aliases = ["lightsail-connect"]
  }
}

resource "aws_lightsail_bucket" "backup" {
  name         = var.backup_bucket_name
  bundle_id    = "small_1_0"
  force_delete = false
}

resource "aws_iam_user" "runtime" {
  name = "decisionops-runtime"
  path = "/decisionops/"
}

resource "aws_iam_user_policy" "runtime" {
  name = "decisionops-runtime"
  user = aws_iam_user.runtime.name

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = concat(
      [{
        Sid    = "WriteWeeklyBackupSlots"
        Effect = "Allow"
        Action = ["s3:PutObject"]
        Resource = [
          for day in range(1, 8) : "arn:aws:s3:::${aws_lightsail_bucket.backup.name}/postgres/day-${day}.dump"
        ]
      }],
      length(var.bedrock_model_arns) == 0 ? [] : [{
        Sid      = "InvokeSelectedModels"
        Effect   = "Allow"
        Action   = ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"]
        Resource = sort(tolist(var.bedrock_model_arns))
      }]
    )
  })
}

resource "aws_budgets_budget" "account" {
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
