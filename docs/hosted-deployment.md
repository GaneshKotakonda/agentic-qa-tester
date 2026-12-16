# Hosted demo

The Dockerfile builds the existing React dashboard and demo website, installs Chromium, and starts one FastAPI process. The dashboard and API share the public origin. The target demo remains bound to the container's loopback interface. Use http://localhost:5173 as the test case URL, even when opening the dashboard over HTTPS.

Deploy one replica with a private PostgreSQL service. Configure DB_USER, DB_PASSWORD, DB_HOST, DB_PORT and DB_NAME using service references. Set QA_DASHBOARD_USER (default qa) and a unique, random QA_DASHBOARD_PASSWORD (24+ characters). Optional GEMINI_API_KEY and GEMINI_MODEL belong in server-side environment variables. Docker sets the fixed public demo account values.

Attach a persistent volume at /app/artifacts to retain evidence and expose only the main HTTP port using an HTTPS domain. GET /health is public for monitoring. The remaining API, dashboard and artifact paths require HTTP Basic authentication. Do not publicly expose port 5173.

This is a password-protected, single-user demo for the approved target. It does not provide multi-tenant isolation, arbitrary-site testing, or a public SaaS service. Structured runs can execute without an AI key.
