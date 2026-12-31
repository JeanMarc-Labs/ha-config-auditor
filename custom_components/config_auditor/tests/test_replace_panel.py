"""The window that replaces a device, and the list of what can be undone.

What the server answers is tested in `test_device_replacement.py`. Here the
panel's own code (`www/src/replace.js`) runs in Node on such answers, some of
them from a real replacement, and the tests read the HTML it draws and the
messages it sends.

    pytest custom_components/config_auditor/tests/test_replace_panel.py -v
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

pytest.importorskip("homeassistant", reason="some answers come from a real replacement")

from custom_components.config_auditor import device_replacement as dp
from custom_components.config_auditor.tests.test_device_replacement import AUTOMATIONS, _house

pytestmark = pytest.mark.usefixtures("server_texts")

SRC = Path(__file__).parent.parent / "www" / "src"

# The texts are their own keys. `answers` is what the server says, in order.
PANEL = """
const fs = require('fs');
const { files, answers, run } = JSON.parse(fs.readFileSync(0, 'utf8'));
const body = files.map(file => fs.readFileSync(file, 'utf8')).join('\\n');
const Panel = new Function('_icon', `return class { ${body} }`)(name => `<svg ${name}>`);
const seen = { sent: [], toasts: [], asked: [], scans: 0, closed: 0 };
Object.assign(globalThis, { window: { innerWidth: 1000 }, confirm: text => { seen.asked.push(text); return true; } });
const part = () => ({ innerHTML: '', scrollTop: 0, focus() {}, querySelectorAll: () => [] });
const parts = { h2: part(), '.replace-body': part(), '.replace-foot': part(), '.replace-devices': part() };
const card = { style: {}, isConnected: true, setAttribute() {}, addEventListener() {},
  querySelector: name => parts[name], _closeModal() { this.isConnected = false; seen.closed++; } };
const list = { ...part(), buttons: [], querySelectorAll() {
  return this.buttons = [...this.innerHTML.matchAll(/data-at="(\\d+)"/g)].map(([, at]) => (
    { dataset: { at }, addEventListener(_name, click) { this.click = click; } })); } };
const panel = new Panel();
Object.assign(panel, {
  _language: 'en',
  t: (key, params) => params ? key + JSON.stringify(Object.values(params)) : key,
  createModal(content) { seen.frame = content; return card; },
  scanAll() { seen.scans++; },
  _showToast(text, kind) { seen.toasts.push([kind, text]); },
  _hass: { async callWS(message) {
    seen.sent.push(message);
    const answer = answers.shift();
    if (answer.closes) card.isConnected = false;
    if (answer.throws) throw answer.throws;
    return answer;
  } },
  shadowRoot: { querySelector: () => list },
});
const all = () => parts['.replace-body'].innerHTML + parts['.replace-foot'].innerHTML;
// Only what is on the screen can be clicked, and not what is greyed out.
const click = (name, value) => {
  const tag = all().match(new RegExp(`<button[^>]*data-${name}="${value}"[^>]*>`))?.[0];
  if (!tag || / disabled/.test(tag)) throw new Error(`cannot click ${name}=${value} in ${all()}`);
  return panel._onReplaceClick(flow, { closest: () => ({ dataset: { [name]: value } }) });
};
const pick = (old, value) => panel._onReplaceInput(flow, { dataset: { old }, value });
let flow;
const open = async () => {
  const draw = panel._askReplaceDevices;
  panel._askReplaceDevices = function (one) { flow = one; return draw.call(this, one); };
  await panel._openReplace('old', 'Kitchen <b>');
};
const scope = { panel, seen, card, parts, list, all, click, pick, open, flow: () => flow };
(async () => new Function(...Object.keys(scope), `return (async () => { ${run} })()`)(...Object.values(scope)))()
  .then(found => process.stdout.write(JSON.stringify(found)));
"""


def _run(answers: list[dict], run: str):
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is not installed")
    files = [str(SRC / name) for name in ("utils.js", "replace.js")]
    done = subprocess.run(
        [node, "-e", PANEL], input=json.dumps({"files": files, "answers": answers, "run": run}),
        capture_output=True, text=True, encoding="utf-8", timeout=30, check=False)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def _device(name: str, **more) -> dict:
    return {"id": name.lower(), "name": name, "area": None, "model": "", "added": None, "used": None,
            "unavailable": False, **more}


def _named(entity_id: str) -> dict:
    return {"entity_id": entity_id, "name": entity_id.split(".")[1].title()}


def _shown(pairs=(), alone=(), free=(), **more) -> dict:
    """The answer of a preview. `pairs`: old, new, confidence, candidates."""
    return {
        "success": True, "dry_run": True, "token": "t1", "can_apply": True,
        "old": {"id": "old", "name": "Kitchen"}, "new": {"id": "new", "name": "New"},
        "pairs": [{"old": _named(old), "new": _named(new), "confidence": sure, "old_becomes": f"{old}_old",
                   "candidates": candidates} for old, new, sure, candidates in pairs],
        "unpaired_old": [{**_named(one), "used_by": users, "candidates": []} for one, users in alone],
        "unpaired_new": [_named(one) for one in free],
        "files": [], "stores": [], "helpers": [], "device": {}, "history": [], "paused": [], "left": [],
        "refused": [], **more,
    }


FOUND = {"success": True, "old": {"id": "old", "name": "Kitchen"}, "devices": [_device("New"), _device("Other")]}
PROBES = _shown(
    pairs=[("sensor.a", "sensor.x", "sure", ["sensor.x", "sensor.y"]),
           ("sensor.b", "sensor.y", "likely", ["sensor.y", "sensor.x"])],
    alone=[("sensor.c", [{"id": "automation.z", "type": "automation", "name": "Zed <i>"}])],
    free=["sensor.w", "light.w"])


def _picked(html: str) -> dict[str, str]:
    """Each row of the table → the entity chosen in it."""
    return {
        old: (re.search(r'value="([^"]*)" selected', options) or ["", ""])[1]
        for old, options in re.findall(r'<select data-old="([^"]+)".*?>(.*?)</select>', html, re.S)
    }


class TestWhichDevice:
    def test_what_is_known_of_each_is_said(self):
        html = _run([{**FOUND, "devices": [
            _device("New <b>", area="Hall", model="Globex B2", added="2026-12-30T10:00:00+00:00", used=False),
            _device("Busy", used=True), _device("Dead", used=None, unavailable=True),
        ]}], "await open(); return all();")
        new, busy, dead = re.findall(r'<button type="button" class="replace-device".*?</button>', html, re.S)
        assert "New &lt;b&gt;" in new and "replace.unused" in new
        assert "Hall · Globex B2 · replace.added[&quot;12/30/2026&quot;]" in new
        # Unknown is not unused.
        assert "replace.unused" not in busy + dead
        assert "recorder.unavailable_badge" in dead and "recorder.unavailable_badge" not in new + busy

    def test_the_search_keeps_every_word(self):
        found = _run([{**FOUND, "devices": [_device("Lamp", area="Hall"), _device("Lamp 2", area="Attic")]}], """
            await open();
            const names = {};
            for (const value of ['lamp', 'ATTIC lamp', 'cellar']) {
              panel._onReplaceInput(flow(), { dataset: {}, type: 'search', value });
              names[value] = parts['.replace-devices'].innerHTML;
            }
            return names;""")
        names = {text: re.findall(r"<b>([^<]*)</b>", html) for text, html in found.items()}
        assert names == {"lamp": ["Lamp", "Lamp 2"], "ATTIC lamp": ["Lamp 2"], "cellar": []}
        assert "xray.nothing" in found["cellar"]

    def test_a_refusal_is_shown_and_one_can_go_back(self):
        found = _run([FOUND, {"success": False, "error": "No <way>"}, {"throws": {"message": "gone"}}], """
            await open(); await click('device', 'new');
            const refused = all();
            await click('do', 'devices');
            const back = all();
            await click('device', 'other');
            return [refused, back, all(), parts.h2.innerHTML];""")
        refused, back, lost, title = found
        assert "No &lt;way&gt;" in refused and 'role="alert"' in refused
        assert 'data-device="new"' in back and "gone" in lost
        assert title == "Kitchen &lt;b&gt; <svg chevron-right> Other"


class TestWhichEntity:
    def test_the_table_starts_with_what_is_proposed(self):
        html = _run([FOUND, PROBES], "await open(); await click('device', 'new'); return all();")
        assert _picked(html) == {"sensor.a": "sensor.x", "sensor.b": "sensor.y", "sensor.c": ""}
        rows = html.split('<li class="replace-row">')[1:]
        assert ["replace.check" in row for row in rows] == [False, True, False]
        assert "Zed &lt;i&gt;" in rows[2] and "xray.used_by" not in rows[0] + rows[1]
        # The likeliest first, and never one of another domain.
        assert re.findall(r'<option value="([^"]*)"', rows[1]) == ["", "sensor.y", "sensor.x", "sensor.w"]
        assert "light.w" in html.split("replace.new_only")[1] and "undefined" not in html

    def test_an_entity_serves_once(self):
        """Picked in a second row, the two rows exchange theirs; what was there is seen."""
        found = _run([FOUND, PROBES], """
            await open(); await click('device', 'new');
            const steps = [];
            for (const [old, value] of [['sensor.a', 'sensor.y'], ['sensor.c', 'sensor.y'], ['sensor.b', '']]) {
              pick(old, value); steps.push(all());
            }
            return steps;""")
        assert [_picked(html) for html in found] == [
            {"sensor.a": "sensor.y", "sensor.b": "sensor.x", "sensor.c": ""},
            {"sensor.a": "", "sensor.b": "sensor.x", "sensor.c": "sensor.y"},
            {"sensor.a": "", "sensor.b": "", "sensor.c": "sensor.y"},
        ]
        # Chosen by the user, it is no longer a guess to be checked.
        assert "replace.check" not in found[0]

    def test_a_device_without_entities_goes_straight_to_the_preview(self):
        found = _run([FOUND, _shown(), _shown()], """
            await open(); await click('device', 'new');
            return [all(), seen.sent];""")
        assert "replace.preview" in found[0] and 'data-do="devices"' in found[0]
        assert found[1][-1]["pairs"] == {}


class TestThePreview:
    def test_it_is_of_the_table_on_the_screen_and_so_is_what_is_applied(self):
        done = {**PROBES, "dry_run": False, "replacement_id": "20261231_101500", "message": "Done <1>"}
        found = _run([FOUND, PROBES, {**PROBES, "token": "t2"}, done], """
            await open(); await click('device', 'new');
            pick('sensor.a', '');
            await click('do', 'preview');
            await click('do', 'apply');
            return { ...seen, html: all() };""")
        pairs = {"sensor.a": None, "sensor.b": "sensor.y", "sensor.c": None}
        devices = {"type": "haca/replace_device", "old_device": "old", "new_device": "new"}
        assert found["sent"] == [
            {"type": "haca/replace_candidates", "old_device": "old"}, devices, {**devices, "pairs": pairs},
            {**devices, "pairs": pairs, "dry_run": False, "token": "t2"}]
        assert "Done &lt;1&gt;" in found["html"] and "/config/devices/device/old" in found["html"]
        assert "replace.old_stays" in found["html"] and found["scans"] == 1

    def test_everything_the_server_says_is_shown(self):
        shown = _shown(
            pairs=[("light.a", "light.x", "sure", [])],
            alone=[("sensor.c", [{"id": "automation.z", "type": "automation", "name": "Zed"}]), ("sensor.d", [])],
            files=[{"path": "automations.yaml", "domain": "automation", "entries": [{"name": "Hall", "changes": []}],
                    "diff": "--- a\n+++ a\n@@ -1 +1 @@\n-old: <x>\n+new: 1\n same"}],
            stores=[{"kind": "dashboard", "key": None, "title": "Home", "diff": "--- a\n+++ a\n@@ -1 +1 @@\n+b"}],
            helpers=[{"entry_id": "h", "title": "Mean", "domain": "min_max"}],
            paused=[{"entity_id": "automation.p", "name": "Night"}],
            left=[{"where": "groups.yaml:3", "reason": "replace_by_hand", "text": "groups.yaml:3 names light.x"},
                  {"where": "Hall", "reason": "replace_unpaired", "text": "Action 2: kept"}],
            refused=[{"where": "Bad (automations.yaml)", "error": "no <key>"}], can_apply=False)
        html = _run([FOUND, shown, shown], """
            await open(); await click('device', 'new'); await click('do', 'preview'); return all();""")
        assert "undefined" not in html and "null" not in html
        assert "no &lt;key&gt;" in html.split("replace.preview")[0]
        assert re.search(r'data-do="apply"[^>]* disabled', html)
        changes, rest = html.split("modals.changes_identified")[1].split("replace.paused")
        paused, left = rest.split("modals.left_unchanged")
        for text in ("light.a_old", "automations.yaml", "Hall", "Home", "Mean"):
            assert text in changes
        assert '<span class="removed">-old: &lt;x&gt;</span>\n<span class="added">+new: 1</span>' in changes
        assert "+++" not in changes and "Night" in paused
        # The place is said once, and an entity nothing uses is not worth a line.
        assert left.count("groups.yaml:3") == 1 and "<b>Hall</b>: Action 2: kept" in left
        assert "Zed" in left and "Sensor" not in left and "<b>D</b>" not in left

    def test_a_refusal_when_applying_leads_back_to_a_new_preview(self):
        found = _run([FOUND, PROBES, PROBES, {"success": False, "error": "changed"}, {**PROBES, "token": "t3"}], """
            await open(); await click('device', 'new'); await click('do', 'preview'); await click('do', 'apply');
            const refused = all();
            await click('do', 'preview');
            return [refused, flow().shown.token, seen];""")
        assert "changed" in found[0] and found[1] == "t3"
        assert found[2]["scans"] == 0 and found[2]["toasts"] == []


class TestDoneAndUndone:
    DONE = {**PROBES, "dry_run": False, "replacement_id": "r1", "message": "Done"}
    APPLY = "await open(); await click('device', 'new'); await click('do', 'preview'); await click('do', 'apply');"

    @pytest.mark.parametrize("answer, toast", [
        (DONE, ["success", "Done"]), ({"success": False, "error": "No"}, ["error", "No"])])
    def test_a_window_closed_meanwhile_does_not_hide_the_result(self, answer, toast):
        found = _run([FOUND, PROBES, PROBES, {**answer, "closes": True}], self.APPLY + "return seen;")
        assert found["toasts"] == [toast]

    def test_it_is_undone_from_the_window(self):
        found = _run([FOUND, PROBES, PROBES, self.DONE, {"success": True, "message": "Back"}],
                     self.APPLY + "await click('do', 'undo'); return { ...seen, html: all() };")
        assert found["asked"] == ['replace.undo_confirm["Kitchen <b>","New"]']
        assert found["sent"][-1] == {"type": "haca/undo_replace_device", "replacement_id": "r1"}
        assert "Back" in found["html"] and 'data-do="undo"' not in found["html"] and found["scans"] == 2

    def test_an_undo_that_is_refused_comes_back_to_the_result(self):
        html = _run([FOUND, PROBES, PROBES, self.DONE, {"success": False, "error": "edited"}],
                    self.APPLY + "await click('do', 'undo'); const refused = all(); await click('do', 'done');"
                                 "return [refused, all()];")
        assert "edited" in html[0] and "Done" in html[1] and 'data-do="undo"' in html[1]

    def test_the_list_of_the_backups_tab(self):
        one = {"id": "r1", "old": "Kitchen <b>", "new": "Bulb", "date": "2026-12-31T10:15:00+01:00"}
        found = _run([{"replacements": [one, {**one, "id": "r2"}]}, {"success": True, "message": "Back"},
                      {"replacements": []}], """
            await panel._loadReplacements();
            const html = list.innerHTML;
            await list.buttons[1].click();
            await new Promise(resolve => setTimeout(resolve));
            return { ...seen, html, after: list.innerHTML };""")
        assert "Kitchen &lt;b&gt;" in found["html"] and found["html"].count("replace.undo") == 2
        assert found["sent"][1] == {"type": "haca/undo_replace_device", "replacement_id": "r2"}
        assert found["toasts"] == [["success", "Back"]] and found["scans"] == 1
        # Nothing to undo, nothing to see.
        assert found["after"] == ""

    @pytest.mark.asyncio
    async def test_from_the_first_step_to_the_last_on_a_real_replacement(self, tmp_path):
        async with _house(tmp_path, automations=AUTOMATIONS) as house:
            devices = house.hass, house.old.id, house.new.id
            answers = [
                await dp.async_candidates(house.hass, house.old.id), await dp.async_replace(*devices),
                await dp.async_replace(*devices), await dp.async_replace(*devices, dry_run=False),
            ]
            answers.append(await dp.async_undo(house.hass, answers[-1]["replacement_id"]))
        found = _run(json.loads(json.dumps(answers)), f"""
            const steps = [];
            await open(); steps.push(all());
            await click('device', '{house.new.id}'); steps.push(all());
            await click('do', 'preview'); steps.push(all());
            await click('do', 'apply'); steps.push(all());
            await click('do', 'undo'); steps.push(all());
            return steps;""")
        choose, table, preview, done, undone = found
        assert "Bulb 7" in choose
        assert _picked(table) == {
            "light.kitchen": "light.bulb_7", "sensor.kitchen_temperature": "sensor.bulb_7_warmth"}
        assert "Hall light, Already on the new one" in preview and "Home" in preview
        assert "Bulb 7 has taken the place of Kitchen." in done
        assert "Kitchen is back in its place" in undone
        for html in found:
            assert "undefined" not in html and "null" not in html and "NaN" not in html


class TestTheWayIn:
    def test_the_button_is_on_the_sheet_of_a_device(self):
        sheet = (SRC / "xray_sheet.js").read_text(encoding="utf-8")
        assert "node.type === 'device' && !node.missing" in sheet and 'data-xray-do="replace"' in sheet
        # `device:` is how the X-ray names a node, not part of the id.
        assert "this._openReplace(key.slice('device:'.length), this._xraySheet.found.node.name);" in sheet

    def test_the_backups_tab_has_the_list(self):
        core = (SRC / "core.js").read_text(encoding="utf-8")
        assert '<div id="replacements-list"></div>' in core
        assert "this._loadReplacements();" in core.split("async loadBackups() {")[1][:200]
