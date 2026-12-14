import json
from dataclasses import replace
from unittest.mock import Mock

import pytest

from runner.agent import loop
from runner.agent.demo import BASE_URL, DEMO_POLICY, SUCCESS_STEP
from runner.agent.safety import attach_network_guard
from runner.agent.state import AgentConfig


PASSWORD = "{{LOGIN_PASSWORD}}"
SECRETS = {PASSWORD: "offline-private-value", "{{KEY}}": "offline-private-key"}
BUTTON = {"by": "test_id", "value": "login-button"}
PASSWORD_FIELD = {"by": "test_id", "value": "password-input"}


def action(**step):
    return json.dumps({"status": "action", "step": step})


@pytest.fixture
def agent():
    page = Mock(url=BASE_URL + "/login")
    page.get_by_test_id.return_value.count.return_value = 1
    provider = Mock()
    executor = Mock(return_value=False)
    options = dict(page=page, base_url=BASE_URL, policy=DEMO_POLICY, secrets=SECRETS,
                   goal="Check dashboard", success_step=SUCCESS_STEP, provider=provider,
                   executor=executor, observer=lambda page: {})

    def run(**overrides):
        return loop.run_agent(**(options | overrides))

    return run, page, provider, executor


@pytest.mark.parametrize("step, reason", [
    ({"action": "click", "target": {"by": "test_id", "value": "other"}}, "click_not_approved"),
    ({"action": "click", "target": {"by": "role", "value": "link", "name": "Login"}}, "click_not_approved"),
    ({"action": "fill", "target": BUTTON, "value": PASSWORD}, "fill_not_approved"),
    ({"action": "fill", "target": {"by": "label", "value": "Email"}, "value": PASSWORD}, "credential_target_not_approved"),
    ({"action": "fill", "target": PASSWORD_FIELD, "value": "{{KEY}}"}, "credential_target_not_approved"),
    ({"action": "fill", "target": PASSWORD_FIELD, "value": "guess"}, "credential_placeholder_required"),
    ({"action": "fill", "target": PASSWORD_FIELD, "value": SECRETS[PASSWORD]}, "raw_credential_proposal"),
    ({"action": "goto", "path": "/https://external.invalid/"}, "cross_origin_navigation"),
    ({"action": "goto", "path": "/\\external.invalid/"}, "unsafe_navigation"),
    ({"action": "goto", "path": "//external.invalid/"}, "AgentProposal validation failed"),
    ({"action": "click", "target": {"by": "test_id", "value": "delete_account"}}, "destructive_action"),
    ({"action": "goto", "path": "/remove-account"}, "destructive_action"),
    ({"action": "run_script"}, "AgentProposal validation failed"),
])
def test_proposal_blocked_before_execution(agent, step, reason):
    run, _, provider, executor = agent
    provider.generate.return_value = action(**step)
    policy = replace(DEMO_POLICY, allowed_clicks=DEMO_POLICY.allowed_clicks | {("test_id", "delete_account")})
    result = run(policy=policy)
    assert result.status == "INCONCLUSIVE"
    assert reason in result.reason
    assert result.actions == []
    assert [call.args[1]["action"] for call in executor.call_args_list] == ["assert_visible"]


def test_secret_only_reaches_authorized_fill(agent):
    run, _, provider, executor = agent
    provider.generate.side_effect = [
        action(action="fill", target=PASSWORD_FIELD, value=PASSWORD),
        '{"status":"blocked"}',
    ]
    result = run(goal=f"Use {PASSWORD} for {SECRETS[PASSWORD]}",
                 observer=lambda page: {SECRETS["{{KEY}}"]: [SECRETS[PASSWORD]]})
    prompts = str(provider.generate.call_args_list)
    assert "fill: test_id=password-input" in prompts
    assert PASSWORD in prompts and "[REDACTED]" in prompts
    assert all(secret not in prompts + str(result) for secret in SECRETS.values())
    fills = [call.args[1] for call in executor.call_args_list if call.args[1]["action"] == "fill"]
    assert fills == [{"action": "fill", "target": PASSWORD_FIELD, "value": SECRETS[PASSWORD]}]


@pytest.mark.parametrize("url", ["https://external.invalid", "about:blank", "http://[bad"])
@pytest.mark.parametrize("when", ["initial", "planning", "execution"])
def test_origin_checked_before_trusting_page(agent, url, when):
    run, page, provider, executor = agent

    def generate(**kwargs):
        if when == "planning":
            page.url = url
        return action(action="click", target=BUTTON)

    def execute(page, step, base_url):
        if step["action"] == "click":
            page.url = url
        return False

    if when == "initial":
        page.url = url
    provider.generate.side_effect = generate
    executor.side_effect = execute
    result = run()
    assert result.status == "INCONCLUSIVE"
    assert "destination" in result.reason or "origin" in result.reason
    assert result.steps_executed == int(when == "execution")
    assert provider.generate.call_count == int(when != "initial")
    assert executor.call_count == {"initial": 0, "planning": 1, "execution": 2}[when]


@pytest.mark.parametrize("when", ["initial", "observing", "planning"])
def test_cancellation_stops_further_work(agent, when):
    run, _, provider, executor = agent
    stopped = when == "initial"

    def observe(page):
        nonlocal stopped
        stopped = when == "observing"
        return {}

    def generate(**kwargs):
        nonlocal stopped
        stopped = True
        return action(action="click", target=BUTTON)

    provider.generate.side_effect = generate
    result = run(observer=observe, cancelled=lambda: stopped)
    assert result.status == "INCONCLUSIVE" and "cancelled" in result.reason
    assert executor.call_count == int(when != "initial")
    assert provider.generate.call_count == int(when == "planning")


def test_deadline_during_planning(agent, monkeypatch):
    run, _, provider, executor = agent
    clock = Mock(return_value=0)
    monkeypatch.setattr(loop, "time", Mock(perf_counter=clock))

    def generate(**kwargs):
        clock.return_value = 2
        return action(action="click", target=BUTTON)

    provider.generate.side_effect = generate
    result = run(config=AgentConfig(max_duration_seconds=1))
    assert result.status == "INCONCLUSIVE" and "time limit" in result.reason
    assert executor.call_count == 1 and result.steps_executed == 0


def test_step_limit(agent):
    run, _, provider, _ = agent
    provider.generate.return_value = action(action="click", target=BUTTON)
    result = run(config=AgentConfig(max_steps=2))
    assert result.status == "INCONCLUSIVE" and "Maximum" in result.reason
    assert result.steps_executed == provider.generate.call_count == 2


@pytest.mark.parametrize("url, allowed", [
    (BASE_URL + "/login", True), ("http://localhost:5174/script", False), ("file:///tmp/page", False),
])
def test_context_guard_restricts_requests(url, allowed):
    context, route = Mock(), Mock()
    attach_network_guard(context, DEMO_POLICY)
    pattern, intercept = context.route.call_args.args
    assert pattern == "**/*"
    route.request.url = url
    route.fetch.return_value.status = 200
    intercept(route)
    assert route.fetch.called is allowed
    assert route.fulfill.called is allowed
    assert route.abort.called is not allowed


def test_managed_context_guard_does_not_follow_redirect_chain():
    context, route = Mock(), Mock()
    attach_network_guard(context, DEMO_POLICY)
    route.request.url = BASE_URL + "/login"
    route.fetch.return_value.status = 302

    _, intercept = context.route.call_args.args
    intercept(route)

    assert route.fetch.call_args.kwargs["max_redirects"] == 0
    route.abort.assert_called_once_with()
    assert not route.fulfill.called
    assert not route.continue_.called


def test_planner_supplies_exact_visible_policy_bindings(agent):
    run, _, provider, _ = agent
    provider.generate.return_value = '{"status":"blocked"}'
    result = run(observer=lambda page: {
        "inputs": [
            {"test_id": "password-input", "label": "Password", "type": "password"},
            {"test_id": "unknown-field", "label": "Unknown"},
        ],
        "buttons": [{"test_id": "login-button", "name": "Login"}],
    })

    assert result.status == "INCONCLUSIVE"
    prompt = provider.generate.call_args.kwargs["user_prompt"]
    line = prompt.split("Approved interactions on this page:\n", 1)[1].splitlines()[0]
    choices = json.loads(line)
    assert choices["fill"] == [{
        "target": {"by": "test_id", "value": "password-input"},
        "values": [PASSWORD],
    }]
    assert choices["click"] == [{"by": "test_id", "value": "login-button"}]
    assert all(secret not in prompt for secret in SECRETS.values())


def test_rejected_literal_fill_records_rule_and_batch_index(agent):
    run, _, provider, executor = agent
    candidate = {
        "status": "action",
        "steps": [
            {"action": "fill", "target": PASSWORD_FIELD, "value": "<PASSWORD>"},
            {"action": "click", "target": BUTTON},
        ],
    }
    provider.generate.return_value = json.dumps(candidate)
    result = run()

    assert result.status == "INCONCLUSIVE"
    assert result.diagnostics.failure_category == "safety_policy"
    assert result.diagnostics.policy_rule == "credential_placeholder_required"
    assert result.diagnostics.failed_action_index == 1
    assert result.diagnostics.proposed_actions == 2
    assert result.diagnostics.model_response == "action"
    assert result.diagnostics.locator_status == "not_checked"
    assert result.steps_executed == 0
    assert "<PASSWORD>" not in repr(result)
    assert [call.args[1]["action"] for call in executor.call_args_list] == ["assert_visible"]


@pytest.mark.parametrize(("reply", "category", "response", "proposed", "index"), [
    ("private malformed input", "invalid_proposal", "invalid", 0, None),
    ('{"status":"done"}', "verification", "done", 0, None),
    (action(action="click", target={"by": "test_id", "value": "other-button"}),
     "safety_policy", "action", 1, 1),
])
def test_distinguishes_proposal_failures_from_verification(agent, reply, category, response, proposed, index):
    run, _, provider, _ = agent
    provider.generate.return_value = reply

    result = run()

    assert result.status == "INCONCLUSIVE"
    assert result.diagnostics.failure_category == category
    assert result.diagnostics.model_response == response
    assert result.diagnostics.proposed_actions == proposed
    assert result.diagnostics.failed_action_index == index
    assert result.steps_executed == 0
    assert "private malformed input" not in repr(result)


def test_observation_has_its_own_timeout_after_fast_assertion(agent):
    from playwright.sync_api import TimeoutError

    run, page, provider, _ = agent
    timeout_ms = None

    def set_default_timeout(value):
        nonlocal timeout_ms
        timeout_ms = value

    def observe(page):
        if timeout_ms < 250:
            raise TimeoutError("the intermediate assertion timeout leaked into observation")
        return {}

    page.set_default_timeout.side_effect = set_default_timeout
    provider.generate.return_value = '{"status":"blocked"}'

    result = run(config=AgentConfig(action_timeout_ms=500), observer=observe)

    assert result.diagnostics.model_response == "blocked"
    assert provider.generate.call_count == 1
