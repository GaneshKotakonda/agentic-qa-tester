import json
from dataclasses import replace
from unittest.mock import Mock

import pytest
from playwright.sync_api import TimeoutError, sync_playwright

from runner.agent import demo, loop
from runner.agent.safety import attach_network_guard
from runner.agent.state import AgentConfig


CLICK = {"action": "click", "target": {"by": "role", "value": "button", "name": "Login"}}
ID_CLICK = {"action": "click", "target": {"by": "test_id", "value": "login-button"}}
EMAIL = {"action": "fill", "target": {"by": "test_id", "value": "email-input"}, "value": "{{LOGIN_EMAIL}}"}
PASSWORD = {"action": "fill", "target": {"by": "test_id", "value": "password-input"}, "value": "{{LOGIN_PASSWORD}}"}


def proposal(*steps):
    return json.dumps({"status": "action", "steps": steps})


@pytest.fixture
def login_page():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        context = browser.new_context(service_workers="block", accept_downloads=False)
        attach_network_guard(context, demo.DEMO_POLICY)
        page = context.new_page()
        page.goto(f"{demo.BASE_URL}/login")
        yield page
        browser.close()


@pytest.mark.parametrize("change", ["none", "rename", "duplicate"])
def test_login_batch_with_optional_button_change(login_page, change):
    button = login_page.get_by_test_id("login-button")

    def generate(**kwargs):
        if change == "rename":
            button.evaluate("el => el.textContent = 'Sign In'")
        if change == "duplicate":
            button.evaluate("el => { const copy = el.cloneNode(true); el.after(copy); }")
        return proposal(EMAIL, PASSWORD, CLICK)

    provider = Mock(generate=Mock(side_effect=generate))
    result = loop.run_agent(
        page=login_page, base_url=demo.BASE_URL, goal="Sign in using the configured placeholders",
        policy=demo.DEMO_POLICY, provider=provider, success_step=demo.SUCCESS_STEP,
        secrets={"{{LOGIN_EMAIL}}": "qa@example.test", "{{LOGIN_PASSWORD}}": "demo-password"},
        config=AgentConfig(action_timeout_ms=500),
    )

    if change == "duplicate":
        assert result.status == "INCONCLUSIVE"
        assert login_page.url.endswith("/login")
        assert all(action.action != "click" for action in result.actions)
    else:
        assert result.status == "PASS" and result.verification == "passed"
        assert login_page.url.endswith("/dashboard")
        assert result.steps_executed == 3
        assert result.timings.local_recoveries == int(change == "rename")
        assert result.timings.local_recovery_attempts == int(change == "rename")
        assert result.timings.replanning_attempts == 0
        assert provider.generate.call_count == 1


@pytest.fixture
def recovery_run():
    page = Mock(url=f"{demo.BASE_URL}/login")
    page.get_by_role.return_value.count.return_value = 0
    page.get_by_test_id.return_value.count.return_value = 0
    snapshots = [{"buttons": [{"name": "Login", "test_id": "login-button"}]}]
    provider = Mock()
    attempted = []
    secrets = {"{{LOGIN_PASSWORD}}": "private-recovery-value"}

    def execute(page, step, base_url):
        if step["action"] == "assert_visible":
            return False
        attempted.append(step)

    executor = Mock(side_effect=execute)

    def run(first=proposal(CLICK), second=proposal(ID_CLICK), **overrides):
        def generate(**kwargs):
            if provider.generate.call_count == 1:
                return first
            return second

        provider.generate.side_effect = generate
        options = dict(page=page, base_url=demo.BASE_URL, goal="Sign in using the configured placeholders",
                       policy=demo.DEMO_POLICY, provider=provider, success_step=demo.SUCCESS_STEP,
                       secrets=secrets, observer=lambda page: snapshots[-1], executor=executor)
        return loop.run_agent(**(options | overrides))

    return run, page, provider, snapshots, attempted, executor


def test_approved_alternative_executes_without_replanning(recovery_run):
    run, page, provider, _, attempted, _ = recovery_run
    page.get_by_test_id.return_value.count.return_value = 1

    result = run(config=AgentConfig(max_steps=1))

    assert attempted == [ID_CLICK]
    assert provider.generate.call_count == 1
    assert result.timings.local_recoveries == 1
    assert result.status == "INCONCLUSIVE"  # Success still requires the independent assertion.


@pytest.mark.parametrize("second", [proposal(ID_CLICK), "invalid JSON", proposal(
    {"action": "click", "target": {"by": "test_id", "value": "unapproved"}}
)])
def test_exhausted_or_unsafe_replan_stops(recovery_run, second, caplog):
    caplog.set_level("INFO", logger="runner.agent")
    run, _, provider, snapshots, attempted, _ = recovery_run
    snapshots[0]["alerts"] = ["private-recovery-value"]

    result = run(second=second)

    assert result.status == "INCONCLUSIVE"
    assert attempted == []
    assert result.timings.replanning_attempts == 1
    assert provider.generate.call_count == 2
    assert "could not be resolved" in provider.generate.call_args.kwargs["user_prompt"]
    assert "private-recovery-value" not in str(provider.generate.call_args_list) + caplog.text + str(result)


def test_original_policy_rejection_cannot_trigger_recovery(recovery_run):
    run, page, provider, _, attempted, _ = recovery_run
    page.get_by_test_id.return_value.count.return_value = 1
    policy = replace(demo.DEMO_POLICY, allowed_clicks=frozenset({("test_id", "login-button")}))

    result = run(policy=policy)

    assert result.status == "INCONCLUSIVE" and "click_not_approved" in result.reason
    assert attempted == [] and provider.generate.call_count == 1
    assert result.timings.local_recovery_attempts == 0


def test_uncertain_click_is_never_retried(recovery_run):
    run, page, provider, _, attempted, executor = recovery_run
    page.get_by_role.return_value.count.return_value = 1
    execute = executor.side_effect

    def click_then_timeout(page, step, base_url):
        if step["action"] == "assert_visible":
            return page.url.endswith("/dashboard")
        result = execute(page, step, base_url)
        if step["action"] == "click":
            page.url = f"{demo.BASE_URL}/dashboard"
            raise TimeoutError("private-recovery-value")
        return result

    executor.side_effect = click_then_timeout
    result = run()

    assert result.status == "INCONCLUSIVE"
    assert attempted == [CLICK] and provider.generate.call_count == 1
    assert result.timings.local_recovery_attempts == result.timings.replanning_attempts == 0


@pytest.mark.parametrize("limit", ["cancellation", "deadline", "api"])
def test_recovery_respects_run_limits(recovery_run, limit, monkeypatch):
    run, page, provider, _, attempted, _ = recovery_run
    stopped = False
    clock = Mock(return_value=0)
    monkeypatch.setattr(loop, "time", Mock(perf_counter=clock))

    def probe():
        nonlocal stopped
        if limit == "cancellation":
            stopped = True
        if limit == "deadline":
            clock.return_value = 2
        return 0

    page.get_by_test_id.return_value.count.side_effect = probe
    result = run(
        config=AgentConfig(max_api_calls=1, max_duration_seconds=1),
        cancelled=lambda: stopped,
    )

    assert result.status == "INCONCLUSIVE"
    assert attempted == [] and provider.generate.call_count == 1
    assert result.timings.replanning_attempts == 0
    assert {"cancellation": "cancelled", "deadline": "time limit", "api": "API call limit"}[limit] in result.reason


def test_replan_uses_new_observation_without_replaying_completed_fill(recovery_run):
    run, page, provider, snapshots, attempted, executor = recovery_run
    snapshots[0]["inputs"] = [{"test_id": "email-input"}]
    def execute(page, step, base_url):
        if step["action"] == "assert_visible":
            return page.url.endswith("/dashboard")
        attempted.append(step)
        if step["action"] == "fill":
            page.get_by_test_id.return_value.count.return_value = 0
        if step["action"] == "click":
            page.url = f"{demo.BASE_URL}/dashboard"

    # The first fresh recovery observation sees the UI update after local probing.
    def observe(page):
        observation = snapshots[0]
        if len(attempted) == 1 and page.get_by_test_id.return_value.count.call_count >= 2:
            page.get_by_test_id.return_value.count.return_value = 1
            return observation | {"headings": ["Use the form"]}
        return observation

    page.get_by_test_id.return_value.count.return_value = 1
    executor.side_effect = execute
    result = run(first=proposal(EMAIL, CLICK), observer=observe,
                 secrets={"{{LOGIN_EMAIL}}": "private-recovery-email"})

    assert result.status == "PASS", result.reason
    assert [step["action"] for step in attempted] == ["fill", "click"]
    assert result.timings.replanning_attempts == 1
    assert provider.generate.call_count == 2
    recovery_prompt = provider.generate.call_args.kwargs["user_prompt"]
    assert "fill: test_id=email-input" in recovery_prompt and "Use the form" in recovery_prompt
    assert "private-recovery-email" not in str(provider.generate.call_args_list)


def test_replan_cannot_choose_arbitrarily_between_ambiguous_controls(recovery_run):
    run, page, provider, snapshots, attempted, _ = recovery_run
    snapshots[0]["buttons"].append({"name": "Login", "test_id": "another-button"})
    page.get_by_role.return_value.count.return_value = 2
    page.get_by_test_id.return_value.count.return_value = 1

    result = run()

    assert result.status == "INCONCLUSIVE"
    assert attempted == [] and provider.generate.call_count == 2


@pytest.mark.parametrize("approved", [True, False])
def test_label_fallback_enforces_credential_target_binding(recovery_run, approved):
    run, page, provider, snapshots, attempted, _ = recovery_run
    snapshots[0]["inputs"] = [{"label": "Password", "type": "password", "test_id": "password-input"}]
    page.get_by_label.return_value.count.return_value = 1
    policy = demo.DEMO_POLICY
    if not approved:
        policy = replace(policy, secret_targets={
            "{{LOGIN_PASSWORD}}": frozenset({("test_id", "password-input")}),
        })

    # Remove the stable ID from the fresh observation, leaving the same unique label.
    def observe(page):
        if provider.generate.call_count:
            return snapshots[0] | {"inputs": [{"label": "Password", "type": "password"}]}
        return snapshots[0]

    result = run(first=proposal(PASSWORD), policy=policy, observer=observe,
                 config=AgentConfig(max_steps=1))

    assert result.status == "INCONCLUSIVE"
    assert provider.generate.call_count == 1
    if approved:
        assert attempted == [{
            "action": "fill", "target": {"by": "label", "value": "Password"}, "value": "private-recovery-value",
        }]
        assert result.timings.local_recoveries == 1
    else:
        assert attempted == []
        assert "credential_target_not_approved" in result.reason


def test_local_alias_must_resolve_to_the_correlated_control(login_page):
    button = login_page.get_by_test_id("login-button")
    policy = replace(
        demo.DEMO_POLICY,
        allowed_clicks=demo.DEMO_POLICY.allowed_clicks | {("role", "button", "Continue")},
    )

    login_page.locator("main").evaluate("""el => {
        el.insertAdjacentHTML('beforeend', `
            <span id="actual-login-name">Sign In</span>
            <span id="other-button-name">Continue</span>
            <button id="other-recovery-button" aria-labelledby="other-button-name">Other button</button>
        `);
    }""")

    def generate(**kwargs):
        button.evaluate("""el => {
            el.textContent = 'Continue';
            el.setAttribute('aria-labelledby', 'actual-login-name');
        }""")
        return proposal(EMAIL, PASSWORD, CLICK)

    provider = Mock(generate=Mock(side_effect=generate))
    result = loop.run_agent(
        page=login_page, base_url=demo.BASE_URL, goal="Sign in using the configured placeholders",
        policy=policy, provider=provider, success_step=demo.SUCCESS_STEP,
        secrets={"{{LOGIN_EMAIL}}": "qa@example.test", "{{LOGIN_PASSWORD}}": "demo-password"},
        config=AgentConfig(action_timeout_ms=500, max_api_calls=1),
    )

    assert result.status == "PASS", result.reason
    assert result.timings.local_recoveries == 1
