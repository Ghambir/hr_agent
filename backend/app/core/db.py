from __future__ import annotations

import logging
from collections.abc import Iterator

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.models import Base

logger = logging.getLogger("hireagent.db")

_settings = get_settings()

# check_same_thread is a SQLite-only concern; harmless to compute conditionally.
_connect_args = (
    {"check_same_thread": False} if _settings.database_url.startswith("sqlite") else {}
)

engine = create_engine(
    _settings.database_url,
    connect_args=_connect_args,
    pool_pre_ping=True,
    future=True,
)

SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)


# Columns added after v1 that aren't in existing SQLite dev databases. Only
# consulted for SQLite. In production Alembic owns schema evolution.
_LIGHTWEIGHT_ADDITIONS: tuple[tuple[str, str, str], ...] = (
    ("interview_sessions", "candidate_token", "VARCHAR(64)"),
)


def _apply_lightweight_migrations() -> None:
    """Add newly-introduced columns to an existing SQLite dev DB.

    `create_all` doesn't touch existing tables, so a schema change would 500
    every request until the file is deleted. This adds the missing columns in
    place — SQLite only, and only for the small set we care about.
    """
    if not _settings.database_url.startswith("sqlite"):
        return
    inspector = inspect(engine)
    with engine.begin() as conn:
        for table, column, ddl in _LIGHTWEIGHT_ADDITIONS:
            if not inspector.has_table(table):
                continue
            existing = {c["name"] for c in inspector.get_columns(table)}
            if column in existing:
                continue
            logger.info("adding missing column %s.%s to sqlite db", table, column)
            conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}"))


def init_db() -> None:
    """Create tables. In production Alembic migrations replace this."""
    Base.metadata.create_all(bind=engine)
    _apply_lightweight_migrations()


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
