"""Property tests for 7a48366 (#26): CORS defaults to localhost, never with credentials.

Bug: the default config reflected any Origin (e.g. https://evil.example) with
Access-Control-Allow-Credentials: true. The fix defaults MITRE_CORS_ORIGINS to
localhost development origins and never allows credentials, even for "*".
"""

import random

import pytest
from starlette.testclient import TestClient

from mitre_mcp.config import Config
from mitre_mcp.http import build_http_app, build_transport_security

SEED = 0x7A48366
DEFAULT_ORIGINS = (
    "http://localhost:5173,http://127.0.0.1:5173,http://localhost:3000,http://127.0.0.1:3000"
)
POOL = [
    "https://evil.example",
    "http://localhost:5173",
    "http://127.0.0.1:3000",
    "https://ui.example.com",
    "null",
    "http://localhost:9999",
]


@pytest.mark.parametrize("case", range(15))
def test_no_response_allows_credentials_and_unlisted_origins_get_no_acao(monkeypatch, case):
    rng = random.Random(SEED + case)
    choice = "default" if case == 0 else rng.choice(["default", "list", "*"])
    config = {
        "default": DEFAULT_ORIGINS,
        "list": ",".join(rng.sample(POOL[1:], rng.randrange(1, 4))),
        "*": "*",
    }[choice]
    monkeypatch.setattr(Config, "CORS_ORIGINS", config)
    monkeypatch.setattr(Config, "HTTP_AUTH_TOKEN", None)
    allowed = {o.strip() for o in config.split(",")}
    client = TestClient(build_http_app("localhost", build_transport_security("localhost", 8000)))

    for origin in ["https://evil.example"] + rng.sample(POOL, 3):
        simple = client.get("/no-such-path", headers={"Origin": origin})
        preflight = client.options(
            "/mcp",
            headers={"Origin": origin, "Access-Control-Request-Method": "POST"},
        )
        for response in (simple, preflight):
            assert "access-control-allow-credentials" not in response.headers
            if config != "*" and origin not in allowed:
                assert "access-control-allow-origin" not in response.headers
