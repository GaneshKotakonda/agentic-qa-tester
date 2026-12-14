
from uuid import uuid4
from io import BytesIO
from zipfile import ZipFile

from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from backend.app.db import (
    postgres_url,
    build_engine,
)

from backend.app.main import create_app
from backend.app.models import RunExecutionRow, RunRow, StepResultRow, TestCaseRow as CaseRow
from backend.tests.test_run_execution import GOTO, VERIFY, read_run, save_case, submit, wait_for_run


def test_postgres_persistence():

    # Connect only to our dedicated test database.
    test_url = postgres_url("agentic_qa_test")

    assert test_url.database == "agentic_qa_test"

    case_id = None

    test_case = {
        "name": "Login Test",
        "base_url": "http://localhost:5173",
        "mode": "ai",
        "goal": "Log in and verify Dashboard appears",
        "success_step": {
            "action": "assert_visible",
            "target": {
                "by": "test_id",
                "value": "dashboard-title"
            }
        }
    }

    try:
        # First application instance
        with TestClient(
            create_app(database_url=test_url)
        ) as client:

            response = client.post(
                "/api/test-cases",
                json=test_case,
            )

            assert response.status_code == 201, response.text

            created = response.json()
            case_id = created["id"]

            print("Created test case:", case_id)

        # First application has shut down.

        # Start a new application instance
        # using the SAME PostgreSQL database.
        with TestClient(
            create_app(database_url=test_url)
        ) as client:

            response = client.get(
                f"/api/test-cases/{case_id}"
            )

            assert response.status_code == 200, response.text

            saved_case = response.json()

            assert saved_case["id"] == case_id
            assert saved_case["name"] == "Login Test"

            print("Retrieved test case:", saved_case["id"])
            print("PostgreSQL persistence verified!")

    finally:
        # Clean up only the test record we created.
        if case_id is not None:
            engine = build_engine(test_url)

            try:
                with Session(engine) as session:
                    session.execute(
                        delete(CaseRow).where(
                            CaseRow.id == case_id
                        )
                    )
                    session.commit()

            finally:
                engine.dispose()


def test_validation_failure_rolls_back_postgres_insert():
    from unittest.mock import patch
    from uuid import uuid4

    import pytest
    from sqlalchemy import select

    from backend.app.repositories.store import DatabaseStore
    from backend.app.schemas import TestCaseCreate as CaseCreate

    test_url = postgres_url("agentic_qa_test")
    assert test_url.database == "agentic_qa_test"
    engine = build_engine(test_url)
    case_id = str(uuid4())
    data = CaseCreate.model_validate({
        "name": "Rollback check",
        "base_url": "http://localhost:5173",
        "goal": "Verify dashboard",
        "success_step": {
            "action": "assert_visible",
            "target": {"by": "test_id", "value": "dashboard-title"},
        },
    })
    try:
        with Session(engine) as session:
            with patch("backend.app.repositories.store.uuid4", return_value=case_id):
                with patch.object(DatabaseStore, "_case", side_effect=ValueError("invalid response")):
                    with pytest.raises(ValueError):
                        DatabaseStore(session).create_case(data)
        with Session(engine) as session:
            assert session.scalar(select(CaseRow).where(CaseRow.id == case_id)) is None
    finally:
        engine.dispose()


def test_postgres_persists_real_playwright_runs_and_recovers_stale_runs(tmp_path, monkeypatch):
    from sqlalchemy.exc import OperationalError
    from backend.app.repositories.store import DatabaseStore

    test_url = postgres_url("agentic_qa_test")
    assert test_url.database == "agentic_qa_test"
    artifact_root = tmp_path / "artifacts"
    monkeypatch.setenv("QA_LOGIN_EMAIL", "qa@example.test")
    monkeypatch.setenv("QA_LOGIN_PASSWORD", "demo-password")
    cases = []
    finish_run = DatabaseStore.finish_run
    failed_sessions = []

    def fail_first_result_write(store, *args, **kwargs):
        if failed_sessions:
            return finish_run(store, *args, **kwargs)
        failed_sessions.append(store.session)

        def failed_commit():
            store.session.flush()
            raise OperationalError(None, None, Exception("simulated failure before commit"))

        with monkeypatch.context() as patch:
            patch.setattr(store.session, "commit", failed_commit)
            return finish_run(store, *args, **kwargs)

    monkeypatch.setattr(DatabaseStore, "finish_run", fail_first_result_write)

    def app():
        return create_app(database_url=test_url, artifact_root=artifact_root)

    def fill(field, placeholder):
        return {"action": "fill", "target": {"by": "test_id", "value": field}, "value": placeholder}

    engine = build_engine(test_url)
    try:
        with TestClient(app()) as client:
            cases.append(save_case(client, steps=[
                GOTO, fill("email-input", "{{LOGIN_EMAIL}}"), fill("password-input", "{{LOGIN_PASSWORD}}"),
                {"action": "click", "target": {"by": "test_id", "value": "login-button"}},
            ]))
            accepted = submit(client, cases[0])
            assert accepted.status_code == 202, accepted.text
            passed = wait_for_run(client, accepted.json()["id"])
            assert passed["status"] == "passed", passed
            assert passed["verification"] == "passed"
            assert len(failed_sessions) == 1
            assert [step["action"] for step in passed["steps"]] == [
                "goto", "fill", "fill", "click", "assert_visible",
            ]
            artifact = (artifact_root / passed["id"] / "result.json").read_text()
            assert "qa@example.test" not in artifact
            assert "demo-password" not in artifact

            cases.append(save_case(client, success_step=VERIFY))
            accepted = submit(client, cases[1])
            assert accepted.status_code == 202, accepted.text
            failed = wait_for_run(client, accepted.json()["id"])
            assert failed["status"] == "failed", failed
            assert failed["verification"] == "assertion_failed"
            assert failed["steps"][-1]["error_code"] == "assertion_failed"
            evidence_url = f"/api/runs/{failed['id']}/artifacts"
            assert failed["artifacts"] == ["result.json", "failure.png", "trace.zip"]
            image = client.get(f"{evidence_url}/failure.png")
            assert image.status_code == 200 and image.content.startswith(b"\x89PNG\r\n\x1a\n")
            trace = client.get(f"{evidence_url}/trace.zip")
            assert trace.status_code == 200
            with ZipFile(BytesIO(trace.content)) as archive:
                events = b"".join(archive.read(name) for name in archive.namelist() if name.endswith(".trace"))
                assert b"dashboard-title" in events
                for name in archive.namelist():
                    payload = archive.read(name)
                    assert b"demo-password" not in payload and b"qa@example.test" not in payload

        stale_ids = {status: str(uuid4()) for status in ("running", "queued")}
        with Session(engine) as session:
            for status, run_id in stale_ids.items():
                row = RunRow(id=run_id, test_case_id=cases[0], status=status)
                session.add(row)
                session.flush()
                session.add(RunExecutionRow(run_id=row.id, mode="structured"))
            session.commit()

        with TestClient(app()) as client:
            assert read_run(client, passed["id"]) == passed
            assert read_run(client, failed["id"]) == failed
            assert client.get(f"{evidence_url}/failure.png").content == image.content
            assert client.get(f"{evidence_url}/trace.zip").content == trace.content
            for run_id in stale_ids.values():
                stale = read_run(client, run_id)
                assert stale["status"] == "inconclusive"
                assert stale["error_code"] == "runner_interrupted"
                assert stale["finished_at"]
    finally:
        with Session(engine) as session:
            run_ids = select(RunRow.id).where(RunRow.test_case_id.in_(cases))
            session.execute(delete(StepResultRow).where(StepResultRow.run_id.in_(run_ids)))
            session.execute(delete(RunExecutionRow).where(RunExecutionRow.run_id.in_(run_ids)))
            session.execute(delete(RunRow).where(RunRow.test_case_id.in_(cases)))
            session.execute(delete(CaseRow).where(CaseRow.id.in_(cases)))
            session.commit()
        engine.dispose()
