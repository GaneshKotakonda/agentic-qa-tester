"""A single-user, password-protected hosted demo boundary."""
import base64
import hmac
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles


def configure_hosted_access(app: FastAPI, dashboard_dir: Path, *, username: str, password: str) -> None:
    if not username or ":" in username or len(password) < 24:
        raise RuntimeError("Configure a strong QA_DASHBOARD_PASSWORD (24+ characters)")
    expected = "Basic " + base64.b64encode(f"{username}:{password}".encode()).decode()

    @app.middleware("http")
    async def protect(request: Request, call_next):
        if request.method == "GET" and request.url.path == "/health":
            return await call_next(request)
        supplied = request.headers.get("authorization", "")
        if not hmac.compare_digest(supplied.encode(), expected.encode()):
            return JSONResponse(
                {"detail": "Dashboard authentication required"}, status_code=401,
                headers={"WWW-Authenticate": 'Basic realm="Agentic QA Tester", charset="UTF-8"',
                         "Cache-Control": "no-store"},
            )
        # Prevent cross-site mutation using a browser's cached Basic credentials.
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            origin = request.headers.get("origin")
            host = request.headers.get("host", "")
            if (request.headers.get("sec-fetch-site") == "cross-site"
                    or (origin is not None and origin not in {f"https://{host}", f"http://{host}"})):
                return JSONResponse({"detail": "Cross-origin request denied"}, status_code=403)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        return response

    app.mount("/assets", StaticFiles(directory=dashboard_dir / "assets"), name="dashboard-assets")

    @app.get("/", include_in_schema=False)
    @app.get("/test-cases", include_in_schema=False)
    @app.get("/test-cases/new", include_in_schema=False)
    @app.get("/test-runs", include_in_schema=False)
    @app.get("/test-runs/{run_id}", include_in_schema=False)
    def dashboard(run_id: str | None = None):
        return FileResponse(dashboard_dir / "index.html")
