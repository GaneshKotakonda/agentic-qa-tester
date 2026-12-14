import json
from unittest.mock import Mock

import pytest
from playwright.sync_api import TimeoutError

from runner.agent import loop
from runner.agent.demo import BASE_URL, DEMO_POLICY, SUCCESS_STEP
from runner.agent.state import AgentConfig


def fill(field, value):
    return {"action": "fill", "target": {"by": "test_id", "value": field}, "value": value}


EMAIL = fill("email-input", "{{LOGIN_EMAIL}}")
PASSWORD = fill("password-input", "{{LOGIN_PASSWORD}}")
CLICK = {"action": "click", "target": {"by": "test_id", "value": "login-button"}}
LOGIN_BATCH = {"status": "action", "steps": [EMAIL, PASSWORD, CLICK]}
DONE = {"status": "done"}


@pytest.fixture
def agent():
    page = Mock(url=BASE_URL + "/login")
    locator = page.get_by_test_id.return_value
    locator.count.return_value = 1
    attempted = []
    observation = {
        "inputs": [{"test_id": "email-input"}, {"test_id": "password-input"}],
        "buttons": [{"test_id": "login-button"}],
    }
    provider = Mock()
    secrets = {"{{LOGIN_EMAIL}}": "offline-private-email", "{{LOGIN_PASSWORD}}": "offline-private-password"}

    def execute(page, step, base_url):
        if step["action"] == "assert_visible":
            return page.url == BASE_URL + "/dashboard"
        attempted.append(step)

    executor = Mock(side_effect=execute)

    def run(*proposals, **overrides):
        provider.generate.side_effect = [json.dumps(item) for item in proposals]
        options = dict(page=page, base_url=BASE_URL, goal="Validate successful sign-in",
                       success_step=SUCCESS_STEP, provider=provider, policy=DEMO_POLICY, secrets=secrets,
                       executor=executor, observer=lambda page: observation)
        return loop.run_agent(**(options | overrides))

    return run, page, executor, provider, observation, attempted


def test_login_batch_verified_with_one_request(agent):
    run, page, executor, provider, _, attempted = agent
    execute = executor.side_effect

    def login(page, step, base_url):
        if step["action"] == "click":
            page.url = BASE_URL + "/dashboard"
        return execute(page, step, base_url)

    executor.side_effect = login
    result = run(LOGIN_BATCH)
    assert result.status == "PASS" and result.verification == "passed"
    assert [step["action"] for step in attempted] == ["fill", "fill", "click"]
    assert [step["value"] for step in attempted[:2]] == ["offline-private-email", "offline-private-password"]
    assert provider.generate.call_count == 1


@pytest.mark.parametrize("step, reason", [
    (fill("unapproved", "sample"), "fill_not_approved"),
    (fill("password-input", "{{LOGIN_EMAIL}}"), "credential_target_not_approved"),
])
def test_unauthorized_second_action_stops_batch(agent, step, reason):
    run, _, _, _, _, attempted = agent
    result = run({"status": "action", "steps": [EMAIL, step, CLICK]})
    assert result.status == "INCONCLUSIVE" and reason in result.reason
    assert len(attempted) == 1


@pytest.mark.parametrize("change", ["url", "document", "observation", "ambiguous"])
def test_stale_batch_is_discarded_after_first_fill(agent, change):
    run, page, executor, provider, observation, attempted = agent
    page.evaluate.return_value = 1
    execute = executor.side_effect

    def change_page(page, step, base_url):
        if step["action"] == "fill":
            if change == "url":
                page.url = BASE_URL + "/other"
            elif change == "document":
                page.evaluate.return_value = 2
            elif change == "observation":
                observation["inputs"].pop()
            elif change == "ambiguous":
                page.get_by_test_id.return_value.count.return_value = 2
        return execute(page, step, base_url)

    executor.side_effect = change_page
    result = run(LOGIN_BATCH, DONE)
    assert result.status == "INCONCLUSIVE"
    assert len(attempted) == 1
    assert provider.generate.call_count == 2


def test_unobserved_control_does_not_execute(agent):
    run, _, _, _, observation, attempted = agent
    observation["inputs"].pop()
    result = run(LOGIN_BATCH)
    assert result.status == "INCONCLUSIVE"
    assert len(attempted) == 1


@pytest.mark.parametrize("observed", [True, False])
def test_final_goto_requires_observed_destination(agent, observed):
    run, page, executor, provider, observation, attempted = agent
    execute = executor.side_effect

    def navigate(page, step, base_url):
        if step["action"] == "goto":
            page.url = BASE_URL + step["path"]
        return execute(page, step, base_url)

    executor.side_effect = navigate
    if observed:
        observation["links"] = [{"href": "/next", "name": "Next"}]

    result = run(
        {"status": "action", "steps": [EMAIL, {"action": "goto", "path": "/next"}]},
        DONE,
        observer=lambda page: {**observation, "url": page.url},
    )

    assert result.status == "INCONCLUSIVE"
    assert [step["action"] for step in attempted] == (["fill", "goto"] if observed else ["fill"])
    assert provider.generate.call_count == (2 if observed else 1)
    if observed:
        assert json.dumps(BASE_URL + "/next") in provider.generate.call_args.kwargs["user_prompt"]


@pytest.mark.parametrize("interrupt", ["cancel", "deadline", "browser_timeout"])
def test_batch_interrupts_before_click(agent, interrupt, monkeypatch):
    run, _, executor, _, _, attempted = agent
    clock = Mock(return_value=0)
    monkeypatch.setattr(loop.time, "perf_counter", clock)
    stopped = False
    execute = executor.side_effect

    def interrupt_second_fill(page, step, base_url):
        nonlocal stopped
        result = execute(page, step, base_url)
        if step.get("target") == PASSWORD["target"]:
            if interrupt == "cancel":
                stopped = True
            elif interrupt == "deadline":
                clock.return_value = 2
            else:
                raise TimeoutError("offline-private-password")
        return result

    executor.side_effect = interrupt_second_fill
    result = run(LOGIN_BATCH, config=AgentConfig(max_duration_seconds=1), cancelled=lambda: stopped)
    assert [step["action"] for step in attempted] == ["fill", "fill"]
    assert result.steps_executed == 2
    assert result.status == ("FAIL" if interrupt == "browser_timeout" else "INCONCLUSIVE")
    assert "offline-private-password" not in result.reason


def test_batch_shares_global_step_budget(agent):
    run, _, _, provider, _, attempted = agent
    result = run({"status": "action", "step": EMAIL}, LOGIN_BATCH, config=AgentConfig(max_steps=2))
    assert result.status == "INCONCLUSIVE" and "Maximum" in result.reason
    assert result.steps_executed == len(attempted) == 2
    assert provider.generate.call_count == 2


def test_configured_batch_limit_rejects_oversized_response(agent):
    run, _, _, provider, _, attempted = agent
    result = run(LOGIN_BATCH, config=AgentConfig(max_batch_size=2))
    assert result.status == "INCONCLUSIVE" and attempted == []
    assert "at most 2" in provider.generate.call_args.kwargs["user_prompt"]


def test_batch_history_and_timings_omit_credentials(agent, caplog):
    caplog.set_level("INFO", logger="runner.agent")
    run, _, _, provider, _, _ = agent
    result = run(LOGIN_BATCH, DONE)
    assert result.status == "INCONCLUSIVE"
    assert "fill: test_id=email-input" in provider.generate.call_args.kwargs["user_prompt"]
    for text in (str(provider.generate.call_args_list), caplog.text, str(result)):
        assert "offline-private-email" not in text and "offline-private-password" not in text
    assert "planning_ms=" in caplog.text and "execution_ms=" in caplog.text
    assert result.timings.planning_calls == 2
