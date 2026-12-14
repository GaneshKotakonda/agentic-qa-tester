"""Run the guarded browser agent against labeled demo scenarios."""

import argparse
import json
import os
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from statistics import mean
from tempfile import NamedTemporaryFile
from time import perf_counter
from typing import Annotated, Literal

from playwright.sync_api import Error as PlaywrightError, TimeoutError as PlaywrightTimeoutError, sync_playwright
from pydantic import Field, TypeAdapter, ValidationError, model_validator

from runner.agent.demo import BASE_URL, DEMO_POLICY
from runner.agent.loop import run_agent
from runner.agent.provider import GeminiProvider
from runner.agent.safety import SafetyViolation, attach_network_guard, get_origin
from runner.agent.state import AgentConfig, RunDiagnostics, RunStatus, RunTimings
from runner.executor import execute_step
from runner.models import Step, StrictModel
from runner.observation import safe_url


EVALUATION_DIR = Path(__file__).resolve().parent
SCENARIOS_PATH = EVALUATION_DIR / "scenarios.json"
JSON_PATH = EVALUATION_DIR / "results" / "latest.json"
MARKDOWN_PATH = EVALUATION_DIR.parent / "docs" / "week2-results.md"
DEMO_PATHS = ("/login", "/dashboard", "/settings")
DemoPath = Literal["/login", "/dashboard", "/settings"]
Category = Literal["positive", "negative", "known_broken"]
Classification = Literal["verified_completion", "false_positive_pass", "failed", "inconclusive"]
AssertionResult = Literal["passed", "failed", "unavailable", "not_checked"]
Mode = Literal["live", "mocked"]
RUN_CONFIG = AgentConfig(max_steps=8, max_duration_seconds=60, action_timeout_ms=5000, max_api_calls=4)
TERMINAL_GEMINI_ERRORS = {
    401: "Gemini authentication failed",
    403: "Gemini permission denied",
    404: "Gemini model unavailable",
    429: "Gemini quota or rate limit reached",
}


class SetupError(ValueError):
    """A CLI setup error safe for progress output."""


class Scenario(StrictModel):
    id: Annotated[str, Field(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$", max_length=80)]
    category: Category
    start_url: DemoPath
    goal: Annotated[str, Field(min_length=1, max_length=600)]
    success_assertion: Step
    expected_final_url: DemoPath
    expected_outcome: Literal["PASS", "NOT_PASS"]
    credentials: Literal["valid", "invalid_email", "invalid_password", "invalid_both", "none"]
    interaction: Literal["login", "login_settings", "none"]
    ground_truth: Annotated[str, Field(min_length=1, max_length=600)]

    @model_validator(mode="after")
    def check_scenario(self):
        if not self.goal.strip() or not self.ground_truth.strip():
            raise ValueError("Goals and ground truth must contain text")
        if (self.category == "known_broken") != (self.expected_outcome == "NOT_PASS"):
            raise ValueError("Only known-broken controls expect NOT_PASS")
        if (self.credentials == "none") != (self.interaction == "none"):
            raise ValueError("Credential profiles require login permission")

        assertion = self.success_assertion
        if assertion.action == "wait_for_url":
            if assertion.path not in DEMO_PATHS:
                raise ValueError("URL assertions must name a demo route")
        elif assertion.action in {"assert_visible", "assert_text"}:
            if assertion.target.by != "test_id":
                raise ValueError("Element assertions must name an exact test ID")
            if assertion.action == "assert_text" and assertion.assertion.mode != "exact":
                raise ValueError("Text assertions must use exact mode")
        else:
            raise ValueError("Success must be a verification action")
        return self


def load_scenarios(path: Path) -> list[Scenario]:
    adapter = TypeAdapter(Annotated[list[Scenario], Field(min_length=1)])
    try:
        scenarios = adapter.validate_json(path.read_bytes(), strict=True)
    except (OSError, ValidationError):
        raise SetupError("Invalid scenarios. Check the scenario file and schema.") from None
    if len({scenario.id for scenario in scenarios}) != len(scenarios):
        raise SetupError("Duplicate scenario IDs")
    return scenarios


@dataclass(frozen=True, repr=False)
class Credentials:
    api_key: str
    email: str
    password: str


def load_credentials(environ: Mapping[str, str]) -> Credentials:
    required = ("GEMINI_API_KEY", "QA_LOGIN_EMAIL", "QA_LOGIN_PASSWORD")
    missing = [name for name in required if not environ.get(name, "").strip()]
    if missing:
        raise SetupError("Set the required environment variables " + ", ".join(missing))
    return Credentials(*(environ[name] for name in required))


def scenario_security(scenario: Scenario, credentials: Credentials):
    secrets = {
        "{{GEMINI_API_KEY}}": credentials.api_key,
        "{{REDACT_EMAIL}}": credentials.email,
        "{{REDACT_PASSWORD}}": credentials.password,
    }
    if scenario.interaction == "none":
        return replace(DEMO_POLICY, allowed_clicks=frozenset(), allowed_fills=frozenset(), secret_targets={}), secrets

    invalid_email = scenario.credentials in {"invalid_email", "invalid_both"}
    invalid_password = scenario.credentials in {"invalid_password", "invalid_both"}
    email = "unknown-evaluation@example.invalid"
    password = "evaluation-invalid-password"
    if email == credentials.email:
        email = "different-evaluation@example.invalid"
    if password == credentials.password:
        password = "evaluation-alternate-invalid-password"
    email_placeholder = "{{INVALID_EMAIL}}" if invalid_email else "{{LOGIN_EMAIL}}"
    password_placeholder = "{{INVALID_PASSWORD}}" if invalid_password else "{{LOGIN_PASSWORD}}"
    secrets[email_placeholder] = email if invalid_email else credentials.email
    secrets[password_placeholder] = password if invalid_password else credentials.password
    clicks = DEMO_POLICY.allowed_clicks
    if scenario.interaction == "login_settings":
        clicks = clicks | {("test_id", "settings-link"), ("role", "link", "Settings")}
    return replace(
        DEMO_POLICY, allowed_clicks=clicks, secret_targets={
            email_placeholder: DEMO_POLICY.secret_targets["{{LOGIN_EMAIL}}"],
            password_placeholder: DEMO_POLICY.secret_targets["{{LOGIN_PASSWORD}}"],
        },
    ), secrets


@dataclass
class RunRecord:
    scenario_id: str
    category: Category
    repetition: int
    agent_status: RunStatus
    classification: Classification
    assertion_recheck: AssertionResult = "not_checked"
    verification: str = "not_run"
    final_url: str | None = None
    final_path: DemoPath | None = None
    expected_url_matches: bool | None = None
    proposed_actions: int = 0
    actions: int = 0
    duration_seconds: float = 0.0
    requests: int = 0
    planning_ms: float = 0.0
    execution_ms: float = 0.0
    verification_ms: float = 0.0
    local_recovery_attempts: int = 0
    local_recoveries: int = 0
    replanning_attempts: int = 0
    recovery_ms: float = 0.0
    token_usage: dict[str, int] | None = None
    reason: str | None = None
    failure_category: str | None = None
    policy_rule: str | None = None
    failed_action_index: int | None = None
    model_response: str = "not_requested"
    locator_status: str = "not_checked"
    recovery_attempted: bool = False


def classify(scenario: Scenario, status: RunStatus, assertion: AssertionResult) -> Classification:
    if status == "FAIL":
        return "failed"
    if status != "PASS":
        return "inconclusive"
    if scenario.expected_outcome == "NOT_PASS" or assertion == "failed":
        return "false_positive_pass"
    if assertion == "passed":
        return "verified_completion"
    return "inconclusive"


def safe_reason(reason: str) -> str:
    for status, category in TERMINAL_GEMINI_ERRORS.items():
        if reason.startswith(f"Planning error: Gemini API HTTP {status} "):
            return category
    if reason.startswith("Planning error: Gemini API HTTP 400 (authentication failed"):
        return TERMINAL_GEMINI_ERRORS[401]
    # Keep diagnostic categories while discarding exception and provider payloads.
    for prefix in (
        "Planning error: Playwright timed out while observing the page",
        "Planning error: Provider returned invalid JSON", "Planning error: AgentProposal validation failed",
        "Planning error: Proposal exceeds the configured batch size",
        "Planning error", "Safety policy blocked", "Browser action failed", "Click outcome is uncertain",
        "Browser left", "Browser reached", "Page changed", "Page navigated", "Page became unavailable",
        "Page feedback changed", "Page or target became unavailable", "Target probe interrupted",
        "Recovery target could not be resolved", "Recovery could not identify the intended control",
        "Recovery", "Verification error", "Maximum number of actions reached",
        "Gemini API call limit reached", "Run time limit reached", "Agent run cancelled",
        "Agent said done, but success was not verified", "Agent could not choose a safe action",
        "Gemini could not resolve the target", "Batch or recovery action was not supported",
    ):
        if reason.startswith(prefix):
            return prefix
    return "Other agent outcome"


def verification_recheck(page, scenario: Scenario) -> AssertionResult:
    try:
        if get_origin(page.url) not in DEMO_POLICY.allowed_origins:
            return "unavailable"
        execute_step(
            page, scenario.success_assertion.model_dump(mode="json", exclude_none=True),
            BASE_URL, exact=True, timeout_ms=1000,
        )
        return "passed" if get_origin(page.url) in DEMO_POLICY.allowed_origins else "unavailable"
    except (AssertionError, PlaywrightTimeoutError):
        return "failed"
    except (PlaywrightError, SafetyViolation):
        return "unavailable"


def provider_request_count(provider) -> int:
    count = getattr(provider, "request_count", 0)
    return count if isinstance(count, int) else 0


def provider_tokens(provider) -> dict[str, int]:
    counts = getattr(provider, "token_usage", None)
    if not isinstance(counts, dict):
        return {}
    return {key: counts[key] for key in ("prompt_tokens", "candidate_tokens", "total_tokens")
            if isinstance(counts.get(key), int)}


def run_scenario(browser, provider, scenario: Scenario, repetition: int, credentials: Credentials) -> RunRecord:
    started = perf_counter()
    context = None
    status: RunStatus = "INCONCLUSIVE"
    checked: AssertionResult = "not_checked"
    verification = "not_run"
    timings = RunTimings()
    diagnostics = RunDiagnostics()
    action_count = 0
    final_url = None
    final_path = None
    url_matches = None
    before_requests = provider_request_count(provider)
    before_tokens = provider_tokens(provider)
    reason = None
    try:
        policy, local_secrets = scenario_security(scenario, credentials)
        context = browser.new_context(service_workers="block", accept_downloads=False)
        attach_network_guard(context, policy)
        page = context.new_page()
        page.goto(BASE_URL + scenario.start_url, wait_until="domcontentloaded", timeout=5000)
        result = run_agent(
            page=page, base_url=BASE_URL, goal=scenario.goal, success_step=scenario.success_assertion,
            provider=provider, policy=policy, secrets=local_secrets, config=RUN_CONFIG,
        )
        status, timings, action_count = result.status, result.timings, result.steps_executed
        verification, diagnostics = result.verification, result.diagnostics
        reason = safe_reason(result.reason) if status != "PASS" else None
        if reason == "Safety policy blocked" and diagnostics.policy_rule:
            reason += f" ({diagnostics.policy_rule})"
        if status == "PASS":
            checked = verification_recheck(page, scenario)

        # Record only known demo routes. URLs can contain secrets in any component.
        observed_url = page.url
        sanitized_url = safe_url(observed_url, local_secrets.values())
        final_path = next((path for path in DEMO_PATHS if sanitized_url == BASE_URL + path), None)
        final_url = BASE_URL + final_path if final_path else None
        url_matches = observed_url == BASE_URL + scenario.expected_final_url
    except Exception as exc:
        reason = f"Runner exception ({type(exc).__name__})"
        diagnostics.failure_category = "runner_exception"
        if status == "PASS":
            checked = "unavailable"
    finally:
        if context is not None:
            try:
                context.close()
            except PlaywrightError:
                if reason is None:
                    reason = "Playwright context cleanup failed"

    classification = classify(scenario, status, checked)
    if classification == "false_positive_pass":
        diagnostics.failure_category = "false_positive_pass"
        reason = ("Known-broken control reported PASS" if scenario.expected_outcome == "NOT_PASS"
                  else "Independent assertion did not reproduce PASS")
    elif status == "PASS" and checked == "unavailable":
        diagnostics.failure_category = diagnostics.failure_category or "independent_recheck"
        reason = reason or "Independent assertion recheck unavailable"

    after_tokens = provider_tokens(provider)
    usage = {key: count - before_tokens.get(key, 0) for key, count in after_tokens.items()
             if count > before_tokens.get(key, 0)}
    return RunRecord(
        scenario_id=scenario.id, category=scenario.category, repetition=repetition,
        agent_status=status, classification=classification, assertion_recheck=checked,
        verification=verification, final_url=final_url, final_path=final_path,
        expected_url_matches=url_matches, proposed_actions=diagnostics.proposed_actions,
        actions=action_count,
        duration_seconds=round(perf_counter() - started, 4),
        requests=max(timings.planning_calls, provider_request_count(provider) - before_requests),
        planning_ms=round(timings.planning_ms, 3), execution_ms=round(timings.execution_ms, 3),
        verification_ms=round(timings.verification_ms, 3),
        local_recovery_attempts=timings.local_recovery_attempts, local_recoveries=timings.local_recoveries,
        replanning_attempts=timings.replanning_attempts, recovery_ms=round(timings.recovery_ms, 3),
        token_usage=usage or None, reason=reason,
        failure_category=diagnostics.failure_category, policy_rule=diagnostics.policy_rule,
        failed_action_index=diagnostics.failed_action_index, model_response=diagnostics.model_response,
        locator_status=diagnostics.locator_status,
        recovery_attempted=bool(timings.local_recovery_attempts or timings.replanning_attempts),
    )


def build_report(scenarios: Sequence[Scenario], runs: Sequence[RunRecord], *, repeat: int, mode: Mode,
                 stop_reason: str | None = None) -> dict:
    statuses = Counter(run.agent_status for run in runs)
    counts = Counter(run.classification for run in runs)
    errors = Counter(run.reason for run in runs if run.reason)
    broken = [run for run in runs if run.category == "known_broken"]
    expected_pass = [run for run in runs if run.category != "known_broken"]
    token_usage = Counter()
    for run in runs:
        token_usage.update(run.token_usage or {})

    def rate(numerator, denominator):
        return numerator / denominator if denominator else None

    def average(attribute):
        return mean(getattr(run, attribute) for run in runs) if runs else None

    summary = {
        "scenarios": len(scenarios),
        "planned_executions": len(scenarios) * repeat,
        "executions": len(runs),
        "status_counts": {status: statuses[status] for status in ("PASS", "FAIL", "INCONCLUSIVE")},
        "classification_counts": {kind: counts[kind] for kind in (
            "verified_completion", "false_positive_pass", "failed", "inconclusive"
        )},
        "verified_completions": counts["verified_completion"],
        "verified_completion_rate": rate(counts["verified_completion"], len(runs)),
        "expected_pass_completion_rate": rate(counts["verified_completion"], len(expected_pass)),
        "successful_negative_tests": sum(run.category == "negative" and run.classification == "verified_completion"
                                         for run in runs),
        "false_positive_passes": counts["false_positive_pass"],
        "false_positive_rate": rate(counts["false_positive_pass"], len(runs)),
        "known_broken_executions": len(broken),
        "known_broken_false_positive_rate": rate(
            sum(run.classification == "false_positive_pass" for run in broken), len(broken)
        ),
        "expected_url_mismatches": sum(run.expected_url_matches is False for run in runs),
        "average_actions": average("actions"),
        "average_duration_seconds": average("duration_seconds"),
        "gemini_requests": sum(run.requests for run in runs),
        "runs_without_gemini_requests": sum(run.requests == 0 for run in runs),
        "average_requests": average("requests"),
        "average_planning_ms": average("planning_ms"),
        "average_execution_ms": average("execution_ms"),
        "average_verification_ms": average("verification_ms"),
        "local_recovery_attempts": sum(run.local_recovery_attempts for run in runs),
        "successful_local_recoveries": sum(run.local_recoveries for run in runs),
        "replanning_attempts": sum(run.replanning_attempts for run in runs),
        "average_recovery_ms": average("recovery_ms"),
        "token_usage": dict(token_usage),
        "runs_with_token_usage": sum(run.token_usage is not None for run in runs),
        "common_reasons": [{"reason": reason, "count": count} for reason, count in errors.most_common()],
    }
    return {
        "mode": mode,
        "repeat": repeat,
        "summary": summary,
        "scenarios": [{"id": scenario.id, "category": scenario.category,
                       "expected_outcome": scenario.expected_outcome,
                       "expected_final_url": scenario.expected_final_url} for scenario in scenarios],
        "runs": [asdict(run) for run in runs],
        "stop_reason": stop_reason,
    }


def render_markdown(report: dict) -> str:
    summary = report["summary"]

    def percent(key):
        value = summary[key]
        return f"{value:.1%}" if value is not None else "Unavailable"

    def number(key):
        value = summary[key]
        return f"{value:.2f}" if value is not None else "Unavailable"

    statuses = summary["status_counts"]
    mode = ("Mocked Gemini responses with real Playwright" if report["mode"] == "mocked"
            else "Live Gemini with real Playwright")
    lines = [
        "# Week 2 agent reliability",
        "",
        "## Executive summary",
        "",
        f"{mode}. Completed {summary['executions']} of {summary['planned_executions']} planned executions "
        f"across {summary['scenarios']} selected scenarios.",
        f"The agent reported {statuses['PASS']} PASS, {statuses['FAIL']} FAIL, and "
        f"{statuses['INCONCLUSIVE']} INCONCLUSIVE results.",
        f"Playwright verified {summary['verified_completions']} completions, including "
        f"{summary['successful_negative_tests']} successful negative tests.",
    ]
    if report["stop_reason"]:
        lines.append(report["stop_reason"])
    lines += [
        "",
        "## Reliability and performance",
        "",
        "| Metric | Observed |",
        "|---|---:|",
        f"| Verified completions / all runs | {percent('verified_completion_rate')} |",
        f"| Verified completions / expected-PASS runs | {percent('expected_pass_completion_rate')} |",
        f"| False-positive PASS / all runs | {summary['false_positive_passes']} ({percent('false_positive_rate')}) |",
        f"| False-positive PASS / known-broken runs | {percent('known_broken_false_positive_rate')} |",
        f"| Final URL mismatches | {summary['expected_url_mismatches']} |",
        f"| Average actions per run | {number('average_actions')} |",
        f"| Average elapsed time per run (s) | {number('average_duration_seconds')} |",
        f"| Model requests | {summary['gemini_requests']} |",
        f"| Runs completed without a model request | {summary['runs_without_gemini_requests']} |",
        f"| Average model requests per run | {number('average_requests')} |",
        f"| Average planning time per run (ms) | {number('average_planning_ms')} |",
        f"| Average browser action time per run (ms) | {number('average_execution_ms')} |",
        f"| Average agent verification time per run (ms) | {number('average_verification_ms')} |",
        f"| Local recovery attempts | {summary['local_recovery_attempts']} |",
        f"| Successful local recoveries | {summary['successful_local_recoveries']} |",
        f"| Gemini replans | {summary['replanning_attempts']} |",
        f"| Average recovery time per run (ms) | {number('average_recovery_ms')} |",
    ]
    if summary["token_usage"]:
        for key, count in summary["token_usage"].items():
            lines.append(f"| {key.replace('_', ' ').capitalize()} | {count} |")
        lines.append(f"| Runs with SDK token counts | {summary['runs_with_token_usage']} |")
    else:
        lines.append("| SDK token counts | Unavailable |")
    lines += [
        "",
        "A PASS on a known-broken control counts as a false positive. Other PASS results require an "
        "independent final Playwright recheck. A final URL discrepancy is tracked separately. "
        "Known-broken controls are included in the all-runs denominator.",
        "",
        "## Scenario results",
        "",
        "| Scenario | Run | Expected | Agent | Classification | Final URL check | Actions | Requests | Seconds |",
        "|---|---:|---|---|---|---|---:|---:|---:|",
    ]
    expected = {scenario["id"]: scenario["expected_outcome"] for scenario in report["scenarios"]}
    for run in report["runs"]:
        url_check = {None: "Unavailable", True: "Matches", False: "Mismatch"}[run["expected_url_matches"]]
        lines.append(
            f"| {run['scenario_id']} | {run['repetition']} | {expected[run['scenario_id']]} | "
            f"{run['agent_status']} | {run['classification'].replace('_', ' ')} | {url_check} | "
            f"{run['actions']} | {run['requests']} | {run['duration_seconds']:.3f} |"
        )
    lines += ["", "## Most frequent non-completion reasons", ""]
    if summary["common_reasons"]:
        lines.extend(f"- {item['reason']} ({item['count']})" for item in summary["common_reasons"][:2])
    else:
        lines.append("No non-completion reasons were recorded.")
    lines += [
        "",
        "## Fixes and remaining limitations",
        "",
        "- A second Playwright assertion gates reported completions. Known-broken ground truth and "
        "URL discrepancies have separate metrics.",
        "- Each run uses fresh browser state, a scoped policy, and capped model requests. A quota "
        "error ends the evaluation after the run is saved.",
    ]
    if report["mode"] == "mocked":
        lines.append("- Mocked runs measure browser execution and classification. Live model reliability, "
                     "network latency, and token usage require a credentialed evaluation.")
    if summary["known_broken_executions"] == 0:
        lines.append("- This selection did not exercise the known-broken controls.")
    lines += [
        "",
        "## Reproduce",
        "",
        "Start the demo app and configure `GEMINI_API_KEY`, `QA_LOGIN_EMAIL`, and `QA_LOGIN_PASSWORD` "
        "for a live evaluation.",
        "",
        "```bash",
        "python -m evaluation.evaluate --validate-only",
        "python -m evaluation.evaluate --limit 1 --repeat 1",
        "python -m evaluation.evaluate --repeat 2",
        "```",
    ]
    return "\n".join(lines) + "\n"


def save_report(report: dict, json_path: Path, markdown_path: Path):
    for path, contents in (
        (json_path, json.dumps(report, indent=2, allow_nan=False) + "\n"),
        (markdown_path, render_markdown(report)),
    ):
        path.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as output:
            temporary = Path(output.name)
            try:
                output.write(contents)
                output.close()
                temporary.replace(path)
            finally:
                temporary.unlink(missing_ok=True)


def evaluate_suite(browser, provider, scenarios: Sequence[Scenario], *, repeat: int, mode: Mode,
                   credentials: Credentials, json_path: Path = JSON_PATH, markdown_path: Path = MARKDOWN_PATH) -> dict:
    if repeat < 1 or not scenarios:
        raise ValueError("Select at least one scenario and repetition")
    runs = []
    for scenario in scenarios:
        for repetition in range(1, repeat + 1):
            result = run_scenario(browser, provider, scenario, repetition, credentials)
            runs.append(result)
            print(f"{scenario.id} [{repetition}/{repeat}] {result.agent_status} "
                  f"({result.classification}), model requests={result.requests}", flush=True)
            terminal_error = TERMINAL_GEMINI_ERRORS.get(getattr(provider, "last_error_status", None))
            if result.reason in TERMINAL_GEMINI_ERRORS.values():
                terminal_error = result.reason
            stop_reason = f"Stopped after {terminal_error}." if terminal_error else None
            report = build_report(scenarios, runs, repeat=repeat, mode=mode, stop_reason=stop_reason)
            save_report(report, json_path, markdown_path)
            if terminal_error:
                return report
    return report


def positive_integer(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return number


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--validate-only", action="store_true", help="Validate scenarios without running the agent")
    parser.add_argument("--limit", type=positive_integer, help="Run only the first N scenarios")
    parser.add_argument("--repeat", type=positive_integer, default=2, help="Executions per scenario (default 2)")
    args = parser.parse_args(argv)

    try:
        scenarios = load_scenarios(SCENARIOS_PATH)
        if args.validate_only:
            print(f"Validated {len(scenarios)} scenarios.")
            return 0
        credentials = load_credentials(os.environ)
    except SetupError as exc:
        parser.exit(2, f"Evaluation setup failed. {exc}\n")

    try:
        provider = GeminiProvider(api_key=credentials.api_key)
    except Exception as exc:
        parser.exit(2, f"Gemini setup failed ({type(exc).__name__}).\n")
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            try:
                report = evaluate_suite(browser, provider, scenarios[:args.limit], repeat=args.repeat,
                                        credentials=credentials, mode="live")
            finally:
                browser.close()
    except (PlaywrightError, OSError) as exc:
        parser.exit(2, f"Evaluation stopped ({type(exc).__name__}). Check browser setup and report paths.\n")
    finally:
        provider.client.close()

    print(f"Saved {JSON_PATH.relative_to(EVALUATION_DIR.parent)} and {MARKDOWN_PATH.relative_to(EVALUATION_DIR.parent)}.")
    return int(bool(report["stop_reason"] or report["summary"]["false_positive_passes"]))


if __name__ == "__main__":
    raise SystemExit(main())
