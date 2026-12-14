
import json
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest
from google import genai
from google.genai import types
from google.genai.errors import ClientError

from runner.agent.demo import BASE_URL, DEMO_POLICY
from runner.agent.loop import run_agent
from runner.agent.planner import plan_next_action
from runner.agent.provider import GeminiProvider
from runner.models import Step


def test_gemini_sends_json_schema_and_validates_structured_reply():
    payload = {
        "status": "action",
        "step": {
            "action": "assert_text",
            "target": {"by": "test_id", "value": "login-title"},
            "assertion": {"expected": "Sign in"},
        },
    }

    def respond(request):
        assert request.url.path.endswith("/models/gemini-3.5-flash-lite:generateContent")
        assert request.extensions["timeout"]["read"] == pytest.approx(1.25)
        config = json.loads(request.content)["generationConfig"]
        assert config["responseMimeType"] == "application/json"
        assert "responseSchema" not in config
        schema = config["responseJsonSchema"]
        assert schema["properties"]["status"]["enum"] == ["action", "done", "blocked"]
        steps_schema = schema["properties"]["steps"]["anyOf"][0]
        assert steps_schema["minItems"] == 1 and steps_schema["maxItems"] == 2
        assert steps_schema["items"] == {"$ref": "#/$defs/Step"}
        assert schema["required"] == ["status"]
        assert schema["additionalProperties"] is False
        definitions = schema["$defs"]
        for name in ("Step", "Target", "Assertion"):
            assert definitions[name]["additionalProperties"] is False
        assert definitions["Step"]["properties"]["action"]["enum"] == [
            "goto", "fill", "click", "assert_visible", "assert_text", "wait_for_url",
        ]

        return httpx.Response(200, json={
            "candidates": [{
                "content": {"parts": [{"text": json.dumps(payload)}]},
                "finishReason": "STOP",
            }],
            "usageMetadata": {"promptTokenCount": 100, "candidatesTokenCount": 40, "totalTokenCount": 140},
        })

    options = types.HttpOptions(client_args={"transport": httpx.MockTransport(respond)})
    with genai.Client(api_key="offline-test-key", vertexai=False, http_options=options) as client:
        provider = GeminiProvider(model="gemini-3.5-flash-lite", client=client)
        proposal = plan_next_action(
            "Check the login heading text", {}, provider, request_timeout_ms=1250, max_batch_size=2,
        )

    assert proposal.status == "action"
    assert proposal.step.action == "assert_text"
    assert proposal.step.target.value == "login-title"
    assert proposal.step.assertion.expected == "Sign in"
    assert proposal.step.assertion.mode == "exact"
    assert provider.request_count == 1
    assert provider.token_usage == {"prompt_tokens": 100, "candidate_tokens": 40, "total_tokens": 140}


def test_gemini_rejects_empty_response():
    fake_models = SimpleNamespace(
        generate_content=lambda **kwargs: (
            SimpleNamespace(text=None)
        )
    )

    client = SimpleNamespace(models=fake_models)
    provider = GeminiProvider(client=client)

    with pytest.raises(ValueError):
        provider.generate(
            system_prompt="Test",
            user_prompt="Test",
        )


def run_with_gemini(generate_content):
    provider = GeminiProvider(client=SimpleNamespace(models=SimpleNamespace(
        generate_content=generate_content,
    )))
    executor = Mock(return_value=False)
    page = Mock(url=BASE_URL)
    result = run_agent(
        page=page,
        base_url="http://localhost:5173",
        goal="Navigate to the login page",
        success_step=Step(action="wait_for_url", path="/login"),
        provider=provider, policy=DEMO_POLICY, secrets={},
        observer=lambda page: {},
        executor=executor,
    )
    executor.assert_called_once_with(  # Only the independent success check ran.
        page, {"action": "wait_for_url", "path": "/login"}, "http://localhost:5173",
    )
    assert result.status == "INCONCLUSIVE"
    assert result.steps_executed == 0
    assert result.actions == []
    return result.reason


@pytest.mark.parametrize(
    "code, status, message, diagnostic",
    [
        (401, "UNAUTHENTICATED", "API key not valid", "authentication failed"),
        (400, "INVALID_ARGUMENT", "API key not valid", "authentication failed"),
        (403, "PERMISSION_DENIED", "Permission denied", "permission denied"),
        (404, "NOT_FOUND", "Model not found", "GEMINI_MODEL"),
        (429, "RESOURCE_EXHAUSTED", "Quota exceeded", "quota or rate limit"),
        (400, "INVALID_ARGUMENT", "Invalid responseSchema", "response schema"),
        (400, "INVALID_ARGUMENT", "Invalid temperature", "request parameters"),
    ],
)
def test_gemini_api_failure_reports_sanitized_diagnostic(code, status, message, diagnostic):
    error = ClientError(code, {"error": {
        "code": code,
        "status": status,
        "message": f"{message} (credential=private-key-example)",
    }})
    reason = run_with_gemini(Mock(side_effect=error))

    assert f"HTTP {code}" in reason
    assert diagnostic in reason
    assert "private-key-example" not in reason


def test_gemini_transport_failure_reports_sanitized_diagnostic():
    reason = run_with_gemini(Mock(side_effect=httpx.ConnectError("private transport details")))
    assert "Gemini transport request failed" in reason
    assert "private transport details" not in reason


@pytest.mark.parametrize(
    "response_text, diagnostic",
    [
        (None, "no action proposal"),
        ('{"status": "private-response-value",', "invalid JSON"),
        ('{"status":"action","step":{"action":"goto","path":"/login",'
         '"value":"private-response-value"}}', "AgentProposal validation failed"),
        ('{"status":"action","step":{"action":"goto","path":"/login",'
         '"target":null}}', "AgentProposal validation failed"),
        ('{"status":"action","step":{"action":"unsupported_action"}}',
         "AgentProposal validation failed"),
        ('{"status":"action","step":{"action":"assert_text",'
         '"target":{"by":"test_id","value":"login-title"},'
         '"assertion":{"expected":""}}}', "AgentProposal validation failed"),
    ],
)
def test_invalid_gemini_response_stops_before_execution(response_text, diagnostic):
    reason = run_with_gemini(Mock(return_value=SimpleNamespace(text=response_text)))

    assert diagnostic in reason
    assert "private-response-value" not in reason
