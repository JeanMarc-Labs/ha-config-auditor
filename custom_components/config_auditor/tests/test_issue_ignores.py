"""Ignoring one precise issue, with an optional reason and end date (#75).

An ignored issue is still computed, but every surface that reads the issue
lists must stop seeing it: the counts, the score, the sensors, Repairs, the
notifications, the MCP tools. The first half pins the parts (what identifies an
issue, the dates, the storage, the sorting). The second runs the integration
in a real Home Assistant, on a real configuration, from the click to Repairs
and across a restart.

    pytest custom_components/config_auditor/tests/test_issue_ignores.py -v
"""
from __future__ import annotations

import contextlib
import inspect
import json
import sys
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from homeassistant.util import dt as dt_util

from custom_components.config_auditor import issue_lists
from custom_components.config_auditor import websocket as ws
from custom_components.config_auditor.const import DOMAIN, STORAGE_KEY_IGNORES
from custom_components.config_auditor.issue_ignores import (
    IssueIgnores,
    _key_of,
    find_issue,
    parse_until,
)
from custom_components.config_auditor.tests.conftest import (
    MockEntityRegistry,
    MockHass,
    MockRegistryEntry,
)
from custom_components.config_auditor.tests.test_never_triggered_traces import _running_hass
from custom_components.config_auditor.tests.test_partial_scans import _issue, _Panel


def _ignores(*issues: dict, hass=None, **record) -> IssueIgnores:
    """An `IssueIgnores` that already ignores these issues, without storage."""
    ignores = IssueIgnores(hass or MockHass())
    registry = ignores._entity_registry()
    ignores._records = {_key_of(issue, registry): {"reason": None, "until": None, **record} for issue in issues}
    ignores._loaded = True
    ignores._store = SimpleNamespace(async_save=AsyncMock(), async_load=AsyncMock(return_value=None))
    return ignores


# ═══════════════════════════════════════════════════════════════════════════
# What identifies an issue
# ═══════════════════════════════════════════════════════════════════════════

class TestTheKey:
    def test_renaming_the_automation_keeps_it(self):
        issue = _issue("automation.old", "unknown_service", location="action[0]", service="light.nope")
        before = _key_of(issue, MockEntityRegistry([MockRegistryEntry("automation.old", unique_id="17")]))
        after = _key_of({**issue, "entity_id": "automation.new", "alias": "New name"},
                        MockEntityRegistry([MockRegistryEntry("automation.new", unique_id="17")]))
        assert before == after

    def test_two_automations_do_not_share_it(self):
        registry = MockEntityRegistry([
            MockRegistryEntry("automation.a", unique_id="1"), MockRegistryEntry("automation.b", unique_id="2"),
        ])
        assert _key_of(_issue("automation.a", "no_alias"), registry) != _key_of(_issue("automation.b", "no_alias"), registry)

    @pytest.mark.parametrize("registry", [None, MockEntityRegistry()])
    def test_without_a_unique_id_the_entity_id_names_the_object(self, registry):
        zombie = _issue("sensor.gone", "zombie_entity")
        assert _key_of(zombie, registry) == _key_of(dict(zombie), registry)
        assert _key_of(zombie, registry) != _key_of(_issue("sensor.other", "zombie_entity"), registry)

    @pytest.mark.parametrize("field, issue_type", [
        ("area_id", "unknown_area_reference"),
        ("floor_id", "unknown_floor_reference"),
        ("label_id", "unknown_label_reference"),
        ("device_id", "broken_device_reference"),
    ])
    def test_two_findings_that_share_a_haca_id_have_their_own(self, field, issue_type):
        """Two unknown areas in one target, two dead devices in one automation:
        ignoring the first must not silence the second."""
        one, two = (_issue("automation.a", issue_type, location="action[0].target", **{field: v}) for v in ("x", "y"))
        issue_lists.tag_haca_ids([one, two], "AUTO")
        assert one["haca_id"] == two["haca_id"]
        assert _key_of(one, None) != _key_of(two, None)

    def test_moving_a_card_keeps_it_and_another_dashboard_does_not(self):
        issue = _issue("light.gone", "dashboard_missing_entity", location="v0.c1", dashboard_url="/home/0")
        assert _key_of(issue, None) == _key_of({**issue, "location": "v0.c4"}, None)
        assert _key_of(issue, None) != _key_of({**issue, "dashboard_url": "/garden/0"}, None)

    @pytest.mark.asyncio
    async def test_the_missing_description_survives_a_new_alias(self):
        """Its `entity_id` is built on the alias, so the YAML id names it."""
        from custom_components.config_auditor.compliance_analyzer import ComplianceAnalyzer

        analyzer = ComplianceAnalyzer(MockHass())
        for alias in ("Kitchen", "Cuisine"):
            analyzer._add_issue(
                issue_id="x", issue_type="compliance_automation_no_description", severity="low",
                entity_id=f"automation.{alias}", message_key="automation_no_description",
                message_params={"alias": alias}, alias=alias, object_id="17",
            )
        first, second = analyzer._issues
        assert _key_of(first, None) == _key_of(second, None)


class TestTheEndDate:
    def test_none_and_empty_have_no_end(self):
        assert parse_until(None) is None
        assert parse_until("") is None

    def test_a_date_includes_that_day(self):
        end = dt_util.as_local(parse_until("2027-01-15"))
        assert (end.date().isoformat(), end.hour, end.minute) == ("2027-01-16", 0, 0)

    def test_a_date_and_time_is_that_instant(self):
        assert parse_until("2027-01-15T10:00:00+02:00").isoformat() == "2027-01-15T08:00:00+00:00"

    @pytest.mark.parametrize("value", ["tomorrow", "2027-13-45", "15/01/2027"])
    def test_anything_else_is_refused(self, value):
        with pytest.raises(ValueError):
            parse_until(value)


# ═══════════════════════════════════════════════════════════════════════════
# Sorting the lists
# ═══════════════════════════════════════════════════════════════════════════

SERVICE = _issue("automation.a1", "unknown_service", "high", location="action[0]", service="light.nope")
ALIAS = _issue("automation.a1", "no_alias", "low")
GONE = _issue("sensor.gone", "zombie_entity", "high")


class TestSetAside:
    def test_the_ignored_issue_leaves_its_list_with_the_reason(self):
        ignores = _ignores(SERVICE, reason="spare part ordered", until="2099-01-01T00:00:00+00:00")
        data = {"automation_issue_list": [dict(SERVICE), dict(ALIAS)]}
        ignores.set_aside(data)

        assert [i["type"] for i in data["automation_issue_list"]] == ["no_alias"]
        [ignored] = data["ignored_issues"]
        assert ignored["type"] == "unknown_service"
        assert ignored["issue_list"] == "automation_issue_list"
        assert ignored["ignore_reason"] == "spare part ordered"
        assert ignored["ignore_until"] == "2099-01-01T00:00:00+00:00"

    def test_doing_it_twice_changes_nothing(self):
        ignores = _ignores(SERVICE)
        data = {"automation_issue_list": [dict(SERVICE), dict(ALIAS)]}
        ignores.set_aside(data)
        once = json.loads(json.dumps(data))
        ignores.set_aside(data, rebuilt=())
        assert data == once

    def test_an_issue_brought_back_is_as_it_was(self):
        ignores = _ignores(SERVICE)
        data = {"automation_issue_list": [dict(SERVICE)]}
        ignores.set_aside(data)
        ignores._records.clear()
        ignores.set_aside(data, rebuilt=())

        [issue] = data["automation_issue_list"]
        assert {k: v for k, v in issue.items() if k != "ignore_key"} == SERVICE
        assert data["ignored_issues"] == []

    def test_a_rebuilt_list_drops_what_it_had_set_aside(self):
        """The scan no longer finds it: solved, so it must not come back."""
        ignores = _ignores(SERVICE, GONE)
        data = {"automation_issue_list": [dict(SERVICE)], "entity_issue_list": [dict(GONE)]}
        ignores.set_aside(data)
        data["automation_issue_list"] = []
        ignores.set_aside(data, rebuilt=["automation_issue_list"])

        assert [i["type"] for i in data["ignored_issues"]] == ["zombie_entity"]
        assert data["automation_issue_list"] == data["entity_issue_list"] == []

    def test_a_rename_between_two_scans_does_not_bring_it_back(self):
        """The stored issue still names the old entity_id, which the registry
        no longer knows: its key must not be worked out again."""
        hass = MockHass()
        hass.add_registry_entry(MockRegistryEntry("automation.a1", unique_id="17"))
        ignores = _ignores(SERVICE, hass=hass)
        data = {"automation_issue_list": [dict(SERVICE)]}
        ignores.set_aside(data)
        hass._entity_registry._entries.clear()
        ignores.set_aside(data, rebuilt=())
        assert len(data["ignored_issues"]) == 1

    def test_the_score_and_counts_are_those_without_the_issue(self):
        size = {"total_entities": 40, "total_automations": 10}
        with_ignore = {"automation_issue_list": [dict(SERVICE), dict(ALIAS)]}
        issue_lists.finish_lists(with_ignore, ignores=_ignores(SERVICE), **size)
        without = {"automation_issue_list": [dict(ALIAS)]}
        issue_lists.finish_lists(without, ignores=None, **size)

        for key in ("health_score", "automation_issues", "total_issues"):
            assert with_ignore[key] == without[key], key


class TestThePartialScans:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("service", ["scan_automations", "scan_entities"])
    async def test_neither_brings_an_ignored_issue_back(self, service):
        panel = _Panel()
        ignores = _ignores(SERVICE, GONE, hass=panel.hass)
        panel.hass.data[DOMAIN]["e1"]["issue_ignores"] = ignores
        panel.automation_analyzer.automation_issues = [dict(SERVICE), dict(ALIAS)]
        panel.entity_run([dict(GONE)])

        for click in ("scan_automations", "scan_entities", service):
            data = await panel.click(click)

        assert [i["type"] for i in data["automation_issue_list"]] == ["no_alias"]
        assert data["entity_issue_list"] == []
        assert sorted(i["type"] for i in data["ignored_issues"]) == ["unknown_service", "zombie_entity"]
        assert data["total_issues"] == 1


# ═══════════════════════════════════════════════════════════════════════════
# Storage
# ═══════════════════════════════════════════════════════════════════════════

class TestTheStorage:
    @pytest.mark.asyncio
    async def test_a_past_date_is_dropped_by_the_next_scan(self):
        past = (dt_util.utcnow() - timedelta(minutes=1)).isoformat()
        ignores = _ignores(SERVICE, until=past)
        data = {"automation_issue_list": [dict(SERVICE)]}

        ignores.set_aside(data)
        assert data["automation_issue_list"] == [], "it comes back with a scan, not between two"

        await ignores.async_prepare_scan()
        ignores.set_aside(data, rebuilt=())
        assert len(data["automation_issue_list"]) == 1
        ignores._store.async_save.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_a_date_to_come_and_no_date_are_kept(self):
        future = (dt_util.utcnow() + timedelta(days=7)).isoformat()
        for until in (future, None):
            ignores = _ignores(SERVICE, until=until)
            await ignores.async_prepare_scan()
            assert len(ignores._records) == 1

    @pytest.mark.asyncio
    async def test_a_storage_that_fails_does_not_stop_the_scan(self, caplog):
        ignores = IssueIgnores(MockHass())
        ignores._store = SimpleNamespace(async_load=AsyncMock(side_effect=OSError("disk")), async_save=AsyncMock())
        await ignores.async_prepare_scan()

        data = {"automation_issue_list": [dict(SERVICE)]}
        ignores.set_aside(data)
        assert len(data["automation_issue_list"]) == 1
        assert "Could not read the ignored issues" in caplog.text
        # And a choice made now must not replace the file that was not read.
        with pytest.raises(OSError):
            await ignores.async_ignore("automation_issue_list", data["automation_issue_list"][0])
        ignores._store.async_save.assert_not_awaited()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("stored", [None, [], {"ignores": []}, {"ignores": {"k": "text"}}])
    async def test_an_unexpected_content_ignores_nothing(self, stored):
        ignores = IssueIgnores(MockHass())
        ignores._store = SimpleNamespace(async_load=AsyncMock(return_value=stored), async_save=AsyncMock())
        await ignores.async_prepare_scan()
        assert ignores._records == {}


# ═══════════════════════════════════════════════════════════════════════════
# In a real Home Assistant
# ═══════════════════════════════════════════════════════════════════════════

AUTOMATIONS = """
- id: "17"
  alias: Kitchen
  description: Two unknown actions
  triggers:
    - trigger: event
      event_type: haca_test
  actions:
    - action: light.nope_one
    - action: light.nope_two
"""


def _unknown_services(data: dict) -> list[str]:
    return sorted(i["service"] for i in data["automation_issue_list"] if i["type"] == "unknown_service")


def _repairs(hass) -> list[str]:
    from homeassistant.helpers import issue_registry as ir

    return sorted(iid for (domain, iid), issue in ir.async_get(hass).issues.items()
                  if domain == DOMAIN and issue.active)


@contextlib.asynccontextmanager
async def _haca(tmp_path, options: dict | None = None):
    """H.A.C.A set up on a real configuration; what surrounds the scan is not."""
    import custom_components.config_auditor as integration
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.setup import async_setup_component
    from homeassistant.util.yaml import parse_yaml

    (tmp_path / "configuration.yaml").write_text("automation: !include automations.yaml\n", encoding="utf-8")
    (tmp_path / "automations.yaml").write_text(AUTOMATIONS, encoding="utf-8")

    async with _running_hass(tmp_path) as hass:
        assert await async_setup_component(hass, "automation", {"automation": parse_yaml(AUTOMATIONS)})
        notifications: list[dict] = []
        hass.services.async_register(
            "persistent_notification", "create", lambda call: notifications.append(dict(call.data)))
        entry = ConfigEntry(
            version=1, minor_version=4, domain=DOMAIN, title="H.A.C.A", data={}, source="user",
            unique_id=DOMAIN, entry_id="e1", discovery_keys={}, subentries_data=None,
            options={"startup_scan_enabled": False, "scan_interval": 60,
                     "event_monitoring_enabled": False, **(options or {})},
        )
        hass.config_entries._entries[entry.entry_id] = entry
        hass.config_entries.async_forward_entry_setups = AsyncMock()
        await hass.async_start()
        with (
            patch.object(integration, "async_register_panel", AsyncMock()),
            patch.object(integration, "async_unregister_panel", AsyncMock()),
            patch.object(integration, "async_register_websocket_handlers", MagicMock()),
            patch.object(integration, "async_setup_conversation", AsyncMock()),
        ):
            assert await integration.async_setup_entry(hass, entry)
            data = hass.data[DOMAIN]["e1"]

            async def scan() -> dict:
                await data["coordinator"].async_refresh()
                await hass.async_block_till_done()
                assert data["coordinator"].last_update_success, data["coordinator"].last_exception
                return data["coordinator"].data

            yield SimpleNamespace(hass=hass, entry=entry, data=data, scan=scan,
                                  coordinator=data["coordinator"], notifications=notifications)
            data["coordinator"].update_interval = None
            await data["coordinator"].async_shutdown()


async def _call(hass, handler, **msg) -> dict:
    """One WebSocket command, as the panel sends it: its result or its error."""
    connection = MagicMock()
    await inspect.unwrap(handler)(hass, connection, {"id": 1, **msg})
    await hass.async_block_till_done()
    if connection.send_error.called:
        return {"error": connection.send_error.call_args.args[1]}
    return connection.send_result.call_args.args[1]


def _key(data: dict, service: str) -> str:
    [key] = [i["ignore_key"] for i in data["automation_issue_list"] if i.get("service") == service]
    return key


class TestInHomeAssistant:
    @pytest.mark.asyncio
    async def test_every_surface_stops_seeing_it_at_once(self, tmp_path):
        from custom_components.config_auditor.mcp_server.tools_audit import _tool_get_issues

        async with _haca(tmp_path) as haca:
            await haca.scan()
            before = dict(await haca.scan())
            assert _unknown_services(before) == ["light.nope_one", "light.nope_two"]
            assert _repairs(haca.hass) == ["haca_automation.kitchen_unknown_service"]

            for service in ("light.nope_one", "light.nope_two"):
                result = await _call(haca.hass, ws.handle_ignore_issue,
                                     ignore_key=_key(haca.coordinator.data, service), reason="on order")

            data = haca.coordinator.data
            assert _unknown_services(data) == []
            assert result["ignored_count"] == 2
            assert result["total_issues"] == data["total_issues"] == before["total_issues"] - 2
            assert data["automation_issues"] == before["automation_issues"] - 2
            assert result["health_score"] == data["health_score"] > before["health_score"]
            assert _repairs(haca.hass) == []
            tool = await _tool_get_issues(haca.hass, {"type": "unknown_service"})
            assert (tool["total"], tool["ignored_by_user"]) == (0, 2)

            # The panel gets them apart, and only with their own category.
            answer = await _call(haca.hass, ws.handle_get_data)
            assert [i["ignore_reason"] for i in answer["ignored_issues"]] == ["on order"] * 2
            answer = await _call(haca.hass, ws.handle_get_data, category="entity")
            assert answer["ignored_issues"] == []

            # A full scan comes to the same result as the click.
            assert (await haca.scan())["total_issues"] == result["total_issues"]
            assert haca.coordinator.data["health_score"] == result["health_score"]

    @pytest.mark.asyncio
    async def test_it_survives_a_restart_and_a_rename(self, tmp_path):
        from homeassistant.helpers import entity_registry as er

        async with _haca(tmp_path) as haca:
            key = _key(await haca.scan(), "light.nope_one")
            await _call(haca.hass, ws.handle_ignore_issue, ignore_key=key, reason="on order")

        async with _haca(tmp_path) as haca:
            er.async_get(haca.hass).async_update_entity("automation.kitchen", new_entity_id="automation.cuisine")
            await haca.hass.async_block_till_done()
            data = await haca.scan()

            assert _unknown_services(data) == ["light.nope_two"]
            [ignored] = data["ignored_issues"]
            assert (ignored["ignore_key"], ignored["entity_id"]) == (key, "automation.cuisine")
            [listed] = (await _call(haca.hass, ws.handle_list_ignored))["ignored"]
            assert (listed["entity_id"], listed["reason"], listed["reported"]) == ("automation.cuisine", "on order", True)

    @pytest.mark.asyncio
    async def test_a_click_is_not_a_scan(self, tmp_path):
        """It must neither use up the baseline scan, after which Repairs and the
        notifications speak, nor announce a scan the panel's button waits for,
        nor put off the next scheduled one."""
        async with _haca(tmp_path) as haca:
            completed: list = []
            haca.hass.bus.async_listen("haca_scan_complete", lambda event: completed.append(event))
            data = await haca.scan()
            assert len(completed) == 1
            timer = haca.coordinator._unsub_refresh

            key = _key(data, "light.nope_one")
            await _call(haca.hass, ws.handle_ignore_issue, ignore_key=key)
            await _call(haca.hass, ws.handle_unignore_issue, ignore_key=key)

            assert _unknown_services(haca.coordinator.data) == ["light.nope_one", "light.nope_two"]
            assert _repairs(haca.hass) == [] and haca.notifications == []
            assert len(completed) == 1
            assert haca.coordinator._unsub_refresh is timer

            await haca.scan()
            assert _repairs(haca.hass) == ["haca_automation.kitchen_unknown_service"]
            assert len(completed) == 2

    @pytest.mark.asyncio
    async def test_a_purge_then_a_click_is_not_a_scan_either(self, tmp_path):
        """The orphan purge edits the last results too: were they replaced, the
        next click would pass for the second scan and Repairs would speak."""
        async with _haca(tmp_path) as haca:
            data = await haca.scan()
            data["recorder_orphans"] = [{"entity_id": "sensor.old", "est_mb": 1.0}]
            haca.hass.services.async_register("recorder", "purge_entities", lambda call: None)
            recorder = SimpleNamespace(async_add_executor_job=AsyncMock(return_value=({}, {})))
            with patch("homeassistant.helpers.recorder.get_instance", return_value=recorder):
                await _call(haca.hass, ws.handle_purge_recorder_orphans, entity_ids=["sensor.old"])
            assert haca.coordinator.data["recorder_orphans"] == []

            await _call(haca.hass, ws.handle_ignore_issue, ignore_key=_key(data, "light.nope_one"))
            assert _repairs(haca.hass) == []

    @pytest.mark.asyncio
    async def test_back_by_hand_is_silent_back_at_its_date_is_notified(self, tmp_path):
        async with _haca(tmp_path) as haca:
            await haca.scan()
            key = _key(await haca.scan(), "light.nope_one")

            await _call(haca.hass, ws.handle_ignore_issue, ignore_key=key)
            await _call(haca.hass, ws.handle_unignore_issue, ignore_key=key)
            await haca.scan()
            assert haca.notifications == []

            until = (dt_util.utcnow() + timedelta(days=7)).isoformat()
            await _call(haca.hass, ws.handle_ignore_issue, ignore_key=key, until=until)
            await haca.scan()
            assert _unknown_services(haca.coordinator.data) == ["light.nope_two"]
            haca.data["issue_ignores"]._records[key]["until"] = dt_util.utcnow().isoformat()
            await haca.scan()
            assert _unknown_services(haca.coordinator.data) == ["light.nope_one", "light.nope_two"]
            assert len(haca.notifications) == 1

    @pytest.mark.asyncio
    async def test_a_click_during_a_scan_is_not_undone_by_its_results(self, tmp_path):
        async with _haca(tmp_path) as haca:
            key = _key(await haca.scan(), "light.nope_one")
            history = haca.data["history_manager"]
            save = history.async_save_scan

            async def _click_meanwhile(result):
                # The lists are sorted by now, and not handed over yet.
                await _call_without_waiting(haca.hass, key)
                await save(result)

            async def _call_without_waiting(hass, ignore_key):
                await inspect.unwrap(ws.handle_ignore_issue)(hass, MagicMock(), {"id": 1, "ignore_key": ignore_key})

            with patch.object(history, "async_save_scan", _click_meanwhile):
                data = await haca.scan()
            assert _unknown_services(data) == ["light.nope_two"]
            assert data["automation_issues"] == len(data["automation_issue_list"])

    @pytest.mark.asyncio
    async def test_the_answers_when_something_is_wrong(self, tmp_path):
        async with _haca(tmp_path) as haca:
            key = _key(await haca.scan(), "light.nope_one")
            assert await _call(haca.hass, ws.handle_ignore_issue, ignore_key="nope") == {"error": "not_found"}
            for until in ("2020-01-01", "soon"):
                assert await _call(haca.hass, ws.handle_ignore_issue, ignore_key=key, until=until) == {"error": "invalid_until"}
            assert haca.coordinator.data["ignored_issues"] == []
            assert (await _call(haca.hass, ws.handle_unignore_issue, ignore_key=key))["removed"] is False

            # Again on an ignored issue: the new reason and date, one record.
            await _call(haca.hass, ws.handle_ignore_issue, ignore_key=key, reason="first")
            await _call(haca.hass, ws.handle_ignore_issue, ignore_key=key, reason="second", until="2099-01-01")
            [ignored] = haca.coordinator.data["ignored_issues"]
            assert ignored["ignore_reason"] == "second" and ignored["ignore_until"]
            assert find_issue(haca.coordinator.data, key)[0] == "automation_issue_list"

    @pytest.mark.asyncio
    async def test_a_solved_issue_stays_listed_as_no_longer_reported(self, tmp_path):
        async with _haca(tmp_path) as haca:
            key = _key(await haca.scan(), "light.nope_one")
            await _call(haca.hass, ws.handle_ignore_issue, ignore_key=key)
            haca.hass.services.async_register("light", "nope_one", lambda call: None)
            data = await haca.scan()

            assert data["ignored_issues"] == []
            [listed] = (await _call(haca.hass, ws.handle_list_ignored))["ignored"]
            assert (listed["reported"], listed["type"]) == (False, "unknown_service")
            assert (await _call(haca.hass, ws.handle_unignore_issue, ignore_key=key))["removed"] is True

    @pytest.mark.asyncio
    async def test_removing_the_integration_removes_the_file(self, tmp_path):
        import custom_components.config_auditor as integration

        async with _haca(tmp_path) as haca:
            await _call(haca.hass, ws.handle_ignore_issue, ignore_key=_key(await haca.scan(), "light.nope_one"))
            stored = tmp_path / ".storage" / STORAGE_KEY_IGNORES
            assert stored.exists()
            await integration.async_remove_entry(haca.hass, haca.entry)
            assert not stored.exists()


class TestTheCommands:
    @pytest.mark.parametrize("handler", [
        "handle_ignore_issue", "handle_unignore_issue", "handle_list_ignored", "handle_list_ignore_sources",
    ])
    def test_each_is_registered(self, handler):
        hass = MagicMock()
        with patch.object(ws.websocket_api, "async_register_command") as register:
            ws.async_register_websocket_handlers(hass)
        assert getattr(ws, handler) in [call.args[1] for call in register.call_args_list]

    def test_a_long_reason_is_refused(self):
        import voluptuous as vol

        schema = ws.handle_ignore_issue._ws_schema
        message = {"id": 1, "type": "haca/ignore_issue", "ignore_key": "k"}
        assert schema({**message, "reason": "x" * 500})
        with pytest.raises(vol.Invalid):
            schema({**message, "reason": "x" * 501})
