# Optional AWS deployment example

> **COST WARNING:** This configuration creates two NAT gateways, an internet-facing ALB, RDS PostgreSQL, ElastiCache Redis, VPC endpoints, and continuously running Fargate tasks. These services incur ongoing charges even when idle. A small always-on deployment can be on the order of **several hundred US dollars per month** (rough estimate only; region, traffic, task sizing, storage, data transfer, backups, and Multi-AZ settings can change it substantially). Verify the current total with the [AWS Pricing Calculator](https://calculator.aws/) before considering any use.

This is an optional infrastructure example, not the TracePilot release. **It has not been applied, and no live AWS deployment exists.** Local Docker Compose remains the required and real release path. This folder uses plain Terraform resources and image URI inputs for containers expected to be built from the repository's future Dockerfiles.

## Architecture

- One VPC across two supplied Availability Zones, with public ALB/NAT subnets and private ECS/RDS/ElastiCache subnets. ECS tasks and data services have no public IPs.
- ECS Fargate cluster services for `api`, `web`, `worker`, and one `scheduler` task, plus a one-off `migrate` task definition.
- ALB HTTPS via ACM DNS validation in an existing Route 53 public hosted zone. HTTP redirects to HTTPS. `/v1/*`, `/health/*`, `/docs`, and `/openapi.json` route to the API; remaining paths route to web.
- Encrypted private RDS PostgreSQL 17 with seven-day backups and an RDS-managed master password, and private encrypted-in-transit and at-rest Redis 7.
- CloudWatch logs and scoped ECS execution/task roles. Application task security group ingress is limited to the ALB; egress is limited to database, Redis, and the private AWS endpoints needed for image pulls, logs, and secret injection.

## Prerequisites

- Terraform 1.6 or newer and AWS provider 5.x (the provider is pinned by the constraint in `versions.tf`).
- Docker is not needed for Terraform validation. AWS CLI credentials with permission to create the resources in this example are needed only for a real plan against AWS; no apply is part of this example.
- A Route 53 **public** hosted zone and two usable AZ names for the selected region.
- Container image URIs for API, web, worker, scheduler, and migration. The Terraform does not build or publish images.
- Secrets Manager entries created out of band. Do not supply secret values as Terraform variables.

## Secret handling

`service_secret_arns` contains only ARN references and is empty by default. Add only the secret ARNs each service needs. Terraform grants the ECS execution role `secretsmanager:GetSecretValue` on those listed ARNs, and ECS injects them at task startup. The RDS master password is generated and managed by RDS; the task definitions reference its generated secret's `password` JSON field for database client configuration. Create any application signing keys, scoped project keys, or provider credentials directly in Secrets Manager using an approved operator workflow. Never put secret values in `terraform.tfvars`, command-line arguments, outputs, or source control. Terraform state still contains resource metadata and should be protected as sensitive infrastructure data.

## Init and plan only

Copy `terraform.tfvars.example` to `terraform.tfvars` and replace the placeholders with real non-secret values (zone, domain, image URIs, AZs, and optional secret ARNs). The example file itself is not a deployable configuration.

```powershell
terraform -chdir=infrastructure/terraform init -backend=false
terraform -chdir=infrastructure/terraform fmt -check -recursive
terraform -chdir=infrastructure/terraform validate
terraform -chdir=infrastructure/terraform plan -var-file=terraform.tfvars
```

The plan command is for review only. This example is intentionally not applied. There is no deployment command or live endpoint to use.

## Migration and deployment sequencing

The `migrate` task definition runs `alembic upgrade head`. For an actual deployment, run that one-off task and wait for a successful exit before updating API, worker, scheduler, or web services. ECS task definitions do not run the migration automatically, avoiding concurrent migrations during service scale-out. The exact image entrypoint and environment variable names must match the eventual application release before any deployment is considered.

## Limitations

This is a starting point, not a production certification. Review subnet sizing, WAF/DDoS controls, autoscaling, alerting, backup restore procedures, secret rotation, TLS/domain policy, Redis availability requirements, and database capacity against the intended workload. The example currently uses a single Redis cache node and has no deployment pipeline. Costs and service availability vary by region and must be checked against current AWS documentation and pricing.
