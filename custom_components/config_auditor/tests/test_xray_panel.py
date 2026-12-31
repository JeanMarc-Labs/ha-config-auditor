"""The X-ray tab: the house room by room, drawn or as a list, with what is wrong
on it, and the sheet of one object. And the map, which opens the same sheet.

What the server answers is tested in `test_reference_index.py`. Here the
panel's own code (`www/src/xray.js`, `xray_list.js`, `xray_sheet.js`,
`dep_graph.js`) runs in Node on such answers, some of them from a real scan, and
the tests read the HTML it draws.

    pytest custom_components/config_auditor/tests/test_xray_panel.py -v
"""
from __future__ import annotations

import csv
import hashlib
import io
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
  '.xray-sheet': sheet, '.xray-split': split };
// The lines of the list, read from the HTML: a line is in the last one before it of a lower level.
// The same ones until it is drawn again.
const lines = () => {
  if (lines.html === house.innerHTML) return lines.found;
  const found = lines.found = [];
  lines.html = house.innerHTML;
  for (const [, level, open, path, key] of house.innerHTML.matchAll(
    /aria-level="(\\d)" (?:aria-expanded="(\\w+)")?\\s*data-path="([^"]*)"[^>]*>\\s*<div class="xray-row" (?:data-xray="([^"]*)")?/g)) {
    const row = { dataset: { xray: key }, scrollIntoView() {} };
    const parent = found.findLast(one => one.level < level);
    const line = { level, dataset: { path }, tabIndex: -1, parentElement: { closest: () => parent },
      getAttribute: () => open ?? null, hasAttribute: () => open !== undefined, focus() { panel.at = path; },
      closest: () => line, querySelector: name => name === '.xray-row' ? row : found.find(one => one.parent === line) };
    found.push(Object.assign(line, { parent }));
  }
  return found;
};
const root = { innerHTML: '', querySelector: name => parts[name],
  querySelectorAll: name => name.includes('treeitem') ? lines() : [] };
panel.shadowRoot = { querySelector: name => name === '#xray-root' ? root : parts[name] };
const stored = {};
Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: {
  getItem: name => stored[name] ?? null, setItem: (name, value) => { stored[name] = value; } } });
panel._xrayView = view;
const draw = (filter = 'all', text = '') => {
  panel._xrayFilter = filter; search.value = text; panel._renderXrayHouse(root); return house.innerHTML;
};
const scope = { panel, draw, root, search, house, filters, sheet, heading, split, lines, parts, stored };
(async () => new Function(...Object.keys(scope), `return (async () => { ${run} })()`)(...Object.values(scope)))()
  .then(found => process.stdout.write(JSON.stringify(found)));
"""


def _panel(view: dict | None, run: str):
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is not installed")
    files = [str(SRC / name) for name in (
        "utils.js", "xray.js", "xray_list.js", "xray_sheet.js", "dep_graph.js", "issues.js", "ignores.js", "score.js")]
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
        for name in ("xray", "xray_list", "xray_sheet", "dep_graph"):
            assert re.search(rf"^\s+{name}\.js$", build, re.M), name
        bundle = panel_bundle_path().read_text(encoding="utf-8")
        for name in ("async loadXray()", "_renderXrayHouse(root)", "_onXrayTreeKey(root, event)", "async _loadXraySheet()",
                     "async loadGraph()", 'data-tab="xray"', 'id="xray-root"', 'id="graph-root"', 'class="xray-btn"'):
            assert name in bundle, f"{name} is not in the bundle — run www/build.sh"

    def test_it_is_read_at_each_opening_and_after_each_scan(self):
        core = _source("core.js")
        switch = core.split("    switchTab(tabName) {")[1].split("\n    }\n")[0]
        assert "if (tabName === 'xray') this.loadXray();" in switch
        assert "if (tabName === 'carte') this.loadGraph();" in switch
        update = core.split("    updateUI(data) {")[1].split("\n    }\n")[0]
        assert "if (this._activeTab === 'xray') this.loadXray();" in update
        assert "if (this._activeTab === 'carte') this.loadGraph();" in update

    def test_the_keyboard_is_let_go_with_the_panel(self):
        core = _source("core.js")
        gone = core.split("    disconnectedCallback() {")[1].split("\n    }\n")[0]
        assert "document.removeEventListener('keydown', this._xrayKeyHandler);" in gone
        assert "this._xrayKeyHandler = null;" in gone

    def test_every_icon_of_the_panel_is_in_the_table(self):
        """A name that is not in it is drawn as an empty square, without a word."""
        core = _source("core.js")
        head, rest = core.split("const _MDI = {")
        table, rest = rest.split("\n  };", 1)
        known = set(re.findall(r"^\s+'([a-z0-9-]+)':", table, re.M))
        used = {}
        for path in SRC.glob("*.js"):
            source = head + rest if path.name == "core.js" else path.read_text(encoding="utf-8")
            # `_icon(open ? 'a' : 'b', 16)`, and the names given to it by a variable.
            names = [name for first in re.findall(r"\b_icon\(([^,)]*)", source) for name in re.findall(r"['\"]([a-z0-9-]+)['\"]", first)]
            names += re.findall(r"['\"]mdi:([a-z0-9-]+)['\"]", source)
            names += re.findall(r"\bicon: '([a-z0-9-]+)'", source)
            if path.name == "xray.js":
                names += re.findall(r"\bkey\('([a-z-]+)'", source)
            if path.name == "xray_sheet.js":
                names += re.findall(r"\b[a-z]+: \['([a-z-]+)',", source)
                names += re.findall(r"button\('[a-z]+', '([a-z-]+)'", source)
            for name in names:
                used.setdefault(name, set()).add(path.name)
        assert {"radiology-box-outline", "battery-alert", "battery", "devices", "chevron-left", "home-outline",
                "tag-multiple", "scissors-cutting", "chevron-down", "cancel"} <= set(used)
        # The cards of the dashboard H.A.C.A can create are drawn by Home Assistant, which has them all.
        cards = {"battery-alert-variant-outline", "form-textbox", "palette-outline", "script-text-outline", "shield-check"}
        assert {name: files for name, files in used.items() if name not in known} == {name: {"core.js"} for name in cards}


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

    def test_the_house_and_the_map_have_the_same_object_open(self):
        """Each tab has a sheet of its own; closed in one, it is not left open in the other."""
        assert self._run("""
            const other = { innerHTML: '', hidden: true, setAttribute() {}, querySelector: name => name === 'h3' ? heading : null };
            const map = { querySelector: name => name === '.xray-sheet' ? other : split };
            const plain = panel.shadowRoot.querySelector;
            panel.shadowRoot.querySelector = name => name === '#graph-root' ? map : plain(name);
            panel._markGraphNode = () => {};
            panel._activeTab = 'carte';
            const opening = panel._openXraySheet('light.a'); asked[0].resolve(FOUND); await opening;
            const found = [[other.hidden, sheet.hidden]];
            panel._activeTab = 'xray';
            const there = panel._loadXraySheet(); asked[1].resolve(FOUND); await there;
            found.push([other.hidden, sheet.hidden]);
            panel._closeXraySheet();
            panel._activeTab = 'carte';
            await panel._loadXraySheet();
            return [...found, [other.hidden, sheet.hidden], asked.length];""") == [
                [False, True], [False, False], [True, True], 2]


class TestTheList:
    HOUSE = _view(
        _area("Salon", _device("Lamp", issues=2, severity="high"), _device("Relay"), floor="floor:Ground"),
        _area("Shed", _device("Mower", battery="low", battery_level=9)),
        floors=["Ground"],
        unassigned=[_device("Lost"), _device("Weather", service=True)],
    )
    START = """
        panel._xrayShape = 'list';
        const asked = [];
        panel._hass = { callWS: m => new Promise((resolve, reject) => asked.push({ node: m.node, resolve, reject })) };
        const bulb = { id: 'light.bulb', name: 'Bulb', state: { entities: 1, issues: 1, severity: 'high', unavailable: 0,
          battery: null, battery_level: null } };
        const holds = (...entities) => ({ contents: { entities } });
        const later = () => new Promise(done => setTimeout(done));
        const names = () => [...house.innerHTML.matchAll(/xray-row-name">([^<]*)</g)].map(one => one[1]);
        const went = []; panel._openXraySheet = key => went.push(key);
        const line = path => lines().find(one => one.dataset.path === path);
        const press = key => panel._onXrayTreeKey(root, { key, target: line(panel.at), preventDefault() {} });
        const click = (path, fold = false) => panel._onXrayTreeClick(root, { target: {
          closest: name => name === '.xray-fold' ? fold : line(path) } });
    """

    def _run(self, run: str, view: dict | None = None):
        return _panel(view or self.HOUSE, self.START + run)

    def test_the_floors_are_open_and_the_rooms_are_not(self):
        html = self._run("return draw();")
        assert re.findall(r'aria-level="(\d)" (?:aria-expanded="(\w+)")?\s*data-path="([^"]*)" aria-label="([^"]*)"', html) == [
            ("1", "true", "floor:Ground", "Ground — xray.issues: 2 (severity.high)"),
            ("2", "false", "area:Salon", "Salon — xray.issues: 2 (severity.high)"),
            ("1", "true", "no_floor", "xray.no_floor — xray.battery (9%)"),
            ("2", "false", "area:Shed", "Shed — xray.battery (9%)"),
            ("1", "false", "no_area", "xray.no_area"),
            ("1", "false", "services", "xray.services"),
        ]
        assert "xray-pill" not in html and 'role="tree"' in html

    def test_without_floors_the_rooms_come_first(self):
        assert re.findall(r'aria-level="(\d)"', self._run("return draw();", _view(_area("A"), _area("B")))) == ["1", "1"]

    def test_the_filters_and_the_search_open_the_rooms(self):
        assert self._run("""
            const found = []; for (const args of [['issues'], ['battery'], ['no_area'], ['all', 'mow'], ['all', 'zzz']]) {
              draw(...args); found.push(names());
            }
            return [...found, house.innerHTML.includes('xray.nothing'), house.innerHTML.includes('role="tree"')];""") == [
            ["Ground", "Salon", "Lamp"], ["xray.no_floor", "Shed", "Mower"],
            ["xray.no_area", "Lost", "xray.services", "Weather"],
            ["xray.no_floor", "Shed", "Mower"], [], True, False]

    def test_the_entities_of_a_device_are_asked_for_when_it_opens(self):
        assert self._run("""
            draw('issues');
            const path = 'area:Salon/device:Lamp';
            click(path, true);
            const found = [asked.map(one => one.node), house.innerHTML.includes('misc.loading')];
            asked[0].resolve(holds(bulb)); await later();
            found.push(names(), house.innerHTML.includes('<code class="xray-id">light.bulb</code>'));
            // The house read again: what is on screen stays until the new answer.
            panel._forgetXrayInside(); draw('issues');
            found.push(names().length, asked.length);
            asked[1].resolve(holds()); await later();
            return [...found, names(), line(path).hasAttribute()];""") == [
            ["device:Lamp"], True, ["Ground", "Salon", "Lamp", "Bulb"], True, 4, 2, ["Ground", "Salon", "Lamp"], False]

    def test_an_answer_from_before_the_scan_is_left_out(self):
        assert self._run("""
            draw('issues'); click('area:Salon/device:Lamp', true);
            panel._forgetXrayInside(); draw('issues');
            asked[1].resolve(holds({ ...bulb, name: 'New' })); await later();
            asked[0].resolve(holds({ ...bulb, name: 'Old' })); await later();
            return names();""") == ["Ground", "Salon", "Lamp", "New"]

    def test_an_error_is_said_and_a_device_that_is_gone_holds_nothing(self):
        html, gone = self._run("""
            draw('issues'); click('area:Salon/device:Lamp', true);
            asked[0].reject({ message: '<b>no</b>' }); await later();
            const html = house.innerHTML;
            panel._forgetXrayInside(); draw('issues'); asked[1].reject({ code: 'not_found' }); await later();
            return [html, house.innerHTML];""")
        assert "misc.error_loading" in html and "<b>" not in html
        assert "misc.error_loading" not in gone and "misc.loading" not in gone

    def test_the_arrows_go_through_it(self):
        assert self._run("""
            draw(); panel.at = 'floor:Ground';
            const found = [];
            const go = keys => { for (const key of keys) press(key); found.push(panel.at); };
            go(['ArrowUp']);                             // already at the top
            go(['ArrowRight']);                          // open: goes in
            go(['ArrowRight', 'ArrowRight']);            // opens the room, then goes in
            go(['ArrowDown']);
            go(['ArrowLeft']);                           // back to the room
            go(['ArrowLeft', 'ArrowDown']);              // closed: the next line is no longer in it
            go(['End']); go(['Home']);
            return found;""") == [
            "floor:Ground", "area:Salon", "area:Salon/device:Lamp", "area:Salon/device:Relay", "area:Salon", "no_floor",
            "services", "floor:Ground"]

    def test_the_place_is_kept_when_the_list_is_drawn_again(self):
        assert self._run("""
            draw(); panel.at = 'area:Shed'; press('ArrowRight'); press('ArrowRight');
            const place = lines().filter(one => one.tabIndex === 0);
            panel.at = null; draw(); panel._placeXrayTab(root);
            return [panel._xrayAt, panel.at];""") == ["area:Shed/device:Mower", None]

    def test_only_one_line_is_reached_with_tab(self):
        assert self._run("""
            draw(); const at = [];
            const reached = () => lines().filter(one => one.tabIndex === 0).map(one => one.dataset.path);
            panel._placeXrayTab(root); at.push(reached());
            panel._focusXrayItem(root, 'area:Shed'); at.push(reached());
            return at;""") == [["floor:Ground"], ["area:Shed"]]

    def test_enter_opens_the_sheet_or_what_has_none(self):
        assert self._run("""
            draw(); panel.at = 'area:Salon'; press('Enter');
            panel.at = 'no_area'; press('Enter');
            panel.at = 'no_area/device:Lost'; press(' ');
            panel.at = 'no_floor'; press('Enter');
            const other = [];
            panel._onXrayTreeKey(root, { key: 'ArrowDown', ctrlKey: true, target: line('area:Salon'), preventDefault: () => other.push(1) });
            panel._onXrayTreeKey(root, { key: 'a', target: line('area:Salon'), preventDefault: () => other.push(1) });
            return [went, names(), other];""") == [
            ["area:Salon", "device:Lost"], ["Ground", "Salon", "xray.no_floor", "xray.no_area", "Lost", "xray.services"], []]

    def test_a_click_anywhere_on_a_line_opens_it_with_its_sheet(self):
        """The arrow alone folds without a sheet, and closing a line opens none."""
        assert self._run("""
            draw(); const found = [], look = (...how) => { click(...how); found.push([names().length, went.splice(0)]); };
            look('area:Salon'); look('area:Salon'); look('area:Salon', true); look('area:Salon', true); look('services');
            look('area:Shed'); look('area:Shed/device:Mower'); asked[0].resolve(holds(bulb)); await later();
            look('area:Shed/device:Mower/light.bulb'); look('area:Shed/device:Mower');
            return found;""") == [
            [8, ["area:Salon"]], [6, []], [8, []], [6, []], [7, []],
            [8, ["area:Shed"]], [8, ["device:Mower"]], [9, ["light.bulb"]], [8, []]]

    def test_an_issue_opens_the_lines_that_lead_to_its_object(self):
        assert self._run("""
            draw(); click('floor:Ground', true); const closed = names();
            panel._revealInXrayTree(root, 'area:Salon'); const room = names();
            panel._revealInXrayTree(root, 'device:Lamp'); const device = names();
            panel._revealInXrayTree(root, 'device:Weather'); panel._revealInXrayTree(root, 'device:nowhere');
            return [closed.length, room.includes('Salon'), device.includes('Lamp'), names().includes('Weather')];""") == [
            5, True, True, True]

    def test_the_object_opened_is_marked_or_where_it_is(self):
        """An entity has a line in the list; in the house, only its device is there."""
        assert self._run("""
            const marked = (...ids) => {
              const all = ids.map(id => ({ dataset: { xray: id }, on: [], classList: { toggle(name, on) { if (on) this.of.on.push(name); } },
                setAttribute() {}, removeAttribute() {} }));
              all.forEach(one => { one.classList.of = one; });
              root.querySelectorAll = () => all;
              panel._markXrayLinks(root);
              return all.map(one => one.on.join());
            };
            panel._xraySheet = { key: 'light.bulb', found: { place: 'device:Lamp', linked: ['device:Relay'] } };
            return [marked('device:Lamp', 'light.bulb', 'device:Relay'), marked('device:Lamp', 'device:Relay')];""") == [
            ["", "current", "linked"], ["current", "linked"]]

    def test_the_view_chosen_is_remembered(self):
        assert _panel(self.HOUSE, """
            const found = [panel._xrayIsList()];
            panel._setXrayShape(root, 'list'); found.push(panel._xrayIsList(), stored.haca_xray_view, lines().length > 0);
            panel._xrayShape = undefined; found.push(panel._xrayIsList());
            // A browser that keeps nothing (private window) shows the house.
            panel._xrayShape = undefined;
            Object.defineProperty(globalThis, 'localStorage', { get() { throw new Error('refused'); } });
            return [...found, panel._xrayIsList()];""") == [False, True, "list", True, True, False]

    def test_a_name_is_text(self):
        bad = '"><img src=x onerror=alert(1)>'
        view = _view(_area(bad, _device(bad), floor=f"floor:{bad}"), floors=[bad], unassigned=[_device(bad)])
        html = self._run("""
            panel._xrayInside = () => [{ ...bulb, id: panel._xrayView.areas[0].name, name: panel._xrayView.areas[0].name }];
            return draw('all', 'img');""", view)
        assert "<img" not in html and html.count("&lt;img") >= 8

    @pytest.mark.asyncio
    async def test_what_a_scan_gives_is_drawn(self, tmp_path):
        async with _scanned_house(tmp_path) as house:
            await house.haca.scan()
            view = await _call(house.hass, ws.handle_xray_overview)
            inside = {one["id"]: await _call(house.hass, ws.handle_xray_node, node=one["id"])
                      for place in [*view["areas"], view["unassigned"]]
                      for one in [*place["devices"], {"id": f"others:{place.get('id', '')}"}]}
        first, html = self._run(f"""
            const inside = {json.dumps(inside)};
            panel._hass = {{ callWS: async m => inside[m.node] }};
            const everything = () => {{ for (const one of lines()) if (one.getAttribute() === 'false') click(one.dataset.path, true); }};
            draw(); const first = names(); everything(); everything(); everything(); await later(); return [first, house.innerHTML];""", view)
        assert first[0] == "Attic" and "xray.services" in first
        for wrong in ("undefined", "null", "NaN", "[object", "misc.error"):
            assert wrong not in html
        assert set(re.findall(r'<code class="xray-id">([^<]+)<', html)) >= {"light.lamp"} or "xray-id" in html


def _map(*nodes: dict, links=(), **more) -> dict:
    return {"ready": True, "last_scan": "now", "sources_failed": [], "sources_excluded": [],
            "nodes": [{"issues": 0, "severity": None, **node} for node in nodes],
            "links": [dict(zip(("source", "target", "kind"), link, strict=True)) for link in links], **more}


class TestTheMap:
    MAP = _map(
        _one("automation.night", "Night", issues=2, severity="high"), _one("script.b", "Bell"),
        _one("light.l", "Lamp"), _one("light.all", "All", type="group"), _one("device:d", "Wall"), _one("scene.alone", "Alone"),
        links=[("automation.night", "light.l", "uses"), ("automation.night", "script.b", "calls"),
               ("light.l", "device:d", "member_of"), ("script.b", "light.all", "uses")])

    def _run(self, run: str, answer: dict | None = None):
        return _panel(None, f"""
            const MAP = {json.dumps(answer or self.MAP)}, drawn = [], said = [];
            const part = () => ({{ style: {{}}, hidden: true, textContent: '', value: 'all' }});
            for (const name of ['#graph-partial', '#graph-partial-text', '#graph-empty', '#graph-empty-text',
              '#dep-graph-svg', '#graph-type-filter']) parts[name] = part();
            const plain = panel.shadowRoot.querySelector;
            panel.shadowRoot.querySelector = name => name === '#graph-root' ? root : plain(name);
            panel._activeTab = 'carte';
            panel._loadD3 = async () => ({{}});
            panel._drawD3Graph = () => drawn.push(panel._graphShown().nodes.map(node => node.id));
            panel._loadXraySheet = async () => {{}};
            panel._hass = {{ callWS: async () => MAP }};
            const text = () => [parts['#graph-empty-text'].textContent, parts['#dep-graph-svg'].style.display];
            const files = []; panel._downloadText = (...file) => files.push(file);
            panel._fileDate = () => '2026-12-31';
            {run}""")

    def test_its_frames_do_not_go_through_all_the_styles(self):
        """`box-sizing: inherit` on what D3 moves took the graph from 60 frames a second to 5."""
        assert "#dep-graph-svg *, #dep-graph-svg *::before, #dep-graph-svg *::after { box-sizing: border-box; }" in _source("core.js")

    def test_it_is_drawn_once_as_long_as_nothing_changes(self):
        assert self._run("""
            await panel.loadGraph(); await panel.loadGraph(); MAP.last_scan = 'later'; await panel.loadGraph();
            const same = drawn.length; MAP.nodes[2].issues = 1; await panel.loadGraph();
            return [same, drawn.length, ...text()];""") == [1, 2, "", "block"]

    def test_a_group_is_an_entity_and_each_knows_its_links(self):
        assert self._run("""
            return panel._graphPrepare(MAP).nodes.map(node => [node.id, node.type, node.degree]);""") == [
            ["automation.night", "automation", 2], ["script.b", "script", 2], ["light.l", "entity", 2],
            ["light.all", "entity", 1], ["device:d", "device", 1], ["scene.alone", "scene", 0]]

    @pytest.mark.parametrize(("kind", "issues", "nodes", "links"), [
        ("all", False, ["automation.night", "script.b", "light.l", "light.all", "device:d", "scene.alone"], 4),
        ("automation", False, ["automation.night", "script.b", "light.l"], 2),
        ("entity", False, ["automation.night", "script.b", "light.l", "light.all", "device:d"], 4),
        ("scene", False, ["scene.alone"], 0),
        ("blueprint", False, [], 0),
        ("all", True, ["automation.night", "script.b", "light.l"], 2),
        ("device", True, [], 0),
    ])
    def test_a_filter_keeps_what_the_object_is_linked_to(self, kind, issues, nodes, links):
        assert self._run(f"""
            panel._graphView = panel._graphPrepare(MAP); parts['#graph-type-filter'].value = {json.dumps(kind)};
            panel._graphIssuesOnly = {json.dumps(issues)};
            const shown = panel._graphShown(); return [shown.nodes.map(node => node.id), shown.links.length];""") == [nodes, links]

    def test_all_of_it_fits_in_the_view(self):
        assert self._run("""
            const at = (...places) => panel._graphFrame(places.map(([x, y]) => ({ x, y })), 800, 400);
            return [at([0, 0], [1600, 100]), at([-100, -400], [100, 400]), at([5, 7]), at([0, 0], [1e6, 0])];""") == [
            {"x": 800, "y": 50, "scale": 0.5}, {"x": 0, "y": 0, "scale": 0.5}, {"x": 5, "y": 7, "scale": 1},
            {"x": 500000, "y": 0, "scale": 0.05}]

    @pytest.mark.parametrize(("answer", "text"), [
        ({"ready": False}, "misc.run_scan_graph"),
        (_map(), "xray.nothing"),
        (_map(sources_excluded=["automations", "scripts"]), 'xray.excluded["tabs.automations, tabs.scripts"]'),
    ])
    def test_without_anything_to_draw_it_says_why(self, answer, text):
        # And D3 is not even asked for.
        assert self._run("""
            panel._loadD3 = async () => { throw new Error('asked for'); };
            await panel.loadGraph(); return [...text(), drawn];""", answer) == [text, "none", []]

    def test_an_error_is_said_and_the_next_opening_draws(self):
        assert self._run("""
            panel._loadD3 = async () => { throw new Error('no file'); };
            await panel.loadGraph(); const failed = text();
            panel._loadD3 = async () => ({}); await panel.loadGraph();
            return [...failed, ...text(), drawn.length];""") == ['misc.error_loading["no file"]', "none", "", "block", 1]

    def test_a_source_that_failed_is_said(self):
        assert self._run("""
            await panel.loadGraph(); const partial = parts['#graph-partial'];
            const found = [partial.hidden, parts['#graph-partial-text'].textContent];
            MAP.sources_failed = []; await panel.loadGraph(); return [...found, partial.hidden];""",
            {**self.MAP, "sources_failed": ["scenes", "devices"]}) == [False, 'xray.partial["scenes, devices"]', True]

    def test_a_late_answer_does_not_replace_a_newer_one(self):
        assert self._run("""
            const answers = []; panel._hass = { callWS: () => new Promise(resolve => answers.push(resolve)) };
            const both = [panel.loadGraph(), panel.loadGraph()];
            answers[1](MAP); answers[0]({ ...MAP, nodes: MAP.nodes.slice(0, 1), links: [] });
            await Promise.all(both);
            panel._activeTab = 'xray'; // left before the answer: nothing to draw on
            const last = panel.loadGraph(); answers[2]({ ...MAP, nodes: [] }); await last;
            return [drawn.length, drawn[0].length, ...text()];""") == [1, 6, "", "block"]

    def test_the_whole_graph_as_a_table(self):
        """All of it, whatever the filters. A formula stays a text."""
        [content, name, kind] = self._run("""
            panel._graphIssuesOnly = true; MAP.nodes[2].name = '=HYPERLINK("http://x","é")';
            await panel.loadGraph(); panel._graphExportCSV(); return files[0];""")
        assert (name, kind) == ("haca-relations-2026-12-31.csv", "text/csv")
        assert content.startswith("\ufeff")
        rows = list(csv.reader(io.StringIO(content[1:])))
        assert rows[0] == ["source_id", "source_label", "source_type", "relationship", "target_id", "target_label", "target_type"]
        assert rows[1] == ["automation.night", "Night", "automation", "uses", "light.l", "'=HYPERLINK(\"http://x\",\"é\")", "entity"]
        assert len(rows) == 5

    def test_the_whole_graph_as_a_report(self):
        [content, name, _kind] = self._run("""
            MAP.nodes[2].name = 'Lamp [x](http://x)\\nnext';
            await panel.loadGraph(); panel._graphExportMD(); return files[0];""")
        assert name == "haca-report-2026-12-31.md"
        assert re.findall(r"^## (.*)$", content, re.M) == [
            "tabs.automations (1)", "tabs.scripts (1)", "tabs.scenes (1)", "filter_type.device (1)", "tabs.entities (2)"]
        assert "### Night\n`automation.night` · ⚠️ xray.issues: 2\n\n**→ xray.uses**\n" in content
        assert "- Lamp \\[x\\](http://x) next  `light.l`" in content
        assert "### Alone\n`scene.alone`\n\n*graph.orphan*" in content
        assert "undefined" not in content and "null" not in content

    def test_nothing_is_exported_before_the_graph(self):
        assert self._run("panel._graphExportCSV(); panel._graphExportMD(); panel._graphExportSVG(); return files;") == []

    def test_the_links_of_one_object(self):
        found = _sheet(_one("light.l", "Lampe d'été"), who_uses=[
            _use("automation.a", name="+1", via=_one("area:s", "Salon"), through=_one("light.b", "Bulb")),
            _use("script.b", "template")], reaches=[_use("light.c")])
        (table, table_name, _), (report, report_name, _) = self._run(f"""
            panel._xraySheet = {{ key: 'light.l', trail: [], found: {json.dumps(found)} }};
            panel._exportXraySheet('csv'); panel._exportXraySheet('md'); return files;""")
        assert (table_name, report_name) == ("haca-relations-Lampe_d_été.csv", "haca-Lampe_d_été.md")
        assert list(csv.reader(io.StringIO(table[1:]))) == [
            ["entity_id", "label", "type", "relationship", "direction", "strength", "via", "through"],
            ["automation.a", "'+1", "automation", "uses", "used_by", "strong", "Salon", "Bulb"],
            ["script.b", "script.b", "script", "uses", "used_by", "template", "", ""],
            ["light.c", "light.c", "entity", "uses", "uses", "strong", "", ""]]
        assert "- +1  `automation.a` — Salon · Bulb" in report and "`script.b` — xray.probable" in report
        assert "## ← xray.used_by (2)" in report and "## → xray.uses (1)" in report

    def test_the_sheet_offers_them_only_when_there_are_links(self):
        assert "data-xray-do=\"csv\"" not in _html(_sheet(_one("light.l")))
        html = _html(_sheet(_one("light.l"), who_uses=[_use("automation.a")]))
        assert "data-xray-do=\"csv\"" in html and "data-xray-do=\"md\"" in html

    @pytest.mark.asyncio
    async def test_what_a_scan_gives_is_drawn(self, tmp_path):
        async with _scanned_house(tmp_path) as house:
            await house.haca.scan()
            view = await _call(house.hass, ws.handle_xray_graph)
        ids, files = self._run("""
            await panel.loadGraph(); panel._graphExportCSV(); panel._graphExportMD(); return [drawn[0], files];""", view)
        assert ids == [node["id"] for node in view["nodes"]] and "automation.good_night" in ids
        for content, *_ in files:
            assert "undefined" not in content and "null" not in content


class TestD3:
    """The map works without the Internet: the parts of D3 it needs come with H.A.C.A."""

    FILE = next((BASE / "www").glob("haca-d3.*.js"))

    def test_there_is_one_file_named_after_its_content(self):
        """The browser keeps it for ever: another content needs another name."""
        [file] = (BASE / "www").glob("haca-d3.*.js")
        assert file.name == f"haca-d3.{hashlib.sha256(file.read_bytes()).hexdigest()[:8]}.js"
        assert f"'/config_auditor_static/{file.name}'" in _source("dep_graph.js")

    def test_the_licences_come_with_it(self):
        text = self.FILE.read_text(encoding="utf-8")
        assert "Copyright 2010-2026 Mike Bostock" in text and "Copyright 2001 Robert Penner" in text

    def test_it_has_all_that_the_map_calls(self):
        node = shutil.which("node")
        if node is None:
            pytest.skip("Node is not installed")
        used = sorted(set(re.findall(r"(?<![\w-])d3\.([a-z]\w+)", _source("dep_graph.js"))))
        assert {"forceSimulation", "zoom", "drag", "select"} <= set(used)
        run = """
            const fs = require('fs');
            const { file, used } = JSON.parse(fs.readFileSync(0, 'utf8'));
            const page = { setTimeout, clearTimeout, setInterval, clearInterval }; // as a page: no require()
            require('vm').runInNewContext(fs.readFileSync(file, 'utf8'), page);
            const { d3 } = page;
            const nodes = [{ id: 'a' }, { id: 'b' }];
            const simulation = d3.forceSimulation(nodes).force('link', d3.forceLink([{ source: 'a', target: 'b' }]).id(d => d.id))
              .force('charge', d3.forceManyBody()).force('center', d3.forceCenter(100, 100)).force('collide', d3.forceCollide(5)).stop();
            simulation.tick(50);
            process.stdout.write(JSON.stringify({
              absent: used.filter(name => typeof d3[name] !== 'function' && name !== 'zoomIdentity'),
              placed: nodes.every(one => Number.isFinite(one.x) && Number.isFinite(one.y)),
              moves: typeof d3.select.prototype === 'object' && typeof d3.selection.prototype.transition === 'function',
            }));"""
        done = subprocess.run([node, "-e", run], input=json.dumps({"file": str(self.FILE), "used": used}),
                              capture_output=True, text=True, encoding="utf-8", timeout=30, check=False)
        assert done.returncode == 0, done.stderr
        assert json.loads(done.stdout) == {"absent": [], "placed": True, "moves": True}

    def test_the_panel_reads_nothing_on_the_internet(self):
        """An address may be shown, or be the name of a format; none is loaded."""
        for path in [*SRC.glob("*.js"), *(BASE / "www").glob("haca-*card.js")]:
            source = path.read_text(encoding="utf-8")
            assert not re.search(r"(?:\bsrc|\bhref)\s*=\s*['\"`]https?://(?!www\.w3\.org)[^'\"`]*\.(?:js|css|woff2?)", source), path.name
            assert not re.search(r"(?:import|fetch)\s*\(\s*['\"`]https?://|@import|cdn\.|unpkg|jsdelivr|googleapis", source), path.name

    def test_a_file_that_did_not_come_is_asked_for_again(self):
        assert _panel(None, """
            const added = []; globalThis.window = {};
            globalThis.document = { createElement: () => ({}), head: { appendChild: one => added.push(one) } };
            const first = panel._loadD3().catch(() => 'failed'); added[0].onerror();
            const found = [await first];
            const both = [panel._loadD3(), panel._loadD3()];
            window.d3 = { forceSimulation: 1 }; added[1].onload(); await Promise.all(both);
            await panel._loadD3();
            return [...found, added.length, added[1].src.startsWith('/config_auditor_static/haca-d3.')];""") == ["failed", 2, True]
