from datetime import datetime
from sqlalchemy import Column, Integer, String, Float, DateTime, ForeignKey, Text, Index, Boolean
from sqlalchemy.orm import relationship, backref
from .db import Base


class Tenant(Base):
    """A customer organization. The hard isolation boundary — every tenant-owned
    row carries a tenant_id and queries are always scoped to the caller's tenant."""
    __tablename__ = "tenants"
    id = Column(Integer, primary_key=True)
    name = Column(String(160), nullable=False)
    slug = Column(String(64), nullable=False, unique=True, index=True)
    plan = Column(String(32), default="free")        # free|pro|enterprise
    status = Column(String(16), default="active")    # active|suspended
    anthropic_api_key = Column(Text, nullable=True)  # per-tenant Claude key (overrides env var)
    created_at = Column(DateTime, default=datetime.utcnow)


class Invoice(Base):
    __tablename__ = "invoices"
    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, ForeignKey("tenants.id", ondelete="CASCADE"), index=True, nullable=True)
    filename = Column(String(512), nullable=False)
    source_format = Column(String(32), default="csv")  # csv|pdf|sample|paste
    cloud = Column(String(16), default="aws")  # aws|azure|gcp
    workspace = Column(String(64), index=True)   # legacy display alias of tenant.slug
    account_id = Column(String(64))
    currency = Column(String(8), default="USD")
    period_start = Column(DateTime)
    period_end = Column(DateTime)
    total_cost = Column(Float, default=0.0)
    line_count = Column(Integer, default=0)
    uploaded_at = Column(DateTime, default=datetime.utcnow)
    notes = Column(Text)

    line_items = relationship("LineItem", back_populates="invoice", cascade="all, delete-orphan")
    findings = relationship("Finding", back_populates="invoice", cascade="all, delete-orphan")
    recommendations = relationship("Recommendation", back_populates="invoice", cascade="all, delete-orphan")


class LineItem(Base):
    __tablename__ = "line_items"
    id = Column(Integer, primary_key=True)
    invoice_id = Column(Integer, ForeignKey("invoices.id", ondelete="CASCADE"), nullable=False)
    service = Column(String(128), index=True)
    usage_type = Column(String(256))
    operation = Column(String(128))
    resource_id = Column(String(256))
    instance_type = Column(String(64))
    region = Column(String(32))
    line_item_type = Column(String(48))  # OnDemand, DiscountedUsage, SavingsPlanCoveredUsage, etc.
    usage_amount = Column(Float, default=0.0)
    usage_unit = Column(String(48))
    cost = Column(Float, default=0.0)
    usage_date = Column(DateTime)

    invoice = relationship("Invoice", back_populates="line_items")


Index("ix_line_items_invoice_service", LineItem.invoice_id, LineItem.service)


class Finding(Base):
    __tablename__ = "findings"
    id = Column(Integer, primary_key=True)
    invoice_id = Column(Integer, ForeignKey("invoices.id", ondelete="CASCADE"), nullable=False)
    severity = Column(String(16))  # high|medium|low
    category = Column(String(64))  # spike|concentration|waste|coverage|tagging|architecture
    title = Column(String(256))
    description = Column(Text)
    evidence = Column(Text)  # short factual evidence string
    est_monthly_savings = Column(Float, default=0.0)

    invoice = relationship("Invoice", back_populates="findings")


class Recommendation(Base):
    __tablename__ = "recommendations"
    id = Column(Integer, primary_key=True)
    invoice_id = Column(Integer, ForeignKey("invoices.id", ondelete="CASCADE"), nullable=False)
    service = Column(String(128))
    kind = Column(String(32))  # rightsize|alternative|commitment|architecture
    title = Column(String(256))
    description = Column(Text)
    current_monthly = Column(Float, default=0.0)
    projected_monthly = Column(Float, default=0.0)
    est_monthly_savings = Column(Float, default=0.0)
    confidence = Column(String(16))  # high|medium|low
    effort = Column(String(16))  # low|medium|high
    # OptScale-style status tracking
    status = Column(String(16), default="new")  # new|in_progress|applied|dismissed
    status_updated_at = Column(DateTime)
    assignee = Column(String(128))

    invoice = relationship("Invoice", back_populates="recommendations")


# ============================================================================
# AI deep-dive insights (Claude-driven analysis on top of rule-based engine)
# ============================================================================

class AIInsight(Base):
    """Cached LLM analysis for an invoice. One row per invoice; regenerated on
    user request. The `payload` column is the JSON returned by the model — we
    store it raw so the UI can re-render at any time without re-paying."""
    __tablename__ = "ai_insights"
    id = Column(Integer, primary_key=True)
    invoice_id = Column(Integer, ForeignKey("invoices.id", ondelete="CASCADE"),
                        nullable=False, unique=True, index=True)
    model = Column(String(96))
    payload = Column(Text)        # JSON
    input_tokens = Column(Integer, default=0)
    output_tokens = Column(Integer, default=0)
    cost_usd = Column(Float, default=0.0)
    latency_ms = Column(Integer, default=0)
    history_invoice_ids = Column(Text)  # JSON list of invoice ids included for trend context
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


# ============================================================================
# Utilization metrics (CloudWatch / Azure Monitor / GCP Monitoring)
# ============================================================================

class MetricSeries(Base):
    """Per-resource utilization summary over a window. Multiple metrics per
    resource (CPU, memory, network); one row per (resource, metric)."""
    __tablename__ = "metric_series"
    id = Column(Integer, primary_key=True)
    invoice_id = Column(Integer, ForeignKey("invoices.id", ondelete="CASCADE"),
                        nullable=False, index=True)
    resource_id = Column(String(256), index=True)
    resource_type = Column(String(64))      # ec2|rds|ebs|alb|...
    namespace = Column(String(64))          # AWS/EC2|AWS/RDS|AzureMonitor|...
    metric = Column(String(64))             # CPUUtilization|MemoryUsed|NetworkIn|...
    period_start = Column(DateTime)
    period_end = Column(DateTime)
    sample_count = Column(Integer, default=0)
    avg = Column(Float)
    p50 = Column(Float)
    p95 = Column(Float)
    p99 = Column(Float)
    min_v = Column(Float)
    max_v = Column(Float)
    unit = Column(String(32))
    source = Column(String(32))             # cloudwatch|compute-optimizer|sample|generic
    instance_type = Column(String(64))
    created_at = Column(DateTime, default=datetime.utcnow)


Index("ix_metric_invoice_resource", MetricSeries.invoice_id, MetricSeries.resource_id)


# ============================================================================
# OptScale-style FinOps modules
# Pools (hierarchical budgets) · Anomalies · Constraints (policies) · Schedules
# ============================================================================

class Pool(Base):
    """Hierarchical budget pool. Org → Eng → Platform/Data/ML → Team.
    Each pool has a monthly budget and tag-matching rules that attribute
    line items to it. Drives showback/chargeback + budget enforcement."""
    __tablename__ = "pools"
    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, ForeignKey("tenants.id", ondelete="CASCADE"), index=True, nullable=True)
    name = Column(String(128), nullable=False)
    parent_id = Column(Integer, ForeignKey("pools.id", ondelete="CASCADE"), nullable=True)
    type = Column(String(32), default="team")
        # organization|business_unit|team|project|env|product_line|customer
    monthly_budget_usd = Column(Float, default=0.0)
    current_spend_usd = Column(Float, default=0.0)   # snapshot, MTD
    forecast_usd = Column(Float, default=0.0)        # projected EOM
    owner = Column(String(128))
    tag_rules = Column(Text)                         # JSON: list of {key, value}
    color = Column(String(8))                        # accent color for UI
    description = Column(Text)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    children = relationship(
        "Pool",
        backref=backref("parent", remote_side=[id]),
        cascade="all, delete-orphan",
    )


Index("ix_pools_parent", Pool.parent_id)


class Constraint(Base):
    """Policy definition. TTL, idle thresholds, required tags, max size,
    daily budget caps, S3 lifecycle requirements, etc."""
    __tablename__ = "constraints"
    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, ForeignKey("tenants.id", ondelete="CASCADE"), index=True, nullable=True)
    name = Column(String(128), nullable=False)
    type = Column(String(48))
        # ttl|idle|max_size|required_tag|budget_cap|s3_lifecycle|forbidden_region|untagged
    description = Column(Text)
    scope = Column(Text)         # JSON: cloud, account, region, tag matchers
    params = Column(Text)        # JSON: ttl_days, idle_threshold_pct, etc.
    enforcement = Column(String(16), default="advisory")  # advisory|hard
    enabled = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    violations = relationship("ConstraintViolation", back_populates="constraint",
                              cascade="all, delete-orphan")


class ConstraintViolation(Base):
    """One open / closed violation against a Constraint."""
    __tablename__ = "constraint_violations"
    id = Column(Integer, primary_key=True)
    constraint_id = Column(Integer, ForeignKey("constraints.id", ondelete="CASCADE"),
                           nullable=False, index=True)
    resource_id = Column(String(256))
    resource_name = Column(String(256))
    resource_type = Column(String(64))
    cloud = Column(String(16))
    service = Column(String(128))
    region = Column(String(32))
    owner = Column(String(128))
    detected_at = Column(DateTime, default=datetime.utcnow)
    age_days = Column(Integer, default=0)
    est_cost_usd = Column(Float, default=0.0)        # waste $/mo from this resource
    status = Column(String(16), default="open")      # open|in_progress|fixed|allowed
    notes = Column(Text)

    constraint = relationship("Constraint", back_populates="violations")


Index("ix_violations_status", ConstraintViolation.status)


class Schedule(Base):
    """Power schedule — start/stop non-prod resources on a window.
    Maps to OptScale 'power schedules' / 'instance lifecycle' policies."""
    __tablename__ = "schedules"
    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, ForeignKey("tenants.id", ondelete="CASCADE"), index=True, nullable=True)
    connection_id = Column(Integer, ForeignKey("cloud_connections.id", ondelete="SET NULL"), nullable=True)
    cloud = Column(String(16))
    hour_on = Column(Integer, default=9)
    hour_off = Column(Integer, default=18)
    days_active = Column(String(32), default="weekdays")
    resource_ids = Column(Text)
    name = Column(String(128), nullable=False)
    description = Column(Text)
    pattern = Column(String(128))           # human-readable: "weekdays 09–18 IST"
    cron_off = Column(String(64))           # optional cron when resource stops
    cron_on = Column(String(64))            # optional cron when resource starts
    timezone = Column(String(48), default="UTC")
    target_scope = Column(Text)             # JSON: tag matcher / resource list
    target_count = Column(Integer, default=0)
    avg_hourly_rate_usd = Column(Float, default=0.0)
    est_monthly_savings_usd = Column(Float, default=0.0)
    status = Column(String(16), default="active")  # active|paused|draft
    last_fired_at = Column(DateTime)
    next_fire_at = Column(DateTime)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


Index("ix_schedules_status", Schedule.status)


# ============================================================================
# Users / auth
# ============================================================================

class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, ForeignKey("tenants.id", ondelete="CASCADE"), index=True, nullable=True)
    email = Column(String(160), nullable=False, unique=True, index=True)
    password_hash = Column(String(256), nullable=False)
    name = Column(String(96), nullable=False)
    role = Column(String(16), default="member")  # owner|admin|member|viewer (RBAC permission tier)
    workspace = Column(String(64))             # legacy display alias of tenant.slug
    workspace_label = Column(String(96))       # human-readable workspace ("acme-prod · 3 clouds")
    initials = Column(String(4))               # "AS"
    title_hint = Column(String(64))            # optional display-only job title
    is_demo = Column(Integer, default=0)       # deprecated; retained for column compat
    last_login_at = Column(DateTime)
    created_at = Column(DateTime, default=datetime.utcnow)


class PasswordReset(Base):
    """Single-use, time-limited password reset token. In dev the reset link is
    surfaced/logged rather than emailed (no email provider configured)."""
    __tablename__ = "password_resets"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    token_hash = Column(String(128), nullable=False, index=True)  # sha256 of the raw token
    expires_at = Column(DateTime, nullable=False)
    used_at = Column(DateTime)
    created_at = Column(DateTime, default=datetime.utcnow)


# ============================================================================
# Cloud connections — automated bill ingestion
# ============================================================================

class CloudConnection(Base):
    """A live ingestion connection to a customer's cloud account.
    Polls bills + cost data on a schedule using cross-account credentials."""
    __tablename__ = "cloud_connections"
    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, ForeignKey("tenants.id", ondelete="CASCADE"), index=True, nullable=True)
    workspace = Column(String(64), nullable=False, index=True)   # legacy display alias of tenant.slug
    cloud = Column(String(16), nullable=False)     # aws | azure | gcp
    display_name = Column(String(160))             # "Production · 129442807747"
    account_id = Column(String(96))                # account / subscription / project ID

    # Sync mechanism
    sync_method = Column(String(32))               # iam_role | cost_explorer | service_principal | service_account | bq_export | cur_s3
    sync_method_label = Column(String(96))         # human-readable label
    sync_frequency = Column(String(32), default="daily")  # daily | hourly | every_6h

    # AWS-specific
    role_arn = Column(String(256))
    external_id = Column(String(64))
    s3_cur_bucket = Column(String(160))
    s3_cur_prefix = Column(String(160))

    # Azure-specific (azure_tenant_id = the customer's Azure AD tenant, distinct
    # from the isolation tenant_id FK above)
    azure_tenant_id = Column(String(64))
    subscription_id = Column(String(64))
    service_principal_app_id = Column(String(64))

    # AWS Access Key auth (alternative to IAM role)
    aws_access_key_id = Column(String(128))
    aws_secret_access_key = Column(String(256))  # store encrypted at rest in production

    # Azure Service Principal secret
    azure_client_secret = Column(String(256))

    # GCP Service Account JSON key (store encrypted at rest in production)
    gcp_service_account_json = Column(Text)

    # GCP-specific
    project_id = Column(String(96))
    service_account_email = Column(String(160))
    bq_billing_dataset = Column(String(96))

    # State
    status = Column(String(16), default="active")  # active | stale | failed | disconnected
    last_synced_at = Column(DateTime)
    next_sync_at = Column(DateTime)
    last_error = Column(Text)

    # Aggregates (cached for UI)
    bills_ingested_30d = Column(Integer, default=0)
    failed_syncs_30d = Column(Integer, default=0)
    monthly_spend_usd = Column(Float, default=0.0)
    permissions = Column(Text)                     # JSON list of granted IAM permissions
    monthly_budget_usd = Column(Float, default=0.0)
    extra_config = Column(Text, nullable=True)  # JSON: provider-specific fields (OpenStack, VMware, etc.)

    created_at = Column(DateTime, default=datetime.utcnow)
    created_by_email = Column(String(160))


Index("ix_connections_workspace_cloud", CloudConnection.workspace, CloudConnection.cloud)
