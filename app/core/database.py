from collections.abc import Generator

from sqlalchemy import create_engine, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import settings


class Base(DeclarativeBase):
    """Base class cho tất cả SQLAlchemy ORM models."""


def create_db_engine(database_url: str | None = None):
    url = database_url or settings.database_url
    connect_args = {"check_same_thread": False} if url.startswith("sqlite") else {}
    return create_engine(url, future=True, pool_pre_ping=True, connect_args=connect_args)


engine = create_db_engine()
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


def get_db() -> Generator[Session, None, None]:
    """Dependency cung cấp DB session cho FastAPI."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def ensure_schema_updates() -> None:
    """Bổ sung cột/bảng mới an toàn cho DB đang chạy (PostgreSQL & SQLite)."""
    import app.models  # noqa: F401

    if engine.dialect.name == "postgresql":
        with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            enum_name = conn.execute(
                text(
                    "SELECT udt_name FROM information_schema.columns "
                    "WHERE table_name = 'employees' AND column_name = 'role'"
                )
            ).scalar()
            if enum_name:
                conn.execute(text(f"ALTER TYPE {enum_name} ADD VALUE IF NOT EXISTS 'director'"))

    Base.metadata.create_all(bind=engine)
    ddl_statements = [
        "ALTER TABLE employees ADD COLUMN IF NOT EXISTS role_title VARCHAR(120)",
        "ALTER TABLE employees ADD COLUMN IF NOT EXISTS roles_json JSON",
        "ALTER TABLE employees ADD COLUMN IF NOT EXISTS discipline_exempt BOOLEAN NOT NULL DEFAULT FALSE",
        "ALTER TABLE employees ADD COLUMN IF NOT EXISTS exempt_reason TEXT",
        "ALTER TABLE employees ADD COLUMN IF NOT EXISTS exempt_attendance BOOLEAN NOT NULL DEFAULT FALSE",
        "ALTER TABLE employees ADD COLUMN IF NOT EXISTS is_system_account BOOLEAN NOT NULL DEFAULT FALSE",
        "ALTER TABLE leave_requests ADD COLUMN IF NOT EXISTS handover_to VARCHAR(150)",
        "ALTER TABLE leave_requests ADD COLUMN IF NOT EXISTS clarification_note TEXT",
        "ALTER TABLE leave_requests ADD COLUMN IF NOT EXISTS sla_paused BOOLEAN NOT NULL DEFAULT FALSE",
    ]
    if engine.dialect.name == "postgresql":
        with engine.begin() as conn:
            for sql in ddl_statements:
                conn.execute(text(sql))
