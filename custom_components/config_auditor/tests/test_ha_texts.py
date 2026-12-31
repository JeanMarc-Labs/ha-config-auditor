"""What Home Assistant and the two Lovelace cards show, in every language.

The panel has its own checks. These cover what a user reads outside of it: the
services and their fields, the attributes of the sensors, and the cards. All
of it was in English, or missing, until 1.9.1.
"""
from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
import yaml

from custom_components.config_auditor import custom_panel, sensor, services

BASE = Path(__file__).parent.parent
WWW = BASE / "www"
LANGUAGES = sorted(path.stem for path in (BASE / "translations").glob("*.json"))


def _shown(lang: str) -> dict:
    return json.loads((BASE / "translations" / f"{lang}.json").read_text(encoding="utf-8"))


# ── Services ─────────────────────────────────────────────────────────────────

class TestServices:
    @pytest.fixture
    def schemas(self):
        """{service: the names of its fields}, as they are registered."""
        hass = MagicMock()
        asyncio.run(services.async_setup_services(hass, SimpleNamespace(entry_id="one", options={})))
        return {
            call.args[1]: {str(field) for field in call.kwargs["schema"].schema}
            for call in hass.services.async_register.call_args_list
        }

    def test_each_service_and_field_can_be_filled_in(self, schemas):
        """Seven services were in no file: Home Assistant showed their bare identifier."""
        from homeassistant.helpers.selector import validate_selector

        described = yaml.safe_load((BASE / "services.yaml").read_text(encoding="utf-8"))
        assert len(schemas) == 26
        assert {
            name: set((service or {}).get("fields", {})) for name, service in described.items()
        } == schemas
        for name, service in described.items():
            for field, options in (service or {}).get("fields", {}).items():
                assert validate_selector(options["selector"]), f"{name}.{field}"

    @pytest.mark.parametrize("lang", LANGUAGES)
    def test_each_one_has_a_name_and_a_description(self, schemas, lang):
        texts = _shown(lang)["services"]
        assert {name: set(text.get("fields", {})) for name, text in texts.items()} == schemas
        for name, text in texts.items():
            for node in (text, *text.get("fields", {}).values()):
                assert node["name"] and node["description"], f"{lang}: {name}"

    def test_the_yaml_carries_no_text(self):
        """Home Assistant falls back on it, so a name there would be shown in English."""
        described = yaml.safe_load((BASE / "services.yaml").read_text(encoding="utf-8"))
        for service in described.values():
            for node in (service or {}, *(service or {}).get("fields", {}).values()):
                assert not {"name", "description"} & set(node)

    @pytest.mark.parametrize("lang", LANGUAGES)
    def test_the_run_modes_have_a_name(self, lang):
        described = yaml.safe_load((BASE / "services.yaml").read_text(encoding="utf-8"))
        select = described["fix_mode"]["fields"]["mode"]["selector"]["select"]
        assert set(_shown(lang)["selector"][select["translation_key"]]["options"]) == set(select["options"])


# ── Sensors ──────────────────────────────────────────────────────────────────

class TestSensorAttributes:
    DATA = {
        "health_score": 85, "last_scan": "2026-12-31T10:00:00+00:00", "battery_alert_entities": [],
        "recorder_db_available": True,
    }

    def _sensors(self, data):
        coordinator = SimpleNamespace(data=data)
        found = []
        hass = SimpleNamespace(data={"config_auditor": {"one": {"coordinator": coordinator}}})
        return hass, found

    @pytest.mark.asyncio
    @pytest.mark.parametrize("lang", LANGUAGES)
    async def test_every_attribute_and_status_has_a_name(self, lang):
        texts = _shown(lang)["entity"]["sensor"]
        for score in (95, 80, 65, 45, 10):
            hass, found = self._sensors({**self.DATA, "health_score": score})
            await sensor.async_setup_entry(hass, SimpleNamespace(entry_id="one"), found.extend)
            assert len(found) == len(texts) == 14
            for entity in found:
                named = texts[entity.translation_key]["state_attributes"]
                attributes = entity.extra_state_attributes
                assert set(named) == set(attributes), entity.translation_key
                for key, value in attributes.items():
                    if isinstance(value, bool) or key in ("status", "color", "haca_type"):
                        assert named[key]["state"][str(value).lower()], f"{key}: {value}"


# ── Cards ────────────────────────────────────────────────────────────────────

CARDS = """
const fs = require('fs');
const { files, run, page } = JSON.parse(fs.readFileSync(0, 'utf8'));
const defined = {};
globalThis.HTMLElement = class {
  set innerHTML(html) { this.html = html; }
  get innerHTML() { return this.html; }
  querySelector(name) {
    this.parts ??= {};
    return this.parts[name] ??= Object.assign(new HTMLElement(), { style: {}, addEventListener() {} });
  }
  querySelectorAll() { return []; }
  dispatchEvent() {}
};
globalThis.customElements = { get: name => defined[name], define: (name, card) => { defined[name] = card; } };
globalThis.document = { documentElement: { lang: page },
  createElement: () => ({ set textContent(text) { this.innerHTML = String(text); } }) };
globalThis.window = {};
console.info = () => {};
for (const file of files) new Function(fs.readFileSync(file, 'utf8'))();
const show = (name, config, hass) => {
  const card = new defined[name]();
  card.setConfig(config); card.hass = hass;
  return card.content?.html ?? card.html;
};
const scope = { defined, show, picker: window.customCards };
process.stdout.write(JSON.stringify(new Function(...Object.keys(scope), run)(...Object.values(scope))));
"""


def _cards(run: str, page: str = "en"):
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is not installed")
    files = [str(WWW / card["filename"]) for card in custom_panel.HACA_CARDS]
    done = subprocess.run(
        [node, "-e", CARDS], input=json.dumps({"files": files, "run": run, "page": page}),
        capture_output=True, text=True, encoding="utf-8", timeout=30, check=False)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def _text(lang: str) -> dict:
    return json.loads((BASE / "locale" / f"{lang}.json").read_text(encoding="utf-8"))["card"]


HOUSE = """
const states = { 'sensor.a': { state: '85', attributes: { haca_type: 'health_score', status: 'good' } } };
const house = (language, more) => ({ language, states, ...more });
"""


class TestCards:
    def test_they_hold_the_texts_of_the_locale_files(self, monkeypatch):
        monkeypatch.syspath_prepend(str(BASE.parent.parent / "scripts"))
        from write_card_texts import main
        assert main(check=True) == 0, "run www/build.sh"

    def test_only_the_keys_a_card_uses_are_written(self, monkeypatch):
        monkeypatch.syspath_prepend(str(BASE.parent.parent / "scripts"))
        from write_card_texts import with_texts

        source = '// <texts>\nold\n// </texts>\nname = _t("one", hass);\n'
        texts = {"en": {"one": "One", "two": "Two"}, "fr": {"one": "Un", "two": "Deux"}}
        written = with_texts(source, texts)
        assert '"en": {"one": "One"}' in written and '"fr": {"one": "Un"}' in written
        assert "old" not in written and "Deux" not in written
        with pytest.raises(ValueError):
            with_texts('_t("one")', texts)

    @pytest.mark.parametrize("lang", LANGUAGES)
    def test_the_card_picker_speaks_the_language_of_the_page(self, lang):
        text = _text(lang)
        assert _cards("return picker.map(card => [card.name, card.description]);", page=lang) == [
            [text["dashboard_name"], text["dashboard_description"]],
            [text["score_name"], text["score_description"]],
        ]

    def test_the_language_nearest_to_the_one_of_the_user(self):
        shown = _cards(HOUSE + """
            return Object.fromEntries(['fr', 'fr-CA', 'pt-BR', 'zh-Hant', 'fi'].map(
              one => [one, show('haca-score-card', {}, house(one))]));""")
        for asked, given in {"fr": "fr", "fr-CA": "fr", "pt-BR": "pt", "zh-Hant": "zh-Hans", "fi": "en"}.items():
            assert _text(given)["score_title"] in shown[asked], asked

    def test_the_status_is_the_one_home_assistant_translates(self):
        shown = _cards(HOUSE + """
            const formatEntityAttributeValue = (state, name) => `${name}: bon`;
            return ['haca-score-card', 'haca-dashboard-card'].flatMap(card =>
              [show(card, {}, house('fr', { formatEntityAttributeValue })), show(card, {}, house('fr'))]);""")
        assert ["status: bon" in html for html in shown] == [True, False, True, False]
        assert ">good<" in shown[1] and ">good<" in shown[3], "a frontend that does not translate it"

    def test_a_title_the_user_chose_is_kept_the_old_default_is_not(self):
        shown = _cards(HOUSE + """
            return ['Maison', 'HACA Health', ''].map(title => show('haca-score-card', { title }, house('fr')));""")
        ours = _text("fr")["score_title"]
        assert "Maison" in shown[0] and ours not in shown[0]
        assert ours in shown[1] and "HACA Health" not in shown[1]
        assert ours in shown[2]

    def test_nothing_is_left_in_english(self):
        """Each sentence and button, in a house with and without H.A.C.A's sensors."""
        text = _text("fr")
        empty, dashboard, editor, labels = _cards(HOUSE + """
            const editor = new defined['haca-score-card-editor']();
            editor.setConfig({}); editor.hass = house('fr');
            const form = defined['haca-dashboard-card'].getConfigForm();
            const names = form.schema.flatMap(one => one.schema ?? [one]);
            return [show('haca-score-card', {}, { language: 'fr', states: {} }),
              show('haca-dashboard-card', {}, { language: 'fr', states: {} }), editor.html, names.map(form.computeLabel)];
            """, page="fr")
        assert text["no_score"] in empty
        for key in ("no_data", "no_entities", "scan", "panel"):
            assert text[key] in dashboard, key
        for key in ("title", "entity", "entity_auto", "show_details"):
            assert text[key] in editor, key
        assert labels == [text[key] for key in (
            "title", "show_score", "show_scan", "show_panel_link", "columns", "entities")]

    def test_a_card_that_changes_gets_a_new_address(self, tmp_path):
        """The address held the hash of the panel: a card changed alone stayed in the cache."""
        for card in custom_panel.HACA_CARDS:
            (tmp_path / card["filename"]).write_text("one", encoding="utf-8")
        before = custom_panel._cards_hash(tmp_path)
        assert before == custom_panel._cards_hash(tmp_path)
        (tmp_path / custom_panel.HACA_CARDS[1]["filename"]).write_text("two", encoding="utf-8")
        assert custom_panel._cards_hash(tmp_path) != before
