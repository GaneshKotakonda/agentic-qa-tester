
import json
import pytest

from pathlib import Path
from playwright.sync_api import sync_playwright

from runner.observation import (
    observe_page,
    save_observation,
    MAX_OBSERVATION_CHARS,
)


BASE_URL = "http://localhost:5173"


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        yield browser
        browser.close()


@pytest.mark.parametrize(
    "view",
    ["login", "dashboard", "settings"]
)
def test_page_observation(browser, view):
    page = browser.new_page()

    try:
        page.goto(f"{BASE_URL}/login")

        if view != "login":
            page.get_by_test_id("email-input").fill(
                "qa@example.test"
            )

            page.get_by_test_id("password-input").fill(
                "demo-password"
            )

            page.get_by_test_id("login-button").click()
            page.wait_for_url(f"{BASE_URL}/dashboard")
            page.get_by_test_id("dashboard-title").wait_for(state="visible")


            if view == "settings":
                page.get_by_role(
                    "link", name="Settings"
                ).click()

                # Wait until the Settings page is actually visible
                page.get_by_test_id(
                    "settings-title"
                ).wait_for(
                    state="visible",
                    timeout=5000
                )


        observation = observe_page(page)

        # Current URL and heading must be present
        assert observation["url"].endswith(f"/{view}")
        assert any(
            view.lower() in heading.lower()
            for heading in observation["headings"]
        ) or view == "login"

        # Do not expose input values or credentials
        result = json.dumps(observation)

        assert "demo-password" not in result
        assert len(result) <= MAX_OBSERVATION_CHARS

        if view == "login":
            assert "Login" in [
                button["name"]
                for button in observation["buttons"]
            ]

            labels = {
                item["label"]
                for item in observation["inputs"]
            }

            assert "Email" in labels
            assert "Password" in labels

        save_observation(
            observation,
            f"artifacts/observations/{view}.json"
        )

    finally:
        page.close()


def test_sensitive_content_excluded_before_truncation(browser):
    page = browser.new_page()
    try:
        page.set_content("""
            <h1></h1>
            <label>Notes<textarea>private-initial-value</textarea></label>
            <h2 contenteditable>private-editable-value</h2>
            <a href="https://user:private-info@example.test/login?token=private-token">Sign in</a>
        """)
        page.locator("h1").evaluate("(el, text) => el.textContent = text", "x" * 95 + "known-private-key")
        payload = json.dumps(observe_page(page, secrets=["known-private-key"]))
        assert all(fragment not in payload for fragment in (
            "known", "private-initial", "private-editable", "private-info", "private-token",
        ))
        assert "https://example.test/login" in payload
    finally:
        page.close()
