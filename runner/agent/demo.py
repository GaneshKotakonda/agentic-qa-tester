
import json
import os

from pathlib import Path
from dataclasses import asdict

from dotenv import load_dotenv

from playwright.sync_api import (
    Error as PlaywrightError,
    Page,
    sync_playwright,
)

from runner.agent.loop import run_agent
from runner.agent.provider import GeminiProvider
from runner.agent.state import AgentConfig

from runner.agent.safety import (
    SafetyPolicy,
    get_origin,
    attach_network_guard,
)

from runner.models import Step
from runner.observation import observe_page, safe_url
from runner.reporting import create_run_dir


# ==================================================
# 1. PROJECT CONFIGURATION
# ==================================================

PROJECT_ROOT = Path(__file__).resolve().parents[2]

load_dotenv(PROJECT_ROOT / ".env")

BASE_URL = "http://localhost:5173"


# ==================================================
# 2. DAY 12 - SAFETY POLICY
# ==================================================

DEMO_POLICY = SafetyPolicy(
    allowed_origins=frozenset({
        get_origin(BASE_URL),
    }),

    allowed_clicks=frozenset({
        ("test_id", "login-button"),
        ("role", "button", "Login"),
        ("text", "Login"),
    }),

    allowed_fills=frozenset({
        ("test_id", "email-input"),
        ("test_id", "password-input"),
        ("label", "Email"),
        ("label", "Password"),
    }),

    secret_targets={
        "{{LOGIN_EMAIL}}": frozenset({
            ("test_id", "email-input"),
            ("label", "Email"),
        }),

        "{{LOGIN_PASSWORD}}": frozenset({
            ("test_id", "password-input"),
            ("label", "Password"),
        }),
    },
)


# ==================================================
# 3. SUCCESS VERIFICATION
# ==================================================

SUCCESS_STEP = Step(
    action="assert_visible",
    target={
        "by": "test_id",
        "value": "dashboard-title",
    },
)


# ==================================================
# 4. DIAGNOSTIC CONFIGURATION
# ==================================================

DEMO_URLS = {
    f"{BASE_URL}/{path}"
    for path in ("login", "dashboard", "settings")
}

DEMO_HEADINGS = {
    "Sign in",
    "Demo account",
    "Dashboard",
    "Your session",
    "Settings",
    "Account settings",
}

LOGIN_ERROR = "Invalid email or password"
FAILURE_SCREENSHOT_MASK = (
    "input, textarea, select, [contenteditable], .demo-credentials, .session-email"
)


# ==================================================
# 5. BROWSER DIAGNOSTICS
# ==================================================

def browser_diagnostics(
    page: Page,
    *,
    failed: bool,
) -> dict:

    url = safe_url(page.url)

    # Avoid inspecting unknown external pages.
    if url not in DEMO_URLS:
        return {
            "final_url": "[outside known demo pages]"
        }

    report = {
        "final_url": url,
    }

    trace_path = None

    try:
        if failed:
            _, run_dir = create_run_dir()

            # Trace only final diagnostic checks.
            # Avoid recording earlier credential fills.
            page.context.tracing.start(
                screenshots=False,
                snapshots=False,
                sources=False,
            )

            trace_path = run_dir / "trace.zip"

        # Collect known, non-sensitive headings.
        observation = observe_page(page)

        report["headings"] = [
            heading
            for heading in observation["headings"]
            if heading in DEMO_HEADINGS
        ]

        # Independently inspect Dashboard visibility.
        report["dashboard_visible"] = (
            page.get_by_test_id(
                "dashboard-title"
            ).is_visible()
        )

        # Check whether demo login was rejected.
        login_error = (
            page.get_by_test_id("login-error")
            .and_(
                page.get_by_text(
                    LOGIN_ERROR,
                    exact=True,
                )
            )
        )

        report["login_error"] = (
            LOGIN_ERROR
            if login_error.is_visible()
            else None
        )

        # Save masked failure screenshot.
        if failed:
            screenshot_path = run_dir / "failure.png"

            page.screenshot(
                path=screenshot_path,
                mask=[
                    page.locator(FAILURE_SCREENSHOT_MASK)
                ],
                timeout=5000,
            )

            report["screenshot"] = str(
                screenshot_path
            )

    except (OSError, PlaywrightError) as exc:
        report["diagnostic_error"] = (
            type(exc).__name__
        )

    finally:
        if trace_path is not None:
            try:
                page.context.tracing.stop(
                    path=trace_path
                )

                report["trace"] = str(
                    trace_path
                )

            except (OSError, PlaywrightError) as exc:
                report["trace_error"] = (
                    type(exc).__name__
                )

    return report


# ==================================================
# 6. MAIN AGENT DEMO
# ==================================================

def main():

    # ----------------------------------------------
    # Validate environment configuration
    # ----------------------------------------------

    required_variables = (
        "GEMINI_API_KEY",
        "QA_LOGIN_EMAIL",
        "QA_LOGIN_PASSWORD",
    )

    missing = [
        name
        for name in required_variables
        if not os.getenv(name)
    ]

    if missing:
        raise RuntimeError(
            "Missing environment variables: "
            + ", ".join(missing)
        )

    # ----------------------------------------------
    # Initialize Gemini provider
    # ----------------------------------------------

    provider = GeminiProvider()

    # ----------------------------------------------
    # Secret placeholders
    # ----------------------------------------------
    # Gemini sees only placeholders.
    # Actual values are substituted locally by
    # authorize_step() in the agent loop.

    secrets = {
        # Redact the provider key too. It has no authorized browser target.
        "{{GEMINI_API_KEY}}": os.environ["GEMINI_API_KEY"],
        "{{LOGIN_EMAIL}}": os.environ[
            "QA_LOGIN_EMAIL"
        ],

        "{{LOGIN_PASSWORD}}": os.environ[
            "QA_LOGIN_PASSWORD"
        ],
    }

    # ----------------------------------------------
    # Natural-language testing objective
    # ----------------------------------------------

    goal = (
        "Log in using the email placeholder "
        "{{LOGIN_EMAIL}} and password placeholder "
        "{{LOGIN_PASSWORD}}. "
        "When proposing fill actions, use these "
        "exact placeholder strings as the values. "
        "Do not invent or substitute credentials. "
        "Verify that the Dashboard appears."
    )

    print("Starting Day 12 secure AI testing demo...")

    # ----------------------------------------------
    # Launch Playwright
    # ----------------------------------------------

    with sync_playwright() as playwright:

        browser = playwright.chromium.launch(
            headless=False
        )

        try:

            # --------------------------------------
            # Create isolated browser context
            # --------------------------------------

            context = browser.new_context(
                service_workers="block",
                accept_downloads=False,
            )

            try:

                # ----------------------------------
                # Attach network safety guard
                # ----------------------------------

                attach_network_guard(
                    context,
                    DEMO_POLICY,
                )

                # ----------------------------------
                # Open demo application
                # ----------------------------------

                page = context.new_page()

                page.goto(
                    f"{BASE_URL}/login",
                    wait_until="domcontentloaded",
                )

                # ----------------------------------
                # Execute autonomous testing agent
                # ----------------------------------

                result = run_agent(
                    page=page,
                    base_url=BASE_URL,
                    goal=goal,
                    success_step=SUCCESS_STEP,
                    provider=provider,

                    # Day 12 security arguments
                    policy=DEMO_POLICY,
                    secrets=secrets,

                    config=AgentConfig(
                        max_steps=8,
                        max_duration_seconds=90,
                        action_timeout_ms=5000,
                    ),
                )

                # ----------------------------------
                # Collect final browser diagnostics
                # ----------------------------------

                diagnostics = browser_diagnostics(
                    page,
                    failed=result.status != "PASS",
                )

                # ----------------------------------
                # Print structured result
                # ----------------------------------

                output = {
                    **asdict(result),
                    **diagnostics,
                }

                print(
                    json.dumps(
                        output,
                        indent=2,
                    )
                )

                # ----------------------------------
                # Return failing exit code if needed
                # ----------------------------------

                if result.status != "PASS":
                    raise SystemExit(1)

            finally:
                context.close()

        finally:
            browser.close()


# ==================================================
# 7. ENTRY POINT
# ==================================================

if __name__ == "__main__":
    main()
