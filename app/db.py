import os
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, declarative_base

DATABASE_URL = os.environ.get("DATABASE_URL", "sqlite:///./data/app.db")

connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(DATABASE_URL, connect_args=connect_args, future=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
Base = declarative_base()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db():
    os.makedirs("data", exist_ok=True)
    from . import models  # noqa: F401  (register models)
    Base.metadata.create_all(bind=engine)
    _migrate_sqlite()


def _migrate_sqlite():
    """Tiny additive migration for SQLite. Adds new columns to existing tables."""
    if not DATABASE_URL.startswith("sqlite"):
        return
    from sqlalchemy import text
    additions = [
        ("invoices", "cloud", "TEXT DEFAULT 'aws'"),
        ("invoices", "workspace", "TEXT"),
        # OptScale-style recommendation lifecycle
        ("recommendations", "status", "TEXT DEFAULT 'new'"),
        ("recommendations", "status_updated_at", "DATETIME"),
        ("recommendations", "assignee", "TEXT"),
        ("cloud_connections", "aws_access_key_id", "TEXT"),
        ("cloud_connections", "aws_secret_access_key", "TEXT"),
        ("cloud_connections", "azure_client_secret", "TEXT"),
        ("cloud_connections", "gcp_service_account_json", "TEXT"),
        ("cloud_connections", "monthly_budget_usd", "REAL DEFAULT 0"),
        ("schedules", "connection_id", "INTEGER"),
        ("schedules", "cloud", "TEXT"),
        ("schedules", "hour_on", "INTEGER DEFAULT 9"),
        ("schedules", "hour_off", "INTEGER DEFAULT 18"),
        ("schedules", "days_active", "TEXT DEFAULT 'weekdays'"),
        ("schedules", "resource_ids", "TEXT"),
    ]
    with engine.begin() as conn:
        for table, col, ddl in additions:
            existing = {row[1] for row in conn.exec_driver_sql(f"PRAGMA table_info({table})")}
            if col not in existing:
                conn.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")
