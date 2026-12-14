"""Import one downloaded CI result.json into the configured local database."""

import argparse
import os
import stat
import sys
from datetime import timedelta, timezone
from pathlib import Path
from typing import Literal
from uuid import uuid4

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from backend.app.db import build_engine, initialize_database
from backend.app.models import CiRunRow
from backend.app.schemas import ASSERTION_ACTIONS, CiSource, RunError, RunMode, RunStepResult, StepAction, Verification


MAX_REPORT_BYTES = 1024 * 1024


class ImportConflict(ValueError):
    pass


class ReportStep(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)

    step_index: int = Field(ge=1, le=50)
    action: StepAction
    status: Literal['PASS', 'FAIL']
    duration_ms: float = Field(ge=0, le=3_600_000, allow_inf_nan=False)
    error: str | None = None

    def normalized(self):
        failed = self.status == 'FAIL'
        return RunStepResult(
            step_index=self.step_index, action=self.action, duration_ms=self.duration_ms,
            status='failed' if failed else 'passed',
            error_code='browser_action' if failed else None,
        ).model_dump(mode='json')


class CiReport(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)

    run_id: str = Field(pattern=r'^[0-9]{8}_[0-9]{6}_[0-9a-f]{8}$')
    test_name: str = Field(min_length=1, max_length=120, pattern=r'^[^\x00-\x1f\x7f]+$')
    started_at: AwareDatetime
    status: Literal['PASS', 'FAIL', 'INCONCLUSIVE']
    duration_seconds: float = Field(ge=0, le=3600, allow_inf_nan=False)
    steps: list[ReportStep] = Field(max_length=50)
    mode: RunMode = 'structured'
    verification: Verification | None = None
    error_code: RunError | None = None
    failed_step: int | None = None
    error: str | None = None
    screenshot: Literal['failure.png'] | None = None
    trace: Literal['trace.zip'] | None = None
    screenshot_error: str | None = None

    @field_validator('test_name')
    @classmethod
    def nonblank_name(cls, name):
        if not name.strip():
            raise ValueError('Test name cannot be blank')
        return name.strip()

    @model_validator(mode='after')
    def validate_result(self):
        indices = [step.step_index for step in self.steps]
        if indices != list(range(1, len(self.steps) + 1)):
            raise ValueError('Step indices must be consecutive')
        failed = [step.step_index for step in self.steps if step.status == 'FAIL']
        if self.status == 'PASS' and (failed or self.error or self.error_code or self.failed_step is not None):
            raise ValueError('A passing report contains a failure')
        if self.mode == 'ai':
            if self.verification is None or (self.status == 'PASS') != (self.verification == 'passed'):
                raise ValueError('AI report requires an independent verification outcome')
            if self.status != 'PASS' and not self.error_code:
                raise ValueError('Unsuccessful AI reports require an error code')
        else:
            if self.verification is not None or self.error_code is not None or self.status == 'INCONCLUSIVE':
                raise ValueError('Unexpected fields in deterministic report')
            if failed != ([self.failed_step] if self.failed_step is not None else []):
                raise ValueError('Failed step does not match the recorded steps')
            if self.status == 'PASS' and not any(step.action in ASSERTION_ACTIONS for step in self.steps):
                raise ValueError('A passing deterministic report requires an assertion')
        return self

    def normalized(self):
        verification = self.verification
        error_code = self.error_code
        if self.mode == 'structured':
            verification = 'passed' if self.status == 'PASS' else 'not_run'
            if self.status == 'FAIL':
                error_code = 'browser_action'
                if self.failed_step and self.steps[self.failed_step - 1].action in ASSERTION_ACTIONS:
                    verification = 'error'
        try:
            started = self.started_at.astimezone(timezone.utc)
            finished = started + timedelta(seconds=self.duration_seconds)
        except OverflowError:
            raise ValueError('Report duration exceeds the supported timestamp range') from None
        return {
            'case_name': self.test_name, 'mode': self.mode, 'status': {
                'PASS': 'passed', 'FAIL': 'failed', 'INCONCLUSIVE': 'inconclusive',
            }[self.status],
            'verification': verification, 'error_code': error_code,
            'created_at': started.isoformat(), 'started_at': started.isoformat(),
            'finished_at': finished.isoformat(), 'duration_ms': round(self.duration_seconds * 1000, 3),
            'steps': [step.normalized() for step in self.steps],
        }


def read_report(path: Path) -> CiReport:
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as file:
        info = os.fstat(file.fileno())
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= MAX_REPORT_BYTES:
            raise ValueError('Report must be a nonempty JSON file of at most 1 MiB')
        content = file.read(MAX_REPORT_BYTES + 1)
        if len(content) > MAX_REPORT_BYTES:
            raise ValueError('Report exceeds 1 MiB')
    return CiReport.model_validate_json(content)


def import_report(session: Session, source: CiSource, report: CiReport) -> tuple[str, bool]:
    values = source.model_dump()
    result = report.normalized()
    lookup = select(CiRunRow).where(
        CiRunRow.repository == source.repository,
        CiRunRow.github_run_id == source.github_run_id,
        CiRunRow.run_attempt == source.run_attempt,
        CiRunRow.report_id == report.run_id,
    )

    def existing(row):
        if row.commit_sha != source.commit_sha or row.pr_number != source.pr_number or row.result != result:
            raise ImportConflict('This CI source already has different imported data')
        return row.id, False

    if row := session.scalar(lookup):
        return existing(row)
    run_id = str(uuid4())
    session.add(CiRunRow(id=run_id, report_id=report.run_id, result=result, **values))
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        if row := session.scalar(lookup):
            return existing(row)
        raise
    return run_id, True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--report', type=Path, required=True)
    parser.add_argument('--repo', required=True)
    parser.add_argument('--pr', type=int, required=True)
    parser.add_argument('--sha', required=True)
    parser.add_argument('--run-id', required=True)
    parser.add_argument('--attempt', type=int, default=1)
    args = parser.parse_args()
    try:
        source = CiSource(repository=args.repo, pr_number=args.pr, commit_sha=args.sha,
                          github_run_id=args.run_id, run_attempt=args.attempt)
        report = read_report(args.report)
        engine = build_engine()
        try:
            initialize_database(engine)
            with Session(engine) as session:
                run_id, created = import_report(session, source, report)
        finally:
            engine.dispose()
    except ValidationError as error:
        issue = error.errors(include_input=False, include_context=False, include_url=False)[0]
        field = '.'.join(map(str, issue['loc'])) or 'report'
        print(f'Invalid import data at {ascii(field[:160])} ({issue["type"]}).', file=sys.stderr)
        return 1
    except (ValueError, OSError, RuntimeError, SQLAlchemyError) as error:
        print(f'CI import failed ({type(error).__name__}). Check the input file and database configuration.', file=sys.stderr)
        return 1
    print(f'{"Imported" if created else "Already imported"} CI run {run_id}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
