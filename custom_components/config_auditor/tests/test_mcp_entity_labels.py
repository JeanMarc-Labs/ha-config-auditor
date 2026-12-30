"""The MCP tool that puts labels on entities, on Home Assistant's own registries.

It failed for any label that did not exist yet, which it is meant to create.

    pytest custom_components/config_auditor/tests/test_mcp_entity_labels.py -v
"""
from __future__ import annotations

import contextlib
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from homeassistant.helpers import entity_registry as er, label_registry as lr

from custom_components.config_auditor.mcp_server.tools_registry import _tool_ha_manage_entity_labels
from custom_components.config_auditor.tests.test_never_triggered_traces import _running_hass


@contextlib.asynccontextmanager
async def _lamp(tmp_path):
    """One lamp, and one label: *Pool pump*, whose ID is `pool_pump`."""
    async with _running_hass(tmp_path) as hass:
        entities, labels = er.async_get(hass), lr.async_get(hass)
        entities.async_get_or_create("light", "test", "lamp", suggested_object_id="lamp")
        assert labels.async_create("Pool pump").label_id == "pool_pump"

        async def call(**params) -> dict:
            return await _tool_ha_manage_entity_labels(hass, {"entity_ids": ["light.lamp"], **params})

        yield SimpleNamespace(
            call=call,
            on_lamp=lambda: entities.async_get("light.lamp").labels,
            existing=lambda: {label.label_id: label.name for label in labels.async_list_labels()},
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["add", "replace"])
async def test_a_missing_label_is_created(tmp_path, action):
    async with _lamp(tmp_path) as lamp:
        result = await lamp.call(action=action, labels=["To review"])
        assert result.get("success"), result
        # The ID Home Assistant gave it, not the name it was asked for by.
        assert result["labels"] == ["to_review"] and result["updated"] == ["light.lamp"]
        assert lamp.on_lamp() == {"to_review"}
        assert lamp.existing() == {"pool_pump": "Pool pump", "to_review": "To review"}


@pytest.mark.asyncio
@pytest.mark.parametrize("given", ["pool_pump", "Pool pump"])
async def test_an_existing_label_is_found_by_id_or_by_name(tmp_path, given):
    async with _lamp(tmp_path) as lamp:
        assert (await lamp.call(action="add", labels=[given]))["labels"] == ["pool_pump"]
        assert lamp.on_lamp() == {"pool_pump"}
        assert (await lamp.call(action="remove", labels=[given]))["success"]
        assert lamp.on_lamp() == set()
        assert lamp.existing() == {"pool_pump": "Pool pump"}


@pytest.mark.asyncio
async def test_add_keeps_the_other_labels_and_replace_does_not(tmp_path):
    async with _lamp(tmp_path) as lamp:
        await lamp.call(action="add", labels=["pool_pump"])
        await lamp.call(action="add", labels=["outdoor"])
        assert lamp.on_lamp() == {"pool_pump", "outdoor"}
        await lamp.call(action="replace", labels=["outdoor"])
        assert lamp.on_lamp() == {"outdoor"}


@pytest.mark.asyncio
async def test_a_label_sent_without_a_list_is_one_label(tmp_path):
    """Read letter by letter, it would create one label per letter."""
    async with _lamp(tmp_path) as lamp:
        assert (await lamp.call(action="add", labels="outdoor"))["labels"] == ["outdoor"]
        assert lamp.existing() == {"pool_pump": "Pool pump", "outdoor": "outdoor"}


@pytest.mark.asyncio
async def test_nothing_is_created_without_an_entity_to_label_or_to_remove_a_label(tmp_path):
    async with _lamp(tmp_path) as lamp:
        result = await lamp.call(entity_ids=["light.typo"], action="add", labels=["outdoor"])
        assert result["not_found"] == ["light.typo"] and result["updated_count"] == 0
        assert (await lamp.call(action="remove", labels=["never_made"]))["success"]
        assert lamp.existing() == {"pool_pump": "Pool pump"}
