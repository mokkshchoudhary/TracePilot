# Data retention and snapshots

TracePilot has separate retention settings for traces, snapshot content, evaluation run results, and audit events. The scheduler applies bounded cleanup batches and writes a redacted `retention.cleaned` audit event. Defaults in `src/tracepilot_api/retention.py` are 30 days for traces, 7 days for trace snapshots, 90 days for evaluation runs/results, and 365 days for audit events. A project can configure its own retention values through the project retention API/settings page. An unset or falsey setting falls back to the listed default.

Cleanup deletes old traces (with their project-scoped spans), expired/old trace snapshots, results belonging to old evaluation runs, and old audit rows. Linked records follow database foreign-key cascade behavior; prompt and dataset definitions are not covered by these four retention windows. Cleanup is bounded by category and project per scheduler pass, so a large backlog can take multiple ticks. Run records are used to identify aged results; consult the current model/migration schema before planning archival.

## Snapshot content

Normal traces never contain raw prompts, input/output text, tool arguments/results, or exception details. Trace snapshots are a separate content-bearing feature. They require project policy enablement and an encryption key (`TRACEPILOT_SNAPSHOT_KEY`) for AES-GCM storage. The API supports a redaction preview, size limits, access control, and explicit expiration. If the key is unavailable or policy is disabled, snapshot writes are unavailable; ordinary metadata traces and manually supplied synthetic cases continue to work. A snapshot is removed when its expiration is reached or the project snapshot retention period is exceeded.

Only store synthetic or explicitly authorised, already-redacted content. Do not use snapshots for credentials, payment details, or unredacted personal data. Snapshot access and policy changes are permission checked and audited. Replays use synthetic cases and recorded mock responses; they do not perform external writes.

## Operator actions

Review or change project retention from **Settings → Privacy and retention**, or use the project retention operations in [API reference](api.md). Do not assume that setting a shorter period immediately erases data; the scheduler performs cleanup on its periodic tick. Back up only when policy permits and protect backups as sensitive data. For backup handling see [backup-restore.md](backup-restore.md); for scheduler status and troubleshooting see [operations.md](operations.md).
