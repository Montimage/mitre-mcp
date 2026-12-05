# Optimization Report — mitre-mcp

**Branch:** `optimize/2026-12-04`, 21 commits on `0f139d5` (17 changes + 2 Step 6 reverts + 2 post-run re-lands, `c3e00d0` and `837e21b`) · **Machine:** macOS 27.2.1, Apple M1 Max, 10 cores
**Test command of record:** `pytest --junitxml=<RUN_DIR>/py.xml` (pyproject addopts: `-v -ra`, coverage gate 90.7%) and `pytest clients/python/ -rA -p no:cacheprovider -o addopts=""` — 273 tests at baseline, 535 at HEAD; all passing after every commit and at HEAD

**Scope:** the gate was answered with "Go", without `npm ci`, so the run covered only the code the Python suites exercise: `mitre_mcp/`, `clients/python/` and `scripts/`. Every line count uses `--exclude 'frontend/**' --exclude 'clients/nodejs/**'` (rule `5e2e4c522ed9`). The whole-repo count went from 8,802 to 8,771. `frontend/` and `clients/nodejs/` were not touched.

## 1. Summary

| Target | Goal | Achieved |
|---|---|---|
| Speedup | 100x | 1.02x at `6a776dd`, within noise (sum of 3 scenario medians, 20 alternating runs each, baseline commit `cd81638` vs `6a776dd`: 7.117 s → 6.958 s). The post-run re-lands measured 1.33x (`c3e00d0`) then 1.54x (`837e21b`) on tool_sweep (2.365 s → 1.780 s → 1.146 s), and 1.29x then 1.06x on lazy_domains (0.891 s → 0.693 s → 0.678 s). The 3-scenario overall was not re-measured at HEAD |
| Line reduction | 50% of non-test lines | -1.1%: lines went up, 2,610 → 2,638 at HEAD `837e21b` (it was 2,579, -1.2%, before the re-lands; rule `5e2e4c522ed9`) |
| Property tests | one per fixed bug (10 confirmed) | 10 written, 1 fails on revert, 9 unverified (revert conflicts) |
| Invariants | every one proved or refuted (14 found) | 2 PROVED / 5 COUNTEREXAMPLE / 7 UNRESOLVED |

## 2. Speed

Scenarios (`bench/bench_mitre.py`; frozen inputs `data/{enterprise,mobile,ics}-attack.json`, pinned by sha256 and unchanged at Step 6):

- `cold_start` is the work the lifespan does before it serves: parse enterprise, build indices and lists.
- `tool_sweep` runs every tool over default and non-default arguments on a fresh enterprise context.
- `lazy_domains` loads mobile and ICS on first use, then runs a short sweep on each.

Profiling used cProfile, which inflates absolute times about 4x, so its shares are relative. Per-change numbers come from 10-run medians taken right before and right after each change.

Two speed changes were committed and later reverted in Step 6. `f8ff8d4` inserted `AttackContext.query_cache` before `domain_loader`, which changed the positional parameter order of a public, re-exported constructor. `ccb7ecc` depended on it. Both were undone with `git revert` (`f80a49d`, `6a776dd`), and `git diff c617d62 HEAD -- mitre_mcp/` is now empty.

| Hotspot | Change | Before | After | Speedup |
|---|---|---|---|---|
| `mitre_mcp/tools.py` `_snapshot_or_query`: non-default list queries re-scan the store on every page (38% of the `tool_sweep` profile) | per-context memo, 256-entry bound (`f8ff8d4`) — **reverted in Step 6 (public API: constructor parameter order)** | tool_sweep 2.450 s · lazy 0.923 s | 1.868 s · 0.801 s | 1.31x · 1.15x (not on HEAD) |
| `mitre_mcp/tools.py` `get_techniques_by_tactic`: a filtered scan of the whole store (30% of the `tool_sweep` profile) | filter the precomputed technique list (`ccb7ecc`) — **reverted in Step 6 (depends on `f8ff8d4`)** | tool_sweep 1.840 s · lazy 0.723 s | 1.163 s · 0.788 s | 1.58x · 0.92x (not on HEAD) |
| `tools.py` `_snapshot_or_query`: answer non-default list queries from the precomputed lists | reverted in the change loop: `tests/test_pagination.py::TestPrecomputedLists::test_non_default_args_fall_back_to_store` requires a store call | 1.163 s | — | — |
| `mitre_mcp/tools.py` `_snapshot_or_query` (post-run, user request) | memo re-landed with `query_cache` declared `field(init=False)`, so `inspect.signature(AttackContext)` matches the original (`c3e00d0`) | tool_sweep 2.365 s · lazy 0.891 s | 1.780 s · 0.693 s | 1.33x · 1.29x |
| `mitre_mcp/tools.py` `get_techniques_by_tactic` (post-run, user request) | precomputed-list filter re-applied on top of the memo (`837e21b`); constructor signature unchanged | tool_sweep 1.763 s · lazy 0.716 s | 1.146 s · 0.678 s | 1.54x · 1.06x |
| `cold_start` (Step 6) | none | 3.717 s | 3.564 s | 1.04x (noise) |
| `tool_sweep` (Step 6) | none on HEAD | 2.457 s | 2.445 s | 1.00x |
| `lazy_domains` (Step 6) | none on HEAD | 0.943 s | 0.950 s | 0.99x |
| **Overall** (sum of 3 scenario medians, 20 alternating runs each; formula: Σ baseline medians / Σ HEAD medians) | — | 7.117 s | 6.958 s | **1.02x** |

Step 6 raw times are in `RUN_DIR/step6-bench.json`. Every scenario's max−min stayed above 10% of the median even after 10 runs were added (for example, `tool_sweep` HEAD ranged 2.233–7.236 s). HEAD's code differs from the baseline only in the two validation consolidations, so a 1.02x result is noise.

## 3. Deletions

| File or module | Lines removed | Justification |
|---|---|---|
| `mitre_mcp/tools.py`: nine copies of try/validate/`except ValidationError → raise ToolError` folded into `_tool_input` | 22 | justification 2: consolidating duplicates. The suite (100% coverage) and the golden error cases run every path, and the messages are identical (`6627875`) |
| `mitre_mcp/tools.py`: five copies of "snapshot or store" folded into `_snapshot_or_query` | 9 | justification 2: both branches are run by the suite and the golden sweeps (`c617d62`) |
| Added by Task 1 (post-run re-land) | -35 | per-context query memo with `init=False` (`c3e00d0`) |
| Added by Task 1 (post-run re-apply) | -24 | precomputed-list filter for `get_techniques_by_tactic` (`837e21b`) |
| **Total** | **-28** | 2,610 → 2,638 at HEAD (+1.1%). The reverted speed commits added 55 lines and their reverts removed them, so the net is 0 |

## 4. Property tests

All tests use seeded generators from Python's `random` module; Hypothesis could not be installed (see Blockers). The worktree check for each test passed on HEAD's own code (`PYTHONPATH` pointed at the worktree) before the revert was tried.

| Bug (commit or issue ID) | Property tested | Test file | Verified fails on revert |
|---|---|---|---|
| `85cf346` (#70, #86) | default data dir is a per-user cache outside the package; a failed download never changes the cache and leaves no `.tmp`; a valid download lands byte for byte | `tests/property/test_bug_85cf346_cache_dir_atomic_download.py` | yes. The revert conflicted only in `README.md` and `tests/test_download.py`; both were restored to HEAD, and every source change reverted cleanly |
| `e459adc` (#69) | every name and alias, in any case, resolves on every domain; names beat aliases; the first alias wins | `tests/property/test_bug_e459adc_alias_lookup_all_domains.py` | no — revert conflicts in `mitre_mcp/data.py`, `server.py`, `tools.py`, `mitre_mcp_server.py` |
| `97e653b` (#71) | a malformed integer or log level exits with one line naming the variable, with no traceback | `tests/property/test_bug_97e653b_env_config_errors.py` | no — revert conflicts in `mitre_mcp/config.py`, `mitre_mcp_server.py` |
| `0167e61` (#47) | every invalid input or unknown entity raises `ToolError` and never returns a payload | `tests/property/test_bug_0167e61_failures_are_tool_errors.py` | no — revert conflicts in `mitre_mcp/mitre_mcp_server.py` |
| `f006f9a` (#34) | a failed refresh serves a complete cache untouched and re-raises when any file is missing | `tests/property/test_bug_f006f9a_stale_cache_on_refresh_failure.py` | no — revert conflicts in `mitre_mcp/mitre_mcp_server.py` |
| `8bd992a` (#33) | every allowed cross-origin response exposes `Mcp-Session-Id` | `tests/property/test_bug_8bd992a_cors_exposes_session_id.py` | no — revert conflicts in `mitre_mcp/mitre_mcp_server.py` |
| `12e4a54` (#32) | the DNS-rebinding allow-lists contain loopback, the non-loopback bind host and each origin's host; `*` disables the protection | `tests/property/test_bug_12e4a54_transport_security_allow_lists.py` | no — revert conflicts in `mitre_mcp/mitre_mcp_server.py` |
| `7a48366` (#26) | no response ever allows credentials; unlisted origins get no ACAO | `tests/property/test_bug_7a48366_cors_never_allows_credentials.py` | no — revert conflicts in `mitre_mcp/mitre_mcp_server.py` |
| `37e4366` | the download client gets `Config.DOWNLOAD_TIMEOUT_SECONDS` | `tests/property/test_bug_37e4366_download_uses_configured_timeout.py` | no — revert conflicts in `mitre_mcp/mitre_mcp_server.py` |
| `e3f7353` | a whitespace-only name raises "cannot be empty"; any other name comes back stripped | `tests/property/test_bug_e3f7353_blank_names_rejected.py` | no — revert conflicts in `mitre_mcp/validators.py`, `config.py`, `mitre_mcp_server.py` and 20+ other files |

## 5. Invariants

The sweep covered all 14 in-scope non-test files: `mitre_mcp/*.py` (11), `clients/python/mini-mcp-client.py` and `scripts/*.py` (2). The counterexample searches live in `RUN_DIR/inv_search.py`. Line numbers are at HEAD `6a776dd`; the `.smt2` header mappings cite the lines at `b6ce61a`, where `_paginate` sat at `tools.py:229-238`. The code is identical; only its position moved.

| Invariant | Location | Status | Proof artifact or counterexample |
|---|---|---|---|
| INV-001 `_paginate` returns at most `limit` items; `has_more` holds iff items remain; every page but the last is full | `mitre_mcp/tools.py:178-187` | PROVED | model: `verification/INV-001.smt2`, `test "$(z3 -T:600 …)" = unsat` exits 0 (z3 5.4.2, unbounded ints). Mutation `limit >= 0` gives sat |
| INV-002 a paged tool called with `limit=None, offset=0` always passes validation (guaranteed by `Config.validate`) | `mitre_mcp/config.py:132`, `tools.py:169-175` | PROVED | model: `verification/INV-002.smt2`, exit 0. Mutation dropping the `DEFAULT > MAX` check gives sat |
| INV-003 `truncate_description` output is at most `MAX_DESCRIPTION_LENGTH` | `mitre_mcp/models.py:166`, `config.py:71` | COUNTEREXAMPLE | `MITRE_MAX_DESC_LENGTH` 0, 1 and 2 all pass `Config.validate`. Cap 0: `"a"` → `"..."` (3 > 0). Cap 2: `"aaaaa"` → length 7 |
| INV-004 `validate_technique_id` returns only ASCII `T####` or `T####.###` | `mitre_mcp/validators.py:34-40` | COUNTEREXAMPLE | `validate_technique_id("T1055\n")` returns `"T1055\n"` (`$` matches before a trailing newline); `"T" + chr(0x661) * 4` (Arabic-Indic digits) is accepted too |
| INV-005 MITRE technique IDs are unique per domain | `mitre_mcp/data.py:625` | UNRESOLVED | data-dependent, no verifier; 1,106 techniques in 3 bundles, no duplicate |
| INV-006 a technique has at most one `mitre-attack` external reference | `mitre_mcp/models.py:189`, `data.py:621` | UNRESOLVED | data-dependent; 1,106 techniques, no counterexample |
| INV-007 a group name or alias identifies exactly one group | `mitre_mcp/data.py:598`, `tools.py:472` | COUNTEREXAMPLE | enterprise bundle: more than one group lists the alias "Dark Halo" (also "NOBELIUM"), but the lookup returns only the first in store order. The tie-break is documented, but the ambiguity is silent |
| INV-008 mitigation names are unique per domain (case-insensitive) | `mitre_mcp/data.py:611` | UNRESOLVED | data-dependent; 3 bundles, no duplicate |
| INV-009 `ensure_domain` loads each lazy domain exactly once and publishes indices and lists before the store | `mitre_mcp/data.py:138-150` | UNRESOLVED | no TLC/Dafny installed; 200 rounds × 16 racing threads, no counterexample |
| INV-010 `DomainLists` equal the store's default-argument queries | `mitre_mcp/tools.py:136` | UNRESOLVED | depends on third-party store behavior; 3 domains × 5 lists equal |
| INV-011 cache freshness assumes `last_update <= now` | `mitre_mcp/data.py:472, 504` (`age_days >= CACHE_EXPIRY_DAYS`) | COUNTEREXAMPLE | metadata `last_update: 2999-01-01T00:00:00+00:00` makes `stale_cache_servable(...)` return `False`, so the cache is never refreshed |
| INV-013 memoised query results are never mutated by callers (post-run re-land) | `mitre_mcp/tools.py` `_memo_query` | UNRESOLVED | no Python verifier; callers only slice or copy-filter (reasoned); the golden sweeps re-read every memoised entry and the outputs are identical |
| INV-014 the `_in_tactic` filter matches the store's `get_techniques_by_tactic` (post-run re-apply) | `mitre_mcp/tools.py` `_in_tactic` | UNRESOLVED | depends on the stix2 filter semantics; 110 cases (all tactics, mis-cased and unknown names, both rrd values, 3 domains), no mismatch |
| INV-012 the HTTP port is in 0..65535 when it reaches uvicorn | `mitre_mcp/cli.py:57, 77` | COUNTEREXAMPLE | `parse_cli_args(["--http","--port","70000"]).port == 70000`; `FASTMCP_SERVER_PORT=-1` gives `-1` |

## 6. Blockers

- **Speed 1.02x of 100x (noise).**
  - The two measured wins (`tool_sweep` 2.21x at the first Step 6 run) were reverted because `f8ff8d4` changed the public `AttackContext` constructor's positional order.
  - The memo was re-landed after the run with `init=False` (`c3e00d0`). The by-tactic change was re-applied as `837e21b`.
  - `cold_start` (51% of the HEAD total): about 90% of its time is stix2 object construction in `MitreAttackData.__init__` (third-party `stix2/datastore/memory.py` `load_from_file`). A persisted pre-parsed store was rejected: it would add a new cache file and unpickle it inside a security tool. `build_domain_lists` (6%) could only be sped up by re-implementing store queries over private `MemoryStore` internals, so it was not attempted. `build_domain_indices` (3%) is below the 5% threshold.
  - `tool_sweep`: after the by-tactic fix, 72% of what remained was mitreattack's first-call relationship-map build (`get_related`), which is third-party code. Non-default list queries are required to hit the store by `test_non_default_args_fall_back_to_store`.
- **Line reduction 1.2% of 50%.**
  - No dead code exists: every function has at least one reference outside its definition, and `ruff` F401/F811/F841 is clean. The one ERA001 hit is a documentation example.
  - What remains is public surface (`__all__` re-exports, tool docstrings and signatures that become MCP descriptions and schemas, CLI flags), test-referenced fallbacks (`get_attack_data` duck-typing, `_domain_indices`), or consolidations that don't shrink (merging `_domain_lists`/`_domain_indices` nets +1 line). vulture and deptry are not installed.
- **9 property tests unverified.** The reverts of `e459adc`, `97e653b`, `0167e61`, `f006f9a`, `8bd992a`, `12e4a54`, `7a48366`, `37e4366` and `e3f7353` conflict with the later module split (`7873507`) and refactors.
- **Hypothesis not added.** Approved at the gate, but `uv add --optional dev hypothesis` was denied twice by the Claude Code permission classifier. Tests use seeded stdlib generators instead (deterministic, 262 cases).
- **6 untestable bug fixes.** The fixed code no longer exists: `3f44b2d`, `07f4ba0`, `90e9f87`, `bef3665`, `676b0b0`, `af8cc2f` (the last was deliberately reversed by `7a48366`).
- **7 invariants UNRESOLVED** (INV-005, 006, 008, 009, 010, 013, 014). No verifier checks Python code, no TLC or Dafny is installed, and several depend on third-party data or stores. Only the z3 CLI was available.
- **5 counterexamples are latent bugs** (INV-003, 004, 007, 011, 012). By rule they were not fixed in this run.
- **Out of scope, not processed:** `frontend/` (~5,900 lines) and `clients/nodejs/` (345 lines), because `npm ci` was not approved. 28 likely-bug rows touch no in-scope Python source (27 touch `frontend/`, 1 elsewhere); none were triaged.
- **Triage coverage.** 65 rows were excluded by hint. Five were spot-checked by diffstat (`7873507`, `98d983a`, `59f3446`, `c277682`, `675faa9`) and all were refactors or features. The 4 merge commits flagged check-issue were not read individually.
- **Guard lists 9 removed `raise ToolError(str(e)) from e` lines** in `mitre_mcp/tools.py`. They are not dead-code removals: they were folded into `_tool_input` (`6627875`), which raises the same error with the same message, and the golden error outputs are identical.
- **Commit message inaccuracy.** The body of `b6ce61a` says "z3 4.x"; the installed z3 is 5.4.2. It was not amended, because history is never rewritten.
- **Property-test commit checks.** All 10 property test files existed (untracked) during each other's change-loop runs, so each commit's suite run already included the later files. The full suite at HEAD (535/535) confirms the end state.
