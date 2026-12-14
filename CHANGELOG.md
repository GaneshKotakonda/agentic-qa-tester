# Changelog

## Unreleased · v0.1.0 candidate

- Added a local FastAPI and PostgreSQL execution service, deterministic and Gemini-assisted Playwright modes, masked failure evidence, and a React dashboard for cases and run history.
- Added mandatory deterministic PR QA, a protected manual Gemini workflow, explicitly approved HTTPS preview testing, and a local CLI for importing GitHub CI result metadata.
- Required explicit assertions for standalone deterministic tests, literal URL verification, and consistent origin and redirect protection across browser entry points.
- Removed submitted values from validation errors and added a bounded, idempotent retry for terminal run persistence.
- Added reproducible demo, security and architecture documentation, the implementation learning guide, and the release validation record.

The hosted GitHub PR scenarios remain unverified. See [MVP validation](docs/mvp-validation.md) for the release gate.
