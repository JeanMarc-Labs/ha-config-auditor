"""The Integrations tab reads the Marketplace, which replaced HACS in 2026.11.

Until then it read HACS only, so on a current Home Assistant every card, theme
and update was missing, under a *HACS not detected* notice.

    pytest custom_components/config_auditor/tests/test_marketplace_integrations.py -v
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from homeassistant.config_entries import ConfigEntry

from custom_components.config_auditor.integration_analyzer import IntegrationAnalyzer
from custom_components.config_auditor.tests.test_never_triggered_traces import _running_hass

BASE = Path(__file__).parent.parent
PANEL = BASE / "www" / "src" / "integrations.js"


def _repo(full_name: str, category: str, **over) -> SimpleNamespace:
    """An installed repository, with the attributes the Marketplace gives one."""
    values = {"domain": None, "title": full_name, "installed": "1.0.0", "available": "1.0.0", "update": False} | over
    return SimpleNamespace(
        data=SimpleNamespace(full_name=full_name, category=category, domain=values["domain"]),
        display_name=values["title"], display_installed_version=values["installed"],
        display_available_version=values["available"], pending_update=values["update"],
    )


def _marketplace(hass, manager) -> None:
    entry = ConfigEntry(
        version=1, minor_version=1, domain="marketplace", title="Marketplace", data={}, source="system",
        unique_id="marketplace", entry_id="mp", discovery_keys={}, subentries_data=None, options={},
    )
    if manager is not None:
        entry.runtime_data = manager
    hass.config_entries._entries[entry.entry_id] = entry


def _manager(*installed) -> SimpleNamespace:
    return SimpleNamespace(repositories=SimpleNamespace(list_installed=list(installed)))


def _custom_component(tmp_path, domain: str) -> None:
    folder = tmp_path / "custom_components" / domain
    folder.mkdir(parents=True)
    (folder / "manifest.json").write_text(
        json.dumps({"domain": domain, "name": domain.title(), "version": "1.0.0"}), encoding="utf-8")


def _by_name(result: dict) -> dict[str, dict]:
    return {i["name"]: i for i in result["integrations"]}


@pytest.mark.asyncio
async def test_what_the_marketplace_installed_is_shown(tmp_path):
    _custom_component(tmp_path, "bermuda")
    _custom_component(tmp_path, "by_hand")
    async with _running_hass(tmp_path) as hass:
        _marketplace(hass, _manager(
            _repo("agittins/bermuda", "integration", domain="bermuda", available="1.1.0", update=True),
            _repo("piitaya/lovelace-mushroom", "plugin", title="Mushroom"),
            _repo("someone/a-theme", "theme", title="A theme"),
        ))
        result = await IntegrationAnalyzer(hass).async_analyze()

    assert result["store"] == "marketplace"
    assert (result["hacs_count"], result["card_count"], result["theme_count"]) == (1, 1, 1)
    assert (result["custom_count"], result["update_count"]) == (1, 1)
    shown = _by_name(result)
    assert shown["Bermuda"]["type"] == "hacs" and shown["Bermuda"]["available_version"] == "1.1.0"
    assert shown["By_Hand"]["type"] == "custom" and not shown["By_Hand"]["update_available"]
    # Cards carry the name the Marketplace shows, and link to their repository.
    assert shown["Mushroom"]["documentation"] == "https://github.com/piitaya/lovelace-mushroom"
    json.dumps(result)


@pytest.mark.asyncio
async def test_a_repository_that_cannot_be_read_leaves_the_others(tmp_path, caplog):
    async with _running_hass(tmp_path) as hass:
        _marketplace(hass, _manager(SimpleNamespace(), _repo("someone/a-card", "plugin", title="A card")))
        result = await IntegrationAnalyzer(hass).async_analyze()
    assert result["store"] == "marketplace" and result["card_count"] == 1
    assert "A Marketplace repository could not be read" in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize("manager", [None, SimpleNamespace()])
async def test_a_marketplace_that_is_not_running_is_said_so(tmp_path, manager):
    """Disabled, failed, or changed beyond recognition: the tab still opens."""
    async with _running_hass(tmp_path) as hass:
        _marketplace(hass, manager)
        result = await IntegrationAnalyzer(hass).async_analyze()
    assert result["store"] is None and result["card_count"] == 0


@pytest.mark.asyncio
async def test_hacs_is_still_read_before_2026_11(tmp_path):
    card = {"full_name": "piitaya/lovelace-mushroom", "category": "plugin", "installed": True,
            "installed_version": "1.0.0", "available_version": "1.2.0"}
    async with _running_hass(tmp_path) as hass:
        assert (await IntegrationAnalyzer(hass).async_analyze())["store"] is None
        hass.data["hacs"] = SimpleNamespace(repositories=SimpleNamespace(list_all=[card]))
        result = await IntegrationAnalyzer(hass).async_analyze()
    assert result["store"] == "hacs"
    assert (result["card_count"], result["update_count"]) == (1, 1)


@pytest.mark.asyncio
async def test_with_the_marketplace_of_home_assistant(tmp_path):
    """Its own objects, so that a renamed attribute shows up here."""
    base = pytest.importorskip("homeassistant.components.marketplace.base")
    repos = pytest.importorskip("homeassistant.components.marketplace.repositories.base")
    async with _running_hass(tmp_path) as hass:
        store = base.Repositories()
        for number, (full_name, installed) in enumerate((("someone/a-card", True), ("someone/not-installed", False)), 1):
            repo = repos.Repository(SimpleNamespace(hass=hass))
            repo.data.update_data({
                "id": str(number), "full_name": full_name, "category": "plugin", "installed": installed,
                "installed_version": "1.0.0", "last_version": "1.2.0", "releases": True,
            })
            store._repositories.add(repo)
        _marketplace(hass, SimpleNamespace(repositories=store))
        result = await IntegrationAnalyzer(hass).async_analyze()
    [card] = [i for i in result["integrations"] if i["type"] == "hacs_card"]
    assert (card["name"], card["version"], card["available_version"]) == ("A Card", "1.0.0", "1.2.0")
    assert card["update_available"] is True


def test_the_panel_names_the_store_it_read():
    source = PANEL.read_text(encoding="utf-8")
    assert "store === 'hacs' ? 'HACS' : 'Marketplace'" in source
    # Nowhere else: a label written out would be wrong for one of the two.
    assert len(re.findall(r"HACS", re.sub(r"//[^\n]*", "", source))) == 1


@pytest.mark.asyncio
async def test_what_comes_with_home_assistant_has_its_version(tmp_path):
    """In a real one: `hass.config.version`, which does not exist, was read as empty."""
    from homeassistant.const import __version__
    from custom_components.config_auditor.tests.test_ignore_areas import _entry

    async with _running_hass(tmp_path) as hass:
        _entry(hass, "sun")
        result = await IntegrationAnalyzer(hass).async_analyze()
    (sun,) = [i for i in result["integrations"] if i["domain"] == "sun"]
    assert (sun["type"], sun["version"]) == ("core", __version__)
