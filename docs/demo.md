# MVP demo

## Local walkthrough

1. Start PostgreSQL, FastAPI, the demo app, and the dashboard using [local setup](local-setup.md).
2. Open `http://localhost:5174`. In **Test cases**, select **New test case**, choose **Structured**, and add `goto /login`. Set the success action to **Assert element is visible** with test ID `login-button`. Save the case.
3. Select **Run Test**. Watch **Queued → Running → PASS** and open the recorded steps. Reload the page, then restart FastAPI with the same database to see the persisted run again.
4. Create a second structured case with the same navigation and success test ID `dashboard-title`. The browser remains signed out, so the assertion fails. Open **Run Details → Evidence** to view the masked screenshot, download the trace, and inspect the JSON result.
5. To demo AI mode, set the goal to sign in using `{{LOGIN_EMAIL}}` and `{{LOGIN_PASSWORD}}` and verify `dashboard-title`. The agent should use the allowed controls. Open the result to see whether the independent verification passed.

![Failed run with assertion details and available evidence from release validation](images/mvp-failed-run.png)

## PR walkthrough

Follow the exact commands in [PR demo](pr-demo.md). Open a PR with the working baseline, push a commit that changes the final login assertion to a missing test ID, and inspect the failing check, screenshot, trace, and JSON. Revert that commit and inspect the new check for the repaired commit. The documented pass–fail–pass sequence was executed locally. Hosted checks remain pending.

## Recording outline

| Segment | What to capture | What to say |
| --- | --- | --- |
| Overview | Dashboard and saved cases | Explain the demo target, deterministic mode and the separate AI mode. |
| Passing case | Create the login-form test, run it and open the result | Point out the queued and running states, then the actual assertion and timings. |
| Failing case | Open the failure result, screenshot and trace | Explain which condition failed, what the browser showed, and how to read the evidence. |
| PR sequence | Open the PR, then show baseline, failing and repaired checks | Use freshly captured hosted checks when available. Describe the local equivalent if recording before the hosted run. |
| Persistence | Reload Run Details after restarting FastAPI | Show that PostgreSQL retained the result. |

This is an outline for a future recording. The images are still captures of the running application.
