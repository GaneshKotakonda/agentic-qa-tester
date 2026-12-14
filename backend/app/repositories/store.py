
from uuid import uuid4

from fastapi import Depends
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from backend.app.db import get_db

from backend.app.models import (
    CiRunRow,
    TestCaseRow,
    RunExecutionRow,
    RunRow,
    StepResultRow,
    utc_iso,
)

from backend.app.schemas import (
    CiSource,
    TestCaseCreate,
    TestCaseRecord,
    RunDetail,
    RunOutcome,
    RunRecord,
    RunStepResult,
)


class DatabaseStore:

    def __init__(self, session: Session):
        self.session = session

    # ----------------------------------------
    # Convert database row to API response
    # ----------------------------------------

    @staticmethod
    def _case(row: TestCaseRow) -> TestCaseRecord:

        # Older versions persisted unused Step fields as null.
        # Strip only null fields, then run the normal strict validation.
        def clean_step(step):
            return {key: value for key, value in step.items() if value is not None}

        return TestCaseRecord.model_validate({
            "id": row.id,
            "name": row.name,
            "base_url": row.base_url,
            "mode": row.mode,
            "goal": row.goal,
            "steps": [clean_step(step) for step in row.steps],
            "success_step": clean_step(row.success_step),
            "created_at": row.created_at,
        })

    @staticmethod
    def _run(row: RunRow) -> RunRecord:

        return RunRecord.model_validate({
            "id": row.id,
            "test_case_id": row.test_case_id,
            "status": row.status,
            "created_at": row.created_at,
        })

    @staticmethod
    def _ci_run(row: CiRunRow, *, detail: bool = False) -> RunRecord:
        source = CiSource.model_validate(row, from_attributes=True)
        model = RunDetail if detail else RunRecord
        return model(id=row.id, source="github_ci", ci=source, **row.result)

    # ----------------------------------------
    # CREATE: Save a new test case
    # ----------------------------------------

    def create_case(
        self,
        data: TestCaseCreate,
    ) -> TestCaseRecord:

        values = data.model_dump(mode="json", exclude_none=True)

        row = TestCaseRow(
            id=str(uuid4()),
            project_id="local-demo",
            name=values["name"],
            base_url=values["base_url"],
            mode=values["mode"],
            goal=values.get("goal"),
            steps=values["steps"],
            success_step=values["success_step"],
            created_at=utc_iso(),
        )

        try:
            self.session.add(row)
            self.session.flush()
            self.session.refresh(row)
            result = self._case(row)
            self.session.commit()
            return result

        except Exception:
            self.session.rollback()
            raise

    # ----------------------------------------
    # READ: List all test cases
    # ----------------------------------------

    def list_cases(self) -> list[TestCaseRecord]:

        rows = self.session.scalars(
            select(TestCaseRow).order_by(
                TestCaseRow.created_at.desc(),
                TestCaseRow.id.desc(),
            )
        ).all()

        return [
            self._case(row)
            for row in rows
        ]

    # ----------------------------------------
    # READ: Get a test case using its ID
    # ----------------------------------------

    def get_case(
        self,
        case_id: str,
    ) -> TestCaseRecord | None:

        row = self.session.get(
            TestCaseRow,
            case_id,
        )

        if row is None:
            return None

        return self._case(row)

    # ----------------------------------------
    # READ: List all test runs
    # ----------------------------------------

    def list_runs(self) -> list[RunRecord]:

        rows = self.session.scalars(
            select(RunRow).order_by(
                RunRow.created_at.desc(),
                RunRow.id.desc(),
            )
        ).all()

        local = [self._run(row) for row in rows]
        imported = [self._ci_run(row) for row in self.session.scalars(select(CiRunRow))]
        return sorted(local + imported, key=lambda run: (run.created_at, run.id), reverse=True)

    def create_run(self, case: TestCaseRecord) -> RunRecord:
        row = RunRow(id=str(uuid4()), test_case_id=case.id, status="queued", created_at=utc_iso())
        self.session.add(row)
        self.session.flush()
        self.session.add(RunExecutionRow(run_id=row.id, mode=case.mode))
        record = self._run(row)
        self.session.commit()
        return record

    def start_run(self, run_id: str) -> None:
        self.session.get(RunRow, run_id).status = "running"
        self.session.get(RunExecutionRow, run_id).started_at = utc_iso()
        self.session.commit()

    def finish_run(
        self,
        run_id: str,
        outcome: RunOutcome,
        *,
        duration_ms: float,
        result_path: str | None = None,
        artifact_dir: str | None = None,
    ) -> None:
        run = self.session.scalar(select(RunRow).where(RunRow.id == run_id).with_for_update())
        if run is None:
            raise LookupError("Run no longer exists")
        if run.status not in {"queued", "running"}:
            return
        run.status = outcome.status
        run.error_code = outcome.error_code
        run.artifact_dir = artifact_dir
        execution = self.session.get(RunExecutionRow, run_id)
        execution.finished_at = utc_iso()
        execution.duration_ms = duration_ms
        execution.verification = outcome.verification
        execution.result_path = result_path
        self.session.add_all([
            StepResultRow(run_id=run_id, **step.model_dump()) for step in outcome.steps
        ])
        self.session.commit()

    def interrupt_unfinished_runs(self) -> None:
        unfinished = self.session.scalars(select(RunRow).where(
            RunRow.status.in_(("queued", "running")),
        )).all()
        if unfinished:
            self.session.execute(
                update(RunExecutionRow)
                .where(RunExecutionRow.run_id.in_([row.id for row in unfinished]))
                .values(finished_at=utc_iso(), verification="not_run")
            )
            for row in unfinished:
                row.status = "inconclusive"
                row.error_code = "runner_interrupted"
        self.session.commit()

    def get_finished_artifact_dir(self, run_id: str) -> str | None:
        return self.session.scalar(
            select(RunRow.artifact_dir).where(
                RunRow.id == run_id, RunRow.status.in_(("passed", "failed", "inconclusive")),
            )
        )

    # ----------------------------------------
    # READ: Get a test run using its ID
    # ----------------------------------------

    def get_run(
        self,
        run_id: str,
    ) -> RunDetail | None:

        rows = self.session.execute(
            select(RunRow, RunExecutionRow, StepResultRow)
            .outerjoin(RunExecutionRow, RunExecutionRow.run_id == RunRow.id)
            .outerjoin(StepResultRow, StepResultRow.run_id == RunExecutionRow.run_id)
            .where(RunRow.id == run_id)
            .order_by(StepResultRow.step_index)
        ).all()
        if not rows:
            ci_run = self.session.get(CiRunRow, run_id)
            return self._ci_run(ci_run, detail=True) if ci_run is not None else None

        row, execution, _ = rows[0]
        details = {}
        if execution is not None:
            details = {
                "mode": execution.mode,
                "started_at": execution.started_at,
                "finished_at": execution.finished_at,
                "duration_ms": execution.duration_ms,
                "verification": execution.verification,
                "result_path": execution.result_path,
            }
            details["steps"] = [
                RunStepResult.model_validate(step, from_attributes=True)
                for _, _, step in rows if step is not None
            ]
        return RunDetail(
            **self._run(row).model_dump(),
            **details,
            artifact_dir=row.artifact_dir,
            error_code=row.error_code,
        )


# ----------------------------------------
# FastAPI dependency injection
# ----------------------------------------

def get_store(
    db: Session = Depends(get_db),
) -> DatabaseStore:

    return DatabaseStore(db)
