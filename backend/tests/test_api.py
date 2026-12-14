
import pytest

from fastapi.testclient import TestClient
from backend.app.main import create_app


@pytest.fixture
def client():
    with TestClient(create_app(database_url="sqlite://")) as test_client:
        yield test_client


def valid_case():
    return {
        "name": "Login to Dashboard",
        "base_url": "http://localhost:5173",
        "mode": "ai",
        "goal": "Log in and check the Dashboard appears",
        "success_step": {
            "action": "assert_visible",
            "target": {
                "by": "test_id",
                "value": "dashboard-title",
            },
        },
    }


def test_health(client):
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


@pytest.mark.parametrize("origin", ["http://localhost:5174", "http://127.0.0.1:5174"])
def test_dashboard_origin_can_create_and_list_cases(client, origin):
    response = client.options("/api/test-cases", headers={
        "Origin": origin,
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "content-type",
    })
    assert response.status_code == 200
    assert response.headers["Access-Control-Allow-Origin"] == origin
    assert "Access-Control-Allow-Credentials" not in response.headers

    response = client.get("/api/runs", headers={"Origin": origin})
    assert response.headers["Access-Control-Allow-Origin"] == origin


@pytest.mark.parametrize("origin", ["http://localhost:5173", "http://localhost:5175", "https://example.test"])
def test_other_origins_are_not_approved_for_cors(client, origin):
    response = client.options("/api/test-cases", headers={
        "Origin": origin,
        "Access-Control-Request-Method": "POST",
    })
    assert response.status_code == 400
    assert "Access-Control-Allow-Origin" not in response.headers


def test_cases_start_empty(client):
    response = client.get("/api/test-cases")

    assert response.status_code == 200
    assert response.json() == []


def test_create_list_and_get_case(client):
    response = client.post(
        "/api/test-cases",
        json=valid_case(),
    )

    assert response.status_code == 201

    created = response.json()

    assert created["name"] == "Login to Dashboard"
    assert created["id"]
    assert created["created_at"]

    cases = client.get("/api/test-cases").json()

    assert len(cases) == 1

    detail = client.get(
        f"/api/test-cases/{created['id']}"
    )

    assert detail.status_code == 200
    assert detail.json() == created


def test_invalid_action_rejected(client):
    data = valid_case()

    data["success_step"] = {
        "action": "delete_database"
    }

    response = client.post(
        "/api/test-cases",
        json=data,
    )

    assert response.status_code == 422


def test_non_verification_step_rejected(client):
    data = valid_case()

    data["success_step"] = {
        "action": "click",
        "target": {
            "by": "test_id",
            "value": "login-button",
        },
    }

    response = client.post(
        "/api/test-cases",
        json=data,
    )

    assert response.status_code == 422


def test_missing_goal_rejected(client):
    data = valid_case()
    data["goal"] = " "

    response = client.post(
        "/api/test-cases",
        json=data,
    )

    assert response.status_code == 422


def test_unknown_test_case(client):
    response = client.get(
        "/api/test-cases/does-not-exist"
    )

    assert response.status_code == 404


def test_runs_read_endpoints(client):
    runs = client.get("/api/runs")

    assert runs.status_code == 200
    assert runs.json() == []

    missing = client.get("/api/runs/missing")

    assert missing.status_code == 404


def test_structured_case_requires_steps(client):
    data = valid_case()
    data["mode"] = "structured"

    response = client.post(
        "/api/test-cases",
        json=data,
    )

    assert response.status_code == 422


def test_apps_have_independent_stores():
    with (
        TestClient(create_app(database_url="sqlite://")) as first,
        TestClient(create_app(database_url="sqlite://")) as second,
    ):
        response = first.post(
            "/api/test-cases",
            json=valid_case(),
        )

        assert response.status_code == 201
        assert second.get(
            "/api/test-cases"
        ).json() == []


def test_malformed_request_does_not_echo_body_or_unknown_keys(client, monkeypatch):
    key = 'private-audit-value'
    unknown = 'another-private-audit-value'
    monkeypatch.setenv('GEMINI_API_KEY', key)
    response = client.post('/api/runs', json={'test_case_id': [key], unknown: key})
    assert response.status_code == 422
    assert key not in response.text and unknown not in response.text
    errors = response.json()['detail']
    assert any(item['loc'] == ['body', 'test_case_id'] for item in errors)
    assert all('input' not in item and 'ctx' not in item for item in errors)
