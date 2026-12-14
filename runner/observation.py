
import json
from pathlib import Path
from urllib.parse import urljoin, urlsplit, urlunsplit

from playwright.sync_api import Page

from runner.agent.safety import redact_text
from runner.executor import build_url
from runner.models import Step, Target


MAX_OBSERVATION_CHARS = 3500


def short_text(value, limit=100):
    return " ".join((value or "").split())[:limit]


def safe_url(url, secrets=()):
    try:
        parts = urlsplit(url)
    except ValueError:
        return ""
    if parts.scheme and parts.scheme not in {"http", "https"}:
        return ""
    clean_url = urlunsplit((parts.scheme, parts.netloc.rsplit("@", 1)[-1], parts.path, "", ""))
    return redact_text(clean_url, secrets)[:250]


# innerText and label.textContent can include nested editable content.
# Read visible text only when the subtree is safe to collect.
ELEMENT_TEXT = """el => {
    const editable = 'textarea, select, [contenteditable]';
    if (el.closest(editable) || el.querySelector(editable)) return '';
    return el.innerText || '';
}"""


def add_item(observation, key, item, max_chars):
    if not item or len(observation[key]) >= 20:
        return

    observation[key].append(item)

    if len(json.dumps(observation)) > max_chars:
        observation[key].pop()


def observe_page(
    page: Page,
    max_chars: int = MAX_OBSERVATION_CHARS,
    *, secrets=(),
):
    def text(value):
        return short_text(redact_text(value or "", secrets))

    observation = {
        "url": safe_url(page.url, secrets),
        "headings": [],
        "labels": [],
        "buttons": [],
        "inputs": [],
        "links": [],
        "alerts": [],
    }

    # Collect visible headings
    for element in page.get_by_role("heading").all():
        if element.is_visible():
            add_item(
                observation,
                "headings",
                text(element.evaluate(ELEMENT_TEXT)),
                max_chars
            )

    # Collect visible form labels
    for element in page.locator("label").all():
        if element.is_visible():
            add_item(
                observation,
                "labels",
                text(element.evaluate(ELEMENT_TEXT)),
                max_chars
            )

    # Collect visible buttons
    for element in page.get_by_role("button").all():
        if element.is_visible():
            item = {
                "name": text(
                    element.get_attribute("aria-label")
                    or element.evaluate(ELEMENT_TEXT)
                ),
                "test_id": element.get_attribute("data-testid")
            }

            add_item(
                observation, "buttons", item, max_chars
            )

    # Collect input metadata only, NEVER input values
    for element in page.locator(
        "input, textarea, select"
    ).all():
        input_type = (
            element.get_attribute("type") or "text"
        ).lower()

        if input_type == "hidden" or not element.is_visible():
            continue

        label = element.evaluate(
            f'el => Array.from(el.labels || []).map({ELEMENT_TEXT}).join(" ")'
        )

        item = {
            "label": text(
                label
                or element.get_attribute("aria-label")
                or ""
            ),
            "type": input_type,
            "test_id": element.get_attribute("data-testid"),
            "invalid": element.get_attribute("aria-invalid") == "true",
            "placeholder": text(
                element.get_attribute("placeholder")
            )
        }

        add_item(
            observation, "inputs", item, max_chars
        )

    # Collect visible navigation links
    for element in page.get_by_role("link").all():
        if element.is_visible():
            item = {
                "name": text(element.evaluate(ELEMENT_TEXT)),
                "test_id": element.get_attribute("data-testid"),
                "href": safe_url(
                    element.get_attribute("href") or "", secrets
                )
            }

            add_item(
                observation, "links", item, max_chars
            )

    for element in page.get_by_role("alert").all():
        if element.is_visible():
            add_item(observation, "alerts", text(element.evaluate(ELEMENT_TEXT)), max_chars)

    return observation


def action_in_observation(step: Step, observation: dict, *, base_url: str, page_url: str) -> bool:
    if step.action == "goto":
        destination = build_url(base_url, step.path)
        return any(
            link.get("href") and urljoin(page_url, link["href"]) == destination
            for link in observation.get("links", [])
        )

    return any(step.target in targets for targets in observed_targets(step.action, observation))


def observed_targets(action: str, observation: dict) -> list[list[Target]]:
    """Group the exact locators supported by each observed control."""
    groups = (("textbox", "inputs"),) if action == "fill" else (("button", "buttons"), ("link", "links"))
    controls = []
    for role, group in groups:
        for item in observation.get(group, []):
            targets = []
            name = item.get("name") or item.get("label")
            if name and item.get("type") != "password":
                targets.append(Target(by="role", value=role, name=name))
            if label := item.get("label"):
                targets.append(Target(by="label", value=label))
            if test_id := item.get("test_id"):
                targets.append(Target(by="test_id", value=test_id))
            if text := item.get("name"):
                targets.append(Target(by="text", value=text))
            controls.append(targets)
    return controls


def save_observation(observation, path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)

    path.write_text(
        json.dumps(observation, indent=2),
        encoding="utf-8"
    )

    return path
