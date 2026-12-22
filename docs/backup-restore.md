# Backup and restore

The local Compose PostgreSQL data lives in the named `pgdata` volume. For exact backup, disposable restore-check, and recovery commands, use the **Backup and restore** section of [operations.md](operations.md). Store archive files outside the repository and protect them as sensitive data. Do not run a destructive restore against the configured application database without confirming the target, stopping writers, and validating a separate restore first.

For ordinary restarts use `docker compose stop` followed by `docker compose up -d --wait`; both retain named volumes. For schema changes, back up first and follow [deployment.md](deployment.md)'s upgrade sequence. Do not use `docker compose down -v` when data must be retained.
