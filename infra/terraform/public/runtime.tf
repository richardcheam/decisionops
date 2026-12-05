data "aws_caller_identity" "current" {}

locals {
  account_id = data.aws_caller_identity.current.account_id

  # Stockholm's destinations for both geo profiles in the Bedrock model cards.
  profile_destinations = ["eu-central-1", "eu-north-1", "eu-west-1", "eu-west-3"]
  profiles = {
    NovaMicro    = "amazon.nova-micro-v1:0"
    PixtralLarge = "mistral.pixtral-large-2502-v1:0"
  }
  profile_arns = {
    for name, model in local.profiles :
    name => "arn:aws:bedrock:${local.region}:${local.account_id}:inference-profile/eu.${model}"
  }
}

resource "aws_iam_role" "runtime" {
  name = local.name
  path = "/decisionops/"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRole"
      Principal = { Service = "ec2.amazonaws.com" }
    }]
  })
}

resource "aws_iam_instance_profile" "runtime" {
  name = local.name
  path = "/decisionops/"
  role = aws_iam_role.runtime.name
}

resource "aws_iam_role_policy" "runtime" {
  name = local.name
  role = aws_iam_role.runtime.name

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = concat(
      [
        {
          Sid    = "InvokeRegionalModels"
          Effect = "Allow"
          Action = ["bedrock:InvokeModel"]
          Resource = [
            "arn:aws:bedrock:${local.region}::foundation-model/amazon.titan-embed-text-v2:0",
            "arn:aws:bedrock:${local.region}::foundation-model/mistral.devstral-2-123b",
          ]
        },
        {
          Sid      = "InvokeEuropeanProfiles"
          Effect   = "Allow"
          Action   = ["bedrock:GetInferenceProfile", "bedrock:InvokeModel"]
          Resource = values(local.profile_arns)
        },
      ],
      [
        for name, model in local.profiles : {
          Sid    = "Invoke${name}ThroughProfile"
          Effect = "Allow"
          Action = ["bedrock:InvokeModel"]
          Resource = [
            for region in local.profile_destinations : "arn:aws:bedrock:${region}::foundation-model/${model}"
          ]
          Condition = {
            StringEquals = { "bedrock:InferenceProfileArn" = local.profile_arns[name] }
          }
        }
      ],
      var.backup_bucket_name == null ? [] : [{
        Sid    = "WriteWeeklyBackupSlots"
        Effect = "Allow"
        Action = ["s3:PutObject"]
        Resource = [
          for day in range(1, 8) : "arn:aws:s3:::${aws_s3_bucket.backup[0].bucket}/postgres/day-${day}.dump"
        ]
      }],
    )
  })
}
