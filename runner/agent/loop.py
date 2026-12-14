
import logging
import time
from collections.abc import Callable, Mapping

from playwright.sync_api import (
    Error as PlaywrightError,
    Page,
    TimeoutError as PlaywrightTimeoutError,
)
from pydantic import ValidationError

from runner.agent.planner import ProposalSizeError, approved_interactions, plan_next_action
from runner.agent.provider import ProposalProvider, ProposalProviderError
from runner.agent.recovery import (
    INTERACTIONS, PROBE_TIMEOUT_MS, batch_context_changed, check_click_name,
    recover_locator, replan_witness, target_problem,
)
from runner.agent.safety import (
    SafetyPolicy, SafetyViolation, authorize_step, get_origin, redact_payload, redact_text, target_identity,
)
from runner.agent.state import (
    ActionRecord,
    AgentConfig,
    AgentRunResult,
    RunDiagnostics,
    RunTimings,
)
from runner.executor import execute_step
from runner.models import Step, VERIFICATION_ACTIONS
from runner.observation import action_in_observation, observe_page, safe_url


LOGGER = logging.getLogger(__name__)
INTERMEDIATE_CHECK_MS = 100


def run_agent(
    *,
    page: Page,
    base_url: str,
    goal: str,
    success_step: Step,
    provider: ProposalProvider,
    policy: SafetyPolicy,
    secrets: Mapping[str, str],
    cancelled: Callable[[], bool] = lambda: False,
    config: AgentConfig = AgentConfig(),
    observer: Callable = observe_page,
    executor: Callable = execute_step,
    on_action: Callable[[ActionRecord], None] | None = None,
) -> AgentRunResult:

    if success_step.action not in VERIFICATION_ACTIONS:
        raise ValueError(
            "success_step must be a verification action"
        )

    if not goal.strip():
        raise ValueError("goal cannot be empty")

    started = time.perf_counter()
    records: list[ActionRecord] = []
    timings = RunTimings()
    diagnostics = RunDiagnostics()
    action_index = None
    recent_actions: list[str] = []
    verification = "not_run"
    max_api_calls = config.max_api_calls or config.max_steps + 1
    pending_recovery = None
    completed_interactions = set()
    available_placeholders = {
        key for key in policy.secret_targets
        if secrets.get(key) and redact_text(key, secrets.values()) == key
    }

    success_dict = success_step.model_dump(
        mode="json",
        exclude_none=True,
    )

    def finish(status, reason, category=None, *, policy_rule=None):
        diagnostics.failure_category = category
        diagnostics.policy_rule = policy_rule
        diagnostics.failed_action_index = action_index if status != "PASS" else None
        elapsed = time.perf_counter() - started
        LOGGER.info(
            "Agent finished status=%s duration_ms=%.1f planning_calls=%d actions=%d "
            "local_attempts=%d local_recoveries=%d replans=%d recovery_ms=%.1f",
            status, elapsed * 1000, timings.planning_calls, len(records),
            timings.local_recovery_attempts, timings.local_recoveries,
            timings.replanning_attempts, timings.recovery_ms,
        )
        return AgentRunResult(
            status=status,
            reason=reason,
            steps_executed=len(records),
            elapsed_seconds=round(elapsed, 3),
            actions=records,
            verification=verification,
            timings=timings,
            diagnostics=diagnostics,
        )

    def stop_reason() -> str | None:
        if cancelled():
            return "Agent run cancelled"
        if time.perf_counter() - started >= config.max_duration_seconds:
            return "Run time limit reached"
        try:
            if get_origin(page.url) not in policy.allowed_origins:
                return "Browser left the approved application origin"
        except SafetyViolation:
            return "Browser reached an invalid destination"
        return None

    def interruption(reason):
        if reason == "Run time limit reached":
            category = "time_budget"
        elif reason == "Agent run cancelled":
            category = "cancelled"
        elif reason.startswith("Browser"):
            category = "safety_policy"
        else:
            category = "locator"
        return finish("INCONCLUSIVE", reason, category)

    def check_run() -> AgentRunResult | None:
        if reason := stop_reason():
            return interruption(reason)
        return None

    def remaining_ms():
        remaining = config.max_duration_seconds - (time.perf_counter() - started)
        return max(1, int(remaining * 1000))

    def probe_timeout():
        if stop_reason():
            return None
        return min(PROBE_TIMEOUT_MS, config.action_timeout_ms, remaining_ms())

    def execute(data, *, wait=True):
        timeout = min(config.action_timeout_ms, remaining_ms())
        if not wait:
            timeout = min(timeout, INTERMEDIATE_CHECK_MS)
        page.set_default_timeout(timeout)
        if executor is execute_step:
            return execute_step(page, data, base_url, exact=True, timeout_ms=timeout)
        return executor(page, data, base_url)

    try:
        if get_origin(base_url) not in policy.allowed_origins:
            return finish("INCONCLUSIVE", "Safety policy blocked action: base_origin_not_approved",
                          "safety_policy", policy_rule="base_origin_not_approved")
    except SafetyViolation:
        return finish("INCONCLUSIVE", "Safety policy blocked action: invalid_base_url",
                      "safety_policy", policy_rule="invalid_base_url")
    try:
        authorize_step(success_step, base_url=base_url, policy=policy, secrets=secrets)
    except SafetyViolation as exc:
        return finish("INCONCLUSIVE", f"Safety policy blocked verification: {exc.rule}",
                      "safety_policy", policy_rule=exc.rule)

    def verify_success(*, wait: bool) -> AgentRunResult | None:
        nonlocal verification
        if (outcome := check_run()) is not None:
            return outcome
        try:
            with timings.measure("verification_ms"):
                result = execute(success_dict, wait=wait)
        except AssertionError:
            verification = "assertion_failed"
        except PlaywrightTimeoutError:
            verification = "timed_out"
        except Exception as exc:
            verification = "error"
            return finish("INCONCLUSIVE", f"Verification error: {type(exc).__name__}", "verification")
        else:
            if (outcome := check_run()) is not None:
                return outcome
            # The reusable executor returns None when its Playwright assertion passes.
            if result is None or result is True:
                verification = "passed"
                return finish("PASS", "Independent success assertion passed")
            if result is not False:
                verification = "error"
                return finish("INCONCLUSIVE", "Verification error: unexpected executor result", "verification")
            verification = "not_met"
        return check_run()

    def observe():
        with timings.measure("observation_ms"):
            # Fast success probes must not leave their short timeout on DOM reads.
            page.set_default_timeout(min(config.action_timeout_ms, remaining_ms()))
            if observer is observe_page:
                snapshot = observe_page(page, secrets=secrets.values())
            else:
                snapshot = observer(page)
            return redact_payload(snapshot, secrets.values())

    def page_state():
        # A same-URL reload also invalidates a plan made for the previous document.
        return page.url, page.evaluate("performance.timeOrigin")

    if (outcome := verify_success(wait=False)) is not None:
        return outcome

    while len(records) < config.max_steps:
        action_index = len(records) + 1 if pending_recovery else None
        if (outcome := check_run()) is not None:
            return outcome
        if timings.planning_calls >= max_api_calls:
            return finish("INCONCLUSIVE", "Gemini API call limit reached", "request_budget")

        recovery = pending_recovery
        pending_recovery = None
        recovery_context = None
        if recovery is not None:
            failed_step, failed_problem, expected_state, prior_observation = recovery
            target = failed_step.target
            recovery_context = redact_text(
                f"The {failed_step.action} target {target.by}={target.value} "
                f"(name={target.name}) could not be resolved: {failed_problem}. "
                "The action was not performed. Completed actions should not be repeated.",
                secrets.values(),
            )

        planning_started = time.perf_counter()
        observation_before = timings.observation_ms
        prompt_before = timings.prompt_ms
        planning_before = timings.planning_ms
        validation_before = timings.validation_ms
        planning_error = None
        planning_failure = None
        try:
            state = page_state()
            if recovery is not None and state != expected_state:
                return finish("INCONCLUSIVE", "Page navigated before locator replanning", "stale_page")
            observation = observe()
            if (outcome := check_run()) is not None:
                return outcome
            proposal = plan_next_action(
                redact_text(goal, secrets.values()),
                observation,
                provider,
                history=recent_actions,
                request_timeout_ms=remaining_ms(),
                max_batch_size=1 if recovery else config.max_batch_size,
                recovery_context=recovery_context,
                interaction_options=approved_interactions(observation, policy, available_placeholders),
                timings=timings,
            )
        except ProposalProviderError as exc:
            diagnostics.model_response = "provider_error"
            planning_failure = "provider"
            planning_error = redact_text(str(exc), secrets.values())
        except ProposalSizeError:
            diagnostics.model_response = "invalid"
            planning_failure = "invalid_proposal"
            planning_error = "Proposal exceeds the configured batch size"
        except ValidationError as exc:
            diagnostics.model_response = "invalid"
            planning_failure = "invalid_proposal"
            errors = exc.errors(include_input=False, include_context=False, include_url=False)
            reason = "AgentProposal validation failed"
            if any(error["type"] == "json_invalid" for error in errors):
                reason = "Provider returned invalid JSON"
            planning_error = reason
        except PlaywrightTimeoutError:
            planning_failure = "observation"
            planning_error = "Playwright timed out while observing the page"
        except Exception as exc:
            planning_failure = "planning"
            planning_error = type(exc).__name__
        finally:
            if recovery is not None:
                timings.recovery_ms += (time.perf_counter() - planning_started) * 1000
            LOGGER.info(
                "Planning cycle calls=%d cycle_ms=%.1f observation_ms=%.1f prompt_ms=%.1f "
                "planning_ms=%.1f validation_ms=%.1f",
                timings.planning_calls, (time.perf_counter() - planning_started) * 1000,
                timings.observation_ms - observation_before, timings.prompt_ms - prompt_before,
                timings.planning_ms - planning_before, timings.validation_ms - validation_before,
            )

        if planning_error is not None:
            return finish("INCONCLUSIVE", f"Planning error: {planning_error}", planning_failure)
        diagnostics.model_response = proposal.status
        diagnostics.proposed_actions += len(proposal.actions)
        if (outcome := check_run()) is not None:
            return outcome
        if proposal.status == "blocked":
            reason = "Gemini could not resolve the target" if recovery else "Agent could not choose a safe action"
            return finish("INCONCLUSIVE", reason, "locator_recovery" if recovery else "model_blocked")
        if proposal.status == "done":
            if (outcome := verify_success(wait=True)) is not None:
                return outcome
            return finish("INCONCLUSIVE", "Agent said done, but success was not verified", "verification")

        actions = proposal.actions
        if recovery is not None:
            replacement = actions[0]
            if replacement.action != failed_step.action or replacement.value != failed_step.value:
                return finish("INCONCLUSIVE", "Recovery must preserve the unresolved action and fill value", "locator_recovery")
        for position, proposed_step in enumerate(actions):
            if len(records) == config.max_steps:
                break
            action_index = len(records) + 1
            diagnostics.locator_status = "not_checked"
            if (outcome := check_run()) is not None:
                return outcome

            try:
                if page_state() != state:
                    if recovery is not None:
                        return finish("INCONCLUSIVE", "Page navigated during locator replanning", "stale_page")
                    break
            except PlaywrightError:
                return finish("INCONCLUSIVE", "Page became unavailable before execution", "stale_page")

            authorization_started = time.perf_counter()
            try:
                with timings.measure("authorization_ms"):
                    step = authorize_step(proposed_step, base_url=base_url, policy=policy, secrets=secrets)
            except SafetyViolation as exc:
                return finish("INCONCLUSIVE", f"Safety policy blocked action: {exc.rule}",
                              "safety_policy", policy_rule=exc.rule)
            authorization_ms = (time.perf_counter() - authorization_started) * 1000

            try:
                if (len(actions) > 1 or recovery is not None) and not action_in_observation(
                    proposed_step, observation, base_url=base_url, page_url=state[0]
                ):
                    return finish("INCONCLUSIVE", "Batch or recovery action was not supported by the observation", "unobserved_target")

                current = observe() if len(actions) > 1 or recovery is not None else observation
                witness = None
                if recovery is not None:
                    if step.target.by == "text" or (state, step.action, target_identity(step)) in completed_interactions:
                        return finish("INCONCLUSIVE", "Recovery target would repeat completed work or use a text locator", "locator_recovery")
                    witness = replan_witness(failed_step, step, prior_observation, current, failed_problem)
                    if witness is None:
                        return finish("INCONCLUSIVE", "Recovery could not identify the intended control", "locator_recovery")
                timeout_ms = probe_timeout()
                if timeout_ms is None:
                    return interruption(stop_reason() or "Target probe interrupted")
                problem = (
                    target_problem(page, proposed_step, timeout_ms, witness=witness)
                    if step.action in INTERACTIONS else None
                )
                if step.action in INTERACTIONS:
                    diagnostics.locator_status = problem or "unique"
                material_change = batch_context_changed(observation, current)
                feedback_changed = any(
                    observation.get(key) != current.get(key) for key in ("headings", "alerts")
                )
                if (outcome := check_run()) is not None:
                    return outcome
                if material_change and (problem is None or feedback_changed):
                    if position == 0:
                        return finish("INCONCLUSIVE", "Page changed before the action could be executed", "stale_page")
                    break

                if problem is not None:
                    if recovery is not None:
                        return finish("INCONCLUSIVE", f"Recovery target could not be resolved: {problem}", "locator_recovery")
                    timings.local_recovery_attempts += 1
                    with timings.measure("recovery_ms"):
                        if current is observation:
                            current = observe()
                            if any(observation.get(key) != current.get(key) for key in ("headings", "alerts")):
                                return finish("INCONCLUSIVE", "Page feedback changed before locator recovery", "stale_page")
                        if (outcome := check_run()) is not None:
                            return outcome
                        if page_state() != state:
                            break
                        recovered = recover_locator(
                            page, proposed_step, observation, current, base_url=base_url,
                            policy=policy, secrets=secrets, probe_timeout=probe_timeout,
                        )
                    if (outcome := check_run()) is not None:
                        return outcome
                    if recovered is None:
                        pending_recovery = proposed_step, problem, state, observation
                        break
                    step = recovered
                    timings.local_recoveries += 1
                    diagnostics.locator_status = "recovered"
                    material_change = batch_context_changed(observation, current)

                if step.action == "click":
                    check_click_name(step, current)
                if page_state() != state:
                    if recovery is not None:
                        return finish("INCONCLUSIVE", "Page navigated during locator replanning", "stale_page")
                    break
            except SafetyViolation as exc:
                return finish("INCONCLUSIVE", f"Safety policy blocked recovery: {exc.rule}",
                              "safety_policy", policy_rule=exc.rule)
            except PlaywrightError:
                return finish("INCONCLUSIVE", "Page or target became unavailable before execution", "stale_page")

            if (outcome := check_run()) is not None:
                return outcome
            data = step.model_dump(mode="json", exclude_none=True)
            execution_started = time.perf_counter()
            error_type = None
            try:
                execute(data)
            except Exception as exc:
                error_type = type(exc).__name__
            duration = (time.perf_counter() - execution_started) * 1000
            timings.execution_ms += duration
            records.append(ActionRecord(
                index=len(records) + 1,
                action=step.action,
                status="ERROR" if error_type else "OK",
                duration_ms=round(duration, 1),
                error_type=error_type,
            ))
            if on_action is not None:
                on_action(records[-1])
            LOGGER.info("Action index=%d action=%s status=%s authorization_ms=%.1f execution_ms=%.1f",
                        len(records), step.action, records[-1].status, authorization_ms, duration)

            if (outcome := check_run()) is not None:
                return outcome
            if error_type:
                if step.action == "click":
                    return finish("INCONCLUSIVE", f"Click outcome is uncertain: {error_type}", "uncertain_click")
                return finish("FAIL", f"Browser action failed: {error_type}", "browser_action")

            # Record selectors and navigation paths without entered values.
            target = step.target
            if step.action in INTERACTIONS:
                completed_interactions.add((state, step.action, target_identity(step)))
            description = step.action
            if target is not None:
                description += f": {target.by}={target.value}"
                if target.name:
                    description += f" name={target.name}"
            elif proposed_step.path:
                description += f": {safe_url(proposed_step.path, secrets.values())}"
            recent_actions.append(redact_text(description, secrets.values())[:120])

            wait_for_goal = (
                step.action in {"click", "goto"}
                or page.url != state[0]
                or len(records) == config.max_steps
            )
            if (outcome := verify_success(wait=wait_for_goal)) is not None:
                return outcome
            action_index = None
            if material_change:
                break

    return finish("INCONCLUSIVE", "Maximum number of actions reached", "action_budget")
