
from typing import Annotated, Literal

from pydantic import Field, model_validator

from runner.models import Step, StrictModel


MAX_BATCH_SIZE = 3


class AgentProposal(StrictModel):
    status: Literal["action", "done", "blocked"]
    step: Step | None = None
    steps: Annotated[list[Step], Field(min_length=1, max_length=MAX_BATCH_SIZE)] | None = None

    @model_validator(mode="after")
    def validate_proposal(self):
        if self.status == "action":
            action_fields = self.model_fields_set & {"step", "steps"}
            if len(action_fields) != 1:
                raise ValueError("An action proposal requires exactly one of step or steps")
            if not self.actions:
                raise ValueError("An action proposal requires at least one step")
            if len(self.actions) > 1 and (
                any(step.action != "fill" for step in self.actions[:-1])
                or self.actions[-1].action not in {"fill", "click", "goto"}
            ):
                raise ValueError("Multiple actions require fills with an optional final click or goto")
        elif self.step is not None or self.steps is not None:
            raise ValueError("Only action proposals can contain steps")

        return self

    @property
    def actions(self) -> list[Step]:
        if self.step is not None:
            return [self.step]
        return self.steps or []


def parse_agent_response(raw_json: str) -> AgentProposal:
    return AgentProposal.model_validate_json(raw_json)
