output "alb_dns_name" {
  description = "Point your Slack app's slash command URLs at https://<this>/slack/..."
  value       = aws_lb.app.dns_name
}

output "ecr_repository_url" {
  description = "Push images here: docker push <this>:<tag>, matching var.image_tag"
  value       = aws_ecr_repository.app.repository_url
}

output "secret_arns" {
  description = "Populate these Secrets Manager entries with real values before traffic hits the service"
  value       = { for name, secret in aws_secretsmanager_secret.app : name => secret.arn }
}

output "task_role_arn" {
  description = "If aws_readonly_role_arn is set, its trust policy must allow this ARN as a principal"
  value       = aws_iam_role.task.arn
}

output "efs_file_system_id" {
  description = "Mount this elsewhere (e.g. via a jump host or sync job) to populate /data with your standards/modules/runbooks/skills docs. Empty if use_efs_docs = false."
  value       = var.use_efs_docs ? aws_efs_file_system.docs[0].id : null
}

output "docs_s3_bucket" {
  description = "Upload your standards PDF, Terraform modules, runbooks, and skills here (matching the paths SWARM_*_DIR / SECURITY_STANDARDS_PDF_URL expect under /data), then redeploy to sync them in. Null if use_s3_docs = false."
  value       = var.use_s3_docs ? aws_s3_bucket.docs[0].bucket : null
}

output "cluster_name" {
  value = aws_ecs_cluster.app.name
}

output "service_name" {
  value = aws_ecs_service.app.name
}
