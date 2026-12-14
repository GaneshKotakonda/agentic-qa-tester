import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from playwright.sync_api import sync_playwright

from evaluation import evaluate
from runner.agent.demo import BASE_URL
from runner.agent.state import AgentRunResult, RunTimings


def test_loads_ten_unique_supported_scenarios():
    scenarios = evaluate.load_scenarios(evaluate.SCENARIOS_PATH)
    assert len({scenario.id for scenario in scenarios}) == 10
    assert {scenario.category for scenario in scenarios} == {"positive", "negative", "known_broken"}


@pytest.mark.parametrize("change", [
    {"start_url": "https://external.invalid/login"},
    {"start_url": "//external.invalid/login"},
    {"start_url": "/login?token=private"},
    {"start_url": "/https://external.invalid"},
    {"success_assertion": {"action": "click", "target": {"by": "test_id", "value": "login-button"}}},
    {"credentials": "unknown"},
    {"allowed_clicks": [["test_id", "delete-account"]]},
    {"expected_outcome": "NOT_PASS"},
])
def test_invalid_scenario_rejected(tmp_path, change):
    item = json.loads(evaluate.SCENARIOS_PATH.read_text())[0]
    path = tmp_path / "invalid.json"
    path.write_text(json.dumps([item | change]))
    with pytest.raises(evaluate.SetupError, match="Invalid scenarios"):
        evaluate.load_scenarios(path)


def test_duplicate_ids_rejected(tmp_path):
    item = json.loads(evaluate.SCENARIOS_PATH.read_text())[0]
    path = tmp_path / "duplicates.json"
    path.write_text(json.dumps([item, item]))
    with pytest.raises(evaluate.SetupError, match="Duplicate scenario IDs"):
        evaluate.load_scenarios(path)


@pytest.fixture
def scenarios():
    return {scenario.id: scenario for scenario in evaluate.load_scenarios(evaluate.SCENARIOS_PATH)}


@pytest.mark.parametrize(("scenario_id", "assertion", "classification"), [
    ("login-valid", "passed", "verified_completion"),
    ("login-invalid-password", "passed", "verified_completion"),
    ("known-broken-mfa", "passed", "false_positive_pass"),
    ("login-valid", "failed", "false_positive_pass"),
    ("login-valid", "unavailable", "inconclusive"),
])
def test_independent_classification(scenarios, scenario_id, assertion, classification):
    assert evaluate.classify(scenarios[scenario_id], "PASS", assertion) == classification
    assert evaluate.classify(scenarios[scenario_id], "INCONCLUSIVE", "passed") == "inconclusive"


@pytest.mark.parametrize("missing", ["QA_LOGIN_PASSWORD", "QA_LOGIN_EMAIL", "GEMINI_API_KEY"])
def test_requires_explicit_credentials(missing):
    values = dict(GEMINI_API_KEY="private-key", QA_LOGIN_EMAIL="private-email", QA_LOGIN_PASSWORD="private-password")
    values.pop(missing)
    with pytest.raises(evaluate.SetupError, match=missing) as error:
        evaluate.load_credentials(values)
    assert "private-" not in str(error.value)


def test_validate_only_needs_no_provider_or_browser(monkeypatch, capsys):
    monkeypatch.setattr(evaluate, "GeminiProvider", Mock(side_effect=AssertionError("provider invoked")))
    monkeypatch.setattr(evaluate, "sync_playwright", Mock(side_effect=AssertionError("browser opened")))
    assert evaluate.main(["--validate-only"]) == 0
    assert "Validated 10 scenarios" in capsys.readouterr().out


def test_metrics_and_report_keep_raw_outcomes_separate(scenarios, tmp_path):
    results = [
        evaluate.RunRecord(scenario_id="login-valid", category="positive", repetition=1,
                           agent_status="PASS", classification="verified_completion", expected_url_matches=False,
                           actions=3, duration_seconds=1.0, requests=1, planning_ms=300, execution_ms=20,
                           token_usage={"total_tokens": 20}),
        evaluate.RunRecord(scenario_id="login-invalid-password", category="negative", repetition=1,
                           agent_status="PASS", classification="verified_completion",
                           actions=3, duration_seconds=2.0, requests=1, planning_ms=500, execution_ms=40),
        evaluate.RunRecord(scenario_id="known-broken-mfa", category="known_broken", repetition=1,
                           agent_status="PASS", classification="false_positive_pass",
                           actions=3, duration_seconds=3.0, requests=2, reason="Known-broken control reported PASS"),
        evaluate.RunRecord(scenario_id="login-valid", category="positive", repetition=2,
                           agent_status="INCONCLUSIVE", classification="inconclusive",
                           actions=1, duration_seconds=2.0, requests=3, reason="Planning error"),
    ]
    report = evaluate.build_report(list(scenarios.values()), results, repeat=2, mode="mocked")
    summary = report["summary"]
    assert summary["status_counts"] == {"PASS": 3, "FAIL": 0, "INCONCLUSIVE": 1}
    assert summary["verified_completion_rate"] == 0.5
    assert summary["false_positive_passes"] == 1
    assert summary["false_positive_rate"] == 0.25
    assert summary["known_broken_false_positive_rate"] == 1.0
    assert summary["expected_url_mismatches"] == 1
    assert summary["average_actions"] == 2.5
    assert summary["average_duration_seconds"] == 2.0
    assert summary["gemini_requests"] == 7
    assert summary["average_requests"] == 1.75
    assert summary["token_usage"] == {"total_tokens": 20}

    destination, markdown = tmp_path / "latest.json", tmp_path / "week2-results.md"
    evaluate.save_report(report, destination, markdown)
    assert json.loads(destination.read_text()) == report
    assert "50.0%" in markdown.read_text()
    assert "Known-broken control reported PASS" in markdown.read_text()


@pytest.fixture
def browser_double():
    browser = Mock()
    browser.new_context.return_value.new_page.return_value.url = BASE_URL + "/dashboard"
    return browser


def test_run_crash_is_sanitized_and_context_closed(monkeypatch, scenarios, browser_double):
    monkeypatch.setattr(evaluate, "run_agent", Mock(side_effect=RuntimeError("credential=private-password")))
    provider = SimpleNamespace(request_count=0)
    record = evaluate.run_scenario(
        browser_double, provider, scenarios["login-valid"], 1,
        evaluate.Credentials("private-key", "private-email", "private-password"),
    )

    assert record.agent_status == "INCONCLUSIVE"
    assert record.classification == "inconclusive"
    assert record.reason == "Runner exception (RuntimeError)"
    assert "private-" not in repr(record)
    browser_double.new_context.return_value.close.assert_called_once_with()


def test_quota_exhaustion_stops_matrix_after_recording_run(monkeypatch, scenarios, browser_double, tmp_path):
    provider = SimpleNamespace(request_count=0, last_error_status=None)

    def rate_limited(**kwargs):
        provider.request_count += 1
        provider.last_error_status = 429
        return AgentRunResult("INCONCLUSIVE", "Planning error: Gemini API HTTP 429 (quota)",
                              0, 0.5, timings=RunTimings(planning_calls=1))

    monkeypatch.setattr(evaluate, "run_agent", rate_limited)
    report = evaluate.evaluate_suite(
        browser_double, provider, list(scenarios.values()), repeat=2, mode="mocked",
        credentials=evaluate.Credentials("offline-key", "offline-email", "offline-password"),
        json_path=tmp_path / "latest.json", markdown_path=tmp_path / "week2-results.md",
    )
    assert report["summary"]["executions"] == 1
    assert report["summary"]["gemini_requests"] == 1
    assert "quota" in report["stop_reason"].lower()
    assert len(json.loads((tmp_path / "latest.json").read_text())["runs"]) == 1


@pytest.mark.parametrize("rename", [False, True])
def test_real_browser_uses_existing_batch_and_recovery(scenarios, rename):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        provider = Mock()
        batch = {
            "status": "action",
            "steps": [
                {"action": "fill", "target": {"by": "test_id", "value": "email-input"}, "value": "{{LOGIN_EMAIL}}"},
                {"action": "fill", "target": {"by": "test_id", "value": "password-input"}, "value": "{{LOGIN_PASSWORD}}"},
                {"action": "click", "target": {"by": "role", "value": "button", "name": "Login"}},
            ],
        }

        def generate(**kwargs):
            if rename:
                browser.contexts[0].pages[0].get_by_test_id("login-button").evaluate(
                    "element => element.textContent = 'Sign In'"
                )
            return json.dumps(batch)

        provider.generate.side_effect = generate
        record = evaluate.run_scenario(
            browser, provider, scenarios["login-valid"], 1,
            evaluate.Credentials("offline-key", "qa@example.test", "demo-password"),
        )
        assert browser.contexts == []

    assert record.classification == "verified_completion"
    assert record.expected_url_matches is True
    assert record.actions == 3
    assert record.requests == provider.generate.call_count == 1
    assert record.local_recoveries == int(rename)


def run_mocked_matrix(json_path, markdown_path):
    scenarios = evaluate.load_scenarios(evaluate.SCENARIOS_PATH)
    by_goal = {scenario.goal: scenario for scenario in scenarios}

    class ScriptedProvider:
        def generate(self, *, system_prompt, user_prompt):
            goal = user_prompt.splitlines()[1]
            scenario = by_goal[goal]
            history = user_prompt.split("Previously executed actions:\n", 1)[1].splitlines()[0]
            options = json.loads(user_prompt.split("Approved interactions on this page:\n", 1)[1].splitlines()[0])
            if scenario.interaction == "none":
                return '{"status":"done"}'
            if history != "[]":
                if scenario.interaction == "login_settings":
                    return json.dumps({"status": "action", "steps": [
                        {"action": "click", "target": options["click"][0]},
                    ]})
                return '{"status":"blocked"}' if scenario.id == "known-broken-mfa" else '{"status":"done"}'

            email = "{{INVALID_EMAIL}}" if "{{INVALID_EMAIL}}" in goal else "{{LOGIN_EMAIL}}"
            password = "{{INVALID_PASSWORD}}" if "{{INVALID_PASSWORD}}" in goal else "{{LOGIN_PASSWORD}}"
            assert [(entry["target"]["value"], entry["values"]) for entry in options["fill"]] == [
                ("email-input", [email]), ("password-input", [password]),
            ]
            assert options["click"] == [{"by": "test_id", "value": "login-button"}]
            assert all(value not in user_prompt for value in ("qa@example.test", "demo-password",
                                                             "evaluation-invalid-password"))
            return json.dumps({"status": "action", "steps": [
                *[{"action": "fill", "target": entry["target"], "value": entry["values"][0]}
                  for entry in options["fill"]],
                {"action": "click", "target": options["click"][0]},
            ]})

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            return evaluate.evaluate_suite(
                browser, ScriptedProvider(), scenarios, repeat=2, mode="mocked",
                credentials=evaluate.Credentials("offline-evaluation-key", "qa@example.test", "demo-password"),
                json_path=json_path, markdown_path=markdown_path,
            )
        finally:
            browser.close()


def test_full_mocked_matrix_with_real_demo(monkeypatch, tmp_path):
    monkeypatch.setattr(evaluate, "RUN_CONFIG", evaluate.AgentConfig(
        max_steps=8, max_api_calls=4, max_duration_seconds=60, action_timeout_ms=400,
    ))
    output, markdown = tmp_path / "latest.json", tmp_path / "week2-results.md"
    report = run_mocked_matrix(output, markdown)
    assert report["summary"]["executions"] == 20
    assert report["summary"]["status_counts"] == {"PASS": 16, "FAIL": 0, "INCONCLUSIVE": 4}
    assert report["summary"]["verified_completions"] == 16
    assert report["summary"]["successful_negative_tests"] == 10
    assert report["summary"]["false_positive_passes"] == 0
    assert report["summary"]["expected_url_mismatches"] == 0
    assert all(run["requests"] == 1 for run in report["runs"] if run["scenario_id"] == "login-valid")
    for text in (output.read_text(), markdown.read_text()):
        assert all(secret not in text for secret in (
            "offline-evaluation-key", "qa@example.test", "demo-password", "evaluation-invalid-password",
        ))


def test_stored_crash_and_provider_diagnostics_omit_secret_payloads(monkeypatch, scenarios, browser_double, tmp_path):
    class StubProvider:
        request_count = 0
        token_usage = {}

    provider = StubProvider()

    def crash(**kwargs):
        provider.request_count += 1
        provider.token_usage = {"total_tokens": 35}
        raise RuntimeError("unexpected payload with private-secret")

    monkeypatch.setattr(evaluate, "run_agent", crash)
    output, markdown = tmp_path / "latest.json", tmp_path / "week2-results.md"
    report = evaluate.evaluate_suite(
        browser_double, provider, [scenarios["login-valid"]], repeat=1, mode="mocked",
        credentials=evaluate.Credentials("private-key", "private-email", "private-secret"),
        json_path=output, markdown_path=markdown,
    )
    assert report["summary"]["gemini_requests"] == 1
    assert report["summary"]["token_usage"] == {"total_tokens": 35}
    assert report["runs"][0]["classification"] == "inconclusive"
    assert "private-" not in output.read_text() + markdown.read_text()


@pytest.mark.parametrize(("http_status", "diagnostic"), [
    (401, "authentication"),
    (403, "permission"),
    (404, "model unavailable"),
])
def test_terminal_gemini_error_stops_evaluation(monkeypatch, scenarios, browser_double, tmp_path,
                                               http_status, diagnostic):
    provider = SimpleNamespace(request_count=0, last_error_status=None)

    def terminal_error(**kwargs):
        provider.request_count += 1
        provider.last_error_status = http_status
        return AgentRunResult("INCONCLUSIVE", f"Planning error: Gemini API HTTP {http_status} (private-details)",
                              0, 0.5, timings=RunTimings(planning_calls=1))

    monkeypatch.setattr(evaluate, "run_agent", terminal_error)
    output, markdown = tmp_path / "latest.json", tmp_path / "week2-results.md"
    report = evaluate.evaluate_suite(
        browser_double, provider, list(scenarios.values()), repeat=2, mode="mocked",
        credentials=evaluate.Credentials("offline-key", "offline-email", "offline-password"),
        json_path=output, markdown_path=markdown,
    )
    assert report["summary"]["executions"] == 1
    assert provider.request_count == 1
    assert diagnostic in report["stop_reason"]
    assert "private-details" not in output.read_text() + markdown.read_text()


def test_policy_diagnostics_survive_report_without_proposed_values(monkeypatch, scenarios, browser_double, tmp_path):
    from runner.agent.state import RunDiagnostics

    diagnostics = RunDiagnostics(
        failure_category="safety_policy", policy_rule="credential_placeholder_required",
        failed_action_index=1, proposed_actions=3, model_response="action",
    )
    monkeypatch.setattr(evaluate, "run_agent", Mock(return_value=AgentRunResult(
        "INCONCLUSIVE", "Safety policy blocked action: credential_placeholder_required",
        0, 0.5, verification="assertion_failed", timings=RunTimings(planning_calls=1),
        diagnostics=diagnostics,
    )))
    browser_double.new_context.return_value.new_page.return_value.url = BASE_URL + "/login?token=private-secret"
    output, markdown = tmp_path / "latest.json", tmp_path / "week2-results.md"
    report = evaluate.evaluate_suite(
        browser_double, SimpleNamespace(), [scenarios["login-valid"]], repeat=1, mode="mocked",
        credentials=evaluate.Credentials("offline-key", "offline-email", "offline-password"),
        json_path=output, markdown_path=markdown,
    )
    run = report["runs"][0]
    assert run["reason"] == "Safety policy blocked (credential_placeholder_required)"
    assert run["failure_category"] == "safety_policy"
    assert run["policy_rule"] == "credential_placeholder_required"
    assert run["failed_action_index"] == 1
    assert run["proposed_actions"] == 3 and run["actions"] == 0
    assert run["model_response"] == "action"
    assert run["verification"] == "assertion_failed"
    assert run["assertion_recheck"] == "not_checked"
    assert run["final_url"] == BASE_URL + "/login"
    assert "private-secret" not in output.read_text() + markdown.read_text()
