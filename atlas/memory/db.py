"""Postgres/pgvector or local SQLite, with the same conversation and skill API."""
from __future__ import annotations
from sqlalchemy import create_engine, text, event
from sqlalchemy.orm import Session, declarative_base, sessionmaker

Base = declarative_base()


class Database:
    def __init__(self, url: str):
        options = {"future": True, "pool_pre_ping": True}
        if url.startswith("sqlite"):
            options["connect_args"] = {"check_same_thread": False, "timeout": 10}
        else:
            options["connect_args"] = {"connect_timeout": 5}
        self.engine = create_engine(url, **options)
        self.SessionLocal = sessionmaker(bind=self.engine, future=True, expire_on_commit=False)
        if self.engine.dialect.name == "sqlite":
            @event.listens_for(self.engine, "connect")
            def configure(dbapi_connection, _):
                dbapi_connection.execute("PRAGMA journal_mode=WAL")
                dbapi_connection.execute("PRAGMA foreign_keys=ON")

    def init(self):
        from atlas.memory import models  # ensure every table is registered
        if self.engine.dialect.name == "postgresql":
            with self.engine.begin() as conn:
                conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        Base.metadata.create_all(self.engine)

    def session(self) -> Session:
        return self.SessionLocal()
