"""What a detector's pause or cancellation still rests on by the time it is
sent: the same print, the same view and the same alert rule."""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import AsyncMock

import numpy as np
import pytest
from fakes import FakePlatform, FakeSource
from test_engine import _of, _pushes, running_engine, until
from test_engine_detectors import actions, no_frames, on_model, pausing, quick, score  # noqa: F401
from test_second_opinion import CLOUD, installed

from printguard.engine import watchdog
from printguard.engine.engine import Engine
from printguard.engine.platform import Frame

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


async def lose_camera(engine: Engine, mid: str, gap: str) -> None:
    """Takes a monitor's camera away for one health check, then gives it back."""
    camera = engine.cameras.get(engine.monitors[mid]["camera_id"])
    if gap == "missing":
        del engine.cameras.items[camera.id]
        await engine.watchdog.watch_health()
        engine.cameras.add(camera)
    else:
        camera.frame_source.online = False
        await engine.watchdog.watch_health()
        camera.frame_source.online = True


@pytest.mark.parametrize("gap", ["offline", "missing"])
async def test_frames_either_side_of_a_camera_gap_do_not_confirm_each_other(gap: str) -> None:
    platform = on_model()
    async with running_engine(platform, [15.0]) as (engine, events):
        mid = await pausing(engine, platform, on_defect="cancel")
        await score(engine, mid, 0.9, 100.0)
        await lose_camera(engine, mid, gap)
        await until(lambda: _of(events, "alert") and not engine.watchdog.responding)
        assert await score(engine, mid, 0.9, 103.0), "the first frame after the gap only starts a new wait"
        await asyncio.sleep(0.05)
        assert not actions(platform)
        await score(engine, mid, 0.9, 105.1)
        await until(lambda: actions(platform))


class HeldFrames:
    """Stops the first frame during capture or scoring until the test releases it."""

    def __init__(self, monkeypatch, platform: FakePlatform, during: str = "stage 2") -> None:
        self._frame: Frame | None = None
        self.reached, self.release = asyncio.Event(), asyncio.Event()
        run_stage = platform.run_stage

        async def hold(at: str) -> None:
            if at == during and not self.release.is_set():
                self.reached.set()
                await self.release.wait()

        async def grab(_: FakeSource) -> Frame | None:
            frame = self._frame
            if frame:
                await hold("grab")
            return frame

        async def stage(index: int, rgb: np.ndarray) -> np.ndarray:
            scores = await run_stage(index, rgb)
            if index == 1:
                await hold("stage 2")
            return scores

        monkeypatch.setattr(FakeSource, "grab", grab)
        platform.run_stage = stage

    def show(self, captured: float) -> None:
        """Gives the camera a new frame with this capture time."""
        self._frame = Frame(rgb=np.full((48, 64, 3), captured % 255, np.uint8), seq=captured, ts=captured)

    async def hold_first(self) -> None:
        """Waits for the first frame to reach the chosen stage."""
        self.show(100.0)
        await asyncio.wait_for(self.reached.wait(), 3)


async def reset(engine: Engine, platform: FakePlatform, mid: str, how: str) -> None:
    """Interrupts one monitor while its first frame is still being checked."""
    async def update(**patch: Any) -> None:
        await engine.request({"cmd": "monitor.update", "id": mid, "patch": patch})

    if how in ("offline", "missing"):
        await lose_camera(engine, mid, how)
    elif how == "off and on":
        await update(enabled=False)
        await update(enabled=True)
    elif how == "sensitivity":
        await edit(engine, mid, how)
    elif how == "paused and resumed":
        for status in ("Paused", "Printing"):
            platform.device_status = status
            await engine.watchdog.refresh(engine.printers.values()[0])
    elif how == "next print":
        platform.device_job = "next.gcode"
        await engine.watchdog.refresh(engine.printers.values()[0])
    elif how == "rebound":
        camera_id = engine.monitors[mid]["camera_id"]
        await update(camera_id="")
        await update(camera_id=camera_id)


@pytest.mark.parametrize("during", ["grab", "stage 2"])
@pytest.mark.parametrize("how", ["nothing", "offline", "missing", "off and on", "sensitivity", "paused and resumed", "rebound"])
async def test_a_frame_held_through_a_reset_does_not_count_towards_a_cancellation(monkeypatch, during: str, how: str) -> None:
    platform = on_model()
    platform.failing = True
    frames = HeldFrames(monkeypatch, platform, during)
    async with running_engine(platform, [15.0]) as (engine, events):
        mid = await pausing(engine, platform, on_defect="cancel")
        await frames.hold_first()
        await reset(engine, platform, mid, how)
        camera = engine.cameras.values()[0]
        frames.release.set()
        await until(lambda: camera.last_seq == 100.0 and not camera.inferring)
        assert bool(_of(events, "result")) == (how == "nothing")
        frames.show(103.0)
        await until(lambda: camera.last_seq == 103.0 and not camera.inferring)
        await asyncio.sleep(0.1)
        assert len(actions(platform)) == (how == "nothing")
        frames.show(105.1)
        await until(lambda: actions(platform))
        await asyncio.sleep(0.1)
        assert len(actions(platform)) == 1


@pytest.mark.parametrize("how", ["next print", "off and on", "paused and resumed", "rebound"])
async def test_the_last_score_is_gone_until_a_frame_is_checked_after_a_reset(monkeypatch, how: str) -> None:
    monkeypatch.setattr("printguard.engine.engine.RESULT_EVENT_INTERVAL_S", 3600.0)
    platform = on_model()
    platform.failing, platform.device_job = True, "first.gcode"
    frames = HeldFrames(monkeypatch, platform)
    frames.release.set()
    async with running_engine(platform, [15.0]) as (engine, events):
        mid = await pausing(engine, platform, on_defect="none")
        await engine.watchdog.refresh(engine.printers.values()[0])
        camera = engine.cameras.values()[0]

        def snapshot() -> dict[str, Any]:
            return engine.state_event()["monitors"][0]

        frames.show(100.0)
        await until(lambda: camera.last_seq == 100.0 and not camera.inferring and _of(events, "alert"))
        assert snapshot()["result"]["score"] > 0.5
        points = engine.history[mid].series([])
        await reset(engine, platform, mid, how)
        assert snapshot()["watching"] and snapshot()["result"] is None
        assert engine.history[mid].series([]) == points
        platform.failing = False
        frames.show(103.0)
        await until(lambda: len(_of(events, "result")) == 2)
        assert snapshot()["result"]["score"] < 0.5


async def test_a_frame_scored_slowly_on_an_online_camera_still_counts(monkeypatch) -> None:
    monkeypatch.setattr(watchdog, "STALL_GRACE_S", 0.0)
    platform = on_model()
    platform.failing = True
    frames = HeldFrames(monkeypatch, platform)
    async with running_engine(platform, [15.0]) as (engine, events):
        await frames.hold_first()
        await engine.watchdog.watch_health()
        assert any(key.startswith("stalled:") for key in engine.watchdog._down_since)
        frames.release.set()
        await until(lambda: _of(events, "result"))


async def test_a_reset_leaves_the_other_monitors_on_its_camera_alone(monkeypatch) -> None:
    platform = on_model()
    platform.failing = True
    frames = HeldFrames(monkeypatch, platform)
    async with running_engine(platform, [15.0]) as (engine, events):
        changed = next(iter(engine.monitors))
        camera_id = engine.monitors[changed]["camera_id"]
        await engine.request({"cmd": "monitor.add", "monitor": {"camera_id": camera_id}})
        [other] = engine.monitors.keys() - {changed}

        def results() -> dict[str, Any]:
            return {monitor["id"]: monitor["result"] for monitor in engine.state_event()["monitors"]}

        await frames.hold_first()
        shared = engine._detections[camera_id].detector
        await edit(engine, changed, "sensitivity")
        frames.release.set()
        await until(lambda: results()[other])
        assert results()[changed] is None
        frames.show(103.0)
        await until(lambda: results()[changed])
        assert engine._detections[camera_id].detector is shared
        await engine.request({"cmd": "monitor.update", "id": changed, "patch": {"camera_id": ""}})
        assert results()[changed] is None and results()[other]


@pytest.mark.parametrize("gap", ["offline", "missing"])
async def test_a_camera_gap_during_the_check_leaves_a_confirmed_pause_alone(gap: str) -> None:
    asked, answer = asyncio.Event(), asyncio.Event()

    async def check(*_: Any) -> str:
        asked.set()
        await answer.wait()
        return "confirmed"

    platform = with_verifier(AsyncMock(side_effect=check))
    async with running_engine(platform, [15.0]) as (engine, events):
        mid = await verified(engine, platform)
        await score(engine, mid, 0.9, 100.0)
        await score(engine, mid, 0.9, 102.1)
        await asked.wait()
        await lose_camera(engine, mid, gap)
        answer.set()
        await until(lambda: _of(events, "alert"))
        assert len(actions(platform)) == 1
    assert _of(events, "alert")[0]["action"] == "pause"


UNCHECKED = "I couldn't check which print is running"


def break_reads(platform: FakePlatform, how: str, times: int = 1000, then_job: str | None = None) -> None:
    """Makes the printer's next status reads hang, fail or say nothing of the job, while it still takes commands."""
    http, left = platform.http, [times]

    async def broken(method: str, url: str, **asked: Any) -> tuple[int, Any]:
        if method == "GET" and url == "http://op/api/job" and left[0]:
            left[0] -= 1
            if not left[0] and then_job:
                platform.device_job = then_job
            if how == "hung":
                await asyncio.Event().wait()
            if how == "failed":
                raise OSError("unreachable")
            state = {"disconnected": "Offline", "unplaced": "Something new", "unnamed": "Printing"}[how]
            return 200, {"state": state, "job": {"file": {"name": "old.gcode" if how == "disconnected" else None}}}
        return await http(method, url, **asked)

    platform.http = broken


@pytest.fixture
def unpolled(monkeypatch) -> None:
    """Leaves the printer to be read only by a response, whose reads and retries are quick."""
    monkeypatch.setattr(watchdog.Watchdog, "poll_devices", AsyncMock(return_value=3600.0))
    monkeypatch.setattr(watchdog, "DEVICE_POLL_S", 0.05)
    monkeypatch.setattr(watchdog, "ACT_RETRY_S", 0.02)


@pytest.mark.parametrize("action", ["pause", "cancel"])
@pytest.mark.parametrize("how", ["hung", "failed", "disconnected", "unplaced", "unnamed"])
async def test_nothing_is_sent_to_a_printer_that_cannot_say_which_print_it_is_on(unpolled, how: str, action: str) -> None:
    platform = on_model()
    platform.device_job = "old.gcode"
    async with running_engine(platform, [15.0]) as (engine, events):
        mid = await pausing(engine, platform, on_defect=action)
        await engine.watchdog.refresh(engine.printers.values()[0])
        await score(engine, mid, 0.9, 100.0)
        platform.device_job = "new.gcode"
        break_reads(platform, how)
        await score(engine, mid, 0.9, 102.1)
        await until(lambda: _pushes(platform))
        assert not actions(platform)
    assert [alert["action"] for alert in _of(events, "alert")] == ["failed"]
    assert any(error["message"].endswith(f"automatic {action} failed: {UNCHECKED}") for error in _of(events, "error"))
    [push] = [request for request in platform.http_requests if request["url"] == "http://ntfy/topic"]
    assert push["headers"]["Message"] == f"AUTOMATIC {action.upper()} FAILED, check the printer"


@pytest.mark.parametrize("action", ["pause", "cancel"])
@pytest.mark.parametrize("how", ["hung", "failed", "unnamed"])
@pytest.mark.parametrize(("job", "sent"), [("old.gcode", 1), ("new.gcode", 0)])
async def test_an_action_waits_for_a_read_that_works(unpolled, action: str, how: str, job: str, sent: int) -> None:
    platform = on_model()
    platform.device_job = "old.gcode"
    async with running_engine(platform, [15.0]) as (engine, events):
        mid = await pausing(engine, platform, on_defect=action)
        await engine.watchdog.refresh(engine.printers.values()[0])
        await score(engine, mid, 0.9, 100.0)
        break_reads(platform, how, times=1, then_job=job)
        await score(engine, mid, 0.9, 102.1)
        await until(lambda: _pushes(platform))
        assert len(actions(platform)) == sent
    assert [alert["action"] for alert in _of(events, "alert")] == [action if sent else "none"]
    assert not _of(events, "error")


@pytest.mark.parametrize("action", ["pause", "cancel"])
async def test_a_refused_action_is_not_tried_again_once_the_print_cannot_be_checked(unpolled, action: str) -> None:
    platform = on_model()
    platform.reject_actions = True
    async with running_engine(platform, [15.0]) as (engine, events):
        mid = await pausing(engine, platform, on_defect=action)
        await engine.watchdog.refresh(engine.printers.values()[0])
        await score(engine, mid, 0.9, 100.0)
        http = platform.http

        async def refuse(method: str, url: str, **asked: Any) -> tuple[int, Any]:
            if (method, url) == ("POST", "http://op/api/job"):
                platform.http = http
                break_reads(platform, "failed")
                platform.reject_actions = False
                platform.http_calls.append((method, url))
                raise RuntimeError("printer refused")
            return await http(method, url, **asked)

        platform.http = refuse
        await score(engine, mid, 0.9, 102.1)
        await until(lambda: _pushes(platform))
        assert len(actions(platform)) == 1
    assert [alert["action"] for alert in _of(events, "alert")] == ["failed"]
    assert any(UNCHECKED in error["message"] for error in _of(events, "error"))


@pytest.mark.parametrize("action", ["pause", "cancel"])
@pytest.mark.parametrize("asks", [False, True])
@pytest.mark.parametrize("how", ["failed", "unnamed"])
async def test_an_older_model_only_needs_the_print_checked_after_a_verifier(unpolled, how: str, asks: bool, action: str) -> None:
    platform = with_verifier(AsyncMock(return_value="confirmed"))
    platform.state["settings"]["model"] = "light"
    async with running_engine(platform, [15.0]) as (engine, events):
        mid = await (verified if asks else pausing)(engine, platform, on_defect=action, consecutive=1)
        await engine.watchdog.refresh(engine.printers.values()[0])
        break_reads(platform, how)
        assert await score(engine, mid, 0.9, 100.0)
        await until(lambda: _of(events, "alert"))
        assert len(actions(platform)) == int(not asks)
    assert _of(events, "alert")[0]["action"] == ("failed" if asks else action)


@pytest.mark.parametrize("action", ["pause", "cancel"])
async def test_a_printer_that_never_names_its_print_is_still_stopped(unpolled, action: str) -> None:
    platform = on_model()
    platform.device_job = None
    async with running_engine(platform, [15.0]) as (engine, events):
        mid = await pausing(engine, platform, on_defect=action)
        await engine.watchdog.refresh(engine.printers.values()[0])
        await score(engine, mid, 0.9, 100.0)
        await score(engine, mid, 0.9, 102.1)
        await until(lambda: _pushes(platform))
        assert len(actions(platform)) == 1
    assert [alert["action"] for alert in _of(events, "alert")] == [action]


@pytest.mark.parametrize("how", ["hung", "failed", "unnamed"])
async def test_a_camera_loss_pause_is_sent_even_if_the_print_cannot_be_checked(unpolled, how: str) -> None:
    platform = on_model()
    async with running_engine(platform, [15.0]) as (engine, _):
        mid = await pausing(engine, platform, pause_on_camera_loss=True)
        await engine.watchdog.refresh(engine.printers.values()[0])
        break_reads(platform, how)
        engine.watchdog._pause_for_lost_camera(engine.monitors[mid], offline=True, stalled=False)
        await until(lambda: actions(platform))


@pytest.mark.parametrize("action", ["pause", "cancel", "none"])
@pytest.mark.parametrize("verdict", ["confirmed", "unavailable", "dismissed"])
async def test_a_checked_alert_with_no_second_frame_says_which_action_was_not_sent(quick, verdict: str, action: str) -> None:
    check = AsyncMock(side_effect=RuntimeError("no answer")) if verdict == "unavailable" else AsyncMock(return_value=verdict)
    platform = with_verifier(check)
    async with running_engine(platform, [15.0]) as (engine, events):
        mid = await verified(engine, platform, on_defect=action)
        await score(engine, mid, 0.9, 100.0)
        await until(lambda: _of(events, "alert") and not engine.watchdog.responding and not engine.watchdog.watch_of(engine.monitors[mid]).check)
        assert check.await_count == 1 and not actions(platform)
    bodies = [request["headers"]["Message"] for request in platform.http_requests if request["url"] == "http://ntfy/topic"]
    sent = "Alert only: no printer action configured" if action == "none" else f"No {action} sent. A second frame didn't confirm the failure. Check the printer"
    assert bodies == ([] if verdict == "dismissed" else [sent])


async def test_history_marks_the_unconfirmed_alerts_and_keeps_the_mark_through_a_restart(quick) -> None:
    async def snaps(engine: Engine, mid: str) -> list[tuple[float, bool | None]]:
        [history] = [event for event in await engine.request({"cmd": "history.get", "monitor_id": mid}) if event["event"] == "history"]
        return [(snap["score"], snap.get("unconfirmed")) for snap in history["snaps"]]

    platform = on_model()
    async with running_engine(platform, [15.0]) as (engine, events):
        mid = await pausing(engine, platform, cooldown_s=600)
        for risk, captured in ((0.8, 100.0), (0.85, 110.0)):
            await score(engine, mid, risk, captured)
            await until(lambda: not engine.watchdog.responding)
        assert len(_of(events, "alert")) == 1, "the second is only recorded"
        await score(engine, mid, 0.9, 120.0)
        await score(engine, mid, 0.9, 120.3)
        await until(lambda: actions(platform) and not engine.watchdog.responding)
        expected = [(0.8, True), (0.85, True), (0.9, None)]
        assert await snaps(engine, mid) == expected
    async with running_engine(platform, []) as (restarted, _):
        assert await snaps(restarted, mid) == expected
