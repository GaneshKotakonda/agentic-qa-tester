import json
import subprocess
import sys

import pytest

from scripts import pr_qa


def report_for(output, status):
    run_dir = output / "test-run"
    run_dir.mkdir(parents=True)
    path = run_dir / "result.json"
    path.write_text(json.dumps({"status": status, "steps": [{"action": "assert_visible", "status": status}]}),
                    encoding="utf-8")
    return path


def test_ci_requires_both_successful_exit_and_pass_report(tmp_path):
    report_for(tmp_path, "PASS")
    assert pr_qa.classify_result(tmp_path, 0).status == "PASS"
    assert pr_qa.classify_result(tmp_path, 1).status == "ERROR"
    assert pr_qa.classify_result(tmp_path / "no-report", 0).status == "ERROR"


def test_ci_rejects_pass_without_verified_steps(tmp_path):
    report = report_for(tmp_path, "PASS")
    report.write_text(json.dumps({"status": "PASS", "steps": [{"action": "goto", "status": "PASS"}]}))
    assert pr_qa.classify_result(tmp_path, 0).status == "ERROR"


def test_ci_records_required_failure_in_summary(tmp_path):
    report_for(tmp_path, "FAIL")
    failed = pr_qa.classify_result(tmp_path, 1)
    passed = pr_qa.CaseResult("PASS", 0, "test-run/result.json")
    results = {"login_valid.json": failed, "login_invalid.json": passed}
    assert pr_qa.write_results(tmp_path, results) == 1
    suite = json.loads((tmp_path / "suite.json").read_text())
    assert suite["counts"] == {"PASS": 1, "FAIL": 1, "ERROR": 0, "NOT RUN": 0}
    summary = (tmp_path / "summary.md").read_text()
    assert "`specs/login_valid.json` | FAIL" in summary
    assert "`specs/login_invalid.json` | PASS" in summary


def test_process_cleanup_preserves_timeout_when_exiting_child_cannot_be_probed(tmp_path, monkeypatch):
    kill_group = pr_qa.os.killpg

    def probe_zombie(group, sig):
        if sig == 0:
            raise PermissionError("Process group contains an exiting child")
        kill_group(group, sig)

    monkeypatch.setattr(pr_qa.os, "killpg", probe_zombie)
    with (tmp_path / "process.log").open("w") as log:
        with pytest.raises(subprocess.TimeoutExpired):
            with pr_qa.process_group([sys.executable, "-c", "import time; time.sleep(60)"],
                                     cwd=tmp_path, log=log) as process:
                process.wait(timeout=0.1)
    assert process.poll() is not None
