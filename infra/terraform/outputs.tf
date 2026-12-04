output "public_ip" {
  description = "Stable IPv4 address after the firewall and attachment are configured."
  value       = aws_lightsail_static_ip_attachment.app.ip_address
}

output "ssh_username" {
  description = "Default account for the configured Lightsail blueprint."
  value       = aws_lightsail_instance.app.username
}

output "backup_bucket_name" {
  value = aws_lightsail_bucket.backup.name
}

output "runtime_username" {
  value = aws_iam_user.runtime.name
}
