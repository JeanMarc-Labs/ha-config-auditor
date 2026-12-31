"""A new device takes the place of an old one: names, blocks, helpers, history.

The new entities take the entity ids of the old ones, so nothing that names an
entity has to be written. These tests are about the rest, in a real Home
Assistant: the blocks that name the device, what already named the new entities,
the helpers Home Assistant moves with the old one, its history, and everything
being put back when one step fails.

    pytest custom_components/config_auditor/tests/test_device_replacement.py -v
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

pytest.importorskip("homeassistant", reason="replacing is done in Home Assistant's own registries")
pytest.importorskip("ruamel.yaml", reason="the write path round-trips through ruamel")

from custom_components.config_auditor import device_replacement as dp
from custom_components.config_auditor.device_pairing import LIKELY, SURE, pair_entities
from custom_components.config_auditor.tests.test_never_triggered_traces import (
    _create_labels,
    _running_hass,
)
from custom_components.config_auditor.yaml_writer import read_for_edit

pytestmark = pytest.mark.usefixtures("server_texts")


# ═══════════════════════════════════════════════════════════════════════════
# Which entity takes the place of which
# ═══════════════════════════════════════════════════════════════════════════

def _entry(entity_id, name=None, cls=None, unit=None, key=None, category=None):
    return SimpleNamespace(
        entity_id=entity_id, original_name=name, device_class=None, original_device_class=cls,
        unit_of_measurement=unit, translation_key=key, entity_category=category,
    )


def _pairs(old, new):
    return [tuple(pair) for pair in pair_entities(old, new).pairs]


class TestPairing:
    def test_the_only_light_replaces_the_only_light_whatever_its_name(self):
        assert _pairs([_entry("light.kitchen", "Lamp")], [_entry("light.hue", "Bulb")]) == [
            ("light.kitchen", "light.hue", SURE)]

    def test_what_is_measured_comes_before_the_name(self):
        old = [_entry("sensor.a", "Value", "temperature", "°C"), _entry("sensor.b", "Other", "humidity", "%")]
        new = [_entry("sensor.x", "Value", "humidity", "%"), _entry("sensor.y", "Other", "temperature", "°C")]
        assert _pairs(old, new) == [("sensor.a", "sensor.y", SURE), ("sensor.b", "sensor.x", SURE)]

    def test_two_equal_candidates_are_listed_not_chosen(self):
        """A wrong sensor in an automation says nothing; an empty line does."""
        found = pair_entities(
            [_entry("sensor.a", "Probe", "temperature", "°C")],
            [_entry("sensor.x", "Inside", "temperature", "°C"), _entry("sensor.y", "Outside", "temperature", "°C")],
        )
        assert found.pairs == []
        assert found.candidates == {"sensor.a": ["sensor.x", "sensor.y"]}

    def test_the_name_decides_between_two_of_a_kind(self):
        old = [_entry("switch.a", "Socket 1", "outlet"), _entry("switch.b", "Socket 2", "outlet")]
        new = [_entry("switch.y", "Socket 2", "outlet"), _entry("switch.x", "socket 1", "outlet")]
        assert _pairs(old, new) == [("switch.a", "switch.x", SURE), ("switch.b", "switch.y", SURE)]

    def test_units_of_one_class_convert_others_do_not(self):
        assert _pairs([_entry("sensor.a", None, "temperature", "°F")],
                      [_entry("sensor.x", "T", "temperature", "°C")]) == [("sensor.a", "sensor.x", SURE)]
        assert pair_entities([_entry("sensor.a", "Rate", None, "L/h")],
                             [_entry("sensor.x", "Rate", None, "m³")]).candidates == {"sensor.a": []}

    def test_a_setting_never_replaces_the_thing_itself(self):
        assert _pairs([_entry("switch.plug")], [_entry("switch.led", "Status light", category="config")]) == []

    def test_a_text_sensor_with_another_name_is_only_a_candidate(self):
        found = pair_entities([_entry("sensor.a", "Last action")], [_entry("sensor.x", "Firmware")])
        assert found.pairs == [] and found.candidates == {"sensor.a": ["sensor.x"]}

    def test_the_same_name_without_a_class_is_likely(self):
        old = [_entry("sensor.a", "Status"), _entry("sensor.b", "Mode")]
        assert _pairs(old, [_entry("sensor.x", "status"), _entry("sensor.y", "Else")]) == [
            ("sensor.a", "sensor.x", LIKELY)]


# ═══════════════════════════════════════════════════════════════════════════
# Replacing words in a file
# ═══════════════════════════════════════════════════════════════════════════

class TestSubstitute:
    WORDS = dp.Words({"light.new": "light.kitchen", "a" * 32: "b" * 32})

    @pytest.mark.parametrize("text, expected", [
        ("light.new", "light.kitchen"),
        ("light.new_2", "light.new_2"),
        ("mylight.new", "mylight.new"),
        ("{{ states.light.new.state }}", "{{ states.light.kitchen.state }}"),
        ("{{ is_state('light.new', 'on') }}", "{{ is_state('light.kitchen', 'on') }}"),
        (f"{{{{ device_attr('{'a' * 32}', 'name') }}}}", f"{{{{ device_attr('{'b' * 32}', 'name') }}}}"),
    ])
    def test_whole_ids_only(self, text, expected):
        assert dp.substitute(text, self.WORDS) == expected

    def test_keys_keep_their_place_and_lists_name_an_entity_once(self):
        tree = {"entities": {"light.a": 1, "light.new": 2, "light.z": 3},
                "entity_id": ["light.kitchen", "light.new", "light.z"], "same": [1, 1]}
        dp.substitute(tree, self.WORDS)
        assert list(tree["entities"]) == ["light.a", "light.kitchen", "light.z"]
        assert tree["entity_id"] == ["light.kitchen", "light.z"]
        assert tree["same"] == [1, 1]

    def test_the_file_keeps_its_comments_its_quotes_and_its_folds(self, tmp_path):
        text = """\
# Mine
- id: a
  triggers:
    - trigger: state
      entity_id: "light.new"  # the lamp
  actions:
    - action: notify.me
      data:
        message: >-
          The lamp {{ states('light.new') }} was left on
          for a while, {{ states('light.new') }} and that is all
          there is to say
- id: scene
  entities:
    light.new: "on"  # bright
    light.z: "off"
"""
        path = tmp_path / "a.yaml"
        path.write_text(text, encoding="utf-8")
        target = read_for_edit(str(path), list)
        dp.substitute(target.document, self.WORDS)
        # A comment at the end of a line keeps its column, not its distance.
        assert re.sub(" +#", " #", dp._dumped(target)) == re.sub(
            " +#", " #", text.replace("light.new", "light.kitchen"))

    def test_the_comment_after_a_replaced_block_stays(self, tmp_path):
        path = tmp_path / "a.yaml"
        path.write_text("""\
- id: a
  triggers:
    - trigger: device
      device_id: old
      for:
        minutes: 5

    # The second one matters
    - trigger: time
      at: "22:00:00"
""", encoding="utf-8")
        target = read_for_edit(str(path), list)
        triggers = target.document[0]["triggers"]
        old = triggers[0]
        triggers[0] = dp._replacing(old, {
            "trigger": "state", "entity_id": "light.kitchen", "for": old["for"], "id": "lamp"})
        assert dp._dumped(target) == """\
- id: a
  triggers:
    - trigger: state
      entity_id: light.kitchen
      for:
        minutes: 5
      id: lamp

    # The second one matters
    - trigger: time
      at: "22:00:00"
"""


# ═══════════════════════════════════════════════════════════════════════════
# In a real Home Assistant
# ═══════════════════════════════════════════════════════════════════════════

def _config_entry(domain, entry_id, options=None, title=None):
    from homeassistant.config_entries import ConfigEntry

    return ConfigEntry(
        version=1, minor_version=1, domain=domain, title=title or entry_id, data={}, source="user",
        unique_id=entry_id, entry_id=entry_id, discovery_keys={}, subentries_data=None, options=options or {},
    )


async def _add_device(hass, brand, name, entities, **extra):
    """A device with running entities, as an integration adds them. ``brand`` is no
    real integration: Home Assistant would download what that one needs."""
    from homeassistant.helpers import device_registry as dr, entity_registry as er
    from homeassistant.helpers.entity import Entity
    from homeassistant.helpers.entity_platform import EntityPlatform

    if hass.config_entries.async_get_entry(brand) is None:
        hass.config_entries._entries[brand] = _config_entry(brand, brand)
    entry = hass.config_entries.async_get_entry(brand)
    ids = {}
    for domain, key, label, attributes in entities:
        platform = EntityPlatform(
            hass=hass, logger=logging.getLogger(__name__), domain=domain, platform_name=brand,
            platform=None, scan_interval=timedelta(minutes=5), entity_namespace=None,
        )
        platform.config_entry = entry
        entity = Entity()
        entity._attr_should_poll = False
        entity._attr_has_entity_name = True
        entity._attr_unique_id = f"{brand}-{name}-{key}"
        entity._attr_name = label
        entity._attr_device_info = {"identifiers": {(brand, name)}, "name": name, **extra}
        entity._attr_state = attributes.pop("state", "on")
        for attribute, value in attributes.items():
            setattr(entity, f"_attr_{attribute}", value)
        await platform.async_add_entities([entity])
        ids[key] = entity.entity_id
    device_id = er.async_get(hass).async_get(next(iter(ids.values()))).device_id
    return SimpleNamespace(id=device_id, **ids, entry=dr.async_get(hass).async_get(device_id))


TEMPERATURE = {"device_class": "temperature", "unit_of_measurement": "°C",
               "capability_attributes": {"state_class": "measurement"}, "state": "20"}


@contextlib.asynccontextmanager
async def _house(tmp_path, *, recorder=False, automations="[]\n", scripts=None, scenes=None):
    """An old lamp with a thermometer, a new one of another brand, and the files."""
    from homeassistant.components.lovelace.dashboard import LovelaceStorage
    from homeassistant.const import EntityCategory
    from homeassistant.setup import async_setup_component

    includes = ["automation: !include automations.yaml"]
    for name, text in (("scripts", scripts), ("scenes", scenes)):
        if text is not None:
            includes.append(f"{name[:-1]}: !include {name}.yaml")
    (tmp_path / "configuration.yaml").write_text("\n".join(includes) + "\n", encoding="utf-8")

    async with _running_hass(tmp_path) as hass:
        if recorder:
            from homeassistant.helpers.recorder import async_initialize_recorder

            async_initialize_recorder(hass)
            assert await async_setup_component(hass, "recorder", {"recorder": {
                "db_url": f"sqlite:///{(tmp_path / 'history.db').as_posix()}", "commit_interval": 0}})
        old = await _add_device(hass, "acme", "Kitchen", [
            ("light", "lamp", None, {}),
            ("sensor", "temperature", "Temperature", dict(TEMPERATURE)),
        ], connections={("zigbee", "00:15:8d:00:01")})
        new = await _add_device(hass, "globex", "Bulb 7", [
            ("light", "lamp", None, {}),
            ("sensor", "temperature", "Warmth", dict(TEMPERATURE)),
            ("switch", "led", "Status light", {"entity_category": EntityCategory.CONFIG}),
        ])
        assert (old.lamp, new.lamp) == ("light.kitchen", "light.bulb_7")

        def _fill(text):
            from homeassistant.helpers import entity_registry as er

            registry = er.async_get(hass)
            for mark, value in {
                "OLD_DEVICE": old.id, "NEW_DEVICE": new.id,
                "OLD_LAMP": registry.async_get(old.lamp).id,
                "OLD_SENSOR": registry.async_get(old.temperature).id,
            }.items():
                text = text.replace(mark, value)
            return text

        files = {}
        for name, text in (("automations", automations), ("scripts", scripts), ("scenes", scenes)):
            if text is not None:
                files[f"{name}.yaml"] = tmp_path / f"{name}.yaml"
                files[f"{name}.yaml"].write_text(_fill(text), encoding="utf-8")
        dashboard = LovelaceStorage(hass, None)
        await dashboard.async_save({"title": "Home", "views": [{"cards": [
            {"type": "light", "entity": "light.kitchen"}, {"type": "tile", "entity": "light.bulb_7"}]}]})
        hass.data["lovelace"] = SimpleNamespace(dashboards={None: dashboard})

        reloads = []
        for domain in ("automation", "script", "scene"):
            hass.services.async_register(domain, "reload", lambda call: reloads.append(call.domain))
        await hass.async_start()  # the recorder writes nothing before
        yield SimpleNamespace(hass=hass, old=old, new=new, files=files, dashboard=dashboard,
                              reloads=reloads, fill=_fill, path=tmp_path)


def _names(hass, device):
    from homeassistant.helpers import entity_registry as er

    return sorted(e.entity_id for e in er.async_entries_for_device(er.async_get(hass), device.id))


def _photo(house):
    """Everything a replacement may change, to compare before and after."""
    from homeassistant.helpers import device_registry as dr, entity_registry as er

    entities, devices = er.async_get(house.hass), dr.async_get(house.hass)
    return {
        "entities": {
            e.id: (e.entity_id, e.device_id, e.name, e.icon, e.area_id, sorted(e.labels), list(e.aliases),
                   {k: dict(v) for k, v in e.options.items()})
            for e in entities.entities.values()
        },
        "devices": {d.id: (d.name_by_user, d.area_id, sorted(d.labels))
                    for d in (devices.async_get(house.old.id), devices.async_get(house.new.id))},
        "files": {name: path.read_bytes() for name, path in house.files.items()},
        "dashboard": json.dumps(house.dashboard._data["config"]),
        "states": sorted(house.hass.states.async_entity_ids(["light", "sensor", "switch", "binary_sensor"])),
        "options": {e.entry_id: dict(e.options) for e in house.hass.config_entries.async_entries()},
    }


AUTOMATIONS = """\
# My automations
- id: "1"
  alias: Hall light
  triggers:
    - trigger: device
      device_id: OLD_DEVICE
      domain: light
      type: turned_on
      entity_id: OLD_LAMP

    # Every evening
    - trigger: time
      at: "22:00:00"
  actions:
    - action: light.turn_off
      target:
        device_id: OLD_DEVICE
- id: "2"
  alias: Already on the new one
  triggers:
    - trigger: state
      entity_id: light.bulb_7
  actions:
    - action: light.turn_on
      target:
        entity_id: light.kitchen
- id: "3"
  alias: Nothing to do with it
  triggers: [{trigger: time, at: "08:00:00"}]
  actions: []
"""


class TestReplace:
    @pytest.mark.asyncio
    async def test_a_preview_shows_everything_and_changes_nothing(self, tmp_path):
        async with _house(tmp_path, automations=AUTOMATIONS) as house:
            before = _photo(house)
            shown = await dp.async_replace(house.hass, house.old.id, house.new.id)
            assert shown["success"] and shown["dry_run"] and shown["can_apply"], shown
            assert [(p["old"]["entity_id"], p["new"]["entity_id"], p["confidence"], p["old_becomes"])
                    for p in shown["pairs"]] == [
                ("light.kitchen", "light.bulb_7", SURE, "light.kitchen_old"),
                ("sensor.kitchen_temperature", "sensor.bulb_7_warmth", SURE, "sensor.kitchen_temperature_old")]
            assert [e["entity_id"] for e in shown["unpaired_new"]] == ["switch.bulb_7_status_light"]
            [file] = shown["files"]
            assert [e["name"] for e in file["entries"]] == ["Hall light", "Already on the new one"]
            assert "-      device_id:" in file["diff"] and "+      entity_id: light.kitchen" in file["diff"]
            assert [s["title"] for s in shown["stores"]] == ["Home"]
            assert json.dumps(shown)  # what the panel and the service receive
            assert _photo(house) == before and not (tmp_path / ".haca_backups").exists()

    @pytest.mark.asyncio
    async def test_the_new_device_takes_over(self, tmp_path):
        async with _house(tmp_path, automations=AUTOMATIONS) as house:
            done = await dp.async_replace(house.hass, house.old.id, house.new.id, dry_run=False)
            assert done["success"], done
            assert _names(house.hass, house.new) == [
                "light.kitchen", "sensor.kitchen_temperature", "switch.bulb_7_status_light"]
            assert _names(house.hass, house.old) == ["light.kitchen_old", "sensor.kitchen_temperature_old"]
            assert house.hass.states.get("light.kitchen") and house.hass.states.get("light.bulb_7") is None
            assert house.files["automations.yaml"].read_text(encoding="utf-8") == """\
# My automations
- id: "1"
  alias: Hall light
  triggers:
    - trigger: state
      entity_id: light.kitchen
      to: 'on'

    # Every evening
    - trigger: time
      at: "22:00:00"
  actions:
    - action: light.turn_off
      target:
        entity_id: light.kitchen
- id: "2"
  alias: Already on the new one
  triggers:
    - trigger: state
      entity_id: light.kitchen
  actions:
    - action: light.turn_on
      target:
        entity_id: light.kitchen
- id: "3"
  alias: Nothing to do with it
  triggers: [{trigger: time, at: "08:00:00"}]
  actions: []
"""
            cards = (await house.dashboard.async_load(False))["views"][0]["cards"]
            assert [card["entity"] for card in cards] == ["light.kitchen", "light.kitchen"]
            assert house.reloads == ["automation"]

    @pytest.mark.asyncio
    async def test_undo_puts_everything_back(self, tmp_path):
        async with _house(tmp_path, automations=AUTOMATIONS) as house:
            before = _photo(house)
            done = await dp.async_replace(house.hass, house.old.id, house.new.id, dry_run=False)
            assert _photo(house) != before
            undone = await dp.async_undo(house.hass, done["replacement_id"])
            await house.hass.async_block_till_done()
            assert undone["success"], undone
            assert _photo(house) == before
            again = await dp.async_undo(house.hass, done["replacement_id"])
            assert again == {"success": False, "error": "This replacement is unknown, or was already undone."}

    @pytest.mark.asyncio
    async def test_undo_never_loses_an_edit_made_since(self, tmp_path):
        async with _house(tmp_path, automations=AUTOMATIONS) as house:
            done = await dp.async_replace(house.hass, house.old.id, house.new.id, dry_run=False)
            path = house.files["automations.yaml"]
            path.write_text(path.read_text(encoding="utf-8") + "# later\n", encoding="utf-8")
            before = _photo(house)
            refused = await dp.async_undo(house.hass, done["replacement_id"])
            assert not refused["success"] and "automations.yaml" in refused["error"]
            assert _photo(house) == before

    @pytest.mark.asyncio
    @pytest.mark.parametrize("step", ["files", "names", "dashboard", "reload"])
    async def test_a_failure_at_any_step_puts_everything_back(self, tmp_path, step):
        async with _house(tmp_path, automations=AUTOMATIONS, scenes="""\
- id: s
  name: Evening
  entities:
    light.bulb_7: "on"
""") as house:
            before = _photo(house)
            boom = OSError("disk full")
            if step == "files":
                real, calls = dp.atomic_write, []

                def _write(path, content, *args):
                    if path.endswith(".yaml") and (calls.append(path) or len(calls) == 2):
                        raise boom
                    return real(path, content, *args)

                broken = patch.object(dp, "atomic_write", _write)
            elif step == "names":
                real_rename, renamed = dp._Runner._rename, []

                async def _rename(self, entity_id, name):
                    renamed.append(name)
                    if len(renamed) == 3:
                        raise boom
                    await real_rename(self, entity_id, name)

                broken = patch.object(dp._Runner, "_rename", _rename)
            elif step == "dashboard":
                real_save, saves = house.dashboard.async_save, []

                async def _save(config):
                    saves.append(config)
                    if len(saves) == 1:
                        raise boom
                    await real_save(config)

                broken = patch.object(house.dashboard, "async_save", _save)
            else:
                broken = patch.object(dp._Runner, "_reload", AsyncMock(side_effect=[boom, None]))
            with broken:
                result = await dp.async_replace(house.hass, house.old.id, house.new.id, dry_run=False)
            await house.hass.async_block_till_done()
            assert result == {"success": False, "error":
                              "The replacement failed, and everything was put back as it was. Error: disk full"}
            assert _photo(house) == before
            assert list((tmp_path / ".haca_backups" / "replacements").iterdir()) == []

    @pytest.mark.asyncio
    async def test_a_power_cut_in_the_middle_can_be_undone(self, tmp_path):
        """What is on disk before the first change is enough to go back."""
        async with _house(tmp_path, automations=AUTOMATIONS) as house:
            before = _photo(house)
            real, renamed = dp._Runner._rename, []

            class PowerCut(BaseException):
                pass

            async def _rename(self, entity_id, name):
                renamed.append(name)
                if len(renamed) == 3:
                    raise PowerCut
                await real(self, entity_id, name)

            with patch.object(dp._Runner, "_rename", _rename), pytest.raises(PowerCut):
                await dp.async_replace(house.hass, house.old.id, house.new.id, dry_run=False)
            assert _photo(house) != before
            [journal] = (tmp_path / ".haca_backups" / "replacements").iterdir()
            undone = await dp.async_undo(house.hass, journal.stem)
            await house.hass.async_block_till_done()
            assert undone["success"], undone
            assert _photo(house) == before

    @pytest.mark.asyncio
    async def test_one_refusal_and_nothing_is_written(self, tmp_path):
        async with _house(tmp_path, automations=AUTOMATIONS) as house:
            before = _photo(house)
            real = dp.async_validation_error

            async def _verdict(hass, domain, yaml, entry, key):
                if key == "2" and "bulb_7" not in str(entry):
                    return "no such thing"
                return await real(hass, domain, yaml, entry, key)

            with patch.object(dp, "async_validation_error", _verdict):
                shown = await dp.async_replace(house.hass, house.old.id, house.new.id)
                result = await dp.async_replace(house.hass, house.old.id, house.new.id, dry_run=False)
            assert shown["success"] and not shown["can_apply"]
            assert shown["refused"] == [
                {"where": "Already on the new one (automations.yaml)", "error": "no such thing"}]
            assert not result["success"] and "Already on the new one" in result["error"]
            assert _photo(house) == before

    @pytest.mark.asyncio
    async def test_an_automation_broken_before_does_not_stop_the_rest(self, tmp_path):
        broken = """\
- id: "9"
  alias: Broken for a year
  triggers:
    - trigger: state
      entity_id: light.bulb_7
      to: [
  actions: []
""".replace("to: [", "nonsense: 1")
        async with _house(tmp_path, automations=AUTOMATIONS + broken) as house:
            done = await dp.async_replace(house.hass, house.old.id, house.new.id, dry_run=False)
            assert done["success"], done
            assert [(i["where"], i["reason"]) for i in done["left"]] == [
                ("Broken for a year", "replace_already_refused")]
            assert house.files["automations.yaml"].read_text(encoding="utf-8").endswith(broken)

    @pytest.mark.asyncio
    async def test_what_was_agreed_to_is_what_is_done(self, tmp_path):
        async with _house(tmp_path, automations=AUTOMATIONS) as house:
            token = (await dp.async_replace(house.hass, house.old.id, house.new.id))["token"]
            path = house.files["automations.yaml"]
            path.write_text(path.read_text(encoding="utf-8").replace("22:00", "23:00"), encoding="utf-8")
            before = _photo(house)
            result = await dp.async_replace(house.hass, house.old.id, house.new.id, dry_run=False, token=token)
            assert not result["success"] and "changed since the preview" in result["error"]
            assert _photo(house) == before
            token = (await dp.async_replace(house.hass, house.old.id, house.new.id))["token"]
            assert (await dp.async_replace(
                house.hass, house.old.id, house.new.id, dry_run=False, token=token))["success"]

    @pytest.mark.asyncio
    async def test_the_user_chooses_the_pairs(self, tmp_path):
        async with _house(tmp_path) as house:
            shown = await dp.async_replace(
                house.hass, house.old.id, house.new.id, pairs={"sensor.kitchen_temperature": None})
            assert [p["old"]["entity_id"] for p in shown["pairs"]] == ["light.kitchen"]
            assert [(e["entity_id"], e["candidates"]) for e in shown["unpaired_old"]] == [
                ("sensor.kitchen_temperature", ["sensor.bulb_7_warmth"])]
            for wrong in ({"light.kitchen": "sensor.bulb_7_warmth"}, {"light.kitchen": "light.elsewhere"},
                          {"light.elsewhere": "light.bulb_7"}):
                result = await dp.async_replace(house.hass, house.old.id, house.new.id, pairs=wrong)
                assert not result["success"] and "cannot take the place" in result["error"], wrong

    @pytest.mark.asyncio
    async def test_devices_that_cannot_be_replaced(self, tmp_path):
        async with _house(tmp_path) as house:
            same = await dp.async_replace(house.hass, house.old.id, house.old.id)
            gone = await dp.async_replace(house.hass, "nope", house.new.id)
            assert same["error"] == "Choose two different devices."
            assert gone["error"] == "This device no longer exists in Home Assistant."

    @pytest.mark.asyncio
    async def test_a_second_replacement_finds_another_name(self, tmp_path):
        async with _house(tmp_path) as house:
            assert (await dp.async_replace(house.hass, house.old.id, house.new.id, dry_run=False))["success"]
            third = await _add_device(house.hass, "initech", "Lamp", [("light", "lamp", None, {})])
            shown = await dp.async_replace(house.hass, house.new.id, third.id)
            assert [p["old_becomes"] for p in shown["pairs"]] == ["light.kitchen_old_2"]


class TestDeviceBlocks:
    @pytest.mark.asyncio
    async def test_a_script_and_an_entity_without_a_match(self, tmp_path):
        """The block of the sensor stays as it was: Home Assistant would refuse
        the new device with the entity of the old one."""
        scripts = """\
night:
  alias: Night
  sequence:
    - condition: device
      device_id: OLD_DEVICE
      domain: sensor
      type: is_temperature
      entity_id: OLD_SENSOR
      above: 25
    - type: turn_off
      device_id: OLD_DEVICE
      entity_id: OLD_LAMP
      domain: light
    - action: homeassistant.turn_off
      target:
        device_id: [OLD_DEVICE, other]
    - event: haca_test
      event_data:
        about: OLD_DEVICE
"""
        async with _house(tmp_path, scripts=scripts) as house:
            done = await dp.async_replace(
                house.hass, house.old.id, house.new.id, dry_run=False,
                pairs={"sensor.kitchen_temperature": None})
            assert done["success"], done
            assert [(i["where"], i["reason"]) for i in done["left"]] == [("Night", "replace_unpaired")]
            assert house.files["scripts.yaml"].read_text(encoding="utf-8") == house.fill("""\
night:
  alias: Night
  sequence:
    - condition: device
      device_id: OLD_DEVICE
      domain: sensor
      type: is_temperature
      entity_id: OLD_SENSOR
      above: 25
    - action: light.turn_off
      target:
        entity_id: light.kitchen
    - action: homeassistant.turn_off
      target:
        device_id: [NEW_DEVICE, other]
    - event: haca_test
      event_data:
        about: NEW_DEVICE
""")
            assert house.reloads == ["script"]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("offered", [True, False])
    async def test_a_button_without_an_entity(self, tmp_path, offered):
        """It takes the new device if that one has the very same button."""
        import voluptuous as vol
        from homeassistant.components import device_automation as da
        from homeassistant.components.device_automation import helpers

        automations = """\
- id: b
  alias: Remote
  triggers:
    - trigger: device
      device_id: OLD_DEVICE
      domain: buttons
      type: pressed
      subtype: left
  actions: []
"""
        real = da.async_get_device_automation_platform

        async def _listed(hass, device_id):
            return [{"platform": "device", "domain": "buttons", "device_id": device_id, "type": "pressed",
                     "subtype": "left" if offered else "right", "metadata": {}}]

        async def _platform(hass, domain, kind):
            if domain in ("buttons", "globex") and kind is da.DeviceAutomationType.TRIGGER:
                return SimpleNamespace(TRIGGER_SCHEMA=vol.Schema(dict, extra=vol.ALLOW_EXTRA),
                                       async_get_triggers=_listed)
            return await real(hass, domain, kind)

        with patch.object(da, "async_get_device_automation_platform", _platform), \
                patch.object(helpers, "async_get_device_automation_platform", _platform):
            async with _house(tmp_path, automations=automations) as house:
                done = await dp.async_replace(house.hass, house.old.id, house.new.id, dry_run=False)
                assert done["success"], done
                text = house.files["automations.yaml"].read_text(encoding="utf-8")
                assert (house.new.id in text, house.old.id in text) == (offered, not offered)
                assert [i["reason"] for i in done["left"]] == ([] if offered else ["replace_not_offered"])


class TestAroundTheDevice:
    @pytest.mark.asyncio
    async def test_a_helper_stays_on_the_name(self, tmp_path):
        """Home Assistant makes it follow the entity it was on, to `_old`."""
        from homeassistant.helpers import entity_registry as er

        async with _house(tmp_path) as house:
            entry = _config_entry("threshold", "hot", title="Hot", options={
                "entity_id": "sensor.kitchen_temperature", "hysteresis": 0.0, "upper": 19.0,
                "lower": None, "name": "Hot"})
            await house.hass.config_entries.async_add(entry)
            await house.hass.async_block_till_done()
            # Home Assistant files it under the device of its source.
            helper = er.async_get(house.hass).async_get("binary_sensor.kitchen_hot")
            assert helper.device_id == house.old.id
            assert house.hass.states.get(helper.entity_id).state == "on"
            before = _photo(house)

            shown = await dp.async_replace(house.hass, house.old.id, house.new.id)
            assert shown["unpaired_old"] == []
            done = await dp.async_replace(house.hass, house.old.id, house.new.id, dry_run=False)
            await house.hass.async_block_till_done()
            assert done["success"] and [h["title"] for h in done["helpers"]] == ["Hot"]
            assert entry.options["entity_id"] == "sensor.kitchen_temperature"
            helper = er.async_get(house.hass).async_get("binary_sensor.kitchen_hot")
            assert helper.device_id == house.new.id
            state = house.hass.states.get(helper.entity_id)
            assert (state.state, state.attributes["entity_id"]) == ("on", "sensor.kitchen_temperature")

            assert (await dp.async_undo(house.hass, done["replacement_id"]))["success"]
            await house.hass.async_block_till_done()
            assert _photo(house) == before

    @pytest.mark.asyncio
    async def test_a_block_on_the_entity_of_a_helper_names_that_entity(self, tmp_path):
        async with _house(tmp_path) as house:
            from homeassistant.helpers import entity_registry as er

            await house.hass.config_entries.async_add(_config_entry("threshold", "hot", options={
                "entity_id": "sensor.kitchen_temperature", "hysteresis": 0.0, "upper": 19.0,
                "lower": None, "name": "Hot"}))
            await house.hass.async_block_till_done()
            hot = er.async_get(house.hass).async_get("binary_sensor.kitchen_hot").id
            house.files["automations.yaml"].write_text(
                f"- id: h\n  alias: Hot\n  triggers:\n    - trigger: device\n      device_id: {house.old.id}\n"
                f"      domain: binary_sensor\n      type: turned_on\n      entity_id: {hot}\n  actions: []\n",
                encoding="utf-8")
            shown = await dp.async_replace(house.hass, house.old.id, house.new.id)
            assert shown["left"] == [] and "entity_id: binary_sensor.kitchen_hot" in shown["files"][0]["diff"]

    @pytest.mark.asyncio
    async def test_an_integration_that_only_names_the_entity_is_left_running(self, tmp_path):
        """A HomeKit bridge lists the lamp by its name, which does not change."""
        async with _house(tmp_path) as house:
            bridge = _config_entry("bridge", "bridge", options={"include": ["light.kitchen"], "port": 1})
            moved = _config_entry("moved", "moved", options={"include": ["light.bulb_7"], "port": 2})
            for entry in (bridge, moved):
                house.hass.config_entries._entries[entry.entry_id] = entry
            real, updated = house.hass.config_entries.async_update_entry, []
            with patch.object(house.hass.config_entries, "async_update_entry",
                              lambda entry, **kw: (updated.append(entry.domain), real(entry, **kw))):
                done = await dp.async_replace(house.hass, house.old.id, house.new.id, dry_run=False)
            assert done["success"] and [h["title"] for h in done["helpers"]] == ["moved"]
            assert updated == ["moved"]
            assert dict(moved.options) == {"include": ["light.kitchen"], "port": 2}

    @pytest.mark.asyncio
    async def test_the_sockets_of_a_power_strip_follow_their_entity(self, tmp_path):
        """Home Assistant files each socket as a child device since 2026.9."""
        from homeassistant.helpers import device_registry as dr, entity_registry as er

        devices = dr.async_get
        if not hasattr(dr.DeviceRegistry, "async_get_or_create_child"):
            pytest.skip("no child devices in this Home Assistant")
        async with _house(tmp_path) as house:
            entities, sockets = er.async_get(house.hass), {}
            for device, brand in ((house.old, "acme"), (house.new, "globex")):
                child = devices(house.hass).async_get_or_create_child(
                    config_entry_id=brand, identifiers={(brand, "left")}, name="Left",
                    parent_device_id=device.id)
                entry = entities.async_get_or_create(
                    "switch", brand, "left", device_id=child.id, original_name="Left",
                    config_entry=house.hass.config_entries.async_get_entry(brand),
                    suggested_object_id=f"{brand}_left")
                sockets[brand] = (child.id, entry.id)
            house.files["scripts.yaml"] = tmp_path / "scripts.yaml"
            (tmp_path / "configuration.yaml").write_text("script: !include scripts.yaml\n", encoding="utf-8")
            (tmp_path / "scripts.yaml").write_text(
                f"s:\n  sequence:\n    - event: x\n      event_data:\n        about: {sockets['acme'][0]}\n",
                encoding="utf-8")
            done = await dp.async_replace(house.hass, house.old.id, house.new.id, dry_run=False)
            assert done["success"], done
            assert entities.async_get("switch.acme_left").id == sockets["globex"][1]
            assert sockets["globex"][0] in (tmp_path / "scripts.yaml").read_text(encoding="utf-8")

    @pytest.mark.asyncio
    async def test_the_room_the_labels_and_the_names_follow(self, tmp_path):
        from homeassistant.helpers import area_registry as ar, device_registry as dr, entity_registry as er

        async with _house(tmp_path) as house:
            hass = house.hass
            _create_labels(hass, "night", "main", "mine")
            area = ar.async_get(hass).async_create("Kitchen").id
            devices, entities = dr.async_get(hass), er.async_get(hass)
            devices.async_update_device(house.old.id, area_id=area, labels={"main"}, name_by_user="Ceiling")
            devices.async_update_device(house.new.id, labels={"mine"})
            entities.async_update_entity(house.old.lamp, name="Big light", icon="mdi:lamp", labels={"night"},
                                         aliases=[*entities.async_get(house.old.lamp).aliases, "the sun"])
            entities.async_update_entity(house.new.lamp, icon="mdi:chosen")
            entities.async_update_entity_options(house.old.lamp, "conversation", {"should_expose": True})
            entities.async_update_entity_options(house.new.lamp, "conversation", {"should_expose": False})
            before = _photo(house)

            done = await dp.async_replace(hass, house.old.id, house.new.id, dry_run=False)
            assert done["success"], done
            device, lamp = devices.async_get(house.new.id), entities.async_get("light.kitchen")
            assert (device.area_id, device.labels, device.name_by_user) == (area, {"main", "mine"}, "Ceiling")
            assert devices.async_get(house.old.id).name_by_user == "Ceiling (old)"
            assert (lamp.name, lamp.icon, lamp.labels) == ("Big light", "mdi:chosen", {"night"})
            assert "the sun" in lamp.aliases and lamp.options["conversation"] == {"should_expose": True}

            assert (await dp.async_undo(hass, done["replacement_id"]))["success"]
            await hass.async_block_till_done()
            assert _photo(house) == before

    @pytest.mark.asyncio
    async def test_a_room_already_chosen_is_kept(self, tmp_path):
        from homeassistant.helpers import area_registry as ar, device_registry as dr

        async with _house(tmp_path) as house:
            kitchen, hall = (ar.async_get(house.hass).async_create(n).id for n in ("Kitchen", "Hall"))
            dr.async_get(house.hass).async_update_device(house.old.id, area_id=kitchen)
            dr.async_get(house.hass).async_update_device(house.new.id, area_id=hall, name_by_user="Mine")
            assert (await dp.async_replace(house.hass, house.old.id, house.new.id, dry_run=False))["success"]
            device = dr.async_get(house.hass).async_get(house.new.id)
            assert (device.area_id, device.name_by_user) == (hall, "Mine")

    @pytest.mark.asyncio
    async def test_what_cannot_be_written_is_named_with_its_line(self, tmp_path):
        async with _house(tmp_path, automations="""\
- id: s
  alias: With a secret
  triggers:
    - trigger: state
      entity_id: light.bulb_7
  actions:
    - action: notify.me
      data: {message: !secret text}
""") as house:
            (tmp_path / "templates.yaml").write_text(
                f"# light.bulb_7\n- a: light.bulb_7_2\n- b: light.bulb_7\n- c: {house.old.id}\n"
                "- topic: 00:15:8d:00:01/action\n", encoding="utf-8")
            (tmp_path / "custom_components").mkdir()
            (tmp_path / "custom_components" / "x.yaml").write_text("light.bulb_7", encoding="utf-8")
            house.hass.states.async_set("person.jo", "home", {
                "friendly_name": "Jo", "device_trackers": ["light.bulb_7"]})
            shown = await dp.async_replace(house.hass, house.old.id, house.new.id)
            assert [i["where"] for i in shown["left"]] == [
                "automations.yaml:5", "templates.yaml:3", "templates.yaml:4", "templates.yaml:5", "Jo"]
            assert shown["can_apply"] and "secret" not in json.dumps(shown["left"])

    @pytest.mark.asyncio
    async def test_the_energy_settings_follow(self, tmp_path):
        from homeassistant.components.energy.data import async_get_manager

        async with _house(tmp_path) as house:
            house.hass.config.components.add("energy")
            manager = await async_get_manager(house.hass)
            wanted = {"device_consumption": [{"stat_consumption": "sensor.bulb_7_warmth"}]}
            await manager.async_update(wanted)
            done = await dp.async_replace(house.hass, house.old.id, house.new.id, dry_run=False)
            assert done["success"], done
            assert manager.data["device_consumption"] == [{"stat_consumption": "sensor.kitchen_temperature"}]
            assert (await dp.async_undo(house.hass, done["replacement_id"]))["success"]
            assert manager.data["device_consumption"] == wanted["device_consumption"]


async def _automations(house, *configs, **more):
    """Real automations, which say when they start. The others of the file are left out."""
    from homeassistant.setup import async_setup_component

    hass, started = house.hass, []
    hass.services.async_remove("automation", "reload")
    hass.bus.async_listen("started", lambda event: started.append(event.data["name"]))
    for domain, config in more.items():
        assert await async_setup_component(hass, domain, {domain: config})
    assert await async_setup_component(hass, "automation", {"automation": [
        {"id": name, "alias": name, "triggers": triggers,
         "actions": [{"event": "started", "event_data": {"name": name}}, *actions]}
        for name, triggers, *actions in configs
    ]})
    await hass.async_block_till_done()
    return started


def _on(entity_id):
    return {"trigger": "state", "entity_id": entity_id, "to": "on"}


class TestAutomationsMeanwhile:
    """A name that loses its state and finds it again looks like a lamp just lit."""

    @pytest.mark.asyncio
    async def test_nothing_starts_and_everything_is_on_again(self, tmp_path):
        async with _house(tmp_path) as house:
            hass = house.hass
            started = await _automations(
                house,
                ("direct", [_on("light.kitchen")]),
                ("new_name", [_on("light.bulb_7")]),
                ("number", [{"trigger": "numeric_state", "entity_id": "sensor.kitchen_temperature", "above": 5}]),
                ("text", [{"trigger": "template", "value_template": "{{ is_state(\n'light.kitchen', 'on') }}"}]),
                ("group", [_on("group.lamps")]),
                ("group_of_groups", [_on("group.house")]),
                ("template_entity", [_on("binary_sensor.lit")]),
                ("watcher", [{"trigger": "state", "entity_id": "automation.direct", "to": "off"}]),
                ("switched_off", [_on("light.kitchen")]),
                ("elsewhere", [_on("light.other")], {"action": "homeassistant.turn_on",
                                                     "target": {"entity_id": "light.kitchen"}}),
                group={"lamps": {"entities": ["light.kitchen"]}, "house": {"entities": ["group.lamps"]}},
                template=[{"binary_sensor": [{"name": "Lit", "state": "{{ states.light.kitchen.state == 'on' }}"}]}],
            )
            assert hass.states.get("binary_sensor.lit").state == hass.states.get("group.house").state == "on"
            await hass.services.async_call(
                "automation", "turn_off", {"entity_id": "automation.switched_off"}, blocking=True)
            await hass.async_block_till_done()
            started.clear()
            before = {state.entity_id: state.state for state in hass.states.async_all("automation")}
            changes = []
            hass.bus.async_listen("state_changed", lambda event: changes.append(event.data["entity_id"]))

            preview = await dp.async_replace(hass, house.old.id, house.new.id)
            paused = [item["entity_id"] for item in preview["paused"]]
            assert set(paused) == before.keys() - {"automation.switched_off", "automation.elsewhere"}
            assert paused.index("automation.watcher") > paused.index("automation.direct")

            done = await dp.async_replace(hass, house.old.id, house.new.id, dry_run=False)
            await hass.async_block_till_done()
            assert done["success"], done
            assert started == []
            assert {state.entity_id: state.state for state in hass.states.async_all("automation")} == before
            assert not {"automation.elsewhere", "automation.switched_off"} & set(changes)

            undone = await dp.async_undo(hass, done["replacement_id"])
            await hass.async_block_till_done()
            assert undone["success"], undone
            assert started == []
            assert {state.entity_id: state.state for state in hass.states.async_all("automation")} == before

            hass.states.async_set("light.kitchen", "off")
            hass.states.async_set("light.kitchen", "on")
            await hass.async_block_till_done()
            assert {"direct", "text", "group", "group_of_groups", "template_entity"} <= set(started)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("error", [OSError("disk full"), asyncio.CancelledError()])
    async def test_a_failure_or_a_stopped_script_leaves_them_on(self, tmp_path, error):
        async with _house(tmp_path) as house:
            started = await _automations(house, ("direct", [_on("light.kitchen")]))
            before = _photo(house)
            with patch.object(dp._Runner, "_reload", AsyncMock(side_effect=[error, None])):
                asked = dp.async_replace(house.hass, house.old.id, house.new.id, dry_run=False)
                if isinstance(error, asyncio.CancelledError):
                    with pytest.raises(asyncio.CancelledError):
                        await asked
                else:
                    assert not (await asked)["success"]
            await house.hass.async_block_till_done()
            assert _photo(house) == before
            assert house.hass.states.get("automation.direct").state == "on" and started == []
            assert list((tmp_path / ".haca_backups" / "replacements").iterdir()) == []

    @pytest.mark.asyncio
    async def test_after_a_power_cut_the_undo_turns_them_on(self, tmp_path):
        class PowerCut(BaseException):
            pass

        async with _house(tmp_path) as house:
            started = await _automations(house, ("direct", [_on("light.kitchen")]))
            with patch.object(dp._Runner, "_reload", AsyncMock(side_effect=PowerCut)), pytest.raises(PowerCut):
                await dp.async_replace(house.hass, house.old.id, house.new.id, dry_run=False)
            assert house.hass.states.get("automation.direct").state == "off"
            [journal] = (tmp_path / ".haca_backups" / "replacements").iterdir()
            assert (await dp.async_undo(house.hass, journal.stem))["success"]
            await house.hass.async_block_till_done()
            assert house.hass.states.get("automation.direct").state == "on" and started == []

    @pytest.mark.asyncio
    async def test_one_turned_off_since_stays_off_after_an_undo(self, tmp_path):
        async with _house(tmp_path) as house:
            await _automations(house, ("direct", [_on("light.kitchen")]))
            done = await dp.async_replace(house.hass, house.old.id, house.new.id, dry_run=False)
            await house.hass.services.async_call(
                "automation", "turn_off", {"entity_id": "automation.direct"}, blocking=True)
            assert (await dp.async_undo(house.hass, done["replacement_id"]))["success"]
            assert house.hass.states.get("automation.direct").state == "off"


class TestHistory:
    @staticmethod
    async def _seen(hass, entity_id):
        """The states and the statistics recorded under a name."""
        from homeassistant.components.recorder import history, statistics
        from homeassistant.helpers.recorder import get_instance
        from homeassistant.util import dt as dt_util

        await hass.async_block_till_done()
        instance = get_instance(hass)
        await hass.async_add_executor_job(instance.block_till_done)
        start = dt_util.utcnow() - timedelta(days=2)
        states = await instance.async_add_executor_job(
            lambda: history.state_changes_during_period(hass, start, entity_id=entity_id))
        rows = await instance.async_add_executor_job(
            lambda: statistics.statistics_during_period(hass, start, None, {entity_id}, "hour", None, {"mean"}))
        return ([s.state for s in states.get(entity_id, [])], [r["mean"] for r in rows.get(entity_id, [])])

    @pytest.mark.asyncio
    async def test_the_new_device_continues_the_curve_of_the_old_one(self, tmp_path):
        from homeassistant.components.recorder.statistics import async_import_statistics
        from homeassistant.helpers import entity_registry as er
        from homeassistant.util import dt as dt_util

        async with _house(tmp_path, recorder=True) as house:
            hass = house.hass
            hour = dt_util.utcnow().replace(minute=0, second=0, microsecond=0) - timedelta(hours=5)
            for entity_id, mean in (("sensor.kitchen_temperature", 18.0), ("sensor.bulb_7_warmth", 30.0)):
                async_import_statistics(hass, {
                    "mean_type": 1, "has_mean": True, "has_sum": False, "name": None, "source": "recorder",
                    "statistic_id": entity_id, "unit_class": "temperature", "unit_of_measurement": "°C",
                }, [{"start": hour, "mean": mean}])
            attributes = hass.states.get("sensor.kitchen_temperature").attributes
            hass.states.async_set("sensor.kitchen_temperature", "18", attributes)
            hass.states.async_set("sensor.bulb_7_warmth", "30", attributes)
            assert await self._seen(hass, "sensor.kitchen_temperature") == (["20", "18"], [18.0])

            done = await dp.async_replace(hass, house.old.id, house.new.id, dry_run=False)
            assert done["success"] and "sensor.kitchen_temperature" in done["history"], done
            states, means = await self._seen(hass, "sensor.kitchen_temperature")
            # What the old one measured, then what the new one does under its name.
            assert states[:2] == ["20", "18"] and "30" not in states and means == [18.0]
            assert (await self._seen(hass, "sensor.kitchen_temperature_old"))[1] == [30.0]
            hass.states.async_set("sensor.kitchen_temperature", "21", attributes)
            assert (await self._seen(hass, "sensor.kitchen_temperature"))[0][-1] == "21"

            assert (await dp.async_undo(hass, done["replacement_id"]))["success"]
            states, means = await self._seen(hass, "sensor.kitchen_temperature")
            assert states[:2] == ["20", "18"] and means == [18.0]
            assert (await self._seen(hass, "sensor.bulb_7_warmth"))[1] == [30.0]
            assert er.async_get(hass).async_get("sensor.bulb_7_warmth").device_id == house.new.id


# ═══════════════════════════════════════════════════════════════════════════
# Which devices are offered, and which replacements can be undone
# ═══════════════════════════════════════════════════════════════════════════

class _Index:
    """What the last scan knows: device → who names it, and through what."""

    def __init__(self, uses):
        self._uses = {f"device:{key}": found for key, found in uses.items()}

    def get(self, key):
        return SimpleNamespace(type=key.partition(":")[0]) if key in self._uses or ":" not in key or (
            key.startswith("area:")) else None

    def who_uses(self, key):
        return [SimpleNamespace(node_id="automation.a", via=via) for via in self._uses[key]]


def _set_date(hass, device, days):
    """As if the device had been added so many days ago; None for before Home Assistant kept it."""
    import attr
    from homeassistant.helpers import device_registry as dr
    from homeassistant.util import dt as dt_util

    registry = dr.async_get(hass)
    when = dt_util.utc_from_timestamp(0) if days is None else dt_util.utcnow() - timedelta(days=days)
    devices = getattr(registry, "_devices", registry.devices)
    devices[device.id] = attr.evolve(registry.async_get(device.id), created_at=when)


class TestCandidates:
    @pytest.mark.asyncio
    async def test_the_likeliest_comes_first(self, tmp_path):
        """Recent or unused, then those at work, then those that do not answer."""
        from homeassistant.helpers import area_registry as ar, device_registry as dr

        lamp = [("light", "lamp", None, {})]
        async with _house(tmp_path) as house:
            hass = house.hass
            both = await _add_device(hass, "globex", "Twin", [*lamp, (
                "sensor", "temperature", "T", dict(TEMPERATURE))])
            busy = await _add_device(hass, "globex", "Busy", list(lamp), manufacturer="Globex", model="B2")
            dead = await _add_device(hass, "globex", "Dead", list(lamp))
            hass.states.async_set(dead.lamp, "unavailable")
            # A thermometer alone is no lamp, and a service is no device.
            await _add_device(hass, "globex", "Probe", [("sensor", "t", "T", dict(TEMPERATURE))])
            await _add_device(hass, "globex", "Cloud", list(lamp), entry_type=dr.DeviceEntryType.SERVICE)
            off = await _add_device(hass, "globex", "Off", list(lamp))
            dr.async_get(hass).async_update_device(off.id, disabled_by=dr.DeviceEntryDisabler.USER)
            area = ar.async_get(hass).async_create("Hall")
            dr.async_get(hass).async_update_device(busy.id, area_id=area.id)
            for device, days in ((house.new, 400), (both, 2), (busy, 90), (dead, 1)):
                _set_date(hass, device, days)

            index = _Index({house.new.id: [f"area:{area.id}"], busy.id: [None], dead.id: []})
            found = await dp.async_candidates(hass, house.old.id, index=index)
            assert found["success"] and found["old"] == {"id": house.old.id, "name": "Kitchen"}
            assert [(d["name"], d["used"], d["unavailable"]) for d in found["devices"]] == [
                ("Twin", None, False),      # added after the last scan
                ("Bulb 7", False, False),   # its room is targeted, not the lamp
                ("Busy", True, False),
                ("Dead", False, True),
            ]
            shown = found["devices"][2]
            assert (shown["area"], shown["model"]) == ("Hall", "Globex B2") and shown["added"]
            assert json.dumps(found)

    @pytest.mark.asyncio
    async def test_a_date_that_was_never_kept_is_not_shown(self, tmp_path):
        async with _house(tmp_path) as house:
            _set_date(house.hass, house.new, None)
            [device] = (await dp.async_candidates(house.hass, house.old.id))["devices"]
            assert device["added"] is None and device["used"] is None

    @pytest.mark.asyncio
    async def test_a_remote_without_entities_is_offered_every_device(self, tmp_path):
        from homeassistant.helpers import device_registry as dr

        async with _house(tmp_path) as house:
            remote = dr.async_get(house.hass).async_get_or_create(
                config_entry_id="acme", identifiers={("acme", "remote")}, name="Remote")
            found = await dp.async_candidates(house.hass, remote.id)
            assert {device["name"] for device in found["devices"]} == {"Kitchen", "Bulb 7"}

    @pytest.mark.asyncio
    async def test_a_device_that_is_gone(self, tmp_path):
        async with _house(tmp_path) as house:
            found = await dp.async_candidates(house.hass, "nothing")
            assert found == {"success": False, "error": "This device no longer exists in Home Assistant."}


class TestWhatCanBeUndone:
    @pytest.mark.asyncio
    async def test_the_list_holds_each_until_it_is_undone(self, tmp_path):
        async with _house(tmp_path) as house:
            assert await dp.async_replacements(house.hass) == []
            done = await dp.async_replace(house.hass, house.old.id, house.new.id, dry_run=False)
            [one] = await dp.async_replacements(house.hass)
            assert (one["id"], one["old"], one["new"]) == (done["replacement_id"], "Kitchen", "Bulb 7")
            assert abs(datetime.now(timezone.utc) - datetime.fromisoformat(one["date"])) < timedelta(minutes=1)
            assert (await dp.async_undo(house.hass, one["id"]))["success"]
            assert await dp.async_replacements(house.hass) == []

    @pytest.mark.asyncio
    async def test_not_once_the_old_device_is_deleted(self, tmp_path):
        """Everything would name a device that is gone."""
        from homeassistant.helpers import device_registry as dr

        async with _house(tmp_path, automations=AUTOMATIONS) as house:
            done = await dp.async_replace(house.hass, house.old.id, house.new.id, dry_run=False)
            dr.async_get(house.hass).async_remove_device(house.old.id)
            before = house.files["automations.yaml"].read_bytes()
            assert await dp.async_replacements(house.hass) == []
            undone = await dp.async_undo(house.hass, done["replacement_id"])
            assert undone == {"success": False, "error": "This device no longer exists in Home Assistant."}
            assert house.files["automations.yaml"].read_bytes() == before
            assert "light.kitchen" in _names(house.hass, house.new)


class TestTheToolOfAnAgent:
    @pytest.mark.asyncio
    async def test_it_lists_then_previews_and_never_changes_anything(self, tmp_path):
        from custom_components.config_auditor.mcp_server import MCP_TOOLS, TOOL_HANDLERS

        tool = TOOL_HANDLERS["haca_replace_device"]
        assert next(t for t in MCP_TOOLS if t["name"] == "haca_replace_device")["access"] == "read"
        async with _house(tmp_path, automations=AUTOMATIONS) as house:
            before = _photo(house)
            listed = await tool(house.hass, {"old_device": "light.kitchen"})
            assert [device["id"] for device in listed["candidates"]] == [house.new.id]
            # Whatever it is asked: `dry_run` is no argument of this tool.
            shown = await tool(house.hass, {
                "old_device": "kitchen", "new_device": house.new.id, "dry_run": False,
                "pairs": {"sensor.kitchen_temperature": None}})
            assert shown["dry_run"] and [pair["old"]["entity_id"] for pair in shown["pairs"]] == ["light.kitchen"]
            assert "token" not in shown and "diff" in shown["files"][0] and "diff" not in shown["stores"][0]
            assert _photo(house) == before and await dp.async_replacements(house.hass) == []

    @pytest.mark.asyncio
    async def test_a_name_that_says_too_little(self, tmp_path):
        from custom_components.config_auditor.mcp_server.tools_audit import _tool_replace_device as tool

        async with _house(tmp_path) as house:
            twin = await _add_device(house.hass, "other", "Bulb 7", [("light", "lamp", None, {})])
            assert "old_device" in (await tool(house.hass, {}))["error"]
            assert "No device 'Attic'" in (await tool(house.hass, {"old_device": "Attic"}))["error"]
            error = (await tool(house.hass, {"old_device": house.old.id, "new_device": "Bulb 7"}))["error"]
            assert twin.id in error and house.new.id in error
            assert "different devices" in (await tool(
                house.hass, {"old_device": house.old.id, "new_device": house.old.id}))["error"]


# ═══════════════════════════════════════════════════════════════════════════
# The service and the panel's command
# ═══════════════════════════════════════════════════════════════════════════

class TestCalls:
    @pytest.mark.asyncio
    async def test_the_service_previews_unless_told_otherwise(self, tmp_path):
        from custom_components.config_auditor import services
        from custom_components.config_auditor.const import DOMAIN

        async with _house(tmp_path, automations=AUTOMATIONS) as house:
            house.hass.data[DOMAIN] = {"e1": {"coordinator": SimpleNamespace(data=None)}}
            await services.async_setup_services(house.hass, SimpleNamespace(entry_id="e1", options={}))

            async def _call(service, **data):
                return await house.hass.services.async_call(
                    DOMAIN, service, data, blocking=True, return_response=True)

            devices = {"old_device": house.old.id, "new_device": house.new.id}
            shown = await _call("replace_device", **devices, pairs={"sensor.kitchen_temperature": None})
            assert shown["dry_run"] and len(shown["pairs"]) == 1
            done = await _call("replace_device", **devices, dry_run=False)
            assert done["message"] == "Bulb 7 has taken the place of Kitchen."
            undone = await _call("undo_replace_device", replacement_id=done["replacement_id"])
            assert undone == {"success": True, "message": "Kitchen is back in its place, as before the replacement."}

    @pytest.mark.asyncio
    async def test_the_command_of_the_panel(self, tmp_path):
        import inspect

        from custom_components.config_auditor import websocket
        from custom_components.config_auditor.const import DOMAIN

        async with _house(tmp_path) as house:
            index = SimpleNamespace(
                get=lambda key: SimpleNamespace(id=key, type="automation", name=f"<{key}>"),
                who_uses=lambda key: [SimpleNamespace(node_id="automation.a")])
            house.hass.data[DOMAIN] = {"e1": {"coordinator": SimpleNamespace(data={"reference_index": index})}}
            connection = MagicMock()
            connection.context.return_value = None
            with patch.object(websocket, "_get_coordinator", return_value=(
                    None, house.hass.data[DOMAIN]["e1"]["coordinator"])):
                await inspect.unwrap(websocket.handle_replace_device)(house.hass, connection, {
                    "id": 1, "old_device": house.old.id, "new_device": house.new.id, "dry_run": True,
                    "pairs": {"light.kitchen": None}})
            shown = connection.send_result.call_args.args[1]
            assert [(e["entity_id"], e["used_by"]) for e in shown["unpaired_old"]] == [
                ("light.kitchen", [{"id": "automation.a", "type": "automation", "name": "<automation.a>"}])]

    @pytest.mark.parametrize("wrong", ["../../secrets", "20261231_101500/../x", ""])
    def test_a_replacement_id_is_no_path(self, tmp_path, wrong):
        (tmp_path / "secrets.json").write_text("{}", encoding="utf-8")
        assert dp._load_journal(str(tmp_path / "a" / "b"), wrong) is None
