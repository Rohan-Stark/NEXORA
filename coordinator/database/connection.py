from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from nexora_coordinator.core.config import Settings


def normalize_asyncpg_url(url: str) -> str:
    """Adapt managed Postgres query params (e.g. Neon `sslmode`/`channel_binding`) for asyncpg."""
    parts = urlsplit(url)
    if not parts.query:
        return url
    params: list[tuple[str, str]] = []
    for key, value in parse_qsl(parts.query, keep_blank_values=True):
        lower = key.lower()
        if lower == "channel_binding":
            continue
        if lower == "sslmode":
            if value.lower() in ("require", "verify-ca", "verify-full", "prefer", "disable"):
                params.append(("ssl", value))
            continue
        params.append((key, value))
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(params), parts.fragment))


def create_engine(settings: Settings) -> AsyncEngine:
    return create_async_engine(
        normalize_asyncpg_url(settings.database_url),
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
