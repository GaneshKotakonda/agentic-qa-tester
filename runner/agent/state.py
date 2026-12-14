
from contextlib import contextmanager
from dataclasses import dataclass, field
from time import perf_counter
from typing import Literal

from runner.agent.schema import MAX_BATCH_SIZE


RunStatus = Literal["PASS", "FAIL", "INCONCLUSIVE"]


@dataclass(frozen=True)
class AgentConfig:
    max_steps: int = 8
    max_duration_seconds: float = 90.0
    action_timeout_ms: int = 5000
    max_batch_size: int = MAX_BATCH_SIZE
    max_api_calls: int | None = None

    def __post_init__(self):
        if self.max_steps < 1:
            raise ValueError("max_steps must be positive")

        if self.max_duration_seconds <= 0:
            raise ValueError(
                "max_duration_seconds must be positive"
            )

        if self.action_timeout_ms <= 0:
            raise ValueError(
                "action_timeout_ms must be positive"
            )
        if not 1 <= self.max_batch_size <= MAX_BATCH_SIZE:
            raise ValueError(f"max_batch_size must be between 1 and {MAX_BATCH_SIZE}")
        if self.max_api_calls is not None and self.max_api_calls < 1:
            raise ValueError("max_api_calls must be positive")


@dataclass
class RunTimings:
    planning_calls: int = 0
    observation_ms: float = 0.0
    prompt_ms: float = 0.0
    planning_ms: float = 0.0
    validation_ms: float = 0.0
    authorization_ms: float = 0.0
    execution_ms: float = 0.0
    verification_ms: float = 0.0
    local_recovery_attempts: int = 0
    local_recoveries: int = 0
    replanning_attempts: int = 0
    recovery_ms: float = 0.0

    @contextmanager
    def measure(self, phase: str):
        started = perf_counter()
        try:
            yield
        finally:
            setattr(self, phase, getattr(self, phase) + (perf_counter() - started) * 1000)


@dataclass
class ActionRecord:
    index: int
    action: str
    status: Literal["OK", "ERROR"]
    duration_ms: float
    error_type: str | None = None


@dataclass
class RunDiagnostics:
    failure_category: str | None = None
    policy_rule: str | None = None
    failed_action_index: int | None = None
    proposed_actions: int = 0
    model_response: str = "not_requested"
    locator_status: str = "not_checked"


@dataclass
class AgentRunResult:
    status: RunStatus
    reason: str
    steps_executed: int
    elapsed_seconds: float
    actions: list[ActionRecord] = field(
        default_factory=list
    )
    verification: Literal[
        "not_run", "passed", "assertion_failed", "timed_out", "not_met", "error"
    ] = "not_run"
    timings: RunTimings = field(default_factory=RunTimings)
    diagnostics: RunDiagnostics = field(default_factory=RunDiagnostics)
