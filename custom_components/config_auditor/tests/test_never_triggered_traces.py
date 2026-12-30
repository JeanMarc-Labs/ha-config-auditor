"""An automation stopped by its conditions has fired: its traces say so (#74).

Home Assistant sets an automation's ``last_triggered`` only once its conditions
pass and its actions start. A run the conditions stop is traced, with
``script_execution`` set to ``failed_conditions``, and leaves ``last_triggered``
as it was. A storm warning that checks the weather at every start and finds
no storm therefore fires at every start and never gets a ``last_triggered`` —
and HACA, which read that attribute alone, reported it as never triggered.

The check now takes the later of ``last_triggered`` and the newest trace of a
trigger that fired.

    pytest custom_components/config_auditor/tests/test_never_triggered_traces.py -v
"""
from __future__ import annotations

import contextlib
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from custom_components.config_auditor.tests.conftest import MockHass

pytest.importorskip("homeassistant.components.trace.util", reason="the trace helpers are Home Assistant's")

LIST_TRACES = "homeassistant.components.trace.util.async_list_traces"
NOW = datetime.now(timezone.utc)


def _analyzer(hass):
    with patch("custom_components.config_auditor.automation_analyzer.TranslationHelper") as TH:
        TH.return_value.t = lambda key, **kw: key
        TH.return_value.async_load_language = AsyncMock()
        from custom_components.config_auditor.automation_analyzer import AutomationAnalyzer
        return AutomationAnalyzer(hass)


def _trace(item_id: str, start, execution: str = "failed_conditions", **extra) -> dict:
    """A trace as ``async_list_traces`` returns it. A restored one holds ISO strings."""
    return {
        "item_id": item_id,
        "domain": "automation",
        "run_id": "r1",
        "state": "stopped",
        "script_execution": execution,
        "timestamp": {"start": start, "finish": start},
        **extra,
    }


async def _findings(hass, traces=None, *, raises=None) -> dict[str, str]:
    """{entity_id: issue type} from the never-triggered check alone."""
    analyzer = _analyzer(hass)
    mock = AsyncMock(side_effect=raises) if raises else AsyncMock(return_value=traces or [])
    with patch(LIST_TRACES, mock):
        await analyzer._check_never_triggered()
    return {i["entity_id"]: i["type"] for i in analyzer.issues}


def _storm(hass, last_triggered=None, **attrs):
    hass.add_state("automation.storm", "on", {
        "friendly_name": "Storm warning", "id": "storm",
        "last_triggered": last_triggered, **attrs,
    })


class TestTheTracesCount:
    @pytest.mark.asyncio
    async def test_a_run_stopped_by_its_conditions_is_not_never_triggered(self):
        hass = MockHass()
        _storm(hass)
        found = await _findings(hass, [_trace("storm", (NOW - timedelta(hours=2)).isoformat())])
        assert "automation.storm" not in found

    @pytest.mark.asyncio
    async def test_a_live_trace_holds_a_datetime(self):
        hass = MockHass()
        _storm(hass)
        found = await _findings(hass, [_trace("storm", NOW - timedelta(minutes=5))])
        assert "automation.storm" not in found

    @pytest.mark.asyncio
    async def test_without_any_trace_it_is_still_never_triggered(self):
        hass = MockHass()
        _storm(hass)
        assert (await _findings(hass, []))["automation.storm"] == "never_triggered"

    @pytest.mark.asyncio
    async def test_a_trigger_that_did_not_fire_does_not_count(self):
        hass = MockHass()
        _storm(hass)
        traces = [
            _trace("storm", NOW.isoformat(), "not_triggered", not_triggered=True),
            _trace("storm", NOW.isoformat(), "not_triggered"),
        ]
        assert (await _findings(hass, traces))["automation.storm"] == "never_triggered"

    @pytest.mark.asyncio
    async def test_another_automations_trace_does_not_count(self):
        hass = MockHass()
        _storm(hass)
        found = await _findings(hass, [_trace("leak", NOW.isoformat())])
        assert found["automation.storm"] == "never_triggered"

    @pytest.mark.asyncio
    async def test_the_id_is_read_from_the_config_when_the_state_has_none(self):
        hass = MockHass()
        hass.add_state("automation.storm", "on", {"friendly_name": "Storm warning"})
        analyzer = _analyzer(hass)
        analyzer._automation_configs = {"automation.storm": {"id": "storm"}}
        with patch(LIST_TRACES, AsyncMock(return_value=[_trace("storm", NOW.isoformat())])):
            await analyzer._check_never_triggered()
        assert analyzer.issues == []

    @pytest.mark.asyncio
    async def test_an_automation_without_an_id_is_judged_on_last_triggered(self):
        """No id, no trace key: HA files its traces under nothing HACA can match."""
        hass = MockHass()
        hass.add_state("automation.no_id", "on", {"friendly_name": "No id"})
        found = await _findings(hass, [_trace("None", NOW.isoformat())])
        assert found["automation.no_id"] == "never_triggered"

    @pytest.mark.asyncio
    async def test_unreadable_traces_leave_the_check_as_it_was(self):
        hass = MockHass()
        _storm(hass)
        found = await _findings(hass, raises=KeyError("trace"))
        assert found["automation.storm"] == "never_triggered"


class TestTheGhostTier:
    """The 90-day tier reads the same date: when a trigger last fired."""

    @pytest.mark.asyncio
    async def test_a_recent_trace_clears_an_old_last_triggered(self):
        hass = MockHass()
        _storm(hass, (NOW - timedelta(days=400)).isoformat())
        found = await _findings(hass, [_trace("storm", (NOW - timedelta(days=2)).isoformat())])
        assert "automation.storm" not in found

    @pytest.mark.asyncio
    async def test_an_old_trace_alone_makes_a_ghost_not_a_never_triggered(self):
        hass = MockHass()
        _storm(hass)
        analyzer = _analyzer(hass)
        old = _trace("storm", (NOW - timedelta(days=120)).isoformat())
        with patch(LIST_TRACES, AsyncMock(return_value=[old])):
            await analyzer._check_never_triggered()
        [issue] = analyzer.issues
        assert issue["type"] == "ghost_automation"
        assert issue["last_triggered_days_ago"] >= 119

    @pytest.mark.asyncio
    async def test_an_old_last_triggered_without_traces_is_still_a_ghost(self):
        hass = MockHass()
        _storm(hass, (NOW - timedelta(days=200)).isoformat())
        assert (await _findings(hass, []))["automation.storm"] == "ghost_automation"

    @pytest.mark.asyncio
    async def test_the_newest_of_several_traces_wins(self):
        hass = MockHass()
        _storm(hass)
        traces = [
            _trace("storm", (NOW - timedelta(days=300)).isoformat()),
            _trace("storm", (NOW - timedelta(days=1)).isoformat()),
            _trace("storm", (NOW - timedelta(days=150)).isoformat()),
        ]
        assert "automation.storm" not in await _findings(hass, traces)


# ═══════════════════════════════════════════════════════════════════════════
# With Home Assistant's own automation and trace integrations
# ═══════════════════════════════════════════════════════════════════════════

@contextlib.asynccontextmanager
async def _running_hass(tmp_path):
    """A Home Assistant loaded the way its bootstrap loads one, not started yet."""
    from homeassistant import bootstrap, loader
    from homeassistant.config_entries import ConfigEntries
    from homeassistant.core import HomeAssistant

    hass = HomeAssistant(str(tmp_path))
    loader.async_setup(hass)
    hass.config_entries = ConfigEntries(hass, {})
    # The registries, the restored states, the trigger and condition platforms.
    await bootstrap.async_load_base_functionality(hass)
    try:
        yield hass
    finally:
        await hass.async_stop(force=True)


def _create_labels(hass, *label_ids: str) -> set[str]:
    """Create labels: Home Assistant 2026.12 refuses one that does not exist."""
    from homeassistant.helpers import label_registry as lr

    created = {lr.async_get(hass).async_create(label_id).label_id for label_id in label_ids}
    assert created == set(label_ids)
    return created


class TestWithHomeAssistant:
    @pytest.mark.asyncio
    async def test_the_reported_automation(self, tmp_path):
        """#74 as reported: fired at start, stopped by its condition, no last_triggered."""
        from homeassistant.setup import async_setup_component

        async with _running_hass(tmp_path) as hass:
            assert await async_setup_component(hass, "automation", {"automation": [{
                "id": "storm",
                "alias": "Storm warning",
                "triggers": [{"trigger": "homeassistant", "event": "start"}],
                "conditions": [{"condition": "template", "value_template": "{{ false }}"}],
                "actions": [{"event": "haca_test_storm_warning"}],
            }]})
            await hass.async_start()
            await hass.async_block_till_done()

            state = hass.states.get("automation.storm_warning")
            assert state is not None and state.state == "on"
            # Home Assistant's side of the report: it fired, and says it never did.
            assert state.attributes.get("last_triggered") is None

            analyzer = _analyzer(hass)
            fired = await analyzer._last_fired_from_traces()
            assert "storm" in fired, fired

            await analyzer._check_never_triggered()
            assert [i for i in analyzer.issues if i["entity_id"] == "automation.storm_warning"] == []
