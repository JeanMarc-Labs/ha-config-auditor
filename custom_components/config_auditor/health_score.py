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

from collections import Counter
from collections.abc import Iterable, Iterator, Mapping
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


def object_of(issue: Mapping[str, Any]) -> str:
    """What the issue is about: the thing to open to solve it.

    The panel groups the same way (``_objectOf`` in ``score.js``): the two must
    agree, or a line of "Where to start" opens a list with other issues in it.
    """
    return issue.get("entity_id") or issue.get("alias") or issue.get("haca_id") or ""


def _rounded(gain: float) -> float:
    """Three significant digits: one low issue in a large house is worth a few
    hundredths of a point, and must not read as nothing."""
    return float(f"{gain:.3g}")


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
        # How many issues put the score out of each ceiling.
        self._ceilings: Counter[float] = Counter()
        for list_key, issue in self.scored():
            self._loads[list_key] += self._load(list_key, issue)
            self._ceilings[_ceiling_of(list_key, issue)] += 1

        self._base = 100 - sum(
            cap * self._loads[key] / (self._loads[key] + cap)
            for key, (_divisor, cap) in _CATEGORIES.items()
        )
        self._ceiling = min(self._ceilings, default=1.0)

    @property
    def score(self) -> float:
        return self._base * self._ceiling

    def gain_of(self, issues: Iterable[tuple[str, Mapping[str, Any]]]) -> float:
        """The points that solving these issues, all of them, brings.

        More than the sum of what each brings alone: the first ones solved in a
        category make the next ones worth more. Exact, except when others set
        the ceiling too: it only lifts with the last one, so what it brings is
        shared between them. Counted for the last one alone, two secrets would
        each look like a detail, when solving both is what matters most.
        """
        own: Counter[str] = Counter()
        own_ceilings: Counter[float] = Counter()
        for list_key, issue in issues:
            if not is_cosmetic(issue):
                own[list_key] += self._load(list_key, issue)
                own_ceilings[_ceiling_of(list_key, issue)] += 1

        points = 0.0
        for list_key, load in own.items():
            cap, before = _CATEGORIES[list_key][1], self._loads[list_key]
            # penalty(before) − penalty(before − load), written so that it
            # cannot round down to zero in a category far past its cap.
            points += cap * cap * load / ((before + cap) * (before - load + cap))
        gain = points * self._ceiling
        if self._ceiling < 1 and own_ceilings[self._ceiling]:
            # Once everything that sets this ceiling is solved, these included.
            following = min(
                (c for c, count in self._ceilings.items() if c > self._ceiling and count > own_ceilings[c]),
                default=1.0,
            )
            share = own_ceilings[self._ceiling] / self._ceilings[self._ceiling]
            gain += (self._base + points) * (following - self._ceiling) * share
        return gain

    def scored(self) -> Iterator[tuple[str, dict[str, Any]]]:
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
    """Score ``data`` in place: ``health_score``, ``object_gains``, ``top_gains``,
    and ``score_gain`` on every issue, ignored ones included.

    The gain is 0 for what costs nothing: a cosmetic issue, or one the user
    ignores.
    """
    rating = _Rating(data, total_entities + total_automations)
    for list_key in (*_CATEGORIES, "compliance_issue_list", "ignored_issues"):
        for issue in data.get(list_key) or ():
            issue["score_gain"] = 0.0

    for list_key, issue in rating.scored():
        issue["score_gain"] = _rounded(rating.gain_of([(list_key, issue)]))

    _add_object_gains(data, rating)
    data["health_score"] = round(rating.score)


def _add_object_gains(data: dict[str, Any], rating: _Rating) -> None:
    """What solving all the issues of one object brings, best first.

    ``object_gains`` has every object worth something, as ``[object, gain]``
    pairs: the panel sorts its list by object with them, and could not add them
    up itself (see ``gain_of``). ``top_gains`` describes the first ones.

    Objects and not issues: one is one thing to open, and five issues of the
    same automation would otherwise take the whole list.
    """
    objects: dict[str, list[tuple[str, dict[str, Any]]]] = {}
    for list_key in _CATEGORIES:
        for issue in data.get(list_key) or ():
            objects.setdefault(object_of(issue), []).append((list_key, issue))

    gains = {key: rating.gain_of(issues) for key, issues in objects.items()}
    # Stable: at equal gain, the order of the lists.
    best = sorted((key for key in gains if gains[key] > 0), key=gains.__getitem__, reverse=True)
    data["object_gains"] = [[key, _rounded(gains[key])] for key in best]
    data["top_gains"] = [
        _summary(key, [issue for _list_key, issue in objects[key]], gains[key])
        for key in best[:TOP_GAINS]
    ]


def _summary(key: str, issues: list[dict[str, Any]], gain: float) -> dict[str, Any]:
    """One object of ``top_gains``. The cosmetic issues count in it too: they
    are in the list the panel opens."""
    issues = sorted(issues, key=lambda issue: issue["score_gain"], reverse=True)
    return {
        "object": key,
        "entity_id": issues[0].get("entity_id"),
        "alias": issues[0].get("alias"),
        "types": list(dict.fromkeys(issue.get("type") for issue in issues)),
        "issue_count": len(issues),
        "score_gain": _rounded(gain),
    }
