"""Run admission, subprocess lifecycle and persistence for the local API."""

import fcntl
import logging
import os
import signal
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, suppress
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Lock
from time import monotonic, sleep

from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from backend.app.repositories.store import DatabaseStore
from backend.app.schemas import RunOutcome, RunRecord, RunStepResult, TestCaseRecord
from backend.app.services.artifact_storage import ARTIFACT_TYPES, open_artifact
from backend.app.services.run_policy import CREDENTIAL_ENV, MAX_AI_STEPS, MAX_CASE_BYTES, credentials, validate_for_execution
from runner.agent.safety import SafetyViolation


PROJECT_ROOT = Path(__file__).resolve().parents[3]
ARTIFACT_ROOT = PROJECT_ROOT / "artifacts" / "api"
RUN_TIMEOUT_SECONDS = 90
RESULT_LIMIT_BYTES = ARTIFACT_TYPES["result.json"][1]
POLL_SECONDS = 0.1
LOGGER = logging.getLogger(__name__)


class RunnerBusy(Exception):
    pass


@contextmanager
def local_runner_lock(root: Path, *, enabled: bool):
    if not enabled:
        yield None
        return
    root.mkdir(parents=True, mode=0o700, exist_ok=True)
    with (root / ".runner.lock").open("a") as handle:
        deadline = monotonic() + 2
        while True:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if monotonic() >= deadline:
                    raise RuntimeError("Another API process owns the local runner") from None
                sleep(POLL_SECONDS)
        # The subprocess inherits this descriptor so a restarted API cannot
        # admit another run while the previous worker is still exiting.
        yield handle.fileno()


def interrupted(code, steps=()):
    return RunOutcome(status="inconclusive", verification="not_run", error_code=code, steps=list(steps))


def worker_env(case: TestCaseRecord, work_dir: Path):
    keys = {"HOME", "PATH", "LANG", "LC_ALL", "PLAYWRIGHT_BROWSERS_PATH"}
    keys.update({"QA_LOGIN_EMAIL", "QA_LOGIN_PASSWORD"})
    if case.mode == "ai":
        keys.update({CREDENTIAL_ENV["{{GEMINI_API_KEY}}"], "GEMINI_MODEL"})
    env = {key: os.environ[key] for key in keys if key in os.environ}
    env.update(TMPDIR=str(work_dir), PYTHON_DOTENV_DISABLED="1")
    return env


def terminate_group(process):
    with suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGTERM)
    try:
        process.wait(timeout=1)
    except subprocess.TimeoutExpired:
        with suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
        process.wait()


def read_steps(work_dir, limit):
    steps = []
    try:
        with (work_dir / "steps.jsonl").open("rb") as journal:
            for index in range(1, limit + 1):
                line = journal.readline(512)
                if not line.endswith(b"\n"):
                    break
                step = RunStepResult.model_validate_json(line)
                if step.step_index != index:
                    break
                steps.append(step)
    except (OSError, ValidationError):
        pass
    return steps


class RunnerService:
    def __init__(self, session_factory, artifact_root: Path, lock_fd: int | None):
        self.session_factory = session_factory
        self.artifact_root = artifact_root
        self.lock_fd = lock_fd
        self._lock = Lock()
        self._stop = Event()
        self._active = False
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="qa-runner")

    def submit(self, store: DatabaseStore, case: TestCaseRecord) -> RunRecord:
        validate_for_execution(case, credentials(os.environ))
        payload = case.model_dump_json(exclude_none=True, exclude={"id", "created_at"}).encode()
        if len(payload) > MAX_CASE_BYTES:
            raise SafetyViolation("case_too_large")

        with self._lock:
            if self._active or self._stop.is_set():
                raise RunnerBusy
            run = store.create_run(case)
            self._active = True
            self._pool.submit(self._execute, run.id, case, payload)
        return run

    def close(self):
        with self._lock:
            self._stop.set()
        self._pool.shutdown(wait=True)

    def _execute(self, run_id: str, case: TestCaseRecord, payload: bytes):
        started = monotonic()
        result_path = None
        try:
            if self._stop.is_set():
                outcome = interrupted("runner_cancelled")
            else:
                with self.session_factory() as session:
                    DatabaseStore(session).start_run(run_id)
                outcome, result_path = self._run_subprocess(run_id, case, payload)
        except Exception as exc:
            LOGGER.error("Run %s could not execute (%s)", run_id, type(exc).__name__)
            outcome = interrupted("runner_io")

        duration_ms = round((monotonic() - started) * 1000, 2)
        with self._lock:
            try:
                for attempt in range(2):
                    try:
                        with self.session_factory() as session:
                            DatabaseStore(session).finish_run(
                                run_id, outcome, duration_ms=duration_ms, result_path=result_path,
                                artifact_dir=str(Path(result_path).parent) if result_path else None,
                            )
                        break
                    except SQLAlchemyError:
                        if attempt == 1:
                            raise
                        sleep(POLL_SECONDS)
            except Exception as exc:
                LOGGER.error("Run %s could not save its result (%s)", run_id, type(exc).__name__)
            finally:
                self._active = False

    def _run_subprocess(self, run_id, case, payload):
        step_limit = MAX_AI_STEPS if case.mode == "ai" else len(case.steps) + 1
        with TemporaryDirectory(prefix="qa-run-") as cwd:
            work_dir = Path(cwd)
            (work_dir / "case.json").write_bytes(payload)
            timeout = RUN_TIMEOUT_SECONDS
            command = [sys.executable, "-I", str(Path(__file__).with_name("run_worker.py")), str(timeout)]
            deadline = monotonic() + timeout
            process = subprocess.Popen(
                command, cwd=work_dir, env=worker_env(case, work_dir), shell=False,
                stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                start_new_session=True, pass_fds=() if self.lock_fd is None else (self.lock_fd,),
            )
            try:
                error = self._wait_for_result(process, deadline)
            finally:
                process.stdin.close()
            if error is not None:
                return interrupted(error, read_steps(work_dir, step_limit)), None

            try:
                with (work_dir / "result.json").open("rb") as result_file:
                    result = result_file.read(RESULT_LIMIT_BYTES + 1)
                if len(result) > RESULT_LIMIT_BYTES:
                    raise ValueError("Oversized result")
                outcome = RunOutcome.model_validate_json(result)
                expected = [step.action for step in (*case.steps, case.success_step)]
                actual = [step.action for step in outcome.steps]
                if len(actual) > step_limit or (case.mode == "structured" and (
                    actual != expected[:len(actual)] or (outcome.status == "passed" and actual != expected)
                )):
                    raise ValueError("Result did not match the saved case")
            except FileNotFoundError:
                return interrupted("missing_result", read_steps(work_dir, step_limit)), None
            except ValueError:
                return interrupted("invalid_result", read_steps(work_dir, step_limit)), None

            artifact_dir = self.artifact_root / run_id
            result_path = artifact_dir / "result.json"
            try:
                artifact_dir.mkdir(parents=True, mode=0o700, exist_ok=False)
                result_path.write_text(outcome.model_dump_json(indent=2), encoding="utf-8")
            except OSError as exc:
                LOGGER.error("Run %s could not write its artifact (%s)", run_id, type(exc).__name__)
                return outcome, None
            if outcome.status != "passed":
                for filename in ("failure.png", "trace.zip"):
                    try:
                        with open_artifact(work_dir, filename) as evidence:
                            maximum_size = ARTIFACT_TYPES[filename][1]
                            content = evidence.read(maximum_size + 1)
                            if 0 < len(content) <= maximum_size:
                                (artifact_dir / filename).write_bytes(content)
                    except FileNotFoundError:
                        continue
                    except OSError as exc:
                        LOGGER.warning("Run %s could not save %s (%s)", run_id, filename, type(exc).__name__)
            return outcome, str(result_path)

    def _wait_for_result(self, process, deadline):
        while not self._stop.is_set():
            remaining = deadline - monotonic()
            if remaining <= 0:
                terminate_group(process)
                return "runner_timeout"
            try:
                return_code = process.wait(timeout=min(remaining, POLL_SECONDS))
            except subprocess.TimeoutExpired:
                continue
            if return_code != 0:
                terminate_group(process)
                return "runner_crash"
            return None
        terminate_group(process)
        return "runner_cancelled"
