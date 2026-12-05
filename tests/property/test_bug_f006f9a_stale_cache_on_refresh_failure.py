"""Property tests for f006f9a (#34): serve the stale cache when a refresh fails.

Bug: an expired cache plus a failed download propagated the exception and the
server refused to start offline. The fix returns the cached paths with a
warning when every domain file is on disk, and re-raises otherwise.
"""

import asyncio
import random
from unittest.mock import AsyncMock

import httpx
import pytest

from mitre_mcp import data as data_mod
from mitre_mcp.data import attack_data_paths, download_and_save_attack_data_async

SEED = 0xF006F9A
DOMAINS = ("enterprise", "mobile", "ics")


def _exception(rng):
    return rng.choice(
        [
            lambda: httpx.ConnectError("offline"),
            lambda: httpx.ReadTimeout("slow"),
            lambda: RuntimeError("boom"),
            lambda: ValueError("Invalid JSON for enterprise"),
            lambda: OSError("disk"),
        ]
    )()


@pytest.mark.parametrize("case", range(40))
def test_refresh_failure_serves_complete_cache_and_raises_otherwise(monkeypatch, tmp_path, case):
    rng = random.Random(SEED + case)
    paths = attack_data_paths(str(tmp_path))
    if case == 0:  # the original reproducer: complete stale cache, network down
        present = dict.fromkeys(DOMAINS, True)
    else:
        present = {d: rng.random() < 0.7 for d in DOMAINS}
    contents = {}
    for d in DOMAINS:
        if present[d]:
            contents[d] = f"cached {d} {rng.random()}".encode()
            with open(paths[d], "wb") as f:
                f.write(contents[d])
    if rng.random() < 0.5:
        with open(paths["metadata"], "w") as f:
            f.write('{"last_update": "2000-01-01T00:00:00+00:00", "domains": []}')

    error = _exception(rng)
    monkeypatch.setattr(data_mod, "download_domain", AsyncMock(side_effect=error))
    monkeypatch.setattr(data_mod, "check_disk_space", lambda *a, **k: None)
    force = rng.random() < 0.5

    if all(present.values()):
        assert asyncio.run(download_and_save_attack_data_async(str(tmp_path), force=force)) == paths
        for d in DOMAINS:
            with open(paths[d], "rb") as f:
                assert f.read() == contents[d]
    else:
        with pytest.raises(type(error)):
            asyncio.run(download_and_save_attack_data_async(str(tmp_path), force=force))
