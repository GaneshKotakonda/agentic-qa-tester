
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool
from sqlalchemy.engine import URL
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import sessionmaker

from backend.app.db import (
    build_engine,
    initialize_database,
)

from backend.app.routers import artifacts, cases, runs
from backend.app.repositories.store import DatabaseStore
from backend.app.services.runner_service import ARTIFACT_ROOT, RunnerService, local_runner_lock
from backend.app.services.run_policy import credentials
from runner.agent.safety import redact_payload


LOGGER = logging.getLogger(__name__)


def create_app(
    database_url: str | URL | None = None,
    *,
    artifact_root: Path = ARTIFACT_ROOT,
) -> FastAPI:

    # 1. Create database engine
    engine = build_engine(database_url)

    # 2. Manage application startup and shutdown
    @asynccontextmanager
    async def lifespan(app: FastAPI):

        try:
            root = app.state.artifact_root
            with local_runner_lock(root, enabled=engine.dialect.name == "postgresql") as lock_fd:
                initialize_database(engine)
                with app.state.session_factory() as session:
                    DatabaseStore(session).interrupt_unfinished_runs()
                app.state.runner_service = RunnerService(app.state.session_factory, root, lock_fd)
                try:
                    yield
                finally:
                    await run_in_threadpool(app.state.runner_service.close)

        finally:
            # Release database connections
            engine.dispose()

    # 3. Create FastAPI application
    app = FastAPI(
        title="Agentic QA API",
        description="Backend for Autonomous QA Testing Agent",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5174", "http://127.0.0.1:5174"],
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type"],
    )

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_request: Request, error: RequestValidationError):
        details = []
        for issue in error.errors():
            location = issue["loc"]
            if issue["type"] == "extra_forbidden":
                location = location[:-1]
            details.append({"loc": location, "type": issue["type"], "msg": issue["msg"]})
        return JSONResponse(status_code=422, content={"detail": redact_payload(details, credentials(os.environ).values())})

    @app.exception_handler(SQLAlchemyError)
    async def database_error(_request: Request, error: SQLAlchemyError):
        LOGGER.error("Database operation failed (%s)", type(error).__name__)
        return JSONResponse(status_code=503, content={"detail": "Database operation failed"})

    # 4. Configure database sessions
    app.state.session_factory = sessionmaker(
        bind=engine,
        expire_on_commit=False,
    )
    app.state.artifact_root = artifact_root.resolve()

    # 5. Register API routes
    app.include_router(cases.router)
    app.include_router(runs.router)
    app.include_router(artifacts.router)

    # 6. Health endpoint
    @app.get("/health", tags=["Health"])
    def health():
        return {"status": "ok"}

    return app


app = create_app()
