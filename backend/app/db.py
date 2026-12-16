
import os

from collections.abc import Iterator
from pathlib import Path

from dotenv import load_dotenv
from fastapi import Request

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine, URL, make_url
from sqlalchemy.orm import DeclarativeBase, Session
from sqlalchemy.pool import StaticPool


PROJECT_ROOT = Path(__file__).resolve().parents[2]

load_dotenv(PROJECT_ROOT / ".env")


class Base(DeclarativeBase):
    pass


def postgres_url(
    database_name: str | None = None,
) -> URL:

    # Managed hosts such as Render provide an internal PostgreSQL URL.
    # Preserve the existing DB_* configuration for local development.
    connection_string = os.getenv("DATABASE_URL")
    if connection_string:
        parsed = make_url(connection_string)
        if parsed.get_backend_name() != "postgresql":
            raise ValueError("DATABASE_URL must reference PostgreSQL")
        return parsed.set(
            drivername="postgresql+psycopg",
            database=database_name or parsed.database,
        )

    required = [
        "DB_USER",
        "DB_PASSWORD",
        "DB_NAME",
    ]

    missing = [
        key for key in required
        if not os.getenv(key)
    ]

    if missing:
        raise RuntimeError(
            "Missing database settings: "
            + ", ".join(missing)
        )

    return URL.create(
        drivername="postgresql+psycopg",
        username=os.environ["DB_USER"],
        password=os.environ["DB_PASSWORD"],
        host=os.getenv("DB_HOST", "127.0.0.1"),
        port=int(os.getenv("DB_PORT", "5432")),
        database=database_name or os.environ["DB_NAME"],
    )


def build_engine(
    database_url: str | URL | None = None,
) -> Engine:

    url = (
        database_url
        if database_url is not None
        else postgres_url()
    )

    parsed = make_url(url)

    # Keep SQLite support for existing isolated
    # unit tests. Production uses PostgreSQL.
    if parsed.get_backend_name() == "sqlite":
        options = {
            "connect_args": {
                "check_same_thread": False,
            },
        }

        if parsed.database in (None, ":memory:"):
            options["poolclass"] = StaticPool

        engine = create_engine(url, **options)

        @event.listens_for(engine, "connect")
        def enable_foreign_keys(connection, record):
            cursor = connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

        return engine

    if parsed.get_backend_name() != "postgresql":
        raise ValueError("Unsupported database backend")

    return create_engine(
        url,
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=5,
        connect_args={
            "connect_timeout": 5,
        },
    )


def initialize_database(engine: Engine) -> None:
    from backend.app.models import ProjectRow

    Base.metadata.create_all(bind=engine)

    with Session(engine) as session:
        project = session.get(
            ProjectRow,
            "local-demo",
        )

        if project is None:
            session.add(
                ProjectRow(
                    id="local-demo",
                    name="Local Demo",
                )
            )
            session.commit()


def get_db(request: Request) -> Iterator[Session]:

    factory = request.app.state.session_factory

    with factory() as session:
        yield session
