
from datetime import datetime, timezone

from sqlalchemy import (
    JSON,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.db import Base


def utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class ProjectRow(Base):
    __tablename__ = "projects"

    id: Mapped[str] = mapped_column(
        String(40), primary_key=True
    )

    name: Mapped[str] = mapped_column(
        String(120), nullable=False
    )

    created_at: Mapped[str] = mapped_column(
        String(40), default=utc_iso
    )


class TestCaseRow(Base):
    __tablename__ = "test_cases"

    id: Mapped[str] = mapped_column(
        String(40), primary_key=True
    )

    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id"), nullable=False
    )

    name: Mapped[str] = mapped_column(
        String(120), nullable=False
    )

    base_url: Mapped[str] = mapped_column(
        String(2048), nullable=False
    )

    mode: Mapped[str] = mapped_column(
        String(20), nullable=False
    )

    goal: Mapped[str | None] = mapped_column(
        Text, nullable=True
    )

    steps: Mapped[list] = mapped_column(
        JSON, default=list, nullable=False
    )

    success_step: Mapped[dict] = mapped_column(
        JSON, nullable=False
    )

    created_at: Mapped[str] = mapped_column(
        String(40), default=utc_iso
    )


class RunRow(Base):
    __tablename__ = "runs"

    id: Mapped[str] = mapped_column(
        String(40), primary_key=True
    )

    test_case_id: Mapped[str] = mapped_column(
        ForeignKey("test_cases.id"), nullable=False
    )

    status: Mapped[str] = mapped_column(
        String(20), nullable=False
    )

    artifact_dir: Mapped[str | None] = mapped_column(
        String(1024), nullable=True
    )

    error_code: Mapped[str | None] = mapped_column(
        String(120), nullable=True
    )

    created_at: Mapped[str] = mapped_column(
        String(40), default=utc_iso
    )


class RunExecutionRow(Base):
    __tablename__ = "run_executions"

    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id"), primary_key=True)
    mode: Mapped[str] = mapped_column(String(20), nullable=False)
    started_at: Mapped[str | None] = mapped_column(String(40))
    finished_at: Mapped[str | None] = mapped_column(String(40))
    duration_ms: Mapped[float | None] = mapped_column(Float)
    verification: Mapped[str | None] = mapped_column(String(20))
    result_path: Mapped[str | None] = mapped_column(String(1024))


class StepResultRow(Base):
    __tablename__ = "step_results"

    id: Mapped[int] = mapped_column(
        Integer, primary_key=True, autoincrement=True
    )

    run_id: Mapped[str] = mapped_column(
        ForeignKey("runs.id"), nullable=False
    )

    step_index: Mapped[int] = mapped_column(
        Integer, nullable=False
    )

    action: Mapped[str] = mapped_column(
        String(40), nullable=False
    )

    status: Mapped[str] = mapped_column(
        String(20), nullable=False
    )

    duration_ms: Mapped[float] = mapped_column(
        Float, nullable=False
    )

    error_code: Mapped[str | None] = mapped_column(
        String(120), nullable=True
    )

    screenshot_path: Mapped[str | None] = mapped_column(
        String(1024), nullable=True
    )


class CiRunRow(Base):
    __tablename__ = "ci_runs"
    __table_args__ = (
        UniqueConstraint("repository", "github_run_id", "run_attempt", "report_id", name="ci_run_source_key"),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    repository: Mapped[str] = mapped_column(String(140), nullable=False)
    github_run_id: Mapped[str] = mapped_column(String(20), nullable=False)
    run_attempt: Mapped[int] = mapped_column(Integer, nullable=False)
    report_id: Mapped[str] = mapped_column(String(40), nullable=False)
    pr_number: Mapped[int] = mapped_column(Integer, nullable=False)
    commit_sha: Mapped[str] = mapped_column(String(40), nullable=False)
    result: Mapped[dict] = mapped_column(JSON, nullable=False)
