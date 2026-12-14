"""Restrict Chromium preview traffic to one public, TLS-verified origin."""

import select
import socket
import socketserver
from contextlib import contextmanager
from threading import BoundedSemaphore, Thread
from time import monotonic, sleep

from playwright.sync_api import Error as PlaywrightError

from runner.agent.safety import SafetyPolicy, attach_network_guard
from runner.config import TargetConfig, public_ipv4


class _PreviewTunnel(socketserver.StreamRequestHandler):
    timeout = 5

    def handle(self):
        try:
            line = self.rfile.readline(1024).split()
            authority = f'{self.server.host}:443'.encode()
            if line not in ([b'CONNECT', authority, b'HTTP/1.1'], [b'CONNECT', authority, b'HTTP/1.0']):
                self.wfile.write(b'HTTP/1.1 403 Forbidden\r\nConnection: close\r\n\r\n')
                return
            header_bytes = 0
            while header := self.rfile.readline(2048):
                header_bytes += len(header)
                if header_bytes > 8192 or not header.endswith(b'\r\n'):
                    return
                if header == b'\r\n':
                    break
            else:
                return

            # The numeric destination is validated before starting the listener.
            # Chromium still performs TLS with the original HTTPS hostname.
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as upstream:
                upstream.settimeout(5)
                upstream.connect((self.server.public_ip, 443))
                self.wfile.write(b'HTTP/1.1 200 Connection Established\r\n\r\n')
                peers = {self.connection: upstream, upstream: self.connection}
                deadline = monotonic() + 90
                while monotonic() < deadline:
                    readable, _, _ = select.select(list(peers), [], [], 5)
                    if not readable:
                        return
                    for sender in readable:
                        data = sender.recv(65_536)
                        if not data:
                            return
                        peers[sender].sendall(data)
        except OSError:
            return


class _PreviewProxy(socketserver.ThreadingTCPServer):
    daemon_threads = True

    def __init__(self, host, public_ip):
        self.host = host
        self.public_ip = public_ip
        self.slots = BoundedSemaphore(24)
        super().__init__(('127.0.0.1', 0), _PreviewTunnel)

    def verify_request(self, request, address):
        return self.slots.acquire(blocking=False)

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()


@contextmanager
def preview_context(playwright, target: TargetConfig):
    host = target.preview_host
    if host is None:
        raise ValueError('An approved preview host is required')
    with _PreviewProxy(host, public_ipv4(host)) as proxy:
        worker = Thread(target=proxy.serve_forever, kwargs={'poll_interval': 0.1}, daemon=True)
        worker.start()
        try:
            address, port = proxy.server_address
            with playwright.chromium.launch(
                headless=True,
                proxy={'server': f'http://{address}:{port}', 'bypass': '<-loopback>'},
                args=['--disable-quic', '--dns-prefetch-disable',
                      '--force-webrtc-ip-handling-policy=disable_non_proxied_udp'],
            ) as browser:
                with browser.new_context(service_workers='block', accept_downloads=False) as context:
                    policy = SafetyPolicy(frozenset({f'https://{host}:443'}), frozenset(), frozenset())
                    attach_network_guard(context, policy)
                    yield context
        finally:
            proxy.shutdown()
            worker.join()


def wait_for_preview(context, target: TargetConfig, *, timeout: float = 30):
    deadline = monotonic() + timeout
    page = context.new_page()
    try:
        while (remaining := deadline - monotonic()) > 0:
            attempt = max(1, int(min(remaining, 5) * 1000))
            try:
                response = page.goto(f'{target.base_url}/login', wait_until='domcontentloaded', timeout=attempt)
                if response is not None and response.ok:
                    page.locator('#root > *').first.wait_for(state='visible', timeout=max(1, int(
                        min(deadline - monotonic(), 3) * 1000,
                    )))
                    return
            except PlaywrightError:
                pass
            sleep(max(0, min(0.25, deadline - monotonic())))
        raise TimeoutError('Preview did not render the login page before the readiness deadline')
    finally:
        page.close()
