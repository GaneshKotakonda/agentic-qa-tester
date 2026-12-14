# Architecture

The dashboard handles case authoring and run inspection. FastAPI owns admission and lifecycle. The subprocess runs browser actions, independently verifies the outcome, and writes bounded results. PostgreSQL holds history and metadata. The artifact directory holds optional evidence.

```mermaid
flowchart LR
    UI[React dashboard] --> API[FastAPI routes]
    API --> Store[SQLAlchemy DatabaseStore]
    Store --> PG[(PostgreSQL)]
    API --> Worker[Local RunnerService]
    Worker --> Process[Managed subprocess]
    Process --> Structured[Deterministic Playwright steps]
    Process --> Agent[Gemini agent loop]
    Agent --> Planner[Redacted observation and Pydantic proposal]
    Planner --> Gemini[Gemini API]
    Planner --> Policy[Action and origin checks]
    Policy --> Browser[Isolated Chromium context]
    Structured --> Browser
    Browser --> Verify[Playwright success assertion]
    Verify --> Process
    Process --> Worker
    Worker --> Store
    Worker --> Evidence[Approved local artifact directory]
    API --> Evidence
    PR[GitHub pull request] --> CI[Deterministic GitHub Actions job]
    CI --> Reports[CI report and evidence]
    Reports --> Import[Local CI import CLI]
    Import --> PG
```

| Area | Technology and entry points |
| --- | --- |
| Dashboard | React, Vite, React Router and Tailwind. `web/src/App.jsx`, `web/src/pages/`, `web/src/lib/api.js` |
| API and persistence | FastAPI, Pydantic, SQLAlchemy and psycopg. `backend/app/main.py`, `schemas.py`, `models.py`, `repositories/store.py` |
| Browser runner | Playwright Chromium. `runner/cli.py`, `runner/executor.py`, `runner/locators.py` |
| AI assisted runner | Google Gen AI SDK, strict proposals and local browser policy. `runner/agent/provider.py`, `planner.py`, `loop.py`, `safety.py`, `recovery.py` |
| Test infrastructure | pytest, Vitest, GitHub Actions and an isolated test PostgreSQL database. `runner/tests/`, `backend/tests/`, `evaluation/tests/`, `web/src/*.test.jsx`, `.github/workflows/` |

## Local runs and stored data

`POST /api/test-cases` validates a `TestCaseCreate`. `DatabaseStore.create_case()` commits its name, mode, base URL, goal, JSON steps, and explicit success step in `test_cases`. Saved case IDs can be submitted to `POST /api/runs`. `RunnerService.submit()` checks the saved case against the demo policy and commits a queued run before handing it to the worker. The API returns HTTP 202 and a run ID. A second request while the worker is active receives HTTP 409.

The worker marks the run running and starts `backend/app/services/run_worker.py` with a bounded subprocess. Structured mode uses `runner.executor.run_steps()` and appends the saved verification step. AI mode uses `runner.agent.loop.run_agent()` with approved browser actions and a separate goal check. The API validates the result before writing terminal status, timing, and steps. Terminal results are written in one transaction. The worker retries a database write once and treats an already committed terminal result as idempotent. Startup marks abandoned queued and running runs inconclusive.

`runs` stores local identity and status. `run_executions` stores timing, mode and verification. `step_results` stores ordered action outcomes. `ci_runs` stores validated terminal GitHub results and provenance as a separate record type. `GET /api/runs` merges both sources for the dashboard. The API lists files only for a registered local run directory, and serves recognized regular files within that directory. Imported reports carry metadata and GitHub links.

## Modes and origins

The managed API and AI demo target the local demo at `http://localhost:5173`. The PR workflow builds its own demo at `http://127.0.0.1:4173`. The separately configured preview harness can use an exact approved HTTPS host and a pinned public IPv4 address. Optional Gemini CI uses a protected default-branch manual workflow. [Preview configuration](preview-testing.md) · [Security boundaries](security.md)
