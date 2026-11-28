from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from nexora_coordinator.core.config import Settings


def create_engine(settings: Settings) -> AsyncEngine:
    return create_async_engine(
        settings.database_url,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_timeout=settings.db_pool_timeout_seconds,
        pool_pre_ping=True,
        hide_parameters=True,
        connect_args={
            "timeout": settings.dependency_check_timeout_seconds,
            "server_settings": {"statement_timeout": "30000", "lock_timeout": "5000"},
        },
    )
