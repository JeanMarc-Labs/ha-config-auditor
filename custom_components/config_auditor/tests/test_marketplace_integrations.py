"""The Integrations tab reads the Marketplace, which replaced HACS in 2026.11.

Until then it read HACS only, so on a current Home Assistant every card, theme
and update was missing, under a *HACS not detected* notice.

    pytest custom_components/config_auditor/tests/test_marketplace_integrations.py -v
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from homeassistant.config_entries import ConfigEntry

from custom_components.config_auditor.integration_analyzer import IntegrationAnalyzer, _versions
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


def _custom_component(tmp_path, domain: str, version: str = "1.0.0") -> None:
    folder = tmp_path / "custom_components" / domain
    folder.mkdir(parents=True)
    (folder / "manifest.json").write_text(
        json.dumps({"domain": domain, "name": domain.title(), "version": version}), encoding="utf-8")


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
async def test_files_copied_by_hand_are_the_version_shown(tmp_path):
    """The Marketplace said 1.8.3, with an update to 1.9.0, of files that were 1.9.1."""
    _custom_component(tmp_path, "config_auditor", "1.9.1")
    _custom_component(tmp_path, "bermuda", "0.8.7")
    async with _running_hass(tmp_path) as hass:
        _marketplace(hass, _manager(
            _repo("JeanMarc-Labs/ha-config-auditor", "integration", domain="config_auditor",
                  installed="v1.8.3", available="v1.9.0", update=True),
            _repo("agittins/bermuda", "integration", domain="bermuda", installed="v0.8.7", available="v0.8.8", update=True),
        ))
        result = await IntegrationAnalyzer(hass).async_analyze()
    shown = {i["domain"]: i for i in result["integrations"]}
    fields = ("version", "available_version", "update_available", "recorded_version")
    assert [shown["config_auditor"][name] for name in fields] == ["1.9.1", "1.9.0", False, "1.8.3"]
    assert [shown["bermuda"][name] for name in fields] == ["0.8.7", "0.8.8", True, ""]
    assert result["update_count"] == 1


@pytest.mark.parametrize(("files", "recorded", "offered", "update", "expected"), [
    # The release of the version copied by hand: installing it puts the record right.
    ("1.9.1", "v1.8.3", "v1.9.1", True, ("1.9.1", False, "1.8.3")),
    # A real update, over files copied by hand as over the others.
    ("1.9.1", "v1.8.3", "v1.9.2", True, ("1.9.1", True, "")),
    ("1.9.1.1", "v1.9.1", "v1.9.1", False, ("1.9.1.1", False, "")),
    # An author who forgot to raise the manifest, or counts in another way there.
    ("0.0.0", "v3.1.0", "v3.2.0", True, ("3.1.0", True, "")),
    ("2025.1.0", "v1.2.0", "v1.3.0", True, ("1.2.0", True, "")),
    # Without releases, the store gives commits: nothing tells which is newer.
    ("1.9.1", "a1b2c3d", "e4f5a6b", True, ("a1b2c3d", True, "")),
    ("1.9.1", "v1.8.3", "e4f5a6b", True, ("1.9.1", True, "")),
    (None, "v1.0.0", "v1.0.0", False, ("1.0.0", False, "")),
    ("1.0.0", None, None, False, ("1.0.0", False, "")),
])
def test_the_files_are_believed_only_when_they_are_newer(files, recorded, offered, update, expected):
    found = _versions(files, {"installed_version": recorded, "available_version": offered, "update_available": update})
    assert (found["version"], found["update_available"], found["recorded_version"]) == expected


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


def test_a_version_has_one_v():
    """The Marketplace names a release `v1.8.3`: the panel wrote `vv1.8.3`."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is not installed")
    recorded = _versions(None, {"installed_version": "v1.8.3", "available_version": "V1.9.0", "update_available": True})
    versions = [recorded["version"], recorded["available_version"], "2026.12.4", "3", "a1b2c3d", "3f2a1b7", "vanilla"]
    done = subprocess.run(
        [node, "-e", "const fs = require('fs'); const { file, versions } = JSON.parse(fs.readFileSync(0, 'utf8'));"
         "const Panel = new Function(`return class { ${fs.readFileSync(file, 'utf8')} }`)();"
         "process.stdout.write(JSON.stringify(versions.map(version => new Panel()._versionText(version))));"],
        input=json.dumps({"file": str(PANEL), "versions": versions}),
        capture_output=True, text=True, encoding="utf-8", timeout=30, check=False)
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == ["v1.8.3", "v1.9.0", "v2026.12.4", "v3", "a1b2c3d", "3f2a1b7", "vanilla"]


def test_the_markdown_export_is_translated():
    """Its headings and columns were in English, whatever the language of the panel."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is not installed")
    texts = json.loads((PANEL.parents[2] / "locale" / "fr.json").read_text(encoding="utf-8"))["panel"]
    rows = [
        {"name": "Pump", "domain": "pump", "type": "custom", "version": "1.0", "in_use": False, "entity_count": 2,
         "config_entries": 0, "age_days": 3},
        {"name": "Tile", "domain": "tile", "type": "hacs_card", "version": None, "in_use": True, "entity_count": 0},
    ]
    data = {"integrations": rows, "total": 2, "hacs_count": 0, "core_count": 0, "custom_count": 1, "card_count": 1,
            "theme_count": 0, "app_count": 0, "unused_count": 1, "update_count": 0, "store": "marketplace"}
    done = subprocess.run(
        [node, "-e", """
const { file, texts, data } = JSON.parse(require('fs').readFileSync(0, 'utf8'));
let written;
globalThis.Blob = class { constructor(parts) { written = parts.join(''); } };
globalThis.URL = { createObjectURL: () => '', revokeObjectURL() {} };
globalThis.document = { createElement: () => ({ click() {} }), body: { appendChild() {}, removeChild() {} } };
globalThis.setTimeout = () => {};
const Panel = new Function(`return class { ${require('fs').readFileSync(file, 'utf8')} }`)();
const panel = Object.assign(new Panel(), { _integrationsData: data, t(key, params = {}) {
  let text = key.split('.').reduce((node, part) => node?.[part], texts) ?? key;
  for (const [name, value] of Object.entries(params)) text = text.replaceAll(`{${name}}`, value);
  return text;
} });
panel._exportIntegrationsMD();
process.stdout.write(written);
"""],
        input=json.dumps({"file": str(PANEL), "texts": texts, "data": data}),
        capture_output=True, text=True, encoding="utf-8", timeout=30, check=False)
    assert done.returncode == 0, done.stderr
    lines = done.stdout.splitlines()
    assert lines[0] == "# HACA — Rapport des intégrations"
    assert "| Nom | Domaine | Version | Statut | Entités | Ancienneté |" in lines
    assert "| Pump | `pump` | 1.0 | ❌ Inutilisée | 2 | 3 jours |" in lines
    assert "## Carte (1)" in lines
    assert "- **Pump** (`pump`) — Personnalisée, 2 entités — ⚠️ Orpheline" in lines
    assert not [line for line in lines if "integrations." in line or "report." in line]


def test_the_bar_fits_a_phone():
    """On one line, it pushed the exports off the screen and left the search the width of its icon."""
    source = PANEL.read_text(encoding="utf-8")
    bar = source[source.index('id="integ-bar"'):source.index("container.innerHTML = statsHtml")]
    style = dict(re.findall(r'id="(integ-[a-z-]+)"[^>]*?style="([^"]*)"', bar))
    assert "flex-wrap:wrap" in style["integ-bar"]
    # A width to start from: with `flex:1` alone, it shrinks to nothing instead of going to a new line.
    assert re.search(r'<div style="flex:\d+ 1 \d{3}px;[^"]*">\s*<input id="integ-search"', bar)
    # The names of the sorts are longer in some languages: the list shrinks, not the buttons.
    assert "min-width:0" in style["integ-sort"]
    assert all("flex-shrink:0" in style[button] for button in ("integ-csv-btn", "integ-md-btn"))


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
