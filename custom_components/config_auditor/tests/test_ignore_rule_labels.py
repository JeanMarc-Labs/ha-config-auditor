"""A `haca_ignore_<type>` label spares an entity one check, not all of them (#75).

`haca_ignore` takes an entity out of every check. An automation meant to stay
quiet for months — a storm, smoke or leak alert — needs only the
never-triggered and ghost checks off, and the others on: a missing entity or a
broken service in it still matters. A label whose id is `haca_ignore_`
followed by an issue type does that. Home Assistant derives a label's id from
its name, so "HACA ignore never triggered" is `haca_ignore_never_triggered`.

The filter runs where the types switched off in the Configuration tab are
dropped, before the score, the counts and Repairs — and, since this change,
in the panel's two partial scans as well, which used to store their lists
without either filter.

    pytest custom_components/config_auditor/tests/test_ignore_rule_labels.py -v
"""
from __future__ import annotations

import asyncio
import re
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from custom_components.config_auditor.tests.conftest import (
    MockDeviceEntry, MockHass, MockRegistryEntry,
)
from custom_components.config_auditor.translation_utils import (
    async_get_haca_ignored_rules,
    async_issue_filter,
    is_rule_ignored,
)


def _issue(entity_id: str, issue_type: str) -> dict:
    return {"entity_id": entity_id, "type": issue_type, "severity": "low"}


STORM_NEVER = _issue("automation.storm", "never_triggered")
STORM_GHOST = _issue("automation.storm", "ghost_automation")
STORM_ZOMBIE = _issue("automation.storm", "unknown_entity_reference")
OTHER_NEVER = _issue("automation.other", "never_triggered")


class TestTheLabels:
    @pytest.mark.asyncio
    async def test_a_label_names_its_type(self):
        hass = MockHass()
        hass.add_registry_entry(MockRegistryEntry(
            "automation.storm", labels={"haca_ignore_never_triggered", "haca_ignore_ghost_automation"},
        ))
        rules = await async_get_haca_ignored_rules(hass)
        assert rules == {"automation.storm": frozenset({"never_triggered", "ghost_automation"})}

    @pytest.mark.asyncio
    async def test_a_label_on_a_device_covers_its_entities(self):
        hass = MockHass()
        hass.add_device(MockDeviceEntry("dev1", labels={"haca_ignore_battery_low"}))
        hass.add_registry_entry(MockRegistryEntry("sensor.a_battery", device_id="dev1"))
        hass.add_registry_entry(MockRegistryEntry("sensor.b_battery", device_id="dev1"))
        hass.add_registry_entry(MockRegistryEntry("sensor.elsewhere"))
        rules = await async_get_haca_ignored_rules(hass)
        assert rules == {
            "sensor.a_battery": frozenset({"battery_low"}),
            "sensor.b_battery": frozenset({"battery_low"}),
        }

    @pytest.mark.asyncio
    async def test_entity_and_device_labels_add_up(self):
        hass = MockHass()
        hass.add_device(MockDeviceEntry("dev1", labels={"haca_ignore_battery_low"}))
        hass.add_registry_entry(MockRegistryEntry(
            "sensor.a_battery", device_id="dev1", labels={"haca_ignore_unavailable_entity"},
        ))
        rules = await async_get_haca_ignored_rules(hass)
        assert rules["sensor.a_battery"] == frozenset({"battery_low", "unavailable_entity"})

    @pytest.mark.asyncio
    async def test_haca_ignore_itself_and_other_labels_name_no_type(self):
        hass = MockHass()
        hass.add_registry_entry(MockRegistryEntry(
            "automation.storm", labels={"haca_ignore", "haca_ignore_", "kitchen", "haca_ignored"},
        ))
        assert await async_get_haca_ignored_rules(hass) == {}

    @pytest.mark.asyncio
    async def test_an_unreadable_registry_ignores_nothing(self):
        hass = MockHass()
        hass.data.clear()  # er.async_get then fails
        assert await async_get_haca_ignored_rules(hass) == {}

    def test_the_label_id_home_assistant_gives_the_readable_name(self):
        """The README tells users they may type a readable name: it must slugify to the id."""
        from homeassistant.util import slugify

        assert slugify("HACA ignore never triggered") == "haca_ignore_never_triggered"
        assert slugify("HACA Ignore Ghost Automation") == "haca_ignore_ghost_automation"


class TestTheFilter:
    def test_only_the_labelled_type_of_the_labelled_entity_goes(self):
        rules = {"automation.storm": frozenset({"never_triggered"})}
        assert is_rule_ignored(STORM_NEVER, rules)
        assert not is_rule_ignored(STORM_GHOST, rules)
        assert not is_rule_ignored(STORM_ZOMBIE, rules)
        assert not is_rule_ignored(OTHER_NEVER, rules)

    def test_an_issue_without_entity_or_type_is_kept(self):
        rules = {"automation.storm": frozenset({"never_triggered"})}
        assert not is_rule_ignored({"type": "never_triggered"}, rules)
        assert not is_rule_ignored({"entity_id": "automation.storm"}, rules)

    @pytest.mark.asyncio
    async def test_labels_and_excluded_types_both_apply(self):
        hass = MockHass()
        hass.add_registry_entry(MockRegistryEntry("automation.storm", labels={"haca_ignore_never_triggered"}))
        keep = await async_issue_filter(hass, {"excluded_issue_types": ["no_description"]})
        issues = [STORM_NEVER, STORM_GHOST, STORM_ZOMBIE, OTHER_NEVER,
                  _issue("automation.other", "no_description")]
        assert keep(issues) == [STORM_GHOST, STORM_ZOMBIE, OTHER_NEVER]

    @pytest.mark.asyncio
    async def test_with_nothing_to_drop_the_list_is_returned_as_is(self):
        hass = MockHass()
        keep = await async_issue_filter(hass, {})
        issues = [STORM_NEVER]
        assert keep(issues) is issues

    def test_the_full_scan_filters_every_list_it_stores(self):
        """The coordinator's scan is a closure; its source says what it filters."""
        source = (Path(__file__).parent.parent / "__init__.py").read_text(encoding="utf-8")
        assert "_filter = await async_issue_filter(hass, entry.options)" in source
        for name in (
            "compliance_issues", "automation_only_issues", "script_issues", "scene_issues",
            "blueprint_issues", "entity_issues", "helper_issues", "performance_issues",
            "security_issues", "dashboard_issues",
        ):
            assert re.search(rf"^\s+{name}\s*=\s*_filter\({name}\)\s*$", source, re.M), name


class TestTheUnusedLabelCheck:
    @pytest.mark.asyncio
    async def test_a_rule_label_not_used_yet_is_not_reported(self):
        """Like haca_ignore, a haca_ignore_<type> label may be created before it is used."""
        from custom_components.config_auditor.compliance_analyzer import ComplianceAnalyzer

        labels = [
            SimpleNamespace(label_id=label_id, name=label_id)
            for label_id in ("haca_ignore", "haca_ignore_never_triggered", "kitchen")
        ]
        registry = MagicMock(async_list_labels=MagicMock(return_value=labels))
        analyzer = ComplianceAnalyzer(MockHass())
        with patch("custom_components.config_auditor.compliance_analyzer.lr.async_get",
                   return_value=registry):
            await analyzer._check_unused_labels()
        assert [i["entity_id"] for i in analyzer._issues] == ["label.kitchen"]


# ═══════════════════════════════════════════════════════════════════════════
# The panel's partial scans
# ═══════════════════════════════════════════════════════════════════════════

async def _partial_scan(service: str, options: dict, *, automation=(), entity=(), helper=()) -> dict:
    """Run one of the panel's partial scans; return what it hands the coordinator."""
    from custom_components.config_auditor import services
    from custom_components.config_auditor.const import DOMAIN
    from homeassistant.core import Context

    hass = MockHass()
    hass.add_registry_entry(MockRegistryEntry("automation.storm", labels={"haca_ignore_never_triggered"}))
    hass.add_registry_entry(MockRegistryEntry("sensor.flaky", labels={"haca_ignore_unavailable_entity"}))

    automation_analyzer = SimpleNamespace(
        analyze_all=AsyncMock(),
        automation_issues=list(automation), script_issues=[], scene_issues=[], blueprint_issues=[],
        automation_configs={}, script_configs={}, off_automation_ids=set(),
    )
    entity_analyzer = SimpleNamespace(analyze_all=AsyncMock(return_value=list(entity)), helper_issues=list(helper))
    coordinator = MagicMock(data={})
    entry = MagicMock(entry_id="e1", options=options)
    hass.config_entries.async_entries = MagicMock(return_value=[entry])
    hass.data[DOMAIN] = {"e1": {
        "automation_analyzer": automation_analyzer,
        "entity_analyzer": entity_analyzer,
        "coordinator": coordinator,
    }}
    scans: list = []
    hass.async_create_task = lambda coro, *a, **kw: scans.append(coro) or asyncio.Future()

    await services.async_setup_services(hass, entry)
    registered = {c.args[1]: c for c in hass.services.async_register.call_args_list}
    await registered[service].args[2](
        SimpleNamespace(domain=DOMAIN, service=service, data={}, context=Context())
    )
    assert len(scans) == 1, scans
    await scans[0]
    return coordinator.async_set_updated_data.call_args.args[0]


class TestThePartialScans:
    @pytest.mark.asyncio
    async def test_scan_automations_drops_a_labelled_type(self):
        data = await _partial_scan(
            "scan_automations", {}, automation=[STORM_NEVER, STORM_ZOMBIE, OTHER_NEVER],
        )
        assert data["automation_issue_list"] == [STORM_ZOMBIE, OTHER_NEVER]
        assert data["automation_issues"] == 2

    @pytest.mark.asyncio
    async def test_scan_automations_drops_an_excluded_type(self):
        """It did not before: a type switched off came back at the first click."""
        data = await _partial_scan(
            "scan_automations", {"excluded_issue_types": ["unknown_entity_reference"]},
            automation=[STORM_ZOMBIE, OTHER_NEVER],
        )
        assert data["automation_issue_list"] == [OTHER_NEVER]

    @pytest.mark.asyncio
    async def test_scan_entities_drops_labelled_and_excluded_types(self):
        flaky = _issue("sensor.flaky", "unavailable_entity")
        stale = _issue("sensor.flaky", "stale_entity")
        other = _issue("sensor.other", "unavailable_entity")
        helper = _issue("input_boolean.x", "helper_unused")
        data = await _partial_scan(
            "scan_entities", {"excluded_issue_types": ["helper_unused"]},
            entity=[flaky, stale, other], helper=[helper],
        )
        assert data["entity_issue_list"] == [stale, other]
        assert data["helper_issue_list"] == []
