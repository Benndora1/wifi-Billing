from collections.abc import Generator
from functools import lru_cache

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings


def create_db_engine(
    database_url: str,
    *,
    pool_size: int = 5,
    max_overflow: int = 10,
    echo: bool = False,
) -> Engine:
    return create_engine(
        database_url,
        pool_pre_ping=True,
        pool_size=pool_size,
        max_overflow=max_overflow,
        echo=echo,
    )


@lru_cache
def get_engine() -> Engine:
    settings = get_settings()
    return create_db_engine(settings.database_url, echo=settings.app_debug)


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(
        bind=engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )


def get_session_factory() -> sessionmaker[Session]:
    """Return a sessionmaker bound to the cached application engine."""
    return create_session_factory(get_engine())


def get_unscoped_db_session() -> Generator[Session, None, None]:
    """Yield an un-scoped DB session for global/pre-auth lookups only.

    Tenant-owned tables are protected by fail-closed PostgreSQL RLS and will
    return 0 rows (and reject writes) under an un-scoped session. All tenant
    operations must use `tenant_scoped_transaction` with a `VerifiedTenantContext`.
    """
    session_factory = get_session_factory()
    session = session_factory()
    try:
        yield session
    finally:
        session.close()
