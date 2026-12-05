"""Property tests for 37e4366: the download path reads Config.DOWNLOAD_TIMEOUT_SECONDS.

Bug: the downloader read a non-existent `Config.TIMEOUT_SECONDS`, so every
download died with AttributeError before any request went out. The fix uses
the configured MITRE_DOWNLOAD_TIMEOUT value for the HTTP client.
"""

import asyncio
import random

import pytest

from mitre_mcp import data as data_mod
from mitre_mcp.config import Config

SEED = 0x37E4366


class _Sentinel(Exception):
    pass


@pytest.mark.parametrize("case", range(20))
def test_download_client_gets_the_configured_timeout(monkeypatch, tmp_path, case):
    rng = random.Random(SEED + case)
    timeout = 120 if case == 0 else rng.randrange(1, 10_000)
    monkeypatch.setattr(Config, "DOWNLOAD_TIMEOUT_SECONDS", timeout)
    monkeypatch.setattr(data_mod, "check_disk_space", lambda *a, **k: None)
    seen = {}

    def recording_client(*args, **kwargs):
        seen.update(kwargs)
        raise _Sentinel()

    monkeypatch.setattr(data_mod.httpx, "AsyncClient", recording_client)

    # Empty cache dir: the stale-cache fallback cannot swallow the error.
    with pytest.raises(_Sentinel):
        asyncio.run(data_mod.download_and_save_attack_data_async(str(tmp_path / "c"), force=True))
    assert seen["timeout"] == timeout
