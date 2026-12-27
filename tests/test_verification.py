"""Exercise the notification decision through the hub protocol and the shipped workers."""

from __future__ import annotations

import asyncio
import json
from unittest.mock import AsyncMock

import pytest
from fakes import FakePlatform
from test_engine import _pushes, _register_printer, as_an_alert_fires, running_engine, until
from test_second_opinion import CLOUD, installed

from printguard.engine import monitors, verification, watchdog
from printguard.engine.engine import Engine
from printguard.server import plugins as server_plugins
from printguard.server.plugins import WasmPluginRuntime


@pytest.fixture
def platform():
    result = FakePlatform(infer_s=0.01)
    verifier = installed("plugins/second-opinion")
    verifier.config = {"endpoint": CLOUD, "authentication": CLOUD, "model": "test"}
    verifier.secrets = {"api_key": "test-private-key"}
    source = installed("docs/examples/layer-supports")
    result.state = {
        "plugins": [verifier.persisted(), source.persisted()],
        "settings": {"notifiers": {"ntfy": {"url": "http://ntfy/topic"}}},
    }
    return result


async def choose(engine, mid, **choice):
    """Changes how a monitor's alerts are checked, as the dashboard does for the camera and printer it shows."""
    bound = {key: engine.monitors[mid][key] for key in ("camera_id", "printer_id")}
    await engine.request({"cmd": "monitor.verification", "id": mid, **bound, **choice})


async def enable(engine, **patch):
    mid = next(iter(engine.monitors))
    await engine.request({"cmd": "monitor.update", "id": mid, "patch": {"notify": True, "consecutive": 1, **patch}})
    await choose(engine, mid, verifier="second-opinion", context_plugin="layer-supports")
    return mid


@pytest.fixture
def klipper_stats(platform):
    http = platform.http
    stats = {"state": "standby"}

    async def moonraker(method, url, **kwargs):
        if "/printer/objects/query" in url:
            if not stats:
                raise OSError("offline")
            return 200, {"result": {"status": {"print_stats": stats, "virtual_sdcard": {"progress": platform.device_progress / 100}}}}
        if url.endswith("/server/files/upload"):
            stats.update(state="printing", filename="cube.gcode", info={"current_layer": 1, "total_layer": 2})
            return 201, {"print_started": True}
        return await http(method, url, **kwargs)

    platform.http = moonraker
    return stats


async def test_a_real_check_uses_the_matching_layer_without_broadcasting_private_data(platform, klipper_stats):
    platform.plugin_runtime = WasmPluginRuntime()
    platform.responses[CLOUD] = (200, {"choices": [{"finish_reason": "stop", "message": {"content": "dismissed"}}], "id": "private-reply"})
    async with running_engine(platform, [30]) as (engine, events):
        await engine.request({"cmd": "printer.add", "printer": {"name": "P", "provider": "klipper", "config": {"base_url": "http://kl"}}})
        pid = next(iter(engine.printers.items))
        platform.files.blobs["cube.gcode"] = b";LAYER:0\n;TYPE:SUPPORT\nG1 X25 Y25 E1 ;private-toolpath\n;LAYER:1\nG1 X30 E2\n"
        await engine.request({"cmd": "print.add", "id": "cube", "filename": "cube.gcode"})
        await engine.request({"cmd": "print.start", "id": "cube", "printer_id": pid})
        mid = await enable(engine, printer_id=pid)
        platform.failing = True
        await until(lambda: engine.monitors[mid].get("last_verification"))
        assert engine.monitors[mid]["last_verification"] == "dismissed"
        assert not _pushes(platform)
        assert any(e["event"] == "alert" for e in events)
        history = await engine.request({"cmd": "history.get", "monitor_id": mid})
        assert history[0]["alerts"]
        [outbound] = [r for r in platform.http_requests if r["url"] == CLOUD]
        assert outbound["headers"]["Authorization"] == "Bearer test-private-key"
        body = json.dumps(outbound["json"])
        assert "support structures" in body and "private-toolpath" not in body
        assert 2 <= body.count("data:image/jpeg;base64,") <= 3
        for secret in ("test-private-key", "private-reply", "private-toolpath", "Layer 1 of 2.", "data:image/jpeg"):
            assert secret not in json.dumps(events)
        assert "last_verification" not in platform.state["monitors"][0]
        await engine.request({"cmd": "print.remove", "id": "cube"})
        assert engine.printers.get(pid).active_print is None


@pytest.mark.parametrize("answer", ["confirmed", "unsure", False, {"http": {"url": "https://example.com/forbidden"}}, "dismissed"])
async def test_only_an_explicit_dismissal_suppresses_a_push(platform, answer):
    platform.plugin_runtime.check = AsyncMock(return_value=answer)
    async with running_engine(platform, [20]) as (engine, events):
        mid = await enable(engine)
        platform.failing = True
        await until(lambda: engine.monitors[mid].get("last_verification"))
        if answer == "dismissed":
            assert not _pushes(platform)
        else:
            await until(lambda: _pushes(platform))
        assert any(e["event"] == "alert" for e in events)
        assert not any("forbidden" in url for _, url in platform.http_calls)


@pytest.mark.parametrize("change", ["disable", "remove", "mute", "timeout", "uninstall"])
async def test_slow_verification_does_not_hold_the_monitor_or_honour_stale_replies(platform, monkeypatch, change):
    started, release = asyncio.Event(), asyncio.Event()

    async def delayed(*args):
        started.set()
        await release.wait()
        return "dismissed"

    if change == "timeout":
        monkeypatch.setitem(monitors._CLAMPS, "timeout_s", (0, 60))
        monkeypatch.setitem(monitors.VERIFICATION_DEFAULTS, "timeout_s", 1)
    platform.plugin_runtime.check = AsyncMock(side_effect=delayed)
    async with running_engine(platform, [30]) as (engine, events):
        mid = await enable(engine, cooldown_s=0)
        platform.failing = True
        await asyncio.wait_for(started.wait(), 3)
        await until(lambda: sum(e["event"] == "alert" for e in events) >= 2)
        assert platform.plugin_runtime.check.await_count == 1
        platform.failing = False
        if change == "disable":
            await engine.request({"cmd": "plugin.update", "id": "second-opinion", "patch": {"enabled": False}})
        if change == "uninstall":
            await engine.request({"cmd": "plugin.remove", "id": "layer-supports"})
            assert "verification" not in engine.monitors[mid]
        if change == "remove":
            await engine.request({"cmd": "monitor.remove", "id": mid})
        if change == "mute":
            await engine.request({"cmd": "monitor.update", "id": mid, "patch": {"notify": False}})
        if change != "timeout":
            release.set()
        if change in ("remove", "mute"):
            await asyncio.sleep(0.1)
            assert not _pushes(platform)
        else:
            await until(lambda: _pushes(platform))
            assert len(_pushes(platform)) == 1
            assert any(e["event"] == "warning" and "unchecked" in e["message"] for e in events)


async def test_an_ordinary_patch_cannot_grant_access_and_a_new_camera_needs_fresh_consent(platform):
    async with running_engine(platform, [10, 12]) as (engine, _):
        mid = await enable(engine)
        selection = engine.monitors[mid]["verification"]
        assert platform.state["monitors"][0]["verification"] == selection
        with pytest.raises(RuntimeError, match="no verification setting"):
            await engine.request({"cmd": "monitor.update", "id": mid, "patch": {"verification": selection}})
        with pytest.raises(RuntimeError, match="separate context"):
            await choose(engine, mid, verifier="second-opinion", context_plugin="second-opinion")
        before = {key: engine.monitors[mid][key] for key in ("camera_id", "printer_id")}
        await engine.request({"cmd": "monitor.update", "id": mid, "patch": {"camera_id": engine.cameras.values()[1].id}})
        with pytest.raises(RuntimeError, match="Choose a verifier"):
            await choose(engine, mid, timeout_s=45)
        with pytest.raises(RuntimeError, match="camera or printer has changed"):
            await choose(engine, mid, verifier="second-opinion", **before)
        assert "verification" not in engine.monitors[mid]


async def test_a_printer_connection_edit_warns_when_it_turns_off_verification(platform):
    async with running_engine(platform, [20]) as (engine, events):
        pid = await _register_printer(engine)
        mid = await enable(engine, printer_id=pid, on_defect="cancel")
        for key in ("k", "rotated", "again"):
            await engine.request({"cmd": "printer.update", "id": pid, "patch": {"config": {"base_url": "http://op", "api_key": key}}})
            assert ("verification" in engine.monitors[mid]) == (key == "k")
        [warning] = [e for e in events if e["event"] == "warning" and e.get("monitor_id") == mid]
        assert engine.monitors[mid]["name"] in warning["message"] and "verifier" in warning["message"]


@pytest.mark.parametrize("patch", [{"config": {"base_url": "http://other", "api_key": "k"}}, {"provider": "klipper", "config": {"base_url": "http://other"}}])
async def test_a_printers_webcam_moving_to_another_address_needs_fresh_consent(platform, patch):
    for host in ("http://op", "http://other"):
        platform.responses[f"{host}/api/settings"] = (200, {"plugins": {"classicwebcam": {"stream": "/webcam/?action=stream"}}})
    platform.responses["http://other/server/webcams/list"] = (200, {"result": {"webcams": [{"name": "webcam", "stream_url": "/webcam/?action=stream"}]}})
    async with running_engine(platform, [20]) as (engine, _):
        printer_id = await _register_printer(engine)
        await until(lambda: engine.cameras.get(f"{printer_id}-webcam"))
        mid = await enable(engine, camera_id=f"{printer_id}-webcam")
        await engine.request({"cmd": "printer.update", "id": printer_id, "patch": patch})
        await until(lambda: (camera := engine.cameras.get(f"{printer_id}-webcam")) and camera.source["url"].startswith("http://other"))
        await until(lambda: "verification" not in engine.monitors[mid])


async def test_a_webcam_found_while_the_old_one_is_let_go_needs_fresh_consent(platform):
    platform.responses["http://op/api/settings"] = (200, {"plugins": {"classicwebcam": {"stream": "/webcam/?action=stream"}}})
    platform.responses["http://other/server/webcams/list"] = (200, {"result": {"webcams": [{"name": "webcam", "stream_url": "/webcam/?action=stream"}]}})
    release_camera, letting_go, let_go = platform.release_camera, asyncio.Event(), asyncio.Event()

    async def slow_release(camera_id, source):
        letting_go.set()
        await let_go.wait()
        await release_camera(camera_id, source)

    async with running_engine(platform, [20]) as (engine, _):
        printer_id = await _register_printer(engine)
        await until(lambda: engine.cameras.get(f"{printer_id}-webcam"))
        mid = await enable(engine, camera_id=f"{printer_id}-webcam")
        platform.release_camera = slow_release
        change = asyncio.create_task(engine.request({"cmd": "printer.update", "id": printer_id, "patch": {"provider": "klipper", "config": {"base_url": "http://other"}}}))
        await asyncio.wait_for(letting_go.wait(), 3)
        await engine.request({"cmd": "printer.cameras.refresh"})
        found, shared = engine.cameras.get(f"{printer_id}-webcam").source["url"], "verification" in engine.monitors[mid]
        let_go.set()
        await change
        assert found.startswith("http://other") and not shared


def commands(platform):
    """The commands the printer was sent."""
    return [r["json"]["command"] for r in platform.http_requests if r["method"] == "POST" and "/api/job" in r["url"]]


@pytest.mark.parametrize("action", ["pause", "cancel"])
@pytest.mark.parametrize("answer", ["dismissed", "confirmed", "unsure", False, RuntimeError("no answer")])
async def test_only_a_dismissal_stops_a_pause_or_cancel(platform, action, answer):
    platform.plugin_runtime.check = AsyncMock(side_effect=[answer] * 9)
    async with running_engine(platform, [20]) as (engine, events):
        mid = await enable(engine, printer_id=await _register_printer(engine), on_defect=action)
        platform.failing = True
        await until(lambda: any(e["event"] == "alert" for e in events) and mid not in engine.watchdog.responding)
        dismissed = answer == "dismissed"
        [alert] = [e for e in events if e["event"] == "alert"]
        assert alert["action"] == ("none" if dismissed else action)
        assert set(commands(platform)) == (set() if dismissed else {action})
        assert len(_pushes(platform)) == int(not dismissed)
        [history] = await engine.request({"cmd": "history.get", "monitor_id": mid})
        assert len(history["alerts"]) == 1


async def test_the_printer_is_left_alone_until_the_verifier_answers_or_runs_out_of_time(platform, monkeypatch):
    monkeypatch.setitem(monitors._CLAMPS, "timeout_s", (0, 60))
    monkeypatch.setitem(monitors.VERIFICATION_DEFAULTS, "timeout_s", 1)
    started, _ = held(platform)
    async with running_engine(platform, [20]) as (engine, events):
        mid = await enable(engine, printer_id=await _register_printer(engine), on_defect="pause")
        platform.failing = True
        await asyncio.wait_for(started.wait(), 3)
        await asyncio.sleep(0.3)
        assert not commands(platform) and not _pushes(platform)
        await until(lambda: _pushes(platform))
        assert commands(platform)[0] == "pause"
        assert engine.monitors[mid]["last_verification"] == "timeout"
        assert platform.plugin_runtime.check.await_count == 1
        assert any(e["event"] == "warning" and "timeout" in e["message"] for e in events)


def messages(platform):
    """What each push said."""
    return [r["headers"]["Message"] for r in platform.http_requests if r["url"] == "http://ntfy/topic"]


async def read(engine, platform, status, job="benchy.gcode"):
    """Has the hub read its printer in a given state."""
    platform.device_status, platform.device_job = status, job
    await engine.watchdog.refresh(engine.printers.values()[0])


async def next_print(engine, platform, how):
    """Moves a printer on to its next print, whichever way the hub gets to see it."""
    if how == "finished":
        await read(engine, platform, "Operational")
        await read(engine, platform, "Printing")
    elif how == "swapped for another file":
        await read(engine, platform, "Printing", "cube.gcode")
    elif how == "swapped while out of reach":
        await read(engine, platform, "Offline")
        await read(engine, platform, "Printing", "cube.gcode")
    else:
        platform.files.blobs["benchy.gcode"] = b";LAYER:0\nG1 X25 Y25 E1\n"
        platform.device_status = "Operational"
        await engine.request({"cmd": "print.add", "id": "benchy", "filename": "benchy.gcode"})
        await engine.request({"cmd": "print.start", "id": "benchy", "printer_id": engine.printers.values()[0].id})
        await read(engine, platform, "Printing")


@pytest.mark.parametrize("how", ["finished", "swapped for another file", "swapped while out of reach", "started from the library"])
async def test_a_held_cancel_never_reaches_the_next_print_which_gets_a_check_of_its_own(platform, how):
    started, release = held(platform, "confirmed")
    async with running_engine(platform, [20]) as (engine, events):
        printer_id = await _register_printer(engine)
        await read(engine, platform, "Printing")
        mid = await enable(engine, printer_id=printer_id, on_defect="cancel", cooldown_s=600)
        platform.failing = True
        await asyncio.wait_for(started.wait(), 3)
        await next_print(engine, platform, how)
        await until(lambda: platform.plugin_runtime.check.await_count == 2)
        [alert] = [e for e in events if e["event"] == "alert"]
        assert alert["action"] == "none" and not commands(platform)
        assert [message.split(",")[0] for message in messages(platform)] == ["No cancel sent"]
        assert not any(e["event"] == "warning" and "unchecked" in e["message"] for e in events)
        platform.failing = False
        release.set()
        await until(lambda: mid not in engine.watchdog.responding)
        assert set(commands(platform)) == {"cancel"}, "the next print's own alert was confirmed"


@pytest.mark.parametrize("change", ["printer.update", "printer.remove", "printer_id", "camera_id", "monitor.remove"])
async def test_a_held_cancel_goes_nowhere_once_the_monitor_watches_something_else(platform, change):
    started, _ = held(platform, "confirmed")
    async with running_engine(platform, [20, 20]) as (engine, events):
        printer_id = await _register_printer(engine)
        await engine.request({"cmd": "printer.add", "printer": {"name": "B", "provider": "octoprint", "config": {"base_url": "http://other", "api_key": "k"}}})
        mid = await enable(engine, printer_id=printer_id, on_defect="cancel")
        platform.failing = True
        await asyncio.wait_for(started.wait(), 3)
        platform.failing = False
        other = {"printer_id": engine.printers.values()[1].id, "camera_id": engine.cameras.values()[1].id}
        await engine.request({
            "printer.update": {"cmd": change, "id": printer_id, "patch": {"config": {"base_url": "http://new", "api_key": "k"}}},
            "printer.remove": {"cmd": change, "id": printer_id},
            "monitor.remove": {"cmd": change, "id": mid},
        }.get(change) or {"cmd": "monitor.update", "id": mid, "patch": {change: other[change]}})
        await until(lambda: mid not in engine.watchdog.responding)
        assert not commands(platform)
        assert [e["action"] for e in events if e["event"] == "alert"] == ([] if change == "monitor.remove" else ["none"])


@pytest.mark.parametrize("change", ["monitor.remove", "camera_id"])
async def test_a_monitor_changed_as_its_alert_fires_cancels_nothing_unchecked(platform, change):
    platform.plugin_runtime.check = AsyncMock(return_value="dismissed")
    async with running_engine(platform, [20, 20]) as (engine, _):
        mid = await enable(engine, printer_id=await _register_printer(engine), on_defect="cancel")
        command = {"cmd": "monitor.update", "patch": {"camera_id": engine.cameras.values()[1].id}} if change == "camera_id" else {"cmd": change}

        async def edit():
            platform.failing = False
            await engine.request({**command, "id": mid})

        as_an_alert_fires(engine, edit)
        platform.failing = True
        await until(lambda: not platform.failing and mid not in engine.watchdog.responding)
        assert not commands(platform)


async def test_a_cancel_held_while_a_printer_was_idle_never_reaches_the_print_started_on_it(platform):
    started, release = held(platform, "confirmed")
    async with running_engine(platform, [20]) as (engine, _):
        printer_id = await _register_printer(engine)
        await read(engine, platform, "Operational")
        mid = await enable(engine, printer_id=printer_id, on_defect="cancel", override=True)
        platform.failing = True
        await asyncio.wait_for(started.wait(), 3)
        platform.failing = False
        await next_print(engine, platform, "started from the library")
        release.set()
        await until(lambda: mid not in engine.watchdog.responding)
        assert not commands(platform)


@pytest.mark.parametrize("status, job", [("Printing", "cube.gcode"), ("Paused", "benchy.gcode")])
async def test_a_held_cancel_reads_the_printer_first_in_case_it_moved_on_since_the_last_poll(platform, monkeypatch, status, job):
    monkeypatch.setattr(watchdog.Watchdog, "poll_devices", AsyncMock(return_value=3600.0))
    started, release = held(platform, "confirmed")
    async with running_engine(platform, [20]) as (engine, _):
        printer_id = await _register_printer(engine)
        await read(engine, platform, "Printing")
        mid = await enable(engine, printer_id=printer_id, on_defect="cancel")
        platform.failing = True
        await asyncio.wait_for(started.wait(), 3)
        platform.failing = False
        platform.device_status, platform.device_job = status, job
        release.set()
        await until(lambda: mid not in engine.watchdog.responding)
        assert not commands(platform)


@pytest.mark.parametrize("offline", [False, True])
@pytest.mark.parametrize("before, after, restarted", [(40, 2, True), (0, 0, True), (40, 40, False), (40, 42, False)])
async def test_a_held_cancel_tells_a_reprint_from_the_next_object_on_the_plate(platform, klipper_stats, offline, before, after, restarted):
    started, release = held(platform, "confirmed")
    platform.device_progress = before
    cancel = "http://kl/printer/print/cancel"
    platform.responses[cancel] = (200, {"result": "ok"})
    klipper_stats.update(state="printing", filename="cube.gcode", print_duration=60, info={"current_layer": 12})
    async with running_engine(platform, [20]) as (engine, _):
        await engine.request({"cmd": "printer.add", "printer": {"name": "P", "provider": "klipper", "config": {"base_url": "http://kl"}}})
        printer = engine.printers.values()[0]
        await engine.watchdog.refresh(printer)
        mid = await enable(engine, printer_id=printer.id, on_defect="cancel")
        platform.failing = True
        await asyncio.wait_for(started.wait(), 3)
        platform.failing = False
        if offline:
            klipper_stats.clear()
            await engine.watchdog.refresh(printer)
        platform.device_progress = after
        klipper_stats.update(state="printing", filename="cube.gcode", print_duration=65, info={"current_layer": 1})
        release.set()
        await until(lambda: mid not in engine.watchdog.responding)
        assert platform.http_calls.count(("POST", cancel)) == (0 if restarted else 1)


@pytest.mark.parametrize("stood_down", ["paused by hand", "switched off"])
async def test_a_held_cancel_stays_withdrawn_when_the_monitor_watches_again(platform, stood_down):
    started, release = held(platform, "confirmed")
    async with running_engine(platform, [20]) as (engine, _):
        mid = await enable(engine, printer_id=await _register_printer(engine), on_defect="cancel")
        platform.failing = True
        await asyncio.wait_for(started.wait(), 3)
        platform.failing = False
        for on in (False, True):
            if stood_down == "switched off":
                await engine.request({"cmd": "monitor.update", "id": mid, "patch": {"enabled": on}})
            else:
                await read(engine, platform, "Printing" if on else "Paused")
        release.set()
        await until(lambda: mid not in engine.watchdog.responding)
        assert not commands(platform)


@pytest.mark.parametrize("withdrawn", ["switched off", "paused for another monitor"])
async def test_a_cancel_withdrawn_as_its_alert_fires_is_never_sent(platform, withdrawn):
    platform.plugin_runtime.check = AsyncMock(return_value="confirmed")
    async with running_engine(platform, [20]) as (engine, _):
        printer_id = await _register_printer(engine)
        mid = await enable(engine, printer_id=printer_id, on_defect="cancel")

        async def withdraw():
            if withdrawn == "switched off":
                for on in (False, True):
                    await engine.request({"cmd": "monitor.update", "id": mid, "patch": {"enabled": on}})
            else:
                await engine.watchdog._act(engine.monitors[mid], lambda: "pause", read_first=False)

        as_an_alert_fires(engine, withdraw)
        platform.failing = True
        await until(lambda: engine.monitors[mid].get("last_verification") and mid not in engine.watchdog.responding)
        assert "cancel" not in commands(platform)


async def test_a_print_swapped_in_during_an_outage_gets_a_grace_period_and_a_pause_of_its_own(platform, quick_faults, monkeypatch):
    monkeypatch.setattr(watchdog.Watchdog, "poll_devices", AsyncMock(return_value=3600.0))
    async with running_engine(platform, [20]) as (engine, events):
        await engine.request({"cmd": "settings.update", "patch": {"fault_grace_s": 0.15}})
        printer_id = await _register_printer(engine)
        await read(engine, platform, "Printing")
        await engine.request({"cmd": "monitor.update", "id": next(iter(engine.monitors)), "patch": {"printer_id": printer_id, "pause_on_camera_loss": True}})
        engine.cameras.values()[0].frame_source.online = False
        platform.device_job = "cube.gcode"
        await until(lambda: commands(platform))
        assert commands(platform) == ["pause"]
        assert sum(e["event"] == "warning" and "is offline" in e["message"] for e in events) == 2


async def test_a_camera_loss_pause_does_not_follow_another_monitors_cancel(platform, quick_faults):
    platform.action_delay_s = 0.3
    platform.plugin_runtime.check = AsyncMock(return_value="confirmed")
    async with running_engine(platform, [20, 20]) as (engine, _):
        await engine.request({"cmd": "settings.update", "patch": {"fault_grace_s": 0.1}})
        printer_id = await _register_printer(engine)
        await enable(engine, printer_id=printer_id, on_defect="cancel", cooldown_s=600)
        await engine.request({"cmd": "monitor.update", "id": list(engine.monitors)[1], "patch": {"printer_id": printer_id, "pause_on_camera_loss": True}})
        platform.failing = True
        await until(lambda: commands(platform))
        platform.failing = False
        engine.cameras.values()[1].frame_source.online = False
        await until(lambda: len(engine.watchdog.responding) == 2)
        await until(lambda: not engine.watchdog.responding)
        assert commands(platform) == ["cancel"]


async def test_two_prints_alerting_at_once_each_keep_their_own_record(platform):
    platform.plugin_runtime.check = AsyncMock(return_value="confirmed")
    http, sending, answer = platform.http, asyncio.Event(), asyncio.Event()

    async def slow_notifier(method, url, **request):
        if url == "http://ntfy/topic":
            sending.set()
            await answer.wait()
        return await http(method, url, **request)

    platform.http = slow_notifier
    async with running_engine(platform, [20]) as (engine, _):
        mid = await enable(engine, printer_id=await _register_printer(engine), on_defect="cancel", cooldown_s=600)
        await read(engine, platform, "Printing")
        platform.failing = True
        await asyncio.wait_for(sending.wait(), 3)
        await engine.request({"cmd": "monitor.update", "id": mid, "patch": {"on_defect": "pause"}})
        platform.device_progress = 3.0
        await next_print(engine, platform, "swapped for another file")
        await until(lambda: commands(platform) == ["cancel", "pause"])
        platform.failing = False
        answer.set()
        await until(lambda: mid not in engine.watchdog.responding)
        assert sorted((kept["action"], kept["progress"], kept["on_defect"]) for kept in engine.reviews.alert_frames(mid)) == [("cancel", 40.0, "cancel"), ("pause", 3.0, "pause")]


async def test_a_notifier_still_answering_for_the_last_print_does_not_leave_the_next_one_unprotected(platform):
    platform.plugin_runtime.check = AsyncMock(return_value="confirmed")
    http, sending, answer = platform.http, asyncio.Event(), asyncio.Event()

    async def slow_notifier(method, url, **request):
        if url == "http://ntfy/topic":
            sending.set()
            await answer.wait()
        return await http(method, url, **request)

    platform.http = slow_notifier
    async with running_engine(platform, [20]) as (engine, _):
        printer_id = await _register_printer(engine)
        await read(engine, platform, "Printing")
        await enable(engine, printer_id=printer_id, on_defect="cancel", cooldown_s=600)
        platform.failing = True
        await asyncio.wait_for(sending.wait(), 3)
        await next_print(engine, platform, "finished")
        await until(lambda: len(commands(platform)) == 2)
        answer.set()


@pytest.mark.parametrize("choice", [{"timeout_s": 45}, {"identify": True}])
@pytest.mark.parametrize("action", ["none", "cancel"])
async def test_changing_how_long_to_wait_or_what_to_name_keeps_the_answer_on_its_way(platform, choice, action):
    started, release = held(platform)
    async with running_engine(platform, [20]) as (engine, _):
        mid = await enable(engine, printer_id=await _register_printer(engine), on_defect=action)
        platform.failing = True
        await asyncio.wait_for(started.wait(), 3)
        platform.failing = False
        await choose(engine, mid, **choice)
        release.set()
        await until(lambda: engine.monitors[mid].get("last_verification") == "dismissed" and mid not in engine.watchdog.responding)
        assert not commands(platform) and not _pushes(platform)


async def test_turning_the_last_check_off_stops_a_queued_one_sharing_its_picture(platform):
    _, release = held(platform)
    async with running_engine(platform, [20, 20, 20]) as (engine, events):
        for mid in engine.monitors:
            await engine.request({"cmd": "monitor.update", "id": mid, "patch": {"notify": True, "consecutive": 1}})
            await choose(engine, mid, verifier="second-opinion", verify=False, identify=True)
        check = platform.plugin_runtime.check
        platform.failing = True
        await until(lambda: sum(e["event"] == "alert" for e in events) == 3 and check.await_count == 2)
        platform.failing = False
        [queued] = set(engine.monitors) - {call.args[2]["monitor_id"] for call in check.await_args_list}
        await choose(engine, queued, identify=False)
        release.set()
        await until(lambda: len(_pushes(platform)) == 3)
        assert check.await_count == 2


async def test_a_print_paused_by_hand_during_the_check_is_left_paused(platform):
    started, release = held(platform, "confirmed")
    async with running_engine(platform, [20]) as (engine, _):
        await enable(engine, printer_id=await _register_printer(engine), on_defect="cancel")
        platform.failing = True
        await asyncio.wait_for(started.wait(), 3)
        await read(engine, platform, "Paused")
        release.set()
        await until(lambda: _pushes(platform))
        assert not commands(platform) and messages(platform)[0].startswith("No cancel sent")


@pytest.mark.parametrize("before, after", [("pause", "cancel"), ("cancel", "pause")])
async def test_an_edit_during_the_check_can_only_soften_the_action(platform, before, after):
    started, release = held(platform, "confirmed")
    async with running_engine(platform, [20]) as (engine, _):
        mid = await enable(engine, printer_id=await _register_printer(engine), on_defect=before)
        platform.failing = True
        await asyncio.wait_for(started.wait(), 3)
        await engine.request({"cmd": "monitor.update", "id": mid, "patch": {"on_defect": after}})
        release.set()
        await until(lambda: commands(platform))
        assert commands(platform) == ["pause"]


async def test_renaming_a_monitor_during_the_check_does_not_throw_the_answer_away(platform):
    started, release = held(platform)
    async with running_engine(platform, [20]) as (engine, _):
        mid = await enable(engine, printer_id=await _register_printer(engine), on_defect="cancel")
        platform.failing = True
        await asyncio.wait_for(started.wait(), 3)
        await engine.request({"cmd": "monitor.update", "id": mid, "patch": {"name": "Workshop"}})
        release.set()
        await until(lambda: mid not in engine.watchdog.responding)
        assert engine.monitors[mid]["last_verification"] == "dismissed" and not commands(platform)


async def test_an_action_with_no_printer_to_take_it_shares_no_pictures(platform):
    platform.plugin_runtime.check = AsyncMock(return_value="dismissed")
    async with running_engine(platform, [20]) as (engine, events):
        await enable(engine, on_defect="cancel", notify=False)
        platform.failing = True
        await until(lambda: any(e["event"] == "alert" for e in events))
        await asyncio.sleep(0.1)
        platform.plugin_runtime.check.assert_not_awaited()


@pytest.mark.parametrize("change", [{"notify": False}, None])
async def test_a_monitor_muted_or_removed_while_its_picture_is_encoded_sends_no_push(platform, change):
    encoding, done = asyncio.Event(), asyncio.Event()

    async def encode(*args, **kwargs):
        encoding.set()
        await done.wait()
        return b"jpeg"

    async with running_engine(platform, [20]) as (engine, _):
        await engine.request({"cmd": "settings.update", "patch": {"feedback": "off"}})
        mid = await enable(engine)
        platform.encode_jpeg = encode
        platform.failing = True
        await asyncio.wait_for(encoding.wait(), 3)
        await engine.request({"cmd": "monitor.update", "id": mid, "patch": change} if change else {"cmd": "monitor.remove", "id": mid})
        done.set()
        await until(lambda: mid not in engine.watchdog.responding)
        assert not _pushes(platform)


@pytest.fixture
def quick_faults(monkeypatch):
    monkeypatch.setattr(watchdog, "WATCH_TICK_S", 0.02)
    monkeypatch.setattr(watchdog, "GRACE_MIN_S", 0.0)


@pytest.mark.parametrize("answer", ["dismissed", "confirmed"])
@pytest.mark.parametrize("read_back", ["quick", "slow"])
async def test_losing_the_camera_pauses_a_print_whose_alert_is_still_being_checked(platform, quick_faults, answer, read_back):
    started, release = held(platform, answer)
    platform.action_delay_s = 0.2 if read_back == "slow" else 0.0
    async with running_engine(platform, [20]) as (engine, _):
        await engine.request({"cmd": "settings.update", "patch": {"fault_grace_s": 0.1}})
        mid = await enable(engine, printer_id=await _register_printer(engine), on_defect="cancel", pause_on_camera_loss=True)
        platform.failing = True
        await asyncio.wait_for(started.wait(), 3)
        engine.cameras.values()[0].frame_source.online = False
        await until(lambda: commands(platform))
        assert mid in engine.watchdog.responding, "the alert's own response is still running"
        release.set()
        await until(lambda: mid not in engine.watchdog.responding)
        assert commands(platform) == ["pause"], "the alert's cancel followed a pause the printer had taken"


async def test_switching_to_alert_only_after_a_refusal_still_reports_the_failed_cancel(platform, monkeypatch):
    monkeypatch.setattr(watchdog, "ACT_RETRY_S", 0.2)
    platform.reject_actions = True
    platform.plugin_runtime.check = AsyncMock(return_value="confirmed")
    async with running_engine(platform, [20]) as (engine, events):
        mid = await enable(engine, printer_id=await _register_printer(engine), on_defect="cancel")
        platform.failing = True
        await until(lambda: commands(platform))
        platform.failing = False
        await engine.request({"cmd": "monitor.update", "id": mid, "patch": {"on_defect": "none"}})
        await until(lambda: messages(platform))
        assert commands(platform) == ["cancel"]
        assert [e["action"] for e in events if e["event"] == "alert"] == ["failed"]
        assert messages(platform) == ["AUTOMATIC CANCEL FAILED, check the printer"]


async def test_a_printer_refusing_the_cancel_is_still_paused_once_the_camera_is_lost(platform, quick_faults, monkeypatch):
    monkeypatch.setattr(watchdog, "ACT_RETRY_S", 0.2)
    platform.plugin_runtime.check = AsyncMock(return_value="confirmed")
    http = platform.http

    async def no_cancels(method, url, **request):
        platform.reject_actions = (request.get("json") or {}).get("command") == "cancel"
        return await http(method, url, **request)

    platform.http = no_cancels
    async with running_engine(platform, [20]) as (engine, _):
        await engine.request({"cmd": "settings.update", "patch": {"fault_grace_s": 0.1}})
        await enable(engine, printer_id=await _register_printer(engine), on_defect="cancel", pause_on_camera_loss=True)
        platform.failing = True
        await until(lambda: commands(platform))
        engine.cameras.values()[0].frame_source.online = False
        await until(lambda: commands(platform)[-1] == "pause")
        assert commands(platform) == ["cancel", "cancel", "cancel", "pause"]


async def test_a_slow_warning_about_a_failed_pause_does_not_hold_back_a_confirmed_cancel(platform, quick_faults, monkeypatch):
    monkeypatch.setattr(watchdog, "ACT_RETRY_S", 0.02)
    started, release = held(platform, "confirmed")
    http, warning, answer = platform.http, asyncio.Event(), asyncio.Event()

    async def slow_notifier(method, url, **request):
        if url == "http://ntfy/topic" and request["data"].startswith(b"AUTOMATIC PAUSE FAILED"):
            warning.set()
            await answer.wait()
        return await http(method, url, **request)

    platform.http, platform.reject_actions = slow_notifier, True
    async with running_engine(platform, [20]) as (engine, _):
        await engine.request({"cmd": "settings.update", "patch": {"fault_grace_s": 0.1}})
        await enable(engine, printer_id=await _register_printer(engine), on_defect="cancel", pause_on_camera_loss=True)
        platform.failing = True
        await asyncio.wait_for(started.wait(), 3)
        engine.cameras.values()[0].frame_source.online = False
        await asyncio.wait_for(warning.wait(), 3)
        platform.reject_actions = False
        release.set()
        await until(lambda: commands(platform)[-1] == "cancel")
        answer.set()


async def test_a_dismissed_alert_still_being_saved_does_not_hold_back_a_camera_loss_pause(platform, quick_faults):
    platform.plugin_runtime.check = AsyncMock(return_value="dismissed")
    saving, saved = asyncio.Event(), asyncio.Event()
    store = platform.files.store

    async def slow_store(*args):
        saving.set()
        await saved.wait()
        return await store(*args)

    async with running_engine(platform, [20]) as (engine, _):
        await engine.request({"cmd": "settings.update", "patch": {"fault_grace_s": 0.1, "feedback": "off"}})
        await enable(engine, printer_id=await _register_printer(engine), on_defect="cancel", pause_on_camera_loss=True)
        platform.files.store = slow_store
        platform.failing = True
        await asyncio.wait_for(saving.wait(), 3)
        engine.cameras.values()[0].frame_source.online = False
        await until(lambda: commands(platform))
        assert commands(platform) == ["pause"]
        saved.set()


@pytest.mark.parametrize("answer", ["dismissed", "confirmed"])
async def test_a_monitor_that_pauses_leaves_a_gap_between_checks_whatever_its_cooldown(platform, monkeypatch, answer):
    monkeypatch.setattr(watchdog, "NOTIFY_COOLDOWN_S", 0.4)
    http, asked = platform.http, []

    async def pausing(method, url, **request):
        if method == "POST" and url.endswith("/api/job"):
            platform.device_status = "Paused"
        return await http(method, url, **request)

    async def check(*args):
        asked.append(asyncio.get_running_loop().time())
        return answer

    platform.http, platform.plugin_runtime.check = pausing, check
    async with running_engine(platform, [30]) as (engine, _):
        mid = await enable(engine, printer_id=await _register_printer(engine), on_defect="pause", cooldown_s=0)
        platform.failing = True
        for checks in (1, 2, 3):
            await until(lambda: len(asked) == checks and mid not in engine.watchdog.responding)
            await read(engine, platform, "Printing")
        assert all(later - earlier > 0.35 for earlier, later in zip(asked, asked[1:]))
        assert commands(platform) == (["pause"] * 3 if answer == "confirmed" else [])


async def test_a_slow_check_does_not_leave_the_next_alert_unchecked(platform, monkeypatch):
    monkeypatch.setattr(watchdog, "NOTIFY_COOLDOWN_S", 0.8)

    async def slow(*args):
        await asyncio.sleep(0.7)
        return "dismissed"

    platform.plugin_runtime.check = AsyncMock(side_effect=slow)
    async with running_engine(platform, [30]) as (engine, _):
        await enable(engine, cooldown_s=1)
        platform.failing = True
        await until(lambda: platform.plugin_runtime.check.await_count >= 3)
        assert not _pushes(platform)


async def test_a_third_alert_waits_for_a_free_check_instead_of_pausing_unchecked(platform):
    started, release = held(platform)
    async with running_engine(platform, [20, 20, 20]) as (engine, events):
        printer_id = await _register_printer(engine)
        for mid in list(engine.monitors):
            await engine.request({"cmd": "monitor.update", "id": mid, "patch": {"consecutive": 1, "printer_id": printer_id, "on_defect": "pause"}})
            await choose(engine, mid, verifier="second-opinion")
        platform.failing = True
        await until(lambda: len(engine.watchdog.responding) == 3 and platform.plugin_runtime.check.await_count == 2)
        release.set()
        await until(lambda: sum(e["event"] == "alert" for e in events) == 3)
        assert platform.plugin_runtime.check.await_count == 3 and not commands(platform)


async def test_an_alert_still_queued_when_its_print_ends_is_checked_without_the_next_prints_data(platform):
    started, release = held(platform)
    async with running_engine(platform, [20, 20, 20]) as (engine, events):
        printer_id = await _register_printer(engine)
        await read(engine, platform, "Printing")
        for mid in engine.monitors:
            await engine.request({"cmd": "monitor.update", "id": mid, "patch": {"notify": True, "consecutive": 1, "printer_id": printer_id}})
            await choose(engine, mid, verifier="second-opinion")
        platform.failing = True
        await until(lambda: sum(e["event"] == "alert" for e in events) == 3 and platform.plugin_runtime.check.await_count == 2)
        platform.failing = False
        platform.device_progress = 3.0
        await read(engine, platform, "Printing", "cube.gcode")
        release.set()
        await until(lambda: platform.plugin_runtime.check.await_count == 3)
        asked = [call.args[2] for call in platform.plugin_runtime.check.await_args_list]
        assert [evidence["progress"] for evidence in asked] == [40.0, 40.0, None]
        assert asked[2]["jpeg"] and not asked[2]["latest_jpeg"]


async def test_a_busy_hub_does_not_cut_a_check_short(platform, monkeypatch):
    platform.plugin_runtime = WasmPluginRuntime()
    platform.responses[CLOUD] = (200, {"choices": [{"finish_reason": "stop", "message": {"content": "dismissed"}}]})
    monkeypatch.setattr(server_plugins, "QUEUE_TIMEOUT_S", 0.0)
    async with running_engine(platform, [20]) as (engine, _):
        mid = await enable(engine, printer_id=await _register_printer(engine), on_defect="cancel")
        platform.failing = True
        await until(lambda: engine.monitors[mid].get("last_verification"))
        assert engine.monitors[mid]["last_verification"] == "dismissed" and not commands(platform)


async def test_the_whole_time_allowed_is_the_endpoints_to_use(platform):
    platform.plugin_runtime.check = AsyncMock(side_effect=[{"http": {"method": "POST", "url": CLOUD, "json": {}}}, "dismissed"])
    platform.responses[CLOUD] = (200, {})
    async with running_engine(platform, [20]) as (engine, _):
        mid = await enable(engine)
        chosen = engine.monitors[mid]["verification"]
        for asked, kept in ((5, 10), (45, 45), (600, 60)):
            await choose(engine, mid, timeout_s=asked)
            assert engine.monitors[mid]["verification"] == platform.state["monitors"][0]["verification"] == {**chosen, "timeout_s": kept}
        with pytest.raises(RuntimeError, match="timeout_s"):
            await choose(engine, mid, timeout_s="long")
        platform.failing = True
        await until(lambda: engine.monitors[mid].get("last_verification") == "dismissed")
        [outbound] = [r for r in platform.http_requests if r["url"] == CLOUD]
        assert outbound["timeout"] == 60


@pytest.mark.parametrize("invalid", [{"note": "{{secret.api_key}}"}, {"note": "x" * 401}, {"image": "https://example.com"}, {"image": "data:image/jpeg;base64,AA=="}])
def test_references_cannot_supply_secret_placeholders_or_remote_images(invalid):
    with pytest.raises((ValueError, OSError)):
        verification._context(invalid)


async def test_dismissing_one_alert_never_uses_up_the_next_push(platform):
    platform.plugin_runtime.check = AsyncMock(return_value="dismissed")
    async with running_engine(platform, [20]) as (engine, _):
        await enable(engine, cooldown_s=0)
        platform.failing = True
        await until(lambda: _pushes(platform))
        platform.plugin_runtime.check.assert_awaited_once()
        assert len(_pushes(platform)) == 1


async def test_a_dismissed_push_leaves_the_next_prints_alert_to_its_own_check(platform):
    platform.plugin_runtime.check = AsyncMock(return_value="dismissed")
    async with running_engine(platform, [20]) as (engine, _):
        printer_id = await _register_printer(engine)
        await read(engine, platform, "Printing")
        mid = await enable(engine, printer_id=printer_id, cooldown_s=600)
        platform.failing = True
        await until(lambda: engine.monitors[mid].get("last_verification"))
        await next_print(engine, platform, "finished")
        await until(lambda: platform.plugin_runtime.check.await_count == 2)
        assert not _pushes(platform)


def held(platform, answer="dismissed"):
    """Has every check wait to be released before it answers."""
    started, release = asyncio.Event(), asyncio.Event()

    async def delayed(*args):
        started.set()
        await release.wait()
        return answer

    platform.plugin_runtime.check = AsyncMock(side_effect=delayed)
    return started, release


@pytest.mark.parametrize("read_idle", ["as the alert fires", "during the check"])
async def test_a_check_from_the_last_print_does_not_hold_back_the_next_ones_alert(platform, read_idle):
    started, release = held(platform)
    async with running_engine(platform, [20]) as (engine, events):
        printer_id = await _register_printer(engine)
        printer = engine.printers.get(printer_id)
        await engine.watchdog.refresh(printer)
        mid = await enable(engine, printer_id=printer_id)

        async def read(status):
            platform.device_status = status
            await engine.watchdog.refresh(printer)

        if read_idle == "as the alert fires":
            as_an_alert_fires(engine, lambda: read("Operational"))
        platform.failing = True
        await asyncio.wait_for(started.wait(), 3)
        await until(lambda: mid not in engine.watchdog.responding)
        if read_idle == "during the check":
            await read("Operational")
        await read("Printing")
        await until(lambda: platform.plugin_runtime.check.await_count == 2)
        assert sum(event["event"] == "alert" for event in events) == 2
        release.set()
        await until(lambda: engine.monitors[mid].get("last_verification"))
        assert not _pushes(platform)


async def test_stopping_the_hub_during_a_check_sends_the_push_unchecked(platform):
    started, _ = held(platform)
    async with running_engine(platform, [20]) as (engine, _):
        await enable(engine)
        platform.failing = True
        await asyncio.wait_for(started.wait(), 3)
        assert not _pushes(platform)
    assert len(_pushes(platform)) == 1


async def test_a_notifier_that_never_answers_does_not_hold_up_a_stop(platform, monkeypatch):
    monkeypatch.setattr(watchdog, "CLOSE_PUSH_S", 0.2)
    started, _ = held(platform)
    answer = platform.http

    async def http(method, url, **request):
        if url == "http://ntfy/topic":
            await asyncio.Event().wait()
        return await answer(method, url, **request)

    platform.http = http
    engine = Engine(platform)
    await engine.start()
    await engine.request({"cmd": "camera.add", "name": "c", "source": {"kind": "fake", "fps": 20}})
    await engine.request({"cmd": "monitor.add", "monitor": {"camera_id": engine.cameras.values()[0].id}})
    await enable(engine)
    platform.failing = True
    await asyncio.wait_for(started.wait(), 3)
    async with asyncio.timeout(2):
        await engine.stop()


async def test_another_printers_news_leaves_a_check_on_an_idle_one_alone(platform):
    platform.device_status = "Operational"
    started, release = held(platform)
    async with running_engine(platform, [20]) as (engine, events):
        printer_id = await _register_printer(engine)
        await engine.watchdog.refresh(engine.printers.get(printer_id))
        mid = await enable(engine, printer_id=printer_id, override=True, cooldown_s=0)
        platform.failing = True
        await asyncio.wait_for(started.wait(), 3)
        for _ in range(3):
            engine.watchdog.follow_printers()
            await asyncio.sleep(0.1)
        assert sum(event["event"] == "alert" for event in events) >= 2
        assert platform.plugin_runtime.check.await_count == 1 and not _pushes(platform)
        release.set()


async def test_a_saved_selection_survives_a_restart_but_a_camera_removal_clears_it(platform):
    async with running_engine(platform, [20]) as (engine, _):
        mid = await enable(engine)
    async with running_engine(platform, []) as (engine, _):
        monitor = engine.monitors[mid]
        assert monitor["verification"] == {"verifier": "second-opinion", "context_plugin": "layer-supports", "identify": False, "verify": True, "timeout_s": 20}
        await engine.request({"cmd": "camera.remove", "id": monitor["camera_id"]})
        assert "verification" not in engine.monitors[mid]


async def identify(engine, mid, *, verify=False):
    await choose(engine, mid, verifier="second-opinion", identify=True, verify=verify)


async def test_a_suspected_type_reaches_the_matching_history_snapshot_push_and_restart(platform):
    platform.plugin_runtime = WasmPluginRuntime()
    platform.responses[CLOUD] = (200, {"choices": [{"finish_reason": "stop", "message": {"content": "spaghetti"}}]})
    async with running_engine(platform, [20]) as (engine, events):
        mid = await enable(engine)
        await identify(engine, mid, verify=True)
        platform.failing = True
        await until(lambda: _pushes(platform))
        platform.failing = False
        await until(lambda: mid not in engine.watchdog.responding)
        [message] = [r["headers"]["Message"] for r in platform.http_requests if r["url"] == "http://ntfy/topic"]
        assert "Suspected failure: spaghetti" in message and "Loose strands" in message
        assert len([r for r in platform.http_requests if r["url"] == CLOUD]) == 1
        [diagnosis] = [e for e in events if e["event"] == "diagnosis"]
        [history] = await engine.request({"cmd": "history.get", "monitor_id": mid})
        assert diagnosis["ts"] == history["snaps"][0]["ts"] == history["alerts"][0]["ts"]
        assert history["snaps"][0]["diagnosis"] == history["alerts"][0]["diagnosis"]
    async with running_engine(platform, []) as (engine, _):
        [history] = await engine.request({"cmd": "history.get", "monitor_id": mid})
        assert history["snaps"][0]["diagnosis"]["failure_type"] == "spaghetti"


@pytest.mark.parametrize("answer", ["dismissed", "unsure", {"verdict": "confirmed", "failure_type": "private text"}])
async def test_identification_alone_cannot_suppress_push_or_export_provider_text(platform, answer):
    platform.plugin_runtime.check = AsyncMock(return_value=answer)
    async with running_engine(platform, [20]) as (engine, events):
        mid = await enable(engine)
        await identify(engine, mid)
        platform.failing = True
        await until(lambda: _pushes(platform))
        assert any(e["event"] == "diagnosis" and e["failure_type"] == "unknown" for e in events)
        assert "private text" not in json.dumps(events)


@pytest.mark.parametrize("action", ["pause", "cancel", "none"])
async def test_background_diagnosis_never_delays_printer_or_its_push_and_works_with_push_off(platform, action):
    from test_engine import _register_printer
    started, release = asyncio.Event(), asyncio.Event()

    async def delayed(*args):
        started.set()
        await release.wait()
        return {"verdict": "confirmed", "failure_type": "warping"}

    platform.plugin_runtime.check = AsyncMock(side_effect=delayed)
    async with running_engine(platform, [20]) as (engine, events):
        pid = await _register_printer(engine)
        mid = await enable(engine, printer_id=pid, on_defect=action)
        if action == "none":
            await engine.request({"cmd": "monitor.update", "id": mid, "patch": {"notify": False}})
        await identify(engine, mid)
        platform.failing = True
        await asyncio.wait_for(started.wait(), 3)
        if action != "none":
            await until(lambda: _pushes(platform))
            assert platform.action_started.is_set()
        platform.failing = False
        release.set()
        await until(lambda: any(e["event"] == "diagnosis" and e["failure_type"] == "warping" for e in events))
        assert len(_pushes(platform)) == int(action != "none")


async def test_turning_both_options_off_skips_the_worker(platform):
    platform.plugin_runtime.check = AsyncMock(return_value="dismissed")
    async with running_engine(platform, [20]) as (engine, _):
        mid = await enable(engine)
        with pytest.raises(RuntimeError, match="identify failures"):
            await choose(engine, mid, identify="false")
        await choose(engine, mid, verify=False, identify=False)
        platform.failing = True
        await until(lambda: _pushes(platform))
        platform.plugin_runtime.check.assert_not_awaited()
