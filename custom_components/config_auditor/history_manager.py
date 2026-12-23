"""H.A.C.A — Audit History Manager.

Stocke chaque résultat de scan dans `.storage/config_auditor.history` via le
helper `Store` de Home Assistant (une écriture atomique coalescée au lieu d'un
fichier JSON par scan dans /config).
Fournit :
  • save_scan()       — persiste un snapshot après chaque audit
  • get_history()     — retourne les N derniers snapshots
  • check_regression()— détecte une baisse > THRESHOLD pts sur WINDOW jours
                        et déclenche une notification HA + persistent_notification

Migration : au premier chargement, l'ancien dossier `.haca_history/` (< 1.7.6)
est importé puis supprimé.
"""
from __future__ import annotations

import asyncio
import json
import logging
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import LEGACY_HISTORY_DIR, STORAGE_KEY_HISTORY, STORAGE_VERSION
from .health_score import SCORE_MODEL
from .translation_utils import TranslationHelper

_LOGGER = logging.getLogger(__name__)

# Regression alert config
REGRESSION_THRESHOLD = 10      # points
REGRESSION_WINDOW_DAYS = 7     # jours
DEFAULT_RETENTION_DAYS = 365   # default; overridden by entry options
# Hard ceiling on the number of stored snapshots, whatever the retention window
# says. `.storage` is read and rewritten whole, so an install that scans every
# five minutes must not be allowed to grow it without bound.
MAX_HISTORY_SNAPSHOTS = 5000
SAVE_DELAY = 10                # secondes — Store flush aussi à l'arrêt de HA
# Issues named on each side of a snapshot's difference with the previous scan.
# The full lists would be tens of megabytes over MAX_HISTORY_SNAPSHOTS.
MAX_DIFF_ISSUES = 50


def _issues_by_key(issues: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """What the history keeps of each issue, under a key that outlives a rename.

    The ``haca_id`` alone would not do: it is built on the entity_id, so a
    renamed automation would show all its issues as solved, and as many new.
    """
    return {
        issue.get("ignore_key") or issue.get("haca_id") or "": {
            "haca_id": issue.get("haca_id"),
            "type": issue.get("type"),
            "entity_id": issue.get("entity_id") or issue.get("alias"),
            # What it costs, so what it explains of the score's move.
            "score_gain": issue.get("score_gain"),
        }
        for issue in issues
    }


def _snapshot_time(entry: dict[str, Any]) -> datetime | None:
    """The instant a snapshot was taken, or None when it cannot be read."""
    raw = entry.get("ts")
    if not isinstance(raw, str):
        return None
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def prune_snapshots(
    entries: list[dict[str, Any]], retention_days: int
) -> list[dict[str, Any]]:
    """Keep the snapshots inside the retention window, oldest first.

    The option is a number of *days*, and used to be compared against
    ``len(self._history)``, a number of *scans*: with the default 60-minute
    interval, "365 days of history" really kept about 15 days. Snapshots are
    now dropped on their own timestamp, with a hard cap on the count as a
    second line of defence. A snapshot whose ``ts`` cannot be parsed is kept —
    it is not evidence of age — and the cap alone bounds it.
    """
    cutoff = datetime.now(timezone.utc) - timedelta(days=retention_days)
    kept = [
        entry for entry in entries
        if (taken := _snapshot_time(entry)) is None or taken >= cutoff
    ]
    return kept[-MAX_HISTORY_SNAPSHOTS:]


class HistoryManager:
    """Gère l'historique des audits HACA."""

    def __init__(self, hass: HomeAssistant, retention_days: int = DEFAULT_RETENTION_DAYS) -> None:
        self.hass = hass
        self._store: Store = Store(hass, STORAGE_VERSION, STORAGE_KEY_HISTORY)
        self._history: list[dict[str, Any]] = []
        # The issues of the latest scan, to tell the next one what changed.
        # None until a scan has recorded them: unknown, not "no issue".
        self._last_issues: dict[str, dict[str, Any]] | None = None
        self._loaded = False
        self._load_lock = asyncio.Lock()
        # Guard against a bogus option value (the panel enforces 30..730, the
        # websocket handler does not) — 0 would otherwise wipe the history.
        self._retention_days = max(1, int(retention_days or DEFAULT_RETENTION_DAYS))
        self._translator = TranslationHelper(hass)

    # ── Public API ────────────────────────────────────────────────────────

    async def async_save_scan(self, scan_data: dict[str, Any]) -> None:
        """Persiste le snapshot du scan courant et vérifie les régressions."""
        await self._async_ensure_loaded()

        snapshot = self._build_snapshot(scan_data)
        self._history.append(snapshot)
        self._history = prune_snapshots(self._history, self._retention_days)
        self._store.async_delay_save(self._data_to_save, SAVE_DELAY)

        # Check for regression after update
        # Load translations so regression notifications use the HA system language
        language = self.hass.config.language or "en"
        await self._translator.async_load_language(language)
        await self._check_regression(snapshot)

    async def async_get_history(self, limit: int = 90) -> list[dict[str, Any]]:
        """Retourne les `limit` derniers snapshots (du plus ancien au plus récent)."""
        await self._async_ensure_loaded()
        return self._history[-limit:]

    async def async_delete_entries(self, timestamps: list[str]) -> int:
        """Supprime les entrées d'historique correspondant aux timestamps fournis.

        Args:
            timestamps: liste de valeurs `ts` (ISO 8601) des entrées à supprimer.

        Returns:
            Nombre d'entrées effectivement supprimées.
        """
        if not timestamps:
            return 0
        await self._async_ensure_loaded()

        ts_set = set(timestamps)
        before = len(self._history)
        self._history = [e for e in self._history if e.get("ts") not in ts_set]
        count = before - len(self._history)

        if count:
            await self._store.async_save(self._data_to_save())
        _LOGGER.info("HACA History: %d entrée(s) supprimée(s)", count)
        return count

    async def async_flush(self) -> None:
        """Écrit immédiatement une sauvegarde différée en attente (unload/reload)."""
        if self._loaded:
            await self._store.async_save(self._data_to_save())

    # ── Storage (.storage via Store helper) ───────────────────────────────

    def _data_to_save(self) -> dict[str, Any]:
        """Payload écrit dans .storage (appelé par Store, y compris en différé)."""
        return {"snapshots": self._history, "last_issues": self._last_issues}

    async def _async_ensure_loaded(self) -> None:
        """Charge l'historique depuis .storage (migre l'ancien dossier si besoin)."""
        if self._loaded:
            return
        async with self._load_lock:
            if self._loaded:
                return
            try:
                data = await self._store.async_load()
            except Exception as exc:      # store illisible → on repart à vide
                _LOGGER.warning("HACA History: could not read store: %s", exc)
                data = None

            if data is None:
                self._history = await self._async_migrate_legacy()
            else:
                # Prune on load too, so shortening the retention window takes
                # effect at the next restart instead of at the next scan.
                self._history = prune_snapshots(
                    list(data.get("snapshots") or []), self._retention_days
                )
                last_issues = data.get("last_issues")
                self._last_issues = last_issues if isinstance(last_issues, dict) else None
            self._loaded = True

    async def _async_migrate_legacy(self) -> list[dict[str, Any]]:
        """Import one-shot de `<config>/.haca_history/` (< 1.7.6), puis suppression."""
        legacy_dir = Path(self.hass.config.config_dir) / LEGACY_HISTORY_DIR
        entries = await self.hass.async_add_executor_job(_read_legacy_snapshots, legacy_dir)
        if entries is None:
            return []       # pas d'ancien dossier — rien à migrer

        entries = prune_snapshots(entries, self._retention_days)
        try:
            await self._store.async_save({"snapshots": entries})
        except Exception as exc:
            # L'ancien dossier reste en place : on retentera au prochain démarrage
            _LOGGER.error("HACA History: migration to .storage failed: %s", exc)
            return entries

        await self.hass.async_add_executor_job(_remove_legacy_dir, legacy_dir)
        _LOGGER.info(
            "HACA History: %d snapshot(s) migrated from %s to .storage/%s",
            len(entries), LEGACY_HISTORY_DIR, STORAGE_KEY_HISTORY,
        )
        return entries

    # ── Snapshot build ────────────────────────────────────────────────────

    def _build_snapshot(self, data: dict[str, Any]) -> dict[str, Any]:
        now = datetime.now(timezone.utc)
        score = int(data.get("health_score", 0))
        total = int(data.get("total_issues", 0))

        # Delta vs previous snapshot. None between two score models: the
        # difference would be the formula's, not the configuration's.
        delta_score: int | None = 0
        delta_issues = 0
        if self._history:
            prev = self._history[-1]
            delta_score = (
                score - prev.get("score", score)
                if prev.get("score_model") == SCORE_MODEL else None
            )
            delta_issues = total - prev.get("total", total)

        return {
            "ts":          now.isoformat(),
            "date":        now.strftime("%Y-%m-%d"),
            "time":        now.strftime("%H:%M"),
            "score":       score,
            "total":       total,
            "automation":  int(data.get("automation_issues", 0)),
            "script":      int(data.get("script_issues", 0)),
            "scene":       int(data.get("scene_issues", 0)),
            "entity":      int(data.get("entity_issues", 0)),
            "helper":      int(data.get("helper_issues", 0)),
            "performance": int(data.get("performance_issues", 0)),
            "security":    int(data.get("security_issues", 0)),
            "blueprint":   int(data.get("blueprint_issues", 0)),
            "dashboard":   int(data.get("dashboard_issues", 0)),
            "score_model":  SCORE_MODEL,
            "delta_score":  delta_score,
            "delta_issues": delta_issues,
            **self._diff_with_last_scan(data),
        }

    def _diff_with_last_scan(self, data: dict[str, Any]) -> dict[str, Any]:
        """The issues that appeared and went since the previous scan.

        Empty when there is nothing to compare with, which is not the same as
        two empty lists. An issue the user has just ignored has gone from the
        lists without being solved, and says so. The costliest come first, and
        are the ones kept when there are too many.
        """
        if (issues := data.get("issues")) is None:
            return {}
        current, last = _issues_by_key(issues), self._last_issues
        self._last_issues = current
        if last is None:
            return {}

        ignored = _issues_by_key(data.get("ignored_issues") or [])
        added = [issue for key, issue in current.items() if key not in last]
        removed = [
            {**issue, "ignored": True} if key in ignored else issue
            for key, issue in last.items() if key not in current
        ]
        for issues_moved in (added, removed):
            issues_moved.sort(key=lambda issue: issue.get("score_gain") or 0, reverse=True)
        return {
            "added": added[:MAX_DIFF_ISSUES],
            "removed": removed[:MAX_DIFF_ISSUES],
            "added_count": len(added),
            "removed_count": len(removed),
            "ignored_count": sum(1 for issue in removed if issue.get("ignored")),
        }

    # ── Regression detection ──────────────────────────────────────────────

    async def _check_regression(self, latest: dict[str, Any]) -> None:
        """Fire a persistent HA notification if score dropped > threshold in window."""
        history = self._history
        if len(history) < 2:
            return

        current_score = latest["score"]

        # Find the oldest snapshot within the regression window
        cutoff = datetime.now(timezone.utc) - timedelta(days=REGRESSION_WINDOW_DAYS)
        window_entries = [
            e for e in history[:-1]   # exclude latest itself
            if datetime.fromisoformat(e["ts"]) >= cutoff
            # A score of another model would make the update look like a fall.
            and e.get("score_model") == latest["score_model"]
        ]
        if not window_entries:
            return

        oldest_in_window = window_entries[0]
        reference_score = oldest_in_window["score"]
        drop = reference_score - current_score

        if drop >= REGRESSION_THRESHOLD:
            _LOGGER.info(
                "HACA Regression: health score dropped %d pts in %d days (%d → %d)",
                drop, REGRESSION_WINDOW_DAYS, reference_score, current_score,
            )
            await self._notify_regression(drop, reference_score, current_score, oldest_in_window)

    async def _notify_regression(
        self,
        drop: int,
        ref_score: int,
        cur_score: int,
        ref_entry: dict[str, Any],
    ) -> None:
        """Send a persistent HA notification for score regression."""
        try:
            title   = self._translator.t("regression_title", drop=drop)
            message = self._translator.t(
                "regression_message",
                drop=drop,
                window_days=REGRESSION_WINDOW_DAYS,
                ref_date=ref_entry["date"],
                ref_score=ref_score,
                cur_score=cur_score,
            )
            await self.hass.services.async_call(
                "persistent_notification",
                "create",
                {
                    "title":           title,
                    "message":         message,
                    "notification_id": "haca_regression_alert",
                },
                blocking=False,
            )
        except Exception as exc:
            _LOGGER.debug("HACA History: regression notification failed: %s", exc)


# ── Legacy directory I/O (executor thread) ────────────────────────────────────

def _read_legacy_snapshots(legacy_dir: Path) -> list[dict[str, Any]] | None:
    """Lit tous les snapshots du dossier < 1.7.6. None si le dossier n'existe pas."""
    if not legacy_dir.is_dir():
        return None
    entries: list[dict[str, Any]] = []
    for path in sorted(legacy_dir.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("ts"):
                entries.append(data)
        except Exception as exc:
            _LOGGER.debug("HACA History: skip %s during migration — %s", path.name, exc)
    entries.sort(key=lambda e: e["ts"])
    return entries


def _remove_legacy_dir(legacy_dir: Path) -> None:
    """Supprime le dossier migré (best effort)."""
    try:
        shutil.rmtree(legacy_dir)
    except OSError as exc:
        _LOGGER.warning("HACA History: could not remove %s: %s", legacy_dir, exc)
