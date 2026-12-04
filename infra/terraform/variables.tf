variable "backup_bucket_name" {
  description = "Globally unique private Lightsail bucket name."
  type        = string

  validation {
    condition     = can(regex("^decisionops-[a-z0-9][a-z0-9-]{0,40}[a-z0-9]$", var.backup_bucket_name))
    error_message = "Use a globally unique decisionops- name with lowercase letters, digits and hyphens."
  }
}

variable "budget_email" {
  description = "Operator email that receives account-wide spend alerts."
  type        = string

  validation {
    condition     = can(regex("^[^@[:space:]]+@[^@[:space:]]+[.][^@[:space:]]+$", var.budget_email))
    error_message = "Supply a budget notification email address."
  }
}

variable "ssh_ipv4_cidrs" {
  description = "Optional fixed operator and deployment runner IPv4 addresses, each expressed as /32."
  type        = set(string)
  default     = []

  validation {
    condition = alltrue([
      for address in var.ssh_ipv4_cidrs : can(cidrnetmask(address)) && endswith(address, "/32")
    ])
    error_message = "SSH is restricted to fixed IPv4 /32 addresses or Lightsail browser SSH."
  }
}

variable "instance_availability_zone" {
  description = "Lightsail availability zone in Paris."
  type        = string
  default     = "eu-west-3a"

  validation {
    condition     = can(regex("^eu-west-3[a-z]$", var.instance_availability_zone))
    error_message = "The Lightsail instance must be in Paris (eu-west-3)."
  }
}

variable "ssh_key_pair_name" {
  description = "Optional public key imported to Lightsail before apply. With null, use the regional default and browser console."
  type        = string
  default     = null
}

variable "bedrock_model_arns" {
  description = "Exact foundation model and, when needed, inference profile ARNs approved for Converse. Empty grants no invocation."
  type        = set(string)
  default     = []

  validation {
    condition = alltrue([
      for arn in var.bedrock_model_arns : can(regex("^arn:aws:bedrock:eu-[a-z]+-[0-9]+:([0-9]{12}:inference-profile/[a-zA-Z0-9.:-]+|:foundation-model/[a-zA-Z0-9.:-]+)$", arn))
    ])
    error_message = "Use exact European Bedrock foundation-model or system inference-profile ARNs, without wildcards."
  }
}
