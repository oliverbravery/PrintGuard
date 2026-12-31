"""What a detector's pause or cancellation still rests on by the time it is
sent: the same print, the same view and the same alert rule."""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import AsyncMock

import pytest
from fakes import FakePlatform
from test_engine import _of, _pushes, running_engine, until
from test_engine_detectors import actions, no_frames, on_model, pausing, quick, score  # noqa: F401
from test_second_opinion import CLOUD, installed

from printguard.engine import watchdog
from printguard.engine.engine import Engine

pytestmark = pytest.mark.usefixtures("no_frames")

EDITS = {
    "rotated": ("camera.update", {"rotation": 180}),
    "cropped": ("camera.update", {"crop": {"x": 0, "y": 0, "w": 1, "h": 0.5}}),
    "sensitivity": ("monitor.update", {"sensitivity_by_model": {"standard-3.3": 0}}),
}


async def edit(engine: Engine, mid: str, change: str) -> None:
    """Changes the monitor's view or alert rule."""
    command, patch = EDITS[change]
    await engine.request({"cmd": command, "id": mid if command == "monitor.update" else engine.monitors[mid]["camera_id"], "patch": patch})


async def verified(engine: Engine, platform: FakePlatform, **patch: Any) -> str:
    """Has the engine's monitor ask a verifier before it pauses its printer."""
    mid = await pausing(engine, platform, **patch)
    bound = {key: engine.monitors[mid][key] for key in ("camera_id", "printer_id")}
    await engine.request({"cmd": "monitor.verification", "id": mid, **bound, "verifier": "second-opinion"})
    return mid


def with_verifier(check: AsyncMock) -> FakePlatform:
    """A platform with a verifier installed that answers as ``check`` does."""
    platform = on_model()
    verifier = installed("plugins/second-opinion")
    verifier.config = {"endpoint": CLOUD, "authentication": CLOUD, "model": "test"}
    verifier.secrets = {"api_key": "k"}
    platform.state["plugins"] = [verifier.persisted()]
    platform.plugin_runtime.check = check
    return platform


@pytest.mark.parametrize("action", ["pause", "cancel"])
async def test_a_job_that_changed_since_the_last_poll_is_not_stopped(action: str) -> None:
    platform = on_model()
    platform.device_job = "old.gcode"
    async with running_engine(platform, [15.0]) as (engine, events):
        mid = await pausing(engine, platform, on_defect=action)
        await engine.watchdog.refresh(engine.printers.values()[0])
        await score(engine, mid, 0.9, 100.0)
        platform.device_job = "new.gcode"
        await score(engine, mid, 0.9, 102.04)
        await until(lambda: _pushes(platform))
        assert engine.printers.values()[0].device_state["job"] == "new.gcode"
        assert await score(engine, mid, 0.9, 103.0), "the new print starts from nothing"
        await asyncio.sleep(0.05)
        assert not actions(platform)
    [alert] = _of(events, "alert")[:1]
    assert alert["action"] == "none"


@pytest.mark.parametrize("change", EDITS)
async def test_a_changed_view_or_sensitivity_needs_two_new_frames(change: str) -> None:
    platform = on_model()
    async with running_engine(platform, [15.0]) as (engine, events):
        mid = await pausing(engine, platform, on_defect="cancel")
        await score(engine, mid, 0.58, 100.0)
        await edit(engine, mid, change)
        await until(lambda: _pushes(platform))
        assert await score(engine, mid, 0.95, 103.0), "the first frame after the change only starts a new wait"
        await asyncio.sleep(0.1)
        assert not actions(platform)
        await score(engine, mid, 0.95, 105.1)
        await until(lambda: actions(platform))
        await until(lambda: len(_of(events, "alert")) == 2)
    assert [(alert["score"], alert["action"]) for alert in _of(events, "alert")] == [(0.58, "none"), (0.95, "cancel")]


@pytest.mark.parametrize("change", EDITS)
async def test_a_confirmed_pause_is_dropped_if_the_view_or_sensitivity_changes_during_the_check(quick, monkeypatch, change: str) -> None:
    monkeypatch.setattr(watchdog, "NOTIFY_COOLDOWN_S", 0.3)
    asked, answer = asyncio.Event(), asyncio.Event()

    async def check(*_: Any) -> str:
        asked.set()
        await answer.wait()
        return "confirmed"

    platform = with_verifier(AsyncMock(side_effect=check))
    async with running_engine(platform, [15.0]) as (engine, events):
        mid = await verified(engine, platform)
        await score(engine, mid, 0.8, 100.0)
        await score(engine, mid, 0.9, 100.3)
        await asked.wait()
        await edit(engine, mid, change)
        answer.set()
        await until(lambda: not engine.watchdog.responding)
        assert not actions(platform)
        assert not await score(engine, mid, 0.95, 101.0), "the verifier is not asked again at once"
        await asyncio.sleep(0.35)
        assert await score(engine, mid, 0.95, 101.5)
        await score(engine, mid, 0.95, 101.8)
        await until(lambda: actions(platform))
    assert _of(events, "alert")[0]["action"] == "none" and "unconfirmed" not in _of(events, "alert")[0]


async def test_a_confirmed_defect_pauses_during_the_cooldown_of_an_unconfirmed_one(quick) -> None:
    platform = on_model()
    async with running_engine(platform, [15.0]) as (engine, events):
        mid = await pausing(engine, platform, cooldown_s=600)
        for n in range(3):
            assert await score(engine, mid, 0.8, 100.0 + n * 10)
            await until(lambda: not engine.watchdog.responding)
        assert len(_of(events, "alert")) == len(_pushes(platform)) == 1, "only the first is announced"
        assert not engine.reviews._firing
        await engine.request({"cmd": "monitor.update", "id": mid, "patch": {"on_defect": "none"}})
        assert not await score(engine, mid, 0.9, 135.0), "an alert-only monitor keeps to the cooldown"
        await engine.request({"cmd": "monitor.update", "id": mid, "patch": {"on_defect": "pause"}})
        await score(engine, mid, 0.99, 140.0)
        await score(engine, mid, 0.99, 140.3)
        await until(lambda: len(_pushes(platform)) == 2)
    assert len(actions(platform)) == 1
    assert [alert["action"] for alert in _of(events, "alert")] == ["none", "pause"]


async def test_a_slow_notifier_does_not_hold_up_the_next_confirmed_pause(quick, monkeypatch) -> None:
    platform = on_model()
    async with running_engine(platform, [15.0]) as (engine, _):
        mid = await pausing(engine, platform)
        sending, sent = asyncio.Event(), asyncio.Event()

        async def slow(*_: Any, **__: Any) -> None:
            sending.set()
            await sent.wait()

        monkeypatch.setattr(engine, "send_alerts", slow)
        await score(engine, mid, 0.8, 100.0)
        await sending.wait()
        assert await score(engine, mid, 0.99, 101.0)
        await score(engine, mid, 0.99, 101.3)
        await until(lambda: actions(platform))
        sent.set()


async def test_unconfirmed_alerts_share_one_check_and_a_confirmed_one_gets_its_own(quick) -> None:
    pending = asyncio.Event()

    async def check(_: Any, __: str, evidence: dict[str, Any]) -> str:
        if evidence["score"] == 0.8:
            await pending.wait()
        return "confirmed"

    platform = with_verifier(AsyncMock(side_effect=check))
    async with running_engine(platform, [15.0]) as (engine, events):
        mid = await verified(engine, platform)
        for risk, captured in ((0.8, 100.0), (0.81, 110.0)):
            await score(engine, mid, risk, captured)
            await until(lambda: not engine.watchdog.responding)
        assert not _pushes(platform)
        await score(engine, mid, 0.99, 120.0)
        await score(engine, mid, 0.99, 120.3)
        await until(lambda: _pushes(platform))
        pending.set()
        await asyncio.sleep(0.2)
    assert [call.args[2]["score"] for call in platform.plugin_runtime.check.await_args_list if call.args[1] == "verify"] == [0.8, 0.99]
    assert len(actions(platform)) == len(_pushes(platform)) == 1, "the pause was already announced"
    assert [alert["action"] for alert in _of(events, "alert")] == ["none", "pause"]


async def test_an_older_model_keeps_its_cooldown_and_acts_without_another_read() -> None:
    platform = on_model("light")
    async with running_engine(platform, [15.0]) as (engine, _):
        mid = await pausing(engine, platform, consecutive=2)
        reads = platform.http_calls.count(("GET", "http://op/api/job"))
        await score(engine, mid, 0.9, 100.0)
        await edit(engine, mid, "rotated")
        assert not await score(engine, mid, 0.9, 100.1), "a changed view still drops the streak"
        assert await score(engine, mid, 0.9, 100.2)
        await until(lambda: actions(platform))
        assert platform.http_calls[:platform.http_calls.index(("POST", "http://op/api/job"))].count(("GET", "http://op/api/job")) == reads
        assert not await score(engine, mid, 0.9, 101.0)
