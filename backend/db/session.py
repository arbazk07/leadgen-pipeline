"""
Database engine factory and session management.
Supports PostgreSQL (production) and SQLite (dev/test) via DATABASE_URL env var.
"""

import os
from contextlib import asynccontextmanager, contextmanager
from typing import AsyncGenerator, Generator

from sqlalchemy import create_engine, event
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine, async_sessionmaker
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool, QueuePool

from backend.db.models import Base

# ─────────────────────────────────────────────
# URL RESOLUTION
# ─────────────────────────────────────────────

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./leadgen.db")

# Convert standard URL to async variant
if DATABASE_URL.startswith("postgresql://"):
    ASYNC_DATABASE_URL = DATABASE_URL.replace("postgresql://", "postgresql+asyncpg://", 1)
    SYNC_DATABASE_URL  = DATABASE_URL
elif DATABASE_URL.startswith("sqlite:///"):
    ASYNC_DATABASE_URL = DATABASE_URL.replace("sqlite:///", "sqlite+aiosqlite:///", 1)
    SYNC_DATABASE_URL  = DATABASE_URL
else:
    ASYNC_DATABASE_URL = DATABASE_URL
    SYNC_DATABASE_URL  = DATABASE_URL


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


# FastAPI dependency
async def db_session() -> AsyncGenerator[AsyncSession, None]:
    async with get_async_session() as session:
        yield session


# ─────────────────────────────────────────────
# SYNC ENGINE  (used by Alembic migrations + scripts)
# ─────────────────────────────────────────────

_sync_engine = create_engine(
    SYNC_DATABASE_URL,
    echo=os.getenv("SQL_ECHO", "false").lower() == "true",
    connect_args={"check_same_thread": False} if "sqlite" in SYNC_DATABASE_URL else {},
)

SyncSessionLocal = sessionmaker(bind=_sync_engine, autocommit=False, autoflush=False)


@contextmanager
def get_sync_session() -> Generator[Session, None, None]:
    session = SyncSessionLocal()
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
    Base.metadata.create_all(bind=_sync_engine)
