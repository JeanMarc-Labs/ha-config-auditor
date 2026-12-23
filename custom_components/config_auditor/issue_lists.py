"""The issue lists a scan hands the coordinator, built the same way by every scan.

The full scan and the panel's two partial scans (the *Automations* and
*Entities* buttons, services ``scan_automations`` and ``scan_entities``) each
store issue lists in the coordinator's data. The partial scans used to build
theirs by hand, and three things differed from the full scan:

- their issues had no ``haca_id``, so the panel lost the ID badge and the ID
  it had shown no longer matched in the MCP tools;
- the scene list mixes the automation analyzer's scene issues with the
  entity analyzer's ``scene.*`` ones, and ``scan_entities`` appended its own
  to a list that already held the previous ones (a duplicate per click),
  while ``scan_automations`` dropped them until the next full scan;
- the health score was computed from four categories instead of all ten,
  and the totals from varying subsets, so a click moved the score with
  nothing changed.

Both now end with ``finish_lists``, and so does the panel when the user
ignores an issue: IDs, ignored issues set aside, counts, score, in that order.
Everything here is synchronous.
"""
from __future__ import annotations

import hashlib
from collections.abc import Iterable
from typing import Any

from .health_score import calculate_health_score

# (list key, count key, haca_id category code), in the order the panel and
# the totals have always listed them.
ISSUE_LISTS: tuple[tuple[str, str, str], ...] = (
    ("automation_issue_list", "automation_issues", "AUTO"),
    ("script_issue_list", "script_issues", "SCRIPT"),
    ("scene_issue_list", "scene_issues", "SCENE"),
    ("blueprint_issue_list", "blueprint_issues", "BP"),
    ("entity_issue_list", "entity_issues", "ENT"),
    ("helper_issue_list", "helper_issues", "HELPER"),
    ("performance_issue_list", "performance_issues", "PERF"),
    ("security_issue_list", "security_issues", "SEC"),
    ("dashboard_issue_list", "dashboard_issues", "DASH"),
    ("compliance_issue_list", "compliance_issues", "COMPL"),
)


def tag_haca_ids(issues: list[dict[str, Any]], category_code: str) -> list[dict[str, Any]]:
    """Give each issue its ``haca_id``: HACA-{CATEGORY}-{TYPE}-{HASH8}, in place.

    Built from invariant fields only (entity_id/alias, type, location), so the
    same logical issue keeps the same id across scans and language switches.
    The panel shows it as a click-to-copy badge, and the MCP tools take it to
    name an issue. Tagging twice gives the same id.
    """
    for issue in issues:
        eid = issue.get("entity_id") or issue.get("alias") or "unknown"
        itype = (issue.get("type") or "unknown").upper()
        loc = issue.get("location") or ""
        signature = f"{eid}|{itype}|{loc}"
        h = hashlib.md5(signature.encode("utf-8", "replace")).hexdigest()[:8]
        issue["haca_id"] = f"HACA-{category_code}-{itype}-{h}"
    return issues


def tag_all(data: dict[str, Any]) -> None:
    """Tag every issue list ``data`` holds, each with its category's code."""
    for list_key, _count_key, code in ISSUE_LISTS:
        if data.get(list_key):
            tag_haca_ids(data[list_key], code)


def is_scene_issue(issue: dict[str, Any]) -> bool:
    """An entity-analyzer issue about a scene: it belongs in the Scenes tab."""
    return (issue.get("entity_id") or "").startswith("scene.")


def scene_issues_of(
    automation_scene_issues: list[dict[str, Any]],
    entity_issues: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """The Scenes tab: the automation analyzer's scene issues, then the entity
    analyzer's ``scene.*`` ones (unavailable, stale, zombie). Each analyzer's
    latest run, never a previous list plus a new one."""
    return list(automation_scene_issues) + [i for i in entity_issues if is_scene_issue(i)]


def counts_of(data: dict[str, Any]) -> dict[str, int]:
    """Each category's count and ``total_issues``, the sum of all ten."""
    counts = {count_key: len(data.get(list_key) or ()) for list_key, count_key, _ in ISSUE_LISTS}
    counts["total_issues"] = sum(counts.values())
    return counts


def health_score_of(
    data: dict[str, Any], *, total_entities: int, total_automations: int
) -> int:
    """The health score of the lists in ``data``, every category counted."""
    def _list(key: str) -> list[dict[str, Any]]:
        return data.get(key) or []

    return calculate_health_score(
        _list("automation_issue_list"),
        _list("entity_issue_list"),
        _list("performance_issue_list"),
        _list("security_issue_list"),
        _list("dashboard_issue_list"),
        total_entities=total_entities,
        total_automations=total_automations,
        helper_issues=_list("helper_issue_list"),
        compliance_issues=_list("compliance_issue_list"),
        script_issues=_list("script_issue_list"),
        scene_issues=_list("scene_issue_list"),
        blueprint_issues=_list("blueprint_issue_list"),
    )


def install_size(hass, automation_analyzer) -> dict[str, int]:
    """The two totals the health score weighs the issues against."""
    return {
        "total_entities": len(hass.states.async_all()),
        "total_automations": (
            len(automation_analyzer.automation_configs)
            + len(automation_analyzer.script_configs)
        ),
    }


def finish_lists(
    data: dict[str, Any],
    *,
    ignores,
    total_entities: int,
    total_automations: int,
    rebuilt: Iterable[str] | None = None,
) -> None:
    """Turn the raw lists of ``data`` into results, in place.

    The one way out for every path that changes a list. ``ignores`` is the
    entry's ``IssueIgnores``; ``rebuilt`` names the lists just built, all of
    them by default (see ``IssueIgnores.set_aside``).
    """
    tag_all(data)
    if ignores is not None:
        ignores.set_aside(data, rebuilt)
    data.update(counts_of(data))
    data["health_score"] = health_score_of(
        data, total_entities=total_entities, total_automations=total_automations
    )
