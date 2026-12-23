"""
Database engine factory and session management.
Supports PostgreSQL (production) and SQLite (dev/test) via DATABASE_URL env var.
"""

from __future__ import annotations

from contextlib import asynccontextmanager, contextmanager
import os
from typing import AsyncGenerator, Generator, Optional

from sqlalchemy import Engine, create_engine
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool, QueuePool

from backend.db.models import Base

# ─────────────────────────────────────────────
# URL RESOLUTION
# ─────────────────────────────────────────────

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./leadgen.db")

if DATABASE_URL.startswith("postgresql://"):
    ASYNC_DATABASE_URL = DATABASE_URL.replace("postgresql://", "postgresql+asyncpg://", 1)
    SYNC_DATABASE_URL = DATABASE_URL
elif DATABASE_URL.startswith("sqlite:///"):
    ASYNC_DATABASE_URL = DATABASE_URL.replace("sqlite:///", "sqlite+aiosqlite:///", 1)
    SYNC_DATABASE_URL = DATABASE_URL
else:
    ASYNC_DATABASE_URL = DATABASE_URL
    SYNC_DATABASE_URL = DATABASE_URL


# ─────────────────────────────────────────────
# ASYNC ENGINE  (used by FastAPI + agents)
# ─────────────────────────────────────────────

_async_engine = create_async_engine(
    ASYNC_DATABASE_URL,
    echo=os.getenv("SQL_ECHO", "false").lower() == "true",
    pool_pre_ping=True,
    poolclass=NullPool if "sqlite" in ASYNC_DATABASE_URL else QueuePool,
    **({"pool_size": 10, "max_overflow": 20} if "postgresql" in ASYNC_DATABASE_URL else {}),
)

AsyncSessionLocal = async_sessionmaker(
    _async_engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autocommit=False,
    autoflush=False,
)


@asynccontextmanager
async def get_async_session() -> AsyncGenerator[AsyncSession, None]:
    async with AsyncSessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


async def db_session() -> AsyncGenerator[AsyncSession, None]:
    async with get_async_session() as session:
        yield session


# ─────────────────────────────────────────────
# SYNC ENGINE  (lazy — used by Alembic + SMTP worker)
# ─────────────────────────────────────────────

_sync_engine: Optional[Engine] = None
_SyncSessionLocal: Optional[sessionmaker] = None


def get_sync_engine() -> Engine:
    global _sync_engine
    if _sync_engine is None:
        _sync_engine = create_engine(
            SYNC_DATABASE_URL,
            echo=os.getenv("SQL_ECHO", "false").lower() == "true",
            connect_args={"check_same_thread": False} if "sqlite" in SYNC_DATABASE_URL else {},
        )
    return _sync_engine


def get_sync_session_factory() -> sessionmaker:
    global _SyncSessionLocal
    if _SyncSessionLocal is None:
        _SyncSessionLocal = sessionmaker(bind=get_sync_engine(), autocommit=False, autoflush=False)
    return _SyncSessionLocal


@contextmanager
def get_sync_session() -> Generator[Session, None, None]:
    session = get_sync_session_factory()()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


# ─────────────────────────────────────────────
# INIT  (creates tables if not using Alembic)
# ─────────────────────────────────────────────

async def init_db() -> None:
    """Create all tables. In production, use Alembic migrations instead."""
    async with _async_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


def init_db_sync() -> None:
    Base.metadata.create_all(bind=get_sync_engine())
