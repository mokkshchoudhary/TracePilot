from collections.abc import Generator
from functools import lru_cache

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from tracepilot_api.config import Settings, get_settings


def make_session_factory(settings: Settings | None = None) -> sessionmaker[Session]:
    chosen = settings or get_settings()
    engine = create_engine(chosen.effective_database_url, pool_pre_ping=True)
    return sessionmaker(engine, expire_on_commit=False)


@lru_cache
def default_session_factory() -> sessionmaker[Session]:
    return make_session_factory()


def get_db() -> Generator[Session, None, None]:
    session = default_session_factory()()
    try:
        yield session
    finally:
        session.close()
