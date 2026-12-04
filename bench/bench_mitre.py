#!/usr/bin/env python3
"""End-to-end benchmark and golden-output harness for mitre_mcp.

Drives the package directly -- never the lifespan download path, never the
network -- over the local ATT&CK bundles in a data directory (default
``data/``, git-ignored; pin them by sha256 before comparing runs).

Usage:
    python bench/bench_mitre.py golden OUT_DIR [--data-dir DIR]
    python bench/bench_mitre.py time SCENARIO [--runs N] [--warmup N] [--data-dir DIR]

Scenarios:
    cold_start    parse the enterprise bundle and build its indices and lists
                  (the work the lifespan does before serving)
    tool_sweep    a fresh enterprise context, then every tool across default and
                  non-default arguments (first-call relationship maps included);
                  only the sweep is timed
    lazy_domains  a context with mobile/ICS unloaded, then ensure_domain plus a
                  short sweep on each of them
"""

import argparse
import json
import os
import statistics
import sys
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
os.environ.setdefault("MITRE_LOG_LEVEL", "WARNING")

from unittest.mock import MagicMock  # noqa: E402

from mitreattack.stix20 import MitreAttackData  # noqa: E402

import mitre_mcp  # noqa: E402
from mitre_mcp import mitre_mcp_server as m  # noqa: E402

DOMAINS = ("enterprise-attack", "mobile-attack", "ics-attack")


def _paths(data_dir):
    return {d: os.path.join(data_dir, f"{d}.json") for d in DOMAINS}


def _ctx(context):
    ctx = MagicMock()
    ctx.request_context.lifespan_context = context
    return ctx


def load_enterprise(data_dir):
    path = _paths(data_dir)["enterprise-attack"]
    data = MitreAttackData(path)
    return data, m.build_domain_indices(data), m.build_domain_lists(data)


def make_context(data_dir, enterprise=None):
    paths = _paths(data_dir)
    data, indices, lists = enterprise or load_enterprise(data_dir)
    return m.AttackContext(
        enterprise_attack=data,
        domain_indices={"enterprise-attack": indices},
        domain_lists={"enterprise-attack": lists},
        domain_paths=dict(paths),
    )


def _call(fn, *args, **kwargs):
    try:
        return {"ok": fn(*args, **kwargs)}
    except Exception as e:  # recorded, never raised: errors are outputs too
        return {"error": type(e).__name__, "message": str(e)}


def _all_pages(fn, ctx, **kwargs):
    pages, offset = [], 0
    while True:
        r = _call(fn, ctx, limit=200, offset=offset, **kwargs)
        pages.append(r)
        if "ok" not in r or not r["ok"]["pagination"]["has_more"]:
            return pages
        offset += 200


def sweep(ctx, domain, full=True):
    """Every tool on one domain. full=False keeps the timed sweep short."""
    out = {}
    for rrd in (False, True):
        for name, fn in (
            ("get_tactics", m.get_tactics),
            ("get_groups", m.get_groups),
            ("get_mitigations", m.get_mitigations),
            ("get_software", m.get_software),
        ):
            out[f"{name}/rrd={rrd}"] = _all_pages(fn, ctx, domain=domain, remove_revoked_deprecated=rrd)
        for sub in (True, False):
            for desc in (False, True):
                out[f"get_techniques/rrd={rrd}/sub={sub}/desc={desc}"] = _all_pages(
                    m.get_techniques, ctx, domain=domain, remove_revoked_deprecated=rrd,
                    include_subtechniques=sub, include_descriptions=desc,
                )
    out["get_software/types=malware"] = _all_pages(m.get_software, ctx, domain=domain, software_types=["Malware"])
    out["get_software/types=tool"] = _all_pages(m.get_software, ctx, domain=domain, software_types=["tool"])
    out["defaults/get_techniques"] = _call(m.get_techniques, ctx, domain=domain)
    out["defaults/get_tactics"] = _call(m.get_tactics, ctx, domain=domain)

    tactics = m.get_tactics(ctx, domain=domain, limit=200)["tactics"]
    groups = m.get_groups(ctx, domain=domain, limit=200)
    mitigations = m.get_mitigations(ctx, domain=domain, limit=200)
    techniques = m.get_techniques(ctx, domain=domain, limit=200)
    if full:
        groups_all = [g for p in _all_pages(m.get_groups, ctx, domain=domain) for g in p["ok"]["groups"]]
        mitig_all = [x for p in _all_pages(m.get_mitigations, ctx, domain=domain) for x in p["ok"]["mitigations"]]
        tech_all = [x for p in _all_pages(m.get_techniques, ctx, domain=domain) for x in p["ok"]["techniques"]]
    else:
        groups_all = groups["groups"][:10]
        mitig_all = mitigations["mitigations"][:10]
        tech_all = techniques["techniques"][:20]
    for t in tactics:
        for rrd in (False, True):
            out[f"by_tactic/{t['shortname']}/rrd={rrd}"] = _all_pages(
                m.get_techniques_by_tactic, ctx, tactic_shortname=t["shortname"], domain=domain,
                remove_revoked_deprecated=rrd,
            )
    for g in groups_all:
        out[f"used_by_group/{g['name']}"] = _all_pages(m.get_techniques_used_by_group, ctx, group_name=g["name"], domain=domain)
        for alias in g["aliases"][:2]:
            out[f"used_by_group/alias/{alias}"] = _call(m.get_techniques_used_by_group, ctx, group_name=alias.upper(), domain=domain)
    for x in mitig_all:
        out[f"mitigated_by/{x['name']}"] = _all_pages(m.get_techniques_mitigated_by_mitigation, ctx, mitigation_name=x["name"], domain=domain)
    for x in tech_all:
        if x.get("mitre_id"):
            out[f"by_id/{x['mitre_id']}"] = _call(m.get_technique_by_id, ctx, technique_id=x["mitre_id"].lower(), domain=domain)
    # error paths
    out["err/by_id/unknown"] = _call(m.get_technique_by_id, ctx, technique_id="T9999", domain=domain)
    out["err/by_id/bad"] = _call(m.get_technique_by_id, ctx, technique_id="X1", domain=domain)
    out["err/by_id/bad_and_bad_domain"] = _call(m.get_technique_by_id, ctx, technique_id="X1", domain="nope")
    out["err/group/unknown"] = _call(m.get_techniques_used_by_group, ctx, group_name="No Such Group", domain=domain)
    out["err/group/empty"] = _call(m.get_techniques_used_by_group, ctx, group_name="   ", domain=domain)
    out["err/group/ctrl"] = _call(m.get_techniques_used_by_group, ctx, group_name="a\tb", domain=domain)
    out["err/mitigation/unknown"] = _call(m.get_techniques_mitigated_by_mitigation, ctx, mitigation_name="Nope", domain=domain)
    out["err/tactic/unknown"] = _call(m.get_techniques_by_tactic, ctx, tactic_shortname="no-such-tactic", domain=domain)
    out["err/tactic/long"] = _call(m.get_techniques_by_tactic, ctx, tactic_shortname="x" * 51, domain=domain)
    for name, fn in (("get_techniques", m.get_techniques), ("get_tactics", m.get_tactics), ("get_groups", m.get_groups),
                     ("get_software", m.get_software), ("get_mitigations", m.get_mitigations)):
        out[f"err/{name}/domain"] = _call(fn, ctx, domain="bogus")
        out[f"err/{name}/limit0"] = _call(fn, ctx, domain=domain, limit=0)
        out[f"err/{name}/limit_big"] = _call(fn, ctx, domain=domain, limit=201)
        out[f"err/{name}/offset_neg"] = _call(fn, ctx, domain=domain, offset=-1)
        out[f"page/{name}/offset_past_end"] = _call(fn, ctx, domain=domain, offset=100000)
    return out


def golden(out_dir, data_dir):
    import asyncio

    os.makedirs(out_dir, exist_ok=True)
    tools = asyncio.run(m.mcp.list_tools())
    with open(os.path.join(out_dir, "list_tools.json"), "w") as f:
        json.dump([t.model_dump(mode="json") for t in tools], f, indent=1, sort_keys=True, default=str)
    info = asyncio.run(m.get_server_info())
    with open(os.path.join(out_dir, "server_info.txt"), "w") as f:
        f.write(info)
    context = make_context(data_dir)
    ctx = _ctx(context)
    for domain in DOMAINS:
        with open(os.path.join(out_dir, f"sweep-{domain}.json"), "w") as f:
            json.dump(sweep(ctx, domain), f, indent=1, sort_keys=True, default=str)
    print(f"golden written by {mitre_mcp.__file__}", file=sys.stderr)


def time_scenario(name, data_dir):
    """Return the timed seconds for one run of a scenario."""
    if name == "cold_start":
        t0 = time.perf_counter()
        load_enterprise(data_dir)
        return time.perf_counter() - t0
    if name == "tool_sweep":
        ctx = _ctx(make_context(data_dir))
        t0 = time.perf_counter()
        sweep(ctx, "enterprise-attack", full=False)
        return time.perf_counter() - t0
    if name == "lazy_domains":
        ent = BENCH_CACHE.setdefault("ent", load_enterprise(data_dir))
        ctx = _ctx(make_context(data_dir, ent))
        t0 = time.perf_counter()
        for domain in ("mobile-attack", "ics-attack"):
            sweep(ctx, domain, full=False)
        return time.perf_counter() - t0
    raise SystemExit(f"unknown scenario {name}")


BENCH_CACHE = {}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("mode", choices=["golden", "time"])
    p.add_argument("target")
    p.add_argument("--data-dir", default=os.path.join(REPO, "data"))
    p.add_argument("--runs", type=int, default=10)
    p.add_argument("--warmup", type=int, default=2)
    a = p.parse_args()
    if a.mode == "golden":
        golden(a.target, a.data_dir)
        return
    times = []
    for i in range(a.warmup + a.runs):
        t = time_scenario(a.target, a.data_dir)
        if i >= a.warmup:
            times.append(t)
    print(json.dumps({
        "scenario": a.target, "code": mitre_mcp.__file__, "runs": times,
        "median": statistics.median(times), "min": min(times), "max": max(times),
    }))


if __name__ == "__main__":
    main()
