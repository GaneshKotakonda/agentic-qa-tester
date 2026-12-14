from contextlib import contextmanager
from datetime import datetime, timezone
from time import perf_counter

from runner.reporting import create_run_dir, save_report
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from playwright.sync_api import (
    Page,
    expect,
    sync_playwright,
)

from runner.models import TestCase, VERIFICATION_ACTIONS
from runner.locators import get_locator


TIMEOUT_MS = 5000


class CrossOriginPath(ValueError):
    pass


def build_url(base_url: str, path: str) -> str:
    if (not path.startswith("/") or path.startswith("//") or "\\" in path
            or any(ord(char) < 32 or ord(char) == 127 for char in path)):
        raise ValueError("Expected an application path starting with /")

    destination = urljoin(base_url.rstrip("/") + "/", path[1:])
    base, target = urlsplit(base_url), urlsplit(destination)
    if (target.scheme, target.netloc) != (base.scheme, base.netloc):
        raise CrossOriginPath("Application path must stay on the base origin")
    return destination


def execute_step(page: Page, step: dict, base_url: str, *, exact=False, timeout_ms=None):
    assertion_timeout = TIMEOUT_MS if timeout_ms is None else min(TIMEOUT_MS, timeout_ms)
    action = step["action"]

    if action == "goto":
        url = build_url(base_url, step["path"])
        page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)

    elif action == "fill":
        locator = get_locator(page, step["target"], exact=exact)
        locator.fill(step["value"])

    elif action == "click":
        locator = get_locator(page, step["target"], exact=exact)
        locator.click()

    elif action == "assert_visible":
        locator = get_locator(page, step["target"], exact=exact)
        expect(locator).to_be_visible(timeout=assertion_timeout)

    elif action == "assert_text":
        locator = get_locator(page, step["target"], exact=exact)

        expected = step.get("expected")

        if expected is None:
            assertion = step.get("assertion")
            if isinstance(assertion, dict):
                expected = assertion.get(
                    "expected",
                    assertion.get("text", assertion.get("value"))
                )

        if expected is None:
            expected = step.get("text", step.get("value"))

        if expected is None:
            raise ValueError("Missing expected assertion text")

        if isinstance(step.get("assertion"), dict) and step["assertion"].get("mode") == "contains":
            expect(locator).to_contain_text(expected, timeout=assertion_timeout)
        else:
            expect(locator).to_have_text(expected, timeout=assertion_timeout)

    elif action == "wait_for_url":
        url = build_url(base_url, step["path"])
        page.wait_for_url(lambda current_url: current_url == url, timeout=assertion_timeout)

    else:
        raise ValueError(f"Unsupported action: {action}")



def run_steps(page, steps, base_url, *, record_step, execute=None):
    """Execute the structured spec in order and report each attempted step."""
    execute = execute_step if execute is None else execute
    for index, step in enumerate(steps, start=1):
        started = perf_counter()
        error = None
        try:
            execute(page, step.model_dump(mode="json", exclude_none=True), base_url)
        except Exception as exc:
            error = exc
            raise
        finally:
            record_step(index, step, (perf_counter() - started) * 1000, error)


@contextmanager
def demo_browser_context(playwright, base_url):
    from runner.agent.safety import SafetyPolicy, attach_network_guard, get_origin

    policy = SafetyPolicy(frozenset({get_origin(base_url)}), frozenset(), frozenset())
    with playwright.chromium.launch(headless=True) as browser:
        with browser.new_context(service_workers="block", accept_downloads=False) as context:
            attach_network_guard(context, policy)
            yield context


def run_test(spec_path: str, base_url: str, output_root: str = "artifacts", *, browser_context=None):
    local_evidence = browser_context is None
    content = Path(spec_path).read_text(encoding="utf-8")
    test_case = TestCase.model_validate_json(content)

    run_id, run_dir = create_run_dir(output_root)
    start_time = perf_counter()

    report = {
        "run_id": run_id,
        "test_name": test_case.name,
        "started_at": datetime.now(
            timezone.utc
        ).isoformat(),
        "status": "PASS",
        "duration_seconds": 0,
        "failed_step": None,
        "error": None,
        "screenshot": None,
        "trace": "trace.zip" if local_evidence else None,
        "steps": []
    }

    try:
        if not any(step.action in VERIFICATION_ACTIONS for step in test_case.steps):
            raise ValueError("A deterministic test requires a verification step")
        with sync_playwright() as playwright, (
            demo_browser_context(playwright, base_url) if local_evidence else browser_context(playwright)
        ) as context:
            if local_evidence:
                context.tracing.start(screenshots=True, snapshots=True, sources=True)
            try:
                page = context.new_page()
                page.set_default_timeout(TIMEOUT_MS)
                page.set_default_navigation_timeout(10000)

                def record_step(index, step, elapsed, error):
                    step_result = {
                        "step_index": index,
                        "action": step.action,
                        "status": "FAIL" if error else "PASS",
                        "duration_ms": round(elapsed, 2),
                        "error": (str(error) if local_evidence else type(error).__name__) if error else None,
                    }
                    report["steps"].append(step_result)
                    if error is None:
                        return
                    report["failed_step"] = index
                    if not local_evidence:
                        return
                    try:
                        page.screenshot(path=str(run_dir / "failure.png"), full_page=True, timeout=3000)
                        report["screenshot"] = "failure.png"
                    except Exception as screenshot_error:
                        report["screenshot_error"] = str(screenshot_error)

                def execute(page, data, base_url):
                    print(f"Running step {len(report['steps']) + 1}: {data['action']}")
                    execute_step(page, data, base_url)

                run_steps(page, test_case.steps, base_url, record_step=record_step, execute=execute)
            finally:
                if local_evidence:
                    context.tracing.stop(path=str(run_dir / "trace.zip"))

    except Exception as error:
        report["status"] = "FAIL"
        report["error"] = str(error) if local_evidence else type(error).__name__

        print(f"FAIL: {test_case.name}")
        raise

    else:
        print(f"PASS: {test_case.name}")

    finally:
        report["duration_seconds"] = round(
            perf_counter() - start_time, 3
        )

        report_path = save_report(
            run_dir, report
        )

        print(f"Report saved: {report_path}")

    return report
