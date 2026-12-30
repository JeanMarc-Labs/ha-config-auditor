"""Leaving a whole area or a whole floor out of the audit.

A `haca_ignore` label on an area covers what Home Assistant shows in that area:
its devices' entities, and the entities placed there one by one. Automations,
scripts and scenes stay audited, because where one is filed says nothing about
what it drives; a `haca_ignore_<type>` label names the check it turns off, so
it covers them too. Home Assistant puts no label on a floor: the floors left
out are an option, ticked in the Configuration tab.

The registries are Home Assistant's own, not mocks: which area an entity is in
is their rule, and the one these tests hold H.A.C.A to.

    pytest custom_components/config_auditor/tests/test_ignore_areas.py -v
"""
from __future__ import annotations

import contextlib
import re
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from homeassistant.config_entries import ConfigEntry
from homeassistant.helpers import (
    area_registry as ar,
    device_registry as dr,
    entity_registry as er,
    floor_registry as fr,
)

from custom_components.config_auditor import websocket as ws
from custom_components.config_auditor.const import DOMAIN
from custom_components.config_auditor.tests.conftest import panel_bundle_path
from custom_components.config_auditor.tests.test_issue_ignores import (
    _call,
    _haca,
    _repairs,
    _unknown_services,
)
from custom_components.config_auditor.tests.test_never_triggered_traces import _create_labels, _running_hass
from custom_components.config_auditor.translation_utils import (
    async_get_haca_ignored_entity_ids,
    async_get_haca_ignored_rules,
    list_ignore_sources,
)

SRC = Path(__file__).parent.parent / "www" / "src"


def _entry(hass, domain: str, options: dict | None = None) -> ConfigEntry:
    entry = ConfigEntry(
        version=1, minor_version=1, domain=domain, title=domain, data={}, source="user",
        unique_id=domain, entry_id=domain, discovery_keys={}, subentries_data=None, options=options or {},
    )
    hass.config_entries._entries[entry.entry_id] = entry
    return entry


@contextlib.asynccontextmanager
async def _house(tmp_path, floors=None):
    """Garage and kitchen on the ground floor, a bedroom upstairs.

    In the garage: a heater whose power sensor was moved to the kitchen, a Hue
    bridge with its scene, a lamp without a device, and an automation, a script
    and a scene filed there.
    """
    async with _running_hass(tmp_path) as hass:
        _entry(hass, "test")
        _entry(hass, DOMAIN, {} if floors is None else {"haca_ignore_floors": floors})
        floor_reg, areas = fr.async_get(hass), ar.async_get(hass)
        devices, entities = dr.async_get(hass), er.async_get(hass)
        ground, upstairs = floor_reg.async_create("Ground"), floor_reg.async_create("Upstairs")
        for name, floor in (("Garage", ground), ("Kitchen", ground), ("Bedroom", upstairs)):
            areas.async_create(name, floor_id=floor.floor_id)

        def device(name: str, area_id: str) -> str:
            created = devices.async_get_or_create(config_entry_id="test", identifiers={("test", name)}, name=name)
            devices.async_update_device(created.id, area_id=area_id)
            return created.id

        def entity(entity_id: str, device_id: str | None = None, area_id: str | None = None) -> None:
            domain, name = entity_id.split(".")
            # Named: Home Assistant 2026.12 refuses an area to a device's unnamed entity.
            created = entities.async_get_or_create(
                domain, "test", entity_id, device_id=device_id, suggested_object_id=name, original_name=name)
            assert created.entity_id == entity_id
            entities.async_update_entity(entity_id, area_id=area_id)

        heater, hue = device("Heater", "garage"), device("Hue", "garage")
        entity("switch.heater", heater)
        entity("sensor.heater_power", heater, "kitchen")
        entity("scene.hue_relax", hue)
        entity("light.workbench", area_id="garage")
        entity("automation.close_all", area_id="garage")
        entity("script.close_all", area_id="garage")
        entity("scene.leaving", area_id="garage")
        entity("light.kitchen", area_id="kitchen")
        entity("light.bed", area_id="bedroom")
        entity("light.nowhere")
        yield SimpleNamespace(hass=hass, floors=floor_reg, areas=areas, devices=devices, entities=entities)


GARAGE = {"area.garage", "switch.heater", "scene.hue_relax", "light.workbench"}
GARAGE_LOGIC = {"automation.close_all", "script.close_all", "scene.leaving"}
KITCHEN = {"area.kitchen", "sensor.heater_power", "light.kitchen"}


def _listed(hass) -> list[tuple]:
    return [(s["kind"], s["id"], s["name"], s["checks"], s["entity_count"]) for s in list_ignore_sources(hass)]


class TestAnArea:
    @pytest.mark.asyncio
    async def test_the_label_covers_what_is_in_it_but_not_its_logic(self, tmp_path):
        async with _house(tmp_path) as house:
            house.areas.async_update("garage", labels={"haca_ignore", "outdoor"})
            assert set(await async_get_haca_ignored_entity_ids(house.hass)) == GARAGE
            assert await async_get_haca_ignored_rules(house.hass) == {}
            # The area itself is not counted among its entities.
            assert _listed(house.hass) == [("area", "garage", "Garage", ["*"], 3)]

    @pytest.mark.asyncio
    async def test_an_entity_follows_its_own_area_rather_than_its_devices(self, tmp_path):
        async with _house(tmp_path) as house:
            house.areas.async_update("kitchen", labels={"haca_ignore"})
            assert set(await async_get_haca_ignored_entity_ids(house.hass)) == KITCHEN

    @pytest.mark.asyncio
    async def test_a_label_that_names_a_check_covers_the_logic_too(self, tmp_path):
        async with _house(tmp_path) as house:
            house.areas.async_update("garage", labels={"haca_ignore_never_triggered"})
            assert set(await async_get_haca_ignored_entity_ids(house.hass)) == set()
            assert await async_get_haca_ignored_rules(house.hass) == dict.fromkeys(
                GARAGE | GARAGE_LOGIC, frozenset({"never_triggered"}))

    @pytest.mark.asyncio
    async def test_both_labels_are_listed_apart_as_they_do_not_cover_the_same(self, tmp_path):
        async with _house(tmp_path) as house:
            house.areas.async_update("garage", labels={"haca_ignore", "haca_ignore_never_triggered"})
            assert set(await async_get_haca_ignored_entity_ids(house.hass)) == GARAGE
            assert set(await async_get_haca_ignored_rules(house.hass)) == GARAGE | GARAGE_LOGIC
            assert _listed(house.hass) == [
                ("area", "garage", "Garage", ["*"], 3),
                ("area", "garage", "Garage", ["never_triggered"], 6),
            ]

    @pytest.mark.asyncio
    async def test_an_automation_can_still_be_left_out_by_its_own_label(self, tmp_path):
        async with _house(tmp_path) as house:
            house.areas.async_update("garage", labels={"haca_ignore"})
            house.entities.async_update_entity(
                "automation.close_all", labels=_create_labels(house.hass, "haca_ignore"))
            ignored = await async_get_haca_ignored_entity_ids(house.hass)
            assert set(ignored) == GARAGE | {"automation.close_all"}

    @pytest.mark.asyncio
    async def test_the_areas_unreadable_leave_the_other_labels_working(self, tmp_path, caplog):
        async with _house(tmp_path) as house:
            house.entities.async_update_entity(
                "light.bed", labels=_create_labels(house.hass, "haca_ignore", "haca_ignore_stale_entity"))
            with patch.object(ar, "async_get", side_effect=RuntimeError("no areas")):
                assert set(await async_get_haca_ignored_entity_ids(house.hass)) == {"light.bed"}
                assert await async_get_haca_ignored_rules(house.hass) == {"light.bed": frozenset({"stale_entity"})}
                # The page says it could not read them, rather than show too little.
                with pytest.raises(RuntimeError):
                    list_ignore_sources(house.hass)
            assert caplog.text.count("no areas") == 2


class TestAFloor:
    @pytest.mark.asyncio
    async def test_it_covers_each_of_its_areas_but_not_their_logic(self, tmp_path):
        async with _house(tmp_path, floors=["ground"]) as house:
            assert set(await async_get_haca_ignored_entity_ids(house.hass)) == GARAGE | KITCHEN
            assert await async_get_haca_ignored_rules(house.hass) == {}
            assert _listed(house.hass) == [("floor", "ground", "Ground", ["*"], 5)]

    @pytest.mark.asyncio
    async def test_an_area_moved_to_it_later_is_covered(self, tmp_path):
        async with _house(tmp_path, floors=["upstairs"]) as house:
            assert set(await async_get_haca_ignored_entity_ids(house.hass)) == {"area.bedroom", "light.bed"}
            house.areas.async_update("kitchen", floor_id="upstairs")
            assert set(await async_get_haca_ignored_entity_ids(house.hass)) == {
                "area.bedroom", "light.bed", *KITCHEN,
            }

    @pytest.mark.asyncio
    @pytest.mark.parametrize("floors", [[], ["deleted"], None, "ground", [None, 3]])
    async def test_nothing_ticked_or_nothing_usable_leaves_nothing_out(self, tmp_path, floors):
        async with _house(tmp_path, floors=floors) as house:
            assert set(await async_get_haca_ignored_entity_ids(house.hass)) == set()
            assert _listed(house.hass) == []


def _garage_issues(data: dict) -> set[tuple[str, str]]:
    return {
        (i["entity_id"], i["type"])
        for key in ("entity_issue_list", "compliance_issue_list")
        for i in data[key] if i.get("entity_id") in ("sensor.garage", "area.garage")
    }


class TestInHomeAssistant:
    @pytest.mark.asyncio
    async def test_a_label_on_an_area_then_a_ticked_floor(self, tmp_path):
        async with _haca(tmp_path) as haca:
            hass = haca.hass
            floor = fr.async_get(hass).async_create("Ground")
            areas, entities = ar.async_get(hass), er.async_get(hass)
            areas.async_create("Garage", floor_id=floor.floor_id)
            entities.async_get_or_create("sensor", "test", "g", suggested_object_id="garage")
            entities.async_update_entity("sensor.garage", area_id="garage")
            entities.async_update_entity("automation.kitchen", area_id="garage")
            hass.states.async_set("sensor.garage", "unavailable")

            before = _garage_issues(await haca.scan())
            assert ("area.garage", "compliance_area_no_icon") in before
            assert any(entity_id == "sensor.garage" for entity_id, _type in before)

            # The label: the area and its sensor go, the automation filed there stays.
            areas.async_update("garage", labels={"haca_ignore"})
            data = await haca.scan()
            assert _garage_issues(data) == set()
            assert _unknown_services(data) == ["light.nope_one", "light.nope_two"]
            assert _repairs(hass) == ["haca_automation.kitchen_unknown_service"]

            # A check named by the label goes for the automation too, and only that one.
            areas.async_update("garage", labels={"haca_ignore_unknown_service"})
            data = await haca.scan()
            assert _garage_issues(data) == before
            assert _unknown_services(data) == [] and _repairs(hass) == []

            # The area's own issue has a type like the others.
            areas.async_update("garage", labels={"haca_ignore_compliance_area_no_icon"})
            assert _garage_issues(await haca.scan()) == before - {("area.garage", "compliance_area_no_icon")}

            # The floor, saved the way the panel does it.
            areas.async_update("garage", labels=set())
            assert _garage_issues(await haca.scan()) == before
            saved = await _call(hass, ws.handle_save_options, options={"haca_ignore_floors": ["ground"]})
            assert saved["success"] and haca.entry.options["haca_ignore_floors"] == ["ground"]
            data = await haca.scan()
            assert _garage_issues(data) == set()
            assert _unknown_services(data) == ["light.nope_one", "light.nope_two"]
            listed = await _call(hass, ws.handle_list_ignore_sources)
            assert (listed["failed"], listed["labels"]) == ([], [])
            assert listed["floors"] == [
                {"kind": "floor", "id": "ground", "name": "Ground", "checks": ["*"], "entity_count": 1},
            ]


class TestThePanel:
    @staticmethod
    def _source(name: str) -> str:
        return (SRC / name).read_text(encoding="utf-8")

    def test_the_bundle_has_the_floors(self):
        bundle = panel_bundle_path().read_text(encoding="utf-8")
        assert 'id="cfg-ignore-floors"' in bundle and "config/floor_registry/list" in bundle, "run www/build.sh"

    def test_floors_that_could_not_be_read_are_not_saved_as_none_ticked(self):
        """Saving any other setting would otherwise forget the floors left out."""
        source = self._source("config_tab.js")
        assert re.search(r"id=\"cfg-ignore-floors\"[^\n]*\$\{floors \? ' data-loaded' : ''\}", source)
        assert "q('#cfg-ignore-floors[data-loaded]')" in source
        # Written once in the form's reader, behind that check, and once in the defaults.
        assert source.count("haca_ignore_floors:") == 2

    def test_every_kind_of_source_has_its_row(self):
        source = self._source("ignores.js")
        for kind in ("device", "area", "floor"):
            assert re.search(rf"{kind}: '/config/", source), kind
