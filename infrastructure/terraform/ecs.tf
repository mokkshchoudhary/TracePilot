resource "aws_cloudwatch_log_group" "service" {
  for_each          = toset(local.service_names)
  name              = "/ecs/${var.name}/${each.key}"
  retention_in_days = var.log_retention_days
  tags              = var.tags
}

resource "aws_ecs_cluster" "main" {
  name = var.name
  setting {
    name  = "containerInsights"
    value = "enabled"
  }
  tags = var.tags
}

locals {
  image_by_service = {
    api       = var.api_image
    web       = var.web_image
    worker    = var.worker_image
    scheduler = var.scheduler_image
    migrate   = var.migrate_image
  }
  port_by_service = { api = 8000, web = 3000 }
  command_by_service = {
    worker    = ["celery", "-A", "tracepilot_api.worker", "worker", "--loglevel=INFO"]
    scheduler = ["python", "-m", "tracepilot_api.scheduler"]
    migrate   = ["alembic", "upgrade", "head"]
  }
  service_db_secret = {
    api       = true
    worker    = true
    scheduler = true
    migrate   = true
    web       = false
  }
}

resource "aws_ecs_task_definition" "service" {
  for_each                 = toset(local.service_names)
  family                   = "${var.name}-${each.key}"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = var.task_cpu
  memory                   = var.task_memory
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.task[each.key].arn
  container_definitions = jsonencode([{
    name      = each.key
    image     = local.image_by_service[each.key]
    essential = true
    command   = lookup(local.command_by_service, each.key, null)
    portMappings = contains(["api", "web"], each.key) ? [{
      containerPort = local.port_by_service[each.key]
      protocol      = "tcp"
    }] : []
    environment = concat([
      { name = "TRACEPILOT_DB_HOST", value = aws_db_instance.main.address },
      { name = "TRACEPILOT_DB_PORT", value = "5432" },
      { name = "TRACEPILOT_DB_NAME", value = "tracepilot" },
      { name = "TRACEPILOT_REDIS_HOST", value = aws_elasticache_replication_group.main.primary_endpoint_address },
      { name = "TRACEPILOT_REDIS_PORT", value = "6379" }
    ], each.key == "web" ? [{ name = "TRACEPILOT_API_INTERNAL_URL", value = "http://${aws_lb.main.dns_name}" }] : [])
    secrets = concat(
      [for name, arn in lookup(var.service_secret_arns, each.key, {}) : { name = name, valueFrom = arn }],
      local.service_db_secret[each.key] ? [{
        name      = "TRACEPILOT_DB_PASSWORD"
        valueFrom = "${aws_db_instance.main.master_user_secret[0].secret_arn}:password::"
      }] : []
    )
    logConfiguration = {
      logDriver = "awslogs"
      options = {
        awslogs-group         = aws_cloudwatch_log_group.service[each.key].name
        awslogs-region        = var.aws_region
        awslogs-stream-prefix = each.key
      }
    }
    healthCheck = each.key == "api" ? {
      command     = ["CMD-SHELL", "python -c \"import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health/ready', timeout=3)\""]
      interval    = 30
      timeout     = 5
      retries     = 3
      startPeriod = 30
    } : null
  }])
  tags = var.tags
}

resource "aws_ecs_service" "api" {
  name            = "api"
  cluster         = aws_ecs_cluster.main.id
  task_definition = aws_ecs_task_definition.service["api"].arn
  desired_count   = var.api_desired_count
  launch_type     = "FARGATE"
  network_configuration {
    subnets          = aws_subnet.private[*].id
    security_groups  = [aws_security_group.tasks["api"].id]
    assign_public_ip = false
  }
  load_balancer {
    target_group_arn = aws_lb_target_group.api.arn
    container_name   = "api"
    container_port   = 8000
  }
  depends_on = [aws_lb_listener.https]
  tags       = var.tags
}

resource "aws_ecs_service" "web" {
  name            = "web"
  cluster         = aws_ecs_cluster.main.id
  task_definition = aws_ecs_task_definition.service["web"].arn
  desired_count   = var.web_desired_count
  launch_type     = "FARGATE"
  network_configuration {
    subnets          = aws_subnet.private[*].id
    security_groups  = [aws_security_group.tasks["web"].id]
    assign_public_ip = false
  }
  load_balancer {
    target_group_arn = aws_lb_target_group.web.arn
    container_name   = "web"
    container_port   = 3000
  }
  depends_on = [aws_lb_listener.https]
  tags       = var.tags
}

resource "aws_ecs_service" "worker" {
  name            = "worker"
  cluster         = aws_ecs_cluster.main.id
  task_definition = aws_ecs_task_definition.service["worker"].arn
  desired_count   = var.worker_desired_count
  launch_type     = "FARGATE"
  network_configuration {
    subnets          = aws_subnet.private[*].id
    security_groups  = [aws_security_group.tasks["worker"].id]
    assign_public_ip = false
  }
  tags = var.tags
}

resource "aws_ecs_service" "scheduler" {
  name            = "scheduler"
  cluster         = aws_ecs_cluster.main.id
  task_definition = aws_ecs_task_definition.service["scheduler"].arn
  desired_count   = 1
  launch_type     = "FARGATE"
  network_configuration {
    subnets          = aws_subnet.private[*].id
    security_groups  = [aws_security_group.tasks["scheduler"].id]
    assign_public_ip = false
  }
  tags = var.tags
}

