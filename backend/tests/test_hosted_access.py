import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from backend.app.hosted_access import configure_hosted_access


@pytest.fixture
def client(tmp_path):
    app = FastAPI()
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "app.js").write_text("dashboard")
    (tmp_path / "index.html").write_text("<html>Dashboard</html>")

    @app.get("/health")
    def health():
        return {"ok": True}

    @app.post("/api/runs")
    def run():
        return {"ok": True}

    configure_hosted_access(app, tmp_path, username="qa", password="test-only-password-12345678")
    return TestClient(app)


def test_routes_are_protected_and_health_is_public(client):
    assert client.get("/health").status_code == 200
    for path in ("/", "/test-runs/123", "/assets/app.js", "/docs", "/openapi.json"):
        assert client.get(path).status_code == 401
    assert client.post("/api/runs").status_code == 401


def test_auth_and_csrf(client):
    auth = ("qa", "test-only-password-12345678")
    assert client.get("/", auth=auth).status_code == 200
    assert client.get("/test-cases/new", auth=auth).status_code == 200
    assert client.post("/api/runs", auth=auth, headers={"Origin": "https://evil.example"}).status_code == 403
    assert client.post("/api/runs", auth=auth, headers={"Origin": "http://testserver"}).status_code == 200
    assert client.get("/assets/app.js", auth=auth).headers["Cache-Control"] == "no-store"


def test_weak_password_fails_closed(tmp_path):
    with pytest.raises(RuntimeError):
        configure_hosted_access(FastAPI(), tmp_path, username="qa", password="weak")
