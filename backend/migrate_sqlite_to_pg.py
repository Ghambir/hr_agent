"""Migrate data from SQLite (hireagent.db) to PostgreSQL."""

import os
import sys

# Ensure backend folder is in python path
sys.path.insert(0, os.path.abspath(os.path.dirname(__file__)))

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models import (
    AuditLog,
    Base,
    Candidate,
    InterviewNote,
    InterviewReport,
    InterviewSession,
    Job,
    OutreachDraft,
    Screening,
    Task,
    Tenant,
    User,
)

SQLITE_URL = "sqlite:///./hireagent.db"
POSTGRES_URL = "postgresql+psycopg2://hireagent:secret@localhost:5432/hireagent"

print("Connecting to databases...")
sqlite_engine = create_engine(SQLITE_URL)
pg_engine = create_engine(POSTGRES_URL)

print("Creating tables in PostgreSQL...")
Base.metadata.create_all(bind=pg_engine)

SQLiteSession = sessionmaker(bind=sqlite_engine)
PGSession = sessionmaker(bind=pg_engine)

sqlite_db = SQLiteSession()
pg_db = PGSession()

models_in_order = [
    Tenant,
    User,
    Job,
    Candidate,
    Screening,
    OutreachDraft,
    InterviewSession,
    InterviewReport,
    InterviewNote,
    Task,
    AuditLog,
]

try:
    for model in models_in_order:
        table_name = model.__tablename__
        records = sqlite_db.query(model).all()
        print(f"Migrating {len(records)} records for {table_name}...")
        for item in records:
            sqlite_db.expunge(item)
            pg_db.merge(item)
    pg_db.commit()
    print("Migration completed successfully!")

except Exception as e:
    pg_db.rollback()
    print("Migration failed:", e)
    raise
finally:
    sqlite_db.close()
    pg_db.close()
