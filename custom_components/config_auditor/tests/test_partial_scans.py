"""The panel's partial scans store their lists the way the full scan does.

The *Automations* and *Entities* buttons call `scan_automations` and
`scan_entities`, which refresh some of the coordinator's lists and keep the
others. They used to build those lists by hand, and differed from the full
scan in three ways:

- no `haca_id`: the panel lost the ID badge, and the ID it had shown no
  longer matched in the MCP tools;
- the Scenes tab: `scan_entities` appended its `scene.*` issues to the
  previous list (a duplicate per click), `scan_automations` dropped them;
- the score from four categories instead of ten, the totals from varying
  subsets: a click moved the score with nothing changed.

Both now go through `issue_lists`, as the full scan does.

    pytest custom_components/config_auditor/tests/test_partial_scans.py -v
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from custom_components.config_auditor import issue_lists
from custom_components.config_auditor.tests.conftest import MockHass


def _issue(entity_id: str, issue_type: str, severity: str = "medium", **extra) -> dict:
    return {"entity_id": entity_id, "type": issue_type, "severity": severity, **extra}


class _Coordinator:
    """Keeps what it is handed, as the real one does between two clicks."""

    def __init__(self, data: dict):
        self.data = data

    def async_set_updated_data(self, data: dict) -> None:
        self.data = data


class _Panel:
    """HACA's services on a test hass, with analyzers whose results we choose."""

    def __init__(self, data: dict | None = None, options: dict | None = None):
        from custom_components.config_auditor.const import DOMAIN

        self.hass = MockHass()
        for n in range(40):
            self.hass.add_state(f"sensor.s{n}")
        self.automation_analyzer = SimpleNamespace(
            analyze_all=AsyncMock(),
            automation_issues=[], script_issues=[], scene_issues=[], blueprint_issues=[],
            automation_configs={f"automation.a{n}": {} for n in range(10)},
            script_configs={}, off_automation_ids=set(),
        )
        self.entity_analyzer = SimpleNamespace(
            analyze_all=AsyncMock(return_value=[]), helper_issues=[], issues=[],
        )
        self.coordinator = _Coordinator(dict(data or {}))
        self.entry = MagicMock(entry_id="e1", options=dict(options or {}))
        self.hass.config_entries.async_entries = MagicMock(return_value=[self.entry])
        self.hass.data[DOMAIN] = {"e1": {
            "automation_analyzer": self.automation_analyzer,
            "entity_analyzer": self.entity_analyzer,
            "coordinator": self.coordinator,
        }}
        self._domain = DOMAIN
        self._registered = None

    def entity_run(self, issues: list[dict], helpers: list[dict] = ()) -> None:
        """What the entity analyzer returns, and keeps, on its next run."""
        self.entity_analyzer.analyze_all = AsyncMock(return_value=list(issues))
        self.entity_analyzer.issues = list(issues) + list(helpers)
        self.entity_analyzer.helper_issues = list(helpers)

    async def click(self, service: str) -> dict:
        from custom_components.config_auditor import services
        from homeassistant.core import Context

        scans: list = []
        self.hass.async_create_task = lambda coro, *a, **kw: scans.append(coro) or asyncio.Future()
        if self._registered is None:
            await services.async_setup_services(self.hass, self.entry)
            self._registered = {c.args[1]: c for c in self.hass.services.async_register.call_args_list}
        await self._registered[service].args[2](
            SimpleNamespace(domain=self._domain, service=service, data={}, context=Context())
        )
        assert len(scans) == 1, scans
        await scans[0]
        return self.coordinator.data


SCENE_FROM_AUTOMATIONS = _issue("scene.evening", "scene_no_entities", "low")
SCENE_FROM_ENTITIES = _issue("scene.evening", "unavailable_entity")
ENTITY = _issue("sensor.gone", "zombie_entity", "high")
HELPER = _issue("input_boolean.x", "helper_unused", "low")
AUTOMATION = _issue("automation.a1", "no_description", "low", location="description")


class TestIssueIds:
    @pytest.mark.asyncio
    async def test_scan_automations_tags_every_list_it_stores(self):
        panel = _Panel()
        panel.automation_analyzer.automation_issues = [dict(AUTOMATION)]
        panel.automation_analyzer.scene_issues = [dict(SCENE_FROM_AUTOMATIONS)]
        data = await panel.click("scan_automations")

        [automation] = data["automation_issue_list"]
        expected = issue_lists.tag_haca_ids([dict(AUTOMATION)], "AUTO")[0]["haca_id"]
        assert automation["haca_id"] == expected
        assert data["scene_issue_list"][0]["haca_id"].startswith("HACA-SCENE-SCENE_NO_ENTITIES-")

    @pytest.mark.asyncio
    async def test_scan_entities_tags_entities_helpers_and_scenes(self):
        panel = _Panel()
        panel.entity_run([dict(ENTITY), dict(SCENE_FROM_ENTITIES)], [dict(HELPER)])
        data = await panel.click("scan_entities")

        assert data["entity_issue_list"][0]["haca_id"].startswith("HACA-ENT-ZOMBIE_ENTITY-")
        assert data["helper_issue_list"][0]["haca_id"].startswith("HACA-HELPER-HELPER_UNUSED-")
        assert data["scene_issue_list"][0]["haca_id"].startswith("HACA-SCENE-UNAVAILABLE_ENTITY-")

    def test_the_id_is_the_one_the_full_scan_gives(self):
        """Same function on both paths; the MCP tools resolve the panel's ID with it."""
        import custom_components.config_auditor as integration
        from custom_components.config_auditor import services

        assert integration.finish_lists is issue_lists.finish_lists
        assert services.finish_lists is issue_lists.finish_lists

    def test_tagging_twice_gives_the_same_id(self):
        issue = dict(ENTITY)
        first = issue_lists.tag_haca_ids([issue], "ENT")[0]["haca_id"]
        assert issue_lists.tag_haca_ids([issue], "ENT")[0]["haca_id"] == first


class TestTheScenesTab:
    @pytest.mark.asyncio
    async def test_two_entity_scans_do_not_duplicate_the_scene_issues(self):
        panel = _Panel()
        panel.automation_analyzer.scene_issues = [dict(SCENE_FROM_AUTOMATIONS)]
        panel.entity_run([dict(SCENE_FROM_ENTITIES)])
        await panel.click("scan_entities")
        data = await panel.click("scan_entities")

        assert [i["type"] for i in data["scene_issue_list"]] == ["scene_no_entities", "unavailable_entity"]
        assert data["scene_issues"] == 2

    @pytest.mark.asyncio
    async def test_a_scene_issue_that_is_gone_leaves_the_list(self):
        panel = _Panel()
        panel.entity_run([dict(SCENE_FROM_ENTITIES)])
        await panel.click("scan_entities")
        panel.entity_run([])
        data = await panel.click("scan_entities")
        assert data["scene_issue_list"] == []

    @pytest.mark.asyncio
    async def test_scan_automations_keeps_the_entity_side_of_the_scenes_tab(self):
        panel = _Panel()
        panel.entity_run([dict(SCENE_FROM_ENTITIES)])
        panel.automation_analyzer.scene_issues = [dict(SCENE_FROM_AUTOMATIONS)]
        data = await panel.click("scan_automations")
        assert [i["type"] for i in data["scene_issue_list"]] == ["scene_no_entities", "unavailable_entity"]

    @pytest.mark.asyncio
    async def test_not_when_the_entities_category_is_turned_off(self):
        """The full scan does not run the entity analyzer then; its old run must not come back."""
        panel = _Panel(options={"excluded_categories": ["entities"]})
        panel.entity_run([dict(SCENE_FROM_ENTITIES)])
        panel.automation_analyzer.scene_issues = [dict(SCENE_FROM_AUTOMATIONS)]
        data = await panel.click("scan_automations")
        assert [i["type"] for i in data["scene_issue_list"]] == ["scene_no_entities"]


class TestScoreAndCounts:
    """A partial scan that finds what the full scan found changes nothing."""

    def _full_scan_data(self) -> dict:
        """What the full scan stores: the ten lists, counts and score from issue_lists."""
        lists = {
            "automation_issue_list": [dict(AUTOMATION)],
            "script_issue_list": [], "scene_issue_list": [], "blueprint_issue_list": [],
            "entity_issue_list": [dict(ENTITY)],
            "helper_issue_list": [dict(HELPER)],
            "performance_issue_list": [_issue("automation.a2", "high_frequency")],
            "security_issue_list": [_issue("automation.a3", "hardcoded_secret", "high")],
            "dashboard_issue_list": [_issue("sensor.card", "dashboard_missing_entity")] * 3,
            "compliance_issue_list": [_issue("label.x", "compliance_unused_label", "low")] * 4,
        }
        issue_lists.tag_all(lists)
        return {
            **lists,
            **issue_lists.counts_of(lists),
            "health_score": issue_lists.health_score_of(lists, total_entities=40, total_automations=10),
        }

    @pytest.mark.asyncio
    @pytest.mark.parametrize("service", ["scan_automations", "scan_entities"])
    async def test_the_same_findings_give_the_same_score_and_totals(self, service):
        full = self._full_scan_data()
        panel = _Panel(data=full)
        panel.automation_analyzer.automation_issues = [dict(AUTOMATION)]
        panel.entity_run([dict(ENTITY)], [dict(HELPER)])
        data = await panel.click(service)

        assert data["health_score"] == full["health_score"]
        for key in ("total_issues", "dashboard_issues", "compliance_issues", "helper_issues"):
            assert data[key] == full[key], key
        assert data["total_issues"] == 1 + 1 + 1 + 1 + 1 + 3 + 4

    def test_the_total_is_the_sum_of_the_ten_categories(self):
        counts = issue_lists.counts_of({key: [{}] * n for n, (key, _c, _code) in enumerate(issue_lists.ISSUE_LISTS)})
        assert counts["total_issues"] == sum(range(10))
        assert counts["compliance_issues"] == 9
