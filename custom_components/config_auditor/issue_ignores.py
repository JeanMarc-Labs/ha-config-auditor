"""Ignoring one precise issue, with an optional reason and end date (#75).

HACA can already be told to leave something alone in two ways, both coarser:
the ``haca_ignore*`` labels (an entity out of every check, or out of one) and
the issue types switched off in the Configuration tab. This module covers the
third case: *this* finding, on *this* object, and nothing else.

An ignored issue is still computed by every scan. ``set_aside`` then moves it
from its list to ``data["ignored_issues"]``, before the counts and the score,
so the sensors, Repairs, the notifications, the reports and the MCP tools,
which all read the lists, no longer see it. ``issue_lists.finish_lists`` calls
it for the full scan, the partial scans and the panel's own commands alike.

What is ignored is kept in ``.storage/config_auditor.ignores``, one record per
issue, under a key built to outlive the object's name (see ``_key_of``).
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
from collections.abc import Iterable
from datetime import datetime, timedelta
from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import STORAGE_KEY_IGNORES, STORAGE_VERSION
from .issue_lists import ISSUE_LISTS, finish_lists, install_size

_LOGGER = logging.getLogger(__name__)

# What tells apart two issues of one type at one place of one object: two
# unknown areas in the same target, two dead devices in the same automation,
# the same missing entity on two dashboards. They share a `haca_id`.
_TARGET_FIELDS = ("service", "area_id", "floor_id", "label_id", "device_id", "dashboard_url")

# One issue per dashboard, however many cards name the entity: its `location`
# is the first of them, and moving a card must not bring the issue back.
_LOCATION_IS_AN_EXAMPLE = frozenset({"dashboard_missing_entity"})

# What `set_aside` adds to an issue, and takes off when it goes back.
_IGNORE_FIELDS = ("issue_list", "ignore_reason", "ignore_until", "ignored_at")


def parse_until(value: str | None) -> datetime | None:
    """The instant an ignore ends, in UTC; None when it has no end.

    A date alone includes that day: "until 2027-01-15" ends at midnight, local
    time, between the 15th and the 16th. Raises ``ValueError`` on anything that
    is neither a date nor a date and time.
    """
    if not value:
        return None
    if (day := dt_util.parse_date(value)) is not None:
        return dt_util.as_utc(dt_util.start_of_local_day(day + timedelta(days=1)))
    if (moment := dt_util.parse_datetime(value)) is None:
        raise ValueError(f"not a date: {value!r}")
    return dt_util.as_utc(moment)


def find_issue(data: dict[str, Any], key: str) -> tuple[str, dict[str, Any]] | None:
    """The issue ``key`` names and the list it belongs to, ignored or not."""
    for list_key, _count_key, _code in ISSUE_LISTS:
        for issue in data.get(list_key) or ():
            if issue.get("ignore_key") == key:
                return list_key, issue
    for issue in data.get("ignored_issues") or ():
        if issue.get("ignore_key") == key:
            return issue["issue_list"], issue
    return None


class IssueIgnores:
    """The issues the user chose to ignore, one record per issue."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._hass = hass
        self._store: Store = Store(hass, STORAGE_VERSION, STORAGE_KEY_IGNORES)
        self._records: dict[str, dict[str, Any]] = {}
        self._loaded = False
        self._load_lock = asyncio.Lock()
        # Moves at each change made by hand. A scan reads it when it sorts its
        # lists and again when it hands them over: a click in between would
        # otherwise be undone by the scan that was already running.
        self.revision = 0

    # ── Storage ───────────────────────────────────────────────────────────

    async def _async_ensure_loaded(self) -> None:
        async with self._load_lock:
            if self._loaded:
                return
            stored = await self._store.async_load()
            records = stored.get("ignores") if isinstance(stored, dict) else None
            self._records = {
                key: record
                for key, record in (records.items() if isinstance(records, dict) else ())
                if isinstance(record, dict)
            }
            self._loaded = True

    async def _async_save(self) -> None:
        await self._store.async_save({"ignores": self._records})

    # ── Scans ─────────────────────────────────────────────────────────────

    async def async_prepare_scan(self) -> None:
        """Load the records if needed, and drop those whose end date is past.

        Expiry is checked here and nowhere else, so an issue comes back with a
        scan's results, never halfway between two. A storage that cannot be
        read is logged and ignores nothing: it must not stop the scan.
        """
        try:
            await self._async_ensure_loaded()
            now = dt_util.utcnow()
            expired = [key for key, record in self._records.items() if _is_past(record, now)]
            if expired:
                for key in expired:
                    del self._records[key]
                _LOGGER.info("[HACA] %d ignored issue(s) reached their end date", len(expired))
                await self._async_save()
        except Exception as exc:  # noqa: BLE001 — see the docstring
            _LOGGER.error("[HACA] Could not read the ignored issues, none is applied: %s", exc)

    @callback
    def set_aside(self, data: dict[str, Any], rebuilt: Iterable[str] | None = None) -> None:
        """Move the ignored issues of ``data`` to ``data["ignored_issues"]``.

        ``rebuilt`` names the lists this scan has just built, all of them by
        default. The issues set aside earlier from the *other* lists go back
        first, so whatever is no longer ignored returns to its place, and
        running this twice changes nothing.
        """
        fresh = {key for key, _count, _code in ISSUE_LISTS} if rebuilt is None else set(rebuilt)
        lists = {key: list(data.get(key) or ()) for key, _count, _code in ISSUE_LISTS}
        for issue in data.get("ignored_issues") or ():
            if issue["issue_list"] not in fresh:
                lists[issue["issue_list"]].append(
                    {k: v for k, v in issue.items() if k not in _IGNORE_FIELDS}
                )

        registry = self._entity_registry()
        ignored: list[dict[str, Any]] = []
        for list_key, issues in lists.items():
            kept = []
            for issue in issues:
                # Never recomputed: an issue kept from an earlier scan names its
                # object as it was then, and the registry may have moved on.
                key = issue.get("ignore_key")
                if key is None:
                    key = issue["ignore_key"] = _key_of(issue, registry)
                if (record := self._records.get(key)) is None:
                    kept.append(issue)
                    continue
                ignored.append({
                    **issue,
                    "issue_list": list_key,
                    "ignore_reason": record.get("reason"),
                    "ignore_until": record.get("until"),
                    "ignored_at": record.get("ignored_at"),
                })
            lists[list_key] = kept

        # A partial scan's data holds the lists it does not have as absent.
        data.update({key: issues for key, issues in lists.items() if issues or key in data})
        data["ignored_issues"] = ignored

    def _entity_registry(self):
        from homeassistant.helpers import entity_registry as er

        try:
            return er.async_get(self._hass)
        except Exception as exc:  # noqa: BLE001 — keys then use the entity_id
            _LOGGER.warning("[HACA] Entity registry unavailable for the ignored issues: %s", exc)
            return None

    # ── The user's choices ────────────────────────────────────────────────

    async def async_ignore(
        self,
        list_key: str,
        issue: dict[str, Any],
        *,
        reason: str | None = None,
        until: datetime | None = None,
    ) -> dict[str, Any]:
        """Ignore one issue; again on the same one, change its reason and date."""
        await self._async_ensure_loaded()
        key = issue["ignore_key"]
        record = {
            "type": issue.get("type"),
            "entity_id": issue.get("entity_id"),
            "alias": issue.get("alias"),
            "location": issue.get("location"),
            "severity": issue.get("severity"),
            "issue_list": list_key,
            "reason": (reason or "").strip() or None,
            "until": until.isoformat() if until else None,
            "ignored_at": (self._records.get(key) or {}).get("ignored_at")
            or dt_util.utcnow().isoformat(),
        }
        self._records[key] = record
        self.revision += 1
        await self._async_save()
        return {"ignore_key": key, **record}

    async def async_unignore(self, key: str) -> bool:
        """Stop ignoring an issue. False when it was not ignored."""
        await self._async_ensure_loaded()
        if self._records.pop(key, None) is None:
            return False
        self.revision += 1
        await self._async_save()
        return True

    async def async_list(self, data: dict[str, Any]) -> list[dict[str, Any]]:
        """Every record, latest first, with the issue as the last scan saw it.

        ``reported`` is False for an issue no longer found: solved, or out of
        the scan for another reason. Its record stays, so it is still ignored
        if it comes back. Its name is then the one it had when it was ignored.
        """
        await self._async_ensure_loaded()
        current = {issue["ignore_key"]: issue for issue in data.get("ignored_issues") or ()}
        listed = []
        for key, record in self._records.items():
            issue = current.get(key)
            seen = {
                field: issue[field]
                for field in (
                    "entity_id", "alias", "location", "severity", "haca_id",
                    # A compliance issue's text is translated by the panel.
                    "message", "message_key", "message_params",
                )
                if issue and issue.get(field) is not None
            }
            listed.append({"ignore_key": key, **record, **seen, "reported": issue is not None})
        return sorted(listed, key=lambda item: item.get("ignored_at") or "", reverse=True)


def _is_past(record: dict[str, Any], now: datetime) -> bool:
    """True when the record's end date is behind us; an unreadable one is not."""
    until = dt_util.parse_datetime(str(record.get("until") or ""))
    return until is not None and dt_util.as_utc(until) <= now


def _key_of(issue: dict[str, Any], registry) -> str:
    """What identifies an issue from one scan to the next.

    Its type, its object, its place in that object and what it points at. The
    object is named by its unique ID in the entity registry — an automation's
    is the ``id:`` of its configuration — so the ignore survives a rename. An
    object without one (an automation with no ``id:``, a missing entity, an
    area) is named by the ``entity_id`` the issue carries.
    """
    issue_type = issue.get("type") or "unknown"
    entity_id = issue.get("entity_id") or issue.get("alias") or "unknown"
    target = issue.get("object_id")
    if not target:
        entry = registry.async_get(entity_id) if registry is not None else None
        unique_id = getattr(entry, "unique_id", None)
        target = (
            f"{entity_id.split('.')[0]}/{entry.platform}/{unique_id}" if unique_id else entity_id
        )
    location = "" if issue_type in _LOCATION_IS_AN_EXAMPLE else issue.get("location") or ""
    parts = [issue_type, target, location, *(issue.get(field) or "" for field in _TARGET_FIELDS)]
    signature = "\x1f".join(str(part) for part in parts)
    return hashlib.sha256(signature.encode("utf-8", "replace")).hexdigest()[:16]


@callback
def async_apply_now(hass: HomeAssistant, entry_data: dict[str, Any], key: str) -> None:
    """Show a choice just made in the results already on screen, without a scan.

    The data is changed in place, not replaced through
    ``async_set_updated_data``: that would postpone the next scheduled scan,
    and count as one for the notifications and Repairs, which wait for the
    second scan after a start before they speak.
    """
    coordinator = entry_data["coordinator"]
    if not coordinator.data or find_issue(coordinator.data, key) is None:
        return
    finish_lists(
        coordinator.data,
        ignores=entry_data["issue_ignores"],
        rebuilt=(),
        **install_size(hass, entry_data["automation_analyzer"]),
    )
    coordinator.async_update_listeners()
