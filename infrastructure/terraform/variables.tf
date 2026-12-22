variable "aws_region" {
  description = "AWS region for the optional example deployment."
  type        = string
  default     = "us-east-1"
}

variable "name" {
  description = "Short deployment name used in resource names."
  type        = string
  default     = "tracepilot"
  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,18}$", var.name))
    error_message = "name must be 2-19 lowercase letters, digits, or hyphens and start with a letter."
  }
}

variable "vpc_cidr" {
  description = "IPv4 CIDR block for the VPC."
  type        = string
  default     = "10.40.0.0/16"
}

variable "availability_zones" {
  description = "Exactly two availability zones in the selected region."
  type        = list(string)
  validation {
    condition     = length(var.availability_zones) == 2 && var.availability_zones[0] != var.availability_zones[1]
    error_message = "Specify two distinct availability zones."
  }
}

variable "route53_zone_id" {
  description = "Existing Route 53 public hosted zone ID for the application domain."
  type        = string
}

variable "domain_name" {
  description = "DNS name for the application (for example, tracepilot.example.com)."
  type        = string
}

variable "api_image" {
  description = "ECR or other ECS-compatible container image URI for the API."
  type        = string
}

variable "web_image" {
  description = "Container image URI for the Next.js web application."
  type        = string
}

variable "worker_image" {
  description = "Container image URI for the Celery worker."
  type        = string
}

variable "scheduler_image" {
  description = "Container image URI for the scheduler."
  type        = string
}

variable "migrate_image" {
  description = "Container image URI whose command can run alembic upgrade head."
  type        = string
}

variable "service_secret_arns" {
  description = "Per-service maps of ECS environment variable names to pre-created Secrets Manager secret ARNs. Values are injected as ECS secrets and never stored as secret plaintext here."
  type        = map(map(string))
  default     = {}
  validation {
    condition     = alltrue([for service, secrets in var.service_secret_arns : contains(["api", "web", "worker", "scheduler", "migrate"], service) && alltrue([for k, v in secrets : can(regex("^[A-Z][A-Z0-9_]*$", k)) && can(regex("^arn:[^:]+:secretsmanager:[^:]+:[0-9]{12}:secret:.+$", v))])])
    error_message = "Service keys must be api, web, worker, scheduler, or migrate; secret names must be environment variable identifiers and values must be Secrets Manager ARNs."
  }
}

variable "db_multi_az" {
  description = "Enable Multi-AZ RDS standby."
  type        = bool
  default     = false
}

variable "db_deletion_protection" {
  description = "Protect the RDS instance from accidental deletion."
  type        = bool
  default     = true
}

variable "db_instance_class" {
  description = "RDS instance class; choose based on workload and current pricing."
  type        = string
  default     = "db.t4g.micro"
}

variable "redis_node_type" {
  description = "ElastiCache node type; choose based on workload and current pricing."
  type        = string
  default     = "cache.t4g.micro"
}

variable "task_cpu" {
  description = "Fargate task CPU units."
  type        = number
  default     = 512
}

variable "task_memory" {
  description = "Fargate task memory in MiB."
  type        = number
  default     = 1024
}

variable "api_desired_count" {
  description = "Number of API tasks."
  type        = number
  default     = 2
  validation {
    condition     = var.api_desired_count >= 1
    error_message = "At least one API task is required."
  }
}

variable "web_desired_count" {
  description = "Number of web tasks."
  type        = number
  default     = 2
}

variable "worker_desired_count" {
  description = "Number of worker tasks."
  type        = number
  default     = 1
}

variable "log_retention_days" {
  description = "CloudWatch log retention in days."
  type        = number
  default     = 30
}

variable "tags" {
  description = "Additional tags applied to supported resources."
  type        = map(string)
  default     = {}
}
