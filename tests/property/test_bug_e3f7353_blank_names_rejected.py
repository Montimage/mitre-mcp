"""Property tests for e3f7353: whitespace-only names fail validation.

Bug: `validate_name("   ", "group_name")` returned "" instead of failing. The
fix re-checks the name after stripping: blank input raises
ValidationError("<field> cannot be empty"); any other name comes back stripped.
"""

import random
import string

import pytest

from mitre_mcp.validators import ValidationError, validate_name

SEED = 0xE3F7353
NBSP, EM_SPACE, IDEO_SPACE = chr(0xA0), chr(0x2003), chr(0x3000)
WHITESPACE = " \t\n\r\x0b\x0c" + NBSP + EM_SPACE + IDEO_SPACE
TEXT = string.ascii_letters + string.digits + " -_.'()&"


def test_blank_names_raise_and_others_come_back_stripped():
    rng = random.Random(SEED)
    with pytest.raises(ValidationError, match="group_name cannot be empty"):
        validate_name("   ", "group_name")  # the original reproducer
    for _ in range(500):
        field = rng.choice(["group_name", "mitigation_name", "tactic_shortname", "name"])
        if rng.random() < 0.5:
            blank = "".join(rng.choice(WHITESPACE) for _ in range(rng.randrange(1, 12)))
            with pytest.raises(ValidationError, match=f"{field} cannot be empty"):
                validate_name(blank, field)
        else:
            core = rng.choice(string.ascii_letters)
            core += "".join(rng.choice(TEXT) for _ in range(rng.randrange(0, 40)))
            core = core.strip()
            left = "".join(rng.choice(" " + NBSP) for _ in range(rng.randrange(0, 4)))
            right = "".join(rng.choice(" " + NBSP) for _ in range(rng.randrange(0, 4)))
            assert validate_name(left + core + right, field) == core
