import json
from unittest.mock import Mock
from zipfile import ZipFile

import pytest
from playwright.sync_api import TimeoutError, sync_playwright

from runner.agent import demo
from runner.agent.loop import run_agent
from runner.agent.state import AgentConfig
from runner.models import Step


@pytest.fixture
def page():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        yield browser.new_page()
        browser.close()


def mock_provider(*proposals):
    return Mock(**{"generate.side_effect": [json.dumps(item) for item in proposals]})


def action(name, test_id, **fields):
    return {"status": "action", "step": {
        "action": name, "target": {"by": "test_id", "value": test_id}, **fields,
    }}


@pytest.mark.parametrize("valid", [True, False], ids=["valid", "invalid"])
@pytest.mark.parametrize("batched", [False, True], ids=["single", "batch"])
def test_agent_verifies_real_login(page, monkeypatch, valid, batched):
    monkeypatch.setattr("runner.executor.TIMEOUT_MS", 350)
    page.goto(f"{demo.BASE_URL}/login")
    actions = [
        action("fill", "email-input", value="{{LOGIN_EMAIL}}"),
        action("fill", "password-input", value="{{LOGIN_PASSWORD}}"),
        action("click", "login-button"),
    ]
    if batched:
        actions = [{"status": "action", "steps": [item["step"] for item in actions]}]
    provider = mock_provider(*actions, {"status": "done"})
    result = run_agent(
        page=page, base_url=demo.BASE_URL, goal="Log in to the demo app",
        success_step=demo.SUCCESS_STEP, provider=provider, policy=demo.DEMO_POLICY,
        secrets={"{{LOGIN_EMAIL}}": "qa@example.test",
                 "{{LOGIN_PASSWORD}}": "demo-password" if valid else "invalid-test-value"},
    )

    assert [(item.action, item.status) for item in result.actions] == [
        ("fill", "OK"), ("fill", "OK"), ("click", "OK"),
    ]
    assert result.steps_executed == 3
    assert page.url == f"{demo.BASE_URL}/{'dashboard' if valid else 'login'}"
    assert page.get_by_test_id("dashboard-title").is_visible() is valid
    assert page.get_by_test_id("login-error").is_visible() is not valid
    assert result.status == ("PASS" if valid else "INCONCLUSIVE")
    assert result.verification == ("passed" if valid else "assertion_failed")
    assert result.timings.planning_calls == len(actions) + int(not valid)


def test_done_rechecks_dashboard_that_renders_after_planning(page, monkeypatch):
    monkeypatch.setattr("runner.executor.TIMEOUT_MS", 1500)
    page.goto(f"{demo.BASE_URL}/login")
    page.get_by_test_id("email-input").fill("qa@example.test")
    page.get_by_test_id("password-input").fill("demo-password")
    page.get_by_test_id("login-button").click()
    heading = page.get_by_test_id("dashboard-title")
    heading.wait_for(state="visible")
    heading.evaluate("element => { element.hidden = true; }")

    def generate(**kwargs):
        heading.evaluate("element => { setTimeout(() => { element.hidden = false; }, 150); }")
        return '{"status":"done"}'

    result = run_agent(
        page=page, base_url=demo.BASE_URL, goal="Wait for the dashboard heading",
        success_step=demo.SUCCESS_STEP, provider=Mock(generate=generate),
        config=AgentConfig(max_steps=1), policy=demo.DEMO_POLICY, secrets={},
    )

    assert result.status == "PASS"
    assert result.verification == "passed"
    assert result.steps_executed == 0


@pytest.mark.parametrize("failure, verification", [
    (AssertionError, "assertion_failed"),
    (TimeoutError, "timed_out"),
    (RuntimeError, "error"),
    (None, "error"),
])
def test_failed_verification_cannot_pass(failure, verification):
    error = failure("offline verification failure") if failure else None
    executor = Mock(side_effect=error, return_value="unexpected executor result")
    result = run_agent(
        policy=demo.DEMO_POLICY, secrets={},
        page=Mock(url=demo.BASE_URL), base_url=demo.BASE_URL, goal="Check the dashboard heading",
        success_step=Step(action="assert_visible", target={"by": "test_id", "value": "dashboard-title"}),
        provider=mock_provider({"status": "done"}), observer=lambda page: {}, executor=executor,
    )

    assert result.status == "INCONCLUSIVE"
    assert result.verification == verification
    assert result.actions == []
    assert executor.call_count == (2 if failure in (AssertionError, TimeoutError) else 1)


def test_failure_diagnostics_record_state_without_input_values(page, tmp_path, monkeypatch):
    monkeypatch.setattr(demo, "create_run_dir", lambda: ("offline", tmp_path))
    page.goto(f"{demo.BASE_URL}/login?token=private-query-value")
    page.get_by_test_id("email-input").fill("invalid@example.test")
    page.get_by_test_id("password-input").fill("private-input-value")
    page.get_by_test_id("login-button").click()
    page.get_by_test_id("login-error").wait_for(state="visible")

    report = demo.browser_diagnostics(page, failed=True)

    assert report["final_url"] == f"{demo.BASE_URL}/login"
    assert "Sign in" in report["headings"]
    assert report["login_error"] == "Invalid email or password"
    assert (tmp_path / "failure.png").is_file()
    with ZipFile(tmp_path / "trace.zip") as trace:
        for file in trace.namelist():
            contents = trace.read(file)
            assert b"private-input-value" not in contents
            assert b"private-query-value" not in contents


def test_approved_role_requires_exact_name(page, monkeypatch):
    monkeypatch.setattr("runner.executor.TIMEOUT_MS", 100)
    page.goto(f"{demo.BASE_URL}/login")
    button = page.get_by_test_id("login-button")
    button.evaluate("el => { el.textContent = 'Login elsewhere'; el.onclick = () => el.hidden = true; }")
    provider = mock_provider({"status": "action", "step": {
        "action": "click", "target": {"by": "role", "value": "button", "name": "Login"},
    }}, {"status": "blocked"})

    result = run_agent(
        page=page, base_url=demo.BASE_URL, goal="Log in", provider=provider,
        success_step=demo.SUCCESS_STEP, policy=demo.DEMO_POLICY, secrets={},
        config=AgentConfig(max_steps=1, action_timeout_ms=200),
    )

    assert result.status == "INCONCLUSIVE"
    assert result.actions == []
    assert button.is_visible()
