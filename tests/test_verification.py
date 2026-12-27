"""Exercise the notification decision through the hub protocol and the shipped workers."""

from __future__ import annotations

import asyncio
import json
from unittest.mock import AsyncMock

import pytest
from fakes import FakePlatform
from test_engine import _pushes, _register_printer, as_an_alert_fires, running_engine, until
from test_second_opinion import CLOUD, installed

from printguard.engine import verification, watchdog
from printguard.engine.engine import Engine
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


async def enable(engine, **patch):
    mid = next(iter(engine.monitors))
    await engine.request({"cmd": "monitor.update", "id": mid, "patch": {"notify": True, "consecutive": 1, **patch}})
    await engine.request({"cmd": "monitor.verification", "id": mid, "verifier": "second-opinion", "context_plugin": "layer-supports"})
    return mid


async def test_a_real_check_uses_the_matching_layer_without_broadcasting_private_data(platform):
    platform.plugin_runtime = WasmPluginRuntime()
    platform.responses[CLOUD] = (200, {"choices": [{"finish_reason": "stop", "message": {"content": "dismissed"}}], "id": "private-reply"})
    http = platform.http
    stats = {"state": "standby"}

    async def moonraker(method, url, **kwargs):
        if "/printer/objects/query" in url:
            return 200, {"result": {"status": {"print_stats": stats}}}
        if url.endswith("/server/files/upload"):
            stats.update(state="printing", filename="cube.gcode", info={"current_layer": 1, "total_layer": 2})
            return 201, {"print_started": True}
        return await http(method, url, **kwargs)

    platform.http = moonraker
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
        monkeypatch.setattr(verification, "DEADLINE_S", 0.25)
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
            await engine.request({"cmd": "monitor.verification", "id": mid, "verifier": "second-opinion", "context_plugin": "second-opinion"})
        await engine.request({"cmd": "monitor.update", "id": mid, "patch": {"camera_id": engine.cameras.values()[1].id}})
        assert "verification" not in engine.monitors[mid]


@pytest.mark.parametrize("action", ["pause", "cancel"])
async def test_printer_actions_always_bypass_the_verifier(platform, action):
    platform.plugin_runtime.check = AsyncMock(return_value="dismissed")
    async with running_engine(platform, [20]) as (engine, _):
        from test_engine import _register_printer
        pid = await _register_printer(engine)
        await enable(engine, printer_id=pid, on_defect=action)
        platform.failing = True
        await until(lambda: _pushes(platform))
        assert platform.action_started.is_set()
        platform.plugin_runtime.check.assert_not_awaited()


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


def held(platform):
    """Has every check wait to be released before it dismisses the alert."""
    started, release = asyncio.Event(), asyncio.Event()

    async def delayed(*args):
        started.set()
        await release.wait()
        return "dismissed"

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
        await until(lambda: not engine.watchdog._checking)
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
        assert sum(event["event"] == "alert" for event in events) >= 2 and mid in engine.watchdog._checking
        assert platform.plugin_runtime.check.await_count == 1 and not _pushes(platform)
        release.set()


async def test_a_saved_selection_survives_a_restart_but_a_camera_removal_clears_it(platform):
    async with running_engine(platform, [20]) as (engine, _):
        mid = await enable(engine)
    async with running_engine(platform, []) as (engine, _):
        monitor = engine.monitors[mid]
        assert monitor["verification"] == {"verifier": "second-opinion", "context_plugin": "layer-supports", "identify": False, "verify": True}
        await engine.request({"cmd": "camera.remove", "id": monitor["camera_id"]})
        assert "verification" not in engine.monitors[mid]


async def identify(engine, mid, *, verify=False):
    await engine.request({"cmd": "monitor.verification", "id": mid, "verifier": "second-opinion", "identify": True, "verify": verify})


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
        command = {"cmd": "monitor.verification", "id": mid, "verifier": "second-opinion", "verify": False, "identify": False}
        with pytest.raises(RuntimeError, match="identify failures"):
            await engine.request({**command, "identify": "false"})
        await engine.request(command)
        platform.failing = True
        await until(lambda: _pushes(platform))
        platform.plugin_runtime.check.assert_not_awaited()
