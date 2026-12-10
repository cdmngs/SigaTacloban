from __future__ import annotations

from collections.abc import Generator

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import DATABASE_URL, TEST_DATABASE_URL


class Base(DeclarativeBase):
    pass


def make_engine(database_url: str, *, test: bool = False) -> Engine:
    if not database_url:
        raise RuntimeError("DATABASE_URL is not set")
    options = {"pool_pre_ping": True}
    if database_url.startswith("sqlite"):
        options = {
            "connect_args": {"check_same_thread": False},
        }
    return create_engine(database_url, **options)


engine = make_engine(DATABASE_URL) if DATABASE_URL else None
SessionLocal = (
    sessionmaker(autocommit=False, autoflush=False, bind=engine)
    if engine is not None
    else None
)


def get_db() -> Generator[Session, None, None]:
    if SessionLocal is None:
        raise RuntimeError("DATABASE_URL is not set")
    with SessionLocal() as session:
        yield session
