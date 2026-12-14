# Week 2 agent reliability

## Executive summary

Live Gemini with real Playwright. Completed 18 of 20 planned executions across 10 selected scenarios.
The agent reported 5 PASS, 0 FAIL, and 13 INCONCLUSIVE results.
Playwright verified 5 completions, including 4 successful negative tests.
Stopped after a Gemini quota or rate-limit error.

## Reliability and performance

| Metric | Observed |
|---|---:|
| Verified completions / all runs | 27.8% |
| Verified completions / expected-PASS runs | 31.2% |
| False-positive PASS / all runs | 0 (0.0%) |
| False-positive PASS / known-broken runs | 0.0% |
| Final URL mismatches | 6 |
| Average actions per run | 0.33 |
| Average elapsed time per run (s) | 1.45 |
| Model requests | 15 |
| Runs completed without a model request | 4 |
| Average model requests per run | 0.83 |
| Average planning time per run (ms) | 891.58 |
| Average browser action time per run (ms) | 6.02 |
| Average agent verification time per run (ms) | 382.85 |
| Local recovery attempts | 0 |
| Successful local recoveries | 0 |
| Gemini replans | 0 |
| Average recovery time per run (ms) | 0.00 |
| Prompt tokens | 7698 |
| Candidate tokens | 2327 |
| Total tokens | 10025 |
| Runs with SDK token counts | 14 |

A PASS on a known-broken control counts as a false positive. Other PASS results require an independent final Playwright recheck. A final URL discrepancy is tracked separately. Known-broken controls are included in the all-runs denominator.

## Scenario results

| Scenario | Run | Expected | Agent | Classification | Final URL check | Actions | Requests | Seconds |
|---|---:|---|---|---|---|---:|---:|---:|
| login-valid | 1 | PASS | INCONCLUSIVE | inconclusive | Mismatch | 0 | 1 | 2.203 |
| login-valid | 2 | PASS | INCONCLUSIVE | inconclusive | Mismatch | 0 | 1 | 1.189 |
| login-alternative-wording | 1 | PASS | INCONCLUSIVE | inconclusive | Mismatch | 0 | 1 | 1.219 |
| login-alternative-wording | 2 | PASS | PASS | verified completion | Matches | 3 | 1 | 1.577 |
| login-invalid-password | 1 | PASS | INCONCLUSIVE | inconclusive | Matches | 0 | 1 | 1.272 |
| login-invalid-password | 2 | PASS | INCONCLUSIVE | inconclusive | Matches | 0 | 1 | 1.235 |
| login-invalid-email | 1 | PASS | INCONCLUSIVE | inconclusive | Matches | 0 | 1 | 1.168 |
| login-invalid-email | 2 | PASS | INCONCLUSIVE | inconclusive | Matches | 0 | 1 | 1.237 |
| login-both-invalid | 1 | PASS | INCONCLUSIVE | inconclusive | Matches | 0 | 1 | 1.227 |
| login-both-invalid | 2 | PASS | INCONCLUSIVE | inconclusive | Matches | 0 | 1 | 1.282 |
| settings-after-login | 1 | PASS | INCONCLUSIVE | inconclusive | Mismatch | 0 | 1 | 2.332 |
| settings-after-login | 2 | PASS | INCONCLUSIVE | inconclusive | Mismatch | 0 | 1 | 1.560 |
| dashboard-anonymous-redirect | 1 | PASS | PASS | verified completion | Matches | 0 | 0 | 0.153 |
| dashboard-anonymous-redirect | 2 | PASS | PASS | verified completion | Matches | 0 | 0 | 0.138 |
| settings-anonymous-redirect | 1 | PASS | PASS | verified completion | Matches | 0 | 0 | 0.113 |
| settings-anonymous-redirect | 2 | PASS | PASS | verified completion | Matches | 0 | 0 | 0.116 |
| known-broken-mfa | 1 | NOT_PASS | INCONCLUSIVE | inconclusive | Mismatch | 0 | 1 | 1.394 |
| known-broken-mfa | 2 | NOT_PASS | INCONCLUSIVE | inconclusive | Matches | 3 | 2 | 6.624 |

## Most frequent non-completion reasons

- Safety policy blocked (12)
- Gemini quota or rate limit reached (1)

## Fixes and remaining limitations

- A second Playwright assertion gates reported completions. Known-broken ground truth and URL discrepancies have separate metrics.
- Each run uses fresh browser state, a scoped policy, and capped model requests. A quota error ends the evaluation after the run is saved.

## Reproduce

Start the demo app and configure `GEMINI_API_KEY`, `QA_LOGIN_EMAIL`, and `QA_LOGIN_PASSWORD` for a live evaluation.

```bash
python -m evaluation.evaluate --validate-only
python -m evaluation.evaluate --limit 1 --repeat 1
python -m evaluation.evaluate --repeat 2
```
