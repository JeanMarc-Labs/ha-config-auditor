"""The scan of the entities that change too often, on a real recorder database.

    pytest custom_components/config_auditor/tests/test_noisy_entities.py -v
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from custom_components.config_auditor.performance_analyzer import PerformanceAnalyzer
from custom_components.config_auditor.tests.test_never_triggered_traces import _running_hass


async def _noisy(hass) -> list[str]:
    analyzer = PerformanceAnalyzer(hass)
    await analyzer._detect_noisy_entities_from_db()
    return sorted(i["entity_id"] for i in analyzer.issues if i["type"] == "noisy_entity")


@pytest.mark.asyncio
async def test_the_database_is_read_by_the_recorder(tmp_path, caplog):
    """In the recorder's own threads, which keep their connection. Home
    Assistant logs a warning about any other, and opens one for each scan."""
    from homeassistant.helpers.recorder import async_initialize_recorder, get_instance
    from homeassistant.setup import async_setup_component

    async with _running_hass(tmp_path) as hass:
        async_initialize_recorder(hass)
        assert await async_setup_component(
            hass, "recorder", {"recorder": {"db_url": f"sqlite:///{(tmp_path / 'r.db').as_posix()}"}})
        await hass.async_start()

        async def change(entity_id: str, times: int) -> None:
            for value in range(times):
                hass.states.async_set(entity_id, str(value))
            await hass.async_block_till_done()
            await get_instance(hass).async_block_till_done()

        await change("sensor.chatty", 250)
        await change("sensor.quiet", 5)
        assert await _noisy(hass) == ["sensor.chatty"]

        # The connection is kept from one scan to the next: what it reads is not.
        await change("sensor.quiet", 250)
        assert await _noisy(hass) == ["sensor.chatty", "sensor.quiet"]

    assert "without the database executor" not in caplog.text
