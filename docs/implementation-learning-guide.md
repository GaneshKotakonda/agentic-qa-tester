# Implementation learning guide

This project is easiest to understand by following one test from the dashboard to the browser and back. Start with a structured case that opens `/login` and checks that the login button is visible. It uses the same API and result storage as an AI-assisted case.

## 1. Find your way around the repository

| Folder | What to look for |
| --- | --- |
| `web/` | The dashboard. `src/App.jsx` defines routes, `src/pages/` contains the screens and `src/lib/api.js` calls the backend. |
| `backend/app/` | The FastAPI service. `main.py` creates the app, `routers/` defines HTTP endpoints, and `services/` runs jobs and serves approved evidence. |
| `runner/` | The Playwright engine. `cli.py` starts a deterministic test, `executor.py` executes steps, and `agent/` contains Gemini planning, policy and recovery. |
| `demo-app/` | The website under test. It supplies the public demo account and login pages. It runs on its own port. |
| `specs/` | JSON test recipes such as `login_valid.json` and `login_invalid.json`. |
| `scripts/` and `.github/workflows/` | The CI entry points and workflows. `scripts/pr_qa.py` runs the two required specs. |
| `evaluation/` and `*/tests/` | Test and evaluation scenarios. Look at `evaluation/evaluate.py` for a comparison of agent runs and recovery behavior. |
| `artifacts/` | Local reports, screenshots and traces. Git ignores this folder. |

## 2. Follow a request from React to FastAPI

1. `web/src/pages/CreateCase.jsx` collects the form data. `validateCase()` and `casePayload()` in `web/src/lib/caseForm.js` turn the inputs into a backend-shaped object.
2. `createTestCase()` in `web/src/lib/api.js` sends `POST /api/test-cases`. FastAPI routes it to `create_test_case()` in `backend/app/routers/cases.py` and validates it with `TestCaseCreate`.
3. `web/src/pages/TestCases.jsx` calls `startRun()` with the saved case ID. `backend/app/routers/runs.py` looks up the case and asks `RunnerService.submit()` to admit it.
4. The browser gets HTTP 202 with a run ID. `useRunDetails()` in `web/src/lib/useRunDetails.js` reads `GET /api/runs/{id}` about once a second while the run is active. It stops on a terminal result or when the page is closed.

## 3. See what PostgreSQL saves

`backend/app/db.py` reads PostgreSQL settings and creates a SQLAlchemy engine. A SQLAlchemy session groups reads or writes in a database transaction. In `backend/app/repositories/store.py`, `DatabaseStore.create_case()` converts the validated case into a `TestCaseRow` and commits it. `backend/app/models.py` defines the tables.

A `test_cases` row has the case ID, a name, a mode, and JSON definitions for steps and the success assertion. `runs` holds a local run’s status. `run_executions` holds its timing and verification. `step_results` holds the ordered step records. `ci_runs` separately holds imported GitHub results and provenance. The API combines the two kinds of history when the dashboard opens **Test runs**.

## 4. Follow a Playwright step

`backend/app/services/runner_service.py` starts `backend/app/services/run_worker.py` in a subprocess with a 90-second deadline. `run_case()` opens a fresh Chromium context. In structured mode it calls `run_steps()` in `runner/executor.py`, which executes each step with `execute_step()` and records its duration and result. For example, a test ID becomes a Playwright locator through `get_locator()` in `runner/locators.py`.

A standalone JSON test starts from `python -m runner.cli`. That CLI validates the target and calls `run_test()` in the same executor. Each passing deterministic spec must include a verification action.

## 5. See how Gemini chooses actions

`run_agent()` in `runner/agent/loop.py` checks the current page and gathers a bounded observation with `observe_page()` in `runner/observation.py`. `plan_next_action()` in `runner/agent/planner.py` gives Gemini the goal, safe observations, recent actions, and allowed interaction options. `GeminiProvider.generate()` in `runner/agent/provider.py` asks for a structured JSON response. `runner/agent/schema.py` parses it as an `AgentProposal` before the browser uses it.

The agent can request a short sequence, such as filling the approved fields before clicking Login. If a supported locator changes, `runner/agent/recovery.py` looks for a uniquely correlated alternative. Uncertain clicks are never replayed as recovery.

## 6. Understand the safety checks

`authorize_step()` in `runner/agent/safety.py` checks navigation origins, click and fill targets, destructive wording, and credential bindings. The runner substitutes placeholder values locally only for approved fields. `attach_network_guard()` blocks cross-origin requests, redirects, and WebSockets. Managed browser contexts also block service workers and downloads. `runner/config.py` and `runner/preview.py` add stricter HTTPS and DNS rules for explicitly approved deployment previews.

Think of Gemini as proposing actions and the policy as controlling which actions reach Chromium. The policy never gains new permissions from a goal or a website message.

## 7. Understand why a test passed or failed

In a saved structured case the worker appends the success assertion after the configured steps. In an AI case the agent calls an independent `verify_success()` inside `run_agent()`. For example, `dashboard-title` must actually become visible. A model response saying `done` triggers a check and can finish inconclusive if the assertion still fails. `wait_for_url` checks the exact URL.

`PASS` means the configured condition was verified. A deterministic assertion mismatch is a failure. A provider outage, unsafe action, timeout or interruption can produce `INCONCLUSIVE`. An effective success assertion needs to describe a meaningful outcome.

## 8. Follow a GitHub Actions check

`.github/workflows/agentic-qa.yml` runs on opened, synchronized and reopened PR events. It builds `demo-app`, installs Chromium, and invokes `scripts/pr_qa.py`. The script waits until the demo renders, runs both JSON specs through the deterministic CLI, and exits nonzero if any required case fails. The workflow also writes the summary and publishes available evidence after a failure. `.github/workflows/agentic-qa-trusted.yml` is a separate protected manual workflow for optional AI and approved previews.

## 9. Follow evidence back to the dashboard

The subprocess writes structured results. `RunnerService` validates them, copies eligible evidence into `artifacts/api/<run-id>/`, and persists the terminal run and step records. `GET /api/runs/{id}` returns run details and evidence availability. `backend/app/routers/artifacts.py` serves approved files using descriptor-based checks in `services/artifact_storage.py`. The dashboard shows the screenshot or offers a trace download.

For GitHub, use `python -m backend.app.import_ci` with one downloaded `result.json`. Imported runs carry GitHub metadata and links. GitHub remains the source for their screenshot and trace archives.

## 10. Debug from the outside in

1. Check whether `/health` loads and whether the dashboard uses the expected `VITE_API_URL` and port `5174`.
2. Open FastAPI `/docs` or the browser Network tab. Check the status of the case creation, run admission, and status polling requests.
3. If writes fail, use `pg_isready` and verify `DB_NAME`, `DB_USER`, and the PostgreSQL password in the backend environment.
4. Open `http://localhost:5173/login`. If the page is unavailable, rebuild the demo and start its Vite preview. Confirm Chromium is installed.
5. Use Run Details to distinguish an assertion failure from a provider or infrastructure error. Download a local trace and open it with `python -m playwright show-trace /path/to/trace.zip`.
6. Isolate runner behavior with `python -m runner.cli --spec specs/login_valid.json`. Run focused tests in `runner/tests/` or `backend/tests/` before repeating the full suite.
7. For CI failures, compare the tested commit, Actions job summary, per-spec `result.json`, and demo log. Check the latest PR commit before relying on its status.

Continue with the [architecture](architecture.md), [local setup](local-setup.md), and [security limitations](security.md).
