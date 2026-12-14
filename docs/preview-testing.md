# Trusted CI, deployment previews, and result imports

## Required PR check and optional Gemini

The `Agentic QA` workflow runs the deterministic login checks against the bundled demo on PR opens, updates, and reopens. It checks out the PR merge commit with read-only access and no secret-bearing environment. Fork PRs follow the same deterministic path.

The separate `Agentic QA Trusted` workflow is manual. It runs only on the protected default branch and checks out the exact dispatch commit. It runs the local deterministic checks first. The Gemini step uses the bundled demo and the existing agent policy, login placeholders, action budget, and independent Dashboard assertion.

1. Protect the default branch and require review of changes to workflows, scripts, specs, and dependency pins before merge.
2. Create the GitHub Actions environment `qa-trusted`. Restrict deployments to the exact default branch and require environment approval where supported. Store `GEMINI_API_KEY` as an **environment secret**, and keep it out of repository-level PR workflows. GitHub enforces the environment boundary independently of workflow code. [GitHub environment protection](https://docs.github.com/en/actions/how-tos/deploy/configure-and-manage-deployments/manage-environments)
3. Set the environment variable `QA_ENABLE_AI` to `true`. Set `GEMINI_MODEL` if you use a different model. Dispatch `Agentic QA Trusted` from the default branch. Approve the environment deployment after reviewing the commit.

The AI entry point checks the dispatch event, branch, and checkout SHA before using the key. A missing key records a skip with exit code zero. If the branch or environment protections are unavailable, run the secret-free PR workflow. The optional AI job follows a separate check from the required PR status.

## Test an approved preview

Set `QA_BASE_URL` to the exact HTTPS origin of a deployment you control. Set `QA_APPROVED_HOSTS` to a comma-separated list of exact hostnames. Keep these settings in the protected `qa-trusted` environment for hosted checks. The workflow tests that manually configured target after the bundled baseline. It does not discover deployments from PR text or arbitrary event payloads.

For a local run with the existing Chromium installation and demo QA dependencies, set the two values in the command below to the approved deployment details.

```sh
QA_BASE_URL=https://my-approved-preview.example.com \
QA_APPROVED_HOSTS=my-approved-preview.example.com \
.venv/bin/python scripts/pr_qa.py --output artifacts/preview-qa
```

- **Vercel** — Copy the generated URL for the intended preview commit from the project’s Deployments view, then approve that exact hostname. [Vercel generated URLs](https://vercel.com/docs/deployments/generated-urls)
- **Render** — Copy the service or static site URL shown for the intended PR preview in Render, then approve that exact hostname. [Render PR previews](https://render.com/docs/git-provider)

Preview mode requires public IPv4 DNS and HTTPS on port 443. The browser connects through a local tunnel restricted to a pinned public address for that host, while TLS validates the original hostname. Cross-origin requests, private and metadata addresses, redirects, and WebSockets are blocked. The preview must serve the demo-compatible `/login` route and its same-origin assets. A deployment protection page, external asset host, or rejected redirect can prevent readiness. The harness waits up to 30 seconds for the rendered login page, then allows 90 seconds per spec. Preview results retain structured status and durations. Browser screenshots, traces, and browser error text are excluded from preview-mode reports.

With `QA_BASE_URL` unset, the CI harness starts the bundled demo at `http://127.0.0.1:4173`. The standalone deterministic CLI defaults to `http://localhost:5173` and accepts the documented localhost demo ports. [Local setup](local-setup.md)

## Import a CI report into PostgreSQL

Download the artifact for the intended GitHub Actions run. Select an individual `result.json` from a deterministic spec or the trusted AI check. From the local repository, pass the GitHub repository, PR number, commit SHA tested by the workflow, Actions run ID, and attempt explicitly. For PR checks, the tested SHA is the merge SHA shown in the checkout step. [Downloading workflow artifacts](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/download-workflow-artifacts)

```sh
.venv/bin/python -m backend.app.import_ci \
  --report /path/to/downloaded/result.json \
  --repo owner/repository \
  --pr 24 \
  --sha 0123456789abcdef0123456789abcdef01234567 \
  --run-id 1234567890 \
  --attempt 1
```

The CLI reads a single local JSON file and writes to the PostgreSQL database configured for the app. Reimporting the same report returns its existing run ID. Two reports from one workflow run can represent different specs, and a rerun attempt has its own identity. The report’s screenshot and trace fields are checked against expected basenames and are excluded from the stored run. Keep GitHub artifacts in GitHub and use the dashboard’s GitHub run link to open them. The import stores statuses, step timings, and normalized error codes. In **Test runs**, select **GitHub CI** to see imported results, or open a run for its repository, PR, commit, and Actions run.
