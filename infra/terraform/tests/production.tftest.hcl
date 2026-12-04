mock_provider "aws" {}

mock_provider "aws" {
  alias = "billing"
}

variables {
  backup_bucket_name = "decisionops-ci-validation"
  budget_email       = "operator@example.invalid"
}

run "default_plan" {
  command = plan

  assert {
    condition = toset([
      for port in aws_lightsail_instance_public_ports.app.port_info : port.from_port
      ]) == toset([22, 80, 443]) && alltrue([
      for port in aws_lightsail_instance_public_ports.app.port_info :
      port.from_port != 22 || (length(port.cidrs) == 0 && contains(port.cidr_list_aliases, "lightsail-connect"))
    ])
    error_message = "Expose HTTP/S and allow SSH only from the browser console by default."
  }

  assert {
    condition     = length(jsondecode(aws_iam_user_policy.runtime.policy).Statement) == 1
    error_message = "The runtime grants no Bedrock permissions without explicit model ARNs."
  }

  assert {
    condition     = toset([for notice in aws_budgets_budget.account.notification : notice.threshold]) == toset([10, 25, 50])
    error_message = "The account budget must notify at $10, $25 and $50."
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

  variables {
    bedrock_model_arns = [
      "arn:aws:bedrock:eu-west-1::foundation-model/mistral.ministral-3-8b-instruct",
      "arn:aws:bedrock:eu-west-3::foundation-model/mistral.mistral-large-2402-v1:0",
    ]
  }

  assert {
    condition = length(jsondecode(aws_iam_user_policy.runtime.policy).Statement) == 2 && (
      toset(jsondecode(aws_iam_user_policy.runtime.policy).Statement[1].Resource) == var.bedrock_model_arns
    )
    error_message = "Allow invocation only for the exact Bedrock resources selected by the operator."
  }

  assert {
    condition = toset(jsondecode(aws_iam_user_policy.runtime.policy).Statement[0].Action) == toset(["s3:PutObject"]) && (
      toset(jsondecode(aws_iam_user_policy.runtime.policy).Statement[0].Resource) == toset([
        for day in range(1, 8) : "arn:aws:s3:::decisionops-ci-validation/postgres/day-${day}.dump"
      ])
    )
    error_message = "Allow only object writes to the seven rotating backup slots."
  }
}
