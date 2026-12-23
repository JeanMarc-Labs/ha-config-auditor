"""What the history says about the score: its model, and why it moved.

Each snapshot carries the model its score was computed with, so an update of
the formula is not taken for a fall of the configuration, and the issues that
appeared and went since the previous scan.

    pytest custom_components/config_auditor/tests/test_score_history.py -v
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from custom_components.config_auditor import websocket as ws
from custom_components.config_auditor.health_score import SCORE_MODEL
from custom_components.config_auditor.history_manager import MAX_DIFF_ISSUES, HistoryManager
from custom_components.config_auditor.tests.conftest import MockHass
from custom_components.config_auditor.tests.test_issue_ignores import _call, _haca, _key


def _issue(key: str, entity_id: str = "automation.a", issue_type: str = "unknown_service") -> dict:
    return {
        "ignore_key": key, "haca_id": f"HACA-AUTO-{key}", "type": issue_type,
        "entity_id": entity_id, "message": "a text the history does not keep", "severity": "high",
    }


def _scan(*issues: dict, score: int = 90, ignored: tuple = ()) -> dict:
    return {"health_score": score, "total_issues": len(issues), "issues": list(issues), "ignored_issues": list(ignored)}


def _manager(stored: dict | None = None) -> HistoryManager:
    """A `HistoryManager` whose storage is a dict; what it saves is in `.saved`."""
    manager = HistoryManager(MockHass())
    manager._store = SimpleNamespace(
        async_load=AsyncMock(return_value=stored or {"snapshots": []}),
        async_save=AsyncMock(), async_delay_save=MagicMock(),
    )
    manager._translator = MagicMock(async_load_language=AsyncMock())
    manager._notify_regression = AsyncMock()
    return manager


def _old_snapshot(score: int, **fields) -> dict:
    """A snapshot from yesterday, as 1.8 wrote it unless told otherwise."""
    ts = datetime.now(timezone.utc) - timedelta(days=1)
    return {"ts": ts.isoformat(), "date": ts.strftime("%Y-%m-%d"), "score": score, "total": 3, **fields}


class TestTheModel:
    @pytest.mark.asyncio
    async def test_the_update_is_not_a_regression(self):
        """90 yesterday with the old formula, 60 today: the formula moved."""
        manager = _manager({"snapshots": [_old_snapshot(90)]})
        await manager.async_save_scan(_scan(score=60))
        latest = (await manager.async_get_history())[-1]
        assert latest["score_model"] == SCORE_MODEL
        assert latest["delta_score"] is None
        manager._notify_regression.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_a_fall_within_one_model_still_is(self):
        manager = _manager({"snapshots": [_old_snapshot(95), _old_snapshot(90, score_model=SCORE_MODEL)]})
        await manager.async_save_scan(_scan(score=60))
        assert (await manager.async_get_history())[-1]["delta_score"] == -30
        drop, reference, current, _entry = manager._notify_regression.await_args.args
        assert (drop, reference, current) == (30, 90, 60)


class TestTheDifference:
    @pytest.mark.asyncio
    async def test_what_came_and_what_went(self):
        manager = _manager()
        await manager.async_save_scan(_scan(_issue("1"), _issue("2")))
        await manager.async_save_scan(_scan(_issue("2"), _issue("3", "light.x", "zombie_entity")))
        latest = (await manager.async_get_history())[-1]
        assert latest["added"] == [{"haca_id": "HACA-AUTO-3", "type": "zombie_entity", "entity_id": "light.x"}]
        assert latest["removed"] == [{"haca_id": "HACA-AUTO-1", "type": "unknown_service", "entity_id": "automation.a"}]
        assert (latest["added_count"], latest["removed_count"]) == (1, 1)

    @pytest.mark.asyncio
    async def test_the_first_scan_does_not_know(self):
        """After the update, nothing to compare with: not "500 new issues"."""
        manager = _manager({"snapshots": [_old_snapshot(90)]})
        await manager.async_save_scan(_scan(_issue("1")))
        assert "added" not in (await manager.async_get_history())[-1]
        await manager.async_save_scan(_scan(_issue("1")))
        latest = (await manager.async_get_history())[-1]
        assert (latest["added"], latest["removed"]) == ([], [])

    @pytest.mark.asyncio
    async def test_a_restart_in_between_changes_nothing(self):
        manager = _manager()
        await manager.async_save_scan(_scan(_issue("1"), _issue("2")))
        stored = json.loads(json.dumps(manager._data_to_save()))

        manager = _manager(stored)
        await manager.async_save_scan(_scan(_issue("2")))
        latest = (await manager.async_get_history())[-1]
        assert [i["haca_id"] for i in latest["removed"]] == ["HACA-AUTO-1"]
        assert latest["added"] == []

    @pytest.mark.asyncio
    async def test_a_renamed_automation_is_neither_new_nor_solved(self):
        manager = _manager()
        await manager.async_save_scan(_scan(_issue("1", "automation.old")))
        await manager.async_save_scan(_scan({**_issue("1", "automation.new"), "haca_id": "HACA-AUTO-other"}))
        latest = (await manager.async_get_history())[-1]
        assert (latest["added"], latest["removed"]) == ([], [])

    @pytest.mark.asyncio
    async def test_an_ignored_issue_is_not_a_solved_one(self):
        manager = _manager()
        await manager.async_save_scan(_scan(_issue("1"), _issue("2")))
        await manager.async_save_scan(_scan(ignored=(_issue("1"),)))
        latest = (await manager.async_get_history())[-1]
        assert [(i["haca_id"], i.get("ignored")) for i in latest["removed"]] == [
            ("HACA-AUTO-1", True), ("HACA-AUTO-2", None),
        ]

    @pytest.mark.asyncio
    async def test_a_large_difference_is_cut_and_counted(self):
        """Fifty on each side: the snapshots are kept for a year."""
        manager = _manager()
        await manager.async_save_scan(_scan(*(_issue(f"a{n}") for n in range(120))))
        await manager.async_save_scan(_scan(*(_issue(f"b{n}") for n in range(70))))
        latest = (await manager.async_get_history())[-1]
        assert (len(latest["added"]), len(latest["removed"])) == (MAX_DIFF_ISSUES, MAX_DIFF_ISSUES)
        assert (latest["added_count"], latest["removed_count"]) == (70, 120)

    @pytest.mark.asyncio
    async def test_a_storage_written_by_hand_does_not_stop_the_scan(self):
        manager = _manager({"snapshots": [], "last_issues": ["not", "a", "dict"]})
        await manager.async_save_scan(_scan(_issue("1")))
        assert len(await manager.async_get_history()) == 1


class TestInHomeAssistant:
    """The whole way, from a real configuration to what the panel receives."""

    @pytest.mark.asyncio
    async def test_from_the_scan_to_the_panel(self, tmp_path):
        async with _haca(tmp_path) as haca:
            await haca.scan()
            data = await haca.scan()
            answer = await _call(haca.hass, ws.handle_get_data)
            assert answer["score_model"] == SCORE_MODEL
            assert answer["top_gains"] == data["top_gains"] != []
            assert answer["top_gains"][0]["score_gain"] > 0
            for issue in answer["automation_issue_list"]:
                assert (issue["score_gain"] > 0) == (issue["type"] not in ("no_description", "no_alias"))

            key = _key(data, "light.nope_one")
            await _call(haca.hass, ws.handle_ignore_issue, ignore_key=key)
            # At the click already, before any scan.
            assert haca.coordinator.data["ignored_issues"][0]["score_gain"] == 0
            assert key not in [gain["ignore_key"] for gain in haca.coordinator.data["top_gains"]]
            await haca.scan()

            history = (await _call(haca.hass, ws.handle_get_history))["history"]
            assert [s["score_model"] for s in history] == [SCORE_MODEL] * 3
            assert (history[1]["added_count"], history[1]["removed_count"]) == (0, 0)
            assert (history[2]["added_count"], history[2]["removed_count"]) == (0, 1)
            # The names only with the scan the user opens.
            assert "removed" not in history[2]
            diff = await _call(haca.hass, ws.handle_get_history_diff, ts=history[2]["ts"])
            [gone] = diff["target"]["removed"]
            assert (gone["type"], gone["ignored"]) == ("unknown_service", True)
