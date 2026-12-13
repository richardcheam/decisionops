mock_provider "aws" {
  mock_data "aws_caller_identity" {
    defaults = {
      account_id = "123456789012"
    }
  }

  mock_resource "aws_eip" {
    defaults = {
      public_ip = "203.0.113.20"
    }
  }

  override_during = plan
}

mock_provider "aws" {
  alias = "backup"
}

mock_provider "aws" {
  alias = "billing"
}

variables {
  ami_id            = "ami-0123456789abcdef0"
  ssh_key_pair_name = "decisionops-operator"
  ssh_ipv4_cidrs    = ["203.0.113.10/32"]
}

run "public_network_and_host" {
  command = plan

  assert {
    condition = toset([
      for rule in aws_vpc_security_group_ingress_rule.web : "${rule.ip_protocol}:${rule.from_port}:${rule.to_port}:${rule.cidr_ipv4}"
    ]) == toset(["tcp:80:80:0.0.0.0/0", "tcp:443:443:0.0.0.0/0", "tcp:22:22:203.0.113.10/32"])
    error_message = "Expose HTTP/S to the internet, restrict SSH to the operator, and publish no application or database ports."
  }

  assert {
    condition     = aws_instance.web.metadata_options[0].http_endpoint == "enabled" && aws_instance.web.metadata_options[0].http_tokens == "required" && aws_instance.web.metadata_options[0].http_put_response_hop_limit == 2 && aws_instance.web.iam_instance_profile == aws_iam_instance_profile.runtime.name && aws_iam_instance_profile.runtime.role == aws_iam_role.runtime.name
    error_message = "The app container must obtain scoped instance-role credentials via IMDSv2."
  }

  assert {
    condition     = aws_instance.web.root_block_device[0].encrypted && !aws_instance.web.associate_public_ip_address && length(aws_instance.web.credit_specification) == 0
    error_message = "Use encrypted storage, one public address, and no T3 credit settings on the default host."
  }

  assert {
    condition     = aws_instance.web.instance_type == "c7i-flex.large"
    error_message = "Default to the 4 GiB Free Plan eligible x86 instance that the measured peak memory needs."
  }

  assert {
    condition     = output.public_ip == "203.0.113.20" && output.public_hostname == "203.0.113.20.sslip.io" && output.public_url == "https://203.0.113.20.sslip.io"
    error_message = "The public URL must use the static address."
  }
}

run "smaller_host_only_by_choice" {
  command = plan

  variables {
    instance_type = "t3.small"
  }

  assert {
    condition     = aws_instance.web.instance_type == var.instance_type && aws_instance.web.credit_specification[0].cpu_credits == "standard"
    error_message = "Allow the smaller T3 host, with standard CPU credits, when the owner chooses it (it cannot hold the full stack)."
  }
}

run "reject_unrestricted_ssh" {
  command = plan

  variables {
    ssh_ipv4_cidrs = ["0.0.0.0/0"]
  }

  expect_failures = [var.ssh_ipv4_cidrs]
}

run "restrict_runtime_policy" {
  command = plan

  assert {
    condition = jsondecode(aws_iam_role_policy.runtime.policy).Statement == jsondecode(jsonencode([
      {
        Sid    = "InvokeRegionalModels"
        Effect = "Allow"
        Action = ["bedrock:InvokeModel"]
        Resource = [
          "arn:aws:bedrock:eu-north-1::foundation-model/amazon.titan-embed-text-v2:0",
          "arn:aws:bedrock:eu-north-1::foundation-model/mistral.devstral-2-123b",
        ]
      },
      {
        Sid    = "InvokeEuropeanProfiles"
        Effect = "Allow"
        Action = ["bedrock:GetInferenceProfile", "bedrock:InvokeModel"]
        Resource = [
          "arn:aws:bedrock:eu-north-1:123456789012:inference-profile/eu.amazon.nova-micro-v1:0",
          "arn:aws:bedrock:eu-north-1:123456789012:inference-profile/eu.mistral.pixtral-large-2502-v1:0",
        ]
      },
      {
        Sid    = "InvokeNovaMicroThroughProfile"
        Effect = "Allow"
        Action = ["bedrock:InvokeModel"]
        Resource = [
          for region in ["eu-central-1", "eu-north-1", "eu-west-1", "eu-west-3"] :
          "arn:aws:bedrock:${region}::foundation-model/amazon.nova-micro-v1:0"
        ]
        Condition = {
          StringEquals = {
            "bedrock:InferenceProfileArn" = "arn:aws:bedrock:eu-north-1:123456789012:inference-profile/eu.amazon.nova-micro-v1:0"
          }
        }
      },
      {
        Sid    = "InvokePixtralLargeThroughProfile"
        Effect = "Allow"
        Action = ["bedrock:InvokeModel"]
        Resource = [
          for region in ["eu-central-1", "eu-north-1", "eu-west-1", "eu-west-3"] :
          "arn:aws:bedrock:${region}::foundation-model/mistral.pixtral-large-2502-v1:0"
        ]
        Condition = {
          StringEquals = {
            "bedrock:InferenceProfileArn" = "arn:aws:bedrock:eu-north-1:123456789012:inference-profile/eu.mistral.pixtral-large-2502-v1:0"
          }
        }
      },
    ]))
    error_message = "Grant exactly the four Bedrock invocations, and permit EU destination models only through the respective Stockholm profile."
  }
}

run "optional_backup_and_billing" {
  command = plan

  variables {
    backup_bucket_name = "decisionops-public-ci-validation"
    budget_email       = "operator@example.invalid"
  }

  assert {
    condition     = aws_s3_bucket_public_access_block.backup[0].block_public_acls && aws_s3_bucket_public_access_block.backup[0].ignore_public_acls && aws_s3_bucket_public_access_block.backup[0].block_public_policy && aws_s3_bucket_public_access_block.backup[0].restrict_public_buckets && !aws_s3_bucket.backup[0].force_destroy
    error_message = "The optional backup bucket must be private and require separate removal of stored backups."
  }

  assert {
    condition = jsondecode(aws_iam_role_policy.runtime.policy).Statement[4] == jsondecode(jsonencode({
      Sid    = "WriteWeeklyBackupSlots"
      Effect = "Allow"
      Action = ["s3:PutObject"]
      Resource = [
        for day in range(1, 8) : "arn:aws:s3:::decisionops-public-ci-validation/postgres/day-${day}.dump"
      ]
    }))
    error_message = "The optional backup grant must allow only writes to the seven rotating slots."
  }

  assert {
    condition     = toset([for notice in aws_budgets_budget.account[0].notification : notice.threshold]) == toset([10, 25, 50])
    error_message = "The optional account budget must notify at $10, $25 and $50."
  }
}
