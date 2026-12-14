# Local Agentic QA Tester setup

Use macOS or Linux and a Node version supported by `web/package.json`. The release validation used Python 3.14 and Node.js 22.23.1. Run the commands below from the repository root. PostgreSQL keeps test cases and run history. FastAPI starts the Playwright worker when you click **Run Test**.

## 1. Start PostgreSQL

On macOS with Homebrew, start the PostgreSQL version you installed. For example, use `brew services start postgresql@18`. On a Linux system with a PostgreSQL systemd service, use `sudo systemctl start postgresql`. Verify readiness with `pg_isready -h 127.0.0.1 -p 5432`.

As a PostgreSQL administrator, create a local role and databases if you are setting up a fresh instance. `createuser --pwprompt` prompts for the role password without echoing it.

```sh
createuser --login --pwprompt qa_local
createdb --owner=qa_local agentic_qa
createdb --owner=qa_local agentic_qa_test
```

Set these in the repository root `.env` for FastAPI. Adjust the database role and database name if you use an existing local setup.

| Variable | Purpose |
| --- | --- |
| `DB_USER` | Local PostgreSQL role, such as `qa_local` |
| `DB_PASSWORD` | PostgreSQL role password |
| `DB_NAME` | Application database, such as `agentic_qa` |
| `DB_HOST` | Defaults to `127.0.0.1` |
| `DB_PORT` | Defaults to `5432` |
| `GEMINI_API_KEY` | Server-side Gemini key for AI runs |
| `GEMINI_MODEL` | Optional Gemini model override. The current default is `gemini-3.5-flash-lite`. |
| `QA_LOGIN_EMAIL`, `QA_LOGIN_PASSWORD` | Demo account values used by credential placeholders |
| `PLAYWRIGHT_BROWSERS_PATH` | Optional location for installed Playwright browser binaries |

The demo sign-in page displays the demo account values. Use `{{LOGIN_EMAIL}}` and `{{LOGIN_PASSWORD}}` in test definitions. Keep credentials in the backend environment. Vite exposes only the public API address, `VITE_API_URL`.

## 2. Install Python dependencies and start FastAPI

Use the existing `.venv` if it already has these dependencies.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install fastapi uvicorn sqlalchemy 'psycopg[binary]' python-dotenv google-genai httpx playwright pytest
.venv/bin/python -m playwright install chromium
.venv/bin/python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
```

FastAPI creates the application tables at startup. `curl http://127.0.0.1:8000/health` checks API readiness.

## 3. Start the demo application

In a separate terminal, build and serve the demo at the approved origin, `http://localhost:5173`.

```sh
npm ci --prefix demo-app
npm --prefix demo-app run build
npm --prefix demo-app run preview -- --host localhost --port 5173 --strictPort
```

## 4. Start the React dashboard

In another terminal, run the dashboard on `http://localhost:5174`.

```sh
npm ci --prefix web
npm --prefix web run dev -- --host localhost
```

To use a different local API port, copy `web/.env.example` to `web/.env.local`, set `VITE_API_URL` to the API origin, and restart Vite. The FastAPI CORS allowlist includes `http://localhost:5174` and `http://127.0.0.1:5174`.

## 5. Run a test and inspect the result

Create a test case with website URL `http://localhost:5173`. For an AI login test, ask the agent to log in with the two credential placeholders and use an explicit success assertion on the `dashboard-title` test ID. Save the case and click **Run Test**. The dashboard follows the run ID until it shows **PASS**, **FAIL**, or **INCONCLUSIVE**. Run Details shows verification, step results, durations, and any available evidence.

The API starts the managed subprocess and enforces the local origin and execution budgets. For manual runner debugging, the deterministic entry point is `.venv/bin/python -m runner.cli --base-url http://localhost:5173 --spec <spec-file>` and the AI demo entry point is `.venv/bin/python -m runner.agent.demo`. Manual runs write separate artifacts and do not create dashboard run history.

API evidence lives in `artifacts/api/<run-id>/`. Failure screenshots mask demo credentials and form fields. Traces cover final read-only diagnostics. Open a downloaded trace locally with `.venv/bin/python -m playwright show-trace /path/to/trace.zip`.

### API example

Create a case that checks the local login form. Copy the returned `id` from the response.

```sh
curl -sS http://127.0.0.1:8000/api/test-cases \
  -H 'Content-Type: application/json' \
  --data '{"name":"Login form smoke","base_url":"http://localhost:5173","mode":"structured","steps":[{"action":"goto","path":"/login"}],"success_step":{"action":"assert_visible","target":{"by":"test_id","value":"login-button"}}}'

curl -i http://127.0.0.1:8000/api/runs \
  -H 'Content-Type: application/json' \
  --data '{"test_case_id":"REPLACE_WITH_CASE_ID"}'

curl -sS http://127.0.0.1:8000/api/runs/REPLACE_WITH_RUN_ID
```

Run admission returns HTTP 202 and a `Location` header. Poll the run until it reaches `passed`, `failed`, or `inconclusive`. FastAPI’s interactive API reference is at `http://127.0.0.1:8000/docs`. Find CI setup and result import in [preview testing](preview-testing.md).

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| Dashboard cannot reach the API | Check the health endpoint, the Vite API origin, and that the dashboard is using port `5174`. |
| FastAPI fails at startup | Check `pg_isready`, the database role and password, and that `DB_NAME` exists. Use one local API instance for run execution. |
| Run is rejected before it starts | Open the demo at `http://localhost:5173`. Check that actions and credential placeholders fit the run policy and that no other test is active. |
| Gemini returns `provider` or `provider_unconfigured` | Check the backend API key, model access, and provider quota. Restart FastAPI after changing `.env`. |
| Browser is unavailable | Install Chromium in the same Python environment with `python -m playwright install chromium`, then check that the demo login page loads. |
| Run timed out | Check the demo and provider, then inspect the steps recorded before the 90-second deadline. |
| API returns 503 | Check PostgreSQL availability. If a sustained outage left a run active, restore PostgreSQL and restart FastAPI to recover interrupted runs. |
| Evidence is missing or expired | Use the persisted run and step results. Browser evidence is captured on supported demo pages, and files removed from disk are unavailable even when the run remains in PostgreSQL. |

## Run automated checks

Keep the demo running on `5173` and make `agentic_qa_test` available in PostgreSQL. The HTTPS test fixture uses OpenSSL with `req -addext` to generate a temporary test certificate.

```sh
.venv/bin/python -m pytest -q
npm --prefix web test
npm --prefix web run build
```

For the optional full browser workflow, keep the demo running, install the dashboard dependencies, and leave port `5174` free. The test starts its own dashboard and FastAPI instance against `agentic_qa_test`. It uses the configured Gemini provider for one AI run and also verifies a structured failure, a subprocess timeout, and unavailable evidence.

```sh
QA_BROWSER_E2E=1 .venv/bin/python -m pytest -qs backend/tests/test_local_platform.py
```
