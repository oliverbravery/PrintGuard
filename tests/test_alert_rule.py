"""Editing a monitor's alert rule only discards evidence when the rule in effect changes."""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import AsyncMock

import pytest
from test_confirmation import verified, with_verifier
from test_engine import _of, running_engine, until
from test_engine_detectors import actions, no_frames, on_model, pausing, quick, score  # noqa: F401

pytestmark = pytest.mark.usefixtures("no_frames", "quick")


@pytest.mark.parametrize(
    ("patch", "sent"),
    [({}, 1), ({"consecutive": 4}, 1), ({"cooldown_s": 90}, 1), ({"sensitivity_by_model": {"light-3.3": 0}}, 1), ({"sensitivity_by_model": {"standard-3.3": 0}}, 0)],
)
async def test_a_confirmed_pause_is_only_withdrawn_by_an_edit_the_model_in_use_goes_by(patch: dict[str, Any], sent: int) -> None:
    asked, reply = asyncio.Event(), asyncio.Event()

    async def check(*_: Any) -> str:
        asked.set()
        await reply.wait()
        return "confirmed"

    platform = with_verifier(AsyncMock(side_effect=check))
    async with running_engine(platform, [15.0]) as (engine, events):
        mid = await verified(engine, platform)
        await score(engine, mid, 0.95, 100.0)
        await score(engine, mid, 0.95, 100.2)
        await asyncio.wait_for(asked.wait(), 2)
        await engine.request({"cmd": "monitor.update", "id": mid, "patch": patch})
        reply.set()
        await until(lambda: _of(events, "alert") and not engine.watchdog.responding)
        assert len(actions(platform)) == sent


@pytest.mark.parametrize(("patch", "fires_on"), [({"cooldown_s": 90}, 3), ({"consecutive": 2}, 4)])
async def test_an_earlier_model_still_starts_over_when_its_streak_changes(patch: dict[str, Any], fires_on: int) -> None:
    platform = on_model("light")
    async with running_engine(platform, [15.0]) as (engine, _):
        mid = await pausing(engine, platform, consecutive=3)
        for n in (1, 2):
            assert not await score(engine, mid, 0.95, 100.0 + n)
        await engine.request({"cmd": "monitor.update", "id": mid, "patch": patch})
        fired = [n for n in (3, 4) if await score(engine, mid, 0.95, 100.0 + n)]
        assert fired[0] == fires_on
