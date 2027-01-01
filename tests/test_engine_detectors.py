"""The two-stage detectors in the engine: sensitivity, confirmed printer
actions, switching around prints and the benchmark commands."""

from __future__ import annotations

import asyncio
import time
from typing import Any
from unittest.mock import AsyncMock, Mock

import numpy as np
import pytest
from fakes import FakePlatform, FakeSource, FakeUpdater
from test_engine import NTFY, _finished_review, _inbox, _linked_monitor, _of, _of_kind, _pushes, running_engine, until
from test_second_opinion import CLOUD, installed
from test_updates import _release

from printguard.engine import benchmark, detector, engine as engine_module, watchdog
from printguard.engine.engine import Engine
from printguard.engine.platform import Frame

MODELS = list(detector.MODELS)
CPU = {"provider": "cpu", "threads": 2, "workers": 1, "profile": "normal"}
CANDIDATES = [
    {"id": "light", "model": "light-3.3", "profile": "normal", "config": CPU, "rates": [5.0], "longest_ms": 90.0, "full_ms": 80.0, "extra_pct": 5.0},
    {"id": "fewer", "model": "heavy-3.3", "profile": "fewer", "config": {**CPU, "profile": "fewer"}, "rates": [1.0], "longest_ms": 900.0, "full_ms": 800.0, "extra_pct": 5.0},
]


def on_model(model: str = "standard-3.3", infer_s: float = 0.01, **state: Any) -> FakePlatform:
    """A platform whose hub was saved with this model, in use if it's one 3.3 added."""
    platform = FakePlatform(infer_s=infer_s)
    platform.installed.add("heavy-3.3")
    platform.state = {"settings": {"model": model}, **({"model_chosen": True} if model in MODELS else {}), **state}
    return platform


def loaded(engine: Engine) -> str | None:
    """The model the state event says is running."""
    return engine.state_event()["detection"]["loaded"]


@pytest.fixture
def quick(monkeypatch) -> None:
    """Shrinks the confirmation gap and window, and the time between printer reads."""
    monkeypatch.setattr(watchdog, "CONFIRM_GAP_S", 0.1)
    monkeypatch.setattr(watchdog, "CONFIRM_WINDOW_S", 0.6)
    monkeypatch.setattr(watchdog, "DEVICE_POLL_S", 0.05)


@pytest.fixture
def no_frames(monkeypatch) -> None:
    """Leaves the monitor only the scores a test gives it."""
    monkeypatch.setattr(FakeSource, "grab", AsyncMock(return_value=None))


def actions(platform: FakePlatform) -> list[tuple[str, str]]:
    """The pauses and cancellations sent to the printer."""
    return [call for call in platform.http_calls if call == ("POST", "http://op/api/job")]


async def pausing(engine: Engine, platform: FakePlatform, **patch: Any) -> str:
    """Has the engine's monitor pause a printing printer and push its alerts."""
    await engine.request({"cmd": "settings.update", "patch": NTFY})
    mid, _ = await _linked_monitor(engine, platform, "Printing")
    await engine.request({"cmd": "monitor.update", "id": mid, "patch": {"on_defect": "pause", "notify": True, **patch}})
    return mid


async def score(engine: Engine, mid: str, risk: float, captured: float) -> bool:
    """Gives a monitor one score, returning whether it set off an alert."""
    frame = Frame(rgb=np.full((48, 64, 3), captured % 255, np.uint8), seq=captured, ts=captured)
    _, fired = await engine.watchdog.on_score(engine.monitors[mid], frame, risk, time.time(), confirmed=True)
    return fired


async def test_a_new_hub_starts_on_the_new_standard_and_a_saved_one_keeps_its_model() -> None:
    fresh, before_models, saved = FakePlatform(), FakePlatform(), FakePlatform()
    fresh.state, before_models.state, saved.state = {}, {"settings": {"theme": "dark"}}, {"settings": {"model": "light"}}
    for platform, model in ((fresh, "standard-3.3"), (before_models, "standard"), (saved, "light")):
        async with running_engine(platform, []) as (engine, _):
            assert engine.settings["model"] == model
            if platform is fresh:
                assert loaded(engine) is None, "a new hub waits for its user, even with the files there"
                await engine.request({"cmd": "settings.update", "patch": {"model": model}})
            assert platform.model == loaded(engine) == model
            assert engine.settings["inference"] is None and engine.settings["detection_priority"] == "balanced"


async def test_legacy_moves_to_light_32_once_and_keeps_its_alert_settings() -> None:
    platform = on_model("legacy", monitors=[{"id": "m", "threshold": 0.68, "consecutive": 4, "standard_vote": True}])
    platform.state["settings"]["inference_runtime"] = "litert"
    for first_start in (True, False):
        async with running_engine(platform, []) as (engine, _):
            assert platform.model == engine.settings["model"] == platform.state["settings"]["model"] == "light"
            assert platform.inference_runtime == "litert"
            monitor = engine.monitors["m"]
            assert monitor["threshold"] == 0.68 and monitor["consecutive"] == 4
            assert not engine.watchdog.uses_vote(monitor)
            assert any("Legacy" in warning and "Light 3.2" in warning for warning in engine.startup_warnings) == first_start


async def test_a_fresh_hub_detects_a_defect_and_alerts_on_one_frame() -> None:
    platform = FakePlatform(infer_s=0.01)
    platform.state = {}
    async with running_engine(platform, [30.0]) as (engine, events):
        await engine.request({"cmd": "settings.update", "patch": {"model": "standard-3.3"}})

        def predictions() -> list[str]:
            return [result["prediction"] for result in _of(events, "result")]

        await until(predictions)
        assert set(predictions()) == {"success"}
        assert set(platform.stages) == {0}, "a clear frame is only screened"
        assert not _of(events, "alert")
        platform.failing = True
        await until(lambda: "failure" in predictions() and _of(events, "alert"))
        assert not _of(events, "error")
    [alert] = _of(events, "alert")
    assert alert["action"] == "none" and 1 in platform.stages


@pytest.mark.parametrize("model", MODELS)
async def test_a_detector_is_given_the_whole_crop_once(model: str) -> None:
    platform = on_model(model)
    shapes = []
    run_stage = platform.run_stage

    async def seen(index: int, rgb: np.ndarray) -> np.ndarray:
        shapes.append(rgb.shape[:2])
        return await run_stage(index, rgb)

    platform.run_stage = seen
    async with running_engine(platform, []) as (engine, _):
        await engine.request({"cmd": "camera.add", "source": {"kind": "fake", "fps": 30.0}})
        camera = engine.cameras.values()[0]
        await engine.request({"cmd": "camera.update", "id": camera.id, "patch": {"crop": {"x": 0, "y": 0, "w": 1, "h": 0.5}}})
        await engine.request({"cmd": "monitor.add", "monitor": {"camera_id": camera.id}})
        await until(lambda: len(shapes) > 3)
    assert set(shapes) == {(24, 64)}


async def test_sensitivity_is_kept_for_each_model_and_the_old_settings_are_left_alone() -> None:
    platform = on_model("light-3.3", monitors=[{"id": "m", "threshold": 0.6, "consecutive": 4, "standard_vote": False}])
    async with running_engine(platform, []) as (engine, _):
        def shown() -> dict:
            return engine.state_event()["monitors"][0]

        assert shown()["effective_threshold"] == 0.5 and shown()["sensitivity_by_model"] == {}
        await engine.request({"cmd": "monitor.update", "id": "m", "patch": {"sensitivity_by_model": {"light-3.3": 4}}})
        await engine.request({"cmd": "monitor.update", "id": "m", "patch": {"sensitivity_by_model": {"standard-3.3": 0}}})
        assert shown()["sensitivity_by_model"] == {"light-3.3": 4, "standard-3.3": 0}
        assert shown()["effective_threshold"] == detector.threshold("light-3.3", "normal", 4)
        await engine.request({"cmd": "settings.update", "patch": {"model": "standard-3.3"}})
        assert shown()["effective_threshold"] == detector.threshold("standard-3.3", "normal", 0)
        await engine.request({"cmd": "settings.update", "patch": {"model": "light"}})
        assert shown()["effective_threshold"] == shown()["threshold"] == 0.6
        assert (shown()["consecutive"], shown()["standard_vote"]) == (4, False)
        for wrong in ({"light": 2}, {"light-3.3": 5}, {"light-3.3": -1}, {"light-3.3": True}, {"light-3.3": 1.5}, {"light-3.3": None}, 3, None):
            with pytest.raises(RuntimeError, match="sensitivity_by_model"):
                await engine.request({"cmd": "monitor.update", "id": "m", "patch": {"sensitivity_by_model": wrong}})

    async with running_engine(platform, []) as (reborn, _):
        assert reborn.monitors["m"]["sensitivity_by_model"] == {"light-3.3": 4, "standard-3.3": 0}


@pytest.mark.parametrize("stored", [{"sensitivity": 0.4}, {"sensitivity_by_model": 3}, {"sensitivity_by_model": {"light-9": 2, "light-3.3": 9}}])
async def test_a_sensitivity_that_cannot_be_read_never_drops_its_monitor(stored: dict) -> None:
    platform = on_model(monitors=[{"id": "m", "name": "Kept", **stored}])
    async with running_engine(platform, []) as (engine, _):
        assert engine.monitors["m"]["name"] == "Kept" and engine.monitors["m"]["sensitivity_by_model"] == {}
        assert "sensitivity" not in engine.monitors["m"] and not engine.startup_warnings


async def test_monitors_on_one_camera_each_use_their_own_sensitivity(no_frames) -> None:
    async with running_engine(on_model(), [15.0]) as (engine, _):
        quiet = next(iter(engine.monitors))
        await engine.request({"cmd": "monitor.add", "monitor": {"camera_id": engine.cameras.values()[0].id, "sensitivity_by_model": {"standard-3.3": 4}}})
        keen = next(mid for mid in engine.monitors if mid != quiet)
        await engine.request({"cmd": "monitor.update", "id": quiet, "patch": {"sensitivity_by_model": {"standard-3.3": 0}}})
        assert not await score(engine, quiet, 0.6, 100.0)
        assert await score(engine, keen, 0.6, 100.0)


async def test_history_and_results_use_the_threshold_in_effect() -> None:
    platform = on_model()
    async with running_engine(platform, [30.0]) as (engine, events):
        mid = next(iter(engine.monitors))
        platform.failing = True
        await until(lambda: len(_of(events, "result")) > 2)
        [history] = [event for event in await engine.request({"cmd": "history.get", "monitor_id": mid}) if event["event"] == "history"]
        assert history["stats"]["defect_frames"] > 0


async def test_a_pause_waits_for_a_second_frame_and_the_first_ones_alert_goes_out_once(no_frames, monkeypatch) -> None:
    monkeypatch.setattr(watchdog, "DEVICE_POLL_S", 0.05)
    platform = on_model()
    async with running_engine(platform, [15.0]) as (engine, events):
        mid = await pausing(engine, platform)
        assert await score(engine, mid, 0.8, 100.0)
        for risk, captured in ((0.9, 100.0), (0.9, 101.9), (0.0, 103.0), (0.4, 104.0)):
            assert not await score(engine, mid, risk, captured)
        await asyncio.sleep(0.1)
        assert not actions(platform) and not _of(events, "alert") and not _pushes(platform), "only a later frame over the threshold confirms it"
        assert not await score(engine, mid, 0.9, 105.0)
        await until(lambda: _pushes(platform))
        await asyncio.sleep(0.1)
    [alert] = _of(events, "alert")
    assert (alert["score"], alert["action"]) == (0.8, "pause") and "unconfirmed" not in alert
    assert len(actions(platform)) == 1 and len(_pushes(platform)) == 1


async def test_an_alert_no_second_frame_confirms_goes_out_once_without_the_pause(no_frames, quick) -> None:
    platform = on_model()
    async with running_engine(platform, [15.0]) as (engine, events):
        mid = await pausing(engine, platform)
        assert await score(engine, mid, 0.8, 100.0)
        await until(lambda: _pushes(platform))
        assert await score(engine, mid, 0.9, 100.7), "a frame that comes too late starts a wait of its own"
        await asyncio.sleep(0.8)
    [alert] = _of(events, "alert")
    assert (alert["score"], alert["action"], alert["unconfirmed"]) == (0.8, "none", True)
    assert not actions(platform)
    [push] = [request for request in platform.http_requests if request["url"] == "http://ntfy/topic"]
    assert push["headers"]["Message"] == "No pause sent. A second frame didn't confirm the failure. Check the printer"


async def test_a_frame_from_outside_the_window_does_not_confirm_a_pause(no_frames) -> None:
    platform = on_model()
    async with running_engine(platform, [15.0]) as (engine, _):
        mid = await pausing(engine, platform)
        assert await score(engine, mid, 0.8, 100.0)
        for captured in (99.0, 100.0 + watchdog.CONFIRM_WINDOW_S + 0.1):
            await score(engine, mid, 0.9, captured)
        await asyncio.sleep(0.1)
        assert not actions(platform)


@pytest.mark.parametrize("change", ["paused", "stopped", "ended", "removed", "alert only", "unlinked"])
async def test_a_pause_waiting_to_be_confirmed_is_not_sent_once_things_have_changed(no_frames, quick, monkeypatch, change: str) -> None:
    monkeypatch.setattr(watchdog, "CONFIRM_WINDOW_S", 5.0 if change != "alert only" else 0.6)
    platform = on_model()
    async with running_engine(platform, [15.0]) as (engine, events):
        mid = await pausing(engine, platform)
        assert await score(engine, mid, 0.8, 100.0)
        if change in ("paused", "ended"):
            platform.device_status = "Paused" if change == "paused" else "Operational"
        elif change == "removed":
            await engine.request({"cmd": "monitor.remove", "id": mid})
        else:
            patch = {"stopped": {"enabled": False}, "alert only": {"on_defect": "none"}, "unlinked": {"printer_id": ""}}[change]
            await engine.request({"cmd": "monitor.update", "id": mid, "patch": patch})
        await until(lambda: not engine.watchdog.responding)
        if change in ("paused", "stopped", "alert only"):
            await score(engine, mid, 0.9, 101.0)
        await asyncio.sleep(0.1)
    assert not actions(platform)
    assert len(_of(events, "alert")) == len(_pushes(platform)) == (0 if change == "removed" else 1)


async def test_a_confirmed_pause_softened_before_it_is_sent_is_not_sent(no_frames, quick) -> None:
    platform = on_model()
    async with running_engine(platform, [15.0]) as (engine, events):
        mid = await pausing(engine, platform)
        await score(engine, mid, 0.8, 100.0)
        await score(engine, mid, 0.9, 100.3)
        engine.watchdog.stand_down(mid)
        await until(lambda: _of(events, "alert"))
    assert not actions(platform)


async def test_stopping_the_hub_sends_an_alert_still_waiting_to_be_confirmed(no_frames) -> None:
    platform = on_model()
    async with running_engine(platform, [15.0]) as (engine, events):
        mid = await pausing(engine, platform)
        await score(engine, mid, 0.8, 100.0)
        await asyncio.sleep(0.05)
        began = time.monotonic()
    assert time.monotonic() - began < 2
    assert len(_pushes(platform)) == len(_of(events, "alert")) == 1 and not actions(platform)


@pytest.mark.parametrize(("answer", "confirms"), [("dismissed", True), ("dismissed", False), ("confirmed", True), ("confirmed", False)])
async def test_a_verifier_is_asked_once_after_the_wait_and_about_the_first_frame(no_frames, quick, answer: str, confirms: bool) -> None:
    platform = on_model()
    verifier = installed("plugins/second-opinion")
    verifier.config = {"endpoint": CLOUD, "authentication": CLOUD, "model": "test"}
    verifier.secrets = {"api_key": "k"}
    platform.state["plugins"] = [verifier.persisted()]
    platform.plugin_runtime.check = AsyncMock(return_value=answer)
    async with running_engine(platform, [15.0]) as (engine, events):
        mid = await pausing(engine, platform)
        bound = {key: engine.monitors[mid][key] for key in ("camera_id", "printer_id")}
        await engine.request({"cmd": "monitor.verification", "id": mid, **bound, "verifier": "second-opinion"})
        await score(engine, mid, 0.8, 100.0)
        await asyncio.sleep(0.05)
        assert not platform.plugin_runtime.check.await_count
        if confirms:
            await score(engine, mid, 0.9, 100.3)
        await until(lambda: _of(events, "alert"))
        await asyncio.sleep(0.2)
    [asked] = [call.args for call in platform.plugin_runtime.check.await_args_list if call.args[1] == "verify"]
    assert asked[2]["score"] == 0.8
    assert len(_of(events, "alert")) == 1
    assert len(actions(platform)) == (1 if confirms and answer == "confirmed" else 0)
    assert len(_pushes(platform)) == (1 if answer == "confirmed" else 0)


async def test_an_alert_only_monitor_does_not_wait_and_an_older_model_never_does(no_frames) -> None:
    for model, hits in (("standard-3.3", 1), ("light", 3)):
        platform = on_model(model)
        async with running_engine(platform, [15.0]) as (engine, events):
            mid = await pausing(engine, platform, on_defect="none" if hits == 1 else "pause")
            for n in range(hits):
                await score(engine, mid, 0.9, 100.0 + n / 100)
            await until(lambda: _pushes(platform))
            assert len(actions(platform)) == (0 if hits == 1 else 1)


async def test_a_paused_print_is_reviewed_with_the_first_frame_and_what_scored_it(quick, monkeypatch) -> None:
    platform = on_model("heavy-3.3")
    platform.state["settings"]["inference"] = {**CPU, "profile": "fewer"}
    uploads = _inbox(platform, monkeypatch)
    async with running_engine(platform, [30.0]) as (engine, events):
        camera = engine.cameras.values()[0]
        await engine.request({"cmd": "camera.update", "id": camera.id, "patch": {"crop": {"x": 0, "y": 0, "w": 1, "h": 0.5}}})
        assert platform.inference["profile"] == "fewer"
        platform.failing = True
        review = await _finished_review(engine, wait_s=0.5)
        first = next(event for event in _of(events, "result") if event["prediction"] == "failure")
    [alert] = _of_kind(review, "alert")
    assert alert["model"] == "heavy-3.3-fewer" and alert["tiled"] is False
    assert alert["threshold"] == 0.5 and alert["consecutive"] == 1 and not alert["standard_vote"]
    assert alert["score"] == round(first["score"], 3) and not uploads


async def test_a_detector_keeps_its_history_until_the_view_or_the_print_changes(quick, monkeypatch) -> None:
    built = []

    class Counted(detector.Detector):
        def __init__(self, *args) -> None:
            built.append(args)
            super().__init__(*args)

    monkeypatch.setattr(detector, "Detector", Counted)
    platform = on_model()
    async with running_engine(platform, [30.0]) as (engine, _):
        mid, _snapshot = await _linked_monitor(engine, platform, "Printing")

        async def starts_over() -> bool:
            await asyncio.sleep(0.3)
            started, built[:] = bool(built), []
            return started

        assert await starts_over()
        assert not await starts_over()
        await engine.request({"cmd": "monitor.update", "id": mid, "patch": {"sensitivity_by_model": {"standard-3.3": 4}}})
        assert not await starts_over()
        await engine.request({"cmd": "camera.update", "id": engine.cameras.values()[0].id, "patch": {"rotation": 180}})
        assert await starts_over()
        platform.device_job = "next.gcode"
        assert await starts_over()
        await engine.restart_camera(engine.cameras.values()[0])
        assert await starts_over()


async def test_a_stage_that_fails_is_reported_and_detection_carries_on() -> None:
    platform = on_model()
    run_stage = platform.run_stage

    async def failing_once(index: int, rgb: np.ndarray) -> np.ndarray:
        if index == 1 and 1 not in platform.stages:
            platform.stages.append(1)
            return np.full(detector.MODELS["standard-3.3"]["stages"][1]["outputs"], np.nan, np.float32)
        return await run_stage(index, rgb)

    platform.run_stage = failing_once
    platform.failing = True
    async with running_engine(platform, [30.0]) as (engine, events):
        await until(lambda: _of(events, "alert"))
        assert any("non-finite" in event["message"] for event in _of(events, "error"))


async def test_a_supplied_picture_is_classified_whole_and_apart_from_the_cameras() -> None:
    platform = on_model()
    platform.infer = AsyncMock(return_value={"prediction": "success", "defect_score": 0.0, "checked": False})
    async with running_engine(platform, []) as (engine, _):
        await engine.classify(b"\xff\xd8")
        assert platform.infer.await_count == 1 and platform.infer.await_args.args[0].shape == (48, 64, 3)
        assert not platform.stages


@pytest.mark.parametrize("status", ["Printing", "Paused"])
async def test_a_monitored_print_keeps_its_model_until_it_ends(quick, status: str) -> None:
    platform = on_model()
    async with running_engine(platform, [15.0]) as (engine, _):
        mid, _snapshot = await _linked_monitor(engine, platform, status)
        for patch in ({"model": "light-3.3"}, {"model": "standard"}, {"inference_runtime": "onnx"}):
            with pytest.raises(RuntimeError, match="may still be printing"):
                await engine.request({"cmd": "settings.update", "patch": patch})
        await engine.request({"cmd": "settings.update", "patch": {"model": "standard-3.3", "theme": "dark"}})
        assert (engine.settings["model"], platform.model, engine.settings["theme"]) == ("standard-3.3", "standard-3.3", "dark")
        platform.device_status = "Operational"
        await asyncio.sleep(0.2)
        await engine.request({"cmd": "settings.update", "patch": {"model": "light-3.3"}})
        assert engine.settings["model"] == platform.model == "light-3.3"


async def test_a_print_that_starts_while_the_model_loads_keeps_the_old_one(quick) -> None:
    platform = on_model()
    configure, loading = platform.configure, asyncio.Event()

    async def slow(settings: dict, **asked: Any) -> None:
        loading.set()
        await asyncio.sleep(0.4)
        await configure(settings, **asked)

    async with running_engine(platform, [15.0]) as (engine, _):
        await _linked_monitor(engine, platform, "Operational")
        platform.configure = slow
        switch = asyncio.ensure_future(engine.request({"cmd": "settings.update", "patch": {"model": "light-3.3"}}))
        await loading.wait()
        platform.device_status = "Printing"
        with pytest.raises(RuntimeError, match="A print started"):
            await switch
        assert engine.settings["model"] == platform.model == "standard-3.3"


def held_load(platform: FakePlatform) -> tuple[asyncio.Event, asyncio.Event]:
    """Has the next models take as long to load as the test wants.

    Returns:
        What is set once a load has begun, and what lets it finish.
    """
    configure, loading, loaded = platform.configure, asyncio.Event(), asyncio.Event()

    async def held(settings: dict, **asked: Any) -> None:
        loading.set()
        await loaded.wait()
        await configure(settings, **asked)

    platform.configure = held
    return loading, loaded


async def test_cameras_are_scored_by_the_old_model_until_the_new_one_has_loaded() -> None:
    platform = on_model()
    run_stage, scored, running = platform.run_stage, [], 0

    async def tracked(index: int, rgb: np.ndarray) -> np.ndarray:
        nonlocal running
        running += 1
        started_on = platform.model
        try:
            return await run_stage(index, rgb)
        finally:
            running -= 1
            scored.append((started_on, platform.model))

    platform.run_stage = tracked
    async with running_engine(platform, [30.0, 30.0]) as (engine, events):
        loading, loaded = held_load(platform)
        switch = asyncio.ensure_future(engine.request({"cmd": "settings.update", "patch": {"model": "light-3.3"}}))
        await loading.wait()
        await asyncio.sleep(0)
        before, results = len(scored), len(_of(events, "result"))
        await until(lambda: len(scored) >= before + 5 and len(_of(events, "result")) > results)
        assert engine.settings["model"] == "standard-3.3" and not switch.done()
        loaded.set()
        await switch
        await until(lambda: ("light-3.3", "light-3.3") in scored)
        assert set(scored) == {("standard-3.3", "standard-3.3"), ("light-3.3", "light-3.3")}, "a frame straddled the swap"
        assert not _of(events, "error")


async def test_a_print_that_starts_while_a_model_loads_is_watched_throughout(quick) -> None:
    platform = on_model()
    async with running_engine(platform, [30.0]) as (engine, events):
        await _linked_monitor(engine, platform, "Operational")
        loading, loaded = held_load(platform)
        switch = asyncio.ensure_future(engine.request({"cmd": "settings.update", "patch": {"model": "light-3.3"}}))
        await loading.wait()
        platform.failing = True
        platform.device_status = "Printing"
        await until(lambda: _of(events, "alert"))
        loaded.set()
        with pytest.raises(RuntimeError, match="A print started"):
            await switch
        assert engine.settings["model"] == platform.model == "standard-3.3"


async def test_a_file_being_sent_to_a_printer_counts_as_a_print(quick) -> None:
    platform = on_model()
    async with running_engine(platform, [15.0]) as (engine, _):
        await _linked_monitor(engine, platform, "Operational")
        printer = engine.printers.values()[0]
        platform.files.blobs["cube.gcode"] = b"G1 X1 E1\n"
        await engine.request({"cmd": "print.add", "id": "cube", "filename": "cube.gcode"})
        await engine.request({"cmd": "print.start", "id": "cube", "printer_id": printer.id})
        assert printer.starting and printer.reported_status == "idle"
        with pytest.raises(RuntimeError, match="may still be printing"):
            await engine.request({"cmd": "settings.update", "patch": {"model": "light-3.3"}})


async def test_a_model_that_will_not_load_leaves_the_working_one(monkeypatch) -> None:
    platform = on_model()
    async with running_engine(platform, [30.0]) as (engine, events):
        monkeypatch.setattr(platform, "configure", AsyncMock(side_effect=ValueError("damaged")))
        with pytest.raises(RuntimeError, match="damaged"):
            await engine.request({"cmd": "settings.update", "patch": {"model": "light-3.3"}})
        assert engine.settings["model"] == "standard-3.3"
        scored = len(_of(events, "result"))
        await until(lambda: len(_of(events, "result")) > scored)


async def test_a_model_is_refused_until_it_is_installed() -> None:
    platform = on_model()
    platform.installed.remove("heavy-3.3")
    async with running_engine(platform, []) as (engine, _):
        with pytest.raises(RuntimeError, match="Download this model"):
            await engine.request({"cmd": "settings.update", "patch": {"model": "heavy-3.3"}})
        assert not platform.installs, "asking for a model never downloads it"
        platform.on_disk = {*platform.installed, "heavy-3.3"}
        await engine.request({"cmd": "models.rescan"})
        await engine.request({"cmd": "settings.update", "patch": {"model": "heavy-3.3"}})
        assert engine.settings["model"] == platform.model == loaded(engine) == "heavy-3.3"


async def test_the_inference_setup_only_comes_from_a_benchmark_and_a_model_picked_by_hand_resets_it() -> None:
    platform = on_model()
    platform.state["settings"].update(inference=CPU, detection_priority="speed")
    async with running_engine(platform, []) as (engine, _):
        assert engine.settings["inference"] == platform.inference == CPU
        assert engine.scheduler.capacity_share == benchmark.RESERVE
        for given in (None, {**CPU, "threads": 8}):
            with pytest.raises(RuntimeError, match="applying a benchmark"):
                await engine.request({"cmd": "settings.update", "patch": {"inference": given}})
        await engine.request({"cmd": "settings.update", "patch": {"model": "standard-3.3"}})
        assert engine.settings["inference"] == CPU, "naming the model in use changes nothing"
        await engine.request({"cmd": "settings.update", "patch": {"model": "light-3.3"}})
        assert engine.settings["inference"] is platform.inference is None
        assert engine.scheduler.capacity_share == 1.0 and engine.settings["detection_priority"] == "speed"


async def test_a_saved_setup_whose_hardware_has_gone_falls_back_to_the_processor() -> None:
    platform = on_model("light-3.3")
    platform.state["settings"]["inference"] = {**CPU, "provider": "gone"}
    configure = platform.configure

    async def missing(settings: dict, **asked: Any) -> None:
        if settings["inference"]:
            raise ValueError("it is not there")
        await configure(settings, **asked)

    platform.configure = missing
    async with running_engine(platform, []) as (engine, _):
        shown = engine.state_event()["settings"]
        assert (shown["model"], shown["inference"]) == (platform.model, platform.inference) == ("light-3.3", None)
        assert loaded(engine) == "light-3.3" and engine.scheduler.capacity_share == 1.0
        [told] = engine.startup_warnings
        assert "using the default CPU settings" in told and "it is not there" in told


@pytest.mark.parametrize("model", ["heavy-3.3", "standard"])
async def test_a_model_that_will_not_load_at_start_is_warned_of_and_never_replaced(model: str) -> None:
    platform = on_model(model)
    platform.configure = AsyncMock(side_effect=ValueError("it is damaged"))
    async with running_engine(platform, []) as (engine, _):
        assert engine.settings["model"] == model and loaded(engine) is None
        [told] = engine.startup_warnings
        assert "it is damaged" in told
    assert {call.args[0]["model"] for call in platform.configure.call_args_list} == {model}


async def test_heavy_keeps_its_profile_and_threshold_when_its_saved_provider_is_gone() -> None:
    fewer = {**CPU, "profile": "fewer"}
    platform = on_model("heavy-3.3", monitors=[{"id": "m", "sensitivity_by_model": {"heavy-3.3": 2}}])
    platform.state["settings"]["inference"] = {**fewer, "provider": "gone"}
    configure = platform.configure

    async def missing(settings: dict, **asked: Any) -> None:
        if (settings["inference"] or {}).get("provider") == "gone":
            raise ValueError("it is not there")
        await configure(settings, **asked)

    platform.configure = missing
    for warnings in (1, 0):
        async with running_engine(platform, []) as (engine, _):
            assert engine.settings["model"] == platform.model == "heavy-3.3"
            assert engine.settings["inference"] == platform.inference == platform.default_inference("fewer")
            assert engine.state_event()["monitors"][0]["effective_threshold"] == detector.threshold("heavy-3.3", "fewer", 2)
            assert len(engine.startup_warnings) == warnings
            engine.save()


@pytest.mark.parametrize("stored", [{"provider": "cpu"}, {**CPU, "threads": 0}, {**CPU, "workers": True}, {**CPU, "profile": "fewer"}, "cpu"])
async def test_a_saved_setup_that_does_not_fit_its_model_is_reset(stored: Any) -> None:
    platform = on_model()
    platform.state["settings"]["inference"] = stored
    async with running_engine(platform, []) as (engine, _):
        assert engine.settings["inference"] is platform.inference is None
        assert engine.settings["model"] == "standard-3.3" and engine.startup_warnings


async def test_a_benchmarked_setup_keeps_its_reserve_free_even_for_one_camera() -> None:
    platform = on_model()
    platform.workers = 2
    platform.state["settings"]["inference"] = {**CPU, "workers": 2}
    async with running_engine(platform, [30.0]) as (engine, _):
        camera = engine.cameras.values()[0]
        engine.scheduler.infer_ms = 100.0
        engine.scheduler.allocate()
        assert camera.target_fps == pytest.approx(8.0)
        assert engine.scheduler.capacity_fps() == pytest.approx(16.0)


async def _finished_benchmark(engine: Engine, platform: FakePlatform) -> str:
    platform.benchmark_candidates = CANDIDATES
    platform.benchmark_finishes.set()
    await engine.request({"cmd": "benchmark.start", "camera_count": 1})
    await until(lambda: engine.state_event()["detection"]["benchmark"]["status"] == "done")
    return platform.benchmark_state["run_id"]


async def test_a_benchmark_reports_its_progress_to_every_dashboard() -> None:
    platform = on_model()
    async with running_engine(platform, []) as (engine, events):
        await engine.request({"cmd": "camera.add", "source": {"kind": "fake", "fps": 30.0}})
        camera = engine.cameras.values()[0]
        assert await engine.snapshot(camera.id)
        answer = (await engine.request({"cmd": "benchmark.start", "camera_count": 3, "install": ["heavy-3.3", "light-3.3", "heavy-3.3"]}))[-1]
        assert answer["detection"]["benchmark"]["status"] == "running"
        with pytest.raises(RuntimeError, match="already running"):
            await engine.request({"cmd": "benchmark.start", "camera_count": 1})
        with pytest.raises(RuntimeError, match="benchmark is running"):
            await engine.request({"cmd": "settings.update", "patch": {"model": "light-3.3"}})
        platform.benchmark_finishes.set()
        await until(lambda: _of(events, "state")[-1]["detection"]["benchmark"]["status"] == "done")
        assert set(answer["detection"]["models"]) == set(MODELS) and "heavy-3.3" in answer["detection"]["downloads"]
        assert engine.settings["model"] == "standard-3.3", "a benchmark changes nothing by itself"
    [(count, install, [described])] = platform.benchmark_calls
    assert (count, install) == (3, ["light-3.3", "heavy-3.3"])
    assert described == {
        "width": 64, "height": 48, "effective_fps": 30.0, "brightness": 1.0, "contrast": 1.0, "sharpness": 0.0, "rotation": 0, "crop": None,
    }


async def test_a_camera_that_has_given_no_frame_is_benchmarked_at_a_common_size(no_frames, monkeypatch) -> None:
    monkeypatch.setattr(FakeSource, "size", None)
    platform = on_model()
    async with running_engine(platform, []) as (engine, _):
        await engine.request({"cmd": "camera.add", "source": {"kind": "fake", "fps": 30.0}})
        await _finished_benchmark(engine, platform)
    assert (platform.benchmark_calls[0][2][0]["width"], platform.benchmark_calls[0][2][0]["height"]) == (848, 480)


async def test_a_benchmark_can_be_cancelled_by_name_and_run_again() -> None:
    platform = on_model()
    async with running_engine(platform, []) as (engine, _):
        await engine.request({"cmd": "benchmark.start", "camera_count": 1})
        with pytest.raises(RuntimeError, match="no benchmark other"):
            await engine.request({"cmd": "benchmark.cancel", "run_id": "other"})
        answer = (await engine.request({"cmd": "benchmark.cancel", "run_id": "run1"}))[-1]
        assert answer["detection"]["benchmark"]["status"] == "cancelled"
        with pytest.raises(RuntimeError, match="already ended"):
            await engine.request({"cmd": "benchmark.cancel", "run_id": "run1"})
        with pytest.raises(RuntimeError, match="did not finish"):
            await engine.request({"cmd": "benchmark.apply", "run_id": "run1", "candidate_id": "light", "priority": "speed"})
        assert await _finished_benchmark(engine, platform) == "run2"


@pytest.mark.parametrize("wrong", [{}, {"camera_count": 0}, {"camera_count": True}, {"camera_count": 1.5}, {"camera_count": 1000}, {"camera_count": 1, "install": "light-3.3"}, {"camera_count": 1, "install": ["light"]}, {"camera_count": 1, "install": [{}]}])
async def test_a_benchmark_that_makes_no_sense_is_refused(wrong: dict) -> None:
    platform = on_model()
    async with running_engine(platform, []) as (engine, _):
        with pytest.raises(RuntimeError, match="camera_count|install"):
            await engine.request({"cmd": "benchmark.start", **wrong})
    assert not platform.benchmark_calls


async def test_monitoring_comes_before_a_benchmark(quick) -> None:
    platform = on_model()
    async with running_engine(platform, [15.0]) as (engine, events):
        with pytest.raises(RuntimeError, match="stop monitoring"):
            await engine.request({"cmd": "benchmark.start", "camera_count": 1})
        await _linked_monitor(engine, platform, "Operational")
        await engine.request({"cmd": "benchmark.start", "camera_count": 1})
        await asyncio.sleep(0.2)
        assert platform.benchmark_state["status"] == "running", "an idle printer leaves the hardware free"
        platform.device_status = "Printing"
        await until(lambda: platform.benchmark_state["status"] == "cancelled")
        await until(lambda: _of(events, "result"))
        assert len([event for event in _of(events, "warning") if "benchmark stopped" in event["message"]]) == 1


async def test_stopping_the_hub_stops_its_benchmark() -> None:
    platform = on_model()
    async with running_engine(platform, []) as (engine, _):
        await engine.request({"cmd": "benchmark.start", "camera_count": 1})
    assert platform.benchmark_state["status"] == "cancelled"


async def test_applying_a_benchmark_switches_and_saves_the_whole_setup() -> None:
    platform = on_model()
    async with running_engine(platform, []) as (engine, _):
        run_id = await _finished_benchmark(engine, platform)
        for wrong in ({"candidate_id": "none"}, {"run_id": "run9"}, {"priority": "best"}):
            with pytest.raises(RuntimeError):
                await engine.request({"cmd": "benchmark.apply", "run_id": run_id, "candidate_id": "fewer", "priority": "accuracy", **wrong})
        assert engine.settings["inference"] is None
        await engine.request({"cmd": "benchmark.apply", "run_id": run_id, "candidate_id": "fewer", "priority": "accuracy"})
    saved = platform.state["settings"]
    assert (saved["model"], saved["inference"], saved["detection_priority"]) == ("heavy-3.3", CANDIDATES[1]["config"], "accuracy")
    assert (platform.model, platform.inference) == ("heavy-3.3", CANDIDATES[1]["config"])


async def test_a_benchmark_of_other_cameras_or_under_a_print_is_not_applied(quick) -> None:
    platform = on_model()
    async with running_engine(platform, [15.0]) as (engine, _):
        await _linked_monitor(engine, platform, "Operational")
        apply = {"cmd": "benchmark.apply", "candidate_id": "light", "priority": "speed"}
        run_id = await _finished_benchmark(engine, platform)
        platform.device_status = "Printing"
        await asyncio.sleep(0.2)
        with pytest.raises(RuntimeError, match="may still be printing"):
            await engine.request({**apply, "run_id": run_id})
        platform.device_status = "Operational"
        await asyncio.sleep(0.2)
        await engine.request({"cmd": "camera.update", "id": engine.cameras.values()[0].id, "patch": {"detect_fps": 2.0}})
        with pytest.raises(RuntimeError, match="cameras have changed"):
            await engine.request({**apply, "run_id": run_id})
        assert engine.settings["model"] == "standard-3.3" and engine.settings["detection_priority"] == "balanced"


@pytest.mark.parametrize("change", ["cameras", "run"])
async def test_a_benchmark_that_goes_out_of_date_while_its_model_loads_is_not_applied(change: str) -> None:
    platform = on_model()
    async with running_engine(platform, []) as (engine, _):
        await engine.request({"cmd": "camera.add", "source": {"kind": "fake", "fps": 30.0}})
        run_id = await _finished_benchmark(engine, platform)
        loading, loaded = held_load(platform)
        apply = asyncio.ensure_future(engine.request({"cmd": "benchmark.apply", "run_id": run_id, "candidate_id": "light", "priority": "speed"}))
        await loading.wait()
        if change == "cameras":
            await engine.request({"cmd": "camera.update", "id": engine.cameras.values()[0].id, "patch": {"detect_fps": 2.0}})
        else:
            platform.benchmark_state["run_id"] = "later"
        loaded.set()
        with pytest.raises(RuntimeError, match="cameras have changed" if change == "cameras" else "no benchmark"):
            await apply
        assert (engine.settings["model"], engine.settings["inference"], engine.settings["detection_priority"]) == ("standard-3.3", None, "balanced")
        assert platform.model == "standard-3.3"


async def test_an_out_of_date_benchmark_is_refused_even_when_its_setup_is_already_in_use() -> None:
    platform = on_model()
    async with running_engine(platform, []) as (engine, _):
        await engine.request({"cmd": "camera.add", "source": {"kind": "fake", "fps": 30.0}})
        apply = {"cmd": "benchmark.apply", "run_id": await _finished_benchmark(engine, platform), "candidate_id": "light"}
        await engine.request({**apply, "priority": "balanced"})
        loading, loaded = held_load(platform)
        switch = asyncio.ensure_future(engine.request({"cmd": "settings.update", "patch": {"inference_runtime": "onnx"}}))
        await loading.wait()
        waiting = asyncio.ensure_future(engine.request({**apply, "priority": "speed"}))
        await asyncio.sleep(0)
        await engine.request({"cmd": "camera.update", "id": engine.cameras.values()[0].id, "patch": {"rotation": 90}})
        loaded.set()
        await switch
        with pytest.raises(RuntimeError, match="cameras have changed"):
            await waiting
        assert engine.settings["detection_priority"] == "balanced"


async def test_a_benchmark_is_marked_stale_only_once_its_cameras_change() -> None:
    platform = on_model()

    def stale(engine: Engine) -> bool:
        return engine.state_event()["detection"]["benchmark"]["stale"]

    async with running_engine(platform, []) as (engine, _):
        assert not stale(engine), "there is no benchmark yet"
        await engine.request({"cmd": "camera.add", "source": {"kind": "fake", "fps": 30.0}})
        [camera] = engine.cameras.values()
        await _finished_benchmark(engine, platform)
        assert await engine.snapshot(camera.id) and not stale(engine), "its first frame was no surprise"
        await engine.request({"cmd": "camera.update", "id": camera.id, "patch": {"name": "Left", "rotation": 0}})
        assert not stale(engine)

    platform.open_camera = AsyncMock(side_effect=OSError("unplugged"))
    async with running_engine(platform, []) as (engine, _):
        assert not stale(engine), "a camera that has yet to open after a restart is still the one measured"
        await engine.request({"cmd": "camera.update", "id": camera.id, "patch": {"rotation": 90}})
        assert stale(engine)
        await engine.request({"cmd": "camera.update", "id": camera.id, "patch": {"rotation": 0}})
        assert not stale(engine)
        await engine.request({"cmd": "camera.remove", "id": camera.id})
        assert stale(engine)


@pytest.mark.parametrize("saved", [None, [848], [0, 480], ["848", "480"], "848x480"])
async def test_a_saved_frame_size_that_cannot_be_read_never_drops_its_camera(saved: Any) -> None:
    record = {"id": "c", "name": "Cam", "source": {"kind": "fake", "fps": 15.0}, "max_fps": 15.0, "frame_size": saved}
    platform = on_model(cameras=[record])
    platform.open_camera = AsyncMock(side_effect=OSError("unplugged"))
    async with running_engine(platform, []) as (engine, _):
        assert engine.cameras.get("c").frame_size is None and not engine.startup_warnings


def without_models(model: str = "standard-3.3", **state: Any) -> FakePlatform:
    """A saved hub with its model choice and no weights on disk, as an update from 3.2 leaves it."""
    platform = on_model(model, **state)
    platform.installed.clear()
    return platform


def install_state(engine: Engine) -> dict[str, Any]:
    return engine.state_event()["detection"]["install"]


@pytest.mark.parametrize("saved", ["legacy", "light", "standard", "heavy-3.3"])
async def test_a_hub_with_no_model_starts_clean_and_keeps_its_choice(saved: str) -> None:
    platform = without_models(saved)
    async with running_engine(platform, [15.0]) as (engine, events):
        kept = "light" if saved == "legacy" else saved
        assert engine.settings["model"] == kept and loaded(engine) is None
        assert [warning for warning in engine.startup_warnings if "Legacy" not in warning] == []
        [monitor] = engine.state_event()["monitors"]
        assert (monitor["detecting"], monitor["watching"]) == (False, False)
        camera = engine.cameras.values()[0]
        assert await engine.snapshot(camera.id), "the camera can still be seen"
        with pytest.raises(RuntimeError, match="No detection model"):
            await engine.classify(b"jpeg")
        await engine.request({"cmd": "settings.update", "patch": {"theme": "dark", "inference_runtime": "onnx"}})
        await engine.request({"cmd": "models.rescan"})
        await asyncio.sleep(0.1)
        assert not platform.installs and not platform.stages and not _of(events, "result")
        assert loaded(engine) is None and engine.settings["inference_runtime"] == "onnx"


async def test_a_new_hub_has_standard_selected_and_downloads_nothing() -> None:
    platform = without_models()
    platform.state = {}
    async with running_engine(platform, []) as (engine, _):
        assert engine.settings["model"] == "standard-3.3" and loaded(engine) is None and not platform.installs


async def test_downloading_a_model_does_not_start_it_and_using_it_does() -> None:
    platform = without_models()
    async with running_engine(platform, [15.0]) as (engine, events):
        answer = (await engine.request({"cmd": "models.install", "model": "standard-3.3"}))[-1]
        started = answer["detection"]["install"]
        assert (started["model"], started["status"], started["progress"], started["error"]) == ("standard-3.3", "downloading", 0.5, None)
        for command in ({"cmd": "models.install", "model": "light"}, {"cmd": "models.rescan"}, {"cmd": "benchmark.start", "camera_count": 1, "install": ["light-3.3"]}):
            with pytest.raises(RuntimeError, match="already being downloaded"):
                await engine.request(command)
        platform.install_finishes.set()
        await until(lambda: _of(events, "state")[-1]["detection"]["install"]["status"] == "done")
        assert loaded(engine) is None and not platform.stages
        await engine.request({"cmd": "settings.update", "patch": {"model": "standard-3.3"}})
        assert loaded(engine) == "standard-3.3"
        await until(lambda: _of(events, "result"))
        [monitor] = engine.state_event()["monitors"]
        assert monitor["detecting"] and monitor["watching"]


async def test_a_download_can_be_cancelled_by_name_and_a_failed_one_says_why() -> None:
    platform = without_models()
    async with running_engine(platform, []) as (engine, _):
        with pytest.raises(RuntimeError, match="no model download"):
            await engine.request({"cmd": "models.cancel", "run_id": "none"})
        for unknown in (None, "legacy", ["light"]):
            with pytest.raises(RuntimeError, match="there is no"):
                await engine.request({"cmd": "models.install", "model": unknown})
        await engine.request({"cmd": "models.install", "model": "light"})
        first = install_state(engine)["run_id"]
        await engine.request({"cmd": "models.cancel", "run_id": first})
        assert install_state(engine)["status"] == "cancelled"
        with pytest.raises(RuntimeError, match="already ended"):
            await engine.request({"cmd": "models.cancel", "run_id": first})
        platform.install_error = RuntimeError("no route to host")
        platform.install_finishes.set()
        await engine.request({"cmd": "models.install", "model": "light"})
        await until(lambda: install_state(engine)["status"] == "error")
        assert install_state(engine)["error"] == "no route to host" and install_state(engine)["run_id"] != first
    assert platform.installs == ["light", "light"]


async def test_stopping_the_hub_stops_its_download() -> None:
    platform = without_models()
    async with running_engine(platform, []) as (engine, _):
        await engine.request({"cmd": "models.install", "model": "light"})
    assert engine._install_state["status"] == "cancelled"


@pytest.mark.parametrize("status", ["Printing", "Offline"])
async def test_a_first_model_can_be_started_while_the_printer_is_busy_or_unknown(quick, status: str) -> None:
    platform = without_models()
    async with running_engine(platform, [15.0]) as (engine, events):
        await _linked_monitor(engine, platform, status)
        platform.installed |= {"standard-3.3", "light-3.3"}
        await engine.request({"cmd": "settings.update", "patch": {"model": "standard-3.3"}})
        await until(lambda: _of(events, "result"))
        with pytest.raises(RuntimeError, match="may still be printing"):
            await engine.request({"cmd": "settings.update", "patch": {"model": "light-3.3"}})
        assert loaded(engine) == "standard-3.3"


async def test_a_first_model_whose_saved_hardware_has_gone_starts_on_the_processor() -> None:
    platform = without_models("light-3.3")
    platform.state["settings"]["inference"] = {**CPU, "provider": "gone"}
    configure = platform.configure

    async def missing(settings: dict, **asked: Any) -> None:
        if settings["inference"]:
            raise ValueError("it is not there")
        await configure(settings, **asked)

    platform.configure = missing
    async with running_engine(platform, []) as (engine, events):
        platform.installed.add("light-3.3")
        await engine.request({"cmd": "settings.update", "patch": {"model": "light-3.3"}})
        assert loaded(engine) == "light-3.3" and engine.settings["inference"] is None
        assert any("default CPU settings" in event["message"] for event in _of(events, "warning"))


async def test_a_running_model_keeps_going_once_its_files_are_gone() -> None:
    platform = on_model()
    async with running_engine(platform, [15.0]) as (engine, events):
        platform.on_disk = set()
        await engine.request({"cmd": "models.rescan"})
        scored = len(_of(events, "result"))
        await until(lambda: len(_of(events, "result")) > scored)
        assert loaded(engine) == "standard-3.3"


async def test_a_missing_model_is_warned_of_and_never_pauses_the_print_or_restarts_the_camera(quick, monkeypatch) -> None:
    for name, value in (("GRACE_MIN_S", 0.1), ("WATCH_TICK_S", 0.02), ("STALL_GRACE_S", 0.1), ("RESTART_AFTER_S", 0.05), ("RESTART_COOLDOWN_S", 0.05), ("RECOVER_HOLD_S", 0.1)):
        monkeypatch.setattr(watchdog, name, value)
    platform = without_models()
    platform.installed.add("light-3.3")
    async with running_engine(platform, [15.0]) as (engine, events):
        restarts = AsyncMock()
        monkeypatch.setattr(engine, "restart_camera", restarts)
        mid = await pausing(engine, platform, pause_on_camera_loss=True)
        monkeypatch.setitem(engine.settings, "fault_grace_s", 0.2)

        def told(text: str) -> list[dict[str, Any]]:
            return [event for event in _of(events, "warning") if text in event["message"]]

        await until(lambda: told("No detection model is running"))
        await until(lambda: _pushes(platform))
        await asyncio.sleep(0.5)
        assert engine._holds_a_print(engine.monitors[mid]), "an update still waits for the print"
        assert not actions(platform) and not restarts.called and not told("stalled") and not told("offline")
        await engine.request({"cmd": "settings.update", "patch": {"model": "light-3.3"}})
        monkeypatch.setitem(engine.settings, "fault_grace_s", 0.2)
        await until(lambda: any(event["recovered"] for event in told("A detection model is running")))
        assert not actions(platform) and not told("stalled")


async def test_an_idle_monitor_says_nothing_about_a_missing_model(quick, monkeypatch) -> None:
    monkeypatch.setattr(watchdog, "WATCH_TICK_S", 0.02)
    platform = without_models()
    async with running_engine(platform, [15.0]) as (engine, events):
        monkeypatch.setitem(engine.settings, "fault_grace_s", 0.05)
        await _linked_monitor(engine, platform, "Operational")
        monkeypatch.setitem(engine.settings, "fault_grace_s", 0.05)
        events.clear()
        await asyncio.sleep(0.4)
        assert not [event for event in _of(events, "warning") if "detection model" in event["message"]]


async def test_a_benchmark_only_downloads_what_it_is_given_and_heavy_needs_standard() -> None:
    platform = without_models()
    async with running_engine(platform, []) as (engine, _):
        for install, refusal in (([], "at least one model"), (["heavy-3.3"], "needs Standard")):
            with pytest.raises(RuntimeError, match=refusal):
                await engine.request({"cmd": "benchmark.start", "camera_count": 1, "install": install})
        await engine.request({"cmd": "benchmark.start", "camera_count": 1, "install": ["heavy-3.3", "standard-3.3"]})
        with pytest.raises(RuntimeError, match="benchmark is already running"):
            await engine.request({"cmd": "models.install", "model": "light"})
        with pytest.raises(RuntimeError, match="benchmark is already running"):
            await engine.request({"cmd": "models.rescan"})
        platform.benchmark_finishes.set()
        await until(lambda: platform.benchmark_state["status"] == "done")
        assert loaded(engine) is None
    assert platform.benchmark_calls[0][1] == ["standard-3.3", "heavy-3.3"] and not platform.installs


async def test_heavy_alone_is_not_benchmarked() -> None:
    platform = without_models()
    platform.installed = {"heavy-3.3"}
    async with running_engine(platform, []) as (engine, _):
        with pytest.raises(RuntimeError, match="Heavy's test needs Standard's timings"):
            await engine.request({"cmd": "benchmark.start", "camera_count": 1})
        assert not platform.benchmark_calls
        platform.installed.add("light-3.3")
        await engine.request({"cmd": "benchmark.start", "camera_count": 1})
        assert len(platform.benchmark_calls) == 1


async def test_a_recommendation_whose_model_has_gone_is_not_applied() -> None:
    platform = on_model()
    async with running_engine(platform, []) as (engine, _):
        run_id = await _finished_benchmark(engine, platform)
        platform.installed.remove("heavy-3.3")
        with pytest.raises(RuntimeError, match="Download this model"):
            await engine.request({"cmd": "benchmark.apply", "run_id": run_id, "candidate_id": "fewer", "priority": "accuracy"})
        assert loaded(engine) == "standard-3.3" and not platform.installs


def fresh_hub() -> FakePlatform:
    """A hub that has never run, with no weights on disk."""
    platform = FakePlatform(infer_s=0.01)
    platform.state = {}
    platform.installed.clear()
    return platform


@pytest.mark.parametrize("through", ["download", "benchmark"])
async def test_a_new_hubs_detection_stays_off_after_a_restart_until_a_model_is_used(through: str) -> None:
    platform = fresh_hub()
    async with running_engine(platform, []) as (engine, _):
        if through == "download":
            platform.install_finishes.set()
            await engine.request({"cmd": "models.install", "model": "standard-3.3"})
            await until(lambda: install_state(engine)["status"] == "done")
        else:
            await engine.request({"cmd": "benchmark.start", "camera_count": 1, "install": ["standard-3.3"]})
            platform.installed.add("standard-3.3")
            platform.benchmark_finishes.set()
            await until(lambda: platform.benchmark_state["status"] == "done")
        await engine.request({"cmd": "camera.add", "source": {"kind": "fake", "fps": 15.0}})
        await engine.request({"cmd": "monitor.add", "monitor": {"camera_id": engine.cameras.values()[0].id}})
        assert loaded(engine) is None
    for _restart in range(2):
        async with running_engine(platform, []) as (engine, _):
            await asyncio.sleep(0.1)
            monitors = engine.state_event()["monitors"]
            assert engine.settings["model"] == "standard-3.3" and loaded(engine) is None
            assert monitors and not any(monitor["watching"] for monitor in monitors)
            assert not platform.stages and not engine.startup_warnings
            engine.save()


@pytest.mark.parametrize("through", ["use", "apply"])
async def test_a_model_put_to_use_on_a_new_hub_runs_again_after_a_restart(through: str) -> None:
    platform = fresh_hub()
    platform.installed |= {"standard-3.3", "light-3.3"}
    async with running_engine(platform, []) as (engine, _):
        if through == "use":
            await engine.request({"cmd": "settings.update", "patch": {"model": "light-3.3"}})
        else:
            run_id = await _finished_benchmark(engine, platform)
            await engine.request({"cmd": "benchmark.apply", "run_id": run_id, "candidate_id": "light", "priority": "speed"})
    async with running_engine(platform, []) as (engine, _):
        assert loaded(engine) == platform.model == "light-3.3"
        assert "model_chosen" not in engine.state_event()


async def test_a_model_that_will_not_load_has_not_been_put_to_use(monkeypatch) -> None:
    platform = fresh_hub()
    platform.installed.add("standard-3.3")
    async with running_engine(platform, []) as (engine, _):
        with monkeypatch.context() as patched:
            patched.setattr(platform, "configure", AsyncMock(side_effect=ValueError("damaged")))
            with pytest.raises(RuntimeError, match="damaged"):
                await engine.request({"cmd": "settings.update", "patch": {"model": "standard-3.3"}})
        engine.save()
    async with running_engine(platform, []) as (engine, _):
        assert loaded(engine) is None


async def test_an_updated_hub_starts_its_model_once_the_files_are_there() -> None:
    platform = without_models("standard")
    assert "model_chosen" not in platform.state
    async with running_engine(platform, []) as (engine, _):
        assert loaded(engine) is None
        engine.save()
    platform.installed.add("standard")
    async with running_engine(platform, []) as (engine, _):
        assert loaded(engine) == "standard"


@pytest.mark.parametrize(("status", "wanted"), [("Operational", False), ("Printing", True), ("Paused", False), (None, True), ("no printer", True)])
@pytest.mark.parametrize("model", [True, False])
async def test_a_monitor_says_whether_it_wants_detection_with_or_without_a_model(quick, monkeypatch, model: bool, status: str | None, wanted: bool) -> None:
    platform = on_model() if model else without_models()
    if status is None:
        monkeypatch.setattr(platform, "http", AsyncMock(side_effect=OSError("unreachable")))
    async with running_engine(platform, [15.0]) as (engine, _):
        mid = next(iter(engine.monitors))
        if status != "no printer":
            await _linked_monitor(engine, platform, status or "Printing")
            assert (engine.printers.values()[0].reported_status is None) == (status is None)
        [monitor] = engine.state_event()["monitors"]
        assert (monitor["wants_detection"], monitor["detecting"]) == (wanted, wanted and model)
        await engine.request({"cmd": "monitor.update", "id": mid, "patch": {"override": False}})
        assert not engine.state_event()["monitors"][0]["wants_detection"]


async def test_a_camera_measured_by_a_benchmark_keeps_its_size_through_an_offline_restart() -> None:
    platform = on_model(cameras=[{"id": "c", "name": "Bed", "source": {"kind": "fake", "fps": 15.0}, "max_fps": 15.0}])
    engine = Engine(platform)
    await engine.start()
    try:
        await until(lambda: engine.cameras.get("c").frame_source)
        await _finished_benchmark(engine, platform)
    finally:
        await engine.stop()
    platform.open_camera = AsyncMock(side_effect=OSError("unplugged"))
    async with running_engine(platform, []) as (engine, _):
        assert engine.cameras.get("c").frame_size == (64, 48)
        assert not engine.state_event()["detection"]["benchmark"]["stale"]


async def test_the_camera_limit_a_benchmark_publishes_is_the_one_it_keeps() -> None:
    platform = on_model()
    async with running_engine(platform, []) as (engine, _):
        most = engine.state_event()["detection"]["benchmark_cameras_max"]
        with pytest.raises(RuntimeError, match=f"from 1 to {most}"):
            await engine.request({"cmd": "benchmark.start", "camera_count": most + 1})
        await engine.request({"cmd": "benchmark.start", "camera_count": most})
    assert [call[0] for call in platform.benchmark_calls] == [most]


MODEL_TASKS = {
    "benchmark": {"cmd": "benchmark.start", "camera_count": 1},
    "download": {"cmd": "models.install", "model": "heavy-3.3"},
}


@pytest.mark.parametrize("task", MODEL_TASKS)
@pytest.mark.parametrize("by_hand", [False, True])
async def test_an_automatic_update_waits_for_a_benchmark_or_download_and_one_by_hand_does_not(monkeypatch, task: str, by_hand: bool) -> None:
    monkeypatch.setattr(engine_module, "STATE_TICK_S", 0.01)
    monkeypatch.setattr(engine_module, "UPDATE_INSTALL_GRACE_S", 0.0)
    platform = on_model()
    platform.state["settings"]["auto_update"] = True
    platform.updater = FakeUpdater()
    async with running_engine(platform, []) as (engine, _):
        await engine.request(MODEL_TASKS[task])
        platform.releases = [_release("v2.3.0")]
        await engine.request({"cmd": "update.check"})
        await until(lambda: engine.state_event()["update"]["ready"])
        await asyncio.sleep(0.1)
        assert platform.updater.installs == 0
        if by_hand:
            await engine.request({"cmd": "update.install"})
        else:
            platform.benchmark_finishes.set()
            platform.install_finishes.set()
        await until(lambda: platform.updater.installs == 1)


async def test_a_damaged_file_found_by_a_rescan_is_warned_of_and_any_other_failure_is_an_error(monkeypatch) -> None:
    platform = on_model()
    async with running_engine(platform, []) as (engine, events):
        monkeypatch.setattr(platform, "rescan_models", Mock(side_effect=ValueError("light/model.onnx is damaged")))
        answer = (await engine.request({"cmd": "models.rescan"}))[-1]
        assert answer["event"] == "state" and not _of(events, "error")
        [warning] = _of(events, "warning")
        assert warning["message"] == "light/model.onnx is damaged" and not warning["recovered"]
        for failure in (RuntimeError("A model is already being installed"), OSError("disk error")):
            monkeypatch.setattr(platform, "rescan_models", Mock(side_effect=failure))
            with pytest.raises(RuntimeError, match=str(failure)):
                await engine.request({"cmd": "models.rescan"})
        assert len(_of(events, "warning")) == 1
