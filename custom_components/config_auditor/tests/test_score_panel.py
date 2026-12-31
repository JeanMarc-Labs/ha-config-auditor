"""The score in the panel: "Where to start", the gains, the explained history.

The figures are tested where they are computed (`test_health_score.py`,
`test_score_history.py`). These tests hold the panel's sources to what they
rely on, and its texts to the engine they describe.

    pytest custom_components/config_auditor/tests/test_score_panel.py -v
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from custom_components.config_auditor.health_score import (
    MISSING_ENTITY_CEILING,
    SECRET_CEILING,
    apply_score,
    object_of,
)
from custom_components.config_auditor.tests.conftest import panel_bundle_path

BASE = Path(__file__).parent.parent
SRC = BASE / "www" / "src"
LANGUAGES = sorted((BASE / "locale").glob("*.json"))


def _source(name: str) -> str:
    return (SRC / name).read_text(encoding="utf-8")


def test_the_bundle_has_the_module():
    assert re.search(r"^\s+score\.js$", (BASE / "www" / "build.sh").read_text(encoding="utf-8"), re.M)
    bundle = panel_bundle_path().read_text(encoding="utf-8")
    for name in ("_renderStartHere(lines)", "_showObject(object)", "_sameScoreModel(a, b)", 'id="start-here"',
                 "_renderObjects(container, objects, issues)", "_renderCards(container, issues, ", 'id="issue-view"'):
        assert name in bundle, f"{name} is not in the bundle — run www/build.sh"


def test_the_panel_groups_the_issues_as_the_server_does():
    """A line says "3 issues": the list it opens must hold those three."""
    [fields] = re.findall(r"_objectOf\(issue\) \{\s+return (.+?);", _source("score.js"))
    order = re.findall(r"issue\.(\w+)", fields)
    issue = {"entity_id": "light.x", "alias": "Lamp", "haca_id": "HACA-1"}
    while order:
        assert object_of(issue) == issue[order[0]]
        del issue[order.pop(0)]
    assert not issue and object_of(issue) == ""


def test_a_line_has_the_fields_the_panel_reads():
    data = {"automation_issue_list": [{"entity_id": "automation.a", "type": "t", "severity": "high"}]}
    apply_score(data, total_entities=50)
    block = _source("score.js").split("_renderStartHere(lines) {")[1].split("\n  }\n")[0]
    read = set(re.findall(r"line\.(\w+)", block)) | set(re.findall(r"lines\[[^]]+\]\.(\w+)", block))
    assert read == {"score_gain", "alias", "object", "types", "issue_count"}
    assert read <= set(data["top_gains"][0])


def test_the_list_by_object_takes_the_gains_and_their_order_from_the_server():
    """Added up in the browser, they would fall short, and another order would
    contradict "Where to start"."""
    source = _source("score.js")
    order = source.split("  _objectsOf(issues) {")[1].split("\n  }\n")[0]
    lines = source.split("  _renderObjects(container, objects, issues) {")[1].split("\n  }\n")[0]
    assert "new Map((this._lastData?.object_gains || [])" in order and "sort(" not in order
    assert "new Map(this._lastData?.object_gains || [])" in lines
    assert "_gainPill(gains.get(object))" in lines


def test_both_views_show_the_same_cards():
    """The fix, ignore and explain buttons find their issue in the element that
    holds the card."""
    issues = _source("issues.js")
    assert issues.count('class="issue-item ${') == 1
    cards = issues.split("  _renderCards(container, issues, { inXray = false } = {}) {")[1].split("\n  }\n")[0]
    assert "container._renderedIssues = issues;" in cards
    for button in ("fix-btn", "ignore-btn", "explain-btn", "open-entity-btn"):
        assert f"querySelectorAll('.{button}')" in cards, button
    assert "this._renderCards(body, own)" in _source("score.js")


def test_the_switch_is_by_category_until_changed():
    source = _source("score.js")
    assert "this._view === 'object' ? 'object' : 'category'" in source
    core = _source("core.js")
    assert re.findall(r'data-view="(\w+)"', core) == ["category", "object"]
    # The Issues / Scores switches look the same, and show another panel.
    assert "querySelectorAll('.segment-btn[data-seg]')" in core


def test_the_history_reads_what_the_comparison_sends():
    """It used to read `top_issues`, which no snapshot ever filled."""
    source = _source("history.js")
    assert not re.search(r"new_issues\b|resolved_issues|top_issues", source.replace("diff_new_issues", ""))
    for field in ("added", "removed", "added_count", "removed_count", "ignored_count", "score_gain"):
        assert re.search(rf"\.{field}\b", source), field


def test_the_change_in_the_table_follows_the_page():
    """`paged` starts at 0 on every page: page 2 compared with page 1's rows."""
    assert "reversed[offset + i + 1]" in _source("history.js")
    assert "reversed[i + 1]" not in _source("history.js")


@pytest.mark.parametrize("path", LANGUAGES, ids=lambda p: p.stem)
def test_the_help_gives_the_ceilings_of_the_engine(path):
    score = json.loads(path.read_text(encoding="utf-8"))["panel"]["score"]
    figures = [n for n in re.findall(r"\d+", score["help_critical"]) if n != "100"]
    assert figures == [f"{SECRET_CEILING * 100:.0f}", f"{MISSING_ENTITY_CEILING * 100:.0f}"]
    assert "{n}" in score["points"]
    # Written inside title="…": a straight quote would end the attribute.
    assert not [key for key in ("gain_title", "help_title") if '"' in score[key]]
