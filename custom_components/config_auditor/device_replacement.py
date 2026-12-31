"""A new device takes the place of an old one, everywhere at once.

The new entities take the entity ids of the old ones, which become ``…_old``.
Whatever names an entity, an automation, a dashboard, a group, the energy
settings, works on without being touched. What is left to write is the rest:

- the blocks that name the **device** itself. They are rewritten on the entity
  (``device_conversion``); a remote or a button has none, and its block takes
  the new device if that one offers the very same trigger;
- what already named the new entities, under the id they are about to lose;
- the helpers. Home Assistant makes a helper follow its source when it is
  renamed, so left alone they would follow the old device to ``…_old``;
- the history. Home Assistant moves it along with the entity as well, so the two
  are swapped back, through the same recorder functions as a rename.

For the time of the exchange the names lose their state and find it again, which
Home Assistant takes for a lamp just lit or a door just opened. The automations
these would start are turned off meanwhile, and only those.

The new device also gets the room, the labels, the name and the voice
assistants of the old one, except where the user already chose something.

``async_replace`` previews by default. A preview is the plan itself, files as
they would be written included, and each automation, script or scene of it was
read by Home Assistant's own validator. Applying is all or nothing: one refusal
and nothing is written, one failure and everything is put back. A journal in
``.haca_backups/replacements`` then lets ``async_undo`` do the same later.
"""
from __future__ import annotations

import asyncio
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
import copy
from dataclasses import dataclass, field
from datetime import datetime, timedelta
import difflib
import hashlib
import inspect
import io
import json
import logging
import os
import re
from typing import Any, NamedTuple

from homeassistant.components.automation import DATA_COMPONENT as AUTOMATIONS
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar, device_registry as dr, entity_registry as er
from homeassistant.helpers.entity_platform import async_get_platforms
from homeassistant.helpers.template import Template
from homeassistant.loader import IntegrationNotLoaded, async_get_loaded_integration
from homeassistant.util import dt as dt_util

from . import device_conversion
from .const import BACKUP_DIR, DOMAIN
from .device_pairing import (
    CHOSEN,
    Pair,
    domain_of,
    how_many_fit,
    pair_entities,
    same_class,
    what_it_is,
)
from .reference_index import AREA, DEVICE, FLOOR, LABEL, node_id
from .registry_utils import iter_devices
from .translation_utils import error_text, notification_ts, with_text
from .yaml_sources import iter_domain_files, walk_yaml_dir
from .yaml_writer import (
    EditTarget,
    UnsafeToEdit,
    async_validation_error,
    atomic_write,
    create_backup,
    read_for_edit,
    restore_snapshot,
)

_LOGGER = logging.getLogger(__name__)

JOURNAL_DIR = "replacements"
_JOURNALS_KEPT = 10
_JOURNAL_ID = re.compile(r"\d{8}_\d{6}(_\d+)?")

# One replacement at a time.
_LOCK = f"{DOMAIN}_replacement_lock"

# What H.A.C.A edits: domain, default file, shape of the file.
_DOMAINS = (
    ("automation", "automations.yaml", list),
    ("script", "scripts.yaml", dict),
    ("scene", "scenes.yaml", list),
)

# Not the user's configuration: other people's code, and what is served to a
# browser. The dot folders are left out by `walk_yaml_dir`.
_NOT_CONFIG = frozenset({"custom_components", "deps", "node_modules", "tts", "www"})
_BIGGEST_FILE = 2_000_000

# A device added since then is probably the one that was bought to replace another.
_RECENT = timedelta(days=30)

_ASSISTANTS = ("conversation", "cloud.alexa", "cloud.google_assistant")
_USER_UNITS = ("unit_of_measurement", "display_precision")

# How long Home Assistant is given to free an entity id after a rename.
_RENAME_TIMEOUT = 15.0
# How long the states are given to come back before the automations are on again.
_SETTLE_TIMEOUT = 5.0


class ReplacementError(Exception):
    """This replacement cannot be done, and nothing was changed."""


def _error(key: str, message: str, **params: Any) -> Exception:
    return with_text(ReplacementError(message), key, **params)


# ── Replacing words ──────────────────────────────────────────────────────────

class Words:
    """Ids to replace in a text, each as a whole: ``light.a`` is not in ``light.a_2``."""

    def __init__(self, words: Mapping[str, str | None]) -> None:
        self._words = dict(words)
        self._re = re.compile(
            r"(?<!\w)(?:%s)(?!\w)"
            % "|".join(sorted(map(re.escape, self._words), key=len, reverse=True))
        ) if self._words else None

    def found(self, text: str) -> list[str]:
        """The words of a text, each once, in order."""
        return list(dict.fromkeys(self._re.findall(text))) if self._re else []

    def put(self, text: str) -> str:
        return self._re.sub(lambda match: self._words[match[0]] or match[0], text) if self._re else text


def substitute(node: Any, words: Words, skip: frozenset[int] = frozenset()) -> Any:
    """Replace the words everywhere in a tree, in place, and return it.

    In the keys too: a scene lists its entities as keys. ``skip`` holds the
    ``id()`` of the device blocks that keep the old device.
    """
    if isinstance(node, str):
        return _in_style(node, words)
    if isinstance(node, dict):
        for key in list(node):
            if not (id(node) in skip and key in ("device_id", "entity_id")):
                new = substitute(node[key], words, skip)
                if new is not node[key]:
                    node[key] = new
            if isinstance(key, str) and (renamed := words.put(key)) != key:
                _rename_key(node, key, renamed)
    elif isinstance(node, list):
        repeated = _repeated(node)
        for index, item in enumerate(node):
            new = substitute(item, words, skip)
            if new is not item:
                node[index] = new
        # A list that named both entities now names one twice.
        for index in reversed(sorted(_repeated(node) - repeated)):
            del node[index]
    return node


def _repeated(items: list) -> set[int]:
    """The indexes of the items already seen earlier in the list."""
    seen: list[Any] = []
    repeated = set()
    for index, item in enumerate(items):
        if item in seen:
            repeated.add(index)
        else:
            seen.append(copy.deepcopy(item) if isinstance(item, (dict, list)) else item)
    return repeated


def _rename_key(node: dict, old: str, new: str) -> None:
    """Rename a key where it stands. One that is there already wins."""
    if new in node:
        del node[old]
        return
    if hasattr(node, "ca"):  # ruamel's mapping, with its comments
        position, value = list(node).index(old), node[old]
        comment = node.ca.items.pop(old, None)
        del node[old]
        node.insert(position, new, value)
        if comment is not None:
            node.ca.items[new] = comment
        return
    items = [(new if key == old else key, value) for key, value in node.items()]
    node.clear()
    node.update(items)


def _in_style(old: str, words: Words) -> str:
    """The text with its words replaced, quoted or folded in the file as it was."""
    text = words.put(old)
    if text == old:
        return old
    if type(old) is str:
        return text
    new = type(old)(text)
    if hasattr(old, "comment"):
        new.comment = old.comment
    if hasattr(old, "fold_pos"):
        # A fold is at a space, never inside an id.
        new.fold_pos = [len(words.put(old[:position])) for position in old.fold_pos]
    if (anchor := getattr(old, "yaml_anchor", lambda **_: None)(any=True)) is not None:
        new.yaml_set_anchor(anchor.value, always_dump=anchor.always_dump)
    return new


def _tail(node: Any) -> tuple[Any, Any, int] | None:
    """Where ruamel keeps the comment that follows a block: on its last value."""
    found = None
    while hasattr(node, "ca") and len(node):
        is_map = isinstance(node, dict)
        key = next(reversed(node)) if is_map else len(node) - 1
        found = (node, key, 2 if is_map else 0)
        node = node[key]
    return found


def _replacing(old: Any, new: dict) -> Any:
    """``new`` ready to stand where ``old`` was, followed by the same comments."""
    from ruamel.yaml.comments import CommentedMap, CommentedSeq

    def _commented(node: Any) -> Any:
        if hasattr(node, "ca"):
            return node
        if isinstance(node, dict):
            return CommentedMap((key, _commented(value)) for key, value in node.items())
        return CommentedSeq(map(_commented, node)) if isinstance(node, list) else node

    token = None
    if before := _tail(old):
        holder, key, slot = before
        if comment := holder.ca.items.get(key):
            # Moved, not copied: *new* may hold a piece of *old*.
            token, comment[slot] = comment[slot], None
    node = _commented(copy.deepcopy(new))
    if token is not None and (after := _tail(node)):
        holder, key, slot = after
        items = holder.ca.items.get(key) or [None, None, None, None]
        items[slot] = token
        holder.ca.items[key] = items
    return node


# ── The plan ─────────────────────────────────────────────────────────────────

class Rename(NamedTuple):
    """``new`` becomes ``old``, which becomes ``kept``."""

    old: str
    new: str
    kept: str
    old_registry_id: str
    new_registry_id: str


@dataclass(slots=True)
class FileEdit:
    """One YAML file, as it is and as it will be."""

    path: str
    name: str
    domain: str
    before: str
    after: str = ""
    entries: list[dict] = field(default_factory=list)


@dataclass(slots=True)
class StoreEdit:
    """A dashboard, or the energy settings: what Home Assistant stores itself."""

    kind: str
    key: str | None
    title: str
    before: dict
    after: dict


@dataclass(slots=True)
class EntryEdit:
    """The options of a helper that name one of the entities, or of another
    integration: Home Assistant may move those too, but rarely does."""

    entry_id: str
    title: str
    domain: str
    before: dict
    after: dict
    helper: bool


@dataclass(slots=True)
class Plan:
    """Everything a replacement does, and what it leaves."""

    old: Any
    new: Any
    pairs: list[Pair]
    candidates: dict[str, list[str]]
    unpaired_old: list[Any]
    unpaired_new: list[Any]
    renames: list[Rename] = field(default_factory=list)
    files: list[FileEdit] = field(default_factory=list)
    stores: list[StoreEdit] = field(default_factory=list)
    helpers: list[EntryEdit] = field(default_factory=list)
    # What the new device and entities get: registry id -> the fields to set.
    device: dict[str, Any] = field(default_factory=dict)
    old_device: dict[str, Any] = field(default_factory=dict)
    entities: dict[str, dict[str, Any]] = field(default_factory=dict)
    # The entities whose history, and whose statistics, the new one continues.
    history: tuple[set[str], set[str]] = field(default_factory=lambda: (set(), set()))
    # Stays as it is, with the reason. `refused` stops everything.
    left: list[dict] = field(default_factory=list)
    refused: list[dict] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        return not (self.renames or self.files or self.stores)

    def token(self) -> str:
        """The same for the same plan: what was previewed is what is applied."""
        content = [
            self.old.id, self.new.id, self.renames,
            [(edit.name, edit.before, edit.after) for edit in self.files],
            [(edit.kind, edit.key, edit.before, edit.after) for edit in self.stores],
            [(edit.entry_id, edit.before, edit.after) for edit in self.helpers],
            self.device, self.entities, sorted(self.history[0]), sorted(self.history[1]),
        ]
        return hashlib.sha256(_as_json(content, sort=True).encode()).hexdigest()[:16]


def _as_json(value: Any, *, sort: bool = False) -> str:
    """``sort`` to compare two values, whatever the order of their keys."""
    def _plain(item: Any) -> Any:
        if isinstance(item, (set, frozenset)):
            return sorted(item)
        return dict(item) if isinstance(item, Mapping) else str(item)

    return json.dumps(value, default=_plain, sort_keys=sort, ensure_ascii=False)


def _text_of(value: Any) -> str:
    """Every text of a tree, keys included, one per line. Not its JSON, where a
    line break is a letter stuck to the word that follows."""
    texts: list[str] = []
    left = [value]
    while left:
        item = left.pop()
        if isinstance(item, str):
            texts.append(item)
        elif isinstance(item, Mapping):
            left += [*item.keys(), *item.values()]
        elif isinstance(item, (list, tuple, set, frozenset)):
            left += item
        elif isinstance(item, Template):
            texts.append(item.template)
    return "\n".join(texts)


def _json_copy(value: Any) -> Any:
    return json.loads(_as_json(value))


class _Planner:
    def __init__(self, hass: HomeAssistant) -> None:
        self._hass = hass
        self._config_dir = str(hass.config.config_dir)
        self._devices = dr.async_get(hass)
        self._entities = er.async_get(hass)

    def _text(self, key: str, **params: Any) -> str:
        return notification_ts(self._hass, "fixes", key, **params)

    async def plan(self, old_id: str, new_id: str, chosen: Mapping[str, str | None]) -> Plan:
        old, new = self._devices.async_get(old_id), self._devices.async_get(new_id)
        if old is None or new is None:
            raise _error("device_not_found", f"no device {old_id if old is None else new_id}")
        if old.id == new.id:
            raise _error("replace_same", "the two devices are the same")

        old_family, new_family = self._family(old), self._family(new)
        owned = self._entries(old_family)
        olds, news = _to_replace(owned), self._running(new_family)
        plan = self._pair(old, new, olds, news, chosen)
        by_id = {entry.entity_id: entry for entry in (*olds, *news)}

        self._device_ids = self._device_map(old, new, old_family, plan.pairs, by_id)
        self._paired = {pair.old: by_id[pair.new] for pair in plan.pairs}
        self._old_ids = {entry.entity_id for entry in owned}
        # The new entity goes by the name of the old one from now on.
        self._words = Words({
            **{pair.new: pair.old for pair in plan.pairs},
            **{by_id[pair.old].id: by_id[pair.new].id for pair in plan.pairs},
            **self._device_ids,
        })
        # Looked for, never replaced: the radio or network address of the old
        # device, and the id it had while several integrations shared it.
        # A child device has neither, and Home Assistant reports who asks it.
        known = [] if _is_child(old) else [
            *(value for _, value in old.connections or ()), getattr(old, "composite_device_id", None)]
        self._traces = Words(dict.fromkeys(filter(None, known)))

        await self._plan_renames(plan, by_id)
        await self._plan_files(plan)
        await self._plan_stores(plan)
        self._plan_helpers(plan, {
            entry.config_entry_id for entry in (*olds, *news)
        } | _config_entries(old) | _config_entries(new))
        self._plan_people(plan)
        self._plan_identity(plan, by_id)
        return plan

    def others(self, old_id: str) -> tuple[Any, list[Any], list[tuple[Any, list[Any]]]]:
        """A device, what it is there for, and every other device that is in
        use, with its entities."""
        if (old := self._devices.async_get(old_id)) is None:
            raise _error("device_not_found", f"no device {old_id}")
        family = self._family(old)
        own = {device.id for device in family}
        devices = {
            device.id: device
            for device in (*iter_devices(self._devices), *(getattr(self._devices, "child_devices", None) or ()))
        }
        return old, what_it_is(_to_replace(self._entries(family))), [
            (device, self._running(self._family(device))) for device in devices.values()
            if device.id not in own and device.disabled_by is None and _is_service(device) == _is_service(old)
        ]

    # ── Devices and entities ─────────────────────────────────────────────

    def _running(self, family: list[Any]) -> list[Any]:
        return [entry for entry in self._entries(family) if entry.disabled_by is None]

    def _family(self, device: Any) -> list[Any]:
        """A device and its child devices, the sockets of a power strip."""
        return [device, *(
            child for child in getattr(self._devices, "child_devices", None) or ()
            if child.parent_device_id == device.id
        )]

    def _entries(self, family: list[Any]) -> list[Any]:
        """The entities of the device itself. Home Assistant files the entity of
        a helper under the device it reads: that one moves with the helper."""
        own = _config_entries(family[0])
        found = {
            entry.entity_id: entry for device in family
            for entry in er.async_entries_for_device(
                self._entities, device.id, include_disabled_entities=True)
            # Before 2026.9 a device belonged to its helpers too.
            if entry.config_entry_id in (*own, None) and not self._is_helper(entry.platform)
        }
        return sorted(found.values(), key=lambda entry: entry.entity_id)

    def _is_helper(self, domain: str) -> bool:
        try:
            return async_get_loaded_integration(self._hass, domain).integration_type == "helper"
        except IntegrationNotLoaded:
            return False

    def _pair(
        self, old: Any, new: Any, olds: list[Any], news: list[Any], chosen: Mapping[str, str | None]
    ) -> Plan:
        """What stands out, then what the user chose instead."""
        ids = {entry.entity_id for entry in olds}, {entry.entity_id for entry in news}
        for one, other in chosen.items():
            if one not in ids[0] or (other and (
                other not in ids[1] or domain_of(one) != domain_of(other)
            )):
                raise _error(
                    "replace_pair_invalid", f"{other} cannot replace {one}", old=one, new=other or "–",
                )
        wanted = [other for other in chosen.values() if other]
        if twice := [other for other, count in Counter(wanted).items() if count > 1]:
            raise _error("replace_pair_invalid", f"{twice[0]} is chosen twice",
                         old=next(o for o, n in chosen.items() if n == twice[0]), new=twice[0])

        found = pair_entities(olds, news)
        pairs = sorted([
            *pair_entities(
                [entry for entry in olds if entry.entity_id not in chosen],
                [entry for entry in news if entry.entity_id not in wanted],
            ).pairs,
            *(Pair(one, other, CHOSEN) for one, other in chosen.items() if other),
        ])
        used = {entity_id for pair in pairs for entity_id in pair[:2]}
        return Plan(
            old, new, pairs, found.candidates,
            [entry for entry in olds if entry.entity_id not in used],
            [entry for entry in news if entry.entity_id not in used],
        )

    @staticmethod
    def _device_map(
        old: Any, new: Any, family: list[Any], pairs: list[Pair], by_id: dict[str, Any]
    ) -> dict[str, str]:
        """The new device for the old one, and for each of its children the one
        that took most of its entities."""
        found = {old.id: new.id}
        for child in family[1:]:
            votes = Counter(
                by_id[pair.new].device_id for pair in pairs if by_id[pair.old].device_id == child.id
            )
            if votes:
                found[child.id] = votes.most_common(1)[0][0]
        return found

    # ── Names and history ────────────────────────────────────────────────

    async def _plan_renames(self, plan: Plan, by_id: dict[str, Any]) -> None:
        names = {pair.old: [f"{pair.old}_old", *(f"{pair.old}_old_{n}" for n in range(2, 21))]
                 for pair in plan.pairs}
        states, statistics = await _async_recorded(
            self._hass, [name for old, kept in names.items() for name in (old, *kept)]
        )
        # A name with a history of its own, left by an earlier replacement, would
        # keep Home Assistant from moving this one there.
        busy = states | statistics
        for pair in plan.pairs:
            kept = next((
                name for name in names[pair.old]
                if name not in busy and name not in self._entities.entities
                and self._hass.states.async_available(name)
            ), None)
            if kept is None:
                raise _error("replace_pair_invalid", f"no free name for {pair.old}",
                             old=pair.old, new=pair.new)
            plan.renames.append(Rename(
                pair.old, pair.new, kept, by_id[pair.old].id, by_id[pair.new].id,
            ))
        plan.history = (states & names.keys(), statistics & names.keys())

    # ── YAML files ───────────────────────────────────────────────────────

    async def _plan_files(self, plan: Plan) -> None:
        opened, found = await self._hass.async_add_executor_job(self._read_files)
        for where, what in found:
            plan.left.append(self._left(where, "replace_by_hand", what=what, where=where))
        if not opened:
            return
        offers = await self._offers()
        for edit, target in opened:
            await self._edit_file(plan, edit, target, offers)
            if edit.entries:
                edit.after = await self._hass.async_add_executor_job(_dumped, target)
                plan.files.append(edit)

    def _read_files(self) -> tuple[list[tuple[FileEdit, EditTarget]], list[tuple[str, str]]]:
        """The files to edit, and each line of the others that names something."""
        opened: list[tuple[FileEdit, EditTarget]] = []
        found: list[tuple[str, str]] = []
        seen: set[str] = set()
        for domain, default, shape in _DOMAINS:
            for path in iter_domain_files(self._config_dir, domain, default):
                if (text := _read(path)) is None:
                    continue
                name, words = self._relative(path), [self._traces]
                if self._words.found(text):
                    try:
                        opened.append((FileEdit(path, name, domain, text), read_for_edit(path, shape)))
                    except UnsafeToEdit as err:
                        _LOGGER.debug("Not editable, to be changed by hand: %s", err)
                        words.append(self._words)
                seen.add(os.path.normcase(os.path.abspath(path)))
                found += _lines_naming(name, text, words)
        for path in _config_files(self._config_dir):
            if os.path.normcase(os.path.abspath(path)) not in seen and (text := _read(path)):
                found += _lines_naming(self._relative(path), text, [self._traces, self._words])
        return opened, found

    def _relative(self, path: str) -> str:
        return os.path.relpath(path, self._config_dir).replace(os.sep, "/")

    async def _offers(self) -> dict[str, list[dict]]:
        """The triggers, conditions and actions the new device offers in the editor."""
        from homeassistant.components.device_automation import (
            DeviceAutomationType,
            async_get_device_automations,
        )

        offers: dict[str, list[dict]] = {}
        for role in ("trigger", "condition", "action"):
            offers[role] = []
            for device_id in set(self._device_ids.values()):
                try:
                    listed = await async_get_device_automations(
                        self._hass, DeviceAutomationType[role.upper()], [device_id])
                    offers[role] += listed.get(device_id, [])
                except Exception as err:  # noqa: BLE001 — an integration that fails offers nothing
                    _LOGGER.warning("Could not read the %ss of device %s: %s", role, device_id, err)
        return offers

    async def _edit_file(
        self, plan: Plan, edit: FileEdit, target: EditTarget, offers: dict[str, list[dict]]
    ) -> None:
        document = target.document
        places = list(document.items()) if isinstance(document, dict) else list(enumerate(document))
        for place, entry in places:
            if not isinstance(entry, dict) or not self._words.found(_as_json(entry)):
                continue
            before = copy.deepcopy(entry)
            name = str(entry.get("alias") or entry.get("name") or entry.get("id") or place)
            changes, left = self._edit_entry(edit.domain, name, entry, offers)
            if entry != before:
                key = str(place if edit.domain == "script" else entry.get("id") or "")
                error = await async_validation_error(self._hass, edit.domain, target.yaml, entry, key)
                if error is None:
                    edit.entries.append({"name": name, "changes": changes})
                elif await async_validation_error(
                    self._hass, edit.domain, target.yaml, before, key
                ) is not None:
                    # Broken already: nothing to do with this replacement.
                    document[place] = before
                    left = [self._left(name, "replace_already_refused", name=name)]
                else:
                    plan.refused.append({"where": f"{name} ({edit.name})", "error": error})
            plan.left += left

    def _edit_entry(
        self, domain: str, name: str, entry: dict, offers: dict[str, list[dict]]
    ) -> tuple[list[str], list[dict]]:
        """Rewrite one automation, script or scene in place."""
        changes: list[str] = []
        left: list[dict] = []
        kept: set[int] = set()
        if domain != "scene":
            # A script is a list of actions, as those of an automation.
            holder = entry if domain == "automation" else {"action": entry.get("sequence")}
            blocks = list(device_conversion.iter_blocks(holder))
            steps = [block.config for block in blocks if block.role == "action"]
            old_style = any("service" in s for s in steps) and not any("action" in s for s in steps)
            for block in blocks:
                done = self._edit_block(block, offers, "service" if old_style else "action")
                if done is None:
                    continue
                new, key, params = done
                note = self._change_note(block.path, key, **params)
                if key in ("replace_unpaired", "replace_not_offered"):
                    kept |= {id(block.config), id(block.config.get("target"))}
                    left.append({"where": name, "reason": key, "text": note})
                    continue
                changes.append(note)
                if new is not None:
                    device_conversion.replace(holder, block.path, _replacing(block.config, new))
            if domain == "script" and holder["action"] is not entry.get("sequence"):
                entry["sequence"] = holder["action"]
        substitute(entry, self._words, frozenset(kept))
        return changes, left

    def _change_note(self, path: tuple, key: str, **params: Any) -> str:
        """`Action 2: …`, as the fix of a single block says it."""
        head = self._text(f"label_{path[0]}", n=path[1])
        nested = f" › {device_conversion.location(path[2:])}" if len(path) > 2 else ""
        return f"{head}{nested}: {self._text(key, **params)}"

    def _edit_block(
        self, block: device_conversion.Block, offers: dict[str, list[dict]], service_key: str
    ) -> tuple[dict | None, str, dict] | None:
        """What becomes of one block: its replacement if it has one, and the text
        that says so. None when it does not name the old device."""
        config, role = block.config, block.role
        reference = device_conversion.device_reference(role, config)
        if reference == "target":
            return self._edit_target(config)
        if reference is None or not isinstance(config["device_id"], str) or (
            config["device_id"] not in self._device_ids
        ):
            return None

        what = {"what": f"{config.get('domain', '')}.{config.get('type', '')}"}
        entity_id = None
        if isinstance(raw := config.get("entity_id"), str):
            entity_id = er.async_resolve_entity_id(self._entities, raw)
            if entity_id in self._old_ids and entity_id not in self._paired:
                return None, "replace_unpaired", what
            conversion = device_conversion.convert(self._hass, role, config, service_key=service_key)
            if conversion is not None and conversion.new is not None:
                return conversion.new, conversion.note, conversion.params

        # Nothing to watch in its place: a button of a remote, a type with no
        # known equivalent. The same one on the new device, or none.
        wanted = self._paired[entity_id].id if entity_id in self._paired else raw
        if not any(self._same_offer(config, offer, wanted) for offer in offers.get(role, ())):
            return None, "replace_not_offered", what
        return None, "replace_swapped", what

    def _same_offer(self, config: Mapping, offer: Mapping, registry_id: str | None) -> bool:
        offered = offer.get("entity_id")
        if (er.async_resolve_entity_id(self._entities, offered) if offered else None) != (
            er.async_resolve_entity_id(self._entities, registry_id) if registry_id else None
        ):
            return False
        return all(
            config.get(key) == value for key, value in offer.items()
            if key not in ("metadata", "device_id", "entity_id", "platform", "trigger", "condition")
        )

    def _edit_target(self, config: Mapping) -> tuple[dict | None, str, dict] | None:
        """A service call aimed at the device: at its entities, when all have a
        match. At the new device otherwise."""
        ids = config["target"]["device_id"]
        ids = [ids] if isinstance(ids, str) else list(ids or [])
        if not any(device_id in self._device_ids for device_id in ids):
            return None
        what = {"what": "target.device_id"}
        if len(ids) == 1:
            conversion = device_conversion.convert_device_target(self._hass, config)
            if conversion.new is not None:
                aimed = conversion.new["target"]["entity_id"]
                aimed = {aimed} if isinstance(aimed, str) else set(aimed)
                aimed &= self._old_ids
                if aimed <= self._paired.keys():
                    return conversion.new, conversion.note, conversion.params
                if aimed.isdisjoint(self._paired):
                    return None, "replace_unpaired", what
        return None, "replace_swapped", what

    def _left(self, place: str, reason: str, **params: Any) -> dict:
        return {"where": place, "reason": reason, "text": self._text(reason, **params)}

    # ── What Home Assistant stores ───────────────────────────────────────

    async def _plan_stores(self, plan: Plan) -> None:
        for kind, key, title in await _async_stores(self._hass):
            try:
                config = await _async_load_store(self._hass, kind, key)
            except Exception as err:  # noqa: BLE001 — one dashboard must not cost the others
                _LOGGER.warning("Could not read the %s %s: %s", kind, key or "", err)
                continue
            if config and self._words.found(_as_json(config)):
                before = _json_copy(config)
                after = substitute(copy.deepcopy(before), self._words)
                plan.stores.append(StoreEdit(kind, key, title or str(config.get("title") or key), before, after))

    def _plan_helpers(self, plan: Plan, own_entries: set[str]) -> None:
        """The helpers, whose options name an entity or its registry id.

        Not the integrations of the two devices: what they keep under the id of
        the old device is about that very device.
        """
        named = Words(dict.fromkeys(rename.old for rename in plan.renames))
        for entry in self._hass.config_entries.async_entries():
            if entry.domain == DOMAIN or entry.entry_id in own_entries:
                continue
            before = _json_copy({
                key: value for key, value in entry.options.items()
                if (text := _text_of(value)) and (named.found(text) or self._words.found(text))
            })
            if before:
                plan.helpers.append(EntryEdit(
                    entry.entry_id, entry.title, entry.domain, before,
                    substitute(copy.deepcopy(before), self._words), self._is_helper(entry.domain),
                ))
            parts = getattr(entry, "subentries", None) or {}
            for word in self._words.found(_text_of([entry.data, *(part.data for part in parts.values())])):
                plan.left.append(self._left(entry.title, "replace_by_hand", what=word, where=entry.title))

    def _plan_people(self, plan: Plan) -> None:
        """A person already followed by the new phone, under the name it loses."""
        for state in self._hass.states.async_all("person"):
            for word in self._words.found(_as_json(state.attributes.get("device_trackers") or [])):
                plan.left.append(self._left(state.name, "replace_by_hand", what=word, where=state.name))

    # ── Room, labels, names ──────────────────────────────────────────────

    def _plan_identity(self, plan: Plan, by_id: dict[str, Any]) -> None:
        old, new = plan.old, plan.new
        if old.area_id and not new.area_id:
            plan.device["area_id"] = old.area_id
        if set(old.labels) - set(new.labels):
            plan.device["labels"] = set(old.labels) | set(new.labels)
        name = old.name_by_user or old.name
        if name and not new.name_by_user and name != new.name:
            plan.device["name_by_user"] = name
            plan.old_device["name_by_user"] = f"{name} (old)"

        for pair in plan.pairs:
            if fields := _identity(by_id[pair.old], by_id[pair.new]):
                plan.entities[by_id[pair.new].id] = fields


def _identity(old: Any, new: Any) -> dict[str, Any]:
    """What the user set on the old entity, and did not set on the new one."""
    fields: dict[str, Any] = {}
    for key in ("name", "icon"):
        if getattr(old, key) and not getattr(new, key):
            fields[key] = getattr(old, key)
    # Home Assistant refuses a room of its own to an entity without a name of its own.
    if old.area_id and not new.area_id and (fields.get("name") or new.name or new.original_name):
        fields["area_id"] = old.area_id
    if set(old.labels) - set(new.labels):
        fields["labels"] = set(old.labels) | set(new.labels)
    if old.hidden_by == er.RegistryEntryHider.USER and new.hidden_by is None:
        fields["hidden_by"] = er.RegistryEntryHider.USER
    if any(isinstance(alias, str) and alias not in new.aliases for alias in old.aliases):
        fields["aliases"] = type(new.aliases)(
            [*old.aliases, *(alias for alias in new.aliases if alias not in old.aliases)])

    options: dict[str, dict] = {}
    for assistant in _ASSISTANTS:
        # Home Assistant writes its own default there: the old one's is the user's.
        mine, theirs = new.options.get(assistant, {}), old.options.get(assistant, {})
        if any(mine.get(key) != value for key, value in theirs.items()):
            options[assistant] = {**mine, **theirs}
    domain = domain_of(old.entity_id)
    if domain in ("sensor", "number") and same_class(old, new):
        mine, theirs = new.options.get(domain, {}), old.options.get(domain, {})
        if extra := {key: theirs[key] for key in _USER_UNITS if key in theirs and key not in mine}:
            options[domain] = {**mine, **extra}
    if options:
        fields["options"] = options
    return fields


def _to_replace(entries: list[Any]) -> list[Any]:
    """Those in use. A device switched off because it is dead takes its entities
    with it; one the user or the integration switched off is left where it is."""
    return [
        entry for entry in entries
        if entry.disabled_by in (None, er.RegistryEntryDisabler.DEVICE,
                                 er.RegistryEntryDisabler.CONFIG_ENTRY)
    ]


def _is_child(device: Any) -> bool:
    return getattr(device, "parent_device_id", None) is not None


def _is_service(device: Any) -> bool:
    # A child device answers `entry_type` too, but Home Assistant reports who asks it.
    return not _is_child(device) and device.entry_type is not None


def _config_entries(device: Any) -> set[str]:
    """The config entry of a device, or those it had before 2026.9."""
    if (entry_id := getattr(device, "config_entry_id", None)) is not None:
        return {entry_id}
    return set(getattr(device, "config_entries", None) or ())


# ── Files ────────────────────────────────────────────────────────────────────

def _read(path: str) -> str | None:
    try:
        if os.path.getsize(path) > _BIGGEST_FILE:
            return None
        with open(path, encoding="utf-8") as fh:
            return fh.read()
    except (OSError, UnicodeDecodeError) as err:
        _LOGGER.debug("Not read: %s", err)
        return None


def _config_files(config_dir: str) -> Iterable[str]:
    try:
        names = sorted(os.listdir(config_dir))
    except OSError:
        return
    for name in names:
        path = os.path.join(config_dir, name)
        if name.startswith("."):
            continue
        if os.path.isdir(path):
            if name not in _NOT_CONFIG:
                yield from walk_yaml_dir(path)
        elif name.lower().endswith((".yaml", ".yml")):
            yield path


def _lines_naming(name: str, text: str, words: list[Words]) -> list[tuple[str, str]]:
    """Where a file names something, and what. Never the line itself, which may
    hold a password."""
    if not any(one.found(text) for one in words):
        return []
    return [
        (f"{name}:{number}", what)
        for number, line in enumerate(text.splitlines(), 1)
        if not line.lstrip().startswith("#")
        for one in words for what in one.found(line)
    ]


def _dumped(target: EditTarget) -> str:
    buffer = io.StringIO()
    target.yaml.dump(target.document, buffer)
    return buffer.getvalue()


def _digest(text: str | None) -> str | None:
    return None if text is None else hashlib.sha256(text.encode()).hexdigest()


def _same(one: Any, other: Any) -> bool:
    return _as_json(one, sort=True) == _as_json(other, sort=True)


# ── Dashboards and energy ────────────────────────────────────────────────────

def _dashboards(hass: HomeAssistant) -> dict:
    lovelace = hass.data.get("lovelace")
    found = lovelace.get("dashboards") if isinstance(lovelace, dict) else getattr(lovelace, "dashboards", None)
    return found if isinstance(found, dict) else {}


async def _async_stores(hass: HomeAssistant) -> list[tuple[str, str | None, str | None]]:
    """Kind, key and title of everything stored that can name an entity. The
    dashboards written in YAML are read with the other files."""
    panels = hass.data.get("frontend_panels") or {}
    found: list[tuple[str, str | None, str | None]] = [
        ("dashboard", key, getattr(panels.get(key or "lovelace"), "sidebar_title", None))
        for key, dashboard in _dashboards(hass).items()
        if getattr(dashboard, "mode", "storage") == "storage"
    ]
    if "energy" in hass.config.components:
        from homeassistant.helpers.translation import async_get_translations

        texts = await async_get_translations(hass, hass.config.language, "title", ["energy"])
        found.append(("energy", None, texts.get("component.energy.title", "energy")))
    return found


async def _async_load_store(hass: HomeAssistant, kind: str, key: str | None) -> dict | None:
    if kind == "energy":
        from homeassistant.components.energy.data import async_get_manager

        return (await async_get_manager(hass)).data
    from homeassistant.components.lovelace.const import ConfigNotFound

    try:
        return await _dashboards(hass)[key].async_load(False)
    except (ConfigNotFound, KeyError):  # generated by Home Assistant, or gone
        return None


async def _async_save_store(hass: HomeAssistant, kind: str, key: str | None, config: dict) -> None:
    if kind == "energy":
        from homeassistant.components.energy.data import async_get_manager

        await (await async_get_manager(hass)).async_update(config)
        return
    await _dashboards(hass)[key].async_save(config)


# ── History ──────────────────────────────────────────────────────────────────

async def _async_recorded(hass: HomeAssistant, entity_ids: list[str]) -> tuple[set[str], set[str]]:
    """Which of these have a history, and which have long-term statistics."""
    if not entity_ids or "recorder" not in hass.config.components:
        return set(), set()
    from homeassistant.components.recorder.statistics import get_metadata
    from homeassistant.helpers.recorder import get_instance, session_scope

    instance = get_instance(hass)

    def _query() -> tuple[set[str], set[str]]:
        with session_scope(hass=hass, read_only=True) as session:
            known = instance.states_meta_manager.get_many(entity_ids, session, False)
        return (
            {entity_id for entity_id, metadata_id in known.items() if metadata_id is not None},
            set(get_metadata(hass, statistic_ids=set(entity_ids))),
        )

    return await instance.async_add_executor_job(_query)


def _swap_history(hass: HomeAssistant, names: list[tuple[str, str]], states: set[str], statistics: set[str]) -> None:
    """Exchange the history of the two names of each pair.

    Queued to the recorder, which does them in order, after the renames Home
    Assistant queued itself.
    """
    if not (states or statistics):
        return
    from homeassistant.components.recorder.statistics import async_update_statistics_metadata
    from homeassistant.helpers.recorder import get_instance

    instance = get_instance(hass)
    for name, kept in names:
        aside = f"{name}_haca_swap"
        for source, target in ((name, aside), (kept, name), (aside, kept)):
            if name in statistics:
                async_update_statistics_metadata(hass, source, new_statistic_id=target)
            if name in states:
                instance.async_update_states_metadata(source, new_entity_id=target)


# ── The automations an exchange would start ─────────────────────────────────

def _triggers(config: Any) -> str:
    """What starts an automation, as text. Naming a lamp in an action is not listening to it."""
    config = config if isinstance(config, Mapping) else {}
    return _text_of([config.get(key) for key in ("trigger", "triggers", "trigger_variables")])


def _followed(hass: HomeAssistant, own_entries: set[str]) -> dict[str, str]:
    """Each entity that may follow another one → the text that says which."""
    entities = er.async_get(hass)
    followed: dict[str, list[str]] = {}
    for state in hass.states.async_all():
        entry = entities.async_get(state.entity_id)
        if state.domain != "automation" and not (entry and entry.platform == DOMAIN):
            followed[state.entity_id] = [_text_of(state.attributes)]
    for config in hass.config_entries.async_entries():
        if config.domain == DOMAIN or config.entry_id in own_entries:
            continue
        parts = getattr(config, "subentries", None) or {}
        text = _text_of([config.data, config.options, *(part.data for part in parts.values())])
        for entry in er.async_entries_for_config_entry(entities, config.entry_id):
            followed.setdefault(entry.entity_id, []).append(text)
    # Those of a file have no entry: only the running entity knows its templates.
    for platform in async_get_platforms(hass, "template"):
        for entity_id, entity in platform.entities.items():
            coordinator = getattr(entity, "coordinator", None)
            followed.setdefault(entity_id, []).append(
                _text_of([getattr(entity, "_config", None), getattr(coordinator, "config", None)]))
    return {entity_id: "\n".join(texts) for entity_id, texts in followed.items()}


def _listening(
    hass: HomeAssistant, renames: Iterable[Mapping[str, str]], own_entries: set[str],
) -> tuple[list[str], list[str]]:
    """The automations that are on and listen to what is renamed, and the
    entities whose state will come and go.

    Directly, or through what follows it: a group, a person, a template, a
    helper. Or through one of these automations, since turning it off is seen
    too. Each comes after those it listens to: turned on in this order and off
    in the other, none sees another change.
    """
    entities = er.async_get(hass)
    automations = {
        entity.entity_id: _triggers(getattr(entity, "raw_config", None))
        for entity in getattr(hass.data.get(AUTOMATIONS), "entities", ()) if entity.is_on
    }
    texts = {**_followed(hass, own_entries), **automations}
    names = {
        rename[key] for rename in renames
        for key in ("old", "new", "kept", "old_registry_id", "new_registry_id")
    }
    reached = {name for name in names if hass.states.get(name)}
    latest = names
    while latest:
        words = Words(dict.fromkeys(latest))
        found = {
            name for name, text in texts.items()
            # The plain search first: it is much faster, and nearly always says no.
            if name not in reached and any(word in text for word in latest) and words.found(text)
        }
        reached |= found
        # A device trigger names an entity by its registry id.
        latest = found | {entry.id for name in found if (entry := entities.async_get(name))}

    left = [name for name in automations if name in reached]
    words = Words(dict.fromkeys(left))
    listens_to = {name: set(words.found(automations[name])) - {name} for name in left}
    ordered: list[str] = []
    while left:
        # None is ready when they go round in circles.
        ready = [name for name in left if listens_to[name].isdisjoint(left)] or left
        ordered += ready
        left = [name for name in left if name not in ready]
    return ordered, sorted(reached - automations.keys())


# ── Applying, and putting back ───────────────────────────────────────────────

class _Runner:
    """Does what a journal says, or undoes as much of it as was done.

    The journal is plain JSON, holds both sides of every change, and is complete
    before the first one. Putting back looks at what is there and touches only
    what is as the replacement left it, so it can run after a stop at any point.
    """

    def __init__(self, hass: HomeAssistant, journal: dict, context: Any = None) -> None:
        self._hass = hass
        self._journal = journal
        self._context = context
        self._config_dir = str(hass.config.config_dir)
        self._entities = er.async_get(hass)
        self._devices = dr.async_get(hass)
        self.last_error: Exception | None = None
        # On top of those a power cut left off.
        own_entries = {
            entry_id for side in ("old", "new")
            if (device := self._devices.async_get(journal[side]["id"]))
            for entry_id in _config_entries(device)
        }
        listening, moving = _listening(hass, journal["renames"], own_entries)
        journal["paused"] = list(dict.fromkeys([*journal.get("paused", ()), *listening]))
        self._live = [
            entry.id if (entry := self._entities.async_get(name)) else name
            for name in moving if self._is_live(name)
        ]

    async def apply(self, files: list[FileEdit]) -> None:
        for edit in files:
            await self._hass.async_add_executor_job(atomic_write, edit.path, edit.after)
        await self._pause()
        await self._rename_all()
        await self._set_helpers("after")
        for store in self._journal["stores"]:
            await _async_save_store(self._hass, store["kind"], store["key"], copy.deepcopy(store["after"]))
        self._set_identity("after")
        await self._reload()
        await self._settle()
        for automation in list(self._journal["paused"]):
            await self._resume(automation)
        # Last: from here on nothing can fail any more.
        self._swap()

    async def undo(self) -> list[str]:
        """What could not be put back."""
        problems: list[str] = []

        async def _try(what: str, action: Callable[[], Any]) -> None:
            try:
                result = action()
                if inspect.isawaitable(result):  # a job of the executor is no coroutine
                    await result
            except Exception as err:  # noqa: BLE001 — the rest must still be put back
                _LOGGER.error("Could not put back %s: %s", what, err, exc_info=True)
                problems.append(what)
                self.last_error = err

        await _try("automations", self._pause)
        if self._journal.get("swapped"):
            await _try("history", self._swap)
        await _try("names", lambda: self._set_identity("before"))
        for store in self._journal["stores"]:
            await _try(store["title"], lambda store=store: self._restore_store(store))
        for rename in self._journal["renames"]:
            await _try(rename["old"], lambda rename=rename: self._rename_back(rename))
        await _try("helpers", lambda: self._set_helpers("before"))
        for record in self._journal["files"]:
            await _try(record["name"], lambda record=record: self._hass.async_add_executor_job(
                self._restore_file, record))
        await _try("reload", self._reload)
        await self._settle()
        for automation in list(self._journal["paused"]):
            await _try(automation, lambda automation=automation: self._resume(automation))
        return problems

    # ── Each step ────────────────────────────────────────────────────────

    async def _switch(self, automation: str, service: str, **data: Any) -> None:
        await self._hass.services.async_call(
            "automation", service, {"entity_id": automation, **data}, blocking=True, context=self._context)

    async def _pause(self) -> None:
        for automation in reversed(self._journal["paused"]):
            # What it is doing goes on, only its triggers stop.
            await self._switch(automation, "turn_off", stop_actions=False)

    async def _resume(self, automation: str) -> None:
        if self._hass.states.get(automation) is not None:  # deleted since a power cut
            await self._switch(automation, "turn_on")
            if self._hass.states.get(automation).state != "on":
                raise ReplacementError(f"{automation} did not turn on again")
        self._journal["paused"].remove(automation)

    def _is_live(self, entity_id: str | None) -> bool:
        state = self._hass.states.get(entity_id) if entity_id else None
        return state is not None and state.state not in ("unavailable", "unknown")

    async def _settle(self) -> None:
        """Wait for what had a value to have one again: an automation turned on
        before would take its return for a change."""
        deadline = self._hass.loop.time() + _SETTLE_TIMEOUT
        while not all(self._is_live(self._entity_id(key)) for key in self._live):
            if self._hass.loop.time() > deadline:
                _LOGGER.warning("Some entities have no value yet after the replacement: %s", [
                    name for key in self._live if not self._is_live(name := self._entity_id(key) or key)])
                return
            await asyncio.sleep(0.05)

    def _restore_file(self, record: dict) -> None:
        path = os.path.join(self._config_dir, *record["name"].split("/"))
        if _digest(_read(path)) == record["after"]:
            restore_snapshot(self._config_dir, record["backup"], path)

    async def _restore_store(self, store: dict) -> None:
        if _same(await _async_load_store(self._hass, store["kind"], store["key"]), store["after"]):
            await _async_save_store(self._hass, store["kind"], store["key"], copy.deepcopy(store["before"]))

    def _entity_id(self, registry_id: str) -> str | None:
        return er.async_resolve_entity_id(self._entities, registry_id)

    async def _rename(self, entity_id: str, name: str) -> None:
        """Rename an entity once its new name is free: Home Assistant takes the
        old entity out of the states a little after its own rename."""
        deadline = self._hass.loop.time() + _RENAME_TIMEOUT
        while not (name not in self._entities.entities and self._hass.states.async_available(name)):
            if self._hass.loop.time() > deadline:
                break  # Home Assistant says why it refuses
            await asyncio.sleep(0.05)
        self._entities.async_update_entity(entity_id, new_entity_id=name)

    async def _rename_all(self) -> None:
        for rename in self._journal["renames"]:
            shown = self._hass.states.get(rename["new"]) is not None
            await self._rename(rename["old"], rename["kept"])
            await self._rename(rename["new"], rename["old"])
            # The helpers and automations reloaded next look for it.
            deadline = self._hass.loop.time() + _RENAME_TIMEOUT
            while shown and self._hass.states.get(rename["old"]) is None:
                if self._hass.loop.time() > deadline:
                    raise ReplacementError(f"{rename['new']} did not come back as {rename['old']}")
                await asyncio.sleep(0.05)

    async def _rename_back(self, rename: dict) -> None:
        if self._entity_id(rename["new_registry_id"]) == rename["old"]:
            await self._rename(rename["old"], rename["new"])
        if self._entity_id(rename["old_registry_id"]) == rename["kept"]:
            await self._rename(rename["kept"], rename["old"])

    async def _set_helpers(self, side: str) -> None:
        for helper in self._journal["helpers"]:
            entry = self._hass.config_entries.async_get_entry(helper["entry_id"])
            if entry is None:
                continue
            wanted = helper[side]
            if _json_copy({key: entry.options.get(key) for key in wanted}) == wanted:
                continue
            running = entry.state is ConfigEntryState.LOADED
            self._hass.config_entries.async_update_entry(
                entry, options={**entry.options, **copy.deepcopy(wanted)})
            if running and not await self._hass.config_entries.async_reload(entry.entry_id):
                raise ReplacementError(f"{entry.title} did not start again")

    def _set_identity(self, side: str) -> None:
        for registry_id, fields in self._journal["entities"].items():
            if (entity_id := self._entity_id(registry_id)) is None:
                continue
            entry = self._entities.async_get(entity_id)
            for assistant, sides in fields.get("options", {}).items():
                if side == "after" or dict(entry.options.get(assistant, {})) == sides["after"]:
                    self._entities.async_update_entity_options(entity_id, assistant, sides[side])
            wanted = self._fields_to_set(entry, fields, side)
            if wanted:
                self._entities.async_update_entity(entity_id, **wanted)
        for device_id, fields in self._journal["devices"].items():
            if (device := self._devices.async_get(device_id)) is None:
                continue
            if wanted := self._fields_to_set(device, fields, side):
                update = (
                    self._devices.async_update_child_device if _is_child(device)
                    else self._devices.async_update_device
                )
                update(device_id, **wanted)

    @staticmethod
    def _fields_to_set(item: Any, fields: dict, side: str) -> dict[str, Any]:
        """The fields of one side. Putting back leaves what was changed since."""
        return {
            key: _from_json(key, sides[side], getattr(item, key))
            for key, sides in fields.items()
            if key != "options"
            and (side == "after" or _to_json(key, getattr(item, key)) == sides["after"])
        }

    async def _reload(self) -> None:
        for domain in dict.fromkeys(record["domain"] for record in self._journal["files"]):
            if self._hass.services.has_service(domain, "reload"):
                await self._hass.services.async_call(domain, "reload", blocking=True, context=self._context)

    def _swap(self) -> None:
        history = self._journal["history"]
        _swap_history(
            self._hass, [(rename["old"], rename["kept"]) for rename in self._journal["renames"]],
            set(history["states"]), set(history["statistics"]),
        )
        self._journal["swapped"] = not self._journal.get("swapped")


def _to_json(key: str, value: Any) -> Any:
    if key == "labels":
        return sorted(value)
    if key == "aliases":  # Home Assistant's own name for the entity is no text
        aliases = [alias if isinstance(alias, str) else None for alias in value]
        return aliases if isinstance(value, list) else sorted(aliases, key=str)
    return value if value is None else str(value)


def _from_json(key: str, value: Any, like: Any) -> Any:
    if key == "labels":
        return set(value)
    if key == "aliases":
        own_name = getattr(er, "COMPUTED_NAME", None)
        return type(like)(own_name if alias is None else alias for alias in value)
    if key == "hidden_by" and value is not None:
        return er.RegistryEntryHider(value)
    return value


def _journal_of(hass: HomeAssistant, plan: Plan) -> dict:
    """Both sides of every change, before any of them is made."""
    entities, devices = er.async_get(hass), dr.async_get(hass)

    def _sides(item: Any, fields: dict[str, Any]) -> dict:
        sides = {
            key: {"before": _to_json(key, getattr(item, key)), "after": _to_json(key, value)}
            for key, value in fields.items() if key != "options"
        }
        if options := fields.get("options"):
            sides["options"] = {
                domain: {"before": dict(item.options[domain]) if domain in item.options else None,
                         "after": dict(value)}
                for domain, value in options.items()
            }
        return sides

    return {
        "old": {"id": plan.old.id, "name": _name(plan.old)},
        "new": {"id": plan.new.id, "name": _name(plan.new)},
        "files": [
            {"name": edit.name, "domain": edit.domain,
             "before": _digest(edit.before), "after": _digest(edit.after)}
            for edit in plan.files
        ],
        "renames": [rename._asdict() for rename in plan.renames],
        "helpers": [
            {"entry_id": edit.entry_id, "title": edit.title,
             "before": edit.before, "after": edit.after}
            for edit in plan.helpers
        ],
        "stores": [
            {"kind": edit.kind, "key": edit.key, "title": edit.title,
             "before": edit.before, "after": edit.after}
            for edit in plan.stores
        ],
        "entities": {
            registry_id: _sides(entities.async_get(er.async_resolve_entity_id(entities, registry_id)), fields)
            for registry_id, fields in plan.entities.items()
        },
        "devices": {
            device.id: _sides(devices.async_get(device.id), fields)
            for device, fields in ((plan.new, plan.device), (plan.old, plan.old_device)) if fields
        },
        "history": {"states": sorted(plan.history[0]), "statistics": sorted(plan.history[1])},
        "swapped": False,
    }


def _journal_folder(hass: HomeAssistant) -> str:
    return os.path.join(str(hass.config.config_dir), BACKUP_DIR, JOURNAL_DIR)


def _save_journal(folder: str, journal: dict) -> None:
    os.makedirs(folder, exist_ok=True)
    if "id" not in journal:
        stamp, number = datetime.now().strftime("%Y%m%d_%H%M%S"), 1
        journal["id"] = stamp
        while os.path.exists(os.path.join(folder, f"{journal['id']}.json")):
            number += 1
            journal["id"] = f"{stamp}_{number}"
    atomic_write(
        os.path.join(folder, f"{journal['id']}.json"),
        json.dumps(journal, ensure_ascii=False, indent=1),
    )
    names = sorted(name for name in os.listdir(folder) if _JOURNAL_ID.fullmatch(name.removesuffix(".json")))
    for name in names[:-_JOURNALS_KEPT]:
        os.unlink(os.path.join(folder, name))


def _drop_journal(folder: str, journal_id: str) -> None:
    try:
        os.unlink(os.path.join(folder, f"{journal_id}.json"))
    except OSError as err:
        _LOGGER.warning("Could not delete the journal of a replacement: %s", err)


def _load_journal(folder: str, journal_id: str) -> dict | None:
    if not _JOURNAL_ID.fullmatch(journal_id):
        return None
    try:
        with open(os.path.join(folder, f"{journal_id}.json"), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


# ── What the service and the panel call ──────────────────────────────────────

def _name(device: Any) -> str:
    return device.name_by_user or device.name or device.id


async def async_candidates(hass: HomeAssistant, old_device: str, *, index: Any = None) -> dict[str, Any]:
    """The devices that could take the place of one, the likeliest first.

    That is one just added, or that nothing uses yet. A device that already
    works elsewhere can be chosen too: it comes after, and one that answers no
    more comes last.
    """
    try:
        old, wanted, others = _Planner(hass).others(old_device)
    except ReplacementError as err:
        return {"success": False, "error": error_text(hass, err)}

    areas, now = ar.async_get(hass), dt_util.utcnow()

    def _answers(entries: list[Any]) -> bool:
        return not entries or any(
            (state := hass.states.get(entry.entity_id)) and state.state != "unavailable" for entry in entries)

    found: list[tuple[tuple, dict[str, Any]]] = []
    for device, entries in others:
        fits = how_many_fit(wanted, entries)
        if wanted and not fits:
            continue
        # Before Home Assistant kept the date, it is that of 1970.
        added = device.created_at if device.created_at.year > 1970 else None
        area = areas.async_get_area(device.area_id) if device.area_id else None
        used, answers = _is_used(index, device.id), _answers(entries)
        likely = used is False or (added is not None and now - added < _RECENT)
        found.append((
            (not answers, not likely, -fits, -(added.timestamp() if added else 0), _name(device).casefold()),
            {
                "id": device.id, "name": _name(device), "area": area.name if area else None,
                "model": " ".join(filter(None, (
                    getattr(device, "manufacturer", None), getattr(device, "model", None)))),
                "added": added.isoformat() if added else None,
                "used": used, "unavailable": not answers,
            },
        ))
    found.sort(key=lambda one: one[0])
    return {"success": True, "old": {"id": old.id, "name": _name(old)}, "devices": [device for _, device in found]}


def _is_used(index: Any, device_id: str) -> bool | None:
    """Whether something names a device or its entities. None when the last scan
    does not know it. An automation that targets its room does not name it."""
    if index is None or index.get(key := node_id(DEVICE, device_id)) is None:
        return None
    return any(
        use.via is None or index.get(use.via).type not in (AREA, FLOOR, LABEL)
        for use in index.who_uses(key)
    )


async def async_replacements(hass: HomeAssistant) -> list[dict[str, str]]:
    """The replacements that can still be undone, the latest first."""
    folder, devices = _journal_folder(hass), dr.async_get(hass)

    def _read_journals() -> list[dict[str, Any]]:
        try:
            names = sorted(os.listdir(folder), reverse=True)
        except OSError:  # none was ever made
            return []
        return [journal for name in names if (journal := _load_journal(folder, name.removesuffix(".json")))]

    return [
        {
            "id": journal["id"], "old": journal["old"]["name"], "new": journal["new"]["name"],
            "date": datetime.strptime(journal["id"][:15], "%Y%m%d_%H%M%S").astimezone().isoformat(),
        }
        for journal in await hass.async_add_executor_job(_read_journals)
        if devices.async_get(journal["old"]["id"])
    ]


async def async_replace(
    hass: HomeAssistant,
    old_device: str,
    new_device: str,
    *,
    pairs: Mapping[str, str | None] | None = None,
    dry_run: bool = True,
    token: str | None = None,
    index: Any = None,
    context: Any = None,
) -> dict[str, Any]:
    """Preview or apply a replacement. Never raises: ``success`` and ``error`` say.

    ``pairs`` overrides the proposed ones, old entity to new, or to nothing.
    ``token`` is that of the preview the user agreed to: applying refuses if the
    configuration would now give another plan. ``index`` names what uses the
    entities that have no match.
    """
    async with hass.data.setdefault(_LOCK, asyncio.Lock()):
        try:
            plan = await _Planner(hass).plan(old_device, new_device, pairs or {})
            result = await _async_describe(hass, plan, index)
            if dry_run:
                return {"success": True, "dry_run": True, **result}
            if token and token != result["token"]:
                raise _error("replace_plan_changed", "the plan changed since the preview")
            if plan.refused:
                raise _error(
                    "replace_refused", "Home Assistant refuses a change",
                    names=", ".join(item["where"] for item in plan.refused),
                    error=plan.refused[0]["error"],
                )
            if plan.empty:
                raise _error("nothing_to_change", "nothing to replace")
            journal_id = await _async_apply(hass, plan, context)
        except ReplacementError as err:
            _LOGGER.info("Device not replaced: %s", err)
            return {"success": False, "error": error_text(hass, err)}
        except Exception as err:  # noqa: BLE001 — the caller shows the reason
            _LOGGER.error("Device not replaced: %s", err, exc_info=True)
            return {"success": False, "error": error_text(hass, err)}
    return {
        "success": True, "dry_run": False, "replacement_id": journal_id,
        "message": notification_ts(hass, "fixes", "replace_done", old=_name(plan.old), new=_name(plan.new)),
        **result,
    }


async def _async_apply(hass: HomeAssistant, plan: Plan, context: Any) -> str:
    folder = _journal_folder(hass)
    journal = _journal_of(hass, plan)
    runner = _Runner(hass, journal, context)

    def _prepare() -> None:
        for edit, record in zip(plan.files, journal["files"], strict=True):
            record["backup"] = create_backup(str(hass.config.config_dir), edit.path)
        _save_journal(folder, journal)

    # On disk before the first change: a power cut in the middle can be undone.
    await hass.async_add_executor_job(_prepare)
    try:
        await runner.apply(plan.files)
        await hass.async_add_executor_job(_save_journal, folder, journal)
    except (Exception, asyncio.CancelledError) as err:  # cancelled: the script that asked was stopped
        problems = await runner.undo()
        if problems:
            # Kept, so that the undo can be tried again.
            await hass.async_add_executor_job(_save_journal, folder, journal)
            raise with_text(RuntimeError(f"{err}; not put back: {problems}"), "replace_failed_left",
                            error=err, what=", ".join(problems)) from err
        await hass.async_add_executor_job(_drop_journal, folder, journal["id"])
        if isinstance(err, asyncio.CancelledError):
            raise
        raise with_text(RuntimeError(str(err)), "replace_failed", error=err) from err
    return journal["id"]


async def async_undo(hass: HomeAssistant, replacement_id: str, *, context: Any = None) -> dict[str, Any]:
    """Put everything back as it was before a replacement.

    Refused as a whole when a file or a dashboard it wrote was edited since:
    putting the former one back would lose that edit. Refused too once the old
    device is deleted: everything would name what is gone.
    """
    folder = _journal_folder(hass)
    async with hass.data.setdefault(_LOCK, asyncio.Lock()):
        journal = await hass.async_add_executor_job(_load_journal, folder, replacement_id)
        if journal is None:
            return {"success": False, "error": notification_ts(hass, "fixes", "replace_unknown")}
        if dr.async_get(hass).async_get(journal["old"]["id"]) is None:
            return {"success": False, "error": notification_ts(hass, "fixes", "device_not_found")}
        if not await hass.async_add_executor_job(_backups_there, journal):
            return {"success": False, "error": notification_ts(hass, "fixes", "backup_missing")}
        if changed := await _async_changed_since(hass, journal):
            return {"success": False, "error": notification_ts(
                hass, "fixes", "replace_changed", where=", ".join(changed))}
        runner = _Runner(hass, journal, context)
        # With the automations it turns off, for a power cut here too.
        await hass.async_add_executor_job(_save_journal, folder, journal)
        if problems := await runner.undo():
            await hass.async_add_executor_job(_save_journal, folder, journal)
            return {"success": False, "error": notification_ts(
                hass, "fixes", "replace_failed_left", what=", ".join(problems), error=runner.last_error)}
        await hass.async_add_executor_job(_drop_journal, folder, journal["id"])
    return {"success": True, "message": notification_ts(
        hass, "fixes", "replace_undone", old=journal["old"]["name"])}


def _backups_there(journal: dict) -> bool:
    return all(os.path.isfile(record["backup"]) for record in journal["files"])


async def _async_changed_since(hass: HomeAssistant, journal: dict) -> list[str]:
    """The files and dashboards of a replacement that are not as it left them."""
    config_dir = str(hass.config.config_dir)

    def _files() -> list[str]:
        return [
            record["name"] for record in journal["files"]
            if _digest(_read(os.path.join(config_dir, *record["name"].split("/"))))
            not in (record["before"], record["after"])
        ]

    changed = await hass.async_add_executor_job(_files)
    for store in journal["stores"]:
        now = await _async_load_store(hass, store["kind"], store["key"])
        if not (_same(now, store["before"]) or _same(now, store["after"])):
            changed.append(store["title"])
    return list(dict.fromkeys(changed))


# ── What the preview shows ───────────────────────────────────────────────────

async def _async_describe(hass: HomeAssistant, plan: Plan, index: Any) -> dict[str, Any]:
    entities = er.async_get(hass)

    def _entity(entity_id: str) -> dict[str, str]:
        state, entry = hass.states.get(entity_id), entities.async_get(entity_id)
        name = state.name if state else entry and (entry.name or entry.original_name)
        return {"entity_id": entity_id, "name": name or entity_id}

    def _users(entity_id: str) -> list[dict[str, str]]:
        if index is None or index.get(entity_id) is None:
            return []
        nodes = (index.get(use.node_id) for use in index.who_uses(entity_id))
        return [{"id": node.id, "type": node.type, "name": node.name} for node in nodes if node]

    def _diffs() -> tuple[list[str], list[str], str]:
        return (
            [_diff(edit.before, edit.after, edit.name) for edit in plan.files],
            [_diff(_as_yaml(edit.before), _as_yaml(edit.after), edit.title) for edit in plan.stores],
            plan.token(),
        )

    files, stores, token = await hass.async_add_executor_job(_diffs)
    kept = {rename.old: rename.kept for rename in plan.renames}
    paused, _ = _listening(
        hass, [rename._asdict() for rename in plan.renames],
        _config_entries(plan.old) | _config_entries(plan.new))
    free = {entry.entity_id for entry in plan.unpaired_new}
    return {
        "token": token,
        "can_apply": not plan.refused and not plan.empty,
        "old": {"id": plan.old.id, "name": _name(plan.old), "area_id": plan.old.area_id},
        "new": {"id": plan.new.id, "name": _name(plan.new), "area_id": plan.new.area_id},
        "pairs": [
            {"old": _entity(pair.old), "new": _entity(pair.new), "confidence": pair.confidence,
             "old_becomes": kept[pair.old], "candidates": plan.candidates.get(pair.old, [])}
            for pair in plan.pairs
        ],
        "unpaired_old": [
            {**_entity(entry.entity_id), "used_by": _users(entry.entity_id),
             "candidates": [c for c in plan.candidates.get(entry.entity_id, []) if c in free]}
            for entry in plan.unpaired_old
        ],
        "unpaired_new": [_entity(entry.entity_id) for entry in plan.unpaired_new],
        "files": [
            {"path": edit.name, "domain": edit.domain, "entries": edit.entries, "diff": diff}
            for edit, diff in zip(plan.files, files, strict=True)
        ],
        "stores": [
            {"kind": edit.kind, "key": edit.key, "title": edit.title, "diff": diff}
            for edit, diff in zip(plan.stores, stores, strict=True)
        ],
        "helpers": [
            {"entry_id": edit.entry_id, "title": edit.title, "domain": edit.domain}
            for edit in plan.helpers if edit.helper or edit.before != edit.after
        ],
        "device": {key: _to_json(key, value) for key, value in plan.device.items()},
        "history": sorted(plan.history[0] | plan.history[1]),
        "paused": [_entity(automation) for automation in paused],
        "left": plan.left,
        "refused": plan.refused,
    }


def _as_yaml(config: dict) -> str:
    from homeassistant.util.yaml.dumper import dump

    return dump(config)


def _diff(before: str, after: str, name: str) -> str:
    return "\n".join(difflib.unified_diff(
        before.splitlines(), after.splitlines(), name, name, n=2, lineterm=""))
