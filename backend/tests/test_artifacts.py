from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from backend.app.main import create_app
from backend.app.models import RunRow
from backend.tests.test_run_execution import read_run, save_case


@pytest.fixture
def evidence(tmp_path):
    root = tmp_path / 'artifacts'
    app = create_app(database_url=f"sqlite:///{tmp_path / 'qa.db'}", artifact_root=root)
    with TestClient(app) as client:
        case_id = save_case(client)
        run_id = str(uuid4())
        directory = root / run_id
        directory.mkdir(parents=True)
        with app.state.session_factory() as session:
            session.add(RunRow(id=run_id, test_case_id=case_id, status='failed', artifact_dir=str(directory)))
            session.commit()
        yield client, run_id, directory


def test_available_evidence_and_expiration(evidence):
    client, run_id, directory = evidence
    (directory / 'failure.png').write_bytes(b'\x89PNG\r\n\x1a\nmasked')
    (directory / 'trace.zip').write_bytes(b'PK\x03\x04trace')
    assert read_run(client, run_id)['artifacts'] == ['failure.png', 'trace.zip']

    uri = f'/api/runs/{run_id}/artifacts/'
    screenshot = client.get(uri + 'failure.png')
    assert screenshot.status_code == 200
    assert screenshot.content.endswith(b'masked')
    assert screenshot.headers['content-type'] == 'image/png'
    assert screenshot.headers['x-content-type-options'] == 'nosniff'
    trace = client.get(uri + 'trace.zip')
    assert trace.status_code == 200
    assert trace.headers['content-disposition'] == 'attachment; filename="trace.zip"'

    (directory / 'failure.png').unlink()
    assert read_run(client, run_id)['artifacts'] == ['trace.zip']
    missing = client.get(uri + 'failure.png')
    assert missing.status_code == 404
    assert 'missing or expired' in missing.json()['detail']


@pytest.mark.parametrize('filename', ['secrets.txt', '%2e%2e%2fsecrets.txt', '%252e%252e%252fsecrets.txt', '..%5csecrets.txt'])
def test_only_approved_basenames_are_served(evidence, filename):
    client, run_id, directory = evidence
    (directory / 'secrets.txt').write_text('never send this')
    response = client.get(f'/api/runs/{run_id}/artifacts/{filename}')
    assert response.status_code == 404
    assert 'never send this' not in response.text


@pytest.mark.parametrize('link_type', ['file', 'directory', 'hardlink'])
def test_artifact_resolution_rejects_links_to_host_files(evidence, tmp_path, link_type):
    client, run_id, directory = evidence
    outside = tmp_path / 'outside'
    outside.mkdir()
    secret = outside / 'failure.png'
    secret.write_bytes(b'host secret')
    if link_type == 'directory':
        directory.rmdir()
        directory.symlink_to(outside, target_is_directory=True)
    elif link_type == 'hardlink':
        (directory / 'failure.png').hardlink_to(secret)
    else:
        (directory / 'failure.png').symlink_to(secret)
    assert read_run(client, run_id)['artifacts'] == []
    response = client.get(f'/api/runs/{run_id}/artifacts/failure.png')
    assert response.status_code == 404
    assert b'host secret' not in response.content


def test_unregistered_run_directory_is_not_served(evidence):
    client, _, directory = evidence
    unknown = str(uuid4())
    unregistered = directory.parent / unknown
    unregistered.mkdir()
    (unregistered / 'result.json').write_text('{"status":"passed"}')
    assert client.get(f'/api/runs/{unknown}/artifacts/result.json').status_code == 404
    assert client.get('/api/runs/not-a-run-id/artifacts/result.json').status_code == 404


def test_registered_path_cannot_point_outside_artifact_root(evidence, tmp_path):
    client, run_id, directory = evidence
    outside = tmp_path / 'outside' / run_id
    outside.mkdir(parents=True)
    (outside / 'result.json').write_text('private file')
    (directory / 'result.json').write_text('different file')
    with client.app.state.session_factory() as session:
        session.get(RunRow, run_id).artifact_dir = str(outside)
        session.commit()
    assert read_run(client, run_id)['artifacts'] == []
    assert client.get(f'/api/runs/{run_id}/artifacts/result.json').status_code == 404
