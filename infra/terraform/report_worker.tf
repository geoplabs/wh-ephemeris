locals {
  report_worker_name             = "${local.project_name}-${var.environment}-report-worker"
  report_dispatcher_name         = "${local.project_name}-${var.environment}-report-dispatcher"
  report_jobs_table_name         = "${local.project_name}-${var.environment}-report-jobs"
  report_queue_name              = "${local.project_name}-${var.environment}-report-jobs"
  report_dlq_name                = "${local.project_name}-${var.environment}-report-jobs-dlq"
  report_worker_log_group        = "/ecs/${local.project_name}-${var.environment}-report-worker"
  report_dispatcher_log_group    = "/aws/lambda/${local.project_name}-${var.environment}-report-dispatcher"
  report_worker_metric_namespace = "WhatHoroscope/ReportWorker"
  report_ops_topic_name          = "${local.project_name}-${var.environment}-report-ops"
  report_worker_app_environment = {
    for key, value in var.app_environment : key => value
    if !contains(
      [
        "API_KEYS",
        "REPORT_IDENTITY_HMAC_SECRET",
        "REPORT_OWNER_SCOPE_SECRET",
      ],
      upper(key)
    )
  }
}

# These resources are opt-in until the API and worker adapters are ready.
# A normal apply therefore leaves the currently deployed API stack unchanged.
resource "aws_sqs_queue" "report_jobs_dlq" {
  count = var.enable_on_demand_report_worker ? 1 : 0

  name                      = local.report_dlq_name
  message_retention_seconds = 1209600
  sqs_managed_sse_enabled   = true

  tags = merge(local.tags, {
    Name = local.report_dlq_name
    Role = "report-jobs-dead-letter"
  })
}

resource "aws_sqs_queue" "report_jobs" {
  count = var.enable_on_demand_report_worker ? 1 : 0

  name                       = local.report_queue_name
  visibility_timeout_seconds = var.report_queue_visibility_timeout_seconds
  message_retention_seconds  = 345600
  receive_wait_time_seconds  = 20
  sqs_managed_sse_enabled    = true

  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.report_jobs_dlq[0].arn
    maxReceiveCount     = var.report_queue_max_receive_count
  })

  tags = merge(local.tags, {
    Name = local.report_queue_name
    Role = "report-jobs"
  })
}

resource "aws_sqs_queue_redrive_allow_policy" "report_jobs_dlq" {
  count = var.enable_on_demand_report_worker ? 1 : 0

  queue_url = aws_sqs_queue.report_jobs_dlq[0].url
  redrive_allow_policy = jsonencode({
    redrivePermission = "byQueue"
    sourceQueueArns   = [aws_sqs_queue.report_jobs[0].arn]
  })
}

resource "aws_dynamodb_table" "report_jobs" {
  count = var.enable_on_demand_report_worker ? 1 : 0

  name                        = local.report_jobs_table_name
  billing_mode                = "PAY_PER_REQUEST"
  hash_key                    = "PK"
  range_key                   = "SK"
  deletion_protection_enabled = var.report_job_table_deletion_protection

  attribute {
    name = "PK"
    type = "S"
  }
  attribute {
    name = "SK"
    type = "S"
  }
  attribute {
    name = "GSI1PK"
    type = "S"
  }
  attribute {
    name = "GSI1SK"
    type = "S"
  }
  attribute {
    name = "GSI2PK"
    type = "S"
  }
  attribute {
    name = "GSI2SK"
    type = "S"
  }

  global_secondary_index {
    name            = "report-jobs-work-index"
    hash_key        = "GSI1PK"
    range_key       = "GSI1SK"
    projection_type = "INCLUDE"
    non_key_attributes = [
      "report_id",
      "record_type",
      "state",
      "correlation_id",
      "attempt_count",
      "next_attempt_at",
      "lease_expires_at",
    ]
  }

  # Supports the registered user's My Account report list. The index projects
  # only small report summaries; request payloads and chart data stay private
  # in the base job item and are never copied into the index.
  global_secondary_index {
    name            = "report-jobs-owner-index"
    hash_key        = "GSI2PK"
    range_key       = "GSI2SK"
    projection_type = "INCLUDE"
    non_key_attributes = [
      "report_id",
      "product",
      "state",
      "created_at",
      "updated_at",
    ]
  }

  point_in_time_recovery {
    enabled = true
  }

  server_side_encryption {
    enabled = true
  }

  stream_enabled   = true
  stream_view_type = "NEW_AND_OLD_IMAGES"

  ttl {
    attribute_name = "expires_at"
    enabled        = true
  }

  tags = merge(local.tags, {
    Name = local.report_jobs_table_name
    Role = "report-job-state-and-outbox"
  })
}

resource "aws_cloudwatch_log_group" "report_worker" {
  count = var.enable_on_demand_report_worker ? 1 : 0

  name              = local.report_worker_log_group
  retention_in_days = var.log_retention_days
  tags              = local.tags
}

resource "aws_security_group" "report_worker" {
  count = var.enable_on_demand_report_worker ? 1 : 0

  name        = "${local.report_worker_name}-sg"
  description = "Egress-only security group for the private report worker task."
  vpc_id      = aws_vpc.main.id

  egress {
    description = "Reach AWS APIs, S3, and the LLM provider."
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }

  tags = merge(local.tags, { Name = "${local.report_worker_name}-sg" })
}

resource "aws_cloudwatch_log_group" "report_dispatcher" {
  count = var.enable_on_demand_report_worker ? 1 : 0

  name              = local.report_dispatcher_log_group
  retention_in_days = var.log_retention_days
  tags              = local.tags
}

# The existing API task role receives only the job-table operations needed by
# the future API adapter. SQS publishing is reserved for the dispatcher role.
resource "aws_iam_role_policy" "api_report_jobs" {
  count = var.enable_on_demand_report_worker ? 1 : 0

  name = "${local.project_name}-${var.environment}-api-report-jobs"
  role = aws_iam_role.ecs_task.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect = "Allow"
      Action = [
        "dynamodb:GetItem",
        "dynamodb:PutItem",
        "dynamodb:Query",
        "dynamodb:TransactWriteItems",
        "dynamodb:UpdateItem",
      ]
      Resource = [
        aws_dynamodb_table.report_jobs[0].arn,
        "${aws_dynamodb_table.report_jobs[0].arn}/index/*",
      ]
    }]
  })
}

resource "aws_iam_role" "report_worker_task" {
  count = var.enable_on_demand_report_worker ? 1 : 0

  name = "${local.report_worker_name}-task"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "ecs-tasks.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })

  tags = local.tags
}

resource "aws_iam_role_policy" "report_worker_task" {
  count = var.enable_on_demand_report_worker ? 1 : 0

  name = "${local.report_worker_name}-access"
  role = aws_iam_role.report_worker_task[0].id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "ConsumeReportQueue"
        Effect   = "Allow"
        Action   = ["sqs:ChangeMessageVisibility", "sqs:DeleteMessage", "sqs:GetQueueAttributes", "sqs:ReceiveMessage"]
        Resource = aws_sqs_queue.report_jobs[0].arn
      },
      {
        Sid    = "UpdateReportJobState"
        Effect = "Allow"
        Action = ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:Query", "dynamodb:TransactWriteItems", "dynamodb:UpdateItem"]
        Resource = [
          aws_dynamodb_table.report_jobs[0].arn,
          "${aws_dynamodb_table.report_jobs[0].arn}/index/*",
        ]
      },
      {
        Sid      = "UploadPrivateReportArtifacts"
        Effect   = "Allow"
        Action   = ["s3:AbortMultipartUpload", "s3:PutObject"]
        Resource = "${aws_s3_bucket.assets.arn}/reports/*"
      },
      {
        Sid      = "ProtectWorkerTaskFromScaleInDuringAJob"
        Effect   = "Allow"
        Action   = ["ecs:GetTaskProtection", "ecs:UpdateTaskProtection"]
        Resource = "arn:aws:ecs:${data.aws_region.current.name}:${data.aws_caller_identity.current.account_id}:task/${aws_ecs_cluster.main.name}/*"
        Condition = {
          ArnEquals = { "ecs:cluster" = aws_ecs_cluster.main.arn }
        }
      },
    ]
  })
}

resource "aws_ecs_task_definition" "report_worker" {
  count = var.enable_on_demand_report_worker ? 1 : 0

  family                   = local.report_worker_name
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = var.report_worker_cpu
  memory                   = var.report_worker_memory
  execution_role_arn       = aws_iam_role.ecs_task_execution.arn
  task_role_arn            = aws_iam_role.report_worker_task[0].arn

  container_definitions = jsonencode([
    {
      name        = "report-worker"
      image       = var.container_image
      essential   = true
      command     = ["python", "-m", "api.jobs.sqs_report_worker"]
      stopTimeout = 120
      # The shared image has an HTTP health check for the API. Override it for
      # this non-HTTP task: PID 1 is the SQS consumer, including while idle.
      healthCheck = {
        command     = ["CMD-SHELL", "python -c 'import os; os.kill(1, 0)'"]
        interval    = 30
        timeout     = 5
        retries     = 3
        startPeriod = 60
      }
      environment = [
        for key, value in merge(local.report_worker_app_environment, {
          APP_ENV                                 = lookup(var.app_environment, "APP_ENV", "production")
          AWS_REGION                              = data.aws_region.current.name
          REPORT_PROCESS_ROLE                     = "worker"
          REPORT_JOB_STORE_BACKEND                = "dynamodb"
          REPORT_JOB_LEASE_SECONDS                = tostring(var.report_queue_visibility_timeout_seconds)
          REPORT_JOBS_TABLE                       = aws_dynamodb_table.report_jobs[0].name
          REPORT_JOBS_QUEUE_URL                   = aws_sqs_queue.report_jobs[0].url
          REPORT_QUEUE_VISIBILITY_TIMEOUT_SECONDS = tostring(var.report_queue_visibility_timeout_seconds)
          REPORT_QUEUE_MAX_RECEIVE_COUNT          = tostring(var.report_queue_max_receive_count)
          REPORT_TASK_PROTECTION_REQUIRED         = "true"
          REPORT_TASK_PROTECTION_TTL_MINUTES      = "120"
          REPORT_TASK_PROTECTION_RENEW_SECONDS    = "60"
          REPORT_ECS_CLUSTER                      = aws_ecs_cluster.main.name
          REPORT_WORKER_METRIC_NAMESPACE          = local.report_worker_metric_namespace
          S3_BUCKET                               = aws_s3_bucket.assets.bucket
          REPORTS_USE_S3                          = "true"
          REPORTS_S3_PREFIX                       = "reports"
          REPORTS_S3_ACL                          = "private"
          REPORTS_PRESIGNED_TTL                   = "86400"
          }) : {
          name  = key
          value = tostring(value)
        }
      ]
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          awslogs-group         = aws_cloudwatch_log_group.report_worker[0].name
          awslogs-region        = data.aws_region.current.name
          awslogs-stream-prefix = "worker"
        }
      }
    }
  ])

  depends_on = [
    aws_cloudwatch_log_group.report_worker,
    aws_iam_role_policy.report_worker_task,
  ]

  tags = merge(local.tags, { Role = "report-worker" })
}

resource "aws_ecs_service" "report_worker" {
  count = var.enable_on_demand_report_worker ? 1 : 0

  name            = local.report_worker_name
  cluster         = aws_ecs_cluster.main.id
  task_definition = aws_ecs_task_definition.report_worker[0].arn
  desired_count   = 0
  launch_type     = "FARGATE"

  deployment_minimum_healthy_percent = 0
  deployment_maximum_percent         = 100

  network_configuration {
    subnets          = [for subnet in aws_subnet.public : subnet.id]
    security_groups  = [aws_security_group.report_worker[0].id]
    assign_public_ip = true
  }

  lifecycle {
    ignore_changes = [desired_count]
  }

  depends_on = [
    aws_iam_role_policy.report_worker_task,
  ]

  tags = merge(local.tags, { Role = "report-worker" })
}

# The worker has a hard 0..1 bound. Queue alarms below drive this target.
resource "aws_appautoscaling_target" "report_worker" {
  count = var.enable_on_demand_report_worker ? 1 : 0

  min_capacity       = 0
  max_capacity       = 1
  resource_id        = "service/${aws_ecs_cluster.main.name}/${aws_ecs_service.report_worker[0].name}"
  scalable_dimension = "ecs:service:DesiredCount"
  service_namespace  = "ecs"

  depends_on = [aws_ecs_service.report_worker]
}

resource "aws_appautoscaling_policy" "report_worker_scale_out" {
  count = var.enable_on_demand_report_worker ? 1 : 0

  name               = "${local.report_worker_name}-queue-scale-out"
  policy_type        = "StepScaling"
  resource_id        = aws_appautoscaling_target.report_worker[0].resource_id
  scalable_dimension = aws_appautoscaling_target.report_worker[0].scalable_dimension
  service_namespace  = aws_appautoscaling_target.report_worker[0].service_namespace

  step_scaling_policy_configuration {
    adjustment_type         = "ChangeInCapacity"
    cooldown                = var.report_worker_scale_out_cooldown_seconds
    metric_aggregation_type = "Maximum"

    step_adjustment {
      metric_interval_lower_bound = 0
      scaling_adjustment          = 1
    }
  }
}

resource "aws_appautoscaling_policy" "report_worker_scale_in" {
  count = var.enable_on_demand_report_worker ? 1 : 0

  name               = "${local.report_worker_name}-queue-scale-in"
  policy_type        = "StepScaling"
  resource_id        = aws_appautoscaling_target.report_worker[0].resource_id
  scalable_dimension = aws_appautoscaling_target.report_worker[0].scalable_dimension
  service_namespace  = aws_appautoscaling_target.report_worker[0].service_namespace

  step_scaling_policy_configuration {
    adjustment_type         = "ChangeInCapacity"
    cooldown                = var.report_worker_scale_in_cooldown_seconds
    metric_aggregation_type = "Maximum"

    step_adjustment {
      metric_interval_upper_bound = 0
      scaling_adjustment          = -1
    }
  }
}

resource "aws_sns_topic" "report_ops" {
  count = var.enable_on_demand_report_worker ? 1 : 0

  name = local.report_ops_topic_name
  tags = merge(local.tags, { Role = "report-worker-alarms" })
}

resource "aws_sns_topic_policy" "report_ops" {
  count = var.enable_on_demand_report_worker ? 1 : 0

  arn = aws_sns_topic.report_ops[0].arn
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid       = "AllowCloudWatchAlarmNotifications"
      Effect    = "Allow"
      Principal = { Service = "cloudwatch.amazonaws.com" }
      Action    = "sns:Publish"
      Resource  = aws_sns_topic.report_ops[0].arn
      Condition = {
        StringEquals = {
          "aws:SourceAccount" = data.aws_caller_identity.current.account_id
        }
        ArnLike = {
          "aws:SourceArn" = "arn:aws:cloudwatch:${data.aws_region.current.name}:${data.aws_caller_identity.current.account_id}:alarm:${local.project_name}-${var.environment}-report-*"
        }
      }
    }]
  })
}

# The single worker is sized for one report at a time. Any visible or
# in-flight message requests one task; sustained zero total backlog allows it
# to return to zero. Task protection remains a safety net during rendering.
resource "aws_cloudwatch_metric_alarm" "report_worker_scale_out" {
  count = var.enable_on_demand_report_worker ? 1 : 0

  alarm_name          = "${local.report_worker_name}-queue-scale-out"
  alarm_description   = "Start one report worker while any SQS report message is visible or in flight."
  comparison_operator = "GreaterThanOrEqualToThreshold"
  evaluation_periods  = 1
  datapoints_to_alarm = 1
  threshold           = 1
  treat_missing_data  = "notBreaching"

  metric_query {
    id          = "visible"
    return_data = false
    metric {
      metric_name = "ApproximateNumberOfMessagesVisible"
      namespace   = "AWS/SQS"
      period      = 60
      stat        = "Sum"
      dimensions  = { QueueName = aws_sqs_queue.report_jobs[0].name }
    }
  }
  metric_query {
    id          = "inflight"
    return_data = false
    metric {
      metric_name = "ApproximateNumberOfMessagesNotVisible"
      namespace   = "AWS/SQS"
      period      = 60
      stat        = "Sum"
      dimensions  = { QueueName = aws_sqs_queue.report_jobs[0].name }
    }
  }
  metric_query {
    id          = "backlog"
    expression  = "visible + inflight"
    label       = "Visible and in-flight report messages"
    period      = 60
    return_data = true
  }

  alarm_actions = [aws_appautoscaling_policy.report_worker_scale_out[0].arn]
}

resource "aws_cloudwatch_metric_alarm" "report_worker_scale_in" {
  count = var.enable_on_demand_report_worker ? 1 : 0

  alarm_name          = "${local.report_worker_name}-queue-scale-in"
  alarm_description   = "Scale the worker to zero only after visible and in-flight reports stay at zero."
  comparison_operator = "LessThanOrEqualToThreshold"
  evaluation_periods  = var.report_worker_scale_in_evaluation_periods
  datapoints_to_alarm = var.report_worker_scale_in_evaluation_periods
  threshold           = 0
  treat_missing_data  = "notBreaching"

  metric_query {
    id          = "visible"
    return_data = false
    metric {
      metric_name = "ApproximateNumberOfMessagesVisible"
      namespace   = "AWS/SQS"
      period      = 60
      stat        = "Sum"
      dimensions  = { QueueName = aws_sqs_queue.report_jobs[0].name }
    }
  }
  metric_query {
    id          = "inflight"
    return_data = false
    metric {
      metric_name = "ApproximateNumberOfMessagesNotVisible"
      namespace   = "AWS/SQS"
      period      = 60
      stat        = "Sum"
      dimensions  = { QueueName = aws_sqs_queue.report_jobs[0].name }
    }
  }
  metric_query {
    id          = "backlog"
    expression  = "visible + inflight"
    label       = "Visible and in-flight report messages"
    period      = 60
    return_data = true
  }

  alarm_actions = [aws_appautoscaling_policy.report_worker_scale_in[0].arn]
}

resource "aws_cloudwatch_metric_alarm" "report_queue_visible_depth" {
  count = var.enable_on_demand_report_worker ? 1 : 0

  alarm_name          = "${local.report_worker_name}-queue-visible-depth"
  alarm_description   = "More queued reports are waiting than the single-worker operating threshold."
  namespace           = "AWS/SQS"
  metric_name         = "ApproximateNumberOfMessagesVisible"
  dimensions          = { QueueName = aws_sqs_queue.report_jobs[0].name }
  statistic           = "Maximum"
  period              = 60
  evaluation_periods  = 3
  datapoints_to_alarm = 3
  threshold           = var.report_queue_depth_alarm_messages
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.report_ops[0].arn]
  depends_on          = [aws_sns_topic_policy.report_ops]
}

resource "aws_cloudwatch_metric_alarm" "report_queue_inflight_depth" {
  count = var.enable_on_demand_report_worker ? 1 : 0

  alarm_name          = "${local.report_worker_name}-queue-inflight-depth"
  alarm_description   = "Unexpectedly many report messages are in flight for a single-task worker."
  namespace           = "AWS/SQS"
  metric_name         = "ApproximateNumberOfMessagesNotVisible"
  dimensions          = { QueueName = aws_sqs_queue.report_jobs[0].name }
  statistic           = "Maximum"
  period              = 60
  evaluation_periods  = 2
  datapoints_to_alarm = 2
  threshold           = var.report_queue_inflight_alarm_messages
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.report_ops[0].arn]
  depends_on          = [aws_sns_topic_policy.report_ops]
}

resource "aws_cloudwatch_metric_alarm" "report_queue_oldest_age" {
  count = var.enable_on_demand_report_worker ? 1 : 0

  alarm_name          = "${local.report_worker_name}-queue-oldest-age"
  alarm_description   = "Report queue age is exceeding the configured cold-start and wait threshold."
  namespace           = "AWS/SQS"
  metric_name         = "ApproximateAgeOfOldestMessage"
  dimensions          = { QueueName = aws_sqs_queue.report_jobs[0].name }
  statistic           = "Maximum"
  period              = 60
  evaluation_periods  = 2
  datapoints_to_alarm = 2
  threshold           = var.report_queue_oldest_age_alarm_seconds
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.report_ops[0].arn]
  depends_on          = [aws_sns_topic_policy.report_ops]
}

resource "aws_cloudwatch_metric_alarm" "report_queue_dlq_depth" {
  count = var.enable_on_demand_report_worker ? 1 : 0

  alarm_name          = "${local.report_worker_name}-dead-letter-depth"
  alarm_description   = "One or more report messages have reached the dead-letter queue."
  namespace           = "AWS/SQS"
  metric_name         = "ApproximateNumberOfMessagesVisible"
  dimensions          = { QueueName = aws_sqs_queue.report_jobs_dlq[0].name }
  statistic           = "Maximum"
  period              = 60
  evaluation_periods  = 1
  datapoints_to_alarm = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.report_ops[0].arn]
  depends_on          = [aws_sns_topic_policy.report_ops]
}

resource "aws_cloudwatch_metric_alarm" "report_worker_backlog_without_capacity" {
  count = var.enable_on_demand_report_worker ? 1 : 0

  alarm_name          = "${local.report_worker_name}-backlog-without-capacity"
  alarm_description   = "Report messages remain visible or in flight while no report worker task is running."
  comparison_operator = "GreaterThanOrEqualToThreshold"
  evaluation_periods  = 3
  datapoints_to_alarm = 3
  threshold           = 1
  treat_missing_data  = "notBreaching"

  metric_query {
    id          = "visible"
    return_data = false
    metric {
      metric_name = "ApproximateNumberOfMessagesVisible"
      namespace   = "AWS/SQS"
      period      = 60
      stat        = "Sum"
      dimensions  = { QueueName = aws_sqs_queue.report_jobs[0].name }
    }
  }
  metric_query {
    id          = "inflight"
    return_data = false
    metric {
      metric_name = "ApproximateNumberOfMessagesNotVisible"
      namespace   = "AWS/SQS"
      period      = 60
      stat        = "Sum"
      dimensions  = { QueueName = aws_sqs_queue.report_jobs[0].name }
    }
  }
  metric_query {
    id          = "running"
    return_data = false
    metric {
      metric_name = "RunningTaskCount"
      namespace   = "ECS/ContainerInsights"
      period      = 60
      stat        = "Average"
      dimensions = {
        ClusterName = aws_ecs_cluster.main.name
        ServiceName = aws_ecs_service.report_worker[0].name
      }
    }
  }
  metric_query {
    id          = "backlog_without_worker"
    expression  = "IF((visible + inflight) > 0, IF(FILL(running, 0) < 1, 1, 0), 0)"
    label       = "Backlog while no worker is running"
    period      = 60
    return_data = true
  }

  alarm_actions = [aws_sns_topic.report_ops[0].arn]
  depends_on    = [aws_sns_topic_policy.report_ops]
}

resource "aws_cloudwatch_metric_alarm" "report_job_table_read_throttles" {
  count = var.enable_on_demand_report_worker ? 1 : 0

  alarm_name          = "${local.report_worker_name}-dynamodb-read-throttles"
  alarm_description   = "DynamoDB is throttling report-job table or index reads."
  evaluation_periods  = 1
  datapoints_to_alarm = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"

  metric_query {
    id          = "table_read"
    return_data = false
    metric {
      metric_name = "ReadThrottleEvents"
      namespace   = "AWS/DynamoDB"
      period      = 60
      stat        = "Sum"
      dimensions  = { TableName = aws_dynamodb_table.report_jobs[0].name }
    }
  }
  metric_query {
    id          = "work_index_read"
    return_data = false
    metric {
      metric_name = "ReadThrottleEvents"
      namespace   = "AWS/DynamoDB"
      period      = 60
      stat        = "Sum"
      dimensions = {
        TableName                = aws_dynamodb_table.report_jobs[0].name
        GlobalSecondaryIndexName = "report-jobs-work-index"
      }
    }
  }
  metric_query {
    id          = "owner_index_read"
    return_data = false
    metric {
      metric_name = "ReadThrottleEvents"
      namespace   = "AWS/DynamoDB"
      period      = 60
      stat        = "Sum"
      dimensions = {
        TableName                = aws_dynamodb_table.report_jobs[0].name
        GlobalSecondaryIndexName = "report-jobs-owner-index"
      }
    }
  }
  metric_query {
    id          = "all_read_throttles"
    expression  = "table_read + work_index_read + owner_index_read"
    label       = "Report table and index read throttles"
    period      = 60
    return_data = true
  }

  alarm_actions = [aws_sns_topic.report_ops[0].arn]
  depends_on    = [aws_sns_topic_policy.report_ops]
}

resource "aws_cloudwatch_metric_alarm" "report_job_table_write_throttles" {
  count = var.enable_on_demand_report_worker ? 1 : 0

  alarm_name          = "${local.report_worker_name}-dynamodb-write-throttles"
  alarm_description   = "DynamoDB is throttling report-job table or index writes."
  evaluation_periods  = 1
  datapoints_to_alarm = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"

  metric_query {
    id          = "table_write"
    return_data = false
    metric {
      metric_name = "WriteThrottleEvents"
      namespace   = "AWS/DynamoDB"
      period      = 60
      stat        = "Sum"
      dimensions  = { TableName = aws_dynamodb_table.report_jobs[0].name }
    }
  }
  metric_query {
    id          = "work_index_write"
    return_data = false
    metric {
      metric_name = "WriteThrottleEvents"
      namespace   = "AWS/DynamoDB"
      period      = 60
      stat        = "Sum"
      dimensions = {
        TableName                = aws_dynamodb_table.report_jobs[0].name
        GlobalSecondaryIndexName = "report-jobs-work-index"
      }
    }
  }
  metric_query {
    id          = "owner_index_write"
    return_data = false
    metric {
      metric_name = "WriteThrottleEvents"
      namespace   = "AWS/DynamoDB"
      period      = 60
      stat        = "Sum"
      dimensions = {
        TableName                = aws_dynamodb_table.report_jobs[0].name
        GlobalSecondaryIndexName = "report-jobs-owner-index"
      }
    }
  }
  metric_query {
    id          = "all_write_throttles"
    expression  = "table_write + work_index_write + owner_index_write"
    label       = "Report table and index write throttles"
    period      = 60
    return_data = true
  }

  alarm_actions = [aws_sns_topic.report_ops[0].arn]
  depends_on    = [aws_sns_topic_policy.report_ops]
}

resource "aws_cloudwatch_metric_alarm" "report_job_table_system_errors" {
  count = var.enable_on_demand_report_worker ? 1 : 0

  alarm_name          = "${local.report_worker_name}-dynamodb-system-errors"
  alarm_description   = "DynamoDB reports one or more system errors for report jobs."
  evaluation_periods  = 1
  datapoints_to_alarm = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"

  metric_query {
    id          = "get_item"
    return_data = false
    metric {
      metric_name = "SystemErrors"
      namespace   = "AWS/DynamoDB"
      period      = 60
      stat        = "Sum"
      dimensions = {
        TableName = aws_dynamodb_table.report_jobs[0].name
        Operation = "GetItem"
      }
    }
  }
  metric_query {
    id          = "put_item"
    return_data = false
    metric {
      metric_name = "SystemErrors"
      namespace   = "AWS/DynamoDB"
      period      = 60
      stat        = "Sum"
      dimensions = {
        TableName = aws_dynamodb_table.report_jobs[0].name
        Operation = "PutItem"
      }
    }
  }
  metric_query {
    id          = "update_item"
    return_data = false
    metric {
      metric_name = "SystemErrors"
      namespace   = "AWS/DynamoDB"
      period      = 60
      stat        = "Sum"
      dimensions = {
        TableName = aws_dynamodb_table.report_jobs[0].name
        Operation = "UpdateItem"
      }
    }
  }
  metric_query {
    id          = "query"
    return_data = false
    metric {
      metric_name = "SystemErrors"
      namespace   = "AWS/DynamoDB"
      period      = 60
      stat        = "Sum"
      dimensions = {
        TableName = aws_dynamodb_table.report_jobs[0].name
        Operation = "Query"
      }
    }
  }
  metric_query {
    id          = "transact_write"
    return_data = false
    metric {
      metric_name = "SystemErrors"
      namespace   = "AWS/DynamoDB"
      period      = 60
      stat        = "Sum"
      dimensions = {
        TableName = aws_dynamodb_table.report_jobs[0].name
        Operation = "TransactWriteItems"
      }
    }
  }
  metric_query {
    id          = "describe_stream"
    return_data = false
    metric {
      metric_name = "SystemErrors"
      namespace   = "AWS/DynamoDB"
      period      = 60
      stat        = "Sum"
      dimensions = {
        TableName = aws_dynamodb_table.report_jobs[0].name
        Operation = "DescribeStream"
      }
    }
  }
  metric_query {
    id          = "get_records"
    return_data = false
    metric {
      metric_name = "SystemErrors"
      namespace   = "AWS/DynamoDB"
      period      = 60
      stat        = "Sum"
      dimensions = {
        TableName = aws_dynamodb_table.report_jobs[0].name
        Operation = "GetRecords"
      }
    }
  }
  metric_query {
    id          = "get_shard_iterator"
    return_data = false
    metric {
      metric_name = "SystemErrors"
      namespace   = "AWS/DynamoDB"
      period      = 60
      stat        = "Sum"
      dimensions = {
        TableName = aws_dynamodb_table.report_jobs[0].name
        Operation = "GetShardIterator"
      }
    }
  }
  metric_query {
    id          = "all_system_errors"
    expression  = "get_item + put_item + update_item + query + transact_write + describe_stream + get_records + get_shard_iterator"
    label       = "Report table system errors"
    period      = 60
    return_data = true
  }

  alarm_actions = [aws_sns_topic.report_ops[0].arn]
  depends_on    = [aws_sns_topic_policy.report_ops]
}

resource "aws_cloudwatch_log_metric_filter" "report_s3_upload_failures" {
  count = var.enable_on_demand_report_worker ? 1 : 0

  name           = "${local.report_worker_name}-s3-upload-failures"
  log_group_name = aws_cloudwatch_log_group.report_worker[0].name
  pattern        = "REPORT_S3_UPLOAD_FAILED"

  metric_transformation {
    name          = "ReportS3UploadFailures"
    namespace     = local.report_worker_metric_namespace
    value         = "1"
    default_value = 0
  }
}

resource "aws_cloudwatch_metric_alarm" "report_s3_upload_failures" {
  count = var.enable_on_demand_report_worker ? 1 : 0

  alarm_name          = "${local.report_worker_name}-s3-upload-failures"
  alarm_description   = "A report artifact could not be uploaded to the configured S3 bucket."
  namespace           = local.report_worker_metric_namespace
  metric_name         = "ReportS3UploadFailures"
  statistic           = "Sum"
  period              = 60
  evaluation_periods  = 1
  datapoints_to_alarm = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.report_ops[0].arn]
  depends_on          = [aws_cloudwatch_log_metric_filter.report_s3_upload_failures, aws_sns_topic_policy.report_ops]
}

resource "aws_cloudwatch_log_metric_filter" "report_terminal_failures" {
  count = var.enable_on_demand_report_worker ? 1 : 0

  name           = "${local.report_worker_name}-terminal-failures"
  log_group_name = aws_cloudwatch_log_group.report_dispatcher[0].name
  pattern        = "REPORT_JOB_TERMINAL_FAILURE"

  metric_transformation {
    name          = "ReconciledTerminalReportFailures"
    namespace     = local.report_worker_metric_namespace
    value         = "1"
    default_value = 0
  }
}

resource "aws_cloudwatch_log_metric_filter" "report_outbox_dispatch_failures" {
  count = var.enable_on_demand_report_worker ? 1 : 0

  name           = "${local.report_dispatcher_name}-dispatch-failures"
  log_group_name = aws_cloudwatch_log_group.report_dispatcher[0].name
  pattern        = "REPORT_OUTBOX_STREAM_RECORD_FAILED"

  metric_transformation {
    name          = "ReportOutboxDispatchFailures"
    namespace     = local.report_worker_metric_namespace
    value         = "1"
    default_value = 0
  }
}

resource "aws_cloudwatch_metric_alarm" "report_outbox_dispatch_failures" {
  count = var.enable_on_demand_report_worker ? 1 : 0

  alarm_name          = "${local.report_dispatcher_name}-dispatch-failures"
  alarm_description   = "The DynamoDB stream dispatcher failed to process a report outbox record."
  namespace           = local.report_worker_metric_namespace
  metric_name         = "ReportOutboxDispatchFailures"
  statistic           = "Sum"
  period              = 60
  evaluation_periods  = 1
  datapoints_to_alarm = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.report_ops[0].arn]
  depends_on          = [aws_cloudwatch_log_metric_filter.report_outbox_dispatch_failures, aws_sns_topic_policy.report_ops]
}

resource "aws_cloudwatch_metric_alarm" "report_terminal_failures" {
  count = var.enable_on_demand_report_worker ? 1 : 0

  alarm_name          = "${local.report_worker_name}-terminal-report-failures"
  alarm_description   = "One or more report jobs reached a terminal failure or exhausted crash recovery."
  comparison_operator = "GreaterThanOrEqualToThreshold"
  evaluation_periods  = 1
  datapoints_to_alarm = 1
  threshold           = 1
  treat_missing_data  = "notBreaching"

  metric_query {
    id          = "worker_failures"
    return_data = false
    metric {
      metric_name = "TerminalReportFailures"
      namespace   = local.report_worker_metric_namespace
      period      = 60
      stat        = "Sum"
    }
  }
  metric_query {
    id          = "expired_failures"
    return_data = false
    metric {
      metric_name = "ReconciledTerminalReportFailures"
      namespace   = local.report_worker_metric_namespace
      period      = 60
      stat        = "Sum"
    }
  }
  metric_query {
    id          = "terminal_failures"
    expression  = "worker_failures + expired_failures"
    label       = "Terminal report failures"
    period      = 60
    return_data = true
  }

  alarm_actions = [aws_sns_topic.report_ops[0].arn]
  depends_on    = [aws_cloudwatch_log_metric_filter.report_terminal_failures, aws_sns_topic_policy.report_ops]
}

resource "aws_cloudwatch_metric_alarm" "report_job_duration" {
  count = var.enable_on_demand_report_worker ? 1 : 0

  alarm_name          = "${local.report_worker_name}-job-duration"
  alarm_description   = "A report render attempt exceeded the configured duration threshold."
  namespace           = local.report_worker_metric_namespace
  metric_name         = "ReportJobDurationMs"
  statistic           = "Maximum"
  period              = 60
  evaluation_periods  = 1
  datapoints_to_alarm = 1
  threshold           = var.report_job_duration_alarm_ms
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.report_ops[0].arn]
  depends_on          = [aws_sns_topic_policy.report_ops]
}

resource "aws_iam_role" "report_dispatcher" {
  count = var.enable_on_demand_report_worker ? 1 : 0

  name = local.report_dispatcher_name
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "lambda.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })

  tags = local.tags
}

resource "aws_iam_role_policy" "report_dispatcher" {
  count = var.enable_on_demand_report_worker ? 1 : 0

  name = "${local.report_dispatcher_name}-access"
  role = aws_iam_role.report_dispatcher[0].id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "DispatchReportMessages"
        Effect   = "Allow"
        Action   = ["sqs:SendMessage"]
        Resource = aws_sqs_queue.report_jobs[0].arn
      },
      {
        Sid    = "ReadAndUpdateOutbox"
        Effect = "Allow"
        Action = [
          "dynamodb:GetItem",
          "dynamodb:Query",
          "dynamodb:TransactWriteItems",
          "dynamodb:UpdateItem",
        ]
        Resource = [
          aws_dynamodb_table.report_jobs[0].arn,
          "${aws_dynamodb_table.report_jobs[0].arn}/index/*",
        ]
      },
      {
        Sid      = "ReadOutboxStream"
        Effect   = "Allow"
        Action   = ["dynamodb:DescribeStream", "dynamodb:GetRecords", "dynamodb:GetShardIterator", "dynamodb:ListStreams"]
        Resource = "${aws_dynamodb_table.report_jobs[0].arn}/stream/*"
      },
      {
        Sid      = "DescribeReportJobTableForStreamConsumer"
        Effect   = "Allow"
        Action   = ["dynamodb:DescribeTable"]
        Resource = aws_dynamodb_table.report_jobs[0].arn
      },
      {
        Sid      = "WriteDispatcherLogs"
        Effect   = "Allow"
        Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
        Resource = "${aws_cloudwatch_log_group.report_dispatcher[0].arn}:*"
      },
    ]
  })
}

resource "aws_lambda_function" "report_dispatcher" {
  count = var.enable_on_demand_report_worker ? 1 : 0

  function_name    = local.report_dispatcher_name
  role             = aws_iam_role.report_dispatcher[0].arn
  runtime          = "python3.12"
  handler          = "report_dispatcher.handler"
  filename         = "${path.module}/.terraform/report_dispatcher.zip"
  source_code_hash = filebase64sha256("${path.module}/.terraform/report_dispatcher.zip")
  timeout          = 30
  memory_size      = 256

  environment {
    variables = {
      REPORT_JOBS_TABLE              = aws_dynamodb_table.report_jobs[0].name
      REPORT_JOBS_QUEUE_URL          = aws_sqs_queue.report_jobs[0].url
      REPORT_QUEUE_MAX_RECEIVE_COUNT = tostring(var.report_queue_max_receive_count)
    }
  }

  depends_on = [
    aws_cloudwatch_log_group.report_dispatcher,
    aws_iam_role_policy.report_dispatcher,
  ]

  tags = merge(local.tags, { Role = "report-outbox-dispatcher" })
}

resource "aws_lambda_event_source_mapping" "report_dispatcher" {
  count = var.enable_on_demand_report_worker ? 1 : 0

  event_source_arn                   = aws_dynamodb_table.report_jobs[0].stream_arn
  function_name                      = aws_lambda_function.report_dispatcher[0].arn
  starting_position                  = "TRIM_HORIZON"
  batch_size                         = 10
  maximum_batching_window_in_seconds = 1
  maximum_record_age_in_seconds      = 3600
  maximum_retry_attempts             = 5
  bisect_batch_on_function_error     = true
  function_response_types            = ["ReportBatchItemFailures"]
}

resource "aws_cloudwatch_event_rule" "report_outbox_reconcile" {
  count = var.enable_on_demand_report_worker ? 1 : 0

  name                = "${local.report_dispatcher_name}-reconcile"
  description         = "Retry due report outbox records if a DynamoDB Stream dispatch was missed."
  schedule_expression = "rate(1 minute)"
  state               = "ENABLED"
  tags                = local.tags
}

resource "aws_cloudwatch_event_target" "report_outbox_reconcile" {
  count = var.enable_on_demand_report_worker ? 1 : 0

  rule      = aws_cloudwatch_event_rule.report_outbox_reconcile[0].name
  target_id = "report-outbox-dispatcher"
  arn       = aws_lambda_function.report_dispatcher[0].arn
}

resource "aws_lambda_permission" "report_outbox_reconcile" {
  count = var.enable_on_demand_report_worker ? 1 : 0

  statement_id  = "AllowEventBridgeReportOutboxReconcile"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.report_dispatcher[0].function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.report_outbox_reconcile[0].arn
}

resource "aws_cloudwatch_dashboard" "report_worker" {
  count = var.enable_on_demand_report_worker ? 1 : 0

  dashboard_name = "${local.project_name}-${var.environment}-report-worker"
  dashboard_body = jsonencode({
    widgets = [
      {
        type = "metric", x = 0, y = 0, width = 12, height = 6,
        properties = {
          title  = "Report queue depth"
          view   = "timeSeries"
          region = data.aws_region.current.name
          period = 60
          metrics = [
            ["AWS/SQS", "ApproximateNumberOfMessagesVisible", "QueueName", aws_sqs_queue.report_jobs[0].name, { stat = "Maximum", label = "Visible" }],
            ["AWS/SQS", "ApproximateNumberOfMessagesNotVisible", "QueueName", aws_sqs_queue.report_jobs[0].name, { stat = "Maximum", label = "In flight" }],
          ]
        }
      },
      {
        type = "metric", x = 12, y = 0, width = 12, height = 6,
        properties = {
          title  = "Oldest report and dead-letter queue"
          view   = "timeSeries"
          region = data.aws_region.current.name
          period = 60
          metrics = [
            ["AWS/SQS", "ApproximateAgeOfOldestMessage", "QueueName", aws_sqs_queue.report_jobs[0].name, { stat = "Maximum", label = "Oldest report (seconds)" }],
            ["AWS/SQS", "ApproximateNumberOfMessagesVisible", "QueueName", aws_sqs_queue.report_jobs_dlq[0].name, { stat = "Maximum", label = "DLQ visible" }],
          ]
        }
      },
      {
        type = "metric", x = 0, y = 6, width = 12, height = 6,
        properties = {
          title  = "Worker task count and utilization"
          view   = "timeSeries"
          region = data.aws_region.current.name
          period = 60
          metrics = [
            ["ECS/ContainerInsights", "RunningTaskCount", "ClusterName", aws_ecs_cluster.main.name, "ServiceName", aws_ecs_service.report_worker[0].name, { stat = "Average", label = "Running tasks" }],
            ["ECS/ContainerInsights", "DesiredTaskCount", "ClusterName", aws_ecs_cluster.main.name, "ServiceName", aws_ecs_service.report_worker[0].name, { stat = "Average", label = "Desired tasks" }],
            ["AWS/ECS", "CPUUtilization", "ClusterName", aws_ecs_cluster.main.name, "ServiceName", aws_ecs_service.report_worker[0].name, { stat = "Average", yAxis = "right", label = "CPU %" }],
            ["AWS/ECS", "MemoryUtilization", "ClusterName", aws_ecs_cluster.main.name, "ServiceName", aws_ecs_service.report_worker[0].name, { stat = "Average", yAxis = "right", label = "Memory %" }],
          ]
        }
      },
      {
        type = "metric", x = 12, y = 6, width = 12, height = 6,
        properties = {
          title  = "Report render duration and failures"
          view   = "timeSeries"
          region = data.aws_region.current.name
          period = 60
          metrics = [
            [local.report_worker_metric_namespace, "ReportJobDurationMs", { stat = "Average", label = "Average attempt (ms)" }],
            [local.report_worker_metric_namespace, "ReportJobDurationMs", { stat = "Maximum", label = "Maximum attempt (ms)" }],
            [local.report_worker_metric_namespace, "TerminalReportFailures", { stat = "Sum", yAxis = "right", label = "Terminal failures" }],
            [local.report_worker_metric_namespace, "RetryableReportFailures", { stat = "Sum", yAxis = "right", label = "Retryable failures" }],
          ]
        }
      },
      {
        type = "metric", x = 0, y = 12, width = 12, height = 6,
        properties = {
          title  = "Report-job DynamoDB and dispatcher errors"
          view   = "timeSeries"
          region = data.aws_region.current.name
          period = 60
          metrics = [
            ["AWS/DynamoDB", "ReadThrottleEvents", "TableName", aws_dynamodb_table.report_jobs[0].name, { stat = "Sum" }],
            ["AWS/DynamoDB", "ReadThrottleEvents", "TableName", aws_dynamodb_table.report_jobs[0].name, "GlobalSecondaryIndexName", "report-jobs-work-index", { stat = "Sum" }],
            ["AWS/DynamoDB", "ReadThrottleEvents", "TableName", aws_dynamodb_table.report_jobs[0].name, "GlobalSecondaryIndexName", "report-jobs-owner-index", { stat = "Sum" }],
            ["AWS/DynamoDB", "WriteThrottleEvents", "TableName", aws_dynamodb_table.report_jobs[0].name, { stat = "Sum" }],
            ["AWS/DynamoDB", "WriteThrottleEvents", "TableName", aws_dynamodb_table.report_jobs[0].name, "GlobalSecondaryIndexName", "report-jobs-work-index", { stat = "Sum" }],
            ["AWS/DynamoDB", "WriteThrottleEvents", "TableName", aws_dynamodb_table.report_jobs[0].name, "GlobalSecondaryIndexName", "report-jobs-owner-index", { stat = "Sum" }],
            ["AWS/DynamoDB", "SystemErrors", "TableName", aws_dynamodb_table.report_jobs[0].name, "Operation", "GetItem", { stat = "Sum" }],
            ["AWS/DynamoDB", "SystemErrors", "TableName", aws_dynamodb_table.report_jobs[0].name, "Operation", "PutItem", { stat = "Sum" }],
            ["AWS/DynamoDB", "SystemErrors", "TableName", aws_dynamodb_table.report_jobs[0].name, "Operation", "UpdateItem", { stat = "Sum" }],
            ["AWS/DynamoDB", "SystemErrors", "TableName", aws_dynamodb_table.report_jobs[0].name, "Operation", "Query", { stat = "Sum" }],
            ["AWS/DynamoDB", "SystemErrors", "TableName", aws_dynamodb_table.report_jobs[0].name, "Operation", "TransactWriteItems", { stat = "Sum" }],
            ["AWS/DynamoDB", "SystemErrors", "TableName", aws_dynamodb_table.report_jobs[0].name, "Operation", "DescribeStream", { stat = "Sum" }],
            ["AWS/DynamoDB", "SystemErrors", "TableName", aws_dynamodb_table.report_jobs[0].name, "Operation", "GetRecords", { stat = "Sum" }],
            ["AWS/DynamoDB", "SystemErrors", "TableName", aws_dynamodb_table.report_jobs[0].name, "Operation", "GetShardIterator", { stat = "Sum" }],
            [local.report_worker_metric_namespace, "ReportOutboxDispatchFailures", { stat = "Sum" }],
          ]
        }
      },
      {
        type = "metric", x = 12, y = 12, width = 12, height = 6,
        properties = {
          title  = "API load-balancer health (separate from worker health)"
          view   = "timeSeries"
          region = data.aws_region.current.name
          period = 60
          metrics = [
            ["AWS/ApplicationELB", "HealthyHostCount", "LoadBalancer", aws_lb.app.arn_suffix, "TargetGroup", aws_lb_target_group.app.arn_suffix, { stat = "Minimum", label = "Healthy API targets" }],
            ["AWS/ApplicationELB", "UnHealthyHostCount", "LoadBalancer", aws_lb.app.arn_suffix, "TargetGroup", aws_lb_target_group.app.arn_suffix, { stat = "Maximum", label = "Unhealthy API targets" }],
          ]
        }
      },
      {
        type = "metric", x = 0, y = 18, width = 12, height = 6,
        properties = {
          title  = "Artifact and recovery errors"
          view   = "timeSeries"
          region = data.aws_region.current.name
          period = 60
          metrics = [
            [local.report_worker_metric_namespace, "ReportS3UploadFailures", { stat = "Sum", label = "S3 upload failures" }],
            [local.report_worker_metric_namespace, "ReconciledTerminalReportFailures", { stat = "Sum", label = "Expired-job terminal failures" }],
          ]
        }
      },
    ]
  })
}
