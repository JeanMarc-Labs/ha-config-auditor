"""Ignoring from the panel, and the "What HACA ignores" page (#75).

The page lists every way something is left out of the audit. It is only worth
reading if it shows exactly what the scans apply: both take the labels from
`iter_ignore_sources`, and the first tests pin that they agree. The command
behind the page then runs in a real Home Assistant, and the last tests hold the
panel's sources to what they rely on.

    pytest custom_components/config_auditor/tests/test_ignore_page.py -v
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from custom_components.config_auditor import translation_utils
from custom_components.config_auditor import websocket as ws
from custom_components.config_auditor.issue_ignores import IssueIgnores
from custom_components.config_auditor.tests.conftest import (
    MockDeviceEntry,
    MockHass,
    MockRegistryEntry,
    panel_bundle_path,
)
from custom_components.config_auditor.tests.test_issue_ignores import _call, _haca, _unknown_services
from custom_components.config_auditor.tests.test_never_triggered_traces import _create_labels
from custom_components.config_auditor.translation_utils import (
    async_get_haca_ignored_entity_ids,
    async_get_haca_ignored_rules,
    list_ignore_sources,
)

BASE = Path(__file__).parent.parent
SRC = BASE / "www" / "src"


def _labelled_hass() -> MockHass:
    hass = MockHass()
    hass.add_device(MockDeviceEntry("pump", labels={"haca_ignore"}))
    hass.add_device(MockDeviceEntry("alarm", labels={"haca_ignore_never_triggered", "kitchen"}))
    hass.add_device(MockDeviceEntry("plain", labels={"kitchen"}))
    for entity_id, device_id, labels in (
        ("switch.pump", "pump", None),
        ("sensor.pump_power", "pump", None),
        ("binary_sensor.leak", "alarm", {"haca_ignore_stale_entity"}),
        ("light.lamp", "plain", {"haca_ignore", "haca_ignore_stale_entity"}),
        ("light.other", "plain", {"kitchen"}),
    ):
        hass.add_registry_entry(MockRegistryEntry(entity_id, device_id=device_id, labels=labels))
    return hass


class TestTheLabels:
    @pytest.mark.asyncio
    async def test_the_scans_and_the_page_read_the_same_labels(self):
        hass = _labelled_hass()
        assert set(await async_get_haca_ignored_entity_ids(hass)) == {
            "switch.pump", "sensor.pump_power", "light.lamp",
        }
        assert await async_get_haca_ignored_rules(hass) == {
            "binary_sensor.leak": frozenset({"never_triggered", "stale_entity"}),
            "light.lamp": frozenset({"stale_entity"}),
        }
        assert [
            (s["kind"], s["id"], s["checks"], s["entity_count"]) for s in list_ignore_sources(hass)
        ] == [
            ("device", "alarm", ["never_triggered"], 1),
            ("device", "pump", ["*"], 2),
            ("entity", "binary_sensor.leak", ["stale_entity"], 1),
            ("entity", "light.lamp", ["*", "stale_entity"], 1),
        ]

    def test_each_is_named_as_home_assistant_shows_it(self):
        hass = MockHass()
        renamed = MockDeviceEntry("d1", labels={"haca_ignore"})
        renamed.name, renamed.name_by_user = "Shelly 1PM", "Pool pump"
        factory = MockDeviceEntry("d2", labels={"haca_ignore"})
        factory.name, factory.name_by_user = "Aqara leak", None
        hass.add_device(renamed)
        hass.add_device(factory)
        hass.add_registry_entry(MockRegistryEntry("light.a", labels={"haca_ignore"}))
        hass.add_state("light.a", "on", {"friendly_name": "Lamp"})
        # Disabled: in the registry, with no state to read a name from.
        hass.add_registry_entry(MockRegistryEntry("light.b", labels={"haca_ignore"}, disabled_by="user"))
        assert [s["name"] for s in list_ignore_sources(hass)] == [
            "Aqara leak", "Pool pump", "Lamp", "light.b",
        ]


class TestTheCommand:
    @pytest.mark.asyncio
    async def test_it_lists_what_the_scan_left_out(self, tmp_path):
        from homeassistant.helpers import entity_registry as er

        async with _haca(tmp_path, {"ignore_off_automations": True}) as haca:
            assert _unknown_services(await haca.scan()) == ["light.nope_one", "light.nope_two"]
            assert await _call(haca.hass, ws.handle_list_ignore_sources) == {
                "failed": [], "labels": [], "floors": [], "off_automations": [],
            }

            registry = er.async_get(haca.hass)
            registry.async_update_entity(
                "automation.kitchen", labels=_create_labels(haca.hass, "haca_ignore_unknown_service"))
            assert _unknown_services(await haca.scan()) == []
            [label] = (await _call(haca.hass, ws.handle_list_ignore_sources))["labels"]
            assert label == {
                "kind": "entity", "id": "automation.kitchen", "name": "Kitchen",
                "checks": ["unknown_service"], "entity_count": 1,
            }

            registry.async_update_entity("automation.kitchen", labels=set())
            await haca.hass.services.async_call(
                "automation", "turn_off", {"entity_id": "automation.kitchen"}, blocking=True)
            assert _unknown_services(await haca.scan()) == []
            assert (await _call(haca.hass, ws.handle_list_ignore_sources))["off_automations"] == [
                {"entity_id": "automation.kitchen", "name": "Kitchen"},
            ]

    @pytest.mark.asyncio
    async def test_a_source_that_fails_does_not_hide_the_others(self, caplog):
        data = {"automation_analyzer": SimpleNamespace(off_automation_ids={"automation.b", "automation.a"})}
        with (
            patch.object(ws, "_get_entry_data", return_value=(MagicMock(), data)),
            patch.object(translation_utils, "list_ignore_sources", side_effect=RuntimeError("registry")),
            patch.object(MockHass, "async_block_till_done", _nothing, create=True),
        ):
            result = await _call(MockHass(), ws.handle_list_ignore_sources)
        assert result["failed"] == ["labels", "floors"] and result["labels"] == result["floors"] == []
        assert [a["name"] for a in result["off_automations"]] == ["automation.a", "automation.b"]
        assert "registry" in caplog.text

    def test_administrators_only(self):
        from homeassistant.exceptions import Unauthorized

        connection = MagicMock()
        connection.user.is_admin = False
        with pytest.raises(Unauthorized):
            ws.handle_list_ignore_sources(MockHass(), connection, {"id": 1})

    @pytest.mark.asyncio
    async def test_a_compliance_issue_keeps_the_text_the_panel_translates(self):
        """Its `message` is English: the panel needs the key and its parameters."""
        ignores = IssueIgnores(MockHass())
        ignores._loaded = True
        ignores._records = {"k": {"type": "compliance_no_friendly_name", "reason": None, "until": None}}
        issue = {"ignore_key": "k", "message": "No name", "message_key": "no_friendly_name",
                 "message_params": {"entity_id": "light.x"}}
        [listed] = await ignores.async_list({"ignored_issues": [issue]})
        assert (listed["message_key"], listed["message_params"]) == ("no_friendly_name", {"entity_id": "light.x"})


async def _nothing(_self) -> None:
    """`_call` waits for Home Assistant to settle; a mock has nothing to do."""


class TestThePanel:
    @staticmethod
    def _source(name: str) -> str:
        return (SRC / name).read_text(encoding="utf-8")

    def test_the_bundle_has_the_module(self):
        assert re.search(r"^\s+ignores\.js$", (BASE / "www" / "build.sh").read_text(encoding="utf-8"), re.M)
        bundle = panel_bundle_path().read_text(encoding="utf-8")
        for name in ("_openIgnoreDialog(issue", "_renderIgnoredFooter(container", "async _loadIgnoredPage("):
            assert name in bundle, f"{name} is not in the bundle — run www/build.sh"

    def test_every_list_has_its_ignored_issues(self):
        """A list missing from the table would show the ignored issues of all."""
        lists = set(re.findall(r"\['(issues-[a-z]+)', \w+\]", self._source("core.js"))) - {"issues-all"}
        table = dict(re.findall(r"'([a-z-]+)':\s+'(\w+_issue_list)'", self._source("ignores.js")))
        assert len(lists) == 9
        assert set(table) == lists | {"compliance-list"}
        assert set(table.values()) == set(ws.ISSUE_CATEGORY_MAP.values())

    def test_an_issue_is_named_by_its_ignore_key(self):
        """Two issues can share a haca_id: sent instead, it would ignore the wrong one."""
        source = self._source("ignores.js")
        assert "haca_id" not in source
        assert "ignore_key: issue.ignore_key" in source

    def test_each_translation_is_there_and_used(self):
        """`t(key, params)` is not seen by the check on the keys the panel uses."""
        sources = "".join(path.read_text(encoding="utf-8") for path in SRC.glob("*.js"))
        used = set(re.findall(r"""t\('ignore\.(\w+)'""", sources))
        for path in sorted((BASE / "locale").glob("*.json")):
            texts = json.loads(path.read_text(encoding="utf-8"))["panel"]["ignore"]
            assert set(texts) == used, path.name
            assert "{n}" in texts["days"] and "{date}" in texts["until"], path.name

    def test_the_page_points_at_settings_that_exist(self):
        config_tab = self._source("config_tab.js")
        assert '<div id="ignored-page"' in config_tab
        targets = re.findall(r"jump: '([#.])([\w-]+)'", self._source("ignores.js"))
        assert len(targets) == 6
        for kind, name in targets:
            attribute = "id" if kind == "#" else "class"
            assert f'{attribute}="{name}"' in config_tab, name

    def test_the_old_buttons_are_gone(self):
        issues = self._source("issues.js")
        assert "entity-ignore-btn" not in issues and "noisy-ignore-btn" not in issues
        assert issues.count('class="ignore-btn"') == 1
