"""Property tests for e459adc (#69): alias-aware group lookup on every domain.

Bug: only enterprise had a name+alias group index, so on mobile/ICS
`get_techniques_used_by_group("Fancy Bear", "mobile-attack")` reported the
group as not found. The fix builds the same indices for every domain:
lowercase names AND aliases, where an alias never overwrites a primary name.
"""

import random
from types import SimpleNamespace

import pytest
from mcp.server.mcpserver.exceptions import ToolError

import mitre_mcp.mitre_mcp_server as entry
from mitre_mcp.data import AttackContext
from mitre_mcp.server import _load_domain
from mitre_mcp.tools import get_techniques_used_by_group

SEED = 0xE459ADC
DOMAINS = ("enterprise-attack", "mobile-attack", "ics-attack")
VOCAB = [
    "APT28",
    "Fancy Bear",
    "Sofacy",
    "Sednit",
    "APT29",
    "Cozy Bear",
    "Lazarus",
    "Hidden Cobra",
    "Turla",
    "Snake",
    "Sandworm",
    "Voodoo Bear",
    "OilRig",
    "Helix Kitten",
]


class FakeData:
    """Stands in for MitreAttackData: a fixed group list, one technique per group."""

    def __init__(self, groups):
        self.groups = groups

    def get_groups(self, remove_revoked_deprecated=False):
        return list(self.groups)

    def get_mitigations(self, remove_revoked_deprecated=False):
        return []

    def get_techniques(self, include_subtechniques=True, remove_revoked_deprecated=False):
        return []

    def get_tactics(self, remove_revoked_deprecated=False):
        return []

    def get_software(self, remove_revoked_deprecated=False):
        return []

    def get_techniques_used_by_group(self, group_id):
        obj = {"id": f"attack-pattern--{group_id}", "name": "T", "type": "attack-pattern"}
        return [{"object": obj, "relationship": {}}]


def _random_case(rng, s):
    return "".join(c.upper() if rng.random() < 0.5 else c.lower() for c in s)


def _random_groups(rng):
    groups = []
    for i in range(rng.randrange(1, 7)):
        groups.append(
            {
                "id": f"intrusion-set--{i}",
                "name": _random_case(rng, rng.choice(VOCAB)),
                "aliases": [_random_case(rng, rng.choice(VOCAB)) for _ in range(rng.randrange(4))],
            }
        )
    return groups


def _oracle(groups):
    """Documented rule: a primary name always wins; among aliases the first group wins."""
    by_alias, by_name = {}, {}
    for g in groups:
        by_name[g["name"].lower()] = g
        for a in g["aliases"]:
            by_alias.setdefault(a.lower(), g)
    return {**by_alias, **by_name}


@pytest.mark.parametrize("case", range(40))
def test_every_name_and_alias_resolves_on_every_domain(monkeypatch, case):
    rng = random.Random(SEED + case)
    stores = {d: FakeData(_random_groups(rng)) for d in DOMAINS}
    if case == 0:  # the original reproducer: a mobile group known by its alias
        stores["mobile-attack"] = FakeData(
            [{"id": "intrusion-set--apt28", "name": "APT28", "aliases": ["Fancy Bear"]}]
        )
    by_path = {f"/{d}.json": stores[d] for d in DOMAINS}
    monkeypatch.setattr(entry, "MitreAttackData", lambda path: by_path[path])

    # Enterprise is built eagerly like the lifespan does; mobile/ICS go
    # through the production lazy loader on first use.
    ent, ent_idx, ent_lists = _load_domain("/enterprise-attack.json")
    actx = AttackContext(
        enterprise_attack=ent,
        domain_indices={"enterprise-attack": ent_idx},
        domain_lists={"enterprise-attack": ent_lists},
        domain_paths={d: f"/{d}.json" for d in DOMAINS},
        domain_loader=_load_domain,
    )
    ctx = SimpleNamespace(request_context=SimpleNamespace(lifespan_context=actx))

    for domain in DOMAINS:
        expected = _oracle(stores[domain].groups)
        for key, group in expected.items():
            result = get_techniques_used_by_group(ctx, _random_case(rng, key), domain=domain)
            assert result["group"]["id"] == group["id"], (domain, key)
        with pytest.raises(ToolError, match="not found"):
            get_techniques_used_by_group(ctx, "no such group zz", domain=domain)
