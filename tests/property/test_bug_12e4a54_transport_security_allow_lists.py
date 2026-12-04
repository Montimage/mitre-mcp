"""Property tests for 12e4a54 (#32): DNS-rebinding lists follow --host and CORS origins.

Bug: the allow-list stayed localhost-only, so `--host 0.0.0.0` with
`MITRE_CORS_ORIGINS=https://ui.example.com` answered every remote Host/Origin
with 421/403. The fix derives the lists from the bind host and the configured
origins: loopback always allowed, a non-loopback bind host and each origin's
host added, and an explicit "*" disables the protection.
"""

import random
from urllib.parse import urlparse

import pytest

from mitre_mcp.config import Config
from mitre_mcp.http import build_transport_security

SEED = 0x12E4A54
LOOPBACK_HOSTS = ["127.0.0.1:*", "localhost:*", "[::1]:*"]
LOOPBACK_ORIGINS = ["http://127.0.0.1:*", "http://localhost:*", "http://[::1]:*"]
HOSTS = ["0.0.0.0", "localhost", "127.0.0.1", "::1", "192.168.1.20", "mitre.internal", "10.0.0.5"]
NAMES = ["ui.example.com", "localhost", "10.1.2.3", "app.corp", "mitre-mcp.netlify.app"]


def _origin(rng):
    scheme = rng.choice(["http", "https"])
    port = rng.choice(["", f":{rng.randrange(1, 65536)}"])
    return f"{scheme}://{rng.choice(NAMES)}{port}"


@pytest.mark.parametrize("case", range(60))
def test_allow_lists_follow_bind_host_and_configured_origins(monkeypatch, case):
    rng = random.Random(SEED + case)
    if case == 0:  # the original reproducer
        host, origins = "0.0.0.0", ["https://ui.example.com"]
    else:
        host, origins = rng.choice(HOSTS), [_origin(rng) for _ in range(rng.randrange(0, 4))]
    wildcard = case != 0 and rng.random() < 0.15
    monkeypatch.setattr(Config, "CORS_ORIGINS", ", ".join(origins + (["*"] if wildcard else [])))

    settings = build_transport_security(host, rng.randrange(1, 65536))

    if wildcard:
        assert settings.enable_dns_rebinding_protection is False
        return
    assert settings.enable_dns_rebinding_protection is True
    for h in LOOPBACK_HOSTS:
        assert h in settings.allowed_hosts
    for o in LOOPBACK_ORIGINS + origins:
        assert o in settings.allowed_origins
    if host not in ("127.0.0.1", "localhost", "::1"):
        assert f"{host}:*" in settings.allowed_hosts
    for o in origins:
        netloc = urlparse(o).netloc
        assert (netloc if ":" in netloc else f"{netloc}:*") in settings.allowed_hosts
    assert len(settings.allowed_hosts) == len(set(settings.allowed_hosts))
