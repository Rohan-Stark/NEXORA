from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

SessionFactory = async_sessionmaker[AsyncSession]


def create_session_factory(engine: AsyncEngine) -> SessionFactory:
    # expire_on_commit is off so entities stay readable after the unit of work ends.
    return async_sessionmaker(engine, expire_on_commit=False)
