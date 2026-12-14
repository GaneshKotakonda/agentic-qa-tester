import json
import subprocess
from pathlib import Path
from threading import Event
from time import monotonic, sleep
from unittest.mock import Mock, patch

import pytest
from fastapi.testclient import TestClient

from backend.app.main import create_app


GOTO = {"action": "goto", "path": "/login"}
VERIFY = {"action": "assert_visible", "target": {"by": "test_id", "value": "dashboard-title"}}


def save_case(client, **changes):
    response = client.post("/api/test-cases", json={
        "name": "Local run", "base_url": "http://localhost:5173",
        "mode": "structured", "steps": [GOTO], "success_step": VERIFY,
        **changes,
    })
    assert response.status_code == 201, response.text
    return response.json()["id"]


def submit(client, case_id):
    return client.post("/api/runs", json={"test_case_id": case_id})


def read_run(client, run_id):
    response = client.get(f"/api/runs/{run_id}")
    assert response.status_code == 200, response.text
    return response.json()


def wait_for_run(client, run_id, status=None):
    deadline = monotonic() + 15
    while monotonic() < deadline:
        run = read_run(client, run_id)
        if run["status"] == status or (status is None and run["status"] not in {"queued", "running"}):
            return run
        sleep(0.02)
    pytest.fail(f"Run did not reach {status or 'a terminal status'}: {run}")


def outcome(status="passed", verification="passed", error=None, steps=None):
    if steps is None:
        steps = [
            {"step_index": 1, "action": "goto", "status": "passed", "duration_ms": 12.0},
            {"step_index": 2, "action": "assert_visible", "status": "passed", "duration_ms": 4.0},
        ]
    return {"status": status, "verification": verification, "error_code": error, "steps": steps}


@pytest.fixture
def client(tmp_path):
    app = create_app(database_url=f"sqlite:///{tmp_path / 'runs.db'}", artifact_root=tmp_path / "artifacts")
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def fake_process():
    with (
        patch("subprocess.Popen") as launch,
        patch("os.killpg") as kill_group,
    ):
        process = Mock(pid=12345)
        release = Event()

        def configure(report=None, exit_code=0, *, held=False, journal=()):
            def start(command, *, cwd, **kwargs):
                if report is not None:
                    (Path(cwd) / "result.json").write_text(json.dumps(report), encoding="utf-8")
                if journal:
                    (Path(cwd) / "steps.jsonl").write_text(
                        "".join(json.dumps(step) + "\n" for step in journal), encoding="utf-8",
                    )
                return process

            def wait(timeout=None):
                if timeout is not None and not release.wait(timeout):
                    raise subprocess.TimeoutExpired("managed runner", timeout)
                return exit_code

            launch.side_effect = start
            process.wait.side_effect = wait
            if not held:
                release.set()
            return launch, release, kill_group

        yield configure


def test_accepts_queued_run_and_exposes_running_status(client, fake_process):
    launch, release, _ = fake_process(outcome(), held=True)
    case_id = save_case(client)
    response = submit(client, case_id)
    assert response.status_code == 202
    queued = response.json()
    assert queued["test_case_id"] == case_id
    assert queued["status"] == "queued"
    assert response.headers["Location"] == f"/api/runs/{queued['id']}"
    running = wait_for_run(client, queued["id"], "running")
    assert running["started_at"] and running["finished_at"] is None
    assert client.get("/api/runs").json() == [{
        **queued, "status": "running",
    }]
    release.set()
    assert wait_for_run(client, queued["id"])["status"] == "passed"
    assert launch.call_args.kwargs["shell"] is False
    assert launch.call_args.kwargs["start_new_session"] is True
    assert "DB_PASSWORD" not in launch.call_args.kwargs["env"]


def test_unknown_case(client):
    assert submit(client, "unknown").status_code == 404
    assert client.get("/api/runs").json() == []


@pytest.mark.parametrize("payload", [{}, {"test_case_id": " "}, {"test_case_id": 3},
                                     {"test_case_id": "case", "command": "echo bad"}])
def test_invalid_request(client, payload):
    assert client.post("/api/runs", json=payload).status_code == 422


@pytest.mark.parametrize("base_url", ["http://example.test", "http://localhost:5174", "http://127.0.0.1:5173"])
def test_unapproved_origin_never_launches(client, fake_process, base_url):
    launch, _, _ = fake_process()
    response = submit(client, save_case(client, base_url=base_url))
    assert response.status_code == 403
    assert response.json()["detail"] == "base_origin_not_approved"
    assert not launch.called
    assert client.get("/api/runs").json() == []


@pytest.mark.parametrize("steps, reason", [
    ([{"action": "goto", "path": "/\\example.test"}], "unsafe_navigation"),
    ([{"action": "click", "target": {"by": "test_id", "value": "unknown-button"}}], "click_not_approved"),
])
def test_unsafe_steps_rejected_before_launch(client, fake_process, steps, reason):
    launch, _, _ = fake_process()
    response = submit(client, save_case(client, steps=steps))
    assert response.status_code == 403
    assert response.json()["detail"] == reason
    assert not launch.called


def test_case_creation_does_not_store_credentials(client, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "private-provider-key")
    case = {"name": "private-provider-key", "base_url": "http://localhost:5173", "goal": "Check login",
            "success_step": VERIFY}
    response = client.post("/api/test-cases", json=case)
    assert response.status_code == 422
    assert "private-provider-key" not in response.text
    case.update(name="Safe case", mode="structured", steps=[{
        "action": "fill", "target": {"by": "test_id", "value": "password-input"}, "value": "raw-password",
    }])
    response = client.post("/api/test-cases", json=case)
    assert response.status_code == 422
    assert "raw-password" not in response.text
    assert client.get("/api/test-cases").json() == []


def test_ai_case_with_structured_steps_is_rejected(client, fake_process):
    launch, _, _ = fake_process()
    case_id = save_case(client, mode="ai", goal="Check Dashboard")
    response = submit(client, case_id)
    assert response.status_code == 403
    assert response.json()["detail"] == "ai_case_has_structured_steps"
    assert not launch.called


def test_completed_run_has_safe_artifact_and_steps(client, fake_process):
    fake_process(outcome())
    created = submit(client, save_case(client)).json()
    detail = wait_for_run(client, created["id"])
    assert detail["status"] == "passed"
    assert detail["mode"] == "structured"
    assert detail["verification"] == "passed"
    assert detail["finished_at"] and detail["duration_ms"] >= 0
    assert detail["error_code"] is None
    assert [(step["action"], step["status"], step["duration_ms"]) for step in detail["steps"]] == [
        ("goto", "passed", 12.0), ("assert_visible", "passed", 4.0),
    ]
    artifact = Path(detail["result_path"])
    assert artifact.parent == Path(detail["artifact_dir"])
    assert json.loads(artifact.read_text())["verification"] == "passed"


def test_actual_failure_from_result_is_preserved(client, fake_process):
    steps = outcome()["steps"]
    steps[-1].update(status="failed", error_code="assertion_failed")
    fake_process(outcome("failed", "assertion_failed", "assertion_failed", steps))
    detail = wait_for_run(client, submit(client, save_case(client)).json()["id"])
    assert detail["status"] == "failed"
    assert detail["error_code"] == detail["steps"][-1]["error_code"] == "assertion_failed"


def test_provider_error_stays_inconclusive_in_ai_mode(client, fake_process):
    fake_process(outcome("inconclusive", "not_run", "provider", []))
    case_id = save_case(client, mode="ai", steps=[], goal="Verify the dashboard")
    detail = wait_for_run(client, submit(client, case_id).json()["id"])
    assert detail["status"] == "inconclusive"
    assert detail["mode"] == "ai"
    assert detail["error_code"] == "provider"
    assert detail["steps"] == []


@pytest.mark.parametrize("report, exit_code, expected", [
    (None, 0, "missing_result"),
    (outcome(verification="not_run"), 0, "invalid_result"),
    (outcome(steps=[]), 0, "invalid_result"),
    (outcome(), -9, "runner_crash"),
])
def test_no_false_pass(client, fake_process, report, exit_code, expected):
    fake_process(report, exit_code)
    detail = wait_for_run(client, submit(client, save_case(client)).json()["id"])
    assert detail["status"] == "inconclusive"
    assert detail["error_code"] == expected
    assert detail["result_path"] is None


def test_timeout_reaps_process_group(client, fake_process, monkeypatch):
    monkeypatch.setattr("backend.app.services.runner_service.RUN_TIMEOUT_SECONDS", 0.15)
    _, _, killed = fake_process(held=True, journal=outcome()["steps"][:1])
    detail = wait_for_run(client, submit(client, save_case(client)).json()["id"])
    assert detail["status"] == "inconclusive"
    assert detail["error_code"] == "runner_timeout"
    assert [step["action"] for step in detail["steps"]] == ["goto"]
    assert killed.call_args.args[0] == 12345


def test_one_local_run_at_a_time(client, fake_process):
    launch, release, _ = fake_process(outcome(), held=True)
    case_id = save_case(client)
    first = submit(client, case_id).json()["id"]
    wait_for_run(client, first, "running")
    assert submit(client, case_id).status_code == 409
    assert len(client.get("/api/runs").json()) == 1
    release.set()
    assert wait_for_run(client, first)["status"] == "passed"
    assert launch.call_count == 1
    assert submit(client, case_id).status_code == 202


def test_shutdown_cancels_active_run(tmp_path, fake_process):
    _, _, killed = fake_process(held=True)
    db = f"sqlite:///{tmp_path / 'shutdown.db'}"
    with TestClient(create_app(database_url=db, artifact_root=tmp_path)) as client:
        run_id = submit(client, save_case(client)).json()["id"]
        wait_for_run(client, run_id, "running")
    with TestClient(create_app(database_url=db, artifact_root=tmp_path)) as client:
        detail = read_run(client, run_id)
        assert detail["status"] == "inconclusive"
        assert detail["error_code"] == "runner_cancelled"
    assert killed.called


@pytest.mark.parametrize("model_completes_login", [True, False])
def test_managed_ai_checks_saved_success_condition_in_chromium(monkeypatch, model_completes_login):
    from backend.app.schemas import TestCaseCreate
    from backend.app.services import run_worker

    goal = "Sign in with the configured placeholders and verify Dashboard"
    case = TestCaseCreate.model_validate({
        "name": "Agent login", "base_url": "http://localhost:5173", "mode": "ai",
        "goal": goal, "success_step": VERIFY,
    })
    provider = Mock()
    proposals = [
        {"status": "action", "steps": [
            {"action": "fill", "target": {"by": "test_id", "value": "email-input"}, "value": "{{LOGIN_EMAIL}}"},
            {"action": "fill", "target": {"by": "test_id", "value": "password-input"}, "value": "{{LOGIN_PASSWORD}}"},
        ]},
        {"status": "action", "steps": [{"action": "click", "target": {"by": "test_id", "value": "login-button"}}]},
    ] if model_completes_login else [{"status": "done"}]
    provider.generate.side_effect = [json.dumps(proposal) for proposal in proposals]
    monkeypatch.setattr(run_worker, "GeminiProvider", lambda **_: provider)
    monkeypatch.setattr("runner.executor.TIMEOUT_MS", 500)
    steps = []
    result = run_worker.run_case(case, {
        "{{GEMINI_API_KEY}}": "offline-key", "{{LOGIN_EMAIL}}": "qa@example.test", "{{LOGIN_PASSWORD}}": "demo-password",
    }, steps, steps.append, 15)
    assert goal in provider.generate.call_args.kwargs["user_prompt"]
    if model_completes_login:
        assert result.status == "passed", result
        assert result.verification == "passed"
        assert [step.action for step in result.steps] == ["fill", "fill", "click"]
    else:
        assert result.status == "inconclusive", result
        assert result.error_code == "verification"
        assert result.verification == "assertion_failed"
        assert result.steps == []


def test_retry_after_uncertain_commit_does_not_duplicate_results(client, fake_process, monkeypatch):
    from sqlalchemy.exc import OperationalError
    from backend.app.repositories.store import DatabaseStore

    fake_process(outcome())
    original = DatabaseStore.finish_run
    attempts = []

    def fail_once(self, *args, **kwargs):
        original(self, *args, **kwargs)
        attempts.append(self.session)
        if len(attempts) == 1:
            raise OperationalError(None, None, Exception('commit acknowledgement lost'))

    monkeypatch.setattr(DatabaseStore, 'finish_run', fail_once)
    run_id = submit(client, save_case(client)).json()['id']
    detail = wait_for_run(client, run_id)
    with client.app.state.runner_service._lock:
        pass
    assert detail['status'] == 'passed'
    assert len(attempts) == 2 and attempts[0] is not attempts[1]
    assert [step['step_index'] for step in detail['steps']] == [1, 2]
