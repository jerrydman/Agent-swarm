resource "aws_ecs_cluster" "app" {
  name = var.name

  setting {
    name  = "containerInsights"
    value = "enabled"
  }
}

resource "aws_cloudwatch_log_group" "app" {
  name              = "/ecs/${var.name}"
  retention_in_days = var.log_retention_days
}

locals {
  # DOCS_S3_BUCKET is set automatically when the bucket exists, so there's
  # no separate manual step to keep it in sync with the bucket's real name.
  # Anything explicitly set in var.app_env still wins (merge order below).
  auto_env  = var.use_s3_docs ? { DOCS_S3_BUCKET = aws_s3_bucket.docs[0].bucket } : {}
  merged_env = merge(local.auto_env, var.app_env)

  # Non-secret env vars in ECS container-definition shape.
  plain_env = [for k, v in local.merged_env : { name = k, value = v }]

  # Secrets: each Secrets Manager entry surfaces as an env var of the same
  # logical name (e.g. the secret "agent-swarm/ANTHROPIC_API_KEY" becomes the
  # env var ANTHROPIC_API_KEY inside the container).
  secret_env = [
    for name, secret in aws_secretsmanager_secret.app : {
      name      = name
      valueFrom = secret.arn
    }
  ]

  # /data inside the container, backed by EFS, when use_efs_docs is on.
  mount_points = var.use_efs_docs ? [
    { sourceVolume = "docs", containerPath = "/data", readOnly = false }
  ] : []
}

resource "aws_ecs_task_definition" "app" {
  family                   = var.name
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = var.task_cpu
  memory                   = var.task_memory
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.task.arn

  dynamic "volume" {
    for_each = var.use_efs_docs ? [1] : []
    content {
      name = "docs"
      efs_volume_configuration {
        file_system_id = aws_efs_file_system.docs[0].id
        root_directory = "/"
      }
    }
  }

  container_definitions = jsonencode([
    {
      name      = var.name
      image     = "${aws_ecr_repository.app.repository_url}:${var.image_tag}"
      essential = true

      portMappings = [{
        containerPort = 3000
        protocol      = "tcp"
      }]

      environment = local.plain_env
      secrets     = local.secret_env
      mountPoints = local.mount_points

      logConfiguration = {
        logDriver = "awslogs"
        options = {
          "awslogs-group"         = aws_cloudwatch_log_group.app.name
          "awslogs-region"        = var.aws_region
          "awslogs-stream-prefix" = "ecs"
        }
      }
    }
  ])
}

resource "aws_ecs_service" "app" {
  name            = var.name
  cluster         = aws_ecs_cluster.app.id
  task_definition = aws_ecs_task_definition.app.arn
  desired_count   = var.desired_count
  launch_type     = "FARGATE"

  network_configuration {
    subnets          = var.private_subnet_ids
    security_groups  = [aws_security_group.service.id]
    assign_public_ip = false # private subnets; outbound via NAT
  }

  load_balancer {
    target_group_arn = aws_lb_target_group.app.arn
    container_name   = var.name
    container_port   = 3000
  }

  depends_on = [aws_lb_listener.https, aws_efs_mount_target.docs]
}
