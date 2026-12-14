
import json

import pytest
from pydantic import ValidationError

from runner.agent.schema import parse_agent_response


@pytest.mark.parametrize(
    "proposal",
    [
        {
            "status": "action",
            "step": {
                "action": "goto",
                "path": "/login"
            }
        },
        {
            "status": "action",
            "step": {
                "action": "click",
                "target": {
                    "by": "role",
                    "value": "button",
                    "name": "Login"
                }
            }
        },
        {
            "status": "done"
        },
        {
            "status": "blocked"
        }
    ]
)
def test_valid_proposals(proposal):
    result = parse_agent_response(
        json.dumps(proposal)
    )

    assert result.status == proposal["status"]


@pytest.mark.parametrize(
    "proposal",
    [
        # Unsupported browser action
        {
            "status": "action",
            "step": {
                "action": "delete_database"
            }
        },

        # Dangerous external navigation
        {
            "status": "action",
            "step": {
                "action": "goto",
                "path": "https://evil.example"
            }
        },

        # Protocol-relative navigation
        {
            "status": "action",
            "step": {
                "action": "goto",
                "path": "//evil.example"
            }
        },

        # Unsupported locator strategy
        {
            "status": "action",
            "step": {
                "action": "click",
                "target": {
                    "by": "xpath",
                    "value": "//button"
                }
            }
        },

        # Missing required action step
        {
            "status": "action"
        },

        # Unsupported status
        {
            "status": "unknown"
        },

        # Completion must not contain an action
        {
            "status": "done",
            "step": {
                "action": "goto",
                "path": "/login"
            }
        },

        # Missing target for fill
        {
            "status": "action",
            "step": {
                "action": "fill",
                "value": "hello"
            }
        },

        # Unexpected reasoning field
        {
            "status": "done",
            "reasoning": "I think it worked"
        },

        # A batch action must be supported by Step
        {
            "status": "action",
            "steps": [
                {"action": "unsupported"}
            ]
        }
    ]
)
def test_invalid_proposals(proposal):
    with pytest.raises(ValidationError):
        parse_agent_response(
            json.dumps(proposal)
        )


def test_malformed_json():
    with pytest.raises(ValidationError):
        parse_agent_response(
            '{"status": "action",'
        )


def test_valid_batch_preserves_order():
    steps = [
        {"action": "fill", "target": {"by": "label", "value": "Name"}, "value": "Example"},
        {"action": "fill", "target": {"by": "label", "value": "City"}, "value": "Pune"},
        {"action": "click", "target": {"by": "role", "value": "button", "name": "Continue"}},
    ]
    result = parse_agent_response(json.dumps({"status": "action", "steps": steps}))
    assert [step.action for step in result.steps] == ["fill", "fill", "click"]


def test_accepts_single_action_batch():
    result = parse_agent_response('{"status":"action","steps":[{"action":"goto","path":"/login"}]}')
    assert result.steps[0].path == "/login"


GOTO = {"action": "goto", "path": "/login"}
FILL = {"action": "fill", "target": {"by": "label", "value": "Name"}, "value": "Example"}


@pytest.mark.parametrize("proposal", [
    {"status": "action", "steps": []},
    {"status": "action", "steps": [FILL] * 4},
    {"status": "action", "steps": [FILL, {"action": "run_script"}]},
    {"status": "action", "steps": [GOTO, FILL]},
    {"status": "action", "steps": [FILL, {"action": "wait_for_url", "path": "/login"}]},
    {"status": "action", "step": GOTO, "steps": [GOTO]},
    {"status": "done", "steps": [GOTO]},
    {"status": "blocked", "steps": []},
])
def test_rejects_malformed_batch(proposal):
    with pytest.raises(ValidationError):
        parse_agent_response(json.dumps(proposal))
