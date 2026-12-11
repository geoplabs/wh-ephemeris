output "alb_dns_name" {
  description = "DNS name of the application load balancer"
  value       = aws_lb.app.dns_name
}

output "service_url" {
  description = "HTTPS endpoint for the application"
  value       = "https://${var.app_domain_name}"
}

output "assets_distribution_domain" {
  description = "CloudFront distribution domain for static assets"
  value       = aws_cloudfront_distribution.assets.domain_name
}

output "rds_endpoint" {
  description = "PostgreSQL endpoint"
  value       = aws_db_instance.postgres.address
  sensitive   = true
}

output "ssm_parameter_prefix" {
  description = "Prefix for parameters stored in SSM"
  value       = "/wh-ephemeris/${var.environment}"
}

output "ecr_repository_url" {
  description = "URL of the ECR repository"
  value       = aws_ecr_repository.service.repository_url
}

output "report_jobs_queue_url" {
  description = "SQS URL for queued reports (null until on-demand worker infrastructure is enabled)."
  value       = var.enable_on_demand_report_worker ? aws_sqs_queue.report_jobs[0].url : null
}

output "report_jobs_dlq_arn" {
  description = "SQS dead-letter queue ARN (null until on-demand worker infrastructure is enabled)."
  value       = var.enable_on_demand_report_worker ? aws_sqs_queue.report_jobs_dlq[0].arn : null
}

output "report_jobs_table_name" {
  description = "DynamoDB job/outbox table name (null until on-demand worker infrastructure is enabled)."
  value       = var.enable_on_demand_report_worker ? aws_dynamodb_table.report_jobs[0].name : null
}

output "report_jobs_table_stream_arn" {
  description = "DynamoDB stream ARN for outbox dispatch (null until on-demand worker infrastructure is enabled)."
  value       = var.enable_on_demand_report_worker ? aws_dynamodb_table.report_jobs[0].stream_arn : null
}

output "report_worker_service_name" {
  description = "On-demand ECS worker service name (null until its opt-in infrastructure is enabled)."
  value       = var.enable_on_demand_report_worker ? aws_ecs_service.report_worker[0].name : null
}

output "report_worker_task_definition_arn" {
  description = "Dedicated 1 vCPU / 2 GiB report-worker task definition (null until enabled)."
  value       = var.enable_on_demand_report_worker ? aws_ecs_task_definition.report_worker[0].arn : null
}

output "report_worker_dashboard_name" {
  description = "CloudWatch operations dashboard for the report queue and worker (null until enabled)."
  value       = var.enable_on_demand_report_worker ? aws_cloudwatch_dashboard.report_worker[0].dashboard_name : null
}

output "report_worker_alarm_topic_arn" {
  description = "SNS topic used by report-worker CloudWatch alarms (subscribe operators to receive notifications)."
  value       = var.enable_on_demand_report_worker ? aws_sns_topic.report_ops[0].arn : null
}
