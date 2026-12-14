"""Run the required deterministic PR checks against the built demo app."""

import argparse
import json
import os
import signal
import socket
import subprocess
import sys
from contextlib import contextmanager, suppress
from dataclasses import asdict, dataclass
from pathlib import Path
from time import monotonic, sleep

from playwright.sync_api import Error as PlaywrightError, sync_playwright


ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ""):
    sys.path.insert(0, str(ROOT))

from runner.config import load_target
from runner.models import VERIFICATION_ACTIONS
from runner.preview import preview_context, wait_for_preview

DEMO = ROOT / "demo-app"
HOST, PORT = "127.0.0.1", 4173
BASE_URL = f"http://{HOST}:{PORT}"
SPECS = ("login_valid.json", "login_invalid.json")
READY_SECONDS = 30
TEST_SECONDS = 90
STATUSES = ("PASS", "FAIL", "ERROR", "NOT RUN")


@dataclass(frozen=True)
class CaseResult:
    status: str
    exit_code: int | None = None
    report: str | None = None
    note: str | None = None


@contextmanager
def process_group(command, *, cwd, log):
    process = subprocess.Popen(
        command, cwd=cwd, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
        shell=False, start_new_session=True,
    )
    try:
        yield process
    finally:
        with suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGTERM)
        deadline = monotonic() + 3
        while True:
            process.poll()
            try:
                os.killpg(process.pid, 0)
            except ProcessLookupError:
                break
            except PermissionError:
                # macOS can report EPERM while a signalled child becomes a zombie.
                if process.returncode is not None:
                    break
            if monotonic() >= deadline:
                with suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGKILL)
                break
            sleep(0.05)
        process.wait(timeout=3)


def port_ready():
    try:
        with socket.create_connection((HOST, PORT), timeout=0.25):
            return True
    except OSError:
        return False


def wait_for_demo(process):
    deadline = monotonic() + READY_SECONDS
    while not port_ready():
        if process.poll() is not None:
            raise RuntimeError("Demo preview exited before startup. See demo.log.")
        if monotonic() >= deadline:
            raise RuntimeError("Demo preview did not listen before the startup deadline.")
        sleep(0.1)

    def remaining_ms():
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise RuntimeError("Demo page did not render before the startup deadline.")
        return max(1, int(remaining * 1000))

    with sync_playwright() as playwright, playwright.chromium.launch(timeout=remaining_ms()) as browser:
        page = browser.new_page()
        response = page.goto(f"{BASE_URL}/login", wait_until="domcontentloaded", timeout=remaining_ms())
        if response is None or not response.ok or process.poll() is not None:
            raise RuntimeError("The demo login page did not return a successful response.")
        page.locator("#root > *").first.wait_for(state="visible", timeout=remaining_ms())


def classify_result(output, exit_code):
    reports = sorted(output.glob("*/result.json"))
    if len(reports) != 1:
        return CaseResult("ERROR", exit_code, note="Expected one CLI result.json.")
    report = reports[0].relative_to(output.parent).as_posix()
    try:
        payload = json.loads(reports[0].read_text(encoding="utf-8"))
        status = payload["status"]
    except (OSError, ValueError, KeyError, TypeError):
        return CaseResult("ERROR", exit_code, report, "CLI report was unreadable or malformed.")
    if exit_code == 0 and status == "PASS":
        steps = payload.get("steps")
        if (not isinstance(steps, list)
                or not all(isinstance(step, dict) and step.get("status") == "PASS" for step in steps)
                or not any(isinstance(step.get("action"), str) and step["action"] in VERIFICATION_ACTIONS for step in steps)):
            return CaseResult("ERROR", exit_code, report, "PASS report is missing successful verification.")
        return CaseResult("PASS", exit_code, report)
    if exit_code != 0 and status == "FAIL":
        return CaseResult("FAIL", exit_code, report)
    return CaseResult("ERROR", exit_code, report, "CLI exit code and report status disagreed.")


def run_case(spec, output, base_url=BASE_URL):
    directory = output / Path(spec).stem
    directory.mkdir()
    command = [sys.executable, "-m", "runner.cli", "--base-url", base_url,
               "--spec", f"specs/{spec}", "--output", str(directory)]
    try:
        with (directory / "runner.log").open("w", encoding="utf-8") as log:
            with process_group(command, cwd=ROOT, log=log) as process:
                exit_code = process.wait(timeout=TEST_SECONDS)
    except subprocess.TimeoutExpired:
        return CaseResult("ERROR", note=f"CLI exceeded its {TEST_SECONDS}-second deadline.")
    except OSError:
        return CaseResult("ERROR", note="Could not launch or clean up the deterministic CLI.")
    return classify_result(directory, exit_code)


def write_results(output, results, setup_error=None):
    counts = {status: sum(result.status == status for result in results.values()) for status in STATUSES}
    test_results = {
        f"specs/{spec}": asdict(result) for spec, result in results.items()
    }
    payload = {"counts": counts, "results": test_results, "setup_error": setup_error}
    (output / "suite.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    summary = ["## Deterministic Playwright QA", ""]
    summary.append(" · ".join(f"{counts[status]} {status}" for status in STATUSES))
    if setup_error:
        summary.extend(["", setup_error])
    summary.extend(["", "| Required spec | Result | CLI exit | Evidence note |", "| --- | --- | --- | --- |"])
    for spec, result in results.items():
        exit_code = result.exit_code if result.exit_code is not None else "—"
        summary.append(f"| `specs/{spec}` | {result.status} | {exit_code} | {result.note or '—'} |")
    rendered = "\n".join(summary) + "\n"
    (output / "summary.md").write_text(rendered, encoding="utf-8")
    print(rendered, end="")
    return int(bool(setup_error) or counts["PASS"] != len(results))


@contextmanager
def local_demo(output):
    if not (DEMO / "dist" / "index.html").is_file():
        raise RuntimeError("Build the demo app before running QA.")
    if port_ready():
        raise RuntimeError(f"Port {PORT} is already occupied.")
    command = ["node", "node_modules/vite/bin/vite.js", "preview", "--host", HOST,
               "--port", str(PORT), "--strictPort"]
    with (output / "demo.log").open("w", encoding="utf-8") as log:
        with process_group(command, cwd=DEMO, log=log) as demo:
            wait_for_demo(demo)
            yield


@contextmanager
def ready_target(target, output):
    if target.preview_host:
        with sync_playwright() as playwright, preview_context(playwright, target) as context:
            wait_for_preview(context, target, timeout=READY_SECONDS)
        yield
    else:
        if target.base_url not in {BASE_URL, "http://localhost:4173"}:
            raise ValueError(f"The CI demo listens at {BASE_URL}")
        with local_demo(output):
            yield


def run_suite(output):
    output.mkdir(parents=True, exist_ok=False)
    results = dict.fromkeys(SPECS, CaseResult("NOT RUN"))
    setup_error = None
    try:
        target = load_target(os.environ, default=BASE_URL)
        with ready_target(target, output):
            for spec in SPECS:
                results[spec] = run_case(spec, output, target.base_url)
    except (OSError, ValueError, RuntimeError, PlaywrightError, subprocess.TimeoutExpired) as error:
        print(f"PR QA setup error: {error}", file=sys.stderr)
        setup_error = "Target readiness or process cleanup failed. See the job log and any demo.log."
    except KeyboardInterrupt:
        setup_error = "PR QA was interrupted."
    return write_results(output, results, setup_error)


def interrupt(_signum, _frame):
    raise KeyboardInterrupt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "artifacts" / "pr-qa",
                        help="New directory for CLI evidence and suite results")
    args = parser.parse_args()
    signal.signal(signal.SIGTERM, interrupt)
    try:
        return run_suite(args.output.resolve())
    except FileExistsError:
        print("The output directory already exists. Choose a new --output directory.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
