"""The health score, model 4 (`health_score.py`).

What the score promises, whatever its constants: solving an issue never lowers
it, everything that is not cosmetic is worth something, a category never costs
more than its cap, and something critical keeps the score out of 74 or 84.

    pytest custom_components/config_auditor/tests/test_health_score.py -v
"""
from __future__ import annotations

import copy
import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from custom_components.config_auditor.health_score import (
    _CATEGORIES,
    _Rating,
    apply_score,
    calculate_health_score,
    is_cosmetic,
    object_of,
)
from custom_components.config_auditor.issue_lists import ISSUE_LISTS


def _issues(severity: str, count: int = 1, issue_type: str = "test") -> list[dict]:
    return [{"severity": severity, "type": issue_type, "entity_id": f"x.{n}"} for n in range(count)]


def _score(size: int = 100, **lists) -> int:
    """`_score(automation=[...])`: the score of these lists."""
    return calculate_health_score(
        {f"{name}_issue_list": issues for name, issues in lists.items()}, total_entities=size,
    )


def _exact(data: dict, size: int) -> float:
    return _Rating(data, size).score


SECRET = {"severity": "high", "type": "hardcoded_secret", "entity_id": "automation.s"}
ZOMBIE = {"severity": "high", "type": "zombie_entity", "entity_id": "light.gone"}


class TestTheScale:
    def test_nothing_to_report_is_100(self):
        assert calculate_health_score({}) == 100
        assert calculate_health_score({key: [] for key, _count, _code in ISSUE_LISTS}, total_entities=500) == 100
        assert calculate_health_score({"automation_issue_list": None}) == 100

    def test_severity_orders_the_cost(self):
        high, medium, low = (_score(automation=_issues(s)) for s in ("high", "medium", "low"))
        assert high < medium < low < 100

    @pytest.mark.parametrize("issue", [{"type": "t"}, {"type": "t", "severity": "typo"}, {"type": "t", "severity": None}])
    def test_an_unknown_severity_counts_as_low(self, issue):
        assert _exact({"automation_issue_list": [issue]}, 100) == _exact({"automation_issue_list": _issues("low")}, 100)

    def test_the_same_issues_weigh_less_in_a_larger_house(self):
        issues = _issues("high", 5)
        assert _score(size=15, automation=issues) < _score(size=1500, automation=issues)

    def test_automations_count_in_the_size_too(self):
        data = {"automation_issue_list": _issues("high", 5)}
        assert calculate_health_score(data, total_entities=50, total_automations=50) == _score(100, **{"automation": _issues("high", 5)})

    def test_an_empty_house_does_not_divide_by_zero(self):
        assert 0 < _score(size=0, automation=_issues("high")) < 100

    def test_automations_cost_more_than_the_other_tabs(self):
        automation = _score(automation=_issues("high", 3))
        for other in ("performance", "security", "helper", "scene", "blueprint", "dashboard"):
            # A type that sets no ceiling: medium keeps security out of it too.
            assert _score(**{other: _issues("medium", 3)}) > automation, other

    @pytest.mark.parametrize("list_key", _CATEGORIES)
    def test_a_category_never_costs_more_than_its_cap(self, list_key):
        cap = _CATEGORIES[list_key][1]
        cost = 100 - _exact({list_key: _issues("medium", 5000)}, 10)
        assert cap * 0.98 < cost < cap

    def test_everything_wrong_everywhere_still_reads_as_a_score(self):
        data = {key: _issues("high", 2000) for key, _count, _code in ISSUE_LISTS}
        assert 0 < calculate_health_score(data, total_entities=10) < 10

    def test_a_scored_category_is_an_issue_list(self):
        """Every list but Compliance costs points: a new one must choose."""
        assert set(_CATEGORIES) == {key for key, _count, _code in ISSUE_LISTS} - {"compliance_issue_list"}


class TestCosmetic:
    @pytest.mark.parametrize("list_key, issue_type", [
        ("automation_issue_list", "no_description"),
        ("automation_issue_list", "no_alias"),
        ("script_issue_list", "no_description"),
        ("helper_issue_list", "helper_no_friendly_name"),
        ("compliance_issue_list", "compliance_area_no_icon"),
    ])
    def test_it_costs_nothing(self, list_key, issue_type):
        data = {list_key: _issues("medium", 300, issue_type)}
        apply_score(data, total_entities=50)
        assert data["health_score"] == 100
        assert {issue["score_gain"] for issue in data[list_key]} == {0.0}
        assert data["top_gains"] == []

    def test_the_types_named_here_are_the_ones_the_analyzers_write(self):
        """A typo would silently bring the type back into the score."""
        from custom_components.config_auditor.health_score import COSMETIC_TYPES

        base = Path(__file__).parent.parent
        source = "".join((base / f).read_text(encoding="utf-8") for f in ("automation_analyzer.py", "entity_analyzer.py"))
        assert [t for t in COSMETIC_TYPES if f'"type": "{t}"' not in source] == []

    def test_what_breaks_is_not_cosmetic(self):
        for issue_type in ("unknown_service", "zombie_entity", "helper_unused", "never_triggered", None):
            assert not is_cosmetic({"type": issue_type})


class TestCritical:
    def test_a_secret_puts_the_score_out_of_74(self):
        assert _score(size=100_000, security=[SECRET]) == 74

    def test_a_missing_entity_in_use_puts_it_out_of_84(self):
        assert _score(size=100_000, entity=[ZOMBIE]) == 84

    def test_the_lowest_ceiling_wins_and_they_do_not_multiply(self):
        assert _score(size=100_000, security=[SECRET], entity=[ZOMBIE] * 4) == 74

    def test_only_a_high_security_issue_does(self):
        assert _score(size=100_000, security=_issues("medium")) == 100
        assert _score(size=100_000, automation=_issues("high")) == 100

    def test_both_ceilings_sit_under_a_status_of_the_sensor(self):
        """84 is not "excellent" (90), 74 is not "good" (75)."""
        from custom_components.config_auditor.sensor import HACAHealthScoreSensor
        from custom_components.config_auditor.tests.test_sensors import FakeCoordinator, FakeEntry

        for lists, status in (({"security": [SECRET]}, "fair"), ({"entity": [ZOMBIE]}, "good")):
            sensor = HACAHealthScoreSensor(FakeCoordinator({"health_score": _score(100_000, **lists)}), FakeEntry())
            assert sensor.extra_state_attributes["status"] == status

    def test_the_others_still_move_the_score_under_a_ceiling(self):
        """A hard cap at 74 would have made everything else worth nothing."""
        with_secret = {"security_issue_list": [SECRET], "automation_issue_list": _issues("high", 3)}
        without_the_rest = {"security_issue_list": [SECRET]}
        assert _exact(without_the_rest, 200) > _exact(with_secret, 200) + 1


def _random_house(seed: int) -> tuple[dict, int]:
    """Lists of any length, criticals and cosmetics mixed in."""
    rng = random.Random(seed)
    data = {}
    for list_key, _count, _code in ISSUE_LISTS:
        data[list_key] = [
            {
                "entity_id": f"x.{n}", "severity": rng.choice(("high", "medium", "low")),
                "type": rng.choice(("a", "b", "c", "no_description", "compliance_x")),
            }
            for n in range(rng.choice((0, 1, 4, 30)))
        ]
        if list_key == "compliance_issue_list":
            for issue in data[list_key]:
                issue["type"] = "compliance_x"
        if list_key == "security_issue_list" and rng.random() < 0.6:
            data[list_key] = _issues("low", 3)
    data["entity_issue_list"] += [dict(ZOMBIE) for _ in range(rng.choice((0, 0, 1, 3)))]
    return data, rng.choice((5, 80, 900, 4000))


class TestGains:
    @pytest.mark.parametrize("seed", range(25))
    def test_solving_an_issue_never_lowers_the_score_and_always_pays(self, seed):
        data, size = _random_house(seed)
        apply_score(data, total_entities=size)
        before = _exact(data, size)
        ceilings = [
            1 for key in _CATEGORIES for i in data[key]
            if i["type"] == "zombie_entity" or (key == "security_issue_list" and i["severity"] == "high" and not is_cosmetic(i))
        ]
        for list_key, _count, _code in ISSUE_LISTS:
            for n, issue in enumerate(data[list_key]):
                rest = {**data, list_key: data[list_key][:n] + data[list_key][n + 1:]}
                brings = _exact(rest, size) - before
                if is_cosmetic(issue):
                    assert issue["score_gain"] == 0 == brings
                    continue
                assert brings > 0 and issue["score_gain"] > 0
                if len(ceilings) <= 1:
                    # The gain shown is the points really earned.
                    assert issue["score_gain"] == pytest.approx(brings, rel=0.006)

    def test_a_category_far_past_its_cap_still_pays(self):
        """The defect of model 3: past the cap, solving an issue was worth 0."""
        data = {"dashboard_issue_list": _issues("medium", 3000)}
        apply_score(data, total_entities=100)
        assert all(issue["score_gain"] > 0 for issue in data["dashboard_issue_list"])

    def test_the_last_critical_issue_brings_what_the_score_gains(self):
        data = {"security_issue_list": [dict(SECRET)], "automation_issue_list": _issues("high", 2)}
        apply_score(data, total_entities=300)
        without = calculate_health_score({**data, "security_issue_list": []}, total_entities=300)
        assert data["security_issue_list"][0]["score_gain"] == pytest.approx(without - data["health_score"], abs=1)
        assert data["top_gains"][0]["types"] == ["hardcoded_secret"]

    def test_several_criticals_share_what_lifting_the_ceiling_brings(self):
        """Solving one of them lifts nothing: only the last one does."""
        data = {"security_issue_list": [dict(SECRET), dict(SECRET)]}
        apply_score(data, total_entities=100_000)
        assert [i["score_gain"] for i in data["security_issue_list"]] == [pytest.approx(13, abs=0.1)] * 2

    def test_a_secret_first_then_the_missing_entity(self):
        """Out of 74 because of the secret: the missing entity lifts nothing yet."""
        data = {"security_issue_list": [dict(SECRET)], "entity_issue_list": [dict(ZOMBIE)]}
        apply_score(data, total_entities=100_000)
        assert data["security_issue_list"][0]["score_gain"] == pytest.approx(10, abs=0.1)
        assert 0 < data["entity_issue_list"][0]["score_gain"] < 0.1

        data["security_issue_list"] = []
        apply_score(data, total_entities=100_000)
        assert data["entity_issue_list"][0]["score_gain"] == pytest.approx(16, abs=0.1)

    def test_an_ignored_issue_is_worth_nothing(self):
        """It carried a gain when it was in its list; set aside, it costs nothing."""
        data = {
            "automation_issue_list": _issues("high"),
            "ignored_issues": [{**ZOMBIE, "issue_list": "entity_issue_list", "score_gain": 16.0}],
        }
        apply_score(data, total_entities=100)
        assert data["ignored_issues"][0]["score_gain"] == 0
        assert data["health_score"] > 84
        assert [o["types"] for o in data["top_gains"]] == [["test"]]

    def test_scoring_twice_changes_nothing(self):
        data, size = _random_house(3)
        apply_score(data, total_entities=size)
        once = copy.deepcopy(data)
        apply_score(data, total_entities=size)
        assert data == once


def _about(entity_id: str, *severities: str, issue_type: str = "test") -> list[dict]:
    return [{"severity": sev, "type": issue_type, "entity_id": entity_id, "alias": entity_id.upper()} for sev in severities]


class TestTopGains:
    """"Where to start": objects, each with what solving all its issues brings."""

    def test_one_object_is_one_line_whatever_the_lists(self):
        data = {
            "automation_issue_list": _about("automation.a", "low", "high") + _about("automation.b", "medium"),
            "performance_issue_list": _about("automation.a", "medium", issue_type="slow"),
        }
        apply_score(data, total_entities=200)
        assert [(o["object"], o["issue_count"], o["types"]) for o in data["top_gains"]] == [
            ("automation.a", 3, ["test", "slow"]), ("automation.b", 1, ["test"]),
        ]

    def test_the_five_best_first(self):
        data = {"automation_issue_list": [i for n in range(9) for i in _about(f"automation.{n}", *["low"] * (n + 1))]}
        apply_score(data, total_entities=200)
        assert [o["object"] for o in data["top_gains"]] == [f"automation.{n}" for n in (8, 7, 6, 5, 4)]
        gains = [o["score_gain"] for o in data["top_gains"]]
        assert gains == sorted(gains, reverse=True)

    @pytest.mark.parametrize("seed", range(25))
    def test_the_gain_is_what_the_score_earns(self, seed):
        """Checked against the score without the object, wherever its issues are."""
        data, size = _random_house(seed)
        data["entity_issue_list"] = [i for i in data["entity_issue_list"] if i["type"] != "zombie_entity"]
        data["security_issue_list"] = [i for i in data["security_issue_list"] if i["severity"] != "high"]
        if seed % 2:
            # All the critical issues on one object: it carries the whole lift.
            data["entity_issue_list"] += [{**ZOMBIE, "entity_id": "x.0"}, {**ZOMBIE, "entity_id": "x.0"}]
        if seed % 4 == 1:
            data["security_issue_list"].append({**SECRET, "entity_id": "x.0"})
        apply_score(data, total_entities=size)
        assert data["top_gains"]
        for line in data["top_gains"]:
            rest = {key: [i for i in issues if i["entity_id"] != line["object"]]
                    for key, issues in data.items() if key.endswith("_issue_list")}
            assert line["score_gain"] == pytest.approx(_exact(rest, size) - _exact(data, size), rel=0.006)

    @pytest.mark.parametrize("seed", range(10))
    def test_every_object_worth_something_has_its_gain(self, seed):
        """The list by object: all of them, in the order of "Where to start"."""
        data, size = _random_house(seed)
        lists = [issues for key, issues in data.items() if key.endswith("_issue_list")]
        for n, issue in enumerate(i for issues in lists for i in issues):
            issue["entity_id"] = f"x.{n % 12}"
        apply_score(data, total_entities=size)
        pairs = data["object_gains"]
        assert pairs[:5] == [[o["object"], o["score_gain"]] for o in data["top_gains"]]
        assert [gain for _object, gain in pairs] == sorted((gain for _object, gain in pairs), reverse=True)
        worth = {object_of(i) for issues in lists for i in issues if i["score_gain"] > 0}
        assert len(pairs) == len(worth) > 5
        assert {object_ for object_, _gain in pairs} == worth

    def test_the_gain_of_an_object_is_not_the_sum_of_its_issues(self):
        """Why the panel is given it: adding up the cards would fall short."""
        data = {"automation_issue_list": _about("automation.a", *["high"] * 6)}
        apply_score(data, total_entities=100)
        [[_object, gain]] = data["object_gains"]
        assert gain > 1.5 * sum(i["score_gain"] for i in data["automation_issue_list"])

    def test_two_objects_with_a_secret_share_the_lift(self):
        data = {"security_issue_list": [{**SECRET, "entity_id": "automation.a"}, {**SECRET, "entity_id": "automation.b"}]}
        apply_score(data, total_entities=100_000)
        assert [o["score_gain"] for o in data["top_gains"]] == [pytest.approx(13, abs=0.1)] * 2

    def test_cosmetic_issues_count_in_the_line_but_do_not_make_one(self):
        """They are in the list the line opens: "2 issues" must show two cards."""
        data = {"automation_issue_list": (
            _about("automation.a", "low", issue_type="no_description") + _about("automation.a", "high")
            + _about("automation.b", "medium", issue_type="no_alias")
        )}
        apply_score(data, total_entities=100)
        [line] = data["top_gains"]
        assert (line["object"], line["issue_count"], line["types"]) == ("automation.a", 2, ["test", "no_description"])

    def test_an_issue_with_no_entity_is_named_by_its_alias(self):
        data = {"automation_issue_list": [
            {"severity": "high", "type": "a", "alias": "Hall"}, {"severity": "low", "type": "b", "entity_id": "", "alias": "Hall"},
            {"severity": "low", "type": "c", "haca_id": "HACA-1"},
        ]}
        apply_score(data, total_entities=100)
        assert [(o["object"], o["issue_count"]) for o in data["top_gains"]] == [("Hall", 2), ("HACA-1", 1)]

    def test_what_each_line_carries(self):
        """What the panel needs to name the object and open its issues."""
        issue = {**ZOMBIE, "alias": "Gone", "haca_id": "HACA-ENT-ZOMBIE_ENTITY-1", "ignore_key": "k", "message": "long"}
        data = {"entity_issue_list": [issue]}
        apply_score(data, total_entities=100)
        assert data["top_gains"] == [{
            "object": "light.gone", "entity_id": "light.gone", "alias": "Gone",
            "types": ["zombie_entity"], "issue_count": 1, "score_gain": issue["score_gain"],
        }]
