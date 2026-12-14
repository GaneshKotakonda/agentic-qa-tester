import json

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from backend.app.import_ci import ImportConflict, import_report, read_report
from backend.app.main import create_app
from backend.app.schemas import CiSource


SOURCE = dict(repository='Team/Preview', pr_number=24, commit_sha='a' * 40, github_run_id='90123', run_attempt=1)


def report_data():
    return {
        'run_id': '20261213_123456_a1b2c3d4', 'test_name': 'CI valid login',
        'started_at': '2026-12-13T12:34:56Z', 'status': 'PASS', 'duration_seconds': 1.5,
        'failed_step': None, 'error': None, 'screenshot': None, 'trace': 'trace.zip',
        'steps': [{'step_index': 1, 'action': 'assert_visible', 'status': 'PASS', 'duration_ms': 3, 'error': None}],
    }


def test_import_is_idempotent_and_exposes_pr_metadata(tmp_path):
    app = create_app(database_url=f'sqlite:///{tmp_path / "qa.db"}', artifact_root=tmp_path / 'artifacts')
    path = tmp_path / 'result.json'
    path.write_text(json.dumps(report_data()))
    source = CiSource.model_validate(SOURCE)
    with TestClient(app) as client, app.state.session_factory() as session:
        run_id, created = import_report(session, source, read_report(path))
        assert created
        assert import_report(session, source, read_report(path)) == (run_id, False)
        with pytest.raises(ImportConflict):
            import_report(session, source.model_copy(update={'commit_sha': 'b' * 40}), read_report(path))
        rows = client.get('/api/runs').json()
        assert len(rows) == 1 and rows[0]['id'] == run_id
        assert rows[0]['source'] == 'github_ci'
        assert rows[0]['test_case_id'] is None
        assert rows[0]['ci']['repository'] == 'team/preview'
        assert rows[0]['ci']['pr_number'] == 24
        detail = client.get(f'/api/runs/{run_id}').json()
        assert detail['ci']['commit_sha'] == 'a' * 40
        assert detail['verification'] == 'passed'
        assert detail['steps'][0]['action'] == 'assert_visible'
        assert detail['artifacts'] == [] and detail['artifact_dir'] is None
        assert client.get(f'/api/runs/{run_id}/artifacts/trace.zip').status_code == 404


@pytest.mark.parametrize('content', [
    '{ broken',
    json.dumps({**report_data(), 'trace': '../../private.zip'}),
    json.dumps({**report_data(), 'screenshot': '/tmp/private.png'}),
    json.dumps({**report_data(), 'steps': []}),
    json.dumps({**report_data(), 'duration_seconds': float('inf')}),
])
def test_rejects_malformed_reports_and_artifact_paths(tmp_path, content):
    report = tmp_path / 'result.json'
    report.write_text(content)
    with pytest.raises(ValidationError):
        read_report(report)


def test_cli_import_persists_in_postgresql_across_app_restarts(tmp_path):
    import os
    import subprocess
    import sys
    from uuid import uuid4

    from sqlalchemy import delete
    from sqlalchemy.orm import Session

    from backend.app.db import build_engine, postgres_url
    from backend.app.models import CiRunRow

    url = postgres_url('agentic_qa_test')
    assert url.database == 'agentic_qa_test'
    source_id = str(uuid4().int)[:20]
    path = tmp_path / 'result.json'
    path.write_text(json.dumps(report_data()))
    command = [sys.executable, '-m', 'backend.app.import_ci', '--report', str(path), '--repo', 'team/preview',
               '--pr', '24', '--sha', SOURCE['commit_sha'], '--run-id', source_id]
    def cli():
        return subprocess.run(command, env={**os.environ, 'DB_NAME': url.database}, capture_output=True,
                              text=True, check=True, timeout=15).stdout.strip()

    def app():
        return create_app(database_url=url, artifact_root=tmp_path / 'artifacts')

    engine = build_engine(url)
    try:
        with TestClient(app()) as client:
            message = cli()
            assert message.startswith('Imported CI run ')
            run_id = message.split()[-1]
            first = client.get(f'/api/runs/{run_id}').json()
            assert first['source'] == 'github_ci' and first['ci']['github_run_id'] == source_id
        assert cli() == f'Already imported CI run {run_id}'
        with TestClient(app()) as client:
            assert client.get(f'/api/runs/{run_id}').json() == first
    finally:
        with Session(engine) as session:
            session.execute(delete(CiRunRow).where(CiRunRow.repository == 'team/preview', CiRunRow.github_run_id == source_id))
            session.commit()
        engine.dispose()
