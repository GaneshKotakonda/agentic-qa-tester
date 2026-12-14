# Pull request QA demonstration

**Agentic QA / Deterministic Playwright** runs on pull request creation, updates, and reopening. It tests GitHub’s PR merge commit, which includes the target branch and the proposed changes. The job uses Python, Node.js, and Chromium on an Ubuntu runner. It launches the built demo on `127.0.0.1:4173` and waits for React to render before running `specs/login_valid.json` and `specs/login_invalid.json`. [GitHub pull request workflow events](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#pull_request)

The test job uses read-only repository access. It requires the demo fixtures and the deterministic CLI. Gemini, FastAPI, and PostgreSQL are outside this job. The PR branch must include the workflow, `scripts/pr_qa.py`, `runner/cli.py`, the runner modules, and both specs.

## Reproduce locally

From the repository root on macOS or Linux, use Python 3.14 and Node.js 22.23.1 to match the workflow. On Linux, the Playwright command can also install system packages by adding `--with-deps`. [Playwright CI setup](https://playwright.dev/python/docs/ci)

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r .github/requirements-pr-qa.txt
.venv/bin/python -m playwright install chromium
npm ci --prefix demo-app
npm --prefix demo-app run build
.venv/bin/python scripts/pr_qa.py --output artifacts/pr-demo-baseline
```

Each invocation needs a new output directory. For the broken and fixed local runs, use the same spec change and restore below, and run the script with `--output artifacts/pr-demo-broken` and `--output artifacts/pr-demo-fixed`, respectively. The expected suite exits are `0`, `1`, and `0`. A required test has a 90-second limit and the demo has 30 seconds to become ready. The script stops the demo and test processes on exit.

## Verify on GitHub

Use a disposable branch from a commit containing the working QA baseline. For a base branch that already includes the workflow, create a documentation-only change so the first PR has a diff.

```sh
git switch -c qa-demo/pr-login
printf '\nVerified scenario to demonstrate: pull request login checks.\n' >> docs/pr-demo.md
git add docs/pr-demo.md
git commit -m "Exercise the PR login checks"
git push -u origin qa-demo/pr-login
gh pr create --base main --head qa-demo/pr-login --title "Demonstrate PR login QA" --body "Exercise the passing, failing, and repaired login check."
```

1. Open the PR’s **Checks** tab. Wait for **Deterministic Playwright**. The passing run should be green, with `2 PASS` in the job summary.
2. Introduce a failing success assertion and add a commit to the same PR branch.

   ```sh
   python3 - <<'PY'
   import json
   from pathlib import Path

   path = Path('specs/login_valid.json')
   spec = json.loads(path.read_text())
   assert spec['steps'][-1]['target']['value'] == 'dashboard-title'
   spec['steps'][-1]['target']['value'] = 'dashboard-title-demo-broken'
   path.write_text(json.dumps(spec, indent=2) + '\n')
   PY
   git add specs/login_valid.json
   git commit -m "Demonstrate a failing login assertion"
   git push
   ```

   Wait for the new check on that commit. It should be red with `1 PASS` and `1 FAIL`. The browser reaches the Dashboard, then fails the final visibility assertion. The invalid-credentials test still runs and passes. Save the failing run ID and download its artifact.

3. Revert the deliberate failure in a new commit and update the PR.

   ```sh
   git revert --no-edit HEAD
   git push
   ```

   Wait for a fresh run on the repaired commit. It should be green with `2 PASS`. The previous red run remains available from the **Actions** tab.

## Inspect evidence

From the PR check, open the workflow run summary. The job summary lists counts and exit codes, and the **Artifacts** section contains `agentic-qa-<run-id>-<run-attempt>`. The archive includes `suite.json`, `summary.md`, the demo and CLI logs, per-test `result.json` and `trace.zip`, and `failure.png` when the browser captured one. If initialization, cancellation, or a timeout prevents artifact creation, use the suite summary and job log to see what ran. [Download GitHub Actions artifacts](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/download-workflow-artifacts)

To inspect the failed assertion, open its `failure.png` and load `trace.zip` in the local viewer with `.venv/bin/python -m playwright show-trace /path/to/trace.zip`. The fixtures contain only public demo credentials. [Playwright Trace Viewer](https://playwright.dev/python/docs/trace-viewer)

## Verification recorded in this workspace

| Scenario | Local Chromium | Hosted GitHub check |
| --- | --- | --- |
| Baseline | Exit `0`, both specs passed | Unverified |
| Broken final assertion | Exit `1`, one spec passed and one failed. The screenshot had a valid PNG signature and the trace archive opened successfully. | Unverified |
| Restored assertion | Exit `0`, both specs passed again | Unverified |

The release validation repeated the sequence in a disposable copy. Including demo startup and both specs, the runs took **2.09 s**, **7.12 s**, and **2.41 s**, respectively. All trace archives opened successfully. The failed assertion report identified step 6 and contained a valid PNG screenshot. [MVP validation](mvp-validation.md)

Hosted PR runs remain unverified. When an authorized maintainer completes the sequence, record each PR head SHA, workflow run URL, check conclusion, and evidence artifact name. If branch protection should block merges on test failure, configure the **Deterministic Playwright** job as a required check after the first hosted run. [GitHub required status checks](https://docs.github.com/en/pull-requests/how-tos/merge-and-close-pull-requests/troubleshooting-required-status-checks)

For trusted Gemini CI, explicitly approved deployment previews, and importing downloaded reports into the dashboard, see [Trusted CI and preview testing](preview-testing.md).
