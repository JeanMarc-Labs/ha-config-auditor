"""Translation utilities for H.A.C.A analyzers."""
from __future__ import annotations

import fnmatch
import json
import logging
import re
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

_LOGGER = logging.getLogger(__name__)


async def async_detect_frontend_user_language(hass) -> str | None:
    """Best-effort: read the owner user's profile language from HA storage.

    The HA frontend persists each user's locale under
    ``.storage/frontend.user_data_<user_id>`` (key ``language.language``).
    This helper opens that store via ``homeassistant.helpers.storage.Store``
    so the path stays in sync with however HA layers wrap it.

    Returns the language string (``"fr"``, ``"da"`` …) or ``None`` if no
    owner exists, no language is recorded, or any I/O error occurs. The
    function is async because the storage helper performs disk I/O.
    """
    try:
        users = await hass.auth.async_get_users()
    except Exception:
        return None
    owner = next((u for u in users if getattr(u, "is_owner", False)), None)
    # Some installs have no explicit owner; pick the first admin user instead.
    if owner is None:
        owner = next(
            (u for u in users
             if getattr(u, "is_active", True)
             and not getattr(u, "system_generated", False)),
            None,
        )
    if owner is None:
        return None
    try:
        from homeassistant.helpers.storage import Store
        store = Store(hass, 1, f"frontend.user_data_{owner.id}")
        data = await store.async_load()
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    # Across HA versions the language is stored as either
    # ``{"language": "fr"}`` (string) or ``{"language": {"language": "fr"}}``
    # (nested object alongside other locale prefs).  Cover both shapes.
    raw = data.get("language")
    if isinstance(raw, str) and raw:
        return raw
    if isinstance(raw, dict):
        nested = raw.get("language") or raw.get("value")
        if isinstance(nested, str) and nested:
            return nested
    return None


def resolve_notification_language(hass) -> str:
    """Resolve the language for server-emitted text.

    Server-emitted = persistent notifications, HA Repairs descriptions,
    background scans (battery alerts, weekly reports, regression warnings,
    issue messages stored in coordinator.data).

    Resolution order:
        1. Per-entry option ``notification_language`` (explicit override
           saved by the user from the Configuration tab).
        2. Per-entry option ``notification_language_auto`` (last panel
           profile language seen by ``handle_get_translations``).
        3. Home Assistant system language (``hass.config.language``).
        4. ``"en"`` fallback.

    The volatile ``hass.data[DOMAIN]["user_language"]`` slot is *intentionally*
    ignored here — it is set by the last user who opened the HACA panel and
    must only influence WebSocket responses targeted at that user. Using it
    for server-emitted text causes notifications to flip language whenever
    a different user opens the panel.

    The auto-tracked value persists across HA restarts, so a user who switches
    their profile language only needs to open the panel once for subsequent
    server-side notifications to follow the new language.
    """
    # Local import to avoid a hard dependency cycle (const → translation_utils
    # is fine, but we keep this lazy in case const is restructured).
    try:
        from .const import DOMAIN
        for entry in hass.config_entries.async_entries(DOMAIN):
            opts = entry.options or {}
            explicit = opts.get("notification_language")
            if explicit:
                return explicit
            auto = opts.get("notification_language_auto")
            if auto:
                return auto
    except Exception:
        pass
    return hass.config.language or "en"


def notification_ts(hass, section: str, key: str, **kwargs) -> str:
    """Get one server-side string from the in-memory translation cache.

    Same contract as the ``_ts`` helpers in ``services.py`` and
    ``websocket.py``: the language is the notification language, the lookup
    never touches the filesystem, and a missing key returns the key itself
    rather than raising. ``kwargs`` are applied with ``str.format``.
    """
    lang = resolve_notification_language(hass)
    try:
        from . import _TS_CACHE  # noqa: PLC0415
        data = _TS_CACHE.get(lang) or _TS_CACHE.get("en") or {}
    except Exception:
        data = {}
    val = data.get(section, {}).get(key, key)
    try:
        return val.format(**kwargs) if kwargs else val
    except Exception:
        return val


class TranslationHelper:
    """Translation helper for HACA analyzers.

    Reads translations from ``custom_components.config_auditor._TS_CACHE``
    (pre-loaded once at integration setup by ``_async_preload_ts_cache``).
    Disk I/O is used only as a fallback when the cache is empty — typically
    during unit tests or before integration setup completes.

    The cache stores each language as a flat dict where every root-level
    section of the JSON file (``analyzer``, ``ai_prompts``, ``llm_prompt``,
    ``proactive_agent``, ``notifications``, …) is preserved, and ``panel.*``
    sub-sections are overlaid on top. So ``cache[lang][section]`` returns
    the same content as ``raw_json[section]`` would.
    """

    def __init__(self, hass) -> None:
        """Initialize translation helper."""
        self.hass = hass
        self._language = "en"
        self._translations: dict[str, str] = {}

    # ── Cache-first loaders (no I/O) ──────────────────────────────────────

    def _try_load_from_cache(self, language: str, section: str) -> bool:
        """Populate ``self._translations`` from ``_TS_CACHE`` if possible.

        Returns True on a successful cache hit. Falls back to English when
        the requested language is missing but ``en`` is cached. Returns
        False only when the cache is empty for every language (cold path
        before integration setup or under unit-test isolation).
        """
        try:
            from . import _TS_CACHE  # noqa: PLC0415  (local import: avoid cycle on module load)
        except Exception:
            return False
        cache = _TS_CACHE.get(language) or _TS_CACHE.get("en")
        if not cache:
            return False
        self._language = language
        self._translations = cache.get(section, {})
        return True

    # ── Public API (unchanged signatures) ─────────────────────────────────

    async def async_load_language(self, language: str) -> None:
        """Load the analyzer section for *language* into the helper."""
        if self._try_load_from_cache(language, "analyzer"):
            return
        # Cold path: read from disk in the executor so we never block the loop.
        await self.hass.async_add_executor_job(self.load_language, language)

    async def async_load_language_section(self, language: str, section: str) -> None:
        """Load any top-level JSON section (``ai_prompts``, ``llm_prompt``…)."""
        if self._try_load_from_cache(language, section):
            return
        await self.hass.async_add_executor_job(self._load_section, language, section)

    def _load_section(self, language: str, section: str) -> None:
        """Disk fallback for ``async_load_language_section``."""
        if self._try_load_from_cache(language, section):
            return
        import json as _json
        from pathlib import Path as _Path
        base = _Path(__file__).parent / "translations"
        path = base / f"{language}.json"
        if not path.exists():
            path = base / "en.json"
        try:
            self._translations = _json.loads(path.read_text(encoding="utf-8")).get(section, {})
        except Exception:
            self._translations = {}

    def load_language(self, language: str) -> None:
        """Disk fallback for ``async_load_language``.

        Synchronous; safe to call from a thread (executor) or from tests.
        """
        if self._try_load_from_cache(language, "analyzer"):
            return

        self._language = language
        translations_dir = Path(__file__).parent / "translations"
        translation_file = translations_dir / f"{language}.json"
        if not translation_file.exists():
            translation_file = translations_dir / "en.json"
            _LOGGER.debug("Translation file for '%s' not found, falling back to English", language)

        try:
            with open(translation_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            self._translations = data.get("analyzer", {})
            _LOGGER.debug(
                "Loaded %d analyzer translations for language '%s' (disk fallback)",
                len(self._translations), language,
            )
        except (FileNotFoundError, json.JSONDecodeError) as e:
            _LOGGER.warning("Error loading translations from %s: %s", translation_file, e)
            self._translations = {}

    def t(self, key: str, /, **kwargs) -> str:
        """Get translation with parameter substitution.

        ``key`` is positional-only on purpose. Several analyzer strings carry a
        ``{key}`` placeholder — the blueprint input checks among them — and
        ``t("blueprint_empty_input", key=input_key)`` reads perfectly well while
        raising *TypeError: got multiple values for argument 'key'* if the
        parameter can also be named. That crash took the whole automation
        analysis down with it, since nothing between here and the coordinator
        catches it.
        """
        template = self._translations.get(key, key)
        if kwargs:
            try:
                return template.format(**kwargs)
            except (KeyError, ValueError) as e:
                _LOGGER.debug("Error formatting translation key '%s': %s", key, e)
                return template
        return template


# ── haca_ignore: one registry walk per scan ─────────────────────────────────
# Seven analyzers ask for this set, and each answer used to mean a full walk of
# the entity registry plus one of the device registry. `begin_haca_ignore_scan`
# opens a cache window at the top of a coordinator refresh; the first analyzer
# to ask fills it and the other six read it. Outside that window — a direct
# call from a test or an ad-hoc tool — nothing is cached and the behaviour is
# exactly what it was.
_IGNORE_CACHE_KEY = "_haca_ignore_cache"


def _get_haca_ignore_patterns(hass) -> list[str]:
    """Return the user's glob patterns that ignore an entity everywhere.

    Stored in the first HACA config entry options under
    ``haca_ignore_patterns``; the panel writes one pattern per line. Empty and
    whitespace-only lines are dropped. Returns ``[]`` when there is no entry
    or no pattern — the same shape as ``noisy_scan_exclude_patterns``, which
    stays separate because it silences the noisy scan *only*.
    """
    try:
        from .const import DOMAIN, OPT_HACA_IGNORE_PATTERNS

        for entry in hass.config_entries.async_entries(DOMAIN):
            raw = entry.options.get(OPT_HACA_IGNORE_PATTERNS) or []
            if isinstance(raw, str):
                raw = raw.splitlines()
            return [p.strip() for p in raw if isinstance(p, str) and p.strip()]
    except Exception:  # noqa: BLE001 — never let a bad option break a scan
        _LOGGER.debug("[HACA] could not read the haca_ignore_patterns option")
    return []


def _compile_ignore_patterns(patterns: list[str]):
    """Compile the whole list into one regex — one test per entity, not N.

    ``fnmatch.translate`` is what ``fnmatch.fnmatchcase`` uses, so the
    semantics are exactly those documented for the noisy-scan list: ``*``,
    ``?``, ``[...]``, case-sensitive. A pattern that does not compile is
    dropped with a warning rather than taking the others down with it.
    """
    parts: list[str] = []
    for pat in patterns:
        try:
            parts.append(f"(?:{fnmatch.translate(pat)})")
        except Exception:  # noqa: BLE001
            _LOGGER.warning("[HACA] ignoring unusable haca_ignore pattern %r", pat)
    if not parts:
        return None
    try:
        return re.compile("|".join(parts))
    except Exception:  # noqa: BLE001
        _LOGGER.warning("[HACA] could not compile the haca_ignore patterns — ignoring them")
        return None


class IgnoredEntityIds(set):
    """The labelled entity ids, plus the user's glob patterns.

    A plain ``set`` of entity ids is what the eight analyzers have always been
    handed, and they test it about thirty times with ``entity_id in ignored``.
    Subclassing keeps every one of those call sites working while
    ``__contains__`` also tries the patterns.

    Two things follow from that and matter:

    - A pattern can match an entity that exists nowhere — no state, no
      registry entry. That is the point: ``dashboard_missing_entity`` fires
      precisely on entity ids Home Assistant has never heard of, so expanding
      the patterns against the registry up front would miss exactly the case
      the feature exists for.
    - Set algebra (``issubset``, ``&``, ``-``, ``>=``) is implemented in C
      against the underlying hash table and does **not** call
      ``__contains__``: it only sees the literal ids. Use ``in`` — see
      ``compliance_analyzer`` for the one place that had to be rewritten.
    """

    __slots__ = ("_patterns", "_pattern_re")

    def __new__(cls, ids=(), patterns=()):
        return super().__new__(cls)

    def __init__(self, ids=(), patterns=()):
        super().__init__(ids)
        self._patterns: list[str] = list(patterns)
        self._pattern_re = _compile_ignore_patterns(self._patterns)

    @property
    def patterns(self) -> list[str]:
        """The glob patterns behind this set, for logging and diagnostics."""
        return list(self._patterns)

    def __contains__(self, item) -> bool:
        if set.__contains__(self, item):
            return True
        if self._pattern_re is None or not isinstance(item, str):
            return False
        return self._pattern_re.match(item) is not None

    def matching_pattern(self, entity_id: str) -> str | None:
        """Which pattern covers ``entity_id``, or ``None``. For messages."""
        for pat in self._patterns:
            try:
                if fnmatch.fnmatchcase(entity_id, pat):
                    return pat
            except Exception:  # noqa: BLE001
                continue
        return None


def begin_haca_ignore_scan(hass) -> None:
    """Open (and reset) the per-scan cache of haca_ignore entity ids."""
    try:
        from .const import DOMAIN
        hass.data.setdefault(DOMAIN, {})[_IGNORE_CACHE_KEY] = None
    except Exception:  # noqa: BLE001 — caching is an optimisation, never a requirement
        _LOGGER.debug("[HACA] could not open the haca_ignore cache window")


def _ignore_cache_store(hass) -> dict | None:
    """The dict holding the cache slot, or None when no window is open."""
    try:
        from .const import DOMAIN
        store = hass.data.get(DOMAIN)
        if isinstance(store, dict) and _IGNORE_CACHE_KEY in store:
            return store
    except Exception:  # noqa: BLE001
        pass
    return None


# A label whose id is this prefix followed by an issue type spares an entity
# that one check, where `haca_ignore` spares it every check.
HACA_IGNORE_LABEL = "haca_ignore"
HACA_IGNORE_RULE_PREFIX = "haca_ignore_"

# What `haca_ignore` itself stands for among the issue types of the others.
ALL_CHECKS = "*"


def _ignored_rules_of(labels) -> set[str]:
    """The issue types named by the per-rule labels among ``labels``."""
    return {
        label[len(HACA_IGNORE_RULE_PREFIX):]
        for label in (labels or ())
        if isinstance(label, str)
        and label.startswith(HACA_IGNORE_RULE_PREFIX)
        and len(label) > len(HACA_IGNORE_RULE_PREFIX)
    }


def iter_ignore_labels(ent_reg, dev_reg) -> Iterator[tuple[str, Any, set[str], list[str]]]:
    """Everything that carries a ``haca_ignore*`` label, and what it covers.

    The one place that reads these labels: the scans take from it what they
    skip, and the panel's "What HACA ignores" page what it lists, so the page
    cannot show a label the scans do not apply, nor miss one they do.

    Yields ``(kind, entry, checks, entity_ids)``: ``kind`` is ``entity`` or
    ``device``; ``checks`` the issue types it is spared, ``ALL_CHECKS`` for
    ``haca_ignore``; ``entity_ids`` the entities concerned, a label on a device
    covering all of its own.
    """
    from .registry_utils import iter_devices

    def _checks(labels) -> set[str]:
        if not labels:
            return set()
        found = _ignored_rules_of(labels)
        if HACA_IGNORE_LABEL in labels:
            found.add(ALL_CHECKS)
        return found

    for entry in ent_reg.entities.values():
        if checks := _checks(entry.labels):
            yield "entity", entry, checks, [entry.entity_id]

    for device in iter_devices(dev_reg):
        if checks := _checks(getattr(device, "labels", None)):
            covered = ent_reg.entities.get_entries_for_device_id(device.id)
            yield "device", device, checks, [entry.entity_id for entry in covered]


def labelled_ignore_sources(hass) -> list[dict[str, Any]]:
    """What carries a ``haca_ignore*`` label, as the panel lists it."""
    from homeassistant.helpers import device_registry as dr, entity_registry as er

    def _name(kind: str, entry) -> str:
        if kind == "device":
            return getattr(entry, "name_by_user", None) or getattr(entry, "name", None) or entry.id
        state = hass.states.get(entry.entity_id)
        return (
            (state.attributes.get("friendly_name") if state else None)
            or getattr(entry, "name", None)
            or getattr(entry, "original_name", None)
            or entry.entity_id
        )

    sources = [
        {
            "kind": kind,
            "id": entry.id if kind == "device" else entry.entity_id,
            "name": _name(kind, entry),
            "checks": sorted(checks),
            "entity_count": len(entity_ids),
        }
        for kind, entry, checks, entity_ids in iter_ignore_labels(er.async_get(hass), dr.async_get(hass))
    ]
    return sorted(sources, key=lambda source: (source["kind"], source["name"].casefold()))


async def async_get_haca_ignored_entity_ids(hass) -> set[str]:
    """Return everything HACA must skip: the labelled ids, and the patterns.

    Three sources, merged into one :class:`IgnoredEntityIds`:

    1. entity_registry — the ``haca_ignore`` label on the entity itself;
    2. device_registry — the label on the device, which ignores all of its
       entities;
    3. the ``haca_ignore_patterns`` option — globs tested on the entity_id at
       lookup time, so they also cover entities that have no registry entry
       at all (a dashboard card pointing at a deleted entity, an integration
       that never set up because its device is unplugged on purpose).

    Within a scan window opened by :func:`begin_haca_ignore_scan` the result is
    computed once and shared. Treat the returned set as read-only, and test it
    with ``in`` — set algebra bypasses the patterns, see
    :class:`IgnoredEntityIds`.
    """
    from homeassistant.helpers import entity_registry as er, device_registry as dr

    store = _ignore_cache_store(hass)
    if store is not None and store[_IGNORE_CACHE_KEY] is not None:
        return store[_IGNORE_CACHE_KEY]

    ignored: set[str] = set()
    patterns = _get_haca_ignore_patterns(hass)
    try:
        for _kind, _entry, checks, entity_ids in iter_ignore_labels(
            er.async_get(hass), dr.async_get(hass)
        ):
            if ALL_CHECKS in checks:
                ignored.update(entity_ids)
    except Exception as exc:
        _LOGGER.warning("[HACA] Error building haca_ignore set: %s", exc)

    result = IgnoredEntityIds(ignored, patterns)
    if store is not None:
        store[_IGNORE_CACHE_KEY] = result
    # The two counts answer different questions: how many entities carry the
    # label, and how many patterns each unlabelled entity_id will be tested
    # against. A pattern matches entities that are in no registry, so there is
    # no meaningful total to print here.
    _LOGGER.debug(
        "[HACA] haca_ignore: %d labelled entity_ids + %d pattern(s) %s will be skipped",
        len(ignored), len(patterns), patterns or "",
    )
    return result


async def async_get_haca_ignored_rules(hass) -> dict[str, frozenset[str]]:
    """Which checks each entity is spared, by its per-rule labels.

    ``haca_ignore`` takes an entity out of every check. A label whose id is
    ``haca_ignore_`` followed by an issue type takes it out of that check
    only: ``haca_ignore_never_triggered`` on an automation meant to stay quiet
    for months — a storm, smoke or leak alert — keeps all its other checks
    (#75). The type is the one in the issue's ID, in lower case:
    ``HACA-AUTO-NEVER_TRIGGERED-8c1a6908`` → ``never_triggered``.

    Home Assistant fixes a label's id when the label is created, by slugifying
    its name, so a label created as "HACA ignore never triggered" works as
    well; renaming it later does not change its id. As with ``haca_ignore``, a
    label on a device covers each of its entities.

    Returns ``{entity_id: frozenset(issue types)}``, only for entities that
    carry such a label. Read once per scan, by the coordinator, which drops the
    matching issues before the score and Repairs see them.
    """
    from homeassistant.helpers import entity_registry as er, device_registry as dr

    rules: dict[str, set[str]] = {}
    try:
        for _kind, _entry, checks, entity_ids in iter_ignore_labels(
            er.async_get(hass), dr.async_get(hass)
        ):
            if found := checks - {ALL_CHECKS}:
                for entity_id in entity_ids:
                    rules.setdefault(entity_id, set()).update(found)
    except Exception as exc:  # noqa: BLE001 — an unreadable registry ignores nothing
        _LOGGER.warning("[HACA] Error reading the haca_ignore_<type> labels: %s", exc)
        return {}

    if rules:
        _LOGGER.debug("[HACA] haca_ignore_<type> labels on %d entity_ids", len(rules))
    return {entity_id: frozenset(types) for entity_id, types in rules.items()}


def is_rule_ignored(issue: dict, ignored_rules: dict[str, frozenset[str]]) -> bool:
    """True when the issue's entity carries the label for the issue's type."""
    types = ignored_rules.get(issue.get("entity_id") or "")
    return bool(types) and (issue.get("type") or "") in types


async def async_issue_filter(hass, options) -> Callable[[list], list]:
    """The filter a scan runs on its issue lists before it stores them.

    It drops the issue types switched off in the panel's Configuration tab
    (``excluded_issue_types``), everywhere, and the types an entity's
    ``haca_ignore_<type>`` labels switch off for that entity alone. The full
    scan and the panel's two partial scans (automations, entities) share it:
    the partial scans used to store their lists unfiltered, so a type switched
    off came back at the first click on *Automations*, until the next full
    scan. The labels are read when this is called, once per scan.
    """
    excluded_types = set((options or {}).get("excluded_issue_types") or ())
    ignored_rules = await async_get_haca_ignored_rules(hass)

    def _filter(issues: list) -> list:
        if not excluded_types and not ignored_rules:
            return issues
        return [
            i for i in issues
            if (i.get("type") or "") not in excluded_types
            and not is_rule_ignored(i, ignored_rules)
        ]

    return _filter