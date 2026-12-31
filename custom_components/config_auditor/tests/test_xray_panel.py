"""The X-ray tab: the house room by room, with what is wrong on it.

What the server answers is tested in `test_reference_index.py`. Here the
panel's own code (`www/src/xray.js`) runs in Node on such answers, one of them
from a real scan, and the tests read the HTML it draws.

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
const parts = { '#xray-search': search, '#xray-house': house, '#xray-filters': filters };
const root = { innerHTML: '', querySelector: name => parts[name], querySelectorAll: () => [] };
panel.shadowRoot = { querySelector: name => name === '#xray-root' ? root : parts[name] };
panel._xrayView = view;
const draw = (filter = 'all', text = '') => {
  panel._xrayFilter = filter; search.value = text; panel._renderXrayHouse(root); return house.innerHTML;
};
(async () => new Function('panel', 'draw', 'root', 'search', 'house', 'filters',
  `return (async () => { ${run} })()`)(panel, draw, root, search, house, filters))()
  .then(found => process.stdout.write(JSON.stringify(found)));
"""


def _panel(view: dict | None, run: str):
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is not installed")
    files = [str(SRC / name) for name in ("utils.js", "xray.js")]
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
        assert re.search(r"^\s+xray\.js$", (BASE / "www" / "build.sh").read_text(encoding="utf-8"), re.M)
        bundle = panel_bundle_path().read_text(encoding="utf-8")
        for name in ("async loadXray()", "_renderXrayHouse(root)", 'data-tab="xray"', 'id="xray-root"'):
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
        used = set(re.findall(r"(?:_icon|key)\('([a-z-]+)'", _source("xray.js")))
        assert {"radiology-box-outline", "power-plug-off-outline", "battery-alert"} <= used
        assert not [icon for icon in used if f"'{icon}':" not in table]


class TestTheHouse:
    @pytest.mark.asyncio
    async def test_what_a_scan_gives_is_drawn(self, tmp_path):
        async with _scanned_house(tmp_path) as house:
            await house.haca.scan()
            view = await _call(house.hass, ws.handle_xray_overview)
        html = _panel(view, "return draw();")
        # The highest floor first, then those without a level, then the rooms without a floor.
        assert re.findall(r"<h3>([^<]*)</h3>", html) == ["Attic", "Ground", "Garden", "xray.no_floor"]
        assert re.findall(r"<h4>([^<]*?) ?(?:<|$)", html) == [
            "Loft", "Salon", "Shed", "Nowhere", "xray.no_area", "xray.services"]
        assert _names(html) == [
            "xray.others[1]", "Lamp", "Relay", "xray.others[1]", "Lost", "xray.others[1]", "H.A.C.A"]
        assert "undefined" not in html and "null" not in html and "NaN" not in html
        lamp = re.search(r'<a href="([^"]+)"[^>]*aria-label="(Lamp [^"]*)"', html)
        assert lamp[1] == "/config/devices/device/" + house.ids["Lamp"].partition(":")[2]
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
