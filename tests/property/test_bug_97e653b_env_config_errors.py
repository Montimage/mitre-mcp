"""Property tests for 97e653b (#71): malformed MITRE_* settings exit with one line.

Bug: `MITRE_DEFAULT_PAGE_SIZE=abc` crashed the import with a raw ValueError
traceback and `MITRE_LOG_LEVEL=VERBOSE` with an AttributeError. The fix reads
integers and log levels through validators that raise SystemExit with a
one-line message naming the variable.
"""

import logging
import os
import random
import string
import subprocess
import sys

import pytest

from mitre_mcp.config import _env_int, _env_log_level

SEED = 0x97E653B
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
INT_VARS = ["MITRE_DEFAULT_PAGE_SIZE", "MITRE_MAX_PAGE_SIZE", "MITRE_DOWNLOAD_TIMEOUT"]
LEVELS = sorted(logging.getLevelNamesMapping())


def _non_integer(rng):
    pool = ["abc", "", " ", "1.5", "1e3", "ten", "0x10", "--1", "12abc", "1 2"]
    if rng.random() < 0.5:
        return rng.choice(pool)
    return "".join(rng.choice(string.ascii_letters + ".,-") for _ in range(rng.randrange(1, 8)))


def _bad_level(rng):
    while True:
        s = "".join(rng.choice(string.ascii_letters) for _ in range(rng.randrange(1, 9)))
        if s.upper() not in LEVELS:
            return s


def test_integer_settings_parse_or_exit_naming_the_variable(monkeypatch):
    rng = random.Random(SEED)
    for _ in range(200):
        name = rng.choice(INT_VARS)
        if rng.random() < 0.5:
            n = rng.randrange(-(10**6), 10**6)
            monkeypatch.setenv(name, rng.choice(["", " "]) + str(n) + rng.choice(["", " "]))
            assert _env_int(name, 7) == n
        else:
            monkeypatch.setenv(name, _non_integer(rng))
            with pytest.raises(SystemExit) as exc:
                _env_int(name, 7)
            message = str(exc.value.code)
            assert name in message and "\n" not in message
    monkeypatch.delenv("MITRE_DEFAULT_PAGE_SIZE", raising=False)
    assert _env_int("MITRE_DEFAULT_PAGE_SIZE", 20) == 20


def test_log_level_parses_or_exits_naming_the_variable(monkeypatch):
    rng = random.Random(SEED + 1)
    for _ in range(200):
        if rng.random() < 0.5:
            raw = "".join(c.lower() if rng.random() < 0.5 else c for c in rng.choice(LEVELS))
            monkeypatch.setenv("MITRE_LOG_LEVEL", raw)
            assert _env_log_level("MITRE_LOG_LEVEL", "INFO") == raw
        else:
            monkeypatch.setenv("MITRE_LOG_LEVEL", _bad_level(rng))
            with pytest.raises(SystemExit) as exc:
                _env_log_level("MITRE_LOG_LEVEL", "INFO")
            assert "MITRE_LOG_LEVEL" in str(exc.value.code)


BAD_IMPORT_CASES = [("MITRE_DEFAULT_PAGE_SIZE", "abc"), ("MITRE_LOG_LEVEL", "VERBOSE")] + [
    (random.Random(SEED + i).choice(INT_VARS), _non_integer(random.Random(SEED + 100 + i)))
    for i in range(4)
]


@pytest.mark.parametrize("name,raw", BAD_IMPORT_CASES)
def test_importing_config_with_a_bad_value_prints_one_line_no_traceback(name, raw):
    env = {k: v for k, v in os.environ.items() if not k.startswith("MITRE_")}
    env.update({name: raw, "PYTHONPATH": REPO})
    proc = subprocess.run(
        [sys.executable, "-c", "import mitre_mcp.config"],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode != 0
    assert "Traceback" not in proc.stderr
    assert name in proc.stderr
    assert len(proc.stderr.strip().splitlines()) == 1
