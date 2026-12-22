import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    ARRAY,
    JSON,
    Boolean,
    CheckConstraint,
    Computed,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Project(Base):
    __tablename__ = "projects"
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    organization_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    is_demo: Mapped[bool] = mapped_column(
        default=False, server_default=text("false"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class ApiKey(Base):
    __tablename__ = "api_keys"
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    key_digest: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    name: Mapped[str | None] = mapped_column(String(64))
    scopes: Mapped[list[str]] = mapped_column(
        ARRAY(String()), nullable=False, default=lambda: ["traces:write", "traces:read"]
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    rotated_from_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("api_keys.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class User(Base):
    __tablename__ = "users"
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(320), nullable=False, unique=True)
    display_name: Mapped[str] = mapped_column(String(128), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(512), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    disabled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Organization(Base):
    __tablename__ = "organizations"
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class Membership(Base):
    __tablename__ = "memberships"
    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class Invitation(Base):
    __tablename__ = "invitations"
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    token_digest: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    created_by: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    accepted_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AuthSession(Base):
    __tablename__ = "sessions"
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    token_digest: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    csrf_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    absolute_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    is_demo: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AuditEvent(Base):
    __tablename__ = "audit_events"
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE")
    )
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    actor_key_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("api_keys.id", ondelete="SET NULL")
    )
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    target_type: Mapped[str] = mapped_column(String(64), nullable=False)
    target_id: Mapped[str] = mapped_column(String(128), nullable=False)
    metadata_json: Mapped[dict] = mapped_column("metadata", JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class LoginAttempt(Base):
    __tablename__ = "login_attempts"
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    subject_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    ip_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    succeeded: Mapped[bool] = mapped_column(Boolean, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class Trace(Base):
    __tablename__ = "traces"
    __table_args__ = (
        UniqueConstraint("project_id", "trace_id"),
        CheckConstraint("trace_id ~ '^[0-9a-f]{32}$' AND trace_id !~ '^0+$'", name="ck_trace_id"),
        CheckConstraint("status IN ('ok','error')", name="ck_trace_status"),
        CheckConstraint("ended_at >= started_at", name="ck_trace_time"),
        Index(
            "ix_traces_project_started_trace",
            "project_id",
            text("started_at DESC"),
            text("trace_id DESC"),
        ),
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True
    )
    trace_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    environment: Mapped[str] = mapped_column(String(32), nullable=False)
    session_id: Mapped[str | None] = mapped_column(String(128))
    service: Mapped[str | None] = mapped_column(String(64))
    span_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ended_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(8), nullable=False)
    payload_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    replay_of_trace_id: Mapped[str | None] = mapped_column(String(32))
    incomplete: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    incomplete_reason: Mapped[str | None] = mapped_column(String(32))
    duration_ms: Mapped[float] = mapped_column(
        Computed("extract(epoch from (ended_at - started_at)) * 1000", persisted=True)
    )


class Span(Base):
    __tablename__ = "spans"
    __table_args__ = (
        ForeignKeyConstraint(
            ["project_id", "trace_id"], ["traces.project_id", "traces.trace_id"], ondelete="CASCADE"
        ),
        UniqueConstraint("project_id", "trace_id", "span_id"),
        CheckConstraint("span_id ~ '^[0-9a-f]{16}$' AND span_id !~ '^0+$'", name="ck_span_id"),
        CheckConstraint(
            "parent_span_id IS NULL OR (parent_span_id ~ '^[0-9a-f]{16}$' "
            "AND parent_span_id !~ '^0+$')",
            name="ck_span_parent_id",
        ),
        CheckConstraint("status IN ('ok','error')", name="ck_span_status"),
        CheckConstraint("kind IN ('internal','tool','retrieval','llm')", name="ck_span_kind"),
        CheckConstraint("ended_at >= started_at", name="ck_span_time"),
        CheckConstraint("input_tokens IS NULL OR input_tokens >= 0", name="ck_input_tokens"),
        CheckConstraint("output_tokens IS NULL OR output_tokens >= 0", name="ck_output_tokens"),
    )
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    trace_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    span_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    parent_span_id: Mapped[str | None] = mapped_column(String(16))
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ended_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(8), nullable=False)
    model: Mapped[str | None] = mapped_column(String(128))
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    error_type: Mapped[str | None] = mapped_column(String(64))
    provider: Mapped[str | None] = mapped_column(String(64))
    prompt_version: Mapped[str | None] = mapped_column(String(128))
    cached_input_tokens: Mapped[int | None] = mapped_column(Integer)


class OtlpStagedSpan(Base):
    __tablename__ = "otlp_staged_spans"
    __table_args__ = (
        UniqueConstraint("project_id", "trace_id", "span_id"),
        Index("ix_otlp_staged_project_trace_received", "project_id", "trace_id", "received_at"),
        Index("ix_otlp_staged_received", "received_at"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    trace_id: Mapped[str] = mapped_column(String(32), nullable=False)
    span_id: Mapped[str] = mapped_column(String(16), nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    span_limit_hit: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )


class AlertRule(Base):
    __tablename__ = "alert_rules"
    __table_args__ = (
        UniqueConstraint("project_id", "id", name="uq_alert_rule_project_id"),
        CheckConstraint(
            "metric IN ('error_rate','latency_p95','daily_spend',"
            "'evaluation_quality','repeated_tool_calls')",
            name="ck_alert_rule_metric",
        ),
        CheckConstraint("comparator IN ('gt','lt')", name="ck_alert_rule_comparator"),
        CheckConstraint("window_minutes BETWEEN 5 AND 1440", name="ck_alert_rule_window"),
        CheckConstraint("min_samples >= 1", name="ck_alert_rule_samples"),
        CheckConstraint("cooldown_minutes >= 0", name="ck_alert_rule_cooldown"),
        Index("ix_alert_rules_project_enabled", "project_id", "enabled"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    metric: Mapped[str] = mapped_column(String(32), nullable=False)
    comparator: Mapped[str] = mapped_column(String(2), nullable=False)
    threshold: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    window_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=60)
    min_samples: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    cooldown_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    environment: Mapped[str | None] = mapped_column(String(32))
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    muted_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    notify_webhook: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class AlertEvaluation(Base):
    __tablename__ = "alert_evaluations"
    __table_args__ = (
        ForeignKeyConstraint(
            ["project_id", "rule_id"],
            ["alert_rules.project_id", "alert_rules.id"],
            ondelete="CASCADE",
        ),
        CheckConstraint(
            "outcome IN ('ok','breach','insufficient_samples','muted','error')",
            name="ck_alert_eval_outcome",
        ),
        CheckConstraint("samples >= 0", name="ck_alert_eval_samples"),
        Index(
            "ix_alert_evaluations_project_rule_time",
            "project_id",
            "rule_id",
            text("evaluated_at DESC"),
        ),
        Index("ix_alert_evaluations_time", "evaluated_at"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    rule_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    evaluated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    window_end: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    value: Mapped[Decimal | None] = mapped_column(Numeric(20, 6))
    samples: Mapped[int] = mapped_column(Integer, nullable=False)
    breached: Mapped[bool] = mapped_column(Boolean, nullable=False)
    outcome: Mapped[str] = mapped_column(String(24), nullable=False)


class Incident(Base):
    __tablename__ = "incidents"
    __table_args__ = (
        ForeignKeyConstraint(
            ["project_id", "rule_id"],
            ["alert_rules.project_id", "alert_rules.id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("project_id", "id", name="uq_incident_project_id"),
        CheckConstraint("status IN ('open','acknowledged','resolved')", name="ck_incident_status"),
        CheckConstraint(
            "resolved_reason IS NULL OR resolved_reason IN ('recovered','manual')",
            name="ck_incident_resolved_reason",
        ),
        Index(
            "uq_incidents_active_rule",
            "project_id",
            "rule_id",
            unique=True,
            postgresql_where=text("status <> 'resolved'"),
        ),
        Index("ix_incidents_project_opened", "project_id", text("opened_at DESC")),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    rule_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    previous_incident_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="open")
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    acknowledged_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_reason: Mapped[str | None] = mapped_column(String(16))
    last_value: Mapped[Decimal | None] = mapped_column(Numeric(20, 6))
    peak_value: Mapped[Decimal | None] = mapped_column(Numeric(20, 6))
    breach_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    last_notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Notification(Base):
    __tablename__ = "notifications"
    __table_args__ = (
        ForeignKeyConstraint(
            ["project_id", "incident_id"],
            ["incidents.project_id", "incidents.id"],
            ondelete="CASCADE",
        ),
        CheckConstraint("kind IN ('app','webhook')", name="ck_notification_kind"),
        CheckConstraint("event IN ('opened','reopened','resolved')", name="ck_notification_event"),
        CheckConstraint(
            "delivery_state IN ('pending','delivered','failed')", name="ck_notification_delivery"
        ),
        Index("ix_notifications_project_created", "project_id", text("created_at DESC")),
        Index("ix_notifications_delivery", "delivery_state", "next_attempt_at"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    incident_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    event: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    delivery_state: Mapped[str] = mapped_column(String(16), nullable=False, default="delivered")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_status_code: Mapped[int | None] = mapped_column(Integer)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SchedulerState(Base):
    __tablename__ = "scheduler_state"
    name: Mapped[str] = mapped_column(String(128), primary_key=True)
    value: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class ModelPrice(Base):
    __tablename__ = "model_prices"
    __table_args__ = (
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="ck_model_price_currency"),
        CheckConstraint("input_per_million >= 0", name="ck_model_price_input_nonnegative"),
        CheckConstraint("cached_input_per_million >= 0", name="ck_model_price_cached_nonnegative"),
        CheckConstraint("output_per_million >= 0", name="ck_model_price_output_nonnegative"),
        CheckConstraint(
            "effective_to IS NULL OR effective_to > effective_from", name="ck_model_price_interval"
        ),
        Index(
            "ix_model_prices_org_model_effective",
            "organization_id",
            "provider",
            "model",
            "effective_from",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE")
    )
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    model: Mapped[str] = mapped_column(String(128), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    input_per_million: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    cached_input_per_million: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    output_per_million: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    effective_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    effective_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    is_fictional: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class Dataset(Base):
    __tablename__ = "datasets"
    __table_args__ = (
        UniqueConstraint("project_id", "name", name="uq_dataset_project_name"),
        UniqueConstraint("project_id", "id", name="uq_dataset_project_id"),
        CheckConstraint("name ~ '^[a-z0-9][a-z0-9_.-]{0,63}$'", name="ck_dataset_name"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    description: Mapped[str | None] = mapped_column(String(512))
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DatasetCase(Base):
    __tablename__ = "dataset_cases"
    __table_args__ = (
        ForeignKeyConstraint(
            ["project_id", "dataset_id"], ["datasets.project_id", "datasets.id"], ondelete="CASCADE"
        ),
        ForeignKeyConstraint(
            ["project_id", "source_trace_id"],
            ["traces.project_id", "traces.trace_id"],
            ondelete="SET NULL (source_trace_id)",
        ),
        UniqueConstraint("dataset_id", "external_id", name="uq_dataset_case_external"),
        CheckConstraint(
            "octet_length(jsonb_build_object('external_id', external_id, 'task', task, "
            "'input', input, 'reference_answer', reference_answer, 'expected_tools', "
            "expected_tools, 'documents', documents, 'tags', tags, 'source_trace_id', "
            "source_trace_id, 'expected_label', expected_label, 'metadata', metadata)::text) "
            "<= 65536",
            name="ck_dataset_case_size",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    dataset_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    external_id: Mapped[str] = mapped_column(String(128), nullable=False)
    task: Mapped[str] = mapped_column(String(64), nullable=False)
    input: Mapped[dict] = mapped_column(JSONB, nullable=False)
    reference_answer: Mapped[dict | str | None] = mapped_column(JSONB)
    expected_tools: Mapped[list | None] = mapped_column(JSONB)
    documents: Mapped[list | None] = mapped_column(JSONB)
    tags: Mapped[list[str]] = mapped_column(ARRAY(String()), nullable=False, default=list)
    source_trace_id: Mapped[str | None] = mapped_column(String(32))
    expected_label: Mapped[str] = mapped_column(String(16), nullable=False, default="pass")
    metadata_json: Mapped[dict] = mapped_column("metadata", JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class DatasetSnapshot(Base):
    __tablename__ = "dataset_snapshots"
    __table_args__ = (
        ForeignKeyConstraint(
            ["project_id", "dataset_id"], ["datasets.project_id", "datasets.id"], ondelete="CASCADE"
        ),
        UniqueConstraint("id", "project_id", name="uq_dataset_snapshot_id_project"),
        UniqueConstraint("dataset_id", "version", name="uq_dataset_snapshot_version"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    dataset_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    case_count: Mapped[int] = mapped_column(Integer, nullable=False)
    content_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    note: Mapped[str | None] = mapped_column(String(256))
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class SnapshotCase(Base):
    __tablename__ = "snapshot_cases"
    __table_args__ = (
        ForeignKeyConstraint(
            ["snapshot_id", "project_id"],
            ["dataset_snapshots.id", "dataset_snapshots.project_id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("snapshot_id", "position", name="uq_snapshot_case_position"),
        UniqueConstraint("snapshot_id", "external_id", name="uq_snapshot_case_external"),
    )
    snapshot_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    position: Mapped[int] = mapped_column(Integer, primary_key=True)
    external_id: Mapped[str] = mapped_column(String(128), nullable=False)
    content: Mapped[dict] = mapped_column(JSONB, nullable=False)


class EvaluationRun(Base):
    __tablename__ = "runs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["snapshot_id", "project_id"],
            ["dataset_snapshots.id", "dataset_snapshots.project_id"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("project_id", "id", name="uq_run_project_id"),
        CheckConstraint(
            "status IN ('queued','running','succeeded','failed','cancelled')", name="ck_run_status"
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    snapshot_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    config: Mapped[dict] = mapped_column(JSONB, nullable=False)
    config_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="queued")
    total_cases: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    succeeded: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cancelled: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    skipped: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancel_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class RunItem(Base):
    __tablename__ = "run_items"
    __table_args__ = (
        ForeignKeyConstraint(
            ["run_id", "project_id"], ["runs.id", "runs.project_id"], ondelete="CASCADE"
        ),
        UniqueConstraint("run_id", "external_id", name="uq_run_item_external"),
        UniqueConstraint("id", "project_id", name="uq_run_item_project_id"),
        CheckConstraint(
            "status IN ('queued','running','succeeded','failed','cancelled','skipped')",
            name="ck_run_item_status",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    run_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    external_id: Mapped[str] = mapped_column(String(128), nullable=False)
    content: Mapped[dict] = mapped_column(JSONB, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="queued")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    dispatched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_owner: Mapped[str | None] = mapped_column(String(128))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    output: Mapped[dict | None] = mapped_column(JSONB)
    latency_ms: Mapped[float | None] = mapped_column()
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    error_type: Mapped[str | None] = mapped_column(String(64))
    error_category: Mapped[str | None] = mapped_column(String(16))
    skip_reason: Mapped[str | None] = mapped_column(String(128))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class RunResult(Base):
    __tablename__ = "run_results"
    __table_args__ = (
        ForeignKeyConstraint(
            ["run_item_id", "project_id"],
            ["run_items.id", "run_items.project_id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("result_key", name="uq_run_result_key"),
        UniqueConstraint("id", "project_id", name="uq_run_result_project_id"),
        CheckConstraint("kind IN ('evaluator','judge')", name="ck_run_result_kind"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    run_item_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    version: Mapped[str] = mapped_column(String(32), nullable=False)
    result_key: Mapped[str] = mapped_column(String(64), nullable=False)
    score: Mapped[Decimal | None] = mapped_column(Numeric(8, 6))
    passed: Mapped[bool | None] = mapped_column(Boolean)
    skipped: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    skip_reason: Mapped[str | None] = mapped_column(String(128))
    explanation: Mapped[str | None] = mapped_column(String(1000))
    simulated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    judge_error: Mapped[str | None] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class HumanLabel(Base):
    __tablename__ = "human_labels"
    __table_args__ = (
        ForeignKeyConstraint(
            ["run_result_id", "project_id"],
            ["run_results.id", "run_results.project_id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("run_result_id", "reviewer_user_id", name="uq_human_label_reviewer"),
        CheckConstraint("score IS NULL OR score BETWEEN 1 AND 5", name="ck_human_label_score"),
        CheckConstraint("passed IS NULL OR score IS NULL", name="ck_human_label_one_value"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    run_result_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    reviewer_user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    score: Mapped[int | None] = mapped_column(Integer)
    passed: Mapped[bool | None] = mapped_column(Boolean)
    note: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class Prompt(Base):
    __tablename__ = "prompts"
    __table_args__ = (
        UniqueConstraint("project_id", "name", name="uq_prompt_project_name"),
        UniqueConstraint("project_id", "id", name="uq_prompt_project_id"),
        CheckConstraint("name ~ '^[a-z0-9][a-z0-9_.-]{0,63}$'", name="ck_prompt_name"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    description: Mapped[str | None] = mapped_column(String(512))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class PromptVersion(Base):
    __tablename__ = "prompt_versions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["project_id", "prompt_id"], ["prompts.project_id", "prompts.id"], ondelete="CASCADE"
        ),
        UniqueConstraint("prompt_id", "version", name="uq_prompt_version"),
        UniqueConstraint("project_id", "id", name="uq_prompt_version_project_id"),
        CheckConstraint("version >= 1", name="ck_prompt_version_positive"),
        CheckConstraint("octet_length(text) <= 32768", name="ck_prompt_text_size"),
        CheckConstraint(
            "change_note IS NULL OR char_length(change_note) <= 500",
            name="ck_prompt_change_note_size",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    prompt_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(String, nullable=False)
    variables: Mapped[list[str]] = mapped_column(ARRAY(String()), nullable=False, default=list)
    author_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    change_note: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class PromptLabel(Base):
    __tablename__ = "prompt_labels"
    __table_args__ = (
        ForeignKeyConstraint(
            ["project_id", "prompt_id"], ["prompts.project_id", "prompts.id"], ondelete="CASCADE"
        ),
        ForeignKeyConstraint(
            ["project_id", "version_id"],
            ["prompt_versions.project_id", "prompt_versions.id"],
            ondelete="CASCADE",
        ),
        CheckConstraint("label IN ('development','production')", name="ck_prompt_label"),
    )
    prompt_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    label: Mapped[str] = mapped_column(String(16), primary_key=True)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    version_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class PromptLabelHistory(Base):
    __tablename__ = "prompt_label_history"
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    prompt_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    label: Mapped[str] = mapped_column(String(16), nullable=False)
    from_version_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    to_version_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class Experiment(Base):
    __tablename__ = "experiments"
    __table_args__ = (UniqueConstraint("project_id", "id", name="uq_experiment_project_id"),)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str | None] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="queued")
    manifest: Mapped[dict] = mapped_column(JSONB, nullable=False)
    request: Mapped[dict] = mapped_column(JSONB, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="USD")
    budget_limit: Mapped[Decimal | None] = mapped_column(Numeric(18, 6))
    budget_reserved: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False, default=0)
    budget_spent: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False, default=0)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ExperimentArm(Base):
    __tablename__ = "experiment_arms"
    __table_args__ = (
        ForeignKeyConstraint(
            ["experiment_id", "project_id"],
            ["experiments.id", "experiments.project_id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["run_id", "project_id"], ["runs.id", "runs.project_id"], ondelete="CASCADE"
        ),
        UniqueConstraint("experiment_id", "arm", name="uq_experiment_arm"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    experiment_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    run_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    arm: Mapped[str] = mapped_column(String(256), nullable=False)
    prompt_ref: Mapped[str] = mapped_column(String(128), nullable=False)
    prompt_version_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    model: Mapped[str] = mapped_column(String(128), nullable=False)
    estimated_cost: Mapped[Decimal | None] = mapped_column(Numeric(18, 6))


class ExperimentBudgetReservation(Base):
    __tablename__ = "experiment_budget_reservations"
    __table_args__ = (
        ForeignKeyConstraint(["experiment_id"], ["experiments.id"], ondelete="CASCADE"),
        ForeignKeyConstraint(["run_item_id"], ["run_items.id"], ondelete="CASCADE"),
        UniqueConstraint("run_item_id", "attempt", "kind", name="uq_experiment_budget_attempt"),
        CheckConstraint("kind IN ('primary','judge')", name="ck_experiment_budget_kind"),
        CheckConstraint(
            "state IN ('reserved','settled','released')", name="ck_experiment_budget_state"
        ),
        CheckConstraint("amount >= 0", name="ck_experiment_budget_amount"),
        Index("ix_experiment_budget_stale", "state", "created_at"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    experiment_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    run_item_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    attempt: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False, default="reserved")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class ProjectSnapshotPolicy(Base):
    __tablename__ = "project_snapshot_policies"
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True
    )
    enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    max_bytes: Mapped[int] = mapped_column(
        Integer, nullable=False, default=16384, server_default="16384"
    )
    retention_days: Mapped[int] = mapped_column(
        Integer, nullable=False, default=7, server_default="7"
    )
    redact_fields: Mapped[list[str]] = mapped_column(
        ARRAY(String()), nullable=False, default=list, server_default="{}"
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class ProjectRetention(Base):
    __tablename__ = "project_retention"
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True
    )
    traces_days: Mapped[int] = mapped_column(
        Integer, nullable=False, default=30, server_default="30"
    )
    snapshots_days: Mapped[int] = mapped_column(
        Integer, nullable=False, default=7, server_default="7"
    )
    run_results_days: Mapped[int] = mapped_column(
        Integer, nullable=False, default=90, server_default="90"
    )
    audit_days: Mapped[int] = mapped_column(
        Integer, nullable=False, default=365, server_default="365"
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class TraceSnapshot(Base):
    __tablename__ = "trace_snapshots"
    __table_args__ = (
        ForeignKeyConstraint(
            ["project_id", "trace_id"],
            ["traces.project_id", "traces.trace_id"],
            ondelete="SET NULL (trace_id)",
        ),
        Index("ix_trace_snapshots_expiry", "expires_at"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    trace_id: Mapped[str | None] = mapped_column(String(32))
    ciphertext: Mapped[bytes] = mapped_column(nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class Replay(Base):
    __tablename__ = "replays"
    __table_args__ = (
        ForeignKeyConstraint(
            ["project_id", "original_trace_id"],
            ["traces.project_id", "traces.trace_id"],
            ondelete="SET NULL",
        ),
        ForeignKeyConstraint(
            ["project_id", "replay_trace_id"],
            ["traces.project_id", "traces.trace_id"],
            ondelete="SET NULL",
        ),
        Index("ix_replays_project_created", "project_id", text("created_at DESC")),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    original_trace_id: Mapped[str | None] = mapped_column(String(32))
    replay_trace_id: Mapped[str | None] = mapped_column(String(32))
    source_type: Mapped[str] = mapped_column(String(16), nullable=False)
    source_id: Mapped[str | None] = mapped_column(String(64))
    candidate: Mapped[dict] = mapped_column(JSONB, nullable=False)
    baseline: Mapped[dict | None] = mapped_column(JSONB)
    outcome: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    blocked_tool_calls: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="succeeded")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
