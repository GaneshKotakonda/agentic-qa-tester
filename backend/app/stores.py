
from datetime import datetime, timezone
from uuid import uuid4

from fastapi import Request

from backend.app.schemas import (
    TestCaseCreate,
    TestCaseRecord,
    RunRecord,
)


class InMemoryStore:
    """Temporary storage for Day 15."""

    def __init__(self):
        self.cases: dict[str, TestCaseRecord] = {}
        self.runs: dict[str, RunRecord] = {}

    def create_case(
        self,
        data: TestCaseCreate,
    ) -> TestCaseRecord:

        record = TestCaseRecord(
            **data.model_dump(exclude_unset=True),
            id=str(uuid4()),
            created_at=datetime.now(timezone.utc),
        )

        self.cases[record.id] = record

        return record

    def list_cases(self) -> list[TestCaseRecord]:
        return list(self.cases.values())

    def get_case(
        self,
        case_id: str,
    ) -> TestCaseRecord | None:

        return self.cases.get(case_id)

    def list_runs(self) -> list[RunRecord]:
        return list(self.runs.values())

    def get_run(
        self,
        run_id: str,
    ) -> RunRecord | None:

        return self.runs.get(run_id)


def get_store(request: Request) -> InMemoryStore:
    return request.app.state.store
