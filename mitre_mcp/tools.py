"""The nine MCP tools plus the shared domain-lookup helper.

Handlers are plain functions decorated onto ``server.mcp``. Two kinds of
names are deliberately resolved differently:

- ``mcp`` comes from ``server`` at module level — the decorators must bind
  the real server object at import time, and ``server`` is a leaf that
  never imports this module.
- ``get_attack_data`` is resolved through ``_entry()`` at call time —
  tests patch ``mitre_mcp.mitre_mcp_server.get_attack_data`` and the spy
  must see tool invocations, so the lookup goes through the entry module's
  namespace rather than this module's own binding.
"""

# Standard library imports
import logging
from collections.abc import Callable
from typing import Any, Literal, TypeVar, cast

# MCP SDK imports
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from mitreattack.stix20 import MitreAttackData

# Local imports
from ._entry import load as _entry
from .config import Config
from .data import AttackContext, DomainIndices, DomainLists
from .models import (
    EntityRef,
    GetTechniquesOptions,
    GroupResult,
    GroupsResult,
    GroupTechniquesResult,
    MitigationResult,
    MitigationsResult,
    MitigationTechniquesResult,
    Pagination,
    SoftwareListResult,
    SoftwareResult,
    TacticResult,
    TacticsResult,
    TechniqueResult,
    TechniquesListResult,
    TechniquesPageResult,
    format_relationship_map,
    format_technique,
    truncate_description,
)
from .server import mcp
from .validators import (
    ValidationError,
    validate_domain,
    validate_limit,
    validate_name,
    validate_offset,
    validate_technique_id,
)

logger = logging.getLogger(__name__)

_T = TypeVar("_T")

# ATT&CK domain selector shared by every tool's input schema — a
# Literal so the generated inputSchema carries an enum (MCP
# 2026-07-28 conformance), while validate_domain() keeps the same
# runtime rejection for direct calls.
AttackDomain = Literal["enterprise-attack", "mobile-attack", "ics-attack"]

# All tools are pure reads over a static dataset.
READ_ONLY_TOOL = ToolAnnotations(
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=False,
)


# Helper functions
def _ensure_domain_loaded(lifespan_context: AttackContext, domain: str) -> None:
    """Trigger the lazy mobile/ICS load when the context supports it (F-PERF-010).

    Duck-typed test contexts carry no ``ensure_domain`` — their stores are
    already set eagerly, so there is nothing to trigger.
    """
    ensure = getattr(lifespan_context, "ensure_domain", None)
    if callable(ensure):
        ensure(domain)


def get_attack_data(domain: str, ctx: Context) -> MitreAttackData:
    """Get the appropriate MITRE ATT&CK data based on the domain."""
    lifespan_context = cast(AttackContext, ctx.request_context.lifespan_context)
    ensure = getattr(lifespan_context, "ensure_domain", None)
    if callable(ensure):
        # F-PERF-010: enterprise returns at once; mobile/ICS parse on
        # their first call, thread-safe under the worker-thread handlers.
        return ensure(domain)
    if domain == "enterprise-attack":
        return lifespan_context.enterprise_attack
    elif domain == "mobile-attack":
        return lifespan_context.mobile_attack
    elif domain == "ics-attack":
        return lifespan_context.ics_attack
    else:
        raise ValueError(f"Invalid domain: {domain}")


def _domain_lists(ctx: Context, domain: str) -> DomainLists | None:
    """Return the precomputed lists for a domain, or None when absent.

    Duck-typed test contexts may not carry ``domain_lists``; those calls
    fall back to the store exactly as before (F-PERF-005).
    """
    lifespan_context = cast(AttackContext, ctx.request_context.lifespan_context)
    _ensure_domain_loaded(lifespan_context, domain)
    lists_by_domain = getattr(lifespan_context, "domain_lists", None)
    if not isinstance(lists_by_domain, dict):
        return None
    return lists_by_domain.get(domain)


# Kill chain each domain's tactics belong to — the mapping
# MitreAttackData.get_techniques_by_tactic filters on.
_KILL_CHAINS = {
    "enterprise-attack": "mitre-attack",
    "mobile-attack": "mitre-mobile-attack",
    "ics-attack": "mitre-ics-attack",
}


def _in_tactic(technique: dict, tactic_shortname: str, kill_chain: str) -> bool:
    """The store's kill_chain_phases match, evaluated in Python.

    Like the two stix2 filters MitreAttackData applies, the phase-name and
    kill-chain-name conditions are each satisfied by any phase, independently.
    """
    phases = technique.get("kill_chain_phases")
    if not isinstance(phases, list):
        return False
    return any(p.get("phase_name") == tactic_shortname for p in phases) and any(
        p.get("kill_chain_name") == kill_chain for p in phases
    )


# Upper bound on memoised store queries per context. List queries have a
# handful of argument combinations; tactic lookups are keyed by caller text.
_QUERY_CACHE_LIMIT = 256


def _memo_query(ctx: Context, key: tuple, run: Callable[[], _T]) -> _T:
    """Return ``run()``, memoised per context under ``key`` while there is room.

    A loaded ATT&CK store never changes, so a query's result depends only on
    its domain and arguments, all of which ``key`` carries. Contexts without
    a ``query_cache`` dict (duck-typed test contexts) are never memoised.
    """
    cache = getattr(ctx.request_context.lifespan_context, "query_cache", None)
    if not isinstance(cache, dict):
        return run()
    if key in cache:
        return cast(_T, cache[key])
    result = run()
    if len(cache) < _QUERY_CACHE_LIMIT:
        cache[key] = result
    return result


def _snapshot_or_query(
    ctx: Context, domain: str, name: str, remove_revoked_deprecated: bool, **extra: bool
) -> list | tuple:
    """Return one domain's object list, sliced from the snapshot when possible.

    Default-argument calls — revoked/deprecated objects kept and every
    ``extra`` filter (``include_subtechniques``) true — read the list
    precomputed at load (F-PERF-005); any other call queries the store's
    ``get_<name>`` with the same arguments.
    """
    lists = _domain_lists(ctx, domain)
    if lists is not None and not remove_revoked_deprecated and all(extra.values()):
        return cast(tuple, getattr(lists, name))
    return cast(
        list,
        _memo_query(
            ctx,
            (domain, name, remove_revoked_deprecated, *sorted(extra.items())),
            lambda: getattr(_entry().get_attack_data(domain, ctx), f"get_{name}")(
                remove_revoked_deprecated=remove_revoked_deprecated, **extra
            ),
        ),
    )


def _domain_indices(ctx: Context, domain: str) -> DomainIndices | None:
    """Return the precomputed lookup indices for a domain, or None when absent.

    Enterprise indices are built at start-up; mobile/ICS indices land here
    when ``_ensure_domain_loaded`` parses the domain on first use
    (F-PERF-010), so name, alias and ID lookups still never scan query
    results (F-BUG-015, F-PERF-011). Duck-typed test contexts may not
    carry ``domain_indices``; lookups on those contexts simply miss.
    """
    lifespan_context = cast(AttackContext, ctx.request_context.lifespan_context)
    _ensure_domain_loaded(lifespan_context, domain)
    indices_by_domain = getattr(lifespan_context, "domain_indices", None)
    if not isinstance(indices_by_domain, dict):
        return None
    return indices_by_domain.get(domain)


def _tool_input(validate: Callable[..., _T], *args: Any) -> _T:
    """Run one input validator, reporting a failure as an MCP tool error."""
    try:
        return validate(*args)
    except ValidationError as e:
        raise ToolError(str(e)) from e


def _resolve_paging(limit: int | None, offset: int) -> tuple[int, int]:
    """Apply the get_techniques paging contract shared by every paged tool."""
    if limit is None:
        limit = Config.DEFAULT_PAGE_SIZE
    return _tool_input(validate_limit, limit, Config.MAX_PAGE_SIZE), _tool_input(
        validate_offset, offset
    )


def _paginate(items: list | tuple, limit: int, offset: int) -> tuple[list, Pagination]:
    """Slice one page out of a list and build its pagination metadata."""
    total_count = len(items)
    end_idx = min(offset + limit, total_count) if limit else total_count
    page = list(items[offset:end_idx]) if offset < total_count else []
    return page, {
        "total": total_count,
        "offset": offset,
        "limit": limit,
        "has_more": end_idx < total_count,
    }


# MCP Tools
@mcp.tool(title="Get Techniques", annotations=READ_ONLY_TOOL)
def get_techniques(
    ctx: Context,
    domain: AttackDomain = "enterprise-attack",
    include_subtechniques: bool = True,
    remove_revoked_deprecated: bool = False,
    include_descriptions: bool = False,
    limit: int | None = None,
    offset: int = 0,
) -> TechniquesPageResult:
    """Get techniques from the MITRE ATT&CK framework with token-optimized responses.

    Args:
        ctx: FastMCP request context (injected by the server)
        domain: Domain to query (enterprise-attack, mobile-attack, or ics-attack)
        include_subtechniques: Include subtechniques in the result
        remove_revoked_deprecated: Remove revoked or deprecated objects
        include_descriptions: Whether to include technique descriptions (uses more tokens)
        limit: Maximum number of techniques to return (default: 20)
        offset: Index to start from when returning techniques (for pagination)

    Returns:
        Dictionary containing a list of techniques and pagination metadata
    """
    # F-CLEAN-007: the published inputSchema is generated from this
    # signature, so it keeps its per-parameter shape; the implementation
    # takes a single options object.
    return _get_techniques(
        ctx,
        GetTechniquesOptions(
            domain=domain,
            include_subtechniques=include_subtechniques,
            remove_revoked_deprecated=remove_revoked_deprecated,
            include_descriptions=include_descriptions,
            limit=limit,
            offset=offset,
        ),
    )


def _get_techniques(ctx: Context, options: GetTechniquesOptions) -> TechniquesPageResult:
    """get_techniques implementation over a packed options object."""
    # Validate inputs
    domain = _tool_input(validate_domain, options["domain"])
    limit, offset = _resolve_paging(options["limit"], options["offset"])

    # F-PERF-005: default-argument calls slice the list precomputed at load
    # instead of re-querying the store.
    techniques = _snapshot_or_query(
        ctx,
        domain,
        "techniques",
        options["remove_revoked_deprecated"],
        include_subtechniques=options["include_subtechniques"],
    )

    # Apply pagination
    paginated_techniques, pagination = _paginate(techniques, limit, offset)

    # Format with consideration for token usage
    formatted_techniques = [
        format_technique(technique, include_description=options["include_descriptions"])
        for technique in paginated_techniques
    ]

    # Return with pagination metadata
    return {
        "techniques": formatted_techniques,
        "pagination": pagination,
    }


@mcp.tool(title="Get Tactics", annotations=READ_ONLY_TOOL)
def get_tactics(
    ctx: Context,
    domain: AttackDomain = "enterprise-attack",
    remove_revoked_deprecated: bool = False,
    limit: int | None = None,
    offset: int = 0,
) -> TacticsResult:
    """Get tactics from the MITRE ATT&CK framework with token-optimized responses.

    Args:
        ctx: FastMCP request context (injected by the server)
        domain: Domain to query (enterprise-attack, mobile-attack, or ics-attack)
        remove_revoked_deprecated: Remove revoked or deprecated objects
        limit: Maximum number of tactics to return (default: 20)
        offset: Index to start from when returning tactics (for pagination)

    Returns:
        Dictionary containing a list of tactics and pagination metadata
    """
    # Validate inputs
    domain = _tool_input(validate_domain, domain)
    limit, offset = _resolve_paging(limit, offset)

    # F-PERF-005: default-argument calls slice the precomputed list.
    tactics = _snapshot_or_query(ctx, domain, "tactics", remove_revoked_deprecated)

    page, pagination = _paginate(tactics, limit, offset)

    return {
        "tactics": [
            TacticResult(
                id=tactic.get("id", ""),
                name=tactic.get("name", ""),
                shortname=tactic.get("x_mitre_shortname", ""),
                description=truncate_description(tactic.get("description", "")),
            )
            for tactic in page
        ],
        "pagination": pagination,
    }


@mcp.tool(title="Get Groups", annotations=READ_ONLY_TOOL)
def get_groups(
    ctx: Context,
    domain: AttackDomain = "enterprise-attack",
    remove_revoked_deprecated: bool = False,
    limit: int | None = None,
    offset: int = 0,
) -> GroupsResult:
    """Get groups from the MITRE ATT&CK framework with token-optimized responses.

    Args:
        ctx: FastMCP request context (injected by the server)
        domain: Domain to query (enterprise-attack, mobile-attack, or ics-attack)
        remove_revoked_deprecated: Remove revoked or deprecated objects
        limit: Maximum number of groups to return (default: 20)
        offset: Index to start from when returning groups (for pagination)

    Returns:
        Dictionary containing a list of groups and pagination metadata
    """
    # Validate inputs
    domain = _tool_input(validate_domain, domain)
    limit, offset = _resolve_paging(limit, offset)

    # F-PERF-005: default-argument calls slice the precomputed list.
    groups = _snapshot_or_query(ctx, domain, "groups", remove_revoked_deprecated)

    page, pagination = _paginate(groups, limit, offset)

    return {
        "groups": [
            GroupResult(
                id=group.get("id", ""),
                name=group.get("name", ""),
                description=truncate_description(group.get("description", "")),
                aliases=group.get("aliases", []),
            )
            for group in page
        ],
        "pagination": pagination,
    }


@mcp.tool(title="Get Software", annotations=READ_ONLY_TOOL)
def get_software(
    ctx: Context,
    domain: AttackDomain = "enterprise-attack",
    remove_revoked_deprecated: bool = False,
    software_types: list[str] | None = None,
    limit: int | None = None,
    offset: int = 0,
) -> SoftwareListResult:
    """Get software from the MITRE ATT&CK framework with token-optimized responses.

    Args:
        ctx: FastMCP request context (injected by the server)
        domain: Domain to query (enterprise-attack, mobile-attack, or ics-attack)
        remove_revoked_deprecated: Remove revoked or deprecated objects
        software_types: Optional list of ATT&CK object types to include (e.g., ["malware"])
        limit: Maximum number of software to return (default: 20)
        offset: Index to start from when returning software (for pagination)

    Returns:
        Dictionary containing a list of software and pagination metadata
    """
    # Validate inputs
    domain = _tool_input(validate_domain, domain)
    limit, offset = _resolve_paging(limit, offset)

    # F-PERF-005: default-argument calls slice the precomputed list.
    software = _snapshot_or_query(ctx, domain, "software", remove_revoked_deprecated)

    if software_types:
        allowed = {stype.lower() for stype in software_types}
        software = [s for s in software if s.get("type", "").lower() in allowed]

    page, pagination = _paginate(software, limit, offset)

    return {
        "software": [
            SoftwareResult(
                id=s.get("id", ""),
                name=s.get("name", ""),
                type=s.get("type", ""),
                description=truncate_description(s.get("description", "")),
            )
            for s in page
        ],
        "pagination": pagination,
    }


@mcp.tool(title="Get Techniques by Tactic", annotations=READ_ONLY_TOOL)
def get_techniques_by_tactic(
    ctx: Context,
    tactic_shortname: str,
    domain: AttackDomain = "enterprise-attack",
    remove_revoked_deprecated: bool = False,
    limit: int | None = None,
    offset: int = 0,
) -> TechniquesListResult:
    """Get techniques by tactic.

    Args:
        ctx: FastMCP request context (injected by the server)
        tactic_shortname: The shortname of the tactic (e.g., 'defense-evasion')
        domain: Domain to query (enterprise-attack, mobile-attack, or ics-attack)
        remove_revoked_deprecated: Remove revoked or deprecated objects
        limit: Maximum number of techniques to return (default: 20)
        offset: Index to start from when returning techniques (for pagination)

    Returns:
        Dictionary containing a list of techniques and pagination metadata
    """
    # Validate inputs
    domain = _tool_input(validate_domain, domain)
    tactic_shortname = _tool_input(validate_name, tactic_shortname, "tactic_shortname", 50)
    limit, offset = _resolve_paging(limit, offset)

    def run() -> list:
        data = _entry().get_attack_data(domain, ctx)
        lists = _domain_lists(ctx, domain)
        if lists is None:
            return list(
                data.get_techniques_by_tactic(
                    tactic_shortname=tactic_shortname,
                    domain=domain,
                    remove_revoked_deprecated=remove_revoked_deprecated,
                )
            )
        # Filter the precomputed technique list (store order) instead of
        # re-scanning the store.
        kill_chain = _KILL_CHAINS[domain]
        matched = [t for t in lists.techniques if _in_tactic(t, tactic_shortname, kill_chain)]
        return data.remove_revoked_deprecated(matched) if remove_revoked_deprecated else matched

    techniques = _memo_query(
        ctx, (domain, "techniques_by_tactic", tactic_shortname, remove_revoked_deprecated), run
    )

    page, pagination = _paginate(techniques, limit, offset)

    return {
        "techniques": [format_technique(technique) for technique in page],
        "pagination": pagination,
    }


@mcp.tool(title="Get Techniques Used by Group", annotations=READ_ONLY_TOOL)
def get_techniques_used_by_group(
    ctx: Context,
    group_name: str,
    domain: AttackDomain = "enterprise-attack",
    limit: int | None = None,
    offset: int = 0,
) -> GroupTechniquesResult:
    """Get techniques used by a group.

    Args:
        ctx: FastMCP request context (injected by the server)
        group_name: The name of the group
        domain: Domain to query (enterprise-attack, mobile-attack, or ics-attack)
        limit: Maximum number of techniques to return (default: 20)
        offset: Index to start from when returning techniques (for pagination)

    Returns:
        Dictionary containing the group, a list of techniques and pagination metadata
    """
    # Validate inputs
    domain = _tool_input(validate_domain, domain)
    group_name = _tool_input(validate_name, group_name, "group_name")
    limit, offset = _resolve_paging(limit, offset)

    data = _entry().get_attack_data(domain, ctx)

    # O(1) index lookup on every domain — names and aliases (F-BUG-015).
    indices = _domain_indices(ctx, domain)
    group = indices.groups.get(group_name.lower()) if indices is not None else None

    if not group:
        raise ToolError(f"Group '{group_name}' not found")

    techniques = list(data.get_techniques_used_by_group(group["id"]))
    page, pagination = _paginate(techniques, limit, offset)

    return {
        "group": EntityRef(id=group.get("id", ""), name=group.get("name", "")),
        "techniques": format_relationship_map(page),
        "pagination": pagination,
    }


@mcp.tool(title="Get Mitigations", annotations=READ_ONLY_TOOL)
def get_mitigations(
    ctx: Context,
    domain: AttackDomain = "enterprise-attack",
    remove_revoked_deprecated: bool = False,
    limit: int | None = None,
    offset: int = 0,
) -> MitigationsResult:
    """Get mitigations from the MITRE ATT&CK framework with token-optimized responses.

    Args:
        ctx: FastMCP request context (injected by the server)
        domain: Domain to query (enterprise-attack, mobile-attack, or ics-attack)
        remove_revoked_deprecated: Remove revoked or deprecated objects
        limit: Maximum number of mitigations to return (default: 20)
        offset: Index to start from when returning mitigations (for pagination)

    Returns:
        Dictionary containing a list of mitigations and pagination metadata
    """
    # Validate inputs
    domain = _tool_input(validate_domain, domain)
    limit, offset = _resolve_paging(limit, offset)

    # F-PERF-005: default-argument calls slice the precomputed list.
    mitigations = _snapshot_or_query(ctx, domain, "mitigations", remove_revoked_deprecated)

    page, pagination = _paginate(mitigations, limit, offset)

    return {
        "mitigations": [
            MitigationResult(
                id=mitigation.get("id", ""),
                name=mitigation.get("name", ""),
                description=truncate_description(mitigation.get("description", "")),
            )
            for mitigation in page
        ],
        "pagination": pagination,
    }


@mcp.tool(title="Get Techniques Mitigated by Mitigation", annotations=READ_ONLY_TOOL)
def get_techniques_mitigated_by_mitigation(
    ctx: Context,
    mitigation_name: str,
    domain: AttackDomain = "enterprise-attack",
    limit: int | None = None,
    offset: int = 0,
) -> MitigationTechniquesResult:
    """Get techniques mitigated by a mitigation.

    Args:
        ctx: FastMCP request context (injected by the server)
        mitigation_name: The name of the mitigation
        domain: Domain to query (enterprise-attack, mobile-attack, or ics-attack)
        limit: Maximum number of techniques to return (default: 20)
        offset: Index to start from when returning techniques (for pagination)

    Returns:
        Dictionary containing the mitigation, a list of techniques and pagination metadata
    """
    # Validate inputs
    domain = _tool_input(validate_domain, domain)
    mitigation_name = _tool_input(validate_name, mitigation_name, "mitigation_name")
    limit, offset = _resolve_paging(limit, offset)

    data = _entry().get_attack_data(domain, ctx)

    # O(1) index lookup on every domain (F-PERF-011).
    indices = _domain_indices(ctx, domain)
    mitigation = indices.mitigations.get(mitigation_name.lower()) if indices is not None else None

    if not mitigation:
        raise ToolError(f"Mitigation '{mitigation_name}' not found")

    techniques = list(data.get_techniques_mitigated_by_mitigation(mitigation["id"]))
    page, pagination = _paginate(techniques, limit, offset)

    return {
        "mitigation": EntityRef(id=mitigation.get("id", ""), name=mitigation.get("name", "")),
        "techniques": format_relationship_map(page),
        "pagination": pagination,
    }


@mcp.tool(title="Get Technique by ID", annotations=READ_ONLY_TOOL)
def get_technique_by_id(
    ctx: Context, technique_id: str, domain: AttackDomain = "enterprise-attack"
) -> TechniqueResult:
    """Get a technique by its MITRE ATT&CK ID.

    Args:
        ctx: FastMCP request context (injected by the server)
        technique_id: The MITRE ATT&CK ID of the technique (e.g., 'T1055')
        domain: Domain to query (enterprise-attack, mobile-attack, or ics-attack)

    Returns:
        Dictionary containing the technique
    """
    # Validate inputs
    technique_id = _tool_input(validate_technique_id, technique_id)
    domain = _tool_input(validate_domain, domain)

    # O(1) index lookup on every domain (F-PERF-011).
    indices = _domain_indices(ctx, domain)
    technique = indices.techniques_by_mitre_id.get(technique_id) if indices is not None else None

    if not technique:
        raise ToolError(f"Technique '{technique_id}' not found")

    return {"technique": format_technique(technique, include_description=True)}
