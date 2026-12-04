"""Property tests for 85cf346 (#70, #86): per-user cache dir, atomic streamed downloads.

Bug: with MITRE_DATA_DIR unset the cache lived inside the installed package,
and a failed or corrupt download could overwrite the good cache file. The fix
moved the default to $XDG_CACHE_HOME/mitre-mcp (else ~/.cache/mitre-mcp) and
streams each download into a sibling temp file that replaces the cache only
after it validates, with no parse/re-serialize round trip.
"""

import asyncio
import json
import os
import random

import httpx
import pytest

import mitre_mcp
from mitre_mcp.config import Config
from mitre_mcp.data import download_domain

SEED = 0x85CF346
PKG_DIR = os.path.dirname(os.path.abspath(mitre_mcp.__file__))


def _download(body: bytes, status: int, out: str):
    transport = httpx.MockTransport(lambda request: httpx.Response(status, content=body))

    async def go():
        async with httpx.AsyncClient(transport=transport) as client:
            return await download_domain(
                client, "enterprise", "https://example.invalid/e.json", out
            )

    return asyncio.run(go())


def _random_bundle(rng: random.Random) -> dict:
    return {
        "type": "bundle",
        "id": f"bundle--{rng.randrange(10**9)}",
        "objects": [
            {"type": "attack-pattern", "id": f"attack-pattern--{rng.randrange(10**9)}"}
            for _ in range(rng.randrange(0, 6))
        ],
    }


def _random_invalid_body(rng: random.Random) -> bytes:
    fixed = [
        b"not json",
        b"",
        b"[]",
        b'{"type": "bundle"}',
        b'{"objects": []}',
        b'{"type": "collection", "objects": []}',
        b'{"type": "bundle", "objects": {}}',
    ]
    if rng.random() < 0.5:
        return rng.choice(fixed)
    full = json.dumps(_random_bundle(rng)).encode()
    return full[: rng.randrange(1, len(full))]  # truncated JSON never parses


def test_default_data_dir_is_a_per_user_cache_outside_the_package(monkeypatch, tmp_path):
    rng = random.Random(SEED)
    monkeypatch.setattr(Config, "DATA_DIR", None)
    for i in range(60):
        if rng.random() < 0.3:
            monkeypatch.delenv("XDG_CACHE_HOME", raising=False)
            home = str(tmp_path / f"home{i}")
            monkeypatch.setenv("HOME", home)
            expected = os.path.join(home, ".cache", "mitre-mcp")
        else:
            xdg = str(tmp_path / f"xdg-{rng.randrange(10**6)}")
            monkeypatch.setenv("XDG_CACHE_HOME", xdg)
            expected = os.path.join(xdg, "mitre-mcp")
        got = Config.get_data_dir()
        assert got == expected
        assert not os.path.abspath(got).startswith(PKG_DIR + os.sep)


@pytest.mark.parametrize("case", range(40))
def test_failed_download_leaves_the_cache_file_untouched(tmp_path, case):
    rng = random.Random(SEED + case)
    out = tmp_path / "enterprise-attack.json"
    original = json.dumps(_random_bundle(rng)).encode()
    out.write_bytes(original)
    if case == 0:
        body, status = b"not json", 200  # the original reproducer: corrupt body
    elif rng.random() < 0.6:
        body, status = _random_invalid_body(rng), 200
    else:
        body, status = b"upstream error", rng.choice([403, 404, 500, 502, 503])

    with pytest.raises(Exception):
        _download(body, status, str(out))

    assert out.read_bytes() == original
    assert not os.path.exists(str(out) + ".tmp")


@pytest.mark.parametrize("case", range(20))
def test_valid_download_lands_byte_for_byte(tmp_path, case):
    rng = random.Random(SEED * 7 + case)
    out = tmp_path / "enterprise-attack.json"
    out.write_bytes(json.dumps(_random_bundle(rng)).encode())
    body = json.dumps(_random_bundle(rng), indent=rng.choice([None, 1, 2, 4])).encode()

    validators = _download(body, 200, str(out))

    assert out.read_bytes() == body
    assert not os.path.exists(str(out) + ".tmp")
    assert validators == {"etag": "", "last_modified": ""}
