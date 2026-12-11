variable "aws_region" {
  description = "AWS region to deploy resources"
  type        = string
  default     = "us-east-1"
}

variable "environment" {
  description = "Deployment environment name (e.g., prod, staging)"
  type        = string
  default     = "prod"
}

variable "additional_tags" {
  description = "Additional tags to apply to resources"
  type        = map(string)
  default     = {}
}

variable "vpc_cidr" {
  description = "CIDR block for the VPC"
  type        = string
  default     = "10.10.0.0/16"
}

variable "public_subnets" {
  description = "Map of public subnet definitions"
  type = map(object({
    cidr = string
    az   = string
  }))
  default = {
    a = {
      cidr = "10.10.1.0/24"
      az   = "us-east-1a"
    }
    b = {
      cidr = "10.10.2.0/24"
      az   = "us-east-1b"
    }
  }
}

variable "private_subnets" {
  description = "Map of private subnet definitions"
  type = map(object({
    cidr = string
    az   = string
  }))
  default = {
    a = {
      cidr = "10.10.11.0/24"
      az   = "us-east-1a"
    }
    b = {
      cidr = "10.10.12.0/24"
      az   = "us-east-1b"
    }
  }
}

variable "container_image" {
  description = "Full image URI for the WH-Ephemeris container"
  type        = string
}

variable "container_port" {
  description = "Application container listening port"
  type        = number
  default     = 8080
}

variable "task_cpu" {
  description = "Fargate task CPU units"
  type        = number
  default     = 512
}

variable "task_memory" {
  description = "Fargate task memory"
  type        = number
  default     = 1024
}

variable "desired_task_count" {
  description = "Number of ECS tasks to run"
  type        = number
  default     = 1
}

variable "autoscaling_max_capacity" {
  description = "Maximum number of tasks for auto scaling"
  type        = number
  default     = 2
}

variable "autoscaling_cpu_target" {
  description = "CPU utilization target for auto scaling"
  type        = number
  default     = 65
}

variable "health_check_path" {
  description = "HTTP path for load balancer health checks"
  type        = string
  default     = "/__health"
}

variable "certificate_arn" {
  description = "ACM certificate ARN for HTTPS"
  type        = string
}

variable "route53_zone_id" {
  description = "Hosted zone ID for whathoroscope.com"
  type        = string
}

variable "app_domain_name" {
  description = "Record name for the application (e.g., api.whathoroscope.com)"
  type        = string
  default     = "api.whathoroscope.com"
}

variable "assets_bucket_name" {
  description = "Name for the public assets bucket"
  type        = string
}

variable "assets_cnames" {
  description = "Alternative domain names for the assets distribution"
  type        = list(string)
  default     = []
}

variable "log_retention_days" {
  description = "CloudWatch Logs retention period"
  type        = number
  default     = 30
}

variable "app_environment" {
  description = "Environment variables for the FastAPI container"
  type        = map(string)
  default = {
    APP_ENV                = "production"
    PORT                   = "8080"
    AUTH_ENABLED          = "true"
    RATE_LIMIT_ENABLED    = "true"
    LOGGING_ENABLED       = "true"
    EPHEMERIS_BACKEND     = "swieph"
    DEFAULT_AYANAMSHA     = "lahiri"
  }
}

variable "db_engine_version" {
  description = "PostgreSQL engine version"
  type        = string
  default     = "15.5"
}

variable "db_instance_class" {
  description = "RDS instance class"
  type        = string
  default     = "db.t4g.micro"
}

variable "db_allocated_storage" {
  description = "Allocated storage in GB"
  type        = number
  default     = 20
}

variable "db_backup_retention" {
  description = "Backup retention period in days"
  type        = number
  default     = 3
}

variable "db_skip_final_snapshot" {
  description = "Skip final snapshot on destroy"
  type        = bool
  default     = false
}

variable "db_deletion_protection" {
  description = "Enable RDS deletion protection"
  type        = bool
  default     = true
}

variable "db_name" {
  description = "Initial database name"
  type        = string
  default     = "ephemeris"
}

variable "db_username" {
  description = "Master database username"
  type        = string
  default     = "ephuser"
}

variable "db_password" {
  description = "Master database password"
  type        = string
  sensitive   = true
}

variable "enable_elasticache" {
  description = "Whether to provision a Redis cluster"
  type        = bool
  default     = false
}

variable "redis_node_type" {
  description = "Instance size for Redis"
  type        = string
  default     = "cache.t4g.micro"
}

variable "enable_container_insights" {
  description = "Enable ECS Container Insights even when the on-demand worker is disabled. The worker enables it automatically for task-count monitoring."
  type        = bool
  default     = true
}

variable "enable_on_demand_report_worker" {
  description = "Create the opt-in report queue, DynamoDB job store, dispatcher, and separate on-demand ECS worker. Keep disabled until the durable API/application integrations are ready."
  type        = bool
  default     = false
}

variable "report_worker_cpu" {
  description = "Fargate CPU units for the separate report worker (1 vCPU by default)."
  type        = number
  default     = 1024

  validation {
    condition     = var.report_worker_cpu == 1024
    error_message = "The initial report worker is intentionally capped at 1 vCPU."
  }
}

variable "report_worker_memory" {
  description = "Fargate memory in MiB for the separate report worker (2 GiB by default)."
  type        = number
  default     = 2048

  validation {
    condition     = var.report_worker_memory == 2048
    error_message = "The initial report worker is intentionally sized at 2 GiB."
  }
}

variable "report_queue_visibility_timeout_seconds" {
  description = "Initial SQS report visibility timeout; the worker renews it while a report is active."
  type        = number
  default     = 300

  validation {
    condition     = var.report_queue_visibility_timeout_seconds >= 30 && var.report_queue_visibility_timeout_seconds <= 43200
    error_message = "SQS report visibility timeout must be between 30 seconds and 12 hours."
  }
}

variable "report_queue_max_receive_count" {
  description = "Receives before SQS moves a failed report message to the DLQ."
  type        = number
  default     = 5

  validation {
    condition     = var.report_queue_max_receive_count >= 1 && var.report_queue_max_receive_count <= 1000
    error_message = "Report queue max receive count must be between 1 and 1,000."
  }
}

variable "report_worker_scale_out_cooldown_seconds" {
  description = "Initial cooldown after scaling the report worker out; tune after measuring Fargate startup and queue wait."
  type        = number
  default     = 60

  validation {
    condition     = var.report_worker_scale_out_cooldown_seconds >= 0 && var.report_worker_scale_out_cooldown_seconds <= 3600
    error_message = "Report worker scale-out cooldown must be between 0 and 3,600 seconds."
  }
}

variable "report_worker_scale_in_cooldown_seconds" {
  description = "Cooldown after scaling in the report worker; queue-empty evaluation also adds a sustained drain period."
  type        = number
  default     = 300

  validation {
    condition     = var.report_worker_scale_in_cooldown_seconds >= 0 && var.report_worker_scale_in_cooldown_seconds <= 3600
    error_message = "Report worker scale-in cooldown must be between 0 and 3,600 seconds."
  }
}

variable "report_worker_scale_in_evaluation_periods" {
  description = "Consecutive one-minute queue-empty periods required before scaling the worker to zero."
  type        = number
  default     = 5

  validation {
    condition     = var.report_worker_scale_in_evaluation_periods >= 3 && var.report_worker_scale_in_evaluation_periods <= 30
    error_message = "Report worker scale-in evaluation must be between 3 and 30 one-minute periods."
  }
}

variable "report_queue_oldest_age_alarm_seconds" {
  description = "Queue age that raises an operational alarm; the initial value is a conservative cold-start threshold."
  type        = number
  default     = 900

  validation {
    condition     = var.report_queue_oldest_age_alarm_seconds >= 60 && var.report_queue_oldest_age_alarm_seconds <= 86400
    error_message = "Report queue age alarm must be between 60 seconds and 24 hours."
  }
}

variable "report_queue_depth_alarm_messages" {
  description = "Visible queue depth that raises an operational backlog warning for the single-task worker."
  type        = number
  default     = 5

  validation {
    condition     = var.report_queue_depth_alarm_messages >= 1 && var.report_queue_depth_alarm_messages <= 100000
    error_message = "Report queue depth alarm must be between 1 and 100,000 messages."
  }
}

variable "report_queue_inflight_alarm_messages" {
  description = "In-flight message count that raises a warning; more than one is unexpected for the single-task worker."
  type        = number
  default     = 2

  validation {
    condition     = var.report_queue_inflight_alarm_messages >= 1 && var.report_queue_inflight_alarm_messages <= 100000
    error_message = "Report queue in-flight alarm must be between 1 and 100,000 messages."
  }
}

variable "report_job_duration_alarm_ms" {
  description = "Maximum single-attempt report duration before raising an operational alarm; tune from production p95/p99."
  type        = number
  default     = 1800000

  validation {
    condition     = var.report_job_duration_alarm_ms >= 60000 && var.report_job_duration_alarm_ms <= 86400000
    error_message = "Report duration alarm must be between one minute and 24 hours in milliseconds."
  }
}

variable "report_job_table_deletion_protection" {
  description = "Protect the durable report job table from accidental deletion."
  type        = bool
  default     = true
}
