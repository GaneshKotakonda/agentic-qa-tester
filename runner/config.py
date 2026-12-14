"""Configuration for the demo and explicitly approved HTTPS previews."""

import ipaddress
import re
import socket
from dataclasses import dataclass
from queue import Empty, Queue
from threading import Thread
from urllib.parse import urlsplit


DEMO_ORIGINS = frozenset({
    'http://localhost:5173', 'http://127.0.0.1:5173',
    'http://localhost:4173', 'http://127.0.0.1:4173',
})
DNS_HOST = re.compile(r'(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?')
PLATFORM_ADDRESSES = frozenset({ipaddress.IPv4Address('168.63.129.16')})


@dataclass(frozen=True)
class TargetConfig:
    base_url: str
    preview_host: str | None = None


def load_target(env, *, base_url=None, default='http://localhost:5173') -> TargetConfig:
    url = base_url if base_url is not None else env.get('QA_BASE_URL') or default
    if url.rstrip('/') in DEMO_ORIGINS and url.count('/') <= 3:
        return TargetConfig(url.rstrip('/'))
    if any(ord(char) <= 32 or ord(char) >= 127 for char in url) or any(char in url for char in '\\?#'):
        raise ValueError('Preview URL must be a plain HTTPS origin')
    try:
        parts = urlsplit(url)
        host = parts.hostname or ''
        valid_port = parts.port in (None, 443)
    except ValueError:
        raise ValueError('Preview URL must be a plain HTTPS origin') from None
    if (parts.scheme != 'https' or not valid_port or parts.path not in ('', '/')
            or parts.netloc.lower() not in (host, f'{host}:443') or not DNS_HOST.fullmatch(host)
            or host.endswith(('.localhost', '.local', '.internal', '.home.arpa'))):
        raise ValueError('Preview URL must name a public HTTPS host')
    approved = {item.strip().lower() for item in env.get('QA_APPROVED_HOSTS', '').split(',')}
    if host not in approved:
        raise ValueError('Preview host is not in QA_APPROVED_HOSTS')
    return TargetConfig(f'https://{host}', host)


def public_ipv4(host: str, *, timeout: float = 5) -> str:
    """Resolve once, reject mixed private answers and pin one public IPv4 address."""
    answers = Queue(maxsize=1)

    def resolve():
        try:
            answers.put(socket.getaddrinfo(host, 443, socket.AF_INET, socket.SOCK_STREAM))
        except OSError:
            answers.put([])

    Thread(target=resolve, daemon=True).start()
    try:
        records = answers.get(timeout=timeout)
    except Empty:
        raise ValueError('Preview DNS resolution timed out') from None
    addresses = [ipaddress.IPv4Address(record[4][0]) for record in records]
    if not addresses or any(
        not address.is_global or address.is_multicast or address in PLATFORM_ADDRESSES for address in addresses
    ):
        raise ValueError('Preview DNS must resolve exclusively to public IPv4 addresses')
    return str(addresses[0])
