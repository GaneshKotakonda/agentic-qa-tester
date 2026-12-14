# Agentic QA Tester

Agentic QA Tester is a local QA workspace for writing, running, and reviewing browser tests. It ships with a demo login app, two deterministic Playwright specs, and a Gemini-assisted runner that can choose approved browser actions. Every passing run requires a Playwright verification condition. PostgreSQL stores test definitions and run history. GitHub Actions provides a separate deterministic PR check.

![Dashboard showing completed QA runs from local release validation](docs/images/mvp-dashboard.png)

## Start locally

Install the dependencies and start PostgreSQL using the [local setup guide](docs/local-setup.md). Configure the backend `.env` for PostgreSQL and, if you want AI-assisted runs, Gemini and the public demo account. Start these from the repository root in separate terminals after setup.

```sh
npm --prefix demo-app run preview -- --host localhost --port 5173 --strictPort
.venv/bin/python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
npm --prefix web run dev -- --host localhost
```

Open `http://localhost:5174`. Create a structured test with ordered actions or an AI-assisted test with a goal. Define a success assertion, save the case, and select **Run Test**. Run Details shows statuses, verification, timings and available evidence.

Run the deterministic CLI independently with a JSON spec.

```sh
.venv/bin/python -m runner.cli --base-url http://localhost:5173 \
  --spec specs/login_valid.json --output artifacts/manual
```

## System and API

The stack uses Python, Playwright Chromium, Pydantic, the Google Gen AI SDK, FastAPI, SQLAlchemy with psycopg, PostgreSQL, and React with Vite, React Router and Tailwind CSS. Tests use pytest and Vitest. [Architecture and data flow](docs/architecture.md)

| Route | Behavior |
| --- | --- |
| `GET /health` | API process health |
| `POST /api/test-cases` | Validate and save a case |
| `GET /api/test-cases` or `GET /api/test-cases/{id}` | Read saved cases |
| `POST /api/runs` | Admit a local run and return its queued ID |
| `GET /api/runs` or `GET /api/runs/{id}` | Read local and imported history, including detailed verification and steps |
| `GET /api/runs/{id}/artifacts/{filename}` | Serve an available approved local artifact |

FastAPI exposes OpenAPI at `http://127.0.0.1:8000/openapi.json` and interactive docs at `http://127.0.0.1:8000/docs`.

## CI and release status

[PR demo](docs/pr-demo.md) shows the pass, failure, and repair sequence. [Trusted CI and previews](docs/preview-testing.md) covers optional Gemini, explicitly approved preview URLs, and importing CI result JSON through the local CLI. [MVP validation](docs/mvp-validation.md) records the executed checks and the hosted PR verification still required for release.

## Guides

- [Local installation, environment variables and troubleshooting](docs/local-setup.md)
- [Walkthrough and demo recording outline](docs/demo.md)
- [Implementation learning guide](docs/implementation-learning-guide.md)
- [Security boundaries and known limitations](docs/security.md)
- [Changelog](CHANGELOG.md)
