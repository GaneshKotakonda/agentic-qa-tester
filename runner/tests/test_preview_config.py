from unittest.mock import Mock

import pytest
from playwright.sync_api import TimeoutError as BrowserTimeout

from runner.config import TargetConfig, load_target, public_ipv4
from runner.preview import wait_for_preview


@pytest.mark.parametrize('url', [
    'https://other.example.test', 'http://approved.example.test', 'https://127.0.0.1',
    'https://approved.example.test:444', 'https://approved.example.test@evil.test',
    'https://approved.example.test\\@evil.test', 'https://approved.example.test/?token=1',
])
def test_preview_rejects_unapproved_or_ambiguous_urls(url):
    with pytest.raises(ValueError):
        load_target({'QA_BASE_URL': url, 'QA_APPROVED_HOSTS': 'approved.example.test'})


@pytest.mark.parametrize('address', ['127.0.0.1', '169.254.169.254', '10.1.0.2', '100.100.100.200', '168.63.129.16'])
def test_preview_rejects_private_dns_answers(address, monkeypatch):
    monkeypatch.setattr('runner.config.socket.getaddrinfo', lambda *args, **kwargs: [
        (2, 1, 6, '', ('93.184.216.34', 443)), (2, 1, 6, '', (address, 443)),
    ])
    with pytest.raises(ValueError, match='public'):
        public_ipv4('approved.example.test')


def test_preview_readiness_times_out_without_a_rendered_app(monkeypatch):
    context = Mock()
    context.new_page.return_value.goto.side_effect = BrowserTimeout('not ready')
    target = TargetConfig('https://approved.example.test', 'approved.example.test')
    with pytest.raises(TimeoutError, match='Preview'):
        wait_for_preview(context, target, timeout=0.02)
    assert context.new_page.return_value.goto.called


def test_https_preview_renders_through_pinned_transport_and_blocks_redirect(tmp_path, monkeypatch):
    import socket
    import ssl
    import subprocess
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread
    from types import SimpleNamespace

    from playwright.sync_api import Error, sync_playwright
    from runner.preview import preview_context

    cert, key = tmp_path / 'cert.pem', tmp_path / 'key.pem'
    host = 'approved.example.test'
    subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '1',
                    '-subj', f'/CN={host}', '-addext', f'subjectAltName=DNS:{host}',
                    '-keyout', str(key), '-out', str(cert)], check=True, capture_output=True)
    monkeypatch.setenv('NODE_EXTRA_CA_CERTS', str(cert))
    hits = []

    class FixtureServer(BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            if self.path == '/redirect':
                self.send_response(302)
                self.send_header('Location', 'http://127.0.0.1/forbidden')
                self.end_headers()
            else:
                body = b'<html><div id="root"><h1>Preview ready</h1></div></html>'
                self.send_response(200)
                self.send_header('Content-Type', 'text/html')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(('127.0.0.1', 0), FixtureServer) as https:
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(cert, key)
        https.socket = tls.wrap_socket(https.socket, server_side=True)
        server = Thread(target=https.serve_forever, daemon=True)
        server.start()
        upstream = []
        pinned = '203.0.113.7'

        class LoopbackSocket(socket.socket):
            def connect(self, address):
                upstream.append(address)
                assert address == (pinned, 443)
                return super().connect(https.server_address)

        monkeypatch.setattr('runner.preview.public_ipv4', lambda _: pinned)
        monkeypatch.setattr('runner.preview.socket', SimpleNamespace(
            AF_INET=socket.AF_INET, SOCK_STREAM=socket.SOCK_STREAM, socket=LoopbackSocket,
        ))
        target = load_target({'QA_BASE_URL': f'https://{host}', 'QA_APPROVED_HOSTS': host})
        try:
            with sync_playwright() as playwright, preview_context(playwright, target) as context:
                wait_for_preview(context, target, timeout=10)
                page = context.new_page()
                with pytest.raises(Error):
                    page.goto(f'{target.base_url}/redirect', timeout=5_000)
                with pytest.raises(Error):
                    page.goto('http://127.0.0.1/forbidden', timeout=5_000)
            assert hits == ['/login', '/redirect']
            assert upstream and set(upstream) == {(pinned, 443)}
        finally:
            https.shutdown()
            server.join()
