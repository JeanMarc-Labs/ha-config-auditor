"""What the X-ray views show: the reference index, with the house as it is now.

The index gives the structure (``reference_index``). What changes between two
scans is read when a view is asked for: the issues, which leave the lists as
soon as they are ignored, the batteries, and what is unavailable. What the
user excluded from the audit is in the structure, since it can break like the
rest, and raises no mark.

``XRay`` copies what it needs of Home Assistant when it is made, on the event
loop. Its answers walk the whole house: ask for them in the executor.

Plain data only: it goes to the panel as JSON.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from homeassistant.core import HomeAssistant

from .issue_lists import ISSUE_LISTS
from .reference_index import (
    AREA,
    CALLS,
    DEVICE,
    ENTITY,
    FLOOR,
    FROM_BLUEPRINT,
    GROUP,
    LABEL,
    MEMBER_OF,
    STRONG,
    TEMPLATE,
    USES,
    ReferenceIndex,
    Use,
    node_id,
)

_SEVERITIES = ("low", "medium", "high")

# The issues of a room or of a label are filed under `area.<id>`, `label.<id>`.
_ISSUE_PREFIXES = {"area": AREA, "label": LABEL}

# What one looks for in a room. An automation, a script or a scene can be put in
# one, but is not missing one.
_PLACED = frozenset({ENTITY, GROUP})

# When an automation targets one, the house outlines the devices it stands for,
# not the place itself.
_PLACES = frozenset({AREA, FLOOR, LABEL})

# The links the map draws. Not the targets: a room would bring a link for each of
# its entities, and the map would grow with the house, not with what is written.
_MAP_LINKS = frozenset({USES, CALLS, FROM_BLUEPRINT})

# The pill of the entities without a device: followed by the id of their room, or
# by nothing for those in no room.
_OTHERS = "others:"


def _worst(severities: Iterable[str | None]) -> str | None:
    known = [_SEVERITIES.index(severity) for severity in severities if severity in _SEVERITIES]
    return _SEVERITIES[max(known)] if known else None


def _node_of(issue: Mapping[str, Any]) -> str:
    """The node an issue is about."""
    entity_id = issue.get("entity_id") or ""
    domain, _, key = entity_id.partition(".")
    return node_id(_ISSUE_PREFIXES[domain], key) if domain in _ISSUE_PREFIXES else entity_id


class XRay:
    """The answers to one request, on the results of the last scan."""

    def __init__(
        self, hass: HomeAssistant, index: ReferenceIndex, data: Mapping[str, Any], ignored: Any
    ) -> None:
        self._index = index
        self._last_scan = data.get("last_scan")
        self._lists = {
            list_key: list(data.get(list_key) or ()) for list_key, _count_key, _code in ISSUE_LISTS
        }
        self._unavailable = {
            state.entity_id for state in hass.states.async_all()
            if state.state == "unavailable" and state.entity_id not in ignored
        }
        self._batteries = {
            battery["entity_id"]: battery for battery in data.get("battery_list") or ()
        }
        # Without the Compliance tab, as the score and the history: a missing
        # icon would put a mark on most of the house.
        self._issues: dict[str, list[str | None]] = {}
        for list_key, issues in self._lists.items():
            if list_key != "compliance_issue_list":
                for issue in issues:
                    self._issues.setdefault(_node_of(issue), []).append(issue.get("severity"))

    # ── The house ────────────────────────────────────────────────────────

    def overview(self) -> dict[str, Any]:
        """Floors, rooms and devices, each with its state.

        The highest floor first, those without a level last; the rooms in the
        order Home Assistant keeps, the one the user can choose.
        """
        index = self._index
        floors = sorted(
            index.of_type(FLOOR),
            key=lambda floor: (floor.level is None, -(floor.level or 0)),
        )
        areas = [area for area in index.of_type(AREA) if not area.missing]
        return {
            "ready": True,
            "last_scan": self._last_scan,
            "sources_failed": index.sources_failed,
            "sources_excluded": index.sources_excluded,
            "floors": [
                {
                    **self._describe(floor.id), "level": floor.level, "icon": floor.icon,
                    "areas": index.contents(floor.id)["areas"],
                    "state": self._state_inside(floor.id),
                }
                for floor in floors if not floor.missing
            ],
            "areas": [
                {
                    **self._describe(area.id), "icon": area.icon,
                    "floor": index.floor_of(area.id),
                    **self._pills(area.id),
                    "state": self._state_inside(area.id),
                }
                for area in areas
            ],
            "unassigned": self._unassigned(),
        }

    def _pills(self, area_id: str) -> dict[str, Any]:
        return self._devices_and_others(
            self._index.contents(area_id)["devices"], self._others_in(area_id)
        )

    def _unassigned(self) -> dict[str, Any]:
        index = self._index
        devices = [
            node.id for node in index.of_type(DEVICE)
            if not node.missing and index.area_of(node.id) is None
        ]
        return self._devices_and_others(devices, self._others_in(None))

    def _others_in(self, area_id: str | None) -> list[str]:
        """The entities of a room that none of its devices holds, or those that
        are in no room."""
        index = self._index
        if area_id is None:
            return [
                node.id for node in index.nodes.values()
                if node.type in _PLACED and not node.missing
                and index.device_of(node.id) is None and index.area_of(node.id) is None
            ]
        inside = index.contents(area_id)
        shown = {
            entity for device in inside["devices"] for entity in index.contents(device)["entities"]
        }
        return [entity for entity in inside["entities"] if entity not in shown]

    def _devices_and_others(self, devices: list[str], others: list[str]) -> dict[str, Any]:
        """The devices by name, and the entities without one taken together."""
        pills = [
            {
                **self._describe(device),
                "state": self._state([device, *self._index.contents(device)["entities"]]),
            }
            for device in devices
        ]
        return {
            "devices": sorted(pills, key=lambda pill: (pill["name"].casefold(), pill["id"])),
            "others": {"state": self._state(others)} if others else None,
        }

    # ── The map ──────────────────────────────────────────────────────────

    def graph(self) -> dict[str, Any]:
        """What names what: the automations, scripts and scenes that are written
        somewhere, what each one names, and the device of each entity.

        A node has the marks of its pill or of its sheet, and links go from what
        uses to what is used.
        """
        index = self._index
        shown = dict.fromkeys(node.id for node in index.nodes.values() if node.written)
        links: dict[tuple[str, str], str] = {}
        for edge in index.edges():
            if (
                edge.strength == STRONG and edge.kind in _MAP_LINKS
                and index.nodes[edge.source].written
                # A script can be both named and called: one line, the call.
                and links.get((edge.source, edge.target)) != CALLS
            ):
                links[edge.source, edge.target] = edge.kind
                shown[edge.target] = None
        for key in list(shown):
            if device := index.device_of(key):
                links[key, device] = MEMBER_OF
                shown[device] = None
        nodes = []
        for key in shown:
            state = self._state_inside(key)
            nodes.append({
                **self._describe(key), "issues": state["issues"], "severity": state["severity"],
            })
        return {
            "ready": True,
            "last_scan": self._last_scan,
            "sources_failed": index.sources_failed,
            "sources_excluded": index.sources_excluded,
            "nodes": nodes,
            "links": [
                {"source": source, "target": target, "kind": kind}
                for (source, target), kind in links.items()
            ],
        }

    # ── One object ───────────────────────────────────────────────────────

    def node(self, key: str) -> dict[str, Any] | None:
        """Everything about one object, or None if the index does not have it.

        A pill "other entities" is asked for in the same way: it holds entities,
        and is nothing one could use or remove.
        """
        index = self._index
        if key.startswith(_OTHERS):
            return self._others(key)
        if index.get(key) is None:
            return None
        inside = index.contents(key)
        who_uses, reaches = index.who_uses(key), index.what_it_reaches(key)
        impact = index.impact_if_removed(key)
        device, area, floor = index.device_of(key), index.area_of(key), index.floor_of(key)
        place = self._pill_of(key)
        return {
            "node": {
                **self._describe(key),
                "device": self._describe(device) if device else None,
                "area": self._describe(area) if area else None,
                "floor": self._describe(floor) if floor else None,
                "labels": [self._describe(label) for label in index.labels_of(key)],
            },
            # Its pill, room or floor in the house, then the pills it is linked to.
            "place": place,
            "linked": sorted(self._pills_of(who_uses + reaches) - {place}),
            **self._held([key, *inside["areas"], *inside["devices"], *inside["entities"]]),
            "contents": {kind: self._inside(found) for kind, found in inside.items()},
            "who_uses": self._uses(who_uses),
            "reaches": self._uses(reaches),
            "impact": {
                "removed": [self._describe(one) for one in impact.removed],
                "breaks": self._uses(impact.breaks, certainty=True),
                "goes_on": self._uses(impact.goes_on),
            },
            "sources_failed": index.sources_failed,
            "sources_excluded": index.sources_excluded,
        }

    def _others(self, key: str) -> dict[str, Any] | None:
        """What is behind a pill "other entities"."""
        index = self._index
        area = key.removeprefix(_OTHERS) or None
        if area and ((node := index.get(area)) is None or node.type != AREA):
            return None
        if not (entities := self._others_in(area)):
            return None
        floor = index.floor_of(area) if area else None
        return {
            "node": {
                "id": key, "type": "others", "name": "", "device": None,
                "area": self._describe(area) if area else None,
                "floor": self._describe(floor) if floor else None,
                "labels": [],
            },
            "place": key,
            "linked": [],
            **self._held(entities),
            "contents": {"areas": [], "devices": [], "entities": self._inside(entities)},
            "who_uses": [],
            "reaches": [],
            "impact": None,
            "sources_failed": index.sources_failed,
            "sources_excluded": index.sources_excluded,
        }

    def _held(self, keys: list[str]) -> dict[str, Any]:
        """The state of these objects taken together, and the issues it counts,
        with those of Compliance, which it leaves out."""
        own = set(keys)
        return {
            "state": self._state(keys),
            "issues": [
                {**issue, "issue_list": list_key}
                for list_key, issues in self._lists.items()
                for issue in issues
                if _node_of(issue) in own
            ],
        }

    def _inside(self, keys: Iterable[str]) -> list[dict[str, Any]]:
        """What an object holds, by name, each with its state."""
        return sorted(
            ({**self._describe(one), "state": self._state_inside(one)} for one in keys),
            key=lambda one: (one["name"].casefold(), one["id"]),
        )

    def _pill_of(self, key: str) -> str | None:
        """Where the house shows an object: itself, its device, or the "other
        entities" of its room. None for what is in no room and misses none."""
        index = self._index
        node = index.nodes[key]
        if node.missing:
            return None
        if node.type in (DEVICE, AREA, FLOOR):
            return key
        if device := index.device_of(key):
            return device
        if area := index.area_of(key):
            return _OTHERS + area
        return _OTHERS if node.type in _PLACED else None

    def _pills_of(self, uses: Iterable[Use]) -> set[str]:
        nodes = self._index.nodes
        pills = {self._pill_of(use.node_id) for use in uses if nodes[use.node_id].type not in _PLACES}
        return {pill for pill in pills if pill}

    def _uses(self, uses: list[Use], *, certainty: bool = False) -> list[dict[str, Any]]:
        lines = []
        for use in uses:
            line = {**self._describe(use.node_id), "kind": use.kind, "strength": use.strength}
            if certainty:
                line["certainty"] = "probable" if use.strength == TEMPLATE else "sure"
            if use.via:
                line["via"] = self._describe(use.via)
            if use.through:
                line["through"] = self._describe(use.through)
            lines.append(line)
        return lines

    # ── Pieces ───────────────────────────────────────────────────────────

    def _describe(self, key: str) -> dict[str, Any]:
        node = self._index.nodes[key]
        described: dict[str, Any] = {"id": node.id, "type": node.type, "name": node.name}
        for flag in ("missing", "disabled", "service"):
            if getattr(node, flag):
                described[flag] = True
        return described

    def _state_inside(self, key: str) -> dict[str, Any]:
        """The state of an object and of all it holds, each counted once."""
        inside = self._index.contents(key)
        return self._state([key, *inside["areas"], *inside["devices"], *inside["entities"]])

    def _state(self, keys: Iterable[str]) -> dict[str, Any]:
        keys = dict.fromkeys(keys)
        nodes = self._index.nodes
        # An entity id has no colon, unlike the id of any other node.
        entities = [
            key for key in keys if ":" not in key and not nodes[key].disabled and not nodes[key].missing
        ]
        severities = [severity for key in keys for severity in self._issues.get(key, ())]
        batteries = [self._batteries[entity] for entity in entities if entity in self._batteries]
        return {
            "entities": len(entities),
            "issues": len(severities),
            "severity": _worst(severities),
            "unavailable": sum(entity in self._unavailable for entity in entities),
            # How low the weakest is, None if none is low; then its level, in percent.
            "battery": _worst(battery.get("severity") for battery in batteries),
            "battery_level": min((battery["level"] for battery in batteries), default=None),
        }
