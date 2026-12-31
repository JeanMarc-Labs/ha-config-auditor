"""What the server writes for the user is in the language of the user.

Error messages, the messages of the Compliance tab, the redundancies and the
severities of a report were English for everyone until 1.9.1.
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from custom_components.config_auditor import websocket as ws
from custom_components.config_auditor.compliance_analyzer import ComplianceAnalyzer
from custom_components.config_auditor.recorder_yaml_editor import async_add_entity_to_recorder_exclude
from custom_components.config_auditor.redundancy_analyzer import _NATIVE_PATTERNS
from custom_components.config_auditor.refactoring_assistant import RefactoringAssistant
from custom_components.config_auditor.report_generator import ReportGenerator
from custom_components.config_auditor.translation_utils import error_text, with_text

pytestmark = pytest.mark.usefixtures("server_texts")

FRENCH = json.loads((Path(__file__).parent.parent / "locale" / "fr.json").read_text(encoding="utf-8"))


def test_an_error_carries_its_text_and_keeps_its_english_for_the_log(mock_hass_fr):
    error = with_text(ValueError("x.yaml is outside"), "outside_config", file="x.yaml")
    assert isinstance(error, ValueError) and str(error) == "x.yaml is outside"
    assert error_text(mock_hass_fr, error) == FRENCH["fixes"]["outside_config"].format(file="x.yaml")
    assert error_text(mock_hass_fr, ValueError("disk full")) == "disk full"


def test_a_refusal_is_in_the_language_of_the_user(mock_hass):
    """English house, French user: the panel shows the message as it comes."""
    mock_hass.data["config_auditor"] = {"user_language": "en", "user_languages": {"u1": "fr"}}
    connection = MagicMock(user=SimpleNamespace(id="u1"))
    ws._refuse(mock_hass, connection, {"id": 7}, "no_entry", "not_ready")
    connection.send_error.assert_called_once_with(7, "no_entry", FRENCH["websocket"]["not_ready"])


@pytest.mark.asyncio
async def test_a_correction_that_fails_says_why(mock_hass_fr):
    assistant = RefactoringAssistant(mock_hass_fr)
    texts = FRENCH["fixes"]
    result = await assistant.apply_mode_fix("one", "wild")
    assert result["error"] == texts["invalid_mode"].format(modes="single, restart, queued, parallel")
    result = await assistant.apply_description_fix("automation.gone", "A text")
    assert result["error"] == texts["not_in_yaml"].format(entity_id="automation.gone")


@pytest.mark.asyncio
@pytest.mark.parametrize("written, key, path, code", [
    ("recorder: []\n", "unexpected_key", "recorder", "io_error"),
    ("recorder: !include recorder.yaml\n", "included", "recorder", "include_used"),
    ("recorder:\n  exclude: !include one.yaml\n", "included", "recorder.exclude", "include_used"),
])
async def test_the_recorder_refusal_keeps_its_code(mock_hass_fr, tmp_path, written, key, path, code):
    """The code used to be read in the English sentence."""
    (tmp_path / "configuration.yaml").write_text(written, encoding="utf-8")
    result = await async_add_entity_to_recorder_exclude(mock_hass_fr, "sensor.a")
    assert result["success"] is False and result["code"] == code
    assert result["message"] == FRENCH["recorder_exclude"][key].format(path=path)


def test_a_compliance_message_is_translated_twice(mock_hass_fr):
    """By the server for the reports, by the panel, with the key, for its user."""
    analyzer = ComplianceAnalyzer(mock_hass_fr)
    analyzer._add_issue(
        issue_id="x", issue_type="compliance_area_no_icon", severity="low",
        entity_id="area.salon", message_key="area_no_icon", message_params={"name": "Salon"},
    )
    [found] = analyzer._issues
    texts = FRENCH["panel"]["compliance_messages"]
    assert found["message"] == texts["area_no_icon"].format(name="Salon")
    assert (found["message_key"], found["message_params"]) == ("area_no_icon", {"name": "Salon"})


def test_each_native_pattern_has_its_sentence():
    assert _NATIVE_PATTERNS
    for pattern, _found in _NATIVE_PATTERNS:
        assert FRENCH["redundancy"][f"native_{pattern}"]


@pytest.mark.asyncio
async def test_a_report_speaks_one_language_and_counts_from_one(mock_hass_fr):
    generator = ReportGenerator(mock_hass_fr)
    generator._translations = generator._load_translations("fr")
    issue = {"type": "device_id_in_trigger", "severity": "high", "entity_id": "automation.a", "message": "Un message"}
    path = await generator._generate_markdown_with_timestamp(
        {"health_score": 50}, [issue], [], datetime(2026, 12, 31), "20261231_000000")
    text = Path(path).read_text(encoding="utf-8")
    advice = text[text.index("## 💡"):]
    assert f"1. **{FRENCH['report']['high_priority_device']}**\n2. **{FRENCH['report']['general_weekly_scan']}**" in advice
    assert generator._severity(issue) == FRENCH["panel"]["severity"]["high"]
    for tag in ("[HIGH]", "[POOR]", "[GENERAL]", "HIGH"):
        assert tag not in text
