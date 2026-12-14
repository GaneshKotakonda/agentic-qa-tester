# Agentic QA dashboard

The React dashboard lists saved test cases and execution history from the FastAPI API. The demo app on port `5173` remains the local testing target. The dashboard uses port `5174`.

## Run locally

Use an existing Python environment with the backend dependencies installed and PostgreSQL running. Set the backend's `DB_USER`, `DB_PASSWORD`, and `DB_NAME` variables in the repository root `.env`. The database host and port default to `127.0.0.1` and `5432`.

From the repository root, start FastAPI in one terminal.

```sh
.venv/bin/uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
```

In another terminal, use a supported Node release (`^20.19.0`, `^22.12.0`, or `>=24.0.0`).

```sh
npm ci --prefix web
npm --prefix web run dev -- --host localhost
```

Open `http://localhost:5174`. By default the frontend requests `http://localhost:8000`. To point it at another local API address, copy `web/.env.example` to `web/.env.local`, set `VITE_API_URL`, and restart Vite. Keep database credentials, Gemini keys, and QA login values in the backend environment. `VITE_*` values are public.

FastAPI allows CORS from `http://localhost:5174` and `http://127.0.0.1:5174`. The backend owns the safety policy for local execution.

## Verify

```sh
npm --prefix web test
npm --prefix web run build
npm --prefix web run preview -- --host localhost
```

For the Python regression suite, start the existing demo app on port `5173` and make `agentic_qa_test` available in PostgreSQL. Run `.venv/bin/python -m pytest -q` from the repository root.
