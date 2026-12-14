# Day 14 live reliability investigation

The [original live evaluation](../evaluation/results/latest.json) recorded 5 PASS and 13 INCONCLUSIVE outcomes before a quota error stopped the 20-run matrix at 18 executions. The original report and data are retained as the baseline.

| Scenario and repetition | Recorded reason | Browser actions | Final route |
|---|---|---:|---|
| Valid login, 1 and 2 | Safety policy blocked | 0 each | `/login` |
| Alternative login wording, 1 | Safety policy blocked | 0 | `/login` |
| Invalid password, 1 and 2 | Safety policy blocked | 0 each | `/login` |
| Invalid email, 1 and 2 | Safety policy blocked | 0 each | `/login` |
| Both credentials invalid, 1 and 2 | Safety policy blocked | 0 each | `/login` |
| Settings after login, 1 and 2 | Safety policy blocked | 0 each | `/login` |
| Known-broken MFA, 1 | Safety policy blocked | 0 | `/login` |
| Known-broken MFA, 2 | Gemini quota or rate limit reached | 3 | `/dashboard` |

The 12 policy blocks each consumed one Gemini request, reached the policy layer after strict proposal parsing, and stopped without an executed action or a recovery attempt. The old artifact omits the specific policy rule, placeholder match, and locator probe result for those runs. The invalid-credential cases were still on their expected route, but no form submission or rejection assertion was recorded. The second MFA run completed the login batch, reached Dashboard, and exhausted provider quota on the next request while the expected MFA assertion was still unverified. The two invalid-login control repetitions scheduled after MFA were never reached.

## Confirmed causes and changes

- One live diagnostic run of valid login reproduced `credential_placeholder_required`. Gemini returned a valid three-action batch with approved test IDs. Neither fill value matched a configured placeholder. The policy stopped action 1 before Playwright checked the locator or executed a fill. This explains the reproduced failure and is consistent with the earlier policy blocks. The exact rule for each historical run is unavailable.
- The planner now receives the approved interactions visible on the current page and the exact policy-bound placeholder literals for each input. The model chooses the actions and their order. Every action still passes strict proposal validation and the existing authorization checks.
- During offline verification, a deterministic regression reproduced a timeout leak from the fast success assertion into DOM observation. Observation now gets its own bounded timeout. The historical live data does not identify this timeout as a cause.
- The evaluator records sanitized policy rules, failure categories, validated proposal counts, failed action indices, locator status, recovery, and Playwright verification. It saves the affected run and stops on quota, authentication, permission, and model-availability errors.

## Verification after the fix

The complete automated suite passed 163 tests, and all ten scenario definitions validated. The full 20-execution offline matrix used real Playwright and scripted Gemini responses that selected the planner's offered bindings. It verified all 16 expected-PASS executions. The four known-broken executions were INCONCLUSIVE, with zero false-positive PASS results.

The [targeted live result](../evaluation/results/day14-targeted-live.json) passed the invalid-password scenario in 1.716 seconds using one Gemini request and three authorized actions. Playwright independently verified the rejection message and the page remained on `/login`. This was the second live scenario execution, following the pre-fix diagnostic run. Broader live completion rates remain unmeasured after the change.
