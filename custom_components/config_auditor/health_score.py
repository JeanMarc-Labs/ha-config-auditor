"""The health score, model 4: how much of the configuration works.

Each issue has a weight, from its severity and its category. The weights of a
category, divided by the size of the installation, make its *load*, and the
load costs points::

    penalty = cap × load / (load + cap)

The first issues cost what they weigh. The next ones cost less and less, and
the category never costs more than its cap. Model 3 cut the penalty off at the
cap instead: in a category already past it, solving an issue was worth nothing,
which is exactly where there was the most to solve.

    score = (100 − penalties) × ceiling

The ceiling is 1, unless something critical is present: the score is then out
of 84 (a missing entity still in use) or out of 74 (a secret in plain text).
It scales the score rather than cutting it off, so solving any other issue
still moves it. Both sit just below a status of the score sensor: no
"excellent" with a missing entity in use, no "good" with a secret in the open.

What only tidies up (names, descriptions, the whole Compliance tab) weighs
nothing: those issues are listed, and cost no points.

Scores of two models do not compare. ``SCORE_MODEL`` goes with each score that
is stored, and must move with any change to what follows.
"""
from __future__ import annotations

from collections.abc import Iterator, Mapping
from typing import Any

SCORE_MODEL = 4

# Issue list → (divisor of the weights, cap in points).
_CATEGORIES: dict[str, tuple[float, float]] = {
    "automation_issue_list": (1.0, 25.0),
    "entity_issue_list": (1.0, 20.0),
    "script_issue_list": (1.0, 10.0),
    "performance_issue_list": (2.0, 12.0),
    "security_issue_list": (2.0, 15.0),
    "helper_issue_list": (4.0, 5.0),
    "scene_issue_list": (4.0, 3.0),
    "blueprint_issue_list": (4.0, 3.0),
    "dashboard_issue_list": (4.0, 3.0),
}

_SEVERITY_WEIGHTS = {"high": 5, "medium": 3, "low": 1}

# With every compliance_* type.
COSMETIC_TYPES = frozenset({"no_description", "no_alias", "helper_no_friendly_name"})

SECRET_CEILING = 0.74
MISSING_ENTITY_CEILING = 0.84

# Below this, one issue in a very small installation would cost everything.
_MIN_SIZE = 10

TOP_GAINS = 5


def is_cosmetic(issue: Mapping[str, Any]) -> bool:
    """True for an issue that only tidies up: listed, never scored."""
    issue_type = issue.get("type") or ""
    return issue_type in COSMETIC_TYPES or issue_type.startswith("compliance_")


def _ceiling_of(list_key: str, issue: Mapping[str, Any]) -> float:
    """What the score is out of while this issue is there; 1 for most."""
    if list_key == "security_issue_list" and issue.get("severity") == "high":
        return SECRET_CEILING
    if issue.get("type") == "zombie_entity":
        return MISSING_ENTITY_CEILING
    return 1.0


class _Rating:
    """The score of a set of issue lists, and what solving each issue is worth."""

    def __init__(self, data: Mapping[str, Any], size: int) -> None:
        self._data = data
        self._size = max(size, _MIN_SIZE)
        self._loads = dict.fromkeys(_CATEGORIES, 0.0)
        ceilings: list[float] = []
        for list_key, issue in self._scored():
            self._loads[list_key] += self._load(list_key, issue)
            ceilings.append(_ceiling_of(list_key, issue))

        self._base = 100 - sum(
            cap * self._loads[key] / (self._loads[key] + cap)
            for key, (_divisor, cap) in _CATEGORIES.items()
        )
        self._ceiling = min(ceilings, default=1.0)
        self._at_ceiling = ceilings.count(self._ceiling)
        # Once everything that sets this ceiling is solved.
        self._next_ceiling = min((c for c in ceilings if c > self._ceiling), default=1.0)

    @property
    def score(self) -> float:
        return self._base * self._ceiling

    def gains(self) -> Iterator[tuple[str, dict[str, Any], float]]:
        """Each scored issue with the points that solving it brings.

        Exact for one issue solved alone, except when several of them set the
        ceiling: it only lifts with the last one, so what it brings is shared
        between them. Counted for the last one alone, two secrets would each
        look like a detail, when solving both is what matters most.
        """
        for list_key, issue in self._scored():
            cap = _CATEGORIES[list_key][1]
            load, own = self._loads[list_key], self._load(list_key, issue)
            # penalty(load) − penalty(load − own), written so that it cannot
            # round down to zero in a category that is far past its cap.
            points = cap * cap * own / ((load + cap) * (load - own + cap))
            gain = points * self._ceiling
            if self._ceiling < 1 and _ceiling_of(list_key, issue) == self._ceiling:
                lift = self._next_ceiling - self._ceiling
                gain += (self._base + points) * lift / self._at_ceiling
            yield list_key, issue, gain

    def _scored(self) -> Iterator[tuple[str, dict[str, Any]]]:
        for list_key in _CATEGORIES:
            for issue in self._data.get(list_key) or ():
                if not is_cosmetic(issue):
                    yield list_key, issue

    def _load(self, list_key: str, issue: Mapping[str, Any]) -> float:
        weight = _SEVERITY_WEIGHTS.get(issue.get("severity") or "low", 1)
        return weight / _CATEGORIES[list_key][0] / self._size * 100


def calculate_health_score(
    data: Mapping[str, Any], *, total_entities: int = 0, total_automations: int = 0
) -> int:
    """The score, 0 to 100, of the issue lists in ``data``.

    ``data`` maps the keys of ``issue_lists.ISSUE_LISTS`` to their issues; a
    missing list is an empty one. The two totals are the size of the
    installation: 20 issues weigh less among 2000 entities than among 20.
    """
    return round(_Rating(data, total_entities + total_automations).score)


def apply_score(
    data: dict[str, Any], *, total_entities: int = 0, total_automations: int = 0
) -> None:
    """Score ``data`` in place: ``health_score``, ``top_gains``, and
    ``score_gain`` on every issue, ignored ones included.

    A gain keeps three significant digits: one low issue in a large house is
    worth a few hundredths of a point, and must not read as nothing. It is 0
    for what costs nothing: a cosmetic issue, or one the user ignores.
    """
    rating = _Rating(data, total_entities + total_automations)
    for list_key in (*_CATEGORIES, "compliance_issue_list", "ignored_issues"):
        for issue in data.get(list_key) or ():
            issue["score_gain"] = 0.0

    scored = []
    for list_key, issue, gain in rating.gains():
        issue["score_gain"] = float(f"{gain:.3g}")
        scored.append((list_key, issue))

    # Stable: at equal gain, the order of the lists.
    scored.sort(key=lambda item: item[1]["score_gain"], reverse=True)
    data["top_gains"] = [
        {
            "issue_list": list_key,
            **{
                field: issue.get(field)
                for field in ("haca_id", "ignore_key", "type", "severity", "entity_id", "alias", "score_gain")
            },
        }
        for list_key, issue in scored[:TOP_GAINS]
    ]
    data["health_score"] = round(rating.score)
