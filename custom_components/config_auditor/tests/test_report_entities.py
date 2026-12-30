"""The entity section of the Markdown report lists the issues it announces.

It looked for `unavailable`, a type the analyzer does not emit, and had nothing
for the types without a heading: *Entity Issues (3)*, then an empty section.

    pytest custom_components/config_auditor/tests/test_report_entities.py -v
"""
from __future__ import annotations

import re
import sys
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from custom_components.config_auditor.report_generator import ReportGenerator
from custom_components.config_auditor.tests.test_never_triggered_traces import _running_hass

ANALYZER = Path(__file__).parent.parent / "entity_analyzer.py"


async def _entity_sections(tmp_path, *reports: list[dict]) -> list[str]:
    """The entity section of one report per list of issues."""
    sections = []
    async with _running_hass(tmp_path) as hass:
        generator = ReportGenerator(hass)
        generator._translations = generator._load_translations("en")
        for issues in reports:
            path = await generator._generate_markdown_with_timestamp(
                {"health_score": 90}, [], issues, datetime(2026, 12, 30), "20261230_000000")
            text = Path(path).read_text(encoding="utf-8")
            sections.append(text[text.index("## 📍"):text.index("## 💡")])
    return sections


@pytest.mark.asyncio
async def test_every_type_the_analyzer_emits_is_listed(tmp_path):
    types = sorted(set(re.findall(r'"type": "(\w+)"', ANALYZER.read_text(encoding="utf-8"))))
    assert "unavailable_entity" in types and len(types) > 15
    sections = await _entity_sections(tmp_path, *(
        [{"type": kind, "entity_id": "sensor.a", "message": "What is wrong", "device_id": "d1"}] for kind in types))
    missing = [kind for kind, section in zip(types, sections, strict=True) if "**sensor.a**" not in section]
    assert not missing


@pytest.mark.asyncio
async def test_an_issue_without_a_heading_is_not_put_under_another(tmp_path):
    [section] = await _entity_sections(tmp_path, [
        {"type": "unavailable_entity", "entity_id": "sensor.gone", "message": "No value"},
        {"type": "stale_entity", "entity_id": "sensor.stale", "message": "Has not moved"},
    ])
    assert "**sensor.gone**: No value" in section and "**sensor.stale**: Has not moved" in section
    assert section.index("sensor.stale") < section.index("### ❌ Unavailable (1)") < section.index("sensor.gone")
