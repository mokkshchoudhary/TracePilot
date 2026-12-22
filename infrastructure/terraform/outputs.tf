output "application_url" {
  description = "HTTPS URL for the application."
  value       = "https://${var.domain_name}"
}

output "alb_dns_name" {
  description = "Application Load Balancer DNS name."
  value       = aws_lb.main.dns_name
}

output "ecs_cluster_name" {
  description = "ECS cluster name."
  value       = aws_ecs_cluster.main.name
}

output "ecs_service_names" {
  description = "Names of the API, web, worker, and scheduler services."
  value = {
    api       = aws_ecs_service.api.name
    web       = aws_ecs_service.web.name
    worker    = aws_ecs_service.worker.name
    scheduler = aws_ecs_service.scheduler.name
  }
}

output "migration_task_definition" {
  description = "Task definition family to use for the one-off database migration task."
  value       = aws_ecs_task_definition.service["migrate"].family
}

output "database_endpoint" {
  description = "Private PostgreSQL host and port (no credential material)."
  value       = "${aws_db_instance.main.address}:${aws_db_instance.main.port}"
}
