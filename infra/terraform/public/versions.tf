terraform {
  required_version = "~> 1.12.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "6.26.0"
    }
  }
}

provider "aws" {
  region = local.region

  default_tags {
    tags = { Project = "DecisionOps" }
  }
}

provider "aws" {
  alias  = "backup"
  region = "eu-west-3"

  default_tags {
    tags = { Project = "DecisionOps" }
  }
}

provider "aws" {
  alias  = "billing"
  region = "us-east-1"
}
