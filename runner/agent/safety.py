
import re
from dataclasses import dataclass, field
from typing import Mapping
from urllib.parse import unquote, urlsplit

from playwright.sync_api import Error as PlaywrightError

from runner.executor import CrossOriginPath, build_url
from runner.models import Step


class SafetyViolation(Exception):
    def __init__(self, rule: str):
        self.rule = rule
        super().__init__(rule)


def get_origin(url: str) -> str:
    try:
        parsed = urlsplit(url)
    except ValueError:
        raise SafetyViolation("invalid_url") from None

    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise SafetyViolation("invalid_url")

    try:
        port = parsed.port
    except ValueError:
        raise SafetyViolation("invalid_port") from None

    if port is None:
        port = 443 if parsed.scheme == "https" else 80

    host = parsed.hostname.lower()
    if ":" in host:
        host = f"[{host}]"

    return f"{parsed.scheme}://{host}:{port}"


TargetIdentity = tuple[str, str] | tuple[str, str, str]


@dataclass(frozen=True)
class SafetyPolicy:
    allowed_origins: frozenset[str]
    allowed_clicks: frozenset[TargetIdentity]
    allowed_fills: frozenset[TargetIdentity]

    # Which credential placeholder may be used
    # with which specific input fields.
    secret_targets: Mapping[
        str, frozenset[TargetIdentity]
    ] = field(default_factory=dict)


DESTRUCTIVE_WORDS = re.compile(
    r"\b("
    r"delete|remove|erase|destroy|"
    r"purchase|pay|transfer|publish|"
    r"reset|send"
    r")\b",
    re.IGNORECASE,
)


def block_destructive_action(label: str):
    words = re.sub(r"(?<=[a-z])(?=[A-Z])|_", " ", label)
    if DESTRUCTIVE_WORDS.search(words):
        raise SafetyViolation("destructive_action")


def target_identity(step: Step) -> TargetIdentity:
    target = step.target

    if target is None:
        raise SafetyViolation("missing_target")

    # Bind both the role and its exact accessible name.
    if target.by == "role":
        if not target.name:
            raise SafetyViolation("missing_role_name")
        return ("role", target.value, target.name)

    return (target.by, target.value)


def authorize_step(
    step: Step,
    *,
    base_url: str,
    policy: SafetyPolicy,
    secrets: Mapping[str, str],
) -> Step:

    data = step.model_dump(mode="json", exclude_none=True)
    if redact_payload(data, secrets.values()) != data:
        raise SafetyViolation("raw_credential_proposal")

    # Only relative application paths are allowed.
    if step.action in {"goto", "wait_for_url"}:
        path = step.path or ""

        if (
            not path.startswith("/")
            or path.startswith("//")
            or any(ord(char) < 32 for char in path)
            or "\\" in path
        ):
            raise SafetyViolation("unsafe_navigation")

        try:
            destination = build_url(base_url, path)
        except CrossOriginPath:
            raise SafetyViolation("cross_origin_navigation") from None
        except ValueError:
            raise SafetyViolation("unsafe_navigation") from None

        if get_origin(destination) not in policy.allowed_origins:
            raise SafetyViolation("cross_origin_navigation")
        if step.action == "goto":
            block_destructive_action(unquote(path))

    if step.action == "click":
        identity = target_identity(step)
        block_destructive_action(identity[-1])

        if identity not in policy.allowed_clicks:
            raise SafetyViolation("click_not_approved")

    if step.action == "fill":
        identity = target_identity(step)

        if identity not in policy.allowed_fills:
            raise SafetyViolation("fill_not_approved")

        value = step.value or ""

        if value in policy.secret_targets or value in secrets:
            allowed = policy.secret_targets.get(
                value, frozenset()
            )

            if identity not in allowed or not secrets.get(value):
                raise SafetyViolation(
                    "credential_target_not_approved"
                )

            # Replace a safe placeholder locally.
            data["value"] = secrets[value]

            return Step.model_validate(data)

        if any(identity in targets for targets in policy.secret_targets.values()):
            raise SafetyViolation("credential_placeholder_required")

    return step


def redact_text(text: str, secrets) -> str:
    for secret in sorted(
        (s for s in secrets if s),
        key=len,
        reverse=True,
    ):
        text = text.replace(secret, "[REDACTED]")
    return text


def redact_payload(data, secrets):
    if isinstance(data, str):
        return redact_text(data, secrets)

    if isinstance(data, (list, tuple)):
        return [
            redact_payload(item, secrets)
            for item in data
        ]

    if isinstance(data, dict):
        return {
            (redact_text(key, secrets) if isinstance(key, str) else key): redact_payload(value, secrets)
            for key, value in data.items()
        }

    return data


def attach_network_guard(context, policy: SafetyPolicy):
    def intercept(route):
        try:
            if (
                get_origin(route.request.url)
                in policy.allowed_origins
            ):
                # Playwright routes the first request of a redirect chain only.
                # Resolve an approved request without following redirects.
                response = route.fetch(max_redirects=0, timeout=5000)
                try:
                    if 300 <= response.status < 400:
                        route.abort()
                    else:
                        route.fulfill(response=response)
                finally:
                    response.dispose()
                return
        except (SafetyViolation, PlaywrightError):
            pass

        route.abort()

    context.route("**/*", intercept)
    context.route_web_socket("**/*", lambda socket: socket.close())
