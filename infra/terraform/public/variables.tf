variable "ami_id" {
  description = "Pinned Canonical Ubuntu 24.04 LTS AMD64 AMI ID in eu-north-1."
  type        = string

  validation {
    condition     = can(regex("^ami-[0-9a-f]{17}$", var.ami_id))
    error_message = "Supply the Canonical Ubuntu AMI ID from Stockholm."
  }
}

variable "instance_type" {
  description = "Stockholm x86 EC2 instance type for the public demo. The default (4 GiB) is eligible for the AWS Free Plan; the full stack needs it (docs/public-demo.md, Memory)."
  type        = string
  default     = "c7i-flex.large"
  nullable    = false

  validation {
    condition     = contains(["t3.small", "t3.medium", "c7i-flex.large", "m7i-flex.large"], var.instance_type)
    error_message = "Use t3.small, t3.medium, c7i-flex.large, or m7i-flex.large with the pinned AMD64 image."
  }
}

variable "ssh_key_pair_name" {
  description = "Name of an EC2 SSH public key already imported in Stockholm."
  type        = string

  validation {
    condition     = length(trimspace(var.ssh_key_pair_name)) > 0
    error_message = "Supply the name of the imported EC2 public key."
  }
}

variable "ssh_ipv4_cidrs" {
  description = "Fixed IPv4 addresses for the operator and any approved deployment runner."
  type        = set(string)

  validation {
    condition = length(var.ssh_ipv4_cidrs) > 0 && alltrue([
      for address in var.ssh_ipv4_cidrs : can(cidrnetmask(address)) && endswith(address, "/32")
    ])
    error_message = "Supply at least one approved SSH IPv4 address as a /32."
  }
}

variable "backup_bucket_name" {
  description = "Optional globally unique name for a dedicated private S3 backup bucket in Paris."
  type        = string
  default     = null

  validation {
    condition     = var.backup_bucket_name == null || can(regex("^decisionops-[a-z0-9][a-z0-9-]{0,40}[a-z0-9]$", var.backup_bucket_name))
    error_message = "Use a globally unique decisionops- name with lowercase letters, digits and hyphens."
  }
}

variable "budget_email" {
  description = "Optional email for a new account-wide budget. Leave null if the account already has M12b budget alerts."
  type        = string
  default     = null

  validation {
    condition     = var.budget_email == null || can(regex("^[^@[:space:]]+@[^@[:space:]]+[.][^@[:space:]]+$", var.budget_email))
    error_message = "Supply a budget notification email address or leave it unset."
  }
}
