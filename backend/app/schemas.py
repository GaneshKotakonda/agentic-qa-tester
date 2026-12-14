from datetime import datetime
from typing import Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    field_validator,
    model_validator,
)

from runner.models import Step, VERIFICATION_ACTIONS as ASSERTION_ACTIONS


class TestCaseCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    base_url: HttpUrl

    mode: Literal["ai", "structured"] = "ai"

    goal: str | None = Field(
        default=None,
        max_length=2000,
    )

    steps: list[Step] = Field(
        default_factory=list,
        max_length=30,
    )

    success_step: Step

    @field_validator("name")
    @classmethod
    def nonempty_name(cls, value: str) -> str:
        value = value.strip()

        if not value:
            raise ValueError("name cannot be empty")

        return value

    @field_validator("goal")
    @classmethod
    def nonempty_goal(
        cls, value: str | None
    ) -> str | None:

        if value is not None and not value.strip():
            raise ValueError("goal cannot be blank")

        return value.strip() if value is not None else None

    @field_validator("base_url")
    @classmethod
    def no_credentials_in_url(
        cls, value: HttpUrl
    ) -> HttpUrl:

        if value.username or value.password:
            raise ValueError(
                "credentials must not appear in base_url"
            )

        if value.query or value.fragment:
            raise ValueError(
                "base_url must not include query or fragment"
            )

        return value

    @model_validator(mode="after")
    def check_mode_and_assertion(self):

        if self.success_step.action not in ASSERTION_ACTIONS:
            raise ValueError(
                "success_step must be a verification action"
            )

        if self.mode == "ai" and not self.goal:
            raise ValueError(
                "AI test cases require a goal"
            )

        if self.mode == "structured" and not self.steps:
            raise ValueError(
                "Structured test cases require steps"
            )

        return self


class TestCaseRecord(TestCaseCreate):
    id: str
    created_at: datetime


class RunCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    test_case_id: str = Field(strict=True, min_length=1, max_length=40)


RunMode = Literal["ai", "structured"]
Verification = Literal["not_run", "passed", "assertion_failed", "timed_out", "not_met", "error"]
StepError = Literal["assertion_failed", "action_timeout", "browser_action"]
StepAction = Literal["goto", "fill", "click", "assert_visible", "assert_text", "wait_for_url"]
RunError = Literal[
    "assertion_failed", "action_timeout", "browser_action", "browser_unavailable",
    "provider_unconfigured", "provider", "invalid_proposal", "model_blocked",
    "safety_policy", "verification", "time_budget", "request_budget", "action_budget",
    "cancelled", "locator", "observation", "planning", "locator_recovery", "stale_page",
    "unobserved_target", "uncertain_click", "runner_timeout", "runner_crash",
    "runner_cancelled", "runner_interrupted", "runner_io", "missing_result", "invalid_result",
]


class RunStepResult(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    step_index: int = Field(ge=1, le=50)
    action: StepAction
    status: Literal["passed", "failed"]
    duration_ms: float = Field(ge=0, allow_inf_nan=False)
    error_code: StepError | None = None

    @model_validator(mode="after")
    def check_error(self):
        if (self.status == "failed") != (self.error_code is not None):
            raise ValueError("A failed step requires an error code")
        return self


class RunOutcome(BaseModel):
    """Allowlisted result exchanged with the managed subprocess."""

    model_config = ConfigDict(extra="forbid", strict=True)

    status: Literal["passed", "failed", "inconclusive"]
    verification: Verification
    error_code: RunError | None = None
    steps: list[RunStepResult] = Field(default_factory=list, max_length=31)

    @model_validator(mode="after")
    def check_outcome(self):
        if self.status == "passed":
            if self.verification != "passed" or self.error_code or any(
                step.status != "passed" for step in self.steps
            ):
                raise ValueError("PASS requires successful verification and steps")
        elif not self.error_code or self.verification == "passed":
            raise ValueError("An unsuccessful run requires an error code")
        if [step.step_index for step in self.steps] != list(range(1, len(self.steps) + 1)):
            raise ValueError("Step indices must be consecutive")
        return self


class CiSource(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    repository: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_.-]{1,100}$")
    pr_number: int = Field(gt=0, le=2_147_483_647)
    commit_sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    github_run_id: str = Field(pattern=r"^[1-9][0-9]{0,19}$")
    run_attempt: int = Field(default=1, gt=0, le=2_147_483_647)

    @field_validator("repository")
    @classmethod
    def canonical_repository(cls, repository):
        if repository.split("/")[1] in {".", ".."}:
            raise ValueError("Invalid GitHub repository name")
        return repository.lower()


class RunRecord(BaseModel):
    id: str
    test_case_id: str | None = None
    source: Literal["local", "github_ci"] = "local"
    ci: CiSource | None = None
    case_name: str | None = None

    status: Literal[
        "queued",
        "running",
        "passed",
        "failed",
        "inconclusive",
    ]

    created_at: datetime


class RunDetail(RunRecord):
    mode: RunMode | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    duration_ms: float | None = None
    verification: Verification | None = None
    error_code: str | None = None
    artifact_dir: str | None = None
    result_path: str | None = None
    steps: list[RunStepResult] = Field(default_factory=list)
    artifacts: list[Literal["result.json", "failure.png", "trace.zip"]] = Field(default_factory=list)
