"""The X-ray tab: the house room by room, with what is wrong on it, and the
sheet of one object.

What the server answers is tested in `test_reference_index.py`. Here the
panel's own code (`www/src/xray.js`, `xray_sheet.js`) runs in Node on such
answers, some of them from a real scan, and the tests read the HTML it draws.

    pytest custom_components/config_auditor/tests/test_xray_panel.py -v
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from custom_components.config_auditor import websocket as ws
from custom_components.config_auditor.tests.conftest import panel_bundle_path
from custom_components.config_auditor.tests.test_reference_index import _call, _scanned_house

BASE = Path(__file__).parent.parent
SRC = BASE / "www" / "src"

# The panel's modules are the body of one class. The texts are their own keys,
# so that a test does not depend on a language.
PANEL = """
const fs = require('fs');
const { files, view, run } = JSON.parse(fs.readFileSync(0, 'utf8'));
const body = files.map(file => fs.readFileSync(file, 'utf8')).join('\\n');
const Panel = new Function('_icon', `return class { ${body} }`)(name => `<svg ${name}>`);
Panel.prototype.t = (key, params) => params ? key + JSON.stringify(Object.values(params)) : key;
const panel = new Panel();
panel._language = 'en';
const search = { value: '', focused: 0, focus() { this.focused++; }, select() {}, addEventListener() {} };
const house = { innerHTML: '', addEventListener() {} };
const filters = { innerHTML: '', addEventListener() {} };
const split = { classList: { open: false, toggle(_name, on) { this.open = on; } } };
const heading = { focused: 0, focus() { this.focused++; } };
const sheet = { innerHTML: '', hidden: true, scrollTop: 0, label: '', addEventListener() {},
  setAttribute(_name, value) { this.label = value; }, querySelector: name => name === 'h3' ? heading : null };
const parts = { '#xray-search': search, '#xray-house': house, '#xray-filters': filters,
  '#xray-sheet': sheet, '#xray-split': split };
const root = { innerHTML: '', querySelector: name => parts[name], querySelectorAll: () => [] };
panel.shadowRoot = { querySelector: name => name === '#xray-root' ? root : parts[name] };
panel._xrayView = view;
const draw = (filter = 'all', text = '') => {
  panel._xrayFilter = filter; search.value = text; panel._renderXrayHouse(root); return house.innerHTML;
};
(async () => new Function('panel', 'draw', 'root', 'search', 'house', 'filters', 'sheet', 'heading', 'split',
  `return (async () => { ${run} })()`)(panel, draw, root, search, house, filters, sheet, heading, split))()
  .then(found => process.stdout.write(JSON.stringify(found)));
"""


def _panel(view: dict | None, run: str):
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is not installed")
    files = [str(SRC / name) for name in (
        "utils.js", "xray.js", "xray_sheet.js", "issues.js", "ignores.js", "score.js")]
    done = subprocess.run(
        [node, "-e", PANEL], input=json.dumps({"files": files, "view": view, "run": run}),
        capture_output=True, text=True, encoding="utf-8", timeout=30, check=False)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def _state(**marks) -> dict:
    return {"entities": 4, "issues": 0, "severity": None, "unavailable": 0, "battery": None, "battery_level": None,
            **marks}


def _device(name: str, *, service: bool = False, disabled: bool = False, **marks) -> dict:
    flags = {key: True for key, on in (("service", service), ("disabled", disabled)) if on}
    return {"id": f"device:{name}", "type": "device", "name": name, "state": _state(**marks), **flags}


def _area(name: str, *devices: dict, floor: str | None = None, others: dict | None = None) -> dict:
    return {"id": f"area:{name}", "type": "area", "name": name, "icon": None, "floor": floor,
            "devices": list(devices), "others": others and {"state": others}, "state": _state()}


def _view(*areas: dict, floors=(), unassigned=(), others=None, failed=()) -> dict:
    return {
        "ready": True, "sources_failed": list(failed), "sources_excluded": [],
        "floors": [{"id": f"floor:{name}", "type": "floor", "name": name, "areas": []} for name in floors],
        "areas": list(areas),
        "unassigned": {"devices": list(unassigned), "others": others and {"state": others}},
    }


def _names(html: str) -> list[str]:
    return re.findall(r'class="xray-name">([^<]*)<', html)


def _source(name: str) -> str:
    return (SRC / name).read_text(encoding="utf-8")


class TestTheTab:
    def test_the_bundle_has_the_module(self):
        build = (BASE / "www" / "build.sh").read_text(encoding="utf-8")
        assert re.search(r"^\s+xray\.js$", build, re.M) and re.search(r"^\s+xray_sheet\.js$", build, re.M)
        bundle = panel_bundle_path().read_text(encoding="utf-8")
        for name in ("async loadXray()", "_renderXrayHouse(root)", "async _loadXraySheet()", 'data-tab="xray"',
                     'id="xray-root"', 'class="xray-btn"'):
            assert name in bundle, f"{name} is not in the bundle — run www/build.sh"

    def test_it_is_read_at_each_opening_and_after_each_scan(self):
        core = _source("core.js")
        switch = core.split("    switchTab(tabName) {")[1].split("\n    }\n")[0]
        assert "if (tabName === 'xray') this.loadXray();" in switch
        update = core.split("    updateUI(data) {")[1].split("\n    }\n")[0]
        assert "if (this._activeTab === 'xray') this.loadXray();" in update

    def test_the_keyboard_is_let_go_with_the_panel(self):
        core = _source("core.js")
        gone = core.split("    disconnectedCallback() {")[1].split("\n    }\n")[0]
        assert "document.removeEventListener('keydown', this._xrayKeyHandler);" in gone
        assert "this._xrayKeyHandler = null;" in gone

    def test_every_icon_it_uses_is_in_the_table(self):
        table = _source("core.js").split("const _MDI = {")[1].split("\n  };")[0]
        used = set(re.findall(r"(?:_icon|key)\('([a-z-]+)'", _source("xray.js") + _source("xray_sheet.js")))
        used |= set(re.findall(r"\b[a-z]+: \['([a-z-]+)',", _source("xray_sheet.js")))
        used |= set(re.findall(r"button\('[a-z]+', '([a-z-]+)'", _source("xray_sheet.js")))
        assert {"radiology-box-outline", "power-plug-off-outline", "devices", "chevron-left"} <= used
        assert not [icon for icon in used if f"'{icon}':" not in table]


class TestTheHouse:
    @pytest.mark.asyncio
    async def test_what_a_scan_gives_is_drawn(self, tmp_path):
        async with _scanned_house(tmp_path) as house:
            await house.haca.scan()
            view = await _call(house.hass, ws.handle_xray_overview)
        html = _panel(view, "return draw();")
        # The highest floor first, then those without a level, then the rooms without a floor.
        titles = re.sub(r'(<h[34]>)<button class="xray-link" data-xray="[^"]+">', r"\1", html)
        assert re.findall(r"<h3>([^<]*)<", titles) == ["Attic", "Ground", "Garden", "xray.no_floor"]
        assert re.findall(r"<h4>([^<]*?) ?(?:<|$)", titles) == [
            "Loft", "Salon", "Shed", "Nowhere", "xray.no_area", "xray.services"]
        assert _names(html) == [
            "xray.others[1]", "Lamp", "Relay", "xray.others[1]", "Lost", "xray.others[1]", "H.A.C.A"]
        assert "undefined" not in html and "null" not in html and "NaN" not in html
        lamp = re.search(r'<button data-xray="([^"]+)"[^>]*aria-label="(Lamp [^"]*)"', html)
        assert lamp[1] == house.ids["Lamp"]
        assert "recorder.unavailable_badge: 1/2" in lamp[2] and "xray.battery (3%)" in lamp[2]

    def test_without_floors_there_is_no_title(self):
        html = _panel(_view(_area("Salon", _device("Lamp"))), "return draw();")
        assert "<h3>" not in html and _names(html) == ["Lamp"]

    def test_a_room_whose_floor_is_gone_is_still_shown(self):
        html = _panel(_view(_area("Salon", _device("Lamp"), floor="floor:gone"), floors=["Ground"]), "return draw();")
        assert "<h3>xray.no_floor</h3>" in html and _names(html) == ["Lamp"]

    def test_the_services_do_not_hide_the_devices_to_place(self):
        view = _view(unassigned=[_device("Lost"), _device("Weather", service=True, issues=2, severity="low")])
        html, narrowed, chips = _panel(view, """
            const folded = draw();
            return [folded, draw('issues'), panel._xrayFilters()];""")
        devices, services = html.split("<details")
        assert _names(devices) == ["Lost"] and _names(services) == ["Weather"]
        # Folded, it still says what is wrong inside; a filter opens it.
        assert " open>" not in services and 'xray-count low">2<' in services.split("</summary>")[0]
        assert " open>" in narrowed and _names(narrowed) == ["Weather"]
        assert ["no_area", "xray.no_area", 1] in chips

    def test_a_source_that_failed_is_said(self):
        assert "xray.partial[&quot;devices, areas&quot;]" in _panel(
            _view(failed=["devices", "areas"]), "return draw();").replace('"', "&quot;")
        assert "xray.partial" not in _panel(_view(), "return draw();")

    def test_a_name_is_text(self):
        """A device name can come from the network (MQTT, Bluetooth, mDNS)."""
        name = '"><img src=x onerror=alert(1)>'
        html = _panel(_view(_area(name, _device(name), floor=f"floor:{name}"), floors=[name],
                            unassigned=[_device(name)], failed=[name]), "return draw();")
        assert "<img" not in html and html.count("&lt;img") >= 6


class TestTheMarks:
    def test_each_mark_is_drawn_and_said(self):
        html = _panel(_view(_area("Salon", _device(
            "Lamp", disabled=True, issues=3, severity="high", unavailable=1, battery="medium", battery_level=12))), "return draw();")
        pill = html.split("<li>")[1]
        assert ('aria-label="Lamp — xray.issues: 3 (severity.high) · recorder.unavailable_badge: 1/4'
                ' · xray.battery (12%) · xray.disabled"') in pill
        assert 'xray-count high">3<' in pill and "<small>1/4</small>" in pill
        for icon in ("power-plug-off-outline", "battery-alert", "pause-circle-outline"):
            assert f"<svg {icon}>" in pill

    def test_a_device_is_gone_when_nothing_in_it_answers(self):
        html = _panel(_view(_area("Salon", _device("All", unavailable=4), _device("One", unavailable=1),
                                  _device("Empty", entities=0))), "return draw();")
        gone = {name: "gone" in pill.split(">")[1] for pill in html.split("<li")[1:] for name in _names(pill)}
        assert gone == {"All": True, "One": False, "Empty": False}

    def test_a_good_battery_says_its_level_on_its_device_only(self):
        html = _panel(_view(_area("Salon", _device("Lamp"), _device("Door", battery_level=81.6))), "return draw();")
        head, lamp, door = html.split("<li>")
        assert "battery" not in head and "battery" not in lamp
        assert "<svg battery><small>82%</small>" in door and 'xray.battery_level[&quot;82%&quot;]' in door

    def test_a_room_gives_the_level_of_its_weakest_battery(self):
        html = _panel(_view(_area(
            "Salon", _device("A", battery="low", battery_level=20), _device("B", battery="high", battery_level=0),
            _device("C", battery_level=90))), "return draw();")
        assert 'title="xray.battery (0%)"' in html.split("<li>")[0]

    def test_a_room_takes_the_worst_of_its_devices(self):
        html = _panel(_view(_area("Salon", _device("A", issues=2, severity="low"),
                                  _device("B", issues=1, severity="medium"), _device("C"))), "return draw();")
        assert '<div class="xray-room medium"' in html
        assert 'title="xray.issues: 3 (severity.medium)"' in html


class TestNarrowing:
    HOUSE = _view(
        _area("Séjour", _device("Lamp", issues=1, severity="low"), _device("Télévision"), 
              others=_state(battery="low", battery_level=20)),
        _area("Bureau", _device("Printer", unavailable=4, battery_level=100),
              _device("Lamp", issues=1, severity="low")),
        _area("Grenier"),
        unassigned=[_device("Lost", battery="high", battery_level=0)],
    )

    def test_the_filters(self):
        found = _panel(self.HOUSE, "return ['all', 'issues', 'battery', 'no_area'].map(f => draw(f));")
        assert [_names(html) for html in found] == [
            ["Lamp", "Télévision", "xray.others[4]", "Printer", "Lamp", "Lost"],
            ["Lamp", "Printer", "Lamp"],
            ["xray.others[4]", "Printer", "Lost"],
            ["Lost"],
        ]
        # An empty room is part of the house, not of an answer.
        assert ["Grenier" in html for html in found] == [True, False, False, False]

    def test_a_device_in_two_rooms_counts_once(self):
        chips = _panel(self.HOUSE, "return panel._xrayFilters();")
        assert {key: count for key, _label, count in chips} == {"all": 5, "issues": 2, "battery": 3, "no_area": 1}

    @pytest.mark.parametrize(("text", "names"), [
        ("television", ["Télévision"]),
        ("  LAMP ", ["Lamp", "Lamp"]),
        ("sejour", ["Lamp", "Télévision", "xray.others[4]"]),
        ("lost", ["Lost"]),
        ("nowhere", []),
    ])
    def test_the_search(self, text, names):
        html = _panel(self.HOUSE, f"return draw('all', {json.dumps(text)});")
        assert _names(html) == names
        assert ("xray.nothing" in html) is (not names)

    def test_the_search_stays_within_the_filter(self):
        assert _names(_panel(self.HOUSE, "return draw('issues', 'bureau');")) == ["Printer", "Lamp"]


class TestTheRequests:
    def test_a_late_answer_does_not_replace_a_newer_one(self):
        drawn = _panel(_view(), """
            const answers = [];
            panel._hass = { callWS: () => new Promise(resolve => answers.push(resolve)) };
            const view = panel._xrayView, drawn = [];
            panel._renderXray = () => drawn.push(panel._xrayView.last_scan);
            const both = [panel.loadXray(), panel.loadXray()];
            answers[1]({ ...view, last_scan: 'new' });
            answers[0]({ ...view, last_scan: 'old' });
            await Promise.all(both);
            return drawn;""")
        assert drawn == ["new"]

    def test_before_the_first_scan_and_on_an_error(self):
        first, error = _panel(None, """
            panel._hass = { callWS: async () => ({ ready: false }) };
            await panel.loadXray();
            const first = root.innerHTML;
            panel._hass = { callWS: async () => { throw new Error('<b>no</b>'); } };
            await panel.loadXray();
            return [first, root.innerHTML];""")
        assert "xray.run_scan" in first
        assert "misc.error_loading" in error and "<b>" not in error

    def test_the_slash_goes_to_the_search_unless_one_is_typing(self):
        assert _panel(None, """
            globalThis.document = { querySelector: () => null };
            const press = (change = {}, from = { tagName: 'DIV' }) => {
              const before = search.focused;
              panel._xrayKey({ key: '/', composedPath: () => [from], preventDefault() {}, ...change });
              return search.focused > before;
            };
            panel._activeTab = 'issues';
            const elsewhere = press();
            panel._activeTab = 'xray';
            const found = [elsewhere, press(), press({ key: 'a' }), press({ ctrlKey: true }),
              press({}, { tagName: 'INPUT' }), press({}, { tagName: 'TEXTAREA' }), press({}, { isContentEditable: true })];
            globalThis.document = { querySelector: () => ({}) };
            return [...found, press()];
        """) == [False, True, False, False, False, False, False, False]


def _one(key: str, name: str | None = None, **more) -> dict:
    prefix = key.partition(":")[0] if ":" in key else key.partition(".")[0]
    known = ("automation", "script", "scene", "device", "area", "floor", "label", "blueprint", "dashboard")
    return {"id": key, "type": prefix if prefix in known else "entity", "name": name or key, **more}


def _use(key: str, strength: str = "strong", **more) -> dict:
    return _one(key, kind="uses", strength=strength, **more)


def _sheet(node: dict, **parts) -> dict:
    """The answer of the server for one object that has nothing, plus ``parts``."""
    where = {"device": None, "area": None, "floor": None, "labels": []}
    return {
        "node": {**where, **node}, "place": None, "linked": [], "state": _state(),
        "contents": {"areas": [], "devices": [], "entities": []}, "who_uses": [], "reaches": [], "issues": [],
        "impact": {"removed": [], "breaks": [], "goes_on": []}, "sources_failed": [], "sources_excluded": [], **parts,
    }


def _html(found: dict, trail: list | None = None) -> str:
    return _panel(None, f"return panel._xraySheetHtml({json.dumps(found)}, {json.dumps(trail or [])});")


def _section(html: str, name: str) -> str:
    return re.search(rf'data-section="{name}".*?</details>', html, re.S)[0]


class TestTheSheet:
    @pytest.mark.asyncio
    async def test_what_a_scan_gives_is_drawn(self, tmp_path):
        async with _scanned_house(tmp_path) as house:
            index = (await house.haca.scan())["reference_index"]
            found = [await _call(house.hass, ws.handle_xray_node, node=key) for key in (*index.nodes, "others:")]
        sheets = _panel(None, f"return {json.dumps(found)}.map(one => panel._xraySheetHtml(one, []));")
        for one, html in zip(found, sheets, strict=True):
            for wrong in ("undefined", "null", "NaN", "[object"):
                assert wrong not in html, (one["node"]["id"], wrong)
        lamp = sheets[[one["node"]["id"] for one in found].index(house.ids["Lamp"])]
        assert re.findall(r"<h4>([a-z._]+) ", lamp)[:4] == ["xray.used_by", "xray.contents", "xray.issues", "tabs.compliance"]
        assert "Lamp follows the door" in _section(lamp, "breaks")
        assert "Good night" in _section(lamp, "goes_on") and "Good night" not in _section(lamp, "breaks")

    def test_the_users_are_by_type_with_how_sure_and_through_what(self):
        users = _section(_html(_sheet(_one("device:l", "Lamp"), who_uses=[
            _use("automation.a", via=_one("area:s", "Salon"), through=_one("light.l", "Bulb")),
            _use("script.b", "template"), _use("automation.c", missing=True)])), "used_by")
        assert re.findall(r"<h5>.*? ([a-z.]+) <span class=\"xray-number\">(\d)", users) == [
            ("tabs.automations", "2"), ("tabs.scripts", "1")]
        first, second, third = users.split("<li>")[1:]
        assert re.findall(r"→ <svg [a-z-]+> (\w+)<", first) == ["Salon", "Bulb"]
        assert "xray.probable" not in first and "xray.missing" in second and "xray.probable" in third

    def test_nothing_is_said_too(self):
        """That nothing uses an object is an answer; that a lamp uses nothing is none."""
        lamp = _html(_sheet(_one("light.l")))
        assert re.findall(r"<h4>([a-z._]+) <span class=\"xray-number\">0<", lamp) == [
            "xray.used_by", "xray.issues", "xray.breaks"]
        assert "xray.uses" in _html(_sheet(_one("automation.a")))
        # What does not exist can no longer go.
        gone = _html(_sheet(_one("light.l", missing=True)))
        assert "xray.missing" in gone and "xray.breaks" not in gone and "xray.open_ha" not in gone

    def test_the_compliance_remarks_are_apart(self):
        def _issue(number, issue_list):
            return {"entity_id": "light.l", "type": f"t{number}", "ignore_key": str(number), "issue_list": issue_list}
        html = _html(_sheet(_one("light.l"), issues=[
            _issue(1, "entity_issue_list"), _issue(2, "compliance_issue_list"), _issue(3, "compliance_issue_list")]))
        assert re.findall(r'data-section="(issues|compliance)" (open)?.*?xray-number">(\d)', html, re.S) == [
            ("issues", "open", "1"), ("compliance", "", "2")]

    def test_a_long_list_starts_folded_unless_chosen_otherwise(self):
        found = _sheet(_one("area:s"), who_uses=[_use(f"automation.a{n}") for n in range(16)], reaches=[_use("light.l")])
        opened, chosen = _panel(None, f"""
            const found = {json.dumps(found)}, open = () => [...panel._xraySheetHtml(found, [])
              .matchAll(/data-section="([a-z_]+)" open/g)].map(one => one[1]);
            const first = open(); panel._xrayFolds = {{ used_by: true, uses: false }};
            return [first, open()];""")
        assert opened == ["uses"] and chosen == ["used_by"]

    def test_what_is_left_out_of_the_scan_is_said(self):
        html = _html(_sheet(_one("light.l"), sources_failed=["areas"], sources_excluded=["automations", "scripts"]))
        assert 'xray.partial["areas"]' in html.replace("&quot;", '"')
        assert 'xray.excluded["tabs.automations, tabs.scripts"]' in html.replace("&quot;", '"')

    @pytest.mark.parametrize(("node", "expected"), [
        ("device:a b", "/config/devices/device/a%20b"),
        ("area:salon", "/config/areas/area/salon"),
        ("floor:x", "/config/areas"),
        ("label:x", "/config/labels"),
        ("dashboard:dashboard-home", "/dashboard-home"),
        ("blueprint:automation/x.yaml", "/config/blueprint/dashboard"),
        ("automation.a", "/config/automation/edit/a"),
        ("light.l", None),
    ])
    def test_where_it_opens_in_home_assistant(self, node, expected):
        html = _html(_sheet(_one(node)))
        assert (f'href="{expected}"' in html) if expected else ('data-xray-do="more-info"' in html)

    def test_a_name_is_text(self):
        bad = '"><img src=x onerror=alert(1)>'
        one = _one(f"device:{bad}", bad)
        html = _html(_sheet(
            one | {"device": one, "area": one, "floor": one, "labels": [one]},
            contents={"areas": [], "devices": [one | {"state": _state()}], "entities": []},
            who_uses=[{**one, "strength": "strong", "via": one, "through": one}], sources_failed=[bad]))
        assert "<img" not in html and html.count("&lt;img") >= 12

    def test_the_cards_do_not_offer_to_go_where_one_is(self):
        issues = [{"entity_id": "light.l", "type": "x", "severity": "low"},
                  {"entity_id": "file.packages/a.yaml", "type": "x", "severity": "low"}]
        listed, in_sheet = _panel(None, f"""
            const box = {{ querySelectorAll: () => [] }}, issues = {json.dumps(issues)};
            panel._renderCards(box, issues); const listed = box.innerHTML;
            panel._renderCards(box, issues, {{ inXray: true }}); return [listed, box.innerHTML];""")
        # A file is no object of the house.
        assert re.findall(r'class="xray-btn" data-idx="(\d)"', listed) == ["0"]
        assert "xray-btn" not in in_sheet


class TestOpeningAndClosing:
    FOUND = _sheet(_one("light.l", "Lamp"))

    def _run(self, run: str):
        return _panel(_view(), f"""
            const FOUND = {json.dumps(self.FOUND)}; const asked = [];
            globalThis.window = {{ innerWidth: 1400 }};
            panel._hass = {{ callWS: m => new Promise((resolve, reject) => asked.push({{ node: m.node, resolve, reject }})) }};
            {run}""")

    def test_the_last_object_asked_for_is_shown(self):
        assert self._run("""
            const both = [panel._openXraySheet('light.a'), panel._openXraySheet('light.b')];
            asked[1].resolve({ ...FOUND, node: { ...FOUND.node, name: 'B' } });
            asked[0].resolve({ ...FOUND, node: { ...FOUND.node, name: 'A' } });
            await Promise.all(both);
            return [sheet.label, sheet.hidden, split.classList.open, heading.focused];""") == ["B", False, True, 1]

    def test_closed_before_the_answer_it_stays_closed(self):
        assert self._run("""
            const opening = panel._openXraySheet('light.a'); panel._closeXraySheet();
            asked[0].resolve(FOUND); await opening;
            return [sheet.hidden, sheet.innerHTML, split.classList.open, panel._xraySheet];""") == [True, "", False, None]

    def test_a_refresh_takes_neither_the_focus_nor_the_place(self):
        assert self._run("""
            const opening = panel._openXraySheet('light.a'); asked[0].resolve(FOUND); await opening;
            sheet.scrollTop = 120; sheet.innerHTML = 'as it was';
            const again = panel._loadXraySheet(); asked[1].resolve(FOUND); await again;
            const same = [sheet.innerHTML, heading.focused];
            const news = panel._loadXraySheet(); asked[2].resolve({ ...FOUND, state: { ...FOUND.state, issues: 1 } }); await news;
            return [...same, sheet.innerHTML.includes('Lamp'), sheet.scrollTop, heading.focused];""") == [
                "as it was", 1, True, 120, 1]

    def test_an_object_that_is_not_there(self):
        absent, failed = self._run("""
            const first = panel._openXraySheet('<b>x</b>'); asked[0].reject({ code: 'not_found' }); await first;
            const absent = sheet.innerHTML;
            const second = panel._openXraySheet('light.b'); asked[1].reject({ code: 'x', message: '<b>no</b>' }); await second;
            return [absent, sheet.innerHTML];""")
        assert "xray.not_found" in absent and "misc.error_loading" in failed
        assert "<b>" not in absent + failed

    def test_from_an_issue_the_whole_house_is_shown(self):
        assert self._run("""
            const tabs = []; panel.switchTab = tab => tabs.push(tab);
            panel._xrayFilter = 'battery'; search.value = 'x';
            panel._showInXray('automation.a');
            return [tabs, panel._xrayFilter, search.value, panel._xraySheet.key];""") == [["xray"], "all", "", "automation.a"]

    def test_escape_closes_the_sheet_unless_a_window_is_open_or_one_is_typing(self):
        assert self._run("""
            let modal = null; globalThis.document = { querySelector: () => modal };
            panel._activeTab = 'xray';
            const press = (tagName = 'DIV') => {
              panel._xraySheet = { key: 'light.a' };
              panel._xrayKey({ key: 'Escape', composedPath: () => [{ tagName }], preventDefault() {} });
              return panel._xraySheet === null;
            };
            const found = [press(), press('INPUT')]; modal = {}; return [...found, press()];""") == [True, False, False]

    def test_the_way_back(self):
        assert self._run("""
            const went = []; panel._openXraySheet = (key, trail) => { went.push([key, trail]); panel._xraySheet = { key, trail }; };
            const click = dataset => panel._onXraySheetClick({ target: { closest: () => ({ dataset, parentElement: { dataset: {} } }) } });
            panel._xraySheet = { key: 'a', trail: [] };
            click({ xray: 'b' }); click({ xray: 'c' }); click({ xrayDo: 'back' }); click({ xrayDo: 'back' });
            return went;""") == [["b", ["a"]], ["c", ["a", "b"]], ["b", ["a"]], ["a", []]]
