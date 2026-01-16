"""Database connection management."""

import os
from contextlib import asynccontextmanager, contextmanager
from typing import AsyncGenerator, Generator

from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import Session, sessionmaker

from .models import Base


class Database:
    """Database connection manager supporting both sync and async operations."""

    def __init__(
        self,
        url: str | None = None,
        async_url: str | None = None,
        echo: bool = False,
    ):
        self.url = url or os.getenv(
            "DATABASE_URL",
            "postgresql://market:market@localhost:5432/market"
        )
        self.async_url = async_url or os.getenv(
            "DATABASE_ASYNC_URL",
            self.url.replace("postgresql://", "postgresql+asyncpg://")
        )
        self.echo = echo

        # Sync engine
        self._engine = create_engine(
            self.url,
            echo=echo,
            pool_pre_ping=True,
            pool_size=10,
            max_overflow=20,
        )
        self._session_factory = sessionmaker(
            bind=self._engine,
            autocommit=False,
            autoflush=False,
        )

        # Async engine
        self._async_engine = create_async_engine(
            self.async_url,
            echo=echo,
            pool_pre_ping=True,
            pool_size=10,
            max_overflow=20,
        )
        self._async_session_factory = async_sessionmaker(
            bind=self._async_engine,
            class_=AsyncSession,
            autocommit=False,
            autoflush=False,
            expire_on_commit=False,
        )

    def create_tables(self) -> None:
        """Create all tables."""
        Base.metadata.create_all(self._engine)

    def drop_tables(self) -> None:
        """Drop all tables."""
        Base.metadata.drop_all(self._engine)

    @contextmanager
    def session(self) -> Generator[Session, None, None]:
        """Get a sync database session."""
        session = self._session_factory()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    @asynccontextmanager
    async def async_session(self) -> AsyncGenerator[AsyncSession, None]:
        """Get an async database session."""
        session = self._async_session_factory()
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()

    def get_session(self) -> Session:
        """Get a new sync session (caller must manage lifecycle)."""
        return self._session_factory()

    async def close(self) -> None:
        """Close database connections."""
        self._engine.dispose()
        await self._async_engine.dispose()


# Global database instance
_db: Database | None = None


def init_db(
    url: str | None = None,
    async_url: str | None = None,
    echo: bool = False,
) -> Database:
    """Initialize the global database instance."""
    global _db
    _db = Database(url=url, async_url=async_url, echo=echo)
    return _db


def get_db() -> Database:
    """Get the global database instance."""
    global _db
    if _db is None:
        _db = Database()
    return _db


async def get_async_session() -> AsyncGenerator[AsyncSession, None]:
    """Dependency for FastAPI to get async session."""
    db = get_db()
    async with db.async_session() as session:
        yield session
