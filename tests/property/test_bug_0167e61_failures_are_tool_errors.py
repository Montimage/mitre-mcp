"""Property tests for 0167e61 (#47): failures are MCP tool errors, not success payloads.

Bug: `get_technique_by_id("T9999")` returned `{"error": "..."}` as a normal
result, so clients saw isError=false. The fix raises ToolError for every
invalid input and every unknown entity, keeping the same message text.
"""

import random
import re
import string
from types import SimpleNamespace

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from mitre_mcp import tools
from mitre_mcp.data import AttackContext, build_domain_indices, build_domain_lists

SEED = 0x0167E61
DOMAINS = ("enterprise-attack", "mobile-attack", "ics-attack")
TECHNIQUE = {
    "id": "attack-pattern--1",
    "type": "attack-pattern",
    "name": "Known",
    "external_references": [{"source_name": "mitre-attack", "external_id": "T1055"}],
}


class FakeData:
    def get_techniques(self, include_subtechniques=True, remove_revoked_deprecated=False):
        return [TECHNIQUE]

    def get_groups(self, remove_revoked_deprecated=False):
        return [{"id": "intrusion-set--1", "name": "Known Group", "aliases": ["KG"]}]

    def get_mitigations(self, remove_revoked_deprecated=False):
        return [{"id": "course-of-action--1", "name": "Known Mitigation"}]

    def get_tactics(self, remove_revoked_deprecated=False):
        return []

    def get_software(self, remove_revoked_deprecated=False):
        return []

    def get_techniques_used_by_group(self, group_id):
        return []

    def get_techniques_mitigated_by_mitigation(self, mitigation_id):
        return []

    def get_techniques_by_tactic(self, tactic_shortname, domain, remove_revoked_deprecated=False):
        return []


def _ctx():
    data = FakeData()
    actx = AttackContext(
        enterprise_attack=data,
        mobile_attack=data,
        ics_attack=data,
        domain_indices={d: build_domain_indices(data) for d in DOMAINS},
        domain_lists={d: build_domain_lists(data) for d in DOMAINS},
    )
    return SimpleNamespace(request_context=SimpleNamespace(lifespan_context=actx))


def _bad_domain(rng):
    while True:
        s = "".join(rng.choice(string.ascii_lowercase + "-") for _ in range(rng.randrange(0, 20)))
        if s not in DOMAINS:
            return s


def _bad_technique_id(rng):
    while True:
        s = "".join(rng.choice("Tt0123456789.x ") for _ in range(rng.randrange(1, 12)))
        if not re.match(r"^T\d{4}(\.\d{3})?$", s.upper()):
            return s


def _unknown_technique_id(rng):
    while True:
        sub = f".{rng.randrange(1000):03d}" if rng.random() < 0.5 else ""
        s = f"T{rng.randrange(10000):04d}{sub}"
        if s != "T1055":
            return s


def _calls(rng, ctx):
    domain = rng.choice(DOMAINS)
    name = "unknown " + "".join(rng.choice(string.ascii_letters) for _ in range(8))
    return [
        lambda: tools.get_techniques(ctx, domain=_bad_domain(rng)),
        lambda: tools.get_tactics(ctx, domain=_bad_domain(rng)),
        lambda: tools.get_groups(ctx, domain=domain, limit=rng.choice([0, -1, 201, 10**6])),
        lambda: tools.get_software(ctx, domain=domain, offset=-rng.randrange(1, 100)),
        lambda: tools.get_mitigations(ctx, domain=_bad_domain(rng)),
        lambda: tools.get_technique_by_id(ctx, technique_id=_bad_technique_id(rng), domain=domain),
        lambda: tools.get_technique_by_id(
            ctx, technique_id=_unknown_technique_id(rng), domain=domain
        ),
        lambda: tools.get_techniques_used_by_group(ctx, group_name=name, domain=domain),
        lambda: tools.get_techniques_mitigated_by_mitigation(
            ctx, mitigation_name=name, domain=domain
        ),
        lambda: tools.get_techniques_by_tactic(ctx, tactic_shortname="x" * 51, domain=domain),
        lambda: tools.get_techniques_used_by_group(ctx, group_name=" \t ", domain=domain),
    ]


def test_every_failure_raises_tool_error_never_returns():
    rng = random.Random(SEED)
    ctx = _ctx()
    # the original reproducer
    with pytest.raises(ToolError, match="Technique 'T9999' not found"):
        tools.get_technique_by_id(ctx, technique_id="T9999")
    for _ in range(30):
        for call in _calls(rng, ctx):
            with pytest.raises(ToolError) as exc:
                result = call()
                pytest.fail(f"returned a success payload instead of raising: {result!r}")
            assert str(exc.value)


def test_known_entities_still_succeed():
    ctx = _ctx()
    rng = random.Random(SEED + 1)
    for _ in range(20):
        domain = rng.choice(DOMAINS)
        tid = "".join(c.lower() if rng.random() < 0.5 else c for c in "T1055")
        found = tools.get_technique_by_id(ctx, technique_id=tid, domain=domain)
        assert found["technique"]["mitre_id"] == "T1055"
        group = tools.get_techniques_used_by_group(ctx, group_name="kg", domain=domain)
        assert group["group"]["name"] == "Known Group"
