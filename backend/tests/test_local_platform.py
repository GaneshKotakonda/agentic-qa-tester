"""Opt-in local Chromium test with PostgreSQL and the configured Gemini provider."""

import os
import re
import socket
import subprocess
from pathlib import Path
from threading import Thread
from time import monotonic, sleep
from uuid import uuid4
from zipfile import ZipFile

import httpx
import pytest
import uvicorn
from playwright.sync_api import expect, sync_playwright
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from backend.app.db import build_engine, postgres_url
from backend.app.main import create_app
from backend.app.models import RunExecutionRow, RunRow, StepResultRow, TestCaseRow as CaseRow


pytestmark = pytest.mark.skipif(os.getenv("QA_BROWSER_E2E") != "1", reason="requires local services and live Gemini")
ROOT = Path(__file__).resolve().parents[2]
DASHBOARD = "http://localhost:5174"
DEMO = "http://localhost:5173"
VERIFY = {"action": "assert_visible", "target": {"by": "test_id", "value": "dashboard-title"}}


def wait_for_http(url):
    deadline = monotonic() + 15
    while monotonic() < deadline:
        try:
            if httpx.get(url, timeout=1).status_code == 200:
                return
        except httpx.RequestError:
            pass
        sleep(0.1)
    pytest.fail(f"Local service did not start at {url}")


@pytest.fixture
def platform(tmp_path):
    url = postgres_url("agentic_qa_test")
    assert url.database == "agentic_qa_test"
    app = create_app(database_url=url, artifact_root=tmp_path / "artifacts")
    wait_for_http(f"{DEMO}/login")
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        api_origin = f"http://127.0.0.1:{port}"
        server = uvicorn.Server(uvicorn.Config(app, port=port, log_level="warning", lifespan="on"))
        api_thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        api_thread.start()
        try:
            wait_for_http(f"{api_origin}/health")
            vite = ROOT / "web" / "node_modules" / "vite" / "bin" / "vite.js"
            with subprocess.Popen(["node", str(vite), "--host", "localhost"], cwd=ROOT / "web",
                                  env={**os.environ, "VITE_API_URL": api_origin}) as frontend:
                try:
                    wait_for_http(DASHBOARD)
                    assert frontend.poll() is None, "Dashboard port 5174 must be free for the browser test"
                    client_module = httpx.get(f"{DASHBOARD}/src/lib/api.js", timeout=10).raise_for_status()
                    assert api_origin in client_module.text, "Dashboard must use the dedicated test API"
                    with httpx.Client(base_url=api_origin, timeout=10) as client:
                        yield client, url, tmp_path / "artifacts"
                finally:
                    frontend.terminate()
                    frontend.wait(timeout=10)
        finally:
            server.should_exit = True
            api_thread.join(timeout=10)
            assert not api_thread.is_alive()


def cleanup_cases(url, names):
    engine = build_engine(url)
    try:
        with Session(engine) as session:
            cases = select(CaseRow.id).where(CaseRow.name.in_(names))
            runs = select(RunRow.id).where(RunRow.test_case_id.in_(cases))
            session.execute(delete(StepResultRow).where(StepResultRow.run_id.in_(runs)))
            session.execute(delete(RunExecutionRow).where(RunExecutionRow.run_id.in_(runs)))
            session.execute(delete(RunRow).where(RunRow.test_case_id.in_(cases)))
            session.execute(delete(CaseRow).where(CaseRow.id.in_(cases)))
            session.commit()
    finally:
        engine.dispose()


def start_run(page, name):
    with page.expect_response(lambda response: response.request.method == "POST" and response.url.endswith("/api/runs")) as accepted:
        page.get_by_role("button", name=f"Run test {name}", exact=True).click()
    assert accepted.value.status == 202
    run = accepted.value.json()
    assert run["status"] == "queued"
    expect(page.get_by_text(run["id"], exact=True)).to_be_visible()
    return run["id"]


def test_dashboard_runs_local_qa_workflow(platform, monkeypatch):
    api, db_url, artifacts = platform
    suffix = uuid4().hex
    ai_name, failing_name = f"AI demo sign-in {suffix}", f"Local failure evidence {suffix}"
    assert os.getenv("GEMINI_API_KEY"), "Configure GEMINI_API_KEY for the live browser test"
    assert api.post("/api/runs", json={"test_case_id": [1]}).status_code == 422
    try:
        with sync_playwright() as playwright, playwright.chromium.launch(headless=True) as browser:
            page = browser.new_page(viewport={"width": 1280, "height": 900})
            page.goto(f"{DASHBOARD}/test-cases/new")
            page.get_by_role("button", name="Save test case").click()
            expect(page.get_by_role("alert")).to_contain_text("Check the highlighted fields")
            page.get_by_label("Test name").fill(ai_name)
            page.get_by_label("Website URL").fill(DEMO)
            page.get_by_label("Plain-English goal").fill(
                "Log in with {{LOGIN_EMAIL}} and {{LOGIN_PASSWORD}}. Use those exact placeholders "
                "for the email and password fields, click Login, then verify the Dashboard is visible."
            )
            page.get_by_label("Locator value").fill("dashboard-title")
            page.get_by_role("button", name="Save test case").click()
            expect(page.get_by_role("rowheader", name=re.compile(ai_name))).to_be_visible()
            ai_id, = [item["id"] for item in api.get("/api/test-cases").raise_for_status().json() if item["name"] == ai_name]
            ai_run_id = start_run(page, ai_name)
            status = page.get_by_role("status", name="Run status")
            expect(status).to_have_text(re.compile(r"^(PASS|FAIL|INCONCLUSIVE)$"), timeout=100_000)
            ai = api.get(f"/api/runs/{ai_run_id}").raise_for_status().json()
            assert ai["test_case_id"] == ai_id and ai["mode"] == "ai"
            assert ai["error_code"] not in {"provider_unconfigured", "browser_unavailable", "runner_io", "runner_crash"}
            if ai["status"] == "passed":
                assert ai["verification"] == "passed" and ai["steps"]
                expect(page.get_by_role("table")).to_be_visible()
            print(f"Live Gemini: {ai['status']}, verification={ai['verification']}, error={ai['error_code']}, steps={len(ai['steps'])}")
            page.reload()
            expect(page.get_by_text(ai_run_id, exact=True)).to_be_visible()
            expect(status).to_have_text(re.compile(r"^(PASS|FAIL|INCONCLUSIVE)$"))

            api.post("/api/test-cases", json={
                "name": failing_name, "base_url": DEMO, "mode": "structured",
                "steps": [{"action": "goto", "path": "/login"}], "success_step": VERIFY,
            }).raise_for_status()
            page.goto(f"{DASHBOARD}/test-cases")
            failed_run_id = start_run(page, failing_name)
            expect(status).to_have_text("Queued")
            expect(status).to_have_text("Running", timeout=10_000)
            expect(status).to_have_text("FAIL", timeout=15_000)
            expect(page.get_by_role("rowheader", name="2. Assert element is visible")).to_be_visible()
            expect(page.get_by_role("cell", name="assertion failed")).to_be_visible()
            image = page.get_by_role("img", name="Masked browser screenshot at end of run")
            expect(image).to_be_visible()
            with page.expect_popup() as screenshot:
                page.get_by_role("link", name="Open failure screenshot").click()
            screenshot.value.wait_for_load_state()
            assert screenshot.value.locator("img").evaluate("image => image.naturalWidth") > 0
            screenshot.value.close()
            with page.expect_download() as downloaded:
                page.get_by_role("link", name="Download Playwright trace").click()
            with ZipFile(downloaded.value.path()) as archive:
                assert any(name.endswith(".trace") for name in archive.namelist())

            directory = artifacts / failed_run_id
            (directory / "failure.png").unlink()
            (directory / "trace.zip").unlink()
            page.reload()
            expect(status).to_have_text("FAIL")
            expect(page.get_by_text("No browser evidence is available.", exact=False)).to_be_visible()
            assert api.get(f"/api/runs/{failed_run_id}/artifacts/failure.png").status_code == 404

            monkeypatch.setattr("backend.app.services.runner_service.RUN_TIMEOUT_SECONDS", 0.2)
            page.goto(f"{DASHBOARD}/test-cases")
            timeout_run = start_run(page, failing_name)
            expect(status).to_have_text("INCONCLUSIVE", timeout=10_000)
            expect(page.get_by_text("runner timeout", exact=True)).to_be_visible()
            assert api.get(f"/api/runs/{timeout_run}").raise_for_status().json()["error_code"] == "runner_timeout"
    finally:
        cleanup_cases(db_url, [ai_name, failing_name])
