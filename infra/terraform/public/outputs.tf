output "public_ip" {
  description = "Stable IPv4 address after the route, firewall and attachment are configured."
  value       = aws_eip.web.public_ip
  depends_on  = [aws_eip_association.web]
}

output "public_hostname" {
  description = "sslip.io DNS hostname for the static IPv4."
  value       = "${aws_eip.web.public_ip}.sslip.io"
  depends_on  = [aws_eip_association.web]
}

output "public_url" {
  description = "Origin for the public site after the HTTPS release is deployed."
  value       = "https://${aws_eip.web.public_ip}.sslip.io"
  depends_on  = [aws_eip_association.web]
}

output "instance_id" {
  value = aws_instance.web.id
}

output "ssh_username" {
  value = "ubuntu"
}

output "backup_bucket_name" {
  description = "Private S3 backup bucket in Paris, when configured."
  value       = one(aws_s3_bucket.backup[*].bucket)
  depends_on  = [aws_s3_bucket_public_access_block.backup]
}
