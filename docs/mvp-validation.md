# MVP validation · 14 December 2026

**Status: local MVP verified. The v0.1.0 release is blocked pending hosted GitHub PR verification.** GitHub CLI had no usable authentication in this workspace and no PR was created or updated. The current worktree includes prior MVP changes that are outside the existing Git history. A release tag was not created.

## Automated test runs

| Check | Command or evidence | Result |
| --- | --- | --- |
| Python, backend, agent, evaluation and browser integration | `QA_BROWSER_E2E=1 .venv/bin/python -m pytest -qs --tb=short` | 262 passed, 0 failed, 0 skipped in 62.20 s, including the opt-in live Gemini workflow against `agentic_qa_test`. |
| Frontend | `npm --prefix web test -- --reporter=dot` | 20 passed, 0 failed, approximately 2.30 s. |
| Frontend builds | `npm --prefix web run build` and `npm --prefix demo-app run build` | Both passed. Vite build times were 365 ms and 95 ms, respectively. |
| Workflow validation | `actionlint .github/workflows/*.yml` | Both workflows passed with `actionlint` 1.7.12. |
| Credential scan | Gitleaks 8.30.1 on reachable Git history and a snapshot of candidate files | No findings. The history scan covered four commits. The candidate scan also checked for exact matches to the configured Gemini key and database password. Public demo account values are intentional fixtures. |

Local tests used the Vite preview of the bundled demo, Playwright Chromium, and the dedicated PostgreSQL test database. The screenshots in [the walkthrough](demo.md) came from separate real dashboard runs. The sign-in form check passed in 672.94 ms. The intentionally missing Dashboard assertion failed in 5,732.87 ms and produced browser evidence.

## Reliability and security audit

| Area | Executed evidence |
| --- | --- |
| Valid login and invalid credentials | The two deterministic CLI specs exercised real Chromium. The valid case checked the Dashboard. The invalid-credentials case checked the login error. |
| Missing UI and renamed controls | Chromium failed on the deliberately missing Dashboard locator, and the agent recovery suite exercised renamed controls, unique alternatives and ambiguous controls with the existing policy. |
| Slow loading and timeouts | A delayed local HTTP fixture verified that Chromium navigation times out under a short budget and succeeds with enough time. Agent, API worker and preview tests exercised their separate deadlines. |
| Browser loss | An actual Chromium connection was closed during an agent proposal and produced no PASS. Subprocess crash exit handling was also covered with an injected process exit. |
| Gemini errors and quota | Simulated provider and quota errors exercised classification, redaction and stopping behavior. A live provider call through the dashboard separately completed a verified three-action login during the audit. |
| Unauthorized destinations and actions | Tests covered rejected origins, pinned HTTPS preview behavior, forbidden redirects, unsafe proposals, and bound credential placeholders. Navigation rejects origin changes, control characters and backslashes. |
| Missing or expired evidence and traversal | Artifact and browser tests exercised missing files, disallowed basenames, traversal, symlink and hardlink rejection, and expired evidence in the dashboard. |
| Malformed API input and duplicate submissions | FastAPI validation tests exercised malformed requests without echoing sensitive inputs. Backend and frontend tests exercised an active duplicate request and the single worker guard. CI import tests verified idempotency separately. |
| Interrupted execution | Tests covered cancellation, interrupted subprocesses, and startup recovery of unfinished PostgreSQL runs. |
| Failed PostgreSQL transaction | The real PostgreSQL regression injected a failure after flushing the terminal run and before commit. The worker retried in a fresh session. A separate test simulated a lost commit acknowledgement and checked that no duplicate steps were written. |
| No false-positive PASS in tested cases | Regressions cover missing assertions, literal URL matching, malformed output, a false model `done`, and CI PASS reports without a successful verification step. |
| Secret redaction | Tests cover known credential substitution, validation responses, agent logs, provider diagnostics and masked evidence. Git and candidate-source scans reported no findings in their scope. |

## PR acceptance and evidence

| Acceptance criterion | Status |
| --- | --- |
| Opening a hosted PR automatically starts QA | **Unverified on GitHub.** The `opened` trigger and merge-commit checkout passed static workflow validation. |
| A required failure makes the hosted check red | **Unverified on GitHub.** The same local harness returned exit `1` for a real browser assertion failure. |
| Required tests passing makes the hosted check green | **Unverified on GitHub.** The same harness returned exit `0` for two passing Chromium specs. |
| A new PR commit starts another hosted execution | **Unverified on GitHub.** The `synchronize` trigger is configured. The local repaired fixture was run again, separately. |
| Screenshots, traces, and JSON reports are available | **Verified locally.** The local artifact API and dashboard displayed evidence. The PR harness emitted valid JSON and ZIP evidence and a PNG for the failure. GitHub upload and download remain unverified. |
| React can create and run a test case | **Verified locally.** Chromium created structured and AI cases through the dashboard and drove real runs. |
| PostgreSQL retains results after restart | **Verified locally.** The integration suite restarted the app and reread results and artifacts from the same test database. |
| Gemini uses validated and authorized actions | **Verified locally.** Live Gemini completed a verified login. Separate tests covered invalid proposals, policy rejection, recovery, and quota handling. |
| No real credentials are committed | **Verified within scan scope.** The reachable history and candidate source had no findings. |
| No known false-positive PASS behavior | **Verified for the audited paths.** The assertion, URL, agent, and CI report regressions cover the observed gaps. |

The current PR rehearsal ran in a disposable copy with a built demo, reused the workflow’s two specs, and left the repository’s specs unchanged.

| Local scenario | Spec results | Exit | Wall time |
| --- | --- | --- | --- |
| Baseline | 2 PASS | `0` | 2.09 s |
| Deliberately broken Dashboard assertion | 1 PASS, 1 FAIL | `1` | 7.12 s |
| Restored assertion | 2 PASS | `0` | 2.41 s |

The failed report recorded step 6. Its screenshot had a valid PNG signature and its trace archive passed ZIP validation. All six per-spec reports and traces were checked. Local workspace evidence is under `artifacts/mvp-validation.obdb53q_/`. Use [the PR demo procedure](pr-demo.md) to repeat the sequence and collect hosted run URLs, commit SHAs, conclusions and artifact IDs.

## Release blocker and remaining limitations

The required hosted green, red, and green-after-commit checks still need to be performed on the target repository. Hosted trusted Gemini dispatch, GitHub artifact delivery, and hosted preview operation also remain unverified. The local app is a loopback, single-worker MVP. It lacks user authentication, a durable queue, and automatic artifact retention. Gemini completion depends on provider availability and on the quality of the saved assertion. See [security boundaries](security.md).

## Suggested next 30 days

1. Run and record the hosted PR sequence and configure the required check after observing it on the target repository. Verify at least one approved hosted preview and one protected Gemini dispatch.
2. Add authentication and scoped authorization before sharing the API. Introduce versioned database migrations and a durable worker queue if the project moves beyond one local process.
3. Add artifact retention, evidence quotas, and automated credential scanning for releases. Record a short demo once the hosted checks can be shown.
4. Build a repeatable evaluation set for locator changes, slow responses, and provider errors. Track verified completion, inconclusive outcomes, and provider call budgets separately.

## Resume bullets

- Built deterministic and Gemini-assisted Playwright QA runners with Pydantic-validated proposals, origin and action restrictions, locator recovery, and independent assertions that determine test outcomes.
- Implemented a React, FastAPI, and PostgreSQL QA dashboard with persisted run history, masked failure evidence, and GitHub Actions integration for deterministic PR testing and local CI result imports.
