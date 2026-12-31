"""What a target reaches: the entities behind a device, a room, a floor or a label.

Home Assistant decides, and this follows it (``homeassistant.helpers.target``,
which the tests compare it with). The checks and the reference index both read
it here, so that an entity the sheet of a room says is used is not called unused
by a check.

``registry_readers`` runs on the event loop. ``Targets`` never sees ``hass``: it
can be filled and asked in the executor.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator
from typing import Any

from homeassistant.core import HomeAssistant

from .registry_utils import iter_devices

# The fields of a `target:`.
DEVICE_ID = "device_id"
AREA_ID = "area_id"
FLOOR_ID = "floor_id"
LABEL_ID = "label_id"


def registry_readers(hass: HomeAssistant) -> dict[str, Callable[[], list]]:
    """One function per registry, so that a registry that fails costs only itself."""
    from homeassistant.helpers import (
        area_registry as ar,
        device_registry as dr,
        entity_registry as er,
    )

    def _devices() -> list:
        registry = dr.async_get(hass)
        # Home Assistant keeps the child devices apart, on recent versions.
        return [*iter_devices(registry), *(getattr(registry, "child_devices", None) or ())]

    # Home Assistant has floors and labels since 2024.4 only. Before, there is
    # none to read, which is no failure.
    def _floors() -> list:
        try:
            from homeassistant.helpers import floor_registry as fr
        except ImportError:
            return []
        return list(fr.async_get(hass).async_list_floors())

    def _labels() -> list:
        try:
            from homeassistant.helpers import label_registry as lr
        except ImportError:
            return []
        return list(lr.async_get(hass).async_list_labels())

    return {
        "floors": _floors,
        "areas": lambda: list(ar.async_get(hass).async_list_areas()),
        "labels": _labels,
        "devices": _devices,
        "entities": lambda: list(er.async_get(hass).entities.values()),
    }


class Targets:
    """Filled from the registries, then asked what is behind a target."""

    def __init__(self) -> None:
        self.device_ids: set[str] = set()
        self._children: dict[str, list[str]] = defaultdict(list)
        # A device that belonged to several integrations is one device for each
        # since 2026.9, and an automation may still name the old id.
        self._split_devices: dict[str, list[str]] = defaultdict(list)
        self._entries_by_device: dict[str, list[Any]] = defaultdict(list)
        self._entries_by_area: dict[str, list[Any]] = defaultdict(list)
        self._devices_by_area: dict[str, list[str]] = defaultdict(list)
        self._areas_by_floor: dict[str, list[str]] = defaultdict(list)
        self._entries_by_label: dict[str, list[Any]] = defaultdict(list)
        self._devices_by_label: dict[str, list[str]] = defaultdict(list)
        self._areas_by_label: dict[str, list[str]] = defaultdict(list)
        self._found: dict[tuple[str, str], frozenset[str]] = {}

    # ── Filling ──────────────────────────────────────────────────────────

    def add_areas(self, areas: Iterable[Any]) -> None:
        for area in areas:
            if floor_id := getattr(area, "floor_id", None):
                self._areas_by_floor[floor_id].append(area.id)
            for label in getattr(area, "labels", None) or ():
                self._areas_by_label[label].append(area.id)

    def add_devices(self, devices: Iterable[Any]) -> dict[str, str | None]:
        """Returns the room of each device: a child device without one is in its
        parent's."""
        devices = list(devices)
        own_area = {device.id: getattr(device, "area_id", None) for device in devices}
        rooms: dict[str, str | None] = {}
        for device in devices:
            self.device_ids.add(device.id)
            parent = getattr(device, "parent_device_id", None)
            area_id = rooms[device.id] = own_area[device.id] or own_area.get(parent)
            if area_id:
                self._devices_by_area[area_id].append(device.id)
            if parent:
                self._children[parent].append(device.id)
            if former := getattr(device, "composite_device_id", None):
                self._split_devices[former].append(device.id)
            for label in getattr(device, "labels", None) or ():
                self._devices_by_label[label].append(device.id)
        return rooms

    def add_entities(self, entries: Iterable[Any]) -> None:
        for entry in entries:
            if device_id := getattr(entry, "device_id", None):
                self._entries_by_device[device_id].append(entry)
            if area_id := getattr(entry, "area_id", None):
                self._entries_by_area[area_id].append(entry)
            for label in getattr(entry, "labels", None) or ():
                self._entries_by_label[label].append(entry)

    # ── Asking ───────────────────────────────────────────────────────────

    def named(self, target_field: str, value: str) -> list[str]:
        """What a value names: itself, or the devices an old id was split into."""
        if target_field == DEVICE_ID and value not in self.device_ids:
            return self._split_devices.get(value, [value])
        return [value]

    def entities(self, target_field: str, value: str) -> frozenset[str]:
        """The entities behind one target, of every domain."""
        if (target_field, value) not in self._found:
            self._found[target_field, value] = frozenset(
                entity_id for key in self.named(target_field, value)
                for entity_id in self._behind(target_field, key)
            )
        return self._found[target_field, value]

    def _behind(self, target_field: str, key: str) -> Iterator[str]:
        if target_field == DEVICE_ID:
            for device_id in (key, *self._children.get(key, ())):
                yield from self._targetable(self._entries_by_device.get(device_id, ()))
        elif target_field == AREA_ID:
            yield from self._targetable(self._entries_by_area.get(key, ()))
            for device_id in self._devices_by_area.get(key, ()):
                yield from self._targetable(
                    entry for entry in self._entries_by_device.get(device_id, ())
                    if not getattr(entry, "area_id", None)
                )
        elif target_field == FLOOR_ID:
            for area_id in self._areas_by_floor.get(key, ()):
                yield from self._behind(AREA_ID, area_id)
        elif target_field == LABEL_ID:
            # A label on the entity itself reaches a diagnostic sensor too.
            yield from self._targetable(self._entries_by_label.get(key, ()), primary_only=False)
            for device_id in self._devices_by_label.get(key, ()):
                # The children do not inherit the label.
                yield from self._targetable(self._entries_by_device.get(device_id, ()))
            for area_id in self._areas_by_label.get(key, ()):
                yield from self._behind(AREA_ID, area_id)

    @staticmethod
    def _targetable(entries: Iterable[Any], *, primary_only: bool = True) -> Iterator[str]:
        """Without what Home Assistant leaves out: hidden and disabled entities,
        configuration and diagnostic ones."""
        for entry in entries:
            if (
                getattr(entry, "disabled_by", None) is None
                and getattr(entry, "hidden_by", None) is None
                and not (primary_only and getattr(entry, "entity_category", None) is not None)
            ):
                yield entry.entity_id
