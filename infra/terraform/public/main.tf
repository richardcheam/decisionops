locals {
  region = "eu-north-1"
  name   = "decisionops-public"
}

resource "aws_vpc" "web" {
  cidr_block           = "10.40.0.0/16"
  enable_dns_hostnames = true
  enable_dns_support   = true
  tags                 = { Name = local.name }
}

resource "aws_subnet" "web" {
  vpc_id     = aws_vpc.web.id
  cidr_block = "10.40.0.0/24"
  tags       = { Name = local.name }
}

resource "aws_internet_gateway" "web" {
  vpc_id = aws_vpc.web.id
  tags   = { Name = local.name }
}

resource "aws_route_table" "web" {
  vpc_id = aws_vpc.web.id
  tags   = { Name = local.name }
}

resource "aws_route" "internet" {
  route_table_id         = aws_route_table.web.id
  destination_cidr_block = "0.0.0.0/0"
  gateway_id             = aws_internet_gateway.web.id
}

resource "aws_route_table_association" "web" {
  subnet_id      = aws_subnet.web.id
  route_table_id = aws_route_table.web.id
}

resource "aws_security_group" "web" {
  name        = local.name
  description = "Public web traffic and SSH from approved fixed addresses"
  vpc_id      = aws_vpc.web.id
}

resource "aws_vpc_security_group_ingress_rule" "web" {
  for_each = merge(
    { http = { port = 80, cidr = "0.0.0.0/0" }, https = { port = 443, cidr = "0.0.0.0/0" } },
    { for cidr in var.ssh_ipv4_cidrs : "ssh-${cidr}" => { port = 22, cidr = cidr } },
  )

  security_group_id = aws_security_group.web.id
  ip_protocol       = "tcp"
  cidr_ipv4         = each.value.cidr
  from_port         = each.value.port
  to_port           = each.value.port
}

resource "aws_vpc_security_group_egress_rule" "web" {
  for_each = { http = 80, https = 443 }

  security_group_id = aws_security_group.web.id
  ip_protocol       = "tcp"
  cidr_ipv4         = "0.0.0.0/0"
  from_port         = each.value
  to_port           = each.value
}

resource "aws_instance" "web" {
  ami                         = var.ami_id
  instance_type               = var.instance_type
  subnet_id                   = aws_subnet.web.id
  vpc_security_group_ids      = [aws_security_group.web.id]
  associate_public_ip_address = false
  key_name                    = var.ssh_key_pair_name
  iam_instance_profile        = aws_iam_instance_profile.runtime.name
  tags                        = { Name = local.name }

  dynamic "credit_specification" {
    for_each = startswith(var.instance_type, "t3.") ? [1] : []

    content {
      cpu_credits = "standard"
    }
  }

  metadata_options {
    http_endpoint               = "enabled"
    http_tokens                 = "required"
    http_put_response_hop_limit = 2
  }

  root_block_device {
    encrypted   = true
    volume_type = "gp3"
    volume_size = 30
  }
}

resource "aws_eip" "web" {
  domain = "vpc"
  tags   = { Name = local.name }
}

resource "aws_eip_association" "web" {
  instance_id   = aws_instance.web.id
  allocation_id = aws_eip.web.id

  depends_on = [aws_route.internet, aws_route_table_association.web, aws_vpc_security_group_ingress_rule.web]
}
