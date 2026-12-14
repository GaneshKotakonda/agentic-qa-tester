from collections.abc import Callable, Mapping
from typing import Literal

from playwright.sync_api import Error as PlaywrightError, Page

from runner.agent.safety import SafetyPolicy, authorize_step, block_destructive_action, target_identity
from runner.locators import get_locator
from runner.models import Step, Target
from runner.observation import observed_targets


INTERACTIONS = {"click", "fill"}
PROBE_TIMEOUT_MS = 100
LocatorProblem = Literal["missing", "ambiguous", "unavailable"]


def target_problem(
    page: Page, step: Step, timeout_ms: int, *, witness: Target | None = None,
) -> LocatorProblem | None:
    locator = get_locator(page, step.target.model_dump(exclude_none=True), exact=True)
    try:
        count = locator.count()
        if count == 0:
            return "missing"
        if count > 1:
            return "ambiguous"
        if witness is not None and witness != step.target:
            evidence = get_locator(page, witness.model_dump(exclude_none=True), exact=True)
            if evidence.count() != 1 or locator.and_(evidence).count() != 1:
                return "unavailable"
        if not locator.is_visible():
            return "unavailable"
        if step.action == "fill":
            ready = locator.is_editable(timeout=timeout_ms)
        else:
            ready = locator.is_enabled(timeout=timeout_ms)
        return None if ready else "unavailable"
    except PlaywrightError:
        return "unavailable"


def _matching_control(
    target: Target, controls: list[list[Target]],
) -> list[Target] | None:
    matches = [control for control in controls if target in control]
    return matches[0] if len(matches) == 1 else None


def _correlate(
    step: Step, previous: dict, current: dict,
) -> tuple[Target, list[Target]] | None:
    before = observed_targets(step.action, previous)
    original = _matching_control(step.target, before)
    if original is None:
        return None
    after = observed_targets(step.action, current)

    stable_id = next((target for target in original if target.by == "test_id"), None)
    if stable_id and any(stable_id in control for control in after):
        matched = _matching_control(stable_id, after)
        if matched is not None and _matching_control(stable_id, before) is original:
            return stable_id, matched
        return None

    # If an ID vanished, exact semantics can still link a control whose ID was removed.
    # A conflicting ID is evidence that it is a different control.
    matches = [
        (anchor, _matching_control(anchor, after))
        for anchor in original
        if anchor.by in {"role", "label"} and _matching_control(anchor, before) is original
    ]
    matches = [(anchor, control) for anchor, control in matches if control is not None]
    if matches:
        witness, control = matches[0]
        if all(matched is control for _, matched in matches):
            if not stable_id or not any(target.by == "test_id" for target in control):
                return witness, control
    return None


def replan_witness(
    failed: Step, replacement: Step, previous: dict, current: dict, problem: LocatorProblem,
) -> Target | None:
    """A replan cannot pick a different control when the earlier observation identifies one."""
    controls = observed_targets(failed.action, current)
    selected = _matching_control(replacement.target, controls)
    if selected is None:
        return None
    linked = _correlate(failed, previous, current)
    if linked is not None:
        witness, aliases = linked
        return witness if replacement.target in aliases else None

    earlier = [control for control in observed_targets(failed.action, previous) if failed.target in control]
    current_matches = [control for control in controls if failed.target in control]
    if problem == "ambiguous" or len(earlier) > 1 or current_matches:
        return failed.target if len(current_matches) == 1 and selected is current_matches[0] else None
    if any(alias.by == "test_id" for control in earlier for alias in control):
        return None
    return replacement.target


def check_click_name(step: Step, observation: dict):
    control = _matching_control(step.target, observed_targets(step.action, observation))
    for target in control or ():
        if target.by == "role":
            block_destructive_action(target.name)


def recover_locator(
    page: Page,
    step: Step,
    previous: dict,
    current: dict,
    *,
    base_url: str,
    policy: SafetyPolicy,
    secrets: Mapping[str, str],
    probe_timeout: Callable[[], int | None],
) -> Step | None:
    """Resolve an approved alternate locator before the interaction is attempted."""
    matched = _correlate(step, previous, current)
    if matched is None:
        return None
    witness, alternatives = matched

    approved = policy.allowed_clicks if step.action == "click" else policy.allowed_fills
    for target in alternatives:
        if target == step.target or target.by == "text":
            continue
        candidate = Step.model_validate(
            step.model_dump(exclude_none=True) | {"target": target.model_dump(exclude_none=True)}
        )
        if target_identity(candidate) not in approved:
            continue
        timeout_ms = probe_timeout()
        if timeout_ms is None:
            return None
        if step.action == "click":
            check_click_name(candidate, current)
        authorized = authorize_step(candidate, base_url=base_url, policy=policy, secrets=secrets)
        if target_problem(page, candidate, timeout_ms, witness=witness) is None:
            return authorized
    return None


def batch_context_changed(previous: dict, current: dict) -> bool:
    if previous == current:
        return False

    def ignore_stable_aliases(observation):
        # Names and labels can change while a stable ID retains the same context.
        stable_labels = {
            item.get("label") for item in observation.get("inputs", []) if item.get("test_id")
        }
        normalized = observation | {
            "labels": [label for label in observation.get("labels", []) if label not in stable_labels],
        }
        for group in ("buttons", "inputs", "links"):
            normalized[group] = [
                {key: value for key, value in item.items() if key not in {"name", "label"}}
                if item.get("test_id") else item
                for item in observation.get(group, [])
            ]
        return normalized

    return ignore_stable_aliases(previous) != ignore_stable_aliases(current)
