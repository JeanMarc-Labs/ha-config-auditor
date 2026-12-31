"""What uses what: one index over the whole installation.

For any object (an entity, a device, a room, an automation…) it answers three
questions: who uses it, what it reaches, and what breaks if it goes. The X-ray
views, the replacement of a device and the AI tools all read it.

Built once per scan from what the scan has already read, no file is opened
here. ``async_build_index`` copies what it needs from Home Assistant on the
event loop, a few lists of registry entries and states, and everything else
runs in a worker thread, which never sees ``hass``.

Each source is read on its own. One that fails is logged and named in
``sources_failed``, so a view can say its answer is incomplete, and the others
are still there. One the user excluded from the scan is in
``sources_excluded``.

**Nodes** are named by their entity id, or ``device:<id>``, ``area:<id>``,
``floor:<id>``, ``label:<id>``, ``blueprint:<domain>/<path>`` and
``dashboard:<url path>``.

**Strength** says how a reference was found:

- ``strong``: written in the configuration, by name;
- ``template``: read in the text of a template, so probable only;
- ``expanded``: reached through a device, a room, a floor or a label, which is
  what ``via`` names. Resolved as Home Assistant resolves a target.

The index holds the structure only. Issues, batteries and states change
between two scans, and are added when a view is asked for (see ``xray``).
"""
from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from typing import Any, NamedTuple

from homeassistant.core import HomeAssistant

from .registry_utils import iter_devices

_LOGGER = logging.getLogger(__name__)

# ── Node types ───────────────────────────────────────────────────────────────
ENTITY = "entity"
DEVICE = "device"
AREA = "area"
FLOOR = "floor"
LABEL = "label"
AUTOMATION = "automation"
SCRIPT = "script"
SCENE = "scene"
GROUP = "group"
BLUEPRINT = "blueprint"
DASHBOARD = "dashboard"

# ── Edge kinds ───────────────────────────────────────────────────────────────
USES = "uses"
TARGETS = "targets"
CALLS = "calls"
SHOWS = "shows"
FROM_BLUEPRINT = "from_blueprint"
# These three say where a thing is, not who needs it. The exception is the
# member of a group, which the group names.
MEMBER_OF = "member_of"
IN_AREA = "in_area"
ON_FLOOR = "on_floor"

_USAGE_KINDS = frozenset({USES, TARGETS, CALLS, SHOWS, FROM_BLUEPRINT})

# ── Strengths ────────────────────────────────────────────────────────────────
STRONG = "strong"
TEMPLATE = "template"
EXPANDED = "expanded"

_STRENGTH_ORDER = {STRONG: 0, TEMPLATE: 1, EXPANDED: 2}

# The entity domains whose id says what they are.
_LOGIC_DOMAINS = frozenset({AUTOMATION, SCRIPT, SCENE})

# Which node each target field names.
_TARGET_NODES = {"device_id": DEVICE, "area_id": AREA, "floor_id": FLOOR, "label_id": LABEL}

# The services of the script domain that are not a script.
_SCRIPT_SERVICES = frozenset({"script.turn_on", "script.turn_off", "script.toggle", "script.reload"})

# The attributes a group lists its members in: every group since its creation,
# and the groups of an integration (Hue, ZHA…) on recent versions.
_MEMBER_ATTRIBUTES = ("entity_id", "group_entities")

# What the "automations" category of the scan reads.
CONFIG_SOURCES = ("automations", "scripts", "scenes")


class Edge(NamedTuple):
    """``source`` uses, or is in, ``target``."""

    source: str
    target: str
    kind: str
    strength: str = STRONG
    # The device, room, floor or label an expanded reference goes through.
    via: str | None = None


class Use(NamedTuple):
    """One line of an answer: the other object, and how the two are linked."""

    node_id: str
    kind: str
    strength: str
    via: str | None = None
    # The part of the object asked about that is concerned, when it is not the
    # object itself: the entity of a device, or a group that is left empty.
    through: str | None = None


@dataclass(slots=True)
class Node:
    """One object of the installation."""

    id: str
    type: str
    name: str
    # Referred to, but nothing by that name exists.
    missing: bool = False
    disabled: bool = False
    # A device that stands for a service, which is in no room by nature.
    service: bool = False
    icon: str | None = None
    level: int | None = None


@dataclass(slots=True)
class Impact:
    """What happens when an object goes."""

    # What goes with it: the entities of a device.
    removed: list[str] = field(default_factory=list)
    # What names it, and will name nothing. Only probable when the strength is
    # ``template``.
    breaks: list[Use] = field(default_factory=list)
    # What reached it among others, and works on without it.
    goes_on: list[Use] = field(default_factory=list)


def node_id(node_type: str, key: str) -> str:
    """The id of a node that is no entity."""
    return f"{node_type}:{key}"


class ReferenceIndex:
    """The graph, and the questions asked of it. Read-only once built."""

    def __init__(self) -> None:
        self.nodes: dict[str, Node] = {}
        self.sources_failed: list[str] = []
        self.sources_excluded: list[str] = []
        self._out: dict[str, list[Edge]] = defaultdict(list)
        self._in: dict[str, list[Edge]] = defaultdict(list)
        # source → the entities each of its targets reaches.
        self._reach: dict[str, list[frozenset[str]]] = defaultdict(list)

    # ── What the index holds ─────────────────────────────────────────────

    def get(self, key: str) -> Node | None:
        return self.nodes.get(key)

    def edges(self) -> Iterator[Edge]:
        for edges in self._out.values():
            yield from edges

    def of_type(self, node_type: str) -> list[Node]:
        return [node for node in self.nodes.values() if node.type == node_type]

    def stats(self) -> dict[str, int]:
        return {"nodes": len(self.nodes), "edges": sum(map(len, self._out.values()))}

    # ── Where things are ─────────────────────────────────────────────────

    def device_of(self, key: str) -> str | None:
        """The device of an entity, or the parent of a child device."""
        return self._linked(key, MEMBER_OF, DEVICE)

    def area_of(self, key: str) -> str | None:
        """The room of a device or an entity. An entity follows its own room
        when it has one, its device's otherwise."""
        area = self._linked(key, IN_AREA, AREA)
        if area is None and key in self.nodes and self.nodes[key].type != DEVICE:
            device = self.device_of(key)
            area = self._linked(device, IN_AREA, AREA) if device else None
        return area

    def floor_of(self, key: str) -> str | None:
        """The floor of a room, or of what is in a room."""
        area = key if key in self.nodes and self.nodes[key].type == AREA else self.area_of(key)
        return self._linked(area, ON_FLOOR, FLOOR) if area else None

    def labels_of(self, key: str) -> list[str]:
        """The labels a thing carries itself."""
        return [e.target for e in self._out.get(key, ()) if self._joins(e, LABEL)]

    def contents(self, key: str) -> dict[str, list[str]]:
        """What a floor, a room, a device or a label holds, by type.

        A room holds the entities Home Assistant shows in it: a device of the
        room can have an entity set in another one.
        """
        node = self.nodes.get(key)
        areas: list[str] = []
        devices: list[str] = []
        entities: list[str] = []
        if node is None:
            pass
        elif node.type == FLOOR:
            areas = [e.source for e in self._in.get(key, ()) if e.kind == ON_FLOOR]
            for area in areas:
                inside = self.contents(area)
                devices += inside["devices"]
                entities += inside["entities"]
        elif node.type == AREA:
            for edge in self._in.get(key, ()):
                if edge.kind != IN_AREA:
                    continue
                if self.nodes[edge.source].type != DEVICE:
                    entities.append(edge.source)
                    continue
                devices.append(edge.source)
                entities += [
                    entity for entity in self._members(edge.source, entities=True)
                    if self._linked(entity, IN_AREA, AREA) is None
                ]
        elif node.type == DEVICE:
            parts = self._parts(key)
            devices = [part for part in parts if self.nodes[part].type == DEVICE]
            entities = [part for part in parts if self.nodes[part].type != DEVICE]
        elif node.type == LABEL:
            for edge in self._in.get(key, ()):
                if edge.kind == MEMBER_OF:
                    source_type = self.nodes[edge.source].type
                    {AREA: areas, DEVICE: devices}.get(source_type, entities).append(edge.source)
        return {"areas": areas, "devices": devices, "entities": entities}

    # ── The three questions ──────────────────────────────────────────────

    def who_uses(self, key: str) -> list[Use]:
        """Everything that refers to an object, each once, the surest first.

        Using an entity of a device is using the device.
        """
        whole = {key, *self._parts(key)}
        found: dict[str, Use] = {}
        for part in whole:
            for user, edge in self._users(part):
                if user not in whole:
                    self._keep_best(found, Use(
                        user, edge.kind, edge.strength, edge.via, part if part != key else None,
                    ))
        return self._sorted(found.values())

    def what_it_reaches(self, key: str) -> list[Use]:
        """Everything an object refers to, each once, the surest first. For a
        group, its members."""
        found: dict[str, Use] = {}
        for edge in self._out.get(key, ()):
            if edge.kind in _USAGE_KINDS:
                self._keep_best(found, Use(edge.target, edge.kind, edge.strength, edge.via))
        if self._is_group(key):
            for edge in self._in.get(key, ()):
                if edge.kind == MEMBER_OF:
                    self._keep_best(found, Use(edge.source, MEMBER_OF, edge.strength))
        return self._sorted(found.values())

    def impact_if_removed(self, key: str) -> Impact:
        """What breaks if an object goes, and what works on without it.

        What names it breaks: the reference will point to nothing. What reaches
        it through a room, a label or a group works on with the rest, unless
        there is no rest.

        Transitive as far as things really stop: the entities of a device go
        with it, a group left without a member is empty, an automation without
        its blueprint is not loaded. An automation that names a missing lamp
        still exists, so what starts that automation is not concerned.
        """
        if key not in self.nodes:
            return Impact()
        removed = {key, *self._parts(key)}
        down = self._down_with(removed)
        fewer = self._groups_with_fewer(down)

        breaks: dict[str, Use] = {}
        goes_on: dict[str, Use] = {}
        for gone in down:
            for user, edge in self._users(gone):
                if user in removed or user == gone:
                    continue
                works_on = edge.strength == EXPANDED and not self._reaches_nothing_else(
                    user, gone, down
                )
                self._keep_best(goes_on if works_on else breaks, Use(
                    user, edge.kind, edge.strength, edge.via, gone if gone != key else None,
                ))
        for group in fewer:
            for user, edge in self._users(group):
                if user not in removed:
                    self._keep_best(goes_on, Use(user, edge.kind, edge.strength, edge.via, group))

        return Impact(
            removed=sorted(removed - {key}),
            breaks=self._sorted(breaks.values()),
            goes_on=self._sorted(use for use in goes_on.values() if use.node_id not in breaks),
        )

    # ── Behind the questions ─────────────────────────────────────────────

    def _is_group(self, key: str) -> bool:
        return key in self.nodes and self.nodes[key].type == GROUP

    def _joins(self, edge: Edge, node_type: str) -> bool:
        return edge.kind == MEMBER_OF and self.nodes[edge.target].type == node_type

    def _linked(self, key: str, kind: str, node_type: str) -> str | None:
        return next(
            (e.target for e in self._out.get(key, ())
             if e.kind == kind and self.nodes[e.target].type == node_type),
            None,
        )

    def _members(self, key: str, *, entities: bool = False) -> list[str]:
        """What says it is a member of this node, or its entities only."""
        return [
            e.source for e in self._in.get(key, ())
            if e.kind == MEMBER_OF and not (entities and self.nodes[e.source].type == DEVICE)
        ]

    def _parts(self, key: str) -> list[str]:
        """What a device takes with it: its entities, its child devices and
        theirs. Nothing for the rest: a room that goes leaves its lamps."""
        parts: list[str] = []
        seen = {key}
        todo = [key]
        while todo:
            current = todo.pop()
            if current not in self.nodes or self.nodes[current].type != DEVICE:
                continue
            for member in self._members(current):
                if member not in seen:
                    seen.add(member)
                    parts.append(member)
                    todo.append(member)
        return parts

    def _users(self, key: str) -> Iterator[tuple[str, Edge]]:
        """Who refers to exactly this node, the groups it is in included."""
        for edge in self._in.get(key, ()):
            if edge.kind in _USAGE_KINDS:
                yield edge.source, edge
        for edge in self._out.get(key, ()):
            if self._joins(edge, GROUP):
                yield edge.target, edge

    def _down_with(self, removed: set[str]) -> set[str]:
        """What stops with these: the groups they were the only members of, and
        what a blueprint was the content of."""
        down = set(removed)
        todo = list(removed)
        while todo:
            gone = todo.pop()
            for user, edge in self._users(gone):
                if user in down:
                    continue
                if edge.kind == FROM_BLUEPRINT or (
                    edge.kind == MEMBER_OF and down.issuperset(self._members(user))
                ):
                    down.add(user)
                    todo.append(user)
        return down

    def _groups_with_fewer(self, down: set[str]) -> set[str]:
        """The groups that lose a member and keep others, and those they are in."""
        fewer: set[str] = set()
        todo = list(down)
        while todo:
            for edge in self._out.get(todo.pop(), ()):
                if self._joins(edge, GROUP) and edge.target not in down and edge.target not in fewer:
                    fewer.add(edge.target)
                    todo.append(edge.target)
        return fewer

    def _reaches_nothing_else(self, user: str, gone: str, down: set[str]) -> bool:
        """Whether one of the targets through which it reached this is left with
        nothing: the only lamp of the room it turns on."""
        return any(gone in reach and reach <= down for reach in self._reach.get(user, ()))

    @staticmethod
    def _keep_best(found: dict[str, Use], use: Use) -> None:
        """One line per object: the surest link, the direct one at equal strength."""
        def _rank(one: Use) -> tuple:
            return (_STRENGTH_ORDER[one.strength], one.through is not None,
                    one.through or "", one.via or "", one.kind)

        if (known := found.get(use.node_id)) is None or _rank(use) < _rank(known):
            found[use.node_id] = use

    def _sorted(self, uses: Iterable[Use]) -> list[Use]:
        return sorted(uses, key=lambda use: (
            _STRENGTH_ORDER[use.strength], self.nodes[use.node_id].name.casefold(), use.node_id,
        ))


# ── Reading, on the event loop ───────────────────────────────────────────────

async def async_build_index(
    hass: HomeAssistant,
    *,
    automation_analyzer: Any,
    entity_analyzer: Any,
    dashboard_analyzer: Any,
    excluded: Iterable[str] = (),
    incomplete: Iterable[str] = (),
) -> ReferenceIndex:
    """Index the installation, from what the analyzers read in their last run.

    ``excluded`` holds the categories left out of the scan. ``incomplete`` names
    the sources whose analyzer stopped on an error: what it did read is indexed,
    and the source counts as failed. Never raises for a source.
    """
    excluded = set(excluded)
    failed: list[str] = list(incomplete)
    left_out: list[str] = []
    data: dict[str, Any] = {}

    def _read(source: str, reader: Callable[[], Any]) -> None:
        try:
            data[source] = reader()
        except Exception as err:  # noqa: BLE001 — one source must not cost the others
            _source_failed(failed, source, err)

    _read("states", lambda: list(hass.states.async_all()))
    for source, reader in _registry_readers(hass).items():
        _read(source, reader)
    _read("panels", lambda: _panel_titles(hass))

    if "automations" in excluded:
        left_out += CONFIG_SOURCES
    else:
        _read("automations", lambda: automation_analyzer.automation_configs)
        _read("scripts", lambda: automation_analyzer.script_configs)
        _read("scenes", lambda: automation_analyzer.scene_configs)
        try:
            data["references"] = await entity_analyzer.async_take_config_references(
                data.get("automations", {}), data.get("scripts", {})
            )
        except Exception as err:  # noqa: BLE001
            _source_failed(failed, "references", err)

    if dashboard_analyzer is None or "dashboards" in excluded:
        left_out.append("dashboards")
    elif (dashboards := getattr(dashboard_analyzer, "references", None)) is None:
        # Its own error is in the log already.
        failed.append("dashboards")
    else:
        data["dashboards"] = dashboards

    return await hass.async_add_executor_job(build_index, data, failed, left_out)


async def async_refresh_index(
    hass: HomeAssistant, previous: ReferenceIndex | None, **sources: Any
) -> ReferenceIndex | None:
    """``async_build_index``, for a scan: the previous index rather than an
    error, whatever happens."""
    try:
        return await async_build_index(hass, **sources)
    except Exception as err:  # noqa: BLE001 — a scan has results of its own to give
        _LOGGER.error("Reference index not built, the previous one is kept: %s", err, exc_info=True)
        return previous


def _source_failed(failed: list[str], source: str, err: Exception) -> None:
    _LOGGER.warning(
        "Reference index: %s could not be read, what depends on it is missing: %s",
        source, err, exc_info=True,
    )
    if source not in failed:
        failed.append(source)


def _registry_readers(hass: HomeAssistant) -> dict[str, Callable[[], list]]:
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


def _panel_titles(hass: HomeAssistant) -> dict[str, str]:
    """The name of each dashboard in the sidebar, which its file rarely holds."""
    return {
        url_path: title
        for url_path, panel in (hass.data.get("frontend_panels") or {}).items()
        if (title := getattr(panel, "sidebar_title", None))
    }


# ── Building, in the executor ────────────────────────────────────────────────

def build_index(
    data: dict[str, Any], failed: Iterable[str] = (), excluded: Iterable[str] = ()
) -> ReferenceIndex:
    """The index of what ``async_build_index`` read. No ``hass`` in here."""
    return _Builder(data, failed, excluded).build()


class _Builder:
    def __init__(self, data: dict[str, Any], failed: Iterable[str], excluded: Iterable[str]) -> None:
        self._data = data
        self._failed = list(failed)
        self._index = ReferenceIndex()
        self._index.sources_excluded = list(excluded)
        self._seen: set[Edge] = set()

        # Filled by the registry steps, read by the steps after them.
        self._entity_by_registry_id: dict[str, str] = {}
        self._script_by_key: dict[str, str] = {}
        self._device_ids: set[str] = set()
        self._children: dict[str, list[str]] = defaultdict(list)
        # A device that belonged to several integrations is one device for each
        # since 2026.9, and an automation may still name the old id.
        self._split_devices: dict[str, list[str]] = defaultdict(list)
        self._entries_by_device: dict[str, list[Any]] = defaultdict(list)
        self._entries_by_area: dict[str, list[Any]] = defaultdict(list)
        self._devices_by_area: dict[str, list[str]] = defaultdict(list)
        self._areas_by_floor: dict[str, list[str]] = defaultdict(list)
        self._by_label: dict[str, dict[str, list]] = defaultdict(lambda: defaultdict(list))
        self._entity_ids: set[str] = set()
        self._entity_domains: set[str] = set()
        self._expansions: dict[tuple[str, str], frozenset[str]] = {}

    def build(self) -> ReferenceIndex:
        for source, step in (
            ("floors", self._add_floors),
            ("areas", self._add_areas),
            ("labels", self._add_labels),
            ("devices", self._add_devices),
            ("entities", self._add_entities),
            ("states", self._add_states),
            ("groups", self._add_groups),
            ("automations", lambda: self._add_configs("automations", AUTOMATION)),
            ("scripts", lambda: self._add_configs("scripts", SCRIPT)),
            ("scenes", self._add_scenes),
            ("references", self._add_references),
            ("dashboards", self._add_dashboards),
        ):
            try:
                step()
            except Exception as err:  # noqa: BLE001 — one source must not cost the others
                _source_failed(self._failed, source, err)

        self._index.sources_failed = list(dict.fromkeys(self._failed))
        return self._index

    # ── Pieces ───────────────────────────────────────────────────────────

    def _node(self, key: str, node_type: str, name: str | None = None, **extra: Any) -> str:
        """Add a node that exists."""
        self._index.nodes[key] = Node(key, node_type, str(name or key), **extra)
        return key

    def _named(self, key: str, node_type: str) -> str:
        """A node something refers to, marked as missing if nothing added it."""
        if key not in self._index.nodes:
            self._index.nodes[key] = Node(key, node_type, key.partition(":")[2] or key, missing=True)
        return key

    def _named_entity(self, entity_id: str) -> str:
        domain = entity_id.partition(".")[0]
        return self._named(entity_id, domain if domain in _LOGIC_DOMAINS | {GROUP} else ENTITY)

    def _edge(
        self, source: str, target: str, kind: str, strength: str = STRONG, via: str | None = None
    ) -> None:
        edge = Edge(source, target, kind, strength, via)
        if source == target or edge in self._seen:
            return
        self._seen.add(edge)
        self._index._out[source].append(edge)
        self._index._in[target].append(edge)

    def _label(self, key: str, entry: Any, holder: str, member: Any) -> None:
        """Link a thing to its labels, and remember it for the label targets."""
        for label in sorted(getattr(entry, "labels", None) or ()):
            self._by_label[label][holder].append(member)
            self._edge(key, self._named(node_id(LABEL, label), LABEL), MEMBER_OF)

    # ── Registries ───────────────────────────────────────────────────────

    def _add_floors(self) -> None:
        for floor in self._data.get("floors", ()):
            self._node(
                node_id(FLOOR, floor.floor_id), FLOOR, floor.name,
                icon=getattr(floor, "icon", None), level=getattr(floor, "level", None),
            )

    def _add_labels(self) -> None:
        for label in self._data.get("labels", ()):
            # The rooms may have named it already.
            self._node(
                node_id(LABEL, label.label_id), LABEL, label.name, icon=getattr(label, "icon", None)
            )

    def _add_areas(self) -> None:
        for area in self._data.get("areas", ()):
            key = self._node(
                node_id(AREA, area.id), AREA, area.name, icon=getattr(area, "icon", None)
            )
            if floor_id := getattr(area, "floor_id", None):
                self._areas_by_floor[floor_id].append(area.id)
                self._edge(key, self._named(node_id(FLOOR, floor_id), FLOOR), ON_FLOOR)
            self._label(key, area, "areas", area.id)

    def _add_devices(self) -> None:
        devices = self._data.get("devices", ())
        own_area = {device.id: getattr(device, "area_id", None) for device in devices}
        for device in devices:
            self._device_ids.add(device.id)
            # A child device answers `entry_type` too, but reports the caller.
            is_child = getattr(device, "parent_device_id", None) is not None
            self._node(
                node_id(DEVICE, device.id), DEVICE,
                getattr(device, "name_by_user", None) or getattr(device, "name", None) or device.id,
                disabled=getattr(device, "disabled_by", None) is not None,
                service=not is_child and getattr(device, "entry_type", None) == "service",
            )
        for device in devices:
            key = node_id(DEVICE, device.id)
            parent = getattr(device, "parent_device_id", None)
            # A child device without a room is in its parent's.
            if area_id := own_area[device.id] or own_area.get(parent):
                self._devices_by_area[area_id].append(device.id)
                self._edge(key, self._named(node_id(AREA, area_id), AREA), IN_AREA)
            if parent:
                self._children[parent].append(device.id)
                self._edge(key, self._named(node_id(DEVICE, parent), DEVICE), MEMBER_OF)
            if former := getattr(device, "composite_device_id", None):
                self._split_devices[former].append(device.id)
            self._label(key, device, "devices", device.id)

    def _add_entities(self) -> None:
        for entry in self._data.get("entities", ()):
            entity_id = entry.entity_id
            domain = entity_id.partition(".")[0]
            self._entity_ids.add(entity_id)
            self._node(
                entity_id, domain if domain in _LOGIC_DOMAINS else ENTITY,
                getattr(entry, "name", None) or getattr(entry, "original_name", None),
                disabled=getattr(entry, "disabled_by", None) is not None,
            )
            if registry_id := getattr(entry, "id", None):
                self._entity_by_registry_id[registry_id] = entity_id
            if domain == SCRIPT and (key := getattr(entry, "unique_id", None)):
                self._script_by_key[str(key)] = entity_id
            if device_id := getattr(entry, "device_id", None):
                self._entries_by_device[device_id].append(entry)
                self._edge(entity_id, self._named(node_id(DEVICE, device_id), DEVICE), MEMBER_OF)
            if area_id := getattr(entry, "area_id", None):
                self._entries_by_area[area_id].append(entry)
                self._edge(entity_id, self._named(node_id(AREA, area_id), AREA), IN_AREA)
            self._label(entity_id, entry, "entities", entry)

    # ── States ───────────────────────────────────────────────────────────

    def _add_states(self) -> None:
        for state in self._data.get("states", ()):
            entity_id = state.entity_id
            domain = entity_id.partition(".")[0]
            self._entity_ids.add(entity_id)
            name = state.attributes.get("friendly_name")
            if (node := self._index.nodes.get(entity_id)) is None:
                self._node(entity_id, domain if domain in _LOGIC_DOMAINS else ENTITY, name)
            elif name:
                node.name = str(name)
        self._entity_domains = {entity_id.partition(".")[0] for entity_id in self._entity_ids}

    def _add_groups(self) -> None:
        for state in self._data.get("states", ()):
            domain = state.entity_id.partition(".")[0]
            # A scene lists its entities the same way, and is no group.
            if domain in _LOGIC_DOMAINS:
                continue
            members: dict[str, None] = {}
            for attribute in _MEMBER_ATTRIBUTES:
                listed = state.attributes.get(attribute)
                if isinstance(listed, (list, tuple, set, frozenset)):
                    members.update(dict.fromkeys(m for m in listed if isinstance(m, str) and "." in m))
            if members or domain == GROUP:
                self._index.nodes[state.entity_id].type = GROUP
            for member in members:
                self._edge(self._named_entity(member), state.entity_id, MEMBER_OF)

    # ── Automations, scripts, scenes ─────────────────────────────────────

    def _add_configs(self, source: str, node_type: str) -> None:
        for entity_id, config in self._data.get(source, {}).items():
            if not isinstance(config, dict):
                continue
            node = self._index.nodes.get(entity_id)
            if node is None:
                # Home Assistant does not know it, but it is in the files.
                node = self._index.nodes[self._node(entity_id, node_type)]
            if alias := config.get("alias"):
                node.name = str(alias)
            blueprint = config.get("use_blueprint")
            path = blueprint.get("path") if isinstance(blueprint, dict) else None
            if isinstance(path, str) and path:
                key = node_id(BLUEPRINT, f"{node_type}/{path}")
                if key not in self._index.nodes:
                    self._node(key, BLUEPRINT, path.rpartition("/")[2])
                self._edge(entity_id, key, FROM_BLUEPRINT)

    def _add_scenes(self) -> None:
        for entity_id, config in self._data.get("scenes", {}).items():
            if not isinstance(config, dict):
                continue
            if entity_id not in self._index.nodes:
                self._node(entity_id, SCENE, config.get("name"))
            entities = config.get("entities")
            for member in entities if isinstance(entities, dict) else ():
                if isinstance(member, str) and "." in member:
                    self._edge(entity_id, self._named_entity(member), USES)

    def _add_references(self) -> None:
        for source, references in self._data.get("references", {}).items():
            if source not in self._index.nodes:
                continue
            self._add_named_entities(source, references)
            for device_id in references.values & self._device_ids:
                self._edge(source, node_id(DEVICE, device_id), TARGETS)
            for target_field, value, scope in references.targets:
                self._add_target(source, target_field, value, scope)

    def _add_named_entities(self, source: str, references: Any) -> None:
        """The entities one config names: surely, then probably."""
        # A whole string that is the id of an entity names it, under any key:
        # the input of a blueprint, `at:`, `zone:`. A device trigger names it
        # by its registry id.
        named = references.entity_ids | (references.values & self._entity_ids)
        named.update(
            self._entity_by_registry_id[value]
            for value in references.values & self._entity_by_registry_id.keys()
        )
        for entity_id in named:
            self._edge(source, self._named_entity(entity_id), USES)

        called = set()
        for service in references.services:
            if service.startswith("script.") and service not in _SCRIPT_SERVICES:
                # The service keeps the key of the script when the entity is renamed.
                called.add(self._script_by_key.get(service.partition(".")[2], service))
        for script in called:
            self._edge(source, self._named_entity(script), CALLS)

        # Anywhere in a text, only what exists counts: `light.turn_on` and
        # `trigger.to_state` have the shape of an entity too.
        probable = (references.mentions & self._entity_ids) - named - called - references.services
        for entity_id in probable:
            self._edge(source, entity_id, USES, TEMPLATE)

    def _add_target(self, source: str, target_field: str, value: str, scope: str | None) -> None:
        """A target by device, room, floor or label: the thing itself, and the
        entities it stands for."""
        if not value or value in ("all", "none") or "{{" in value or "{%" in value:
            return
        node_type = _TARGET_NODES[target_field]
        keys = [value]
        if node_type == DEVICE and value not in self._device_ids:
            keys = self._split_devices.get(value, keys)

        reached: set[str] = set()
        for key in keys:
            via = self._named(node_id(node_type, key), node_type)
            self._edge(source, via, TARGETS)
            entities = self._expand(node_type, key, scope)
            for entity_id in entities:
                self._edge(source, entity_id, TARGETS, EXPANDED, via)
            reached.update(entities)
        if reached:
            self._index._reach[source].append(frozenset(reached))

    # ── Targets, resolved as Home Assistant does ─────────────────────────

    def _expand(self, node_type: str, key: str, scope: str | None) -> Iterable[str]:
        """The entities a target stands for, those of the service's domain.

        A service of a domain without entities reaches all of them for a room
        (`homeassistant.turn_off`). For a device it says nothing of its
        entities: the device is what a ZHA trigger or a Z-Wave command is about.
        """
        if scope not in self._entity_domains and scope != "homeassistant" and node_type == DEVICE:
            return ()
        if (node_type, key) not in self._expansions:
            self._expansions[node_type, key] = frozenset(self._entities_behind(node_type, key))
        entities = self._expansions[node_type, key]
        if scope in self._entity_domains:
            return [entity_id for entity_id in entities if entity_id.startswith(f"{scope}.")]
        return entities

    def _entities_behind(self, node_type: str, key: str) -> Iterator[str]:
        if node_type == DEVICE:
            for device_id in (key, *self._children.get(key, ())):
                yield from self._targetable(self._entries_by_device.get(device_id, ()))
        elif node_type == AREA:
            yield from self._targetable(self._entries_by_area.get(key, ()))
            for device_id in self._devices_by_area.get(key, ()):
                yield from self._targetable(
                    entry for entry in self._entries_by_device.get(device_id, ())
                    if not getattr(entry, "area_id", None)
                )
        elif node_type == FLOOR:
            for area_id in self._areas_by_floor.get(key, ()):
                yield from self._entities_behind(AREA, area_id)
        elif key in self._by_label:
            carriers = self._by_label[key]
            # A label on the entity itself reaches a diagnostic sensor too.
            yield from self._targetable(carriers["entities"], primary_only=False)
            for device_id in carriers["devices"]:
                # The children do not inherit the label.
                yield from self._targetable(self._entries_by_device.get(device_id, ()))
            for area_id in carriers["areas"]:
                yield from self._entities_behind(AREA, area_id)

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

    # ── Dashboards ───────────────────────────────────────────────────────

    def _add_dashboards(self) -> None:
        titles = self._data.get("panels", {})
        for url_path, title, shown in self._data.get("dashboards", ()):
            key = node_id(DASHBOARD, url_path)
            if key not in self._index.nodes:
                self._node(key, DASHBOARD, titles.get(url_path) if url_path != "lovelace" else None)
                if self._index.nodes[key].name == key:
                    self._index.nodes[key].name = title
            for entity_id, in_template in shown.items():
                self._edge(
                    key, self._named_entity(entity_id), SHOWS, TEMPLATE if in_template else STRONG
                )
