"""Property tests for 8bd992a (#33): CORS exposes the Mcp-Session-Id header.

Bug: cross-origin browser clients read `mcp-session-id` as null because the
CORS layer did not expose it, so the web client could not keep its session.
The fix adds Mcp-Session-Id to Access-Control-Expose-Headers for every
allowed origin.
"""

import random

import pytest
from starlette.testclient import TestClient

from mitre_mcp.config import Config
from mitre_mcp.http import build_http_app, build_transport_security

SEED = 0x8BD992A
ORIGIN_POOL = [
    "http://localhost:5173",
    "http://127.0.0.1:3000",
    "https://ui.example.com",
    "https://mitre-mcp.netlify.app",
    "http://intranet.local:8080",
]


@pytest.mark.parametrize("case", range(15))
def test_allowed_cross_origin_responses_expose_mcp_session_id(monkeypatch, case):
    rng = random.Random(SEED + case)
    if case == 0 or rng.random() < 0.25:
        monkeypatch.setattr(Config, "CORS_ORIGINS", "*")
        allowed = ["https://anything.example", rng.choice(ORIGIN_POOL)]
    else:
        allowed = rng.sample(ORIGIN_POOL, rng.randrange(1, len(ORIGIN_POOL) + 1))
        monkeypatch.setattr(Config, "CORS_ORIGINS", " , ".join(allowed))
    monkeypatch.setattr(Config, "HTTP_AUTH_TOKEN", rng.choice([None, "", "s3cret"]))
    host = rng.choice(["localhost", "127.0.0.1", "0.0.0.0"])

    app = build_http_app(host, build_transport_security(host, 8000))
    client = TestClient(app)
    for origin in allowed:
        response = client.get(f"/no-such-path-{rng.randrange(100)}", headers={"Origin": origin})
        exposed = response.headers.get("access-control-expose-headers", "")
        assert "mcp-session-id" in [h.strip().lower() for h in exposed.split(",")], origin
