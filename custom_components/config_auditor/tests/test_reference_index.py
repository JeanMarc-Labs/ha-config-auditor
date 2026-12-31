"""The index of what uses what, and the X-ray commands that read it.

`reference_index` answers three questions about any object: who uses it, what
it reaches, and what breaks if it goes. A wrong answer to the last one is a
lamp removed on H.A.C.A's word, so the rules are pinned here one by one:

- what names an object breaks, only probably when it is read in a template;
- what reaches it through a room, a label or a group works on without it,
  unless nothing is left behind the target;
- a source that fails is named, and costs the others nothing;
- the building runs in a worker thread and never sees `hass`.

What a target reaches is Home Assistant's rule, not ours: its own resolver is
the oracle, on its own registries.

    pytest custom_components/config_auditor/tests/test_reference_index.py -v
"""
from __future__ import annotations

import ast
import contextlib
import inspect
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from homeassistant.const import EntityCategory
from homeassistant.helpers import (
    area_registry as ar,
    device_registry as dr,
    entity_registry as er,
    floor_registry as fr,
)

from custom_components.config_auditor import reference_index as ri, websocket as ws
from custom_components.config_auditor.const import DOMAIN
from custom_components.config_auditor.dashboard_analyzer import DashboardAnalyzer
from custom_components.config_auditor.entity_analyzer import EntityAnalyzer
from custom_components.config_auditor.tests.conftest import MockHass, MockState
from custom_components.config_auditor.tests.test_ignore_areas import _entry
from custom_components.config_auditor.tests.test_issue_ignores import _call, _haca
from custom_components.config_auditor.tests.test_never_triggered_traces import _create_labels, _running_hass
from custom_components.config_auditor.tests.test_reference_walk import _entity_analyzer, _TrapHass
from custom_components.config_auditor.xray import XRay


# ═══════════════════════════════════════════════════════════════════════════
# A house written by hand
# ═══════════════════════════════════════════════════════════════════════════

def _area(key: str, floor: str | None = None, **extra) -> SimpleNamespace:
    return SimpleNamespace(id=key, name=key.title(), floor_id=floor, labels=set(), icon=None, **extra)


def _device(key: str, area: str | None = None, **extra) -> SimpleNamespace:
    return SimpleNamespace(**{
        "id": key, "name": key.title(), "name_by_user": None, "area_id": area, "labels": set(),
        "disabled_by": None, "entry_type": None, **extra,
    })


def _registered(entity_id: str, device: str | None = None, **extra) -> SimpleNamespace:
    return SimpleNamespace(**{
        "entity_id": entity_id, "id": f"uuid-{entity_id}", "unique_id": entity_id.partition(".")[2],
        "name": None, "original_name": None, "device_id": device, "area_id": None, "labels": set(),
        "disabled_by": None, "hidden_by": None, "entity_category": None, **extra,
    })


def _group(entity_id: str, *members: str) -> MockState:
    return MockState(entity_id, "on", {"entity_id": list(members)})


def _index(
    *, automations=None, scripts=None, scenes=None, states=(), entities=(), devices=(), areas=(),
    floors=(), labels=(), dashboards=(), panels=None,
) -> ri.ReferenceIndex:
    """The index of these, every id in `entities` having a state of its own."""
    automations, scripts = automations or {}, scripts or {}
    walk = EntityAnalyzer.__new__(EntityAnalyzer)._walk_config
    data = {
        "states": [*states, *(MockState(e.entity_id) for e in entities if e.disabled_by is None)],
        "entities": entities, "devices": devices, "areas": areas, "floors": floors, "labels": labels,
        "automations": automations, "scripts": scripts, "scenes": scenes or {},
        "references": {key: walk(config) for key, config in {**automations, **scripts}.items()},
        "dashboards": dashboards, "panels": panels or {},
    }
    index = ri.build_index(data)
    assert index.sources_failed == []
    return index


def _call_service(service: str, **target) -> dict:
    return {"action": service, "target": target}


def _edges(index: ri.ReferenceIndex, source: str) -> set[tuple]:
    return {(e.target, e.kind, e.strength) for e in index.edges() if e.source == source}


def _ids(uses: list[ri.Use]) -> list[str]:
    return [use.node_id for use in uses]


def _impact(index: ri.ReferenceIndex, key: str) -> tuple[dict[str, str], set[str]]:
    """What breaks, and how surely; what works on."""
    impact = index.impact_if_removed(key)
    return (
        {use.node_id: "probable" if use.strength == ri.TEMPLATE else "sure" for use in impact.breaks},
        set(_ids(impact.goes_on)),
    )


SALON = {
    "areas": [_area("salon", "ground"), _area("office", "ground")],
    "floors": [SimpleNamespace(floor_id="ground", name="Ground", level=0, icon=None)],
    "devices": [_device("lamp", "salon"), _device("ceiling", "salon"), _device("desk", "office")],
    "entities": [
        _registered("light.lamp", "lamp"), _registered("light.ceiling", "ceiling"),
        _registered("light.desk", "desk"), _registered("sensor.lamp_power", "lamp"),
    ],
}


# ═══════════════════════════════════════════════════════════════════════════
# Each kind of link
# ═══════════════════════════════════════════════════════════════════════════

class TestWhatAnAutomationRefersTo:
    def test_an_entity_named(self):
        index = _index(**SALON, automations={"automation.a": {
            "triggers": [{"trigger": "state", "entity_id": "light.lamp"}]}})
        assert _edges(index, "automation.a") == {("light.lamp", ri.USES, ri.STRONG)}

    def test_an_entity_in_a_template_is_only_probable(self):
        index = _index(**SALON, automations={"automation.a": {
            "conditions": ["{{ states('sensor.lamp_power') | float > 5 }}"]}})
        assert _edges(index, "automation.a") == {("sensor.lamp_power", ri.USES, ri.TEMPLATE)}

    @pytest.mark.parametrize("config", [
        {"use_blueprint": {"path": "me/x.yaml", "input": {"sensor": "light.lamp"}}},
        {"use_blueprint": {"path": "me/x.yaml", "input": {"sensors": ["light.lamp"]}}},
        {"triggers": [{"trigger": "time", "at": "light.lamp"}]},
        {"variables": {"lamp": "light.lamp"}},
        {"actions": [{"action": "scene.apply", "data": {"entities": {"light.lamp": {"state": "on"}}}}]},
        # How the interface writes the entity of a device trigger.
        {"triggers": [{"trigger": "device", "domain": "light", "entity_id": "uuid-light.lamp"}]},
    ])
    def test_an_entity_named_under_another_key(self, config):
        index = _index(**SALON, automations={"automation.a": config})
        assert ("light.lamp", ri.USES, ri.STRONG) in _edges(index, "automation.a")

    def test_a_device_named_in_a_blueprint_input(self):
        index = _index(**SALON, automations={"automation.a": {
            "use_blueprint": {"path": "me/remote.yaml", "input": {"remote": "desk"}}}})
        assert ("device:desk", ri.TARGETS, ri.STRONG) in _edges(index, "automation.a")

    def test_what_is_only_written_for_people_is_no_reference(self):
        index = _index(**SALON, automations={"automation.a": {
            "alias": "light.lamp", "description": "Replaces light.ceiling",
            "actions": [{"alias": "Then light.desk", "delay": 5}]}})
        assert _edges(index, "automation.a") == set()

    def test_a_service_is_no_entity(self):
        """`notify.phone` can be both since notify entities exist."""
        index = _index(entities=[_registered("notify.phone")], automations={"automation.a": {
            "actions": [{"action": "notify.phone", "data": {"message": "hello"}}]}})
        assert _edges(index, "automation.a") == set()

    def test_a_script_called(self):
        index = _index(
            entities=[_registered("script.renamed", unique_id="siren"), _registered("script.other")],
            scripts={"script.renamed": {"sequence": []}, "script.other": {"sequence": []}},
            automations={"automation.a": {"actions": [
                # The service keeps the key of the script when its entity is renamed.
                {"action": "script.siren"},
                {"choose": [{"conditions": [], "sequence": [{"service": "script.other"}]}]},
                {"action": "script.deleted"},
                {"action": "script.turn_on", "target": {"entity_id": "script.other"}},
            ]}},
        )
        assert _edges(index, "automation.a") == {
            ("script.renamed", ri.CALLS, ri.STRONG),
            ("script.other", ri.CALLS, ri.STRONG),
            ("script.other", ri.USES, ri.STRONG),
            ("script.deleted", ri.CALLS, ri.STRONG),
        }
        assert index.get("script.deleted").missing
        assert not index.get("script.renamed").missing

    def test_a_blueprint(self):
        config = {"use_blueprint": {"path": "me/motion.yaml"}}
        index = _index(automations={"automation.a": config}, scripts={"script.s": config})
        assert _edges(index, "automation.a") == {
            ("blueprint:automation/me/motion.yaml", ri.FROM_BLUEPRINT, ri.STRONG)}
        assert _edges(index, "script.s") == {
            ("blueprint:script/me/motion.yaml", ri.FROM_BLUEPRINT, ri.STRONG)}
        assert index.get("blueprint:automation/me/motion.yaml").name == "motion.yaml"

    def test_a_room_and_the_entities_it_stands_for(self):
        index = _index(**SALON, automations={"automation.a": {
            "actions": [_call_service("light.turn_on", area_id="salon")]}})
        assert _edges(index, "automation.a") == {
            ("area:salon", ri.TARGETS, ri.STRONG),
            ("light.lamp", ri.TARGETS, ri.EXPANDED),
            ("light.ceiling", ri.TARGETS, ri.EXPANDED),
        }
        [use] = index.who_uses("light.lamp")
        assert use.via == "area:salon"

    def test_a_floor(self):
        index = _index(**SALON, automations={"automation.a": {
            "actions": [_call_service("light.turn_off", floor_id=["ground"])]}})
        assert _edges(index, "automation.a") == {
            ("floor:ground", ri.TARGETS, ri.STRONG),
            ("light.lamp", ri.TARGETS, ri.EXPANDED),
            ("light.ceiling", ri.TARGETS, ri.EXPANDED),
            ("light.desk", ri.TARGETS, ri.EXPANDED),
        }

    def test_a_trigger_on_a_remote_does_not_use_its_entities(self):
        index = _index(
            devices=[_device("remote")], entities=[_registered("sensor.remote_action", "remote")],
            automations={"automation.a": {"triggers": [
                {"trigger": "device", "device_id": "remote", "domain": "zha", "type": "press"}]}},
        )
        assert _edges(index, "automation.a") == {("device:remote", ri.TARGETS, ri.STRONG)}

    @pytest.mark.parametrize("value", ["{{ area_id('light.lamp') }}", "all", "none", ""])
    def test_a_target_that_names_nothing_fixed(self, value):
        index = _index(**SALON, automations={"automation.a": {
            "actions": [_call_service("light.turn_on", area_id=value)]}})
        assert not [e for e in index.edges() if e.source == "automation.a" and e.kind == ri.TARGETS]

    def test_a_former_device_id_reaches_the_devices_it_became(self):
        """2026.9 makes one device per integration; the automation has the old id."""
        index = _index(
            devices=[_device("new1", composite_device_id="old"), _device("new2", composite_device_id="old")],
            entities=[_registered("light.one", "new1"), _registered("light.two", "new2")],
            automations={"automation.a": {"actions": [_call_service("light.turn_on", device_id="old")]}},
        )
        assert _edges(index, "automation.a") == {
            ("device:new1", ri.TARGETS, ri.STRONG), ("device:new2", ri.TARGETS, ri.STRONG),
            ("light.one", ri.TARGETS, ri.EXPANDED), ("light.two", ri.TARGETS, ri.EXPANDED),
        }
        assert index.get("device:old") is None


class TestTheOtherLinks:
    def test_a_scene_uses_its_entities(self):
        index = _index(**SALON, scenes={"scene.film": {
            "name": "Film", "entities": {"light.lamp": "off", "light.gone": {"state": "on"}}}})
        assert _edges(index, "scene.film") == {
            ("light.lamp", ri.USES, ri.STRONG), ("light.gone", ri.USES, ri.STRONG)}
        assert index.get("scene.film").type == ri.SCENE
        assert index.get("light.gone").missing

    def test_a_group_and_its_members(self):
        index = _index(states=[
            _group("light.all", "light.a", "light.b"),
            MockState("light.hue_room", "on", {"group_entities": ["light.a"]}),
            # Lists its entities the same way.
            _group("scene.s", "light.a"),
        ])
        assert {node.id for node in index.of_type(ri.GROUP)} == {"light.all", "light.hue_room"}
        assert _edges(index, "light.a") == {
            ("light.all", ri.MEMBER_OF, ri.STRONG), ("light.hue_room", ri.MEMBER_OF, ri.STRONG)}
        assert _ids(index.what_it_reaches("light.all")) == ["light.a", "light.b"]
        assert _ids(index.who_uses("light.a")) == ["light.all", "light.hue_room"]

    def test_a_dashboard_shows(self):
        index = _index(
            **SALON, panels={"dash-home": "Home", "lovelace": "states"},
            dashboards=[
                ("dash-home", "lovelace.dash_home", {"light.lamp": False, "sensor.lamp_power": True}),
                ("lovelace", "lovelace", {"light.desk": False}),
            ],
        )
        assert _edges(index, "dashboard:dash-home") == {
            ("light.lamp", ri.SHOWS, ri.STRONG), ("sensor.lamp_power", ri.SHOWS, ri.TEMPLATE)}
        # The name in the sidebar; for the default one that is an internal key.
        assert index.get("dashboard:dash-home").name == "Home"
        assert index.get("dashboard:lovelace").name == "lovelace"

    def test_where_things_are(self):
        index = _index(
            areas=[_area("salon", "ground"), _area("cellar")], floors=SALON["floors"],
            devices=[_device("relay", "salon"), _device("channel", None, parent_device_id="relay")],
            entities=[
                _registered("switch.one", "relay"), _registered("switch.two", "relay", area_id="cellar"),
                _registered("switch.three", "channel"), _registered("light.alone", area_id="salon"),
            ],
        )
        assert index.contents("area:salon") == {
            "areas": [], "devices": ["device:relay", "device:channel"],
            "entities": ["switch.one", "switch.three", "light.alone"]}
        assert index.contents("area:cellar")["entities"] == ["switch.two"]
        assert index.contents("floor:ground")["areas"] == ["area:salon"]
        assert index.contents("floor:ground")["entities"] == index.contents("area:salon")["entities"]
        assert index.area_of("switch.two") == "area:cellar"
        assert index.area_of("switch.three") == "area:salon", "a child device is in its parent's room"
        assert index.floor_of("switch.one") == "floor:ground"
        assert set(index.contents("device:relay")["entities"]) == {"switch.one", "switch.two", "switch.three"}

    def test_labels(self):
        index = _index(
            labels=[SimpleNamespace(label_id="night", name="Night", icon=None)],
            devices=[_device("lamp", labels={"night"})],
            entities=[_registered("light.lamp", "lamp"), _registered("light.bed", labels={"night"})],
        )
        assert index.labels_of("device:lamp") == ["label:night"]
        assert index.contents("label:night") == {
            "areas": [], "devices": ["device:lamp"], "entities": ["light.bed"]}
        assert index.get("label:night").name == "Night"


# ═══════════════════════════════════════════════════════════════════════════
# What breaks
# ═══════════════════════════════════════════════════════════════════════════

class TestWhatBreaks:
    def test_named_or_probable(self):
        index = _index(**SALON, automations={
            "automation.names": {"triggers": [{"entity_id": "light.lamp"}]},
            "automation.template": {"conditions": ["{{ is_state('light.lamp', 'on') }}"]},
            "automation.other": {"triggers": [{"entity_id": "light.desk"}]},
        })
        assert _impact(index, "light.lamp") == (
            {"automation.names": "sure", "automation.template": "probable"}, set())

    def test_named_in_both_ways_is_sure(self):
        index = _index(**SALON, automations={"automation.a": {
            "triggers": [{"entity_id": "light.lamp"}],
            "conditions": ["{{ is_state('light.lamp', 'on') }}"],
            "actions": [_call_service("light.turn_on", area_id="salon")]}})
        assert _impact(index, "light.lamp") == ({"automation.a": "sure"}, set())

    def test_a_whole_room_works_on_without_one_lamp(self):
        index = _index(**SALON, automations={"automation.a": {
            "actions": [_call_service("light.turn_on", area_id="salon")]}})
        assert _impact(index, "light.lamp") == ({}, {"automation.a"})
        assert _impact(index, "device:lamp") == ({}, {"automation.a"})

    def test_but_not_without_its_only_lamp(self):
        index = _index(**SALON, automations={"automation.a": {
            "actions": [_call_service("light.turn_on", area_id="office")]}})
        assert _impact(index, "light.desk") == ({"automation.a": "sure"}, set())

    def test_a_device_takes_its_entities_and_its_child_devices(self):
        index = _index(
            devices=[_device("relay"), _device("channel", None, parent_device_id="relay")],
            entities=[_registered("switch.one", "relay"), _registered("switch.two", "channel")],
            automations={
                "automation.one": {"triggers": [{"entity_id": "switch.one"}]},
                "automation.two": {"triggers": [{"entity_id": "switch.two"}]},
                "automation.device": {"actions": [_call_service("switch.turn_on", device_id="relay")]},
            },
        )
        impact = index.impact_if_removed("device:relay")
        assert impact.removed == ["device:channel", "switch.one", "switch.two"]
        assert {use.node_id: use.through for use in impact.breaks} == {
            "automation.one": "switch.one", "automation.two": "switch.two", "automation.device": None}
        # The device it is asked to act on keeps an entity.
        assert _impact(index, "switch.one") == ({"automation.one": "sure"}, {"automation.device"})
        # Using an entity of a device is using the device.
        assert set(_ids(index.who_uses("device:relay"))) == {
            "automation.one", "automation.two", "automation.device"}

    def test_a_group_that_keeps_a_member(self):
        """The group names the lamp, so there is something to repair in it. What
        uses the group is not concerned."""
        index = _index(
            states=[_group("group.salon", "light.a", "light.b"), _group("group.all", "group.salon", "light.c")],
            automations={
                "automation.salon": {"actions": [_call_service("light.turn_on", entity_id="group.salon")]},
                "automation.all": {"actions": [_call_service("light.turn_on", entity_id="group.all")]},
            },
        )
        assert _impact(index, "light.a") == (
            {"group.salon": "sure"}, {"group.all", "automation.salon", "automation.all"})

    def test_a_group_left_empty_takes_what_uses_it(self):
        index = _index(
            entities=[_registered("light.a", "pair"), _registered("light.b", "pair")],
            devices=[_device("pair")], states=[_group("group.salon", "light.a", "light.b")],
            automations={"automation.salon": {
                "actions": [_call_service("light.turn_on", entity_id="group.salon")]}},
        )
        assert _impact(index, "device:pair") == ({"group.salon": "sure", "automation.salon": "sure"}, set())

    def test_groups_that_hold_each_other_do_not_loop(self):
        index = _index(states=[_group("group.a", "group.b", "light.x"), _group("group.b", "group.a")])
        assert _impact(index, "light.x") == ({"group.a": "sure"}, {"group.b"})
        assert _impact(index, "group.a")[0] == {"group.b": "sure"}

    def test_a_blueprint_takes_its_automations_and_what_calls_them(self):
        index = _index(
            scripts={"script.siren": {"use_blueprint": {"path": "siren.yaml"}}},
            automations={"automation.a": {"actions": [{"action": "script.siren"}]}},
            states=[MockState("script.siren")],
        )
        assert _impact(index, "blueprint:script/siren.yaml") == (
            {"script.siren": "sure", "automation.a": "sure"}, set())

    def test_it_stops_where_things_still_exist(self):
        """An automation that names a missing lamp is still there to be started."""
        index = _index(**SALON, automations={
            "automation.a": {"triggers": [{"entity_id": "light.lamp"}]},
            "automation.starts_a": {"actions": [_call_service("automation.trigger", entity_id="automation.a")]},
        })
        assert _impact(index, "light.lamp") == ({"automation.a": "sure"}, set())

    def test_a_room_leaves_its_lamps(self):
        index = _index(**SALON, automations={
            "automation.room": {"actions": [_call_service("light.turn_on", area_id="salon")]},
            "automation.lamp": {"triggers": [{"entity_id": "light.lamp"}]},
        })
        assert index.impact_if_removed("area:salon").removed == []
        assert _impact(index, "area:salon") == ({"automation.room": "sure"}, set())

    def test_an_unknown_object(self):
        index = _index(**SALON)
        assert index.who_uses("light.nope") == index.what_it_reaches("light.nope") == []
        assert index.impact_if_removed("light.nope") == ri.Impact()


# ═══════════════════════════════════════════════════════════════════════════
# Reading: apart, in the executor, and without reading twice
# ═══════════════════════════════════════════════════════════════════════════

def _automation_analyzer(automations=None, scripts=None, scenes=None) -> SimpleNamespace:
    return SimpleNamespace(
        automation_configs=automations or {}, script_configs=scripts or {}, scene_configs=scenes or {})


class TestReading:
    async def _build(self, hass, automations=None, *, entities=None, dashboards=(), **options):
        return await ri.async_build_index(
            hass, automation_analyzer=automations or _automation_analyzer(),
            entity_analyzer=entities or _entity_analyzer(hass),
            dashboard_analyzer=SimpleNamespace(references=dashboards), **options)

    @pytest.mark.asyncio
    async def test_the_building_never_touches_hass(self, tmp_path):
        """_TrapHass raises on any access from inside the job."""
        hass = _TrapHass(tmp_path)
        hass.add_state("light.one")
        built_inside = []
        real = ri.build_index

        def _watched(*args):
            built_inside.append(hass.inside_executor)
            return real(*args)

        with patch.object(ri, "build_index", _watched):
            index = await self._build(hass, _automation_analyzer(
                {"automation.a": {"triggers": [{"entity_id": "light.one"}]}}))
        assert built_inside == [True]
        assert _ids(index.who_uses("light.one")) == ["automation.a"]

    @pytest.mark.parametrize("built_off_loop", [ri._Builder, ri.build_index, ri.ReferenceIndex])
    def test_nor_could_it_by_construction(self, built_off_loop):
        tree = ast.parse(inspect.getsource(built_off_loop))
        named = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
        named |= {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
        assert "hass" not in named
        assert not [n for n in ast.walk(tree) if isinstance(n, (ast.Await, ast.AsyncFunctionDef))]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("source", ["areas", "devices", "entities", "labels", "floors"])
    async def test_a_registry_that_cannot_be_read(self, tmp_path, source, caplog):
        readers = {name: list for name in ("floors", "areas", "labels", "devices", "entities")}

        def _broken():
            raise RuntimeError("registry gone")

        hass = MockHass(str(tmp_path))
        hass.add_state("light.one")
        with patch.object(ri, "registry_readers", lambda hass: {**readers, source: _broken}):
            index = await self._build(hass, _automation_analyzer(
                {"automation.a": {"triggers": [{"entity_id": "light.one"}]}}))
        assert index.sources_failed == [source]
        assert _ids(index.who_uses("light.one")) == ["automation.a"], "the others are still read"
        assert f"{source} could not be read" in caplog.text

    @pytest.mark.asyncio
    async def test_a_source_that_fails_while_building(self, tmp_path, caplog):
        hass = MockHass(str(tmp_path))
        hass.add_state("light.one")
        # No icon, no name: not a floor.
        with patch.object(ri, "registry_readers", lambda hass: {"floors": lambda: [object()]}):
            index = await self._build(hass, dashboards=[("home", "Home", {"light.one": False})])
        assert index.sources_failed == ["floors"]
        assert _ids(index.who_uses("light.one")) == ["dashboard:home"]

    @pytest.mark.asyncio
    async def test_an_analyzer_that_stopped(self, tmp_path):
        hass = MockHass(str(tmp_path))
        with patch.object(ri, "registry_readers", lambda hass: {}):
            index = await self._build(hass, dashboards=None, incomplete=ri.CONFIG_SOURCES)
        assert index.sources_failed == ["automations", "scripts", "scenes", "dashboards"]
        assert index.sources_excluded == []

    @pytest.mark.asyncio
    async def test_a_category_left_out_of_the_scan(self, tmp_path):
        """Its last results are not used, and it is no failure."""
        hass = MockHass(str(tmp_path))
        hass.add_state("light.one")
        with patch.object(ri, "registry_readers", lambda hass: {}):
            index = await self._build(
                hass, _automation_analyzer({"automation.old": {"triggers": [{"entity_id": "light.one"}]}}),
                dashboards=[("home", "Home", {"light.one": False})], excluded=["automations", "dashboards"])
        assert index.sources_failed == []
        assert index.sources_excluded == ["automations", "scripts", "scenes", "dashboards"]
        assert index.who_uses("light.one") == []

    @pytest.mark.asyncio
    async def test_before_home_assistant_had_floors_and_labels(self, tmp_path):
        """2024.4 brought both: without them there is nothing to report."""
        gone = {f"homeassistant.helpers.{name}": None for name in ("floor_registry", "label_registry")}
        from homeassistant import helpers

        async with _running_hass(tmp_path) as hass:
            with patch.dict(sys.modules, gone), contextlib.ExitStack() as removed:
                for name in ("floor_registry", "label_registry"):
                    if hasattr(helpers, name):
                        removed.enter_context(patch.object(helpers, name))
                        delattr(helpers, name)
                index = await self._build(hass)
        assert index.sources_failed == []

    @pytest.mark.asyncio
    async def test_the_previous_index_stays_when_nothing_can_be_built(self, tmp_path, caplog):
        previous = ri.ReferenceIndex()
        hass = MockHass(str(tmp_path))
        hass.async_add_executor_job = AsyncMock(side_effect=RuntimeError("shutting down"))
        assert await ri.async_refresh_index(
            hass, previous, automation_analyzer=_automation_analyzer(),
            entity_analyzer=_entity_analyzer(hass), dashboard_analyzer=None) is previous
        assert "the previous one is kept" in caplog.text

    @pytest.mark.asyncio
    async def test_the_configs_are_walked_once(self, tmp_path):
        """The entity analysis has just done it, for its own tables."""
        hass = MockHass(str(tmp_path))
        analyzer = _entity_analyzer(hass)
        walks = []
        real = analyzer._walk_config
        analyzer._walk_config = lambda config: walks.append(1) or real(config)
        automations = {"automation.a": {"triggers": [{"entity_id": "light.one"}]}}

        await analyzer._build_entity_references(automations, {})
        first = await analyzer.async_take_config_references(automations, {})
        assert first["automation.a"].entity_ids == {"light.one"}
        assert len(walks) == 1

        # Read again since: what the analyzer holds is about the previous files.
        await analyzer._build_entity_references(automations, {})
        reread = {"automation.b": {"triggers": [{"entity_id": "light.two"}]}}
        second = await analyzer.async_take_config_references(reread, {})
        assert list(second) == ["automation.b"]

    @pytest.mark.asyncio
    async def test_what_the_dashboards_show(self, tmp_path):
        hass = MockHass(str(tmp_path))
        for entity_id in ("light.one", "sensor.two", "script.siren"):
            hass.add_state(entity_id)
        hass.services.async_services = lambda: {"script": {"siren": {}}, "light": {"turn_on": {}}}
        config = {"views": [{"cards": [
            {"type": "tile", "entity": "light.one"},
            {"type": "custom:x", "run": "light.turn_on", "script_entity": "script.siren"},
            {"type": "markdown", "content": "{{ states('sensor.two') }} {{ states('light.one') }}"},
            {"type": "tile", "entity": "light.gone"},
        ]}]}
        analyzer = DashboardAnalyzer(hass)
        analyzer._translator = SimpleNamespace(async_load_language=AsyncMock(), t=lambda key, **kw: key)
        assert analyzer.references is None
        analyzer._load_all_dashboards = AsyncMock(return_value={"Home": (config, "home")})
        await analyzer.analyze_all()
        assert analyzer.references == [("home", "Home", {
            "light.one": False, "script.siren": False, "sensor.two": True, "light.gone": False})]
        assert [issue["entity_id"] for issue in analyzer.issues] == ["light.gone"], "unchanged"

        analyzer._load_all_dashboards = AsyncMock(side_effect=OSError("disk"))
        with pytest.raises(OSError):
            await analyzer.analyze_all()
        assert analyzer.references is None, "an analysis that stopped has no result"


class TestTheMap:
    """The animated graph. Up to 1.9.0 a calculation of its own made it."""

    @staticmethod
    async def _graph(tmp_path, automations, scripts=None, scenes=None, **index) -> dict:
        hass = MockHass(str(tmp_path))
        analyzer = _entity_analyzer(hass)
        await analyzer._build_entity_references(automations, scripts or {})
        built = await ri.async_build_index(
            hass, automation_analyzer=_automation_analyzer(automations, scripts or {}, scenes or {}),
            entity_analyzer=analyzer, dashboard_analyzer=None, **index)
        graph = XRay(hass, built, {}, set()).graph()
        json.dumps(graph)
        return graph

    @staticmethod
    def _links(graph: dict) -> set[tuple[str, str, str]]:
        links = [(link["source"], link["target"], link["kind"]) for link in graph["links"]]
        assert len({link[:2] for link in links}) == len(links), "one line between two objects"
        assert {end for link in links for end in link[:2]} <= {node["id"] for node in graph["nodes"]}
        return set(links)

    @pytest.mark.asyncio
    async def test_what_is_written_and_what_it_names(self, tmp_path):
        graph = await self._graph(tmp_path, {
            "automation.a": {
                "alias": "A", "triggers": [{"entity_id": "binary_sensor.door"}],
                "actions": [
                    {"action": "script.siren"},
                    {"if": [], "then": [_call_service("light.turn_on", entity_id=["light.one", "light.two"])]},
                    {"repeat": {"count": 2, "sequence": [{"service": "script.other"}]}},
                ],
            },
            "automation.b": {"use_blueprint": {"path": "me/motion.yaml", "input": {}}},
            "automation.alone": {"alias": "Alone"},
        }, {
            "script.siren": {"sequence": [_call_service("siren.turn_on", entity_id="siren.x")]},
            "script.other": {"sequence": [{"action": "script.siren"}]},
        }, {"scene.film": {"name": "Film", "entities": {"light.one": "off"}}})
        assert self._links(graph) == {
            ("automation.a", "binary_sensor.door", ri.USES),
            ("automation.a", "light.one", ri.USES),
            ("automation.a", "light.two", ri.USES),
            ("automation.a", "script.siren", ri.CALLS),
            ("automation.a", "script.other", ri.CALLS),
            ("automation.b", "blueprint:automation/me/motion.yaml", ri.FROM_BLUEPRINT),
            ("script.siren", "siren.x", ri.USES),
            ("script.other", "script.siren", ri.CALLS),
            ("scene.film", "light.one", ri.USES),
        }
        names = {node["id"]: (node["type"], node["name"]) for node in graph["nodes"]}
        assert names["automation.a"] == ("automation", "A")
        assert names["blueprint:automation/me/motion.yaml"] == ("blueprint", "motion.yaml")
        # Linked to nothing, it is there all the same.
        assert names["automation.alone"] == ("automation", "Alone")

    @pytest.mark.asyncio
    async def test_a_script_both_named_and_called_has_one_line(self, tmp_path):
        steps = [_call_service("script.turn_on", entity_id="script.siren"), {"action": "script.siren"}]
        for actions in (steps, steps[::-1]):
            graph = await self._graph(tmp_path, {"automation.a": {"actions": actions}}, {"script.siren": {}})
            assert self._links(graph) == {("automation.a", "script.siren", ri.CALLS)}

    @pytest.mark.asyncio
    async def test_it_does_not_grow_with_the_house(self, tmp_path):
        """Neither the entities behind a room, nor a guess, nor what no file holds."""
        async with _house(tmp_path) as house:
            house.hass.states.async_set("scene.from_a_bridge", "scening")
            automations = {"automation.room": {"alias": "Room", "actions": [
                {"action": "light.turn_on", "target": {"area_id": "salon"}},
                {"action": "notify.notify", "data": {"message": "{{ states('light.alone') }}"}},
            ]}}
            index = await ri.async_build_index(
                house.hass, automation_analyzer=_automation_analyzer(automations),
                entity_analyzer=_entity_analyzer(house.hass), dashboard_analyzer=None)
            assert {use.node_id for use in index.what_it_reaches("automation.room")} >= {"area:salon", "light.alone"}
            graph = XRay(house.hass, index, {}, set()).graph()
        assert [node["id"] for node in graph["nodes"]] == ["automation.room"] and graph["links"] == []

    @pytest.mark.asyncio
    async def test_what_is_left_out_of_the_scan_is_said(self, tmp_path):
        graph = await self._graph(tmp_path, {"automation.a": {}}, excluded=["automations"])
        assert graph["nodes"] == [] and "automations" in graph["sources_excluded"]

    @pytest.mark.asyncio
    async def test_after_a_scan(self, tmp_path):
        """The device of each entity, and the marks that its sheet gives."""
        async with _scanned_house(tmp_path) as house:
            await house.haca.scan()
            graph = await _call(house.hass, ws.handle_xray_graph)
            lamp = house.ids["Lamp"]
            assert self._links(graph) == {
                ("automation.lamp_follows_the_door", "light.lamp", ri.USES),
                ("automation.lamp_follows_the_door", "binary_sensor.door", ri.USES),
                ("light.lamp", lamp, ri.MEMBER_OF),
            }
            nodes = {node["id"]: node for node in graph["nodes"]}
            assert set(nodes) == {"automation.lamp_follows_the_door", "automation.good_night",
                                  "light.lamp", "binary_sensor.door", lamp}
            assert nodes["light.lamp"]["issues"] and nodes["light.lamp"]["severity"] == "high"
            for key, node in nodes.items():
                state = (await _call(house.hass, ws.handle_xray_node, node=key))["state"]
                assert (node["issues"], node["severity"]) == (state["issues"], state["severity"]), key


# ═══════════════════════════════════════════════════════════════════════════
# In a real Home Assistant
# ═══════════════════════════════════════════════════════════════════════════

@contextlib.asynccontextmanager
async def _house(tmp_path):
    """Every case Home Assistant's target resolution treats apart."""
    async with _running_hass(tmp_path) as hass:
        _entry(hass, "test")
        floor = fr.async_get(hass).async_create("Ground", level=0)
        areas, devices, entities = ar.async_get(hass), dr.async_get(hass), er.async_get(hass)
        _create_labels(hass, "night", "cosy")
        areas.async_create("Salon", floor_id=floor.floor_id, labels={"cosy"})
        areas.async_create("Kitchen", floor_id=floor.floor_id)
        areas.async_create("Attic")
        ids = {}
        for name, area, labels in (("Lamp", "salon", {"night"}), ("Relay", "salon", set()), ("Fan", "attic", set())):
            created = devices.async_get_or_create(config_entry_id="test", identifiers={("test", name)}, name=name)
            devices.async_update_device(created.id, area_id=area, labels=labels)
            ids[name] = created.id

        def entity(entity_id, device=None, area=None, labels=frozenset(), hidden=False, **extra):
            domain, name = entity_id.split(".")
            entities.async_get_or_create(
                domain, "test", entity_id, device_id=ids.get(device), suggested_object_id=name,
                original_name=name, **extra)
            entities.async_update_entity(
                entity_id, area_id=area, labels=set(labels),
                hidden_by=er.RegistryEntryHider.USER if hidden else None)
            hass.states.async_set(entity_id, "on")

        entity("light.lamp", "Lamp")
        entity("switch.lamp_led", "Lamp", entity_category=EntityCategory.CONFIG)
        entity("switch.lamp_hidden", "Lamp", hidden=True)
        entity("light.relay_1", "Relay")
        entity("light.relay_2", "Relay", area="kitchen")
        entity("sensor.signal", "Relay", labels={"night"}, entity_category=EntityCategory.DIAGNOSTIC)
        entity("switch.secret", labels={"night"}, hidden=True)
        entity("light.alone", area="salon")
        entity("fan.attic", "Fan")
        yield SimpleNamespace(hass=hass, ids=ids, floor=floor.floor_id)


class TestTargetsAreHomeAssistants:
    @pytest.mark.asyncio
    async def test_the_same_entities_as_its_own_resolver(self, tmp_path):
        target = pytest.importorskip("homeassistant.helpers.target")
        async with _house(tmp_path) as house:
            targets = {
                "automation.device": {"device_id": house.ids["Lamp"]},
                "automation.devices": {"device_id": [house.ids["Lamp"], house.ids["Relay"]]},
                "automation.room": {"area_id": "salon"},
                "automation.kitchen": {"area_id": "kitchen"},
                "automation.floor": {"floor_id": house.floor},
                "automation.label": {"label_id": "night"},
                "automation.room_label": {"label_id": "cosy"},
                "automation.mix": {"area_id": ["attic"], "label_id": "cosy"},
            }
            index = await ri.async_build_index(
                house.hass,
                automation_analyzer=_automation_analyzer({
                    # Every domain at once, as nothing narrows the target.
                    key: {"actions": [{"action": "homeassistant.turn_on", "target": value}]}
                    for key, value in targets.items()}),
                entity_analyzer=_entity_analyzer(house.hass), dashboard_analyzer=None)
            assert index.sources_failed == []

            for key, value in targets.items():
                theirs = target.async_extract_referenced_entity_ids(house.hass, target.TargetSelection(value))
                ours = {e.target for e in index.edges() if e.source == key and e.strength == ri.EXPANDED}
                assert ours == theirs.indirectly_referenced, key
                assert ours, key

    @pytest.mark.asyncio
    async def test_a_child_device_is_reached_through_its_parent(self, tmp_path):
        """Home Assistant 2026.9 has them; before, nothing to test."""
        async with _house(tmp_path) as house:
            devices = dr.async_get(house.hass)
            if not hasattr(devices, "child_devices"):
                pytest.skip("no child devices on this version")
            child = SimpleNamespace(
                id="child", name="Channel", name_by_user=None, area_id=None, labels=set(),
                disabled_by=None, parent_device_id=house.ids["Relay"])
            readers = ri.registry_readers(house.hass)
            assert readers["devices"]() == [*devices.devices, *devices.child_devices]
            index = ri.build_index({
                "devices": [*devices.devices, child], "areas": readers["areas"](),
                "entities": [_registered("light.channel", "child")],
            })
            assert index.sources_failed == []
            assert index.area_of("light.channel") == "area:salon"
            assert index.contents(f"device:{house.ids['Relay']}")["entities"] == ["light.channel"]


CONFIG = """
- id: "1"
  alias: Lamp follows the door
  triggers: [{trigger: state, entity_id: binary_sensor.door}]
  actions: [{action: light.turn_on, target: {entity_id: light.lamp}}]
- id: "2"
  alias: Good night
  triggers: [{trigger: event, event_type: x}]
  actions: [{action: light.turn_off, target: {area_id: salon}}]
"""


@contextlib.asynccontextmanager
async def _scanned_house(tmp_path, options: dict | None = None):
    async with _haca(tmp_path, options) as haca:
        hass = haca.hass
        (tmp_path / "automations.yaml").write_text(CONFIG, encoding="utf-8")
        _entry(hass, "test")
        ground = fr.async_get(hass).async_create("Ground", level=0)
        attic = fr.async_get(hass).async_create("Attic", level=2)
        no_level = fr.async_get(hass).async_create("Garden")
        areas, devices, entities = ar.async_get(hass), dr.async_get(hass), er.async_get(hass)
        for name, floor in (("Salon", ground), ("Loft", attic), ("Shed", no_level), ("Nowhere", None)):
            areas.async_create(name, floor_id=floor.floor_id if floor else None)
        ids = {}
        for name, area in (("Lamp", "salon"), ("Relay", "salon"), ("Lost", None)):
            created = devices.async_get_or_create(config_entry_id="test", identifiers={("test", name)}, name=name)
            devices.async_update_device(created.id, area_id=area)
            ids[name] = f"device:{created.id}"
        for entity_id, device, area, state, attributes in (
            ("light.lamp", "Lamp", None, "unavailable", {}),
            ("sensor.lamp_battery", "Lamp", None, "3", {"device_class": "battery", "unit_of_measurement": "%"}),
            ("light.relay", "Relay", "loft", "on", {}),
            ("light.ceiling", None, "salon", "on", {}),
            ("switch.lost", "Lost", None, "on", {}),
            ("binary_sensor.door", None, None, "off", {}),
        ):
            domain, name = entity_id.split(".")
            # Not the name of its device: Home Assistant 2026.12 refuses an area
            # to an entity that has no name of its own.
            entities.async_get_or_create(
                domain, "test", entity_id, suggested_object_id=name, original_name=f"{name} entity",
                device_id=ids[device].partition(":")[2] if device else None)
            entities.async_update_entity(entity_id, area_id=area)
            hass.states.async_set(entity_id, state, attributes)
        for number, name in (("1", "lamp_follows_the_door"), ("2", "good_night")):
            entities.async_get_or_create("automation", "automation", number, suggested_object_id=name)
            hass.states.async_set(f"automation.{name}", "on")
        yield SimpleNamespace(haca=haca, hass=hass, ids=ids, entities=entities)


class TestTheCommands:
    @pytest.mark.asyncio
    async def test_before_the_first_scan(self, tmp_path):
        async with _haca(tmp_path) as haca:
            assert await _call(haca.hass, ws.handle_xray_overview) == {"ready": False}
            assert await _call(haca.hass, ws.handle_xray_graph) == {"ready": False}
            assert await _call(haca.hass, ws.handle_xray_node, node="light.x") == {"error": "not_ready"}

    @pytest.mark.asyncio
    async def test_the_house(self, tmp_path):
        async with _scanned_house(tmp_path) as house:
            await house.haca.scan()
            view = await _call(house.hass, ws.handle_xray_overview)
            json.dumps(view)
            assert view["ready"] and view["sources_failed"] == [] == view["sources_excluded"]

            # The highest first, the one without a level last.
            assert [(f["name"], f["areas"]) for f in view["floors"]] == [
                ("Attic", ["area:loft"]), ("Ground", ["area:salon"]), ("Garden", ["area:shed"])]
            rooms = {area["id"]: area for area in view["areas"]}
            assert rooms["area:nowhere"]["floor"] is None
            salon = rooms["area:salon"]
            assert [pill["name"] for pill in salon["devices"]] == ["Lamp", "Relay"]
            lamp = salon["devices"][0]["state"]
            assert (lamp["entities"], lamp["unavailable"], lamp["battery"], lamp["battery_level"]) == (2, 1, "high", 3)
            assert salon["devices"][1]["state"]["battery_level"] is None
            assert lamp["issues"] >= 1 and lamp["severity"]
            # An entity without a device, and one set in another room than its device's.
            assert salon["others"]["state"]["entities"] == 1
            assert rooms["area:loft"]["others"]["state"]["entities"] == 1
            assert rooms["area:loft"]["devices"] == []
            assert rooms["area:shed"]["others"] is None
            assert [pill["name"] for pill in view["unassigned"]["devices"]] == ["H.A.C.A", "Lost"]
            # H.A.C.A is not something one puts in a room.
            assert [pill.get("service") for pill in view["unassigned"]["devices"]] == [True, None]

    @pytest.mark.asyncio
    async def test_one_object(self, tmp_path):
        async with _scanned_house(tmp_path) as house:
            await house.haca.scan()
            lamp = await _call(house.hass, ws.handle_xray_node, node=house.ids["Lamp"])
            json.dumps(lamp)
            assert lamp["node"]["area"]["name"] == "Salon" and lamp["node"]["floor"]["name"] == "Ground"
            assert {e["id"] for e in lamp["contents"]["entities"]} == {"light.lamp", "sensor.lamp_battery"}
            assert [(u["name"], u["strength"], u["through"]["id"]) for u in lamp["who_uses"]] == [
                ("Lamp follows the door", "strong", "light.lamp"), ("Good night", "expanded", "light.lamp")]
            assert [(u["name"], u["certainty"]) for u in lamp["impact"]["breaks"]] == [
                ("Lamp follows the door", "sure")]
            [works_on] = lamp["impact"]["goes_on"]
            assert (works_on["name"], works_on["via"]["name"]) == ("Good night", "Salon")
            assert {i["entity_id"] for i in lamp["issues"]} <= {"light.lamp", "sensor.lamp_battery"}
            assert lamp["issues"] and all(i["issue_list"].endswith("_issue_list") for i in lamp["issues"])

            night = await _call(house.hass, ws.handle_xray_node, node="automation.good_night")
            assert [u["id"] for u in night["reaches"]][0] == "area:salon"
            assert {u["id"] for u in night["reaches"]} == {"area:salon", "light.lamp", "light.ceiling"}
            assert await _call(house.hass, ws.handle_xray_node, node="light.nope") == {"error": "not_found"}

    @pytest.mark.asyncio
    async def test_where_the_house_shows_an_object(self, tmp_path):
        async with _scanned_house(tmp_path) as house:
            await house.haca.scan()

            async def _place(key):
                return (await _call(house.hass, ws.handle_xray_node, node=key))["place"]

            # Itself, its device wherever the entity was put, or the entities without one.
            assert await _place(house.ids["Lamp"]) == house.ids["Lamp"]
            assert await _place("area:salon") == "area:salon"
            assert await _place("light.relay") == house.ids["Relay"]
            assert await _place("light.ceiling") == "others:area:salon"
            assert await _place("binary_sensor.door") == "others:"
            # An automation in no room is not among what is missing one.
            night = await _call(house.hass, ws.handle_xray_node, node="automation.good_night")
            assert night["place"] is None
            assert set(night["linked"]) == {house.ids["Lamp"], "others:area:salon"}

    @pytest.mark.asyncio
    async def test_the_sheet_agrees_with_the_house(self, tmp_path):
        """Whatever is opened: its place is on screen, and it lists the issues
        its mark counts."""
        async with _scanned_house(tmp_path) as house:
            index = (await house.haca.scan())["reference_index"]
            view = await _call(house.hass, ws.handle_xray_overview)
            states = {place["id"]: place["state"] for place in view["floors"] + view["areas"]}
            for key, place in (("", view["unassigned"]), *((area["id"], area) for area in view["areas"])):
                states |= {pill["id"]: pill["state"] for pill in place["devices"]}
                if place["others"]:
                    states[f"others:{key}"] = place["others"]["state"]
            for key in (*index.nodes, *(key for key in states if key.startswith("others:"))):
                sheet = await _call(house.hass, ws.handle_xray_node, node=key)
                counted = [i for i in sheet["issues"] if i["issue_list"] != "compliance_issue_list"]
                assert len(counted) == sheet["state"]["issues"], key
                assert {sheet["place"], *sheet["linked"]} - {None} <= states.keys(), key
                assert key not in states or sheet["state"] == states[key], key
                assert sheet["place"] not in sheet["linked"], key

    @pytest.mark.asyncio
    async def test_what_is_behind_the_other_entities(self, tmp_path):
        async with _scanned_house(tmp_path) as house:
            await house.haca.scan()
            salon = await _call(house.hass, ws.handle_xray_node, node="others:area:salon")
            json.dumps(salon)
            assert [e["id"] for e in salon["contents"]["entities"]] == ["light.ceiling"]
            assert (salon["node"]["type"], salon["node"]["area"]["name"], salon["impact"]) == ("others", "Salon", None)
            nowhere = await _call(house.hass, ws.handle_xray_node, node="others:")
            assert "binary_sensor.door" in {e["id"] for e in nowhere["contents"]["entities"]}
            assert nowhere["node"]["area"] is None
            for key in ("others:area:shed", "others:area:nope", "others:light.lamp"):
                assert await _call(house.hass, ws.handle_xray_node, node=key) == {"error": "not_found"}, key

    @pytest.mark.asyncio
    async def test_what_an_object_holds_is_by_name_with_its_state(self, tmp_path):
        async with _scanned_house(tmp_path) as house:
            await house.haca.scan()
            salon = (await _call(house.hass, ws.handle_xray_node, node="area:salon"))["contents"]
            assert [device["name"] for device in salon["devices"]] == ["Lamp", "Relay"]
            assert salon["devices"][0]["state"]["unavailable"] == 1
            names = [entity["name"].casefold() for entity in salon["entities"]]
            assert names == sorted(names) and len(names) == 3
            states = {entity["id"]: entity["state"] for entity in salon["entities"]}
            assert states["light.lamp"]["unavailable"] == 1 and states["light.ceiling"]["unavailable"] == 0

    @pytest.mark.asyncio
    async def test_an_ignored_issue_leaves_the_mark_at_once(self, tmp_path):
        async with _scanned_house(tmp_path) as house:
            data = await house.haca.scan()
            before = await _call(house.hass, ws.handle_xray_node, node="light.lamp")
            shown = [i for i in before["issues"] if i["issue_list"] == "entity_issue_list"]
            assert shown and before["state"]["issues"]
            await _call(house.hass, ws.handle_ignore_issue, ignore_key=shown[0]["ignore_key"])
            after = await _call(house.hass, ws.handle_xray_node, node="light.lamp")
            assert len(after["issues"]) == len(before["issues"]) - 1
            assert after["state"]["issues"] == before["state"]["issues"] - 1
            assert data["reference_index"].get("light.lamp") is not None

    @pytest.mark.asyncio
    async def test_what_is_excluded_is_there_without_a_mark(self, tmp_path):
        """The one exclusion filter; the structure stays whole, as it breaks too."""
        async with _scanned_house(tmp_path) as house:
            _create_labels(house.hass, "haca_ignore")
            house.entities.async_update_entity("light.lamp", labels={"haca_ignore"})
            await house.haca.scan()
            lamp = await _call(house.hass, ws.handle_xray_node, node="light.lamp")
            assert lamp["state"]["unavailable"] == lamp["state"]["issues"] == 0
            assert [u["name"] for u in lamp["impact"]["breaks"]] == ["Lamp follows the door"]

    @pytest.mark.asyncio
    async def test_a_partial_scan_builds_it_again(self, tmp_path):
        async with _scanned_house(tmp_path) as house:
            first = (await house.haca.scan())["reference_index"]
            (tmp_path / "automations.yaml").write_text(
                CONFIG.replace("light.lamp", "light.ceiling"), encoding="utf-8")
            for service, expected in (("scan_automations", []), ("scan_entities", [])):
                await house.hass.services.async_call(DOMAIN, service, {}, blocking=True)
                await house.hass.async_block_till_done()
                index = house.haca.coordinator.data["reference_index"]
                assert index is not first
                breaks = _ids(index.impact_if_removed("light.lamp").breaks)
                assert breaks == expected, service
                assert index.sources_failed == []
                first = index

    @pytest.mark.asyncio
    async def test_leaving_the_entities_out_of_the_scan_changes_nothing(self, tmp_path):
        async with _scanned_house(tmp_path, {"excluded_categories": ["entities"]}) as house:
            index = (await house.haca.scan())["reference_index"]
            assert index.sources_excluded == index.sources_failed == []
            assert "automation.lamp_follows_the_door" in _ids(index.who_uses("light.lamp"))

    @pytest.mark.asyncio
    async def test_an_error_in_the_analysis_is_said(self, tmp_path):
        async with _scanned_house(tmp_path) as house:
            analyzer = house.haca.data["automation_analyzer"]
            analyzer._analyze_automation = lambda *args: 1 / 0
            index = (await house.haca.scan())["reference_index"]
            assert index.sources_failed == ["automations", "scripts", "scenes"]
            # Read before the error, so still there.
            assert "automation.lamp_follows_the_door" in _ids(index.who_uses("light.lamp"))

    @pytest.mark.asyncio
    async def test_the_answers_are_worked_out_off_the_loop(self, tmp_path):
        """121 ms for 4 000 entities on a PC: a freeze on a Raspberry Pi."""
        hass = _TrapHass(tmp_path)
        hass.add_state("light.one", "unavailable")
        index = _index(entities=[_registered("light.one")])
        with patch.object(ws, "_get_coordinator", lambda hass: (None, SimpleNamespace(
            data={"reference_index": index, "last_scan": "now"}))):
            hass.async_block_till_done = AsyncMock()
            view = await _call(hass, ws.handle_xray_overview)
            assert view["unassigned"]["others"]["state"]["unavailable"] == 1
            assert (await _call(hass, ws.handle_xray_node, node="light.one"))["state"]["entities"] == 1
            assert (await _call(hass, ws.handle_xray_graph))["nodes"] == []
        assert hass.executor_jobs == 3

    def test_the_commands_are_registered_for_administrators(self):
        source = inspect.getsource(ws.async_register_websocket_handlers)
        for handler in (ws.handle_xray_overview, ws.handle_xray_graph, ws.handle_xray_node):
            assert f"async_register_command(hass, {handler.__name__})" in source
            text = Path(ws.__file__).read_text(encoding="utf-8")
            before = text[:text.index(f"async def {handler.__name__}")]
            assert before.rstrip().endswith("@websocket_api.require_admin\n@websocket_api.async_response")

    @pytest.mark.asyncio
    async def test_the_diagnostics_give_its_size_and_no_name(self, tmp_path):
        from custom_components.config_auditor.diagnostics import async_get_config_entry_diagnostics

        async with _scanned_house(tmp_path) as house:
            before = await async_get_config_entry_diagnostics(house.hass, house.haca.entry)
            assert before["reference_index"] is None
            index = (await house.haca.scan())["reference_index"]
            after = await async_get_config_entry_diagnostics(house.hass, house.haca.entry)
            assert after["reference_index"] == {
                **index.stats(), "sources_failed": [], "sources_excluded": []}
