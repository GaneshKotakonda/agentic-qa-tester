import json

import pytest
from playwright.sync_api import TimeoutError as PlaywrightTimeout, sync_playwright

from runner.executor import build_url, execute_step, run_test


def test_actions_without_an_assertion_cannot_pass(tmp_path):
    spec = tmp_path / 'spec.json'
    spec.write_text(json.dumps({'name': 'Navigate only', 'steps': [{'action': 'goto', 'path': '/login'}]}))
    with pytest.raises(ValueError, match='verification'):
        run_test(str(spec), 'http://localhost:5173', str(tmp_path / 'runs'))
    report, = (tmp_path / 'runs').glob('*/result.json')
    assert json.loads(report.read_text())['status'] == 'FAIL'


@pytest.mark.parametrize('path', ['/https://example.test/', '/\\example.test/path', '/path\n'])
def test_navigation_cannot_change_origin_or_use_ambiguous_paths(path):
    with pytest.raises(ValueError):
        build_url('http://localhost:5173', path)


def test_url_verification_treats_path_as_literal():
    with sync_playwright() as playwright, playwright.chromium.launch() as browser:
        page = browser.new_page()
        page.goto('http://localhost:5173/login')
        with pytest.raises(PlaywrightTimeout):
            execute_step(page, {'action': 'wait_for_url', 'path': '/log*'}, 'http://localhost:5173', timeout_ms=100)


def test_browser_disconnect_does_not_verify_login():
    from unittest.mock import Mock

    from runner.agent.demo import BASE_URL, DEMO_POLICY, SUCCESS_STEP
    from runner.agent.loop import run_agent
    from runner.agent.state import AgentConfig

    with sync_playwright() as playwright, playwright.chromium.launch() as browser:
        page = browser.new_page()
        page.goto(f'{BASE_URL}/login')

        def disconnect(**_kwargs):
            browser.close()
            return '{"status":"done"}'

        provider = Mock()
        provider.generate.side_effect = disconnect
        result = run_agent(page=page, base_url=BASE_URL, goal='Check Dashboard', success_step=SUCCESS_STEP,
                           provider=provider, policy=DEMO_POLICY, secrets={},
                           config=AgentConfig(action_timeout_ms=300))
    assert not browser.is_connected()
    assert result.status == 'INCONCLUSIVE'
    assert result.verification != 'passed'


def test_slow_local_response_is_bounded():
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread
    from time import sleep

    class SlowPage(BaseHTTPRequestHandler):
        def do_GET(self):
            sleep(0.18)
            body = b'<title>Ready</title><h1>Loaded</h1>'
            try:
                self.send_response(200)
                self.send_header('Content-Type', 'text/html')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def log_message(self, *_args):
            pass

    with ThreadingHTTPServer(('127.0.0.1', 0), SlowPage) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        url = f'http://127.0.0.1:{server.server_port}'
        step = {'action': 'goto', 'path': '/slow'}
        try:
            with sync_playwright() as playwright, playwright.chromium.launch() as browser:
                page = browser.new_page()
                with pytest.raises(PlaywrightTimeout):
                    execute_step(page, step, url, timeout_ms=20)
                page.close()
                page = browser.new_page()
                execute_step(page, step, url, timeout_ms=1500)
                assert page.get_by_role('heading', name='Loaded').is_visible()
        finally:
            server.shutdown()
            thread.join()
