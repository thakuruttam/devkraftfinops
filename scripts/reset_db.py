"""Create a fresh, empty database with the current schema.

Drops every table and recreates them — destroys all data. Intended for local
dev resets and first-boot provisioning of an empty multi-tenant instance.
Honors DATABASE_URL (defaults to sqlite:///./data/app.db).

Usage:
    python -m scripts.reset_db
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.db import engine, Base, init_db
from app import models  # noqa: F401  registers all models on Base


def main() -> None:
    Base.metadata.drop_all(bind=engine)
    init_db()
    print(f"Database reset to empty schema: {engine.url}")


if __name__ == "__main__":
    main()
