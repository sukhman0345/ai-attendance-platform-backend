"""Async engine per database URL (one connection pool per process)."""

from functools import lru_cache

from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool


@lru_cache
def get_engine(url: str, pool_size: int = 10) -> AsyncEngine:
    if pool_size <= 0:  # a fresh connection per use: safe across event loops (tests, scripts)
        return create_async_engine(url, poolclass=NullPool)
    return create_async_engine(url, pool_size=pool_size, max_overflow=pool_size, pool_pre_ping=True)


def session_factory(url: str, pool_size: int = 10) -> async_sessionmaker:
    return async_sessionmaker(get_engine(url, pool_size), expire_on_commit=False)
