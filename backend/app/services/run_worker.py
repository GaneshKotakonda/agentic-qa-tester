"""Headless subprocess entry point for saved test cases."""

import os
import sys
from contextlib import suppress
from pathlib import Path
from threading import Thread

# The managed process uses Python isolated mode and a private working directory.
if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from playwright.sync_api import Error as PlaywrightError, TimeoutError as PlaywrightTimeoutError, sync_playwright

from backend.app.schemas import RunOutcome, RunStepResult, TestCaseCreate
from backend.app.services.run_policy import (
    ACTION_TIMEOUT_MS, CREDENTIAL_ENV, MAX_AI_STEPS, credentials, validate_for_execution,
)
from runner.agent.demo import DEMO_POLICY, DEMO_URLS, FAILURE_SCREENSHOT_MASK
from runner.agent.loop import run_agent
from runner.agent.provider import GeminiProvider
from runner.agent.safety import SafetyViolation, attach_network_guard, authorize_step, get_origin
from runner.agent.state import AgentConfig
from runner.executor import build_url, execute_step, run_steps
from runner.models import Step


def watch_parent():
    # A hard API exit closes the control pipe. Playwright's driver then sees
    # its own input pipe close and cleans up Chromium.
    os.read(0, 1)
    os._exit(125)


def step_error(error_type):
    if error_type == "AssertionError":
        return "assertion_failed"
    if error_type == "TimeoutError":
        return "action_timeout"
    return "browser_action" if error_type else None


def capture_failure_evidence(page, directory: Path) -> None:
    if page.url not in DEMO_URLS:
        return

    with suppress(OSError, PlaywrightError):
        page.screenshot(path=directory / "failure.png", mask=[page.locator(FAILURE_SCREENSHOT_MASK)],
                        timeout=1500, animations="disabled")

    # Start tracing after all tested actions. Record only final checks with
    # fixed locators, with network capture, snapshots and sources disabled.
    with suppress(OSError, PlaywrightError):
        trace = page.context.tracing
        trace.start(screenshots=False, snapshots=False, sources=False)
        try:
            page.get_by_test_id("dashboard-title").is_visible()
            page.get_by_test_id("login-error").is_visible()
        finally:
            trace.stop(path=directory / "trace.zip")


def run_case(case: TestCaseCreate, secrets, steps, record, timeout_seconds: float, *,
             evidence_dir: Path | None = None) -> RunOutcome:
    base_url = str(case.base_url)
    verification = "not_run"
    success_index = len(case.steps) + 1

    def check_origin(page):
        if get_origin(page.url) not in DEMO_POLICY.allowed_origins:
            raise SafetyViolation("browser_origin_not_approved")

    def execute(page, data, base_url):
        step = authorize_step(Step.model_validate(data), base_url=base_url, policy=DEMO_POLICY, secrets=secrets)
        if step.action != "goto":
            check_origin(page)
        execute_step(page, step.model_dump(mode="json", exclude_none=True), base_url,
                     exact=True, timeout_ms=ACTION_TIMEOUT_MS)
        check_origin(page)

    def record_structured(index, step, elapsed_ms, error):
        nonlocal verification
        code = step_error(type(error).__name__) if error is not None else None
        if index == success_index:
            verification = {None: "passed", "assertion_failed": "assertion_failed",
                            "action_timeout": "timed_out", "browser_action": "error"}[code]
        record(RunStepResult(step_index=index, action=step.action, status="failed" if code else "passed",
                             duration_ms=round(elapsed_ms, 2), error_code=code))

    def record_ai(action):
        record(RunStepResult(step_index=action.index, action=action.action,
                             status="passed" if action.status == "OK" else "failed",
                             duration_ms=action.duration_ms, error_code=step_error(action.error_type)))

    def execution_error(exc):
        if isinstance(exc, SafetyViolation):
            return RunOutcome(status="inconclusive", verification=verification,
                              error_code="safety_policy", steps=steps)
        if (case.mode == "structured" and steps and steps[-1].status == "failed"
                and isinstance(exc, (AssertionError, PlaywrightTimeoutError))):
            return RunOutcome(status="failed", verification=verification,
                              error_code=step_error(type(exc).__name__), steps=steps)
        return RunOutcome(status="inconclusive", verification="error" if verification == "passed" else verification,
                          error_code="browser_unavailable", steps=steps)

    def execute_case(page, provider):
        if case.mode == "structured":
            run_steps(page, [*case.steps, case.success_step], base_url,
                      execute=execute, record_step=record_structured)
            return RunOutcome(status="passed", verification=verification, steps=steps)

        page.goto(build_url(base_url, "/login"), wait_until="domcontentloaded")
        result = run_agent(
            page=page, base_url=base_url, goal=case.goal, success_step=case.success_step,
            provider=provider, policy=DEMO_POLICY, secrets=secrets, on_action=record_ai,
            config=AgentConfig(max_steps=MAX_AI_STEPS, max_duration_seconds=max(0.1, timeout_seconds - 5),
                               action_timeout_ms=ACTION_TIMEOUT_MS),
        )
        status = {"PASS": "passed", "FAIL": "failed", "INCONCLUSIVE": "inconclusive"}[result.status]
        return RunOutcome(status=status, verification=result.verification,
                          error_code=result.diagnostics.failure_category, steps=steps)

    try:
        validate_for_execution(case, secrets)
        provider = None
        if case.mode == "ai":
            if not secrets["{{GEMINI_API_KEY}}"]:
                return RunOutcome(status="inconclusive", verification="not_run", error_code="provider_unconfigured")
            try:
                provider = GeminiProvider(api_key=secrets["{{GEMINI_API_KEY}}"])
            except Exception:
                return RunOutcome(status="inconclusive", verification="not_run", error_code="provider")

        with sync_playwright() as playwright, playwright.chromium.launch(headless=True) as browser:
            with browser.new_context(service_workers="block", accept_downloads=False) as context:
                attach_network_guard(context, DEMO_POLICY)
                page = context.new_page()
                page.set_default_timeout(ACTION_TIMEOUT_MS)
                page.set_default_navigation_timeout(ACTION_TIMEOUT_MS)
                try:
                    outcome = execute_case(page, provider)
                except (SafetyViolation, AssertionError, PlaywrightError) as exc:
                    outcome = execution_error(exc)
                if outcome.status != "passed" and evidence_dir is not None:
                    capture_failure_evidence(page, evidence_dir)
                return outcome
    except (SafetyViolation, AssertionError, PlaywrightError) as exc:
        return execution_error(exc)


def main():
    Thread(target=watch_parent, daemon=True).start()
    source = Path("case.json")
    case = TestCaseCreate.model_validate_json(source.read_bytes())
    source.unlink()
    secrets = credentials(os.environ)
    for key in CREDENTIAL_ENV.values():
        os.environ.pop(key, None)

    steps = []
    with Path("steps.jsonl").open("x", encoding="utf-8", buffering=1) as journal:
        def record(step):
            journal.write(step.model_dump_json() + "\n")
            steps.append(step)

        outcome = run_case(case, secrets, steps, record, float(sys.argv[1]), evidence_dir=Path.cwd())
    Path("result.json").write_text(outcome.model_dump_json(), encoding="utf-8")


if __name__ == "__main__":
    main()
