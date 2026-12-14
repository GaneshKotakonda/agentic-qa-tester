from collections.abc import Mapping

from backend.app.schemas import TestCaseCreate
from runner.agent.demo import DEMO_POLICY
from runner.agent.safety import SafetyViolation, authorize_step, get_origin, redact_payload


CREDENTIAL_ENV = {
    "{{GEMINI_API_KEY}}": "GEMINI_API_KEY",
    "{{LOGIN_EMAIL}}": "QA_LOGIN_EMAIL",
    "{{LOGIN_PASSWORD}}": "QA_LOGIN_PASSWORD",
}
MAX_CASE_BYTES = 32 * 1024
MAX_AI_STEPS = 8
ACTION_TIMEOUT_MS = 5000


def credentials(environment: Mapping[str, str]) -> dict[str, str]:
    return {placeholder: environment.get(key, "") for placeholder, key in CREDENTIAL_ENV.items()}


def reject_raw_credentials(case: TestCaseCreate, secrets: Mapping[str, str]) -> None:
    data = case.model_dump(mode="json", exclude_none=True)
    if redact_payload(data, secrets.values()) != data:
        raise SafetyViolation("raw_credentials_in_case")
    if any(step.action == "fill" and step.value not in DEMO_POLICY.secret_targets for step in case.steps):
        raise SafetyViolation("credential_placeholder_required")


def validate_for_execution(case: TestCaseCreate, secrets: Mapping[str, str]) -> None:
    if get_origin(str(case.base_url)) not in DEMO_POLICY.allowed_origins:
        raise SafetyViolation("base_origin_not_approved")
    if case.mode == "ai" and case.steps:
        raise SafetyViolation("ai_case_has_structured_steps")
    reject_raw_credentials(case, secrets)
    for step in (*case.steps, case.success_step):
        authorize_step(step, base_url=str(case.base_url), policy=DEMO_POLICY, secrets=secrets)
