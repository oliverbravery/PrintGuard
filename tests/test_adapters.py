"""Adapter contracts: notifier payloads, integration request shapes,
multipart encoding, printer sanitisation and the vision score maths."""

from __future__ import annotations

import asyncio
import base64
import json as jsonlib
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from email.header import decode_header, make_header
from pathlib import Path
from types import SimpleNamespace
from typing import Any, AsyncIterator, Container

import httpx
import numpy as np
import pytest
from paho.mqtt.packettypes import PacketTypes
from paho.mqtt.reasoncodes import ReasonCode
from websockets.asyncio.server import serve

from printguard.engine import vision
from printguard.server.inference import load_assets
from fakes import model_assets
from printguard.engine.cameras import webrtc_endpoint, whep_endpoint
from printguard.engine.integrations import INTEGRATIONS, DeviceAction, DeviceState, DeviceStatus, IntegrationAdapter, PrintOutcome
from printguard.engine.integrations import bambu, creality, flashforge, klipper, octoprint
from printguard.engine.integrations.bambu import BambuAdapter
from printguard.engine.integrations.creality import CrealityAdapter
from printguard.engine.integrations.base import webcam_url
from printguard.engine.integrations.elegoo import ElegooAdapter
from printguard.engine.monitors import MONITOR_DEFAULTS, monitor_watching, persisted_monitor, sanitise_monitor
from printguard.engine.notifiers import NOTIFIERS
from printguard.engine.adapters import multipart_form
from printguard.engine.printers import sanitise_printer
from printguard.engine.registry import Printer, PrinterRegistry

JPEG = b"\xff\xd8demo-jpeg-bytes"


class RecordingHttp:
    """Platform HTTP stand-in that records every request it receives."""

    def __init__(self, status: int = 200, body: Any = None) -> None:
        self.status = status
        self.body = body
        self.calls: list[dict[str, Any]] = []

    async def __call__(self, method, url, *, headers=None, json=None, data=None, timeout=10.0, binary=False, max_bytes=None):
        if hasattr(data, "__aiter__"):
            data = b"".join([chunk async for chunk in data])
        self.calls.append(
            {"method": method, "url": url, "headers": headers or {}, "json": json, "data": data, "binary": binary, "max_bytes": max_bytes}
        )
        return self.status, self.body

    @property
    def last(self) -> dict[str, Any]:
        return self.calls[-1]


class RoutedHttp(RecordingHttp):
    """Recording stand-in answering each URL substring with its own status and body."""

    def __init__(self, routes: dict[str, tuple[int, Any]]) -> None:
        super().__init__()
        self.routes = routes

    async def __call__(self, method, url, **request):
        await super().__call__(method, url, **request)
        return next((answer for key, answer in self.routes.items() if key in url), (404, {}))


SIGN_IN_PAGE = (200, "<html>Sign in</html>")
NTFY_PUBLISHED = {"id": "sPs71M8A2T", "time": 1735941767, "expires": 1735985967, "event": "message", "topic": "t", "message": "Body"}
MOONRAKER_OK = {"result": "ok"}
OCTOPRINT_UPLOADED = {"files": {"local": {"name": "benchy.gcode"}}, "done": True, "effectiveSelect": True, "effectivePrint": True}
OCTOPRINT_HEATERS = {"temperature": {"tool0": {"actual": 209.6, "target": 210.0, "offset": 0}, "bed": {"actual": 60.2, "target": 60.0, "offset": 0}}}
ULTIMAKER_PRINTER = {
    "status": "printing",
    "heads": [{"extruders": [{"hotend": {"temperature": {"current": 214.9, "target": 215.0}}}, {"hotend": {"temperature": {"current": 25.0, "target": 0.0}}}]}],
    "bed": {"temperature": {"current": 60.1, "target": 60.0}},
}
ULTIMAKER_JOB = {"uuid": "6d1f3c2a-7e0b-4a8e-9b51-0c4d2e8f1a37", "name": "benchy", "state": "printing", "time_elapsed": 900, "time_total": 3600}


async def test_multipart_form_builds_a_well_formed_body() -> None:
    headers, chunks = multipart_form({"chat_id": "7", "caption": "T\nB"}, "photo", "snap.jpg", JPEG)
    body = b"".join([chunk async for chunk in chunks])
    assert headers["Content-Length"] == str(len(body))
    content_type = headers["Content-Type"]
    assert content_type.startswith("multipart/form-data; boundary=")
    boundary = content_type.split("boundary=")[1].encode()
    assert body.startswith(b"--" + boundary)
    assert body.endswith(b"--" + boundary + b"--\r\n")
    assert b'name="chat_id"\r\n\r\n7\r\n' in body
    assert b'name="caption"\r\n\r\nT\nB\r\n' in body
    assert b'name="photo"; filename="snap.jpg"' in body
    assert b"Content-Type: image/jpeg" in body
    assert JPEG in body


async def test_a_multipart_upload_holds_no_more_than_the_file_while_it_is_sent() -> None:
    """A 64 MB upload held 137 MB beside the file when the body was built as one buffer."""
    import tracemalloc

    size, announced = 64 * 1024 * 1024, []

    async def receive(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        head = (await reader.readuntil(b"\r\n\r\n")).decode().lower()
        length = int(head.split("content-length: ")[1].split("\r\n")[0])
        announced.append("transfer-encoding" in head)
        while length > 0:
            length -= len(await reader.read(min(length, 65536)))
        writer.write(b"HTTP/1.1 201 Created\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(receive, "127.0.0.1", 0)
    file = bytes(size)
    headers, body = multipart_form({"print": "true"}, "file", "big.gcode", file, "application/octet-stream")
    tracemalloc.start()
    try:
        async with httpx.AsyncClient() as client:
            sent = await client.post(f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}/", headers=headers, content=body, timeout=60)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
        server.close()
    assert sent.status_code == 201 and announced == [False]
    assert peak < size // 4, f"{peak // 1024 // 1024} MB was held beside a {size // 1024 // 1024} MB file"


async def test_multipart_form_sends_the_file_itself_and_never_a_copy_of_it() -> None:
    file = bytes(8 * 1024 * 1024)
    _, chunks = multipart_form({"print": "true"}, "file", "big.gcode", file, "application/octet-stream")
    sent = [chunk async for chunk in chunks]
    assert any(chunk is file for chunk in sent), "joining the parts into one body would hold the file twice more"


async def test_ntfy_attaches_snapshot_with_token() -> None:
    http = RecordingHttp(body=NTFY_PUBLISHED)
    await NOTIFIERS["ntfy"].send(http, {"url": "https://ntfy.sh/t", "token": "tk"}, "Title", "Body", JPEG)
    call = http.last
    assert (call["method"], call["url"]) == ("PUT", "https://ntfy.sh/t")
    assert call["data"] == JPEG
    assert call["headers"]["Title"] == "Title"
    assert call["headers"]["Message"] == "Body"
    assert call["headers"]["Filename"] == "snapshot.jpg"
    assert call["headers"]["Authorization"] == "Bearer tk"


async def test_ntfy_posts_text_without_snapshot() -> None:
    http = RecordingHttp(body=NTFY_PUBLISHED)
    await NOTIFIERS["ntfy"].send(http, {"url": "https://ntfy.sh/t"}, "Title", "Body", None)
    call = http.last
    assert call["method"] == "POST"
    assert call["data"] == b"Body"
    assert "Authorization" not in call["headers"]


@pytest.mark.parametrize("image", [JPEG, None])
async def test_ntfy_headers_carry_names_outside_ascii(image: bytes | None) -> None:
    http = RecordingHttp(body=NTFY_PUBLISHED)
    title, body = "PrintGuard: Küche № 2 defect (87%)", "Camera 'Küche' is offline,\nso it is not watched"
    await NOTIFIERS["ntfy"].send(http, {"url": "https://ntfy.sh/t"}, title, body, image)
    sent = httpx.Request(http.last["method"], http.last["url"], headers=http.last["headers"], content=http.last["data"])
    received = {name: str(make_header(decode_header(value))) for name, value in sent.headers.items()}
    assert received["title"] == title
    assert (received["message"] if image else sent.content.decode()) == body


async def test_ntfy_raises_on_rejection() -> None:
    with pytest.raises(RuntimeError, match="HTTP 403"):
        await NOTIFIERS["ntfy"].send(RecordingHttp(status=403), {"url": "u"}, "T", "B", None)


async def test_ntfy_sends_the_alert_as_text_when_the_server_takes_no_attachments() -> None:
    """A self-hosted ntfy without attachment-cache-dir and base-url answers an upload with 400."""

    class NoAttachments(RecordingHttp):
        async def __call__(self, method: str, url: str, **kwargs: Any) -> tuple[int, Any]:
            await super().__call__(method, url, **kwargs)
            if "Filename" in kwargs["headers"]:
                return 400, {"code": 40014, "http": 400, "error": "invalid request: attachments not allowed"}
            return 200, NTFY_PUBLISHED

    http = NoAttachments()
    with pytest.raises(RuntimeError, match="refused the snapshot with HTTP 400, so the alert was sent as text"):
        await NOTIFIERS["ntfy"].send(http, {"url": "https://ntfy.sh/t", "token": "tk"}, "Title", "Body", JPEG)
    attached, text = http.calls
    assert (attached["method"], attached["data"]) == ("PUT", JPEG)
    assert (text["method"], text["url"], text["data"]) == ("POST", "https://ntfy.sh/t", b"Body")
    assert text["headers"] == {"Title": "Title", "Priority": "urgent", "Tags": "rotating_light", "Authorization": "Bearer tk"}


async def test_ntfy_rejecting_the_text_too_is_a_rejection() -> None:
    http = RecordingHttp(status=403)
    with pytest.raises(RuntimeError, match="rejected the alert: HTTP 403"):
        await NOTIFIERS["ntfy"].send(http, {"url": "u"}, "T", "B", JPEG)
    assert [call["method"] for call in http.calls] == ["PUT", "POST"]


async def test_telegram_sends_photo_as_multipart() -> None:
    http = RecordingHttp(body={"ok": True})
    await NOTIFIERS["telegram"].send(http, {"bot_token": "12:ab", "chat_id": "77"}, "T", "B", JPEG)
    call = http.last
    assert call["url"] == "https://api.telegram.org/bot12:ab/sendPhoto"
    assert call["headers"]["Content-Type"].startswith("multipart/form-data")
    assert b'name="chat_id"\r\n\r\n77' in call["data"]
    assert b"T\nB" in call["data"]
    assert JPEG in call["data"]


async def test_telegram_text_message_without_snapshot() -> None:
    http = RecordingHttp(body={"ok": True})
    await NOTIFIERS["telegram"].send(http, {"bot_token": "12:ab", "chat_id": "77"}, "T", "B", None)
    call = http.last
    assert call["url"].endswith("/sendMessage")
    assert call["json"] == {"chat_id": "77", "text": "T\nB"}


async def test_telegram_surfaces_api_description() -> None:
    http = RecordingHttp(status=400, body={"ok": False, "description": "chat not found"})
    with pytest.raises(RuntimeError, match="chat not found"):
        await NOTIFIERS["telegram"].send(http, {"bot_token": "x", "chat_id": "0"}, "T", "B", None)


async def test_telegram_posts_into_a_forum_topic() -> None:
    http = RecordingHttp(body={"ok": True})
    await NOTIFIERS["telegram"].send(http, {"bot_token": "12:ab", "chat_id": "-1001", "topic_id": "42"}, "T", "B", None)
    assert http.last["json"]["message_thread_id"] == "42"
    await NOTIFIERS["telegram"].send(http, {"bot_token": "12:ab", "chat_id": "-1001", "topic_id": "42"}, "T", "B", JPEG)
    assert b'name="message_thread_id"\r\n\r\n42\r\n' in http.last["data"]
    await NOTIFIERS["telegram"].send(http, {"bot_token": "12:ab", "chat_id": "-1001", "topic_id": ""}, "T", "B", None)
    assert "message_thread_id" not in http.last["json"]


async def test_pushover_attaches_snapshot_as_multipart() -> None:
    http = RecordingHttp(body={"status": 1})
    await NOTIFIERS["pushover"].send(http, {"api_token": "ap", "user_key": "uk"}, "T", "B", JPEG)
    call = http.last
    assert (call["method"], call["url"]) == ("POST", "https://api.pushover.net/1/messages.json")
    assert call["headers"]["Content-Type"].startswith("multipart/form-data")
    assert b'name="token"\r\n\r\nap\r\n' in call["data"]
    assert b'name="user"\r\n\r\nuk\r\n' in call["data"]
    assert b'name="message"\r\n\r\nB\r\n' in call["data"]
    assert b'name="attachment"; filename="snapshot.jpg"' in call["data"]
    assert JPEG in call["data"]


async def test_pushover_posts_form_without_snapshot() -> None:
    http = RecordingHttp(body={"status": 1})
    await NOTIFIERS["pushover"].send(http, {"api_token": "ap", "user_key": "uk"}, "T", "B", None)
    call = http.last
    assert call["headers"]["Content-Type"] == "application/x-www-form-urlencoded"
    assert call["data"] == b"token=ap&user=uk&title=T&message=B&priority=1"


async def test_pushover_surfaces_api_errors() -> None:
    http = RecordingHttp(status=400, body={"status": 0, "errors": ["application token is invalid"]})
    with pytest.raises(RuntimeError, match="application token is invalid"):
        await NOTIFIERS["pushover"].send(http, {"api_token": "x", "user_key": "y"}, "T", "B", None)


async def test_pushover_sends_the_configured_priority() -> None:
    http = RecordingHttp(body={"status": 1})
    await NOTIFIERS["pushover"].send(http, {"api_token": "ap", "user_key": "uk", "priority": "-1"}, "T", "B", None)
    assert http.last["data"] == b"token=ap&user=uk&title=T&message=B&priority=-1"


async def test_pushover_keeps_a_numeric_priority() -> None:
    for value, expected in ((0, b"priority=0"), (-1, b"priority=-1")):
        http = RecordingHttp(body={"status": 1})
        await NOTIFIERS["pushover"].send(http, {"api_token": "ap", "user_key": "uk", "priority": value}, "T", "B", None)
        assert http.last["data"].endswith(expected), value


async def test_pushover_defaults_priority_when_unset_or_invalid() -> None:
    for config in (
        {"api_token": "ap", "user_key": "uk"},
        {"api_token": "ap", "user_key": "uk", "priority": ""},
        {"api_token": "ap", "user_key": "uk", "priority": "2"},
    ):
        http = RecordingHttp(body={"status": 1})
        await NOTIFIERS["pushover"].send(http, config, "T", "B", None)
        assert http.last["data"].endswith(b"priority=1"), config


async def test_discord_uploads_snapshot_with_payload_json() -> None:
    http = RecordingHttp(status=204)
    await NOTIFIERS["discord"].send(http, {"webhook_url": "https://discord.com/api/webhooks/1/a"}, "T", "B", JPEG)
    call = http.last
    assert jsonlib.dumps({"content": "**T**\nB", "allowed_mentions": {"parse": []}}).encode() in call["data"]
    assert b'filename="snapshot.jpg"' in call["data"]
    assert JPEG in call["data"]


async def test_discord_posts_json_without_snapshot() -> None:
    http = RecordingHttp(status=204)
    await NOTIFIERS["discord"].send(http, {"webhook_url": "https://discord.com/api/webhooks/1/a"}, "T", "B", None)
    assert http.last["json"] == {"content": "**T**\nB", "allowed_mentions": {"parse": []}}


async def test_discord_pings_nobody_a_monitor_is_named_after() -> None:
    http = RecordingHttp(status=204)
    for image in (None, JPEG):
        await NOTIFIERS["discord"].send(http, {"webhook_url": "https://discord.com/api/webhooks/1/a"}, "Defect on @everyone", "B", image)
        payload = http.last["json"] if image is None else jsonlib.loads(_field(http.last["data"], "payload_json"))
        assert payload == {"content": "**Defect on @everyone**\nB", "allowed_mentions": {"parse": []}}


async def test_discord_raises_on_rejection() -> None:
    with pytest.raises(RuntimeError, match="HTTP 404"):
        await NOTIFIERS["discord"].send(RecordingHttp(status=404), {"webhook_url": "u"}, "T", "B", None)


@pytest.mark.parametrize(
    ("provider", "config"),
    [
        ("ntfy", {"url": "https://proxy.example/topic"}),
        ("discord", {"webhook_url": "https://proxy.example/hook"}),
        ("telegram", {"bot_token": "12:ab", "chat_id": "77"}),
        ("pushover", {"api_token": "ap", "user_key": "uk"}),
    ],
)
@pytest.mark.parametrize("image", [None, JPEG])
async def test_a_notifier_answered_with_a_page_has_not_delivered(provider: str, config: dict[str, Any], image: bytes | None) -> None:
    """A topic or webhook URL behind an auth proxy answers 200 with its sign-in page, which counted as sent."""
    with pytest.raises(RuntimeError, match=f"{NOTIFIERS[provider].label} did not answer the alert like its API: HTTP 200"):
        await NOTIFIERS[provider].send(RecordingHttp(*SIGN_IN_PAGE), config, "T", "B", image)


async def test_discord_takes_the_message_a_waiting_webhook_answers_with() -> None:
    await NOTIFIERS["discord"].send(RecordingHttp(body={"id": "1", "channel_id": "2"}), {"webhook_url": "https://discord.com/api/webhooks/1/a?wait=true"}, "T", "B", None)


async def test_ntfy_that_refuses_the_snapshot_and_answers_the_text_with_a_page_has_not_delivered() -> None:
    class TextAnsweredWithAPage(RecordingHttp):
        async def __call__(self, method: str, url: str, **kwargs: Any) -> tuple[int, Any]:
            await super().__call__(method, url, **kwargs)
            return (400, {"code": 40014}) if "Filename" in kwargs["headers"] else SIGN_IN_PAGE

    with pytest.raises(RuntimeError, match="ntfy did not answer the alert like its API"):
        await NOTIFIERS["ntfy"].send(TextAnsweredWithAPage(), {"url": "https://proxy.example/topic"}, "T", "B", JPEG)


@pytest.mark.parametrize(
    ("provider", "config", "said"),
    [
        ("octoprint", {"base_url": "admin:hunter2pw@192.168.1.5:5000", "api_key": "k"}, "Base URL needs http:// or https:// at the start"),
        ("klipper", {"base_url": "192.168.1.60:7125"}, "Base URL needs http:// or https:// at the start"),
        ("prusa", {"base_url": "ftp://192.168.1.80", "password": "pw"}, "Base URL needs http:// or https:// at the start"),
        ("ntfy", {"url": "ntfy.sh/my-printers"}, "Topic URL needs http:// or https:// at the start"),
        ("discord", {"webhook_url": "discord.com/api/webhooks/1/a"}, "Webhook URL needs http:// or https:// at the start"),
    ],
)
def test_an_address_saved_without_its_scheme_is_refused(provider: str, config: dict[str, Any], said: str) -> None:
    """One with a password in it was stored and shown whole, since nothing recognised it as an address."""
    adapter = {**INTEGRATIONS, **NOTIFIERS}[provider]
    with pytest.raises(ValueError, match=said):
        adapter.require(config)
    adapter.require({**config, next(iter(config)): "HTTPS://192.168.1.5"})


async def test_native_delivers_with_snapshot_written_to_disk(monkeypatch) -> None:
    sent: list[Any] = []

    async def deliver(title: str, body: str, snapshot: Any) -> None:
        sent.append((title, body, snapshot))

    monkeypatch.setattr(NOTIFIERS["native"], "_deliver", deliver)
    await NOTIFIERS["native"].send(None, {}, "Title", "Body", JPEG)
    title, body, snapshot = sent[-1]
    assert (title, body) == ("Title", "Body")
    assert snapshot is not None and snapshot.read_bytes() == JPEG, "the snapshot is written where the OS can attach it"


async def test_native_delivers_text_without_snapshot(monkeypatch) -> None:
    sent: list[Any] = []

    async def deliver(title: str, body: str, snapshot: Any) -> None:
        sent.append(snapshot)

    monkeypatch.setattr(NOTIFIERS["native"], "_deliver", deliver)
    await NOTIFIERS["native"].send(None, {}, "T", "B", None)
    assert sent == [None], "no snapshot means no attachment"


@pytest.mark.parametrize("scheduled", [True, False])
async def test_native_reports_a_notification_the_system_would_not_schedule(monkeypatch, scheduled: bool) -> None:
    import logging
    import sys

    class FakeNotifier:
        def __init__(self, **kwargs: Any) -> None:
            pass

        async def request_authorisation(self) -> bool:
            return True

        async def send(self, **kwargs: Any) -> None:
            if not scheduled:
                logging.getLogger("desktop_notifier.backends.macos").warning("Error when scheduling notification: code=1")

    library = SimpleNamespace(Attachment=lambda path: path, DesktopNotifier=FakeNotifier, Icon=lambda path: path)
    monkeypatch.setitem(sys.modules, "desktop_notifier", library)
    if scheduled:
        await NOTIFIERS["native"].send(None, {}, "T", "B", None)
    else:
        with pytest.raises(RuntimeError, match="Error when scheduling notification: code=1"):
            await NOTIFIERS["native"].send(None, {}, "T", "B", None)


def test_native_runs_in_the_desktop_app_only() -> None:
    assert NOTIFIERS["native"].desktop_only is True


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Printing", DeviceStatus.PRINTING),
        ("Paused", DeviceStatus.PAUSED),
        ("Operational", DeviceStatus.IDLE),
        ("Offline after error", DeviceStatus.OFFLINE),
        ("Banana", DeviceStatus.UNKNOWN),
    ],
)
async def test_octoprint_normalises_states(text: str, expected: DeviceStatus) -> None:
    http = RecordingHttp(body={"state": text, "progress": {"completion": 42.0}, "job": {"file": {"name": "x.gcode"}}})
    state = await INTEGRATIONS["octoprint"].fetch_state(http, {"base_url": "http://op/", "api_key": "k"})
    assert state.status is expected
    assert state.progress == 42.0
    assert state.job == "x.gcode"
    assert state.nozzle is None and state.bed is None and state.remaining_s is None
    assert [call["url"] for call in http.calls] == ["http://op/api/job", "http://op/api/printer?exclude=sd,state"]
    assert http.last["headers"] == {"X-Api-Key": "k"}


async def test_octoprint_reads_heaters_and_time_left() -> None:
    job = {"state": "Printing", "progress": {"completion": 42.0, "printTimeLeft": 4321}, "job": {"file": {"name": "x.gcode"}}}
    http = RoutedHttp({"/api/job": (200, job), "/api/printer": (200, OCTOPRINT_HEATERS)})
    state = await INTEGRATIONS["octoprint"].fetch_state(http, {"base_url": "http://op", "api_key": "k"})
    assert state.remaining_s == 4321
    assert state.public()["nozzle"] == {"actual": 209.6, "target": 210.0}
    assert state.public()["bed"] == {"actual": 60.2, "target": 60.0}
    disconnected = RoutedHttp({"/api/job": (200, {"state": "Offline"}), "/api/printer": (409, "Printer is not operational")})
    state = await INTEGRATIONS["octoprint"].fetch_state(disconnected, {"base_url": "http://op", "api_key": "k"})
    assert state.status is DeviceStatus.OFFLINE and state.nozzle is None, "a 409 from /api/printer means no heaters, not a failure"


async def test_octoprint_heater_targets() -> None:
    http = RecordingHttp(status=204)
    await INTEGRATIONS["octoprint"].heat(http, {"base_url": "http://op/", "api_key": "k"}, "nozzle", 215.0)
    assert (http.last["method"], http.last["url"]) == ("POST", "http://op/api/printer/tool")
    assert http.last["json"] == {"command": "target", "targets": {"tool0": 215.0}}
    assert http.last["headers"] == {"X-Api-Key": "k"}
    await INTEGRATIONS["octoprint"].heat(http, {"base_url": "http://op"}, "bed", 0.0)
    assert http.last["url"] == "http://op/api/printer/bed"
    assert http.last["json"] == {"command": "target", "target": 0.0}
    with pytest.raises(RuntimeError, match="409"):
        await INTEGRATIONS["octoprint"].heat(RecordingHttp(status=409), {"base_url": "http://op"}, "nozzle", 200.0)


async def test_octoprint_that_answers_badly_says_why() -> None:
    with pytest.raises(RuntimeError, match="HTTP 502"):
        await INTEGRATIONS["octoprint"].fetch_state(RecordingHttp(status=502, body="bad gateway"), {"base_url": "http://op"})


async def test_octoprint_exposes_webcam_stream() -> None:
    http = RecordingHttp(body={"webcam": {"streamUrl": "/webcam/?action=stream"}})
    cams = await INTEGRATIONS["octoprint"].cameras(http, {"base_url": "http://op:5000", "api_key": "k"})
    assert http.last["url"] == "http://op:5000/api/settings"
    assert http.last["headers"] == {"X-Api-Key": "k"}
    assert cams == [
        {"key": "webcam", "name": "OctoPrint webcam", "source": {"kind": "url", "url": "http://op/webcam/?action=stream"}}
    ], "a relative stream is served on the host's web port, not the API port"


async def test_octoprint_reads_19_plus_classicwebcam_location() -> None:
    http = RecordingHttp(body={"webcam": {}, "plugins": {"classicwebcam": {"stream": "http://cam.lan:8080/stream"}}})
    cams = await INTEGRATIONS["octoprint"].cameras(http, {"base_url": "http://op", "api_key": "k"})
    assert cams[0]["source"]["url"] == "http://cam.lan:8080/stream", "an absolute stream URL is used as-is"


async def test_octoprint_without_a_webcam_exposes_nothing() -> None:
    http = RecordingHttp(body={"webcam": {"streamUrl": ""}})
    assert await INTEGRATIONS["octoprint"].cameras(http, {"base_url": "http://op", "api_key": "k"}) == []
    assert await INTEGRATIONS["octoprint"].cameras(RecordingHttp(status=502), {"base_url": "http://op"}) == []


async def test_octoprint_action_payloads() -> None:
    http = RecordingHttp(status=204)
    await INTEGRATIONS["octoprint"].send(http, {"base_url": "http://op"}, DeviceAction.PAUSE)
    assert http.last["json"] == {"command": "pause", "action": "pause"}
    await INTEGRATIONS["octoprint"].send(http, {"base_url": "http://op"}, DeviceAction.RESUME)
    assert http.last["json"] == {"command": "pause", "action": "resume"}
    await INTEGRATIONS["octoprint"].send(http, {"base_url": "http://op"}, DeviceAction.CANCEL)
    assert http.last["json"] == {"command": "cancel"}
    with pytest.raises(RuntimeError, match="409"):
        await INTEGRATIONS["octoprint"].send(RecordingHttp(status=409), {"base_url": "http://op"}, DeviceAction.PAUSE)


@pytest.mark.parametrize(
    ("job", "expected"),
    [
        ("pre_print", DeviceStatus.PREPARING),
        ("printing", DeviceStatus.PRINTING),
        ("resuming", DeviceStatus.PRINTING),
        ("pausing", DeviceStatus.PAUSED),
        ("paused", DeviceStatus.PAUSED),
        ("wait_user_action", DeviceStatus.PAUSED),
        ("post_print", DeviceStatus.IDLE),
        ("wait_cleanup", DeviceStatus.IDLE),
        ("something_new", DeviceStatus.UNKNOWN),
    ],
)
async def test_ultimaker_reads_the_printers_own_job(job: str, expected: DeviceStatus) -> None:
    http = RoutedHttp({"/api/v1/printer": (200, ULTIMAKER_PRINTER), "/api/v1/print_job": (200, {**ULTIMAKER_JOB, "state": job})})
    state = await INTEGRATIONS["ultimaker"].fetch_state(http, {"base_url": "http://um.lan/"})
    assert state.status is expected
    assert (state.job, state.progress, state.remaining_s) == ("benchy", 0.0 if expected is DeviceStatus.PREPARING else 25.0, 2700)
    assert state.public()["nozzle"] == {"actual": 214.9, "target": 215.0}, "the first extruder is the nozzle"
    assert state.public()["bed"] == {"actual": 60.1, "target": 60.0}
    assert [call["url"] for call in http.calls] == ["http://um.lan/api/v1/printer", "http://um.lan/api/v1/print_job"]


@pytest.mark.parametrize(
    ("printer", "expected"),
    [("idle", DeviceStatus.IDLE), ("printing", DeviceStatus.PRINTING), ("error", DeviceStatus.ERROR), ("maintenance", DeviceStatus.UNKNOWN)],
)
async def test_ultimaker_without_a_job_reads_the_printer(printer: str, expected: DeviceStatus) -> None:
    http = RoutedHttp({"/api/v1/printer": (200, {**ULTIMAKER_PRINTER, "status": printer}), "/api/v1/print_job": (404, {"message": "Not found"})})
    state = await INTEGRATIONS["ultimaker"].fetch_state(http, {"base_url": "http://um.lan"})
    assert (state.status, state.job, state.remaining_s) == (expected, None, None)


async def test_ultimaker_print_job_that_answers_badly_says_why() -> None:
    http = RoutedHttp({"/api/v1/printer": (200, ULTIMAKER_PRINTER), "/api/v1/print_job": (503, "unavailable")})
    with pytest.raises(RuntimeError, match="Ultimaker .*print job.*HTTP 503"):
        await INTEGRATIONS["ultimaker"].fetch_state(http, {"base_url": "http://um.lan"})


@pytest.mark.parametrize("answer", [SIGN_IN_PAGE, (503, "unavailable")])
async def test_ultimaker_that_answers_badly_says_why(answer: tuple[int, Any]) -> None:
    with pytest.raises(RuntimeError, match=f"Ultimaker .*HTTP {answer[0]}"):
        await INTEGRATIONS["ultimaker"].fetch_state(RecordingHttp(*answer), {"base_url": "http://um.lan"})


async def test_ultimaker_actions_go_to_the_active_job() -> None:
    http = RoutedHttp({"/print_jobs/printing": (200, [ULTIMAKER_JOB]), "/action": (204, None)})
    for action, sent in ((DeviceAction.PAUSE, "pause"), (DeviceAction.RESUME, "print"), (DeviceAction.CANCEL, "abort")):
        await INTEGRATIONS["ultimaker"].send(http, {"base_url": "http://um.lan"}, action)
        assert (http.last["method"], http.last["url"], http.last["json"]) == (
            "PUT",
            f"http://um.lan/cluster-api/v1/print_jobs/{ULTIMAKER_JOB['uuid']}/action",
            {"action": sent},
        )
    with pytest.raises(RuntimeError, match="no active job to pause"):
        await INTEGRATIONS["ultimaker"].send(RecordingHttp(body=[]), {"base_url": "http://um.lan"}, DeviceAction.PAUSE)
    refused = RoutedHttp({"/print_jobs/printing": (200, [ULTIMAKER_JOB]), "/action": (400, "bad action")})
    with pytest.raises(RuntimeError, match="rejected pause: HTTP 400"):
        await INTEGRATIONS["ultimaker"].send(refused, {"base_url": "http://um.lan"}, DeviceAction.PAUSE)


async def test_ultimaker_queues_an_upload_on_the_cluster() -> None:
    http = RecordingHttp(status=201, body={"uuid": "j1"})
    await INTEGRATIONS["ultimaker"].print_file(http, {"base_url": "http://um.lan/"}, "benchy.gcode", b"G1 X1\n")
    call = http.last
    assert (call["method"], call["url"]) == ("POST", "http://um.lan/cluster-api/v1/print_jobs/")
    assert call["headers"]["Content-Type"].startswith("multipart/form-data")
    assert b'name="owner"\r\n\r\nPrintGuard\r\n' in call["data"]
    assert b'name="file"; filename="benchy.gcode"\r\nContent-Type: application/octet-stream\r\n\r\nG1 X1\n' in call["data"]
    with pytest.raises(RuntimeError, match="HTTP 415"):
        await INTEGRATIONS["ultimaker"].print_file(RecordingHttp(status=415), {"base_url": "http://um.lan"}, "x.gcode", b"")


async def test_ultimaker_camera_is_mjpeg_on_port_8080() -> None:
    cams = await INTEGRATIONS["ultimaker"].cameras(RecordingHttp(), {"base_url": "http://192.168.1.60/"})
    assert cams == [{"key": "camera", "name": "Ultimaker camera", "source": {"kind": "url", "url": "http://192.168.1.60:8080/?action=stream"}}]


@pytest.mark.parametrize(
    ("text", "expected", "outcome"),
    [
        ("printing", DeviceStatus.PRINTING, None),
        ("paused", DeviceStatus.PAUSED, None),
        ("standby", DeviceStatus.IDLE, None),
        ("complete", DeviceStatus.IDLE, PrintOutcome.FINISHED),
        ("cancelled", DeviceStatus.IDLE, PrintOutcome.CANCELLED),
        ("error", DeviceStatus.ERROR, PrintOutcome.ERROR),
        ("", DeviceStatus.UNKNOWN, None),
    ],
)
async def test_klipper_normalises_states(text: str, expected: DeviceStatus, outcome: PrintOutcome | None) -> None:
    body = {
        "result": {
            "status": {
                "print_stats": {"state": text, "filename": "y.gcode", "print_duration": 600.0, "filament_used": 12.3},
                "virtual_sdcard": {"progress": 0.375},
                "toolhead": {"extruder": "extruder"},
                "extruder": {"temperature": 209.8, "target": 210.0, "power": 0.4},
                "heater_bed": {"temperature": 59.9, "target": 60.0, "power": 0.2},
            }
        }
    }
    http = RecordingHttp(body=body)
    state = await INTEGRATIONS["klipper"].fetch_state(http, {"base_url": "http://kl"})
    assert [call["url"] for call in http.calls] == ["http://kl/printer/objects/query?print_stats&virtual_sdcard&toolhead=extruder&extruder&heater_bed"]
    assert state.status is expected and state.outcome is outcome
    assert state.progress == 37.5
    assert state.job == "y.gcode"
    assert state.remaining_s == 1000, "the time left is projected from the run time against the file position"
    assert state.public()["nozzle"] == {"actual": 209.8, "target": 210.0}
    assert state.public()["bed"] == {"actual": 59.9, "target": 60.0}


async def test_klipper_without_progress_has_no_time_left() -> None:
    body = {"result": {"status": {"print_stats": {"state": "standby", "print_duration": 0.0}, "virtual_sdcard": {"progress": 0.0}}}}
    state = await INTEGRATIONS["klipper"].fetch_state(RecordingHttp(body=body), {"base_url": "http://kl"})
    assert state.remaining_s is None and state.nozzle is None


@pytest.mark.parametrize(
    ("text", "used", "expected"),
    [
        ("printing", 0.0, DeviceStatus.PREPARING),
        ("printing", -0.8, DeviceStatus.PREPARING),
        ("paused", 0.0, DeviceStatus.PAUSED),
        ("printing", None, DeviceStatus.PRINTING),
    ],
)
async def test_klipper_without_a_file_to_read_is_preparing_until_the_first_extrusion(text: str, used: float | None, expected: DeviceStatus) -> None:
    stats = {"state": text, "filename": "part.gcode", "print_duration": 0.0, **({} if used is None else {"filament_used": used})}
    body = {"result": {"status": {"print_stats": stats, "virtual_sdcard": {"progress": 0.018}}}}
    http = RecordingHttp(body=body)
    state = await klipper.KlipperAdapter().fetch_state(http, {"base_url": "http://kl"})
    assert state.status is expected, "a Klipper that leaves filament_used out is watched"
    assert state.progress == 0.0, "the start code and thumbnails a printer reads while it heats and levels are not the print"


class MoonrakerPrinting(RecordingHttp):
    """Moonraker printing one file, giving its metadata with Moonraker's own gcode_start_byte and its bytes by Range as Tornado does."""

    def __init__(self, gcode: bytes) -> None:
        super().__init__()
        self.gcode = gcode
        self.objects: dict[str, Any] = {}

    def poll(self, state: str = "printing", position: int = 0, used: float = 20.0) -> None:
        stats = {"state": state, "filename": "plate 1.gcode", "print_duration": 60.0, "filament_used": used}
        self.objects = {"print_stats": stats, "virtual_sdcard": {"progress": 0.25, "file_position": position, "file_size": len(self.gcode)}}

    def files_read(self) -> list[dict[str, Any]]:
        return [call for call in self.calls if "/server/files/" in call["url"]]

    async def __call__(self, method, url, **request):
        await super().__call__(method, url, **request)
        if "/printer/objects/query" in url:
            return 200, {"result": {"status": self.objects}}
        if url == "http://kl/server/files/metadata?filename=plate%201.gcode":
            start = re.search(rb"\n[MG]\d+\s.*\n", self.gcode)
            return 200, {"result": {"gcode_start_byte": start.start() if start else None}}
        assert url == "http://kl/server/files/gcodes/plate%201.gcode"
        first, last = map(int, re.fullmatch(r"bytes=(\d+)-(\d+)", request["headers"]["Range"]).groups())
        if first == 0 and last + 1 >= len(self.gcode):
            return 200, base64.b64encode(self.gcode).decode()
        return 206, base64.b64encode(self.gcode[first : last + 1]).decode()


PRIMES_BEFORE_LEVELLING = (
    "; generated by OrcaSlicer 2.3.1\n; thumbnail begin 300x300 48600\n"
    + "".join("; " + "A" * 78 + "\n" for _ in range(600))
    + "; thumbnail end\n"
    + "M140 S60\nM104 S220\n; 预挤出耗材\nSM_PRINT_PREEXTRUDE_FILAMENT INDEX=0\nG1 E20 F300\nBED_MESH_CALIBRATE\nG1 X5 Y5 E8 F1200\n"
    + ";LAYER_CHANGE\n;Z:0.2\n;HEIGHT:0.2\nG1 Z.2 F720\nG1 X10 Y10 E.5\n"
).encode()
MACRO_ONLY_START = (
    "; generated by PrusaSlicer 2.8.1\n" + "".join(f"; setting_{n} = {n}\n" for n in range(3000))
    + "PRINT_START BED=60 EXTRUDER=215\n"
    + ";LAYER_CHANGE\n;Z:0.2\n;HEIGHT:0.2\n;BEFORE_LAYER_CHANGE\n;0.2\n\n\n" + "".join(f"EXCLUDE_OBJECT_START NAME=part_{n}\n" for n in range(40))
    + "G1 Z.2 F720\nG1 X10 Y10 E.5\n" + "".join(f"G1 X{n} Y10 E.1\n" for n in range(20000))
    + ";LAYER_CHANGE\n;Z:0.4\n"
).encode()


@pytest.mark.parametrize("gcode", [PRIMES_BEFORE_LEVELLING, MACRO_ONLY_START], ids=["primes before levelling", "start code only a macro"])
async def test_klipper_stays_preparing_until_the_file_reaches_its_first_layer(gcode: bytes) -> None:
    first_layer = gcode.index(b";LAYER_CHANGE")
    http = MoonrakerPrinting(gcode)
    adapter = klipper.KlipperAdapter()
    config = {"base_url": "http://kl/", "api_key": "kk"}

    http.poll(position=first_layer - 1)
    state = await adapter.fetch_state(http, config)
    assert (state.status, state.progress) == (DeviceStatus.PREPARING, 0.0), "the nozzle was primed but the part has not started"
    metadata, read = http.files_read()
    assert metadata["headers"] == {"X-Api-Key": "kk"}
    assert read["headers"]["X-Api-Key"] == "kk" and read["headers"]["Range"].startswith("bytes=")
    assert (read["binary"], read["max_bytes"]) == (True, klipper._FIRST_LAYER_SCAN_BYTES)

    http.poll(state="paused", position=first_layer - 1)
    assert (await adapter.fetch_state(http, config)).status is DeviceStatus.PAUSED
    http.poll(position=first_layer - 1)
    assert (await adapter.fetch_state(http, config)).status is DeviceStatus.PREPARING, "a resume goes back to preparing"
    http.poll(position=first_layer)
    state = await adapter.fetch_state(http, config)
    assert (state.status, state.progress) == (DeviceStatus.PRINTING, 25.0)
    assert len(http.files_read()) == 2, "the file is read once a print"

    http.poll(state="complete", position=len(gcode))
    await adapter.fetch_state(http, config)
    http.poll(position=first_layer - 1)
    assert (await adapter.fetch_state(http, config)).status is DeviceStatus.PREPARING
    assert len(http.files_read()) == 4, "the next print reads its file again, as it may have been replaced"


class _Unreadable(MoonrakerPrinting):
    def __init__(self, gcode: bytes, failure: str) -> None:
        super().__init__(gcode)
        self.failure = failure

    async def __call__(self, method, url, **request):
        answer = await super().__call__(method, url, **request)
        if "/server/files/gcodes/" in url and self.failure == "missing":
            return 404, base64.b64encode(b"Not Found").decode()
        if "/server/files/gcodes/" in url and self.failure == "too large":
            raise RuntimeError("the reply passed 262144 bytes")
        if "/server/files/metadata" in url and self.failure == "no metadata":
            return 404, {"error": {"code": 404}}
        return answer


@pytest.mark.parametrize("failure", ["missing", "too large", "no metadata", "no marker"])
async def test_klipper_watches_from_the_first_extrusion_when_the_first_layer_cannot_be_found(failure: str) -> None:
    gcode = MACRO_ONLY_START.replace(b";LAYER_CHANGE", b";NEW_LAYER") if failure == "no marker" else PRIMES_BEFORE_LEVELLING
    if failure == "no metadata":
        gcode = b";" + b"A" * (klipper._FIRST_LAYER_SCAN_BYTES) + b"\n" + gcode
    http = _Unreadable(gcode, failure)
    adapter = klipper.KlipperAdapter()
    http.poll(position=10)
    assert (await adapter.fetch_state(http, {"base_url": "http://kl"})).status is DeviceStatus.PRINTING
    await adapter.fetch_state(http, {"base_url": "http://kl"})
    assert len(http.files_read()) == 2, "a file that could not be read is not asked for again every poll"


async def test_klipper_print_that_has_started_stays_started_until_it_ends() -> None:
    http = MoonrakerPrinting(MACRO_ONLY_START.replace(b";LAYER_CHANGE", b";NEW_LAYER"))
    adapter = klipper.KlipperAdapter()
    for state, used, expected in [
        ("printing", 0.0, DeviceStatus.PREPARING),
        ("printing", 0.4, DeviceStatus.PRINTING),
        ("printing", -12.0, DeviceStatus.PRINTING),
        ("paused", -12.0, DeviceStatus.PAUSED),
        ("printing", -12.0, DeviceStatus.PRINTING),
        ("", -12.0, DeviceStatus.UNKNOWN),
        ("printing", -12.0, DeviceStatus.PRINTING),
        ("complete", -12.0, DeviceStatus.IDLE),
        ("printing", 0.0, DeviceStatus.PREPARING),
    ]:
        http.poll(state=state, position=10, used=used)
        assert (await adapter.fetch_state(http, {"base_url": "http://kl"})).status is expected, "an unload or a tool change winding the filament back is still the print"


def _first_layer_before_the_window(past: int) -> bytes:
    """A macro-only start code whose first move comes the lookback and ``past`` more bytes after the first layer's marker."""
    start = b"; generated by OrcaSlicer 2.3.1\n" + b"".join(b"; " + b"A" * 78 + b"\n" for _ in range(300)) + b"PRINT_START\n"
    first = b";LAYER_CHANGE\n;Z:0.2\n;HEIGHT:0.2\n"
    gap = klipper._FIRST_LAYER_LOOKBACK_BYTES + past - len(first) + 1
    filler = b"".join(b"; " + b"B" * 78 + b"\n" for _ in range(gap // 81))
    filler += b";" * (gap - len(filler) - 1) + b"\n"
    return start + first + filler + b"G1 X10 Y10 E.5\n" + b"G1 X20 E.1\n" * 400 + b";LAYER_CHANGE\n;Z:0.4\n;HEIGHT:0.2\nG1 X30 E.1\n"


@pytest.mark.parametrize("past", [3, 4096], ids=["window starts inside the marker line", "marker before the window"])
async def test_klipper_never_takes_a_later_layer_for_the_first(past: int) -> None:
    gcode = _first_layer_before_the_window(past)
    first_layer = gcode.index(b";LAYER_CHANGE")
    assert gcode.index(b"\nG1 X10") - klipper._FIRST_LAYER_LOOKBACK_BYTES == first_layer + past, "Moonraker's gcode_start_byte, less the lookback"
    http = MoonrakerPrinting(gcode)
    http.poll(position=first_layer + 100, used=0.5)
    assert (await klipper.KlipperAdapter().fetch_state(http, {"base_url": "http://kl"})).status is DeviceStatus.PRINTING, "the first layer is watched from the first extrusion"


@pytest.mark.parametrize(
    ("toolhead", "queries"),
    [
        ({"extruder": "extruder2"}, ["print_stats&virtual_sdcard&toolhead=extruder&extruder&heater_bed", "extruder2=temperature,target"]),
        ({"extruder": "extruder"}, ["print_stats&virtual_sdcard&toolhead=extruder&extruder&heater_bed"]),
        ({"extruder": ""}, ["print_stats&virtual_sdcard&toolhead=extruder&extruder&heater_bed"]),
        ({}, ["print_stats&virtual_sdcard&toolhead=extruder&extruder&heater_bed"]),
    ],
    ids=["toolchanger on its third tool", "first tool", "no extruder", "no toolhead"],
)
async def test_klipper_reads_the_nozzle_of_the_toolhead_in_use(toolhead: dict[str, str], queries: list[str]) -> None:
    extruders = {"extruder": {"temperature": 25.4, "target": 0.0}, "extruder2": {"temperature": 219.6, "target": 220.0}}
    http = RoutedHttp(
        {
            "extruder2=": (200, {"result": {"status": {"extruder2": extruders["extruder2"]}}}),
            "objects/query": (200, {"result": {"status": {"print_stats": {"state": "standby"}, "toolhead": toolhead, "extruder": extruders["extruder"]}}}),
        }
    )
    state = await INTEGRATIONS["klipper"].fetch_state(http, {"base_url": "http://kl"})
    assert [call["url"].split("?", 1)[1] for call in http.calls] == queries
    assert state.public()["nozzle"]["actual"] == extruders[toolhead.get("extruder") or "extruder"]["temperature"]


async def test_klipper_heater_targets_go_through_gcode_script() -> None:
    http = RoutedHttp({"objects/query": (200, {"result": {"status": {"toolhead": {"extruder": "extruder1"}}}}), "gcode/script": (200, MOONRAKER_OK)})
    await INTEGRATIONS["klipper"].heat(http, {"base_url": "http://kl/", "api_key": "kk"}, "nozzle", 215.0)
    assert [call["url"] for call in http.calls] == ["http://kl/printer/objects/query?toolhead=extruder", "http://kl/printer/gcode/script"]
    assert http.last["method"] == "POST"
    assert http.last["json"] == {"script": "SET_HEATER_TEMPERATURE HEATER=extruder1 TARGET=215"}, "the toolhead in use, which RatOS's M104 is not"
    assert http.last["headers"] == {"X-Api-Key": "kk"}
    http.calls.clear()
    await INTEGRATIONS["klipper"].heat(http, {"base_url": "http://kl"}, "bed", 0.0)
    assert [call["json"] for call in http.calls] == [{"script": "SET_HEATER_TEMPERATURE HEATER=heater_bed TARGET=0"}]
    with pytest.raises(RuntimeError, match="bed"):
        await INTEGRATIONS["klipper"].heat(RecordingHttp(status=400), {"base_url": "http://kl"}, "bed", 60.0)


async def test_klipper_actions_and_auth() -> None:
    http = RecordingHttp(body=MOONRAKER_OK)
    await INTEGRATIONS["klipper"].send(http, {"base_url": "http://kl/", "api_key": "kk"}, DeviceAction.CANCEL)
    assert http.last["url"] == "http://kl/printer/print/cancel"
    assert http.last["headers"] == {"X-Api-Key": "kk"}

    with pytest.raises(RuntimeError, match="HTTP 500"):
        await INTEGRATIONS["klipper"].fetch_state(RecordingHttp(status=500, body={}), {"base_url": "http://kl"})

    with pytest.raises(RuntimeError, match="pause"):
        await INTEGRATIONS["klipper"].send(RecordingHttp(status=400), {"base_url": "http://kl"}, DeviceAction.PAUSE)


async def test_klipper_lists_enabled_webcams() -> None:
    body = {
        "result": {
            "webcams": [
                {"name": "Nozzle", "uid": "u1", "stream_url": "/webcam/?action=stream", "enabled": True},
                {"name": "Disabled", "uid": "u2", "stream_url": "/webcam2/?action=stream", "enabled": False},
                {"name": "No stream", "uid": "u3", "stream_url": "", "enabled": True},
            ]
        }
    }
    cams = await INTEGRATIONS["klipper"].cameras(RecordingHttp(body=body), {"base_url": "http://kl:7125"})
    assert cams == [
        {"key": "u1", "name": "Nozzle", "source": {"kind": "url", "url": "http://kl/webcam/?action=stream"}}
    ], "only enabled webcams with a stream are exposed, keyed by uid and resolved to the host's web port not the API port"


async def test_klipper_camera_streamer_webrtc_falls_back_to_mjpeg() -> None:
    body = {
        "result": {
            "webcams": [
                {
                    "name": "Chamber",
                    "uid": "u1",
                    "service": "webrtc-camerastreamer",
                    "stream_url": "/webcam/webrtc",
                    "snapshot_url": "/webcam/?action=snapshot",
                    "enabled": True,
                }
            ]
        }
    }
    cams = await INTEGRATIONS["klipper"].cameras(RecordingHttp(body=body), {"base_url": "http://kl:7125"})
    assert cams == [
        {"key": "u1", "name": "Chamber", "source": {"kind": "url", "url": "http://kl/webcam/?action=stream"}}
    ], "a WebRTC-only camera-streamer feed is registered via the MJPEG endpoint derived from its snapshot URL"


async def test_klipper_resolves_crowsnest_v5_webcams_to_mjpeg() -> None:
    """Real /server/webcams/list from a Crowsnest V5 / camera-streamer setup (issue #64)."""
    body = {"result": {"webcams": [
        {"name": "mjpeg", "enabled": True, "service": "uv4l-mjpeg",
         "stream_url": "/webcam/?action=stream", "snapshot_url": "/webcam/?action=snapshot",
         "uid": "9765408a-3251-40b1-836a-890c4db37aca"},
        {"name": "rtc", "enabled": True, "service": "webrtc-camerastreamer",
         "stream_url": "/webcam/webrtc", "snapshot_url": "/webcam/?action=snapshot",
         "uid": "e61f80ed-5eb9-4838-8579-4d8a38b061da"},
    ]}}
    cams = await INTEGRATIONS["klipper"].cameras(RecordingHttp(body=body), {"base_url": "http://printer.local:7125"})
    assert cams == [
        {"key": "9765408a-3251-40b1-836a-890c4db37aca", "name": "mjpeg",
         "source": {"kind": "url", "url": "http://printer.local/webcam/?action=stream"}},
        {"key": "e61f80ed-5eb9-4838-8579-4d8a38b061da", "name": "rtc",
         "source": {"kind": "url", "url": "http://printer.local/webcam/?action=stream"}},
    ], "the WebRTC entry is redirected to MJPEG and both resolve to the host's web port, where camera-streamer actually serves frames"


async def test_klipper_webrtc_without_snapshot_derives_mjpeg_from_stream_path() -> None:
    body = {"result": {"webcams": [
        {"name": "Cam", "uid": "u1", "service": "webrtc-camerastreamer", "stream_url": "/webcam/webrtc", "enabled": True},
    ]}}
    cams = await INTEGRATIONS["klipper"].cameras(RecordingHttp(body=body), {"base_url": "http://kl"})
    assert cams[0]["source"]["url"] == "http://kl/webcam/stream", "absent a snapshot URL the MJPEG path is derived from the WebRTC path"


async def test_klipper_never_registers_a_still_as_the_stream() -> None:
    """A snapshot that names no stream sibling was registered as it was, so the camera was one frame."""
    body = {"result": {"webcams": [
        {"name": "Still", "uid": "u1", "service": "webrtc-camerastreamer", "stream_url": "/webcam/webrtc", "snapshot_url": "/webcam/snap.jpg"},
        {"name": "Neither", "uid": "u2", "service": "webrtc-janus", "stream_url": "/janus/", "snapshot_url": "/webcam/snap.jpg"},
    ]}}
    cams = await INTEGRATIONS["klipper"].cameras(RecordingHttp(body=body), {"base_url": "http://kl:7125"})
    assert [cam["source"]["url"] for cam in cams] == ["http://kl/webcam/stream"]


@pytest.mark.parametrize(
    ("webcam", "registered"),
    [
        ({"service": "webrtc-camerastreamer", "stream_url": "/webcam/webrtc", "snapshot_url": "http://127.0.0.1:8080/?action=snapshot"}, "http://192.168.1.60:8080/?action=stream"),
        ({"service": "webrtc-camerastreamer", "stream_url": "/webcam/webrtc", "snapshot_url": "http://localhost/webcam/?action=snapshot"}, "http://192.168.1.60/webcam/?action=stream"),
        ({"service": "mjpegstreamer", "stream_url": "http://[::1]:8080/?action=stream", "snapshot_url": ""}, "http://192.168.1.60:8080/?action=stream"),
    ],
)
async def test_klipper_reads_a_webcam_on_the_printers_loopback_from_the_printer(webcam: dict[str, str], registered: str) -> None:
    """The hub registered its own loopback, where there is no camera."""
    body = {"result": {"webcams": [{"name": "Cam", "uid": "u1", **webcam}]}}
    cams = await INTEGRATIONS["klipper"].cameras(RecordingHttp(body=body), {"base_url": "http://user:pw@192.168.1.60:7125"})
    assert [cam["source"]["url"] for cam in cams] == [registered]


async def test_klipper_derives_mjpeg_without_renaming_the_host() -> None:
    body = {"result": {"webcams": [
        {"name": "Still", "uid": "u1", "service": "webrtc-camerastreamer", "stream_url": "http://snapshot-cam.local/webrtc",
         "snapshot_url": "http://snapshot-cam.local/snapshot"},
        {"name": "Rtc", "uid": "u2", "service": "webrtc-camerastreamer", "stream_url": "http://webrtc-cam.local/webcam/webrtc"},
    ]}}
    cams = await INTEGRATIONS["klipper"].cameras(RecordingHttp(body=body), {"base_url": "http://kl"})
    assert [cam["source"]["url"] for cam in cams] == ["http://snapshot-cam.local/stream", "http://webrtc-cam.local/webcam/stream"]


async def test_klipper_leaves_out_a_webcam_it_cannot_read() -> None:
    """Each was registered with its signalling address or its page as the stream, which never opens."""
    body = {"result": {"webcams": [
        {"name": "janus", "uid": "u1", "service": "webrtc-janus", "stream_url": "http://pi.lan/janus"},
        {"name": "page", "uid": "u2", "service": "iframe", "stream_url": "http://pi.lan/camera.html"},
        {"name": "jmuxer", "uid": "u3", "service": "jmuxer-stream", "stream_url": "ws://pi.lan:8080/stream"},
        {"name": "mjpeg", "uid": "u4", "service": "mjpegstreamer", "stream_url": "/webcam/?action=stream"},
    ]}}
    cams = await INTEGRATIONS["klipper"].cameras(RecordingHttp(body=body), {"base_url": "http://kl"})
    assert [cam["name"] for cam in cams] == ["mjpeg"]


async def test_klipper_preserves_whep_endpoint() -> None:
    body = {"result": {"webcams": [
        {"name": "WHEP", "uid": "u1", "stream_url": "/webcam/whep", "enabled": True},
    ]}}
    assert await INTEGRATIONS["klipper"].cameras(RecordingHttp(body=body), {"base_url": "http://kl"}) == [
        {"key": "u1", "name": "WHEP", "source": {"kind": "url", "url": "http://kl/webcam/whep"}}
    ]


async def test_klipper_pulls_mediamtx_and_go2rtc_webcams_over_whep() -> None:
    """Neither serves camera-streamer's MJPEG sibling: the page and the still are what Moonraker lists."""
    body = {"result": {"webcams": [
        {"name": "mtx", "uid": "u1", "service": "webrtc-mediamtx", "stream_url": "http://pi.lan:8889/cam/", "snapshot_url": ""},
        {"name": "go", "uid": "u2", "service": "webrtc-go2rtc", "stream_url": "http://pi.lan:1984/stream.html?src=cam",
         "snapshot_url": "http://pi.lan:1984/api/frame.jpeg?src=cam"},
        {"name": "proxied", "uid": "u3", "service": "webrtc-go2rtc", "stream_url": "/go2rtc/api/ws?src=cam"},
        {"name": "already", "uid": "u4", "service": "webrtc-mediamtx", "stream_url": "/cam/whep"},
    ]}}
    cams = await INTEGRATIONS["klipper"].cameras(RecordingHttp(body=body), {"base_url": "https://kl:7130"})
    assert [cam["source"]["url"] for cam in cams] == [
        "http://pi.lan:8889/cam/whep",
        "whep://pi.lan:1984/api/webrtc?src=cam",
        "wheps://kl/go2rtc/api/webrtc?src=cam",
        "https://kl/cam/whep",
    ]
    assert all(whep_endpoint(cam["source"]["url"]) for cam in cams)


async def test_klipper_webcam_without_a_uid_is_keyed_by_a_name_safe_in_a_path() -> None:
    body = {"result": {"webcams": [
        {"name": "Front Cam", "stream_url": "/webcam/?action=stream"},
        {"name": "nozzle-2.x", "stream_url": "/webcam2/?action=stream"},
    ]}}
    cams = await INTEGRATIONS["klipper"].cameras(RecordingHttp(body=body), {"base_url": "http://kl"})
    assert [(cam["key"], cam["name"]) for cam in cams] == [("Front-Cam", "Front Cam"), ("nozzle-2.x", "nozzle-2.x")]


async def test_klipper_without_webcams_api_exposes_nothing() -> None:
    assert await INTEGRATIONS["klipper"].cameras(RecordingHttp(status=404, body={}), {"base_url": "http://kl"}) == []


@pytest.mark.parametrize(
    "url, is_webrtc",
    [
        ("http://pi/webcam/webrtc", True),
        ("webrtc://pi/stream", True),
        ("whep://pi/whep", True),
        ("/webcam/webrtc", True),
        ("http://pi/webcam/?action=stream", False),
        ("http://pi/webcam/?action=snapshot", False),
        ("rtsp://pi:8554/stream.h264", False),
        ("http://pi:8080/stream", False),
    ],
)
def test_webrtc_endpoint_flags_signalling_urls(url: str, is_webrtc: bool) -> None:
    assert webrtc_endpoint(url) is is_webrtc


@pytest.mark.parametrize(
    "url, is_whep",
    [
        ("whep://pi:8889/cam/whep", True),
        ("wheps://pi:8889/cam/whep", True),
        ("https://pi:8889/cam/whep", True),
        ("/cam/whep", True),
        ("http://pi/webcam/webrtc", False),
        ("webrtc://pi/stream", False),
        ("whip://pi/stream", False),
    ],
)
def test_whep_endpoint_requires_explicit_whep_egress(url: str, is_whep: bool) -> None:
    assert whep_endpoint(url) is is_whep


BAMBU_CONFIG = {"host": "192.168.1.70", "serial": "01S00A", "access_code": "12345678"}


@pytest.mark.parametrize(
    ("gcode_state", "print_error", "expected", "outcome"),
    [
        ("RUNNING", 0, DeviceStatus.PRINTING, None),
        ("PREPARE", 0, DeviceStatus.PREPARING, None),
        ("PAUSE", 0, DeviceStatus.PAUSED, None),
        ("IDLE", 0, DeviceStatus.IDLE, None),
        ("FINISH", 0, DeviceStatus.IDLE, PrintOutcome.FINISHED),
        ("FAILED", 0x0300400C, DeviceStatus.IDLE, PrintOutcome.CANCELLED),
        ("FAILED", 0x07008011, DeviceStatus.IDLE, None),
        ("", 0, DeviceStatus.UNKNOWN, None),
    ],
)
async def test_bambu_normalises_states(monkeypatch, gcode_state: str, print_error: int, expected: DeviceStatus, outcome: PrintOutcome | None) -> None:
    report = {
        "gcode_state": gcode_state,
        "print_error": print_error,
        "mc_percent": 42,
        "subtask_name": "z.3mf",
        "mc_remaining_time": 75,
        "nozzle_temper": 219.5,
        "nozzle_target_temper": 220,
        "bed_temper": 54.9,
        "bed_target_temper": 55,
    }
    adapter = BambuAdapter()
    monkeypatch.setattr(adapter, "_pull_report", lambda config: report)
    state = await adapter.fetch_state(None, BAMBU_CONFIG)
    assert state.status is expected and state.outcome is outcome
    assert state.progress == (0.0 if expected is DeviceStatus.PREPARING else 42.0), "a file downloading carries the last print's progress"
    assert state.job == "z.3mf"
    assert state.remaining_s == 75 * 60, "the report counts minutes"
    assert state.public()["nozzle"] == {"actual": 219.5, "target": 220.0}
    assert state.public()["bed"] == {"actual": 54.9, "target": 55.0}


PREPARING, PRINTING = DeviceStatus.PREPARING, DeviceStatus.PRINTING
BAMBU_STARTS = {
    "X1C stock start code": [
        ("PREPARE", -1, 0, 0, PREPARING),
        ("RUNNING", -1, 0, 0, PREPARING),
        ("RUNNING", -1, 0, 14, PREPARING),
        ("RUNNING", 54, 0, 20, PREPARING),
        ("RUNNING", 14, 0, 200, PREPARING),
        ("RUNNING", 1, 0, 300, PREPARING),
        ("RUNNING", 8, 0, 500, PREPARING),
        ("RUNNING", 0, 0, 600, PRINTING),
        ("RUNNING", 0, 1, 610, PRINTING),
        ("RUNNING", 4, 12, 2000, PRINTING),
        ("PAUSE", 4, 12, 2100, DeviceStatus.PAUSED),
        ("RUNNING", 0, 12, 2200, PRINTING),
    ],
    "P2S claiming 255 between steps": [
        ("PREPARE", 255, 0, 0, PREPARING),
        ("RUNNING", 54, 0, 5, PREPARING),
        ("RUNNING", 1, 0, 60, PREPARING),
        ("RUNNING", 255, 0, 120, PREPARING),
        ("RUNNING", 51, 0, 180, PREPARING),
        ("RUNNING", 0, 0, 200, PRINTING),
    ],
    "first layer before the claim of 0 is seen": [
        ("PREPARE", 255, 0, 0, PREPARING),
        ("RUNNING", 13, 0, 5, PREPARING),
        ("RUNNING", 13, 1, 10, PRINTING),
        ("RUNNING", 13, 0, 15, PRINTING),
    ],
    "P1S still on the step a cancelled job stopped at": [
        ("FAILED", 54, 0, 0, DeviceStatus.IDLE),
        ("PREPARE", 54, 0, 0, PREPARING),
        ("RUNNING", 54, 0, 300, PREPARING),
        ("RUNNING", 54, 0, 360, PREPARING),
        ("RUNNING", 54, 0, 361, PRINTING),
        ("RUNNING", 14, 0, 400, PRINTING),
    ],
    "P1S on the step a cancelled job stopped at, then claiming more": [
        ("FAILED", 54, 0, 0, DeviceStatus.IDLE),
        ("PREPARE", 54, 0, 0, PREPARING),
        ("RUNNING", 14, 0, 30, PREPARING),
        ("RUNNING", 1, 0, 300, PREPARING),
        ("RUNNING", 0, 0, 400, PRINTING),
    ],
    "start code that claims nothing": [
        ("PREPARE", 0, 0, 0, PREPARING),
        ("RUNNING", 0, 0, 300, PREPARING),
        ("RUNNING", 0, 0, 361, PRINTING),
        ("RUNNING", 0, 0, 3600, PRINTING),
    ],
    "P1 keeping the last job's layer": [
        ("FINISH", 255, 124, 0, DeviceStatus.IDLE),
        ("PREPARE", 255, 124, 0, PREPARING),
        ("RUNNING", 54, 124, 20, PRINTING),
        ("RUNNING", 14, 0, 40, PRINTING),
    ],
    "no layer_num": [("PREPARE", 255, None, 0, PREPARING), ("RUNNING", 54, None, 20, PRINTING)],
    "no stg_cur": [("PREPARE", None, 0, 0, PREPARING), ("RUNNING", None, 0, 20, PRINTING), ("RUNNING", 14, 0, 30, PRINTING)],
    "PREPARE missed, mid start code": [("RUNNING", 14, 0, 0, PREPARING), ("RUNNING", 0, 0, 30, PRINTING)],
    "PREPARE missed, before the first claim": [("RUNNING", -1, 0, 0, PRINTING), ("RUNNING", 54, 0, 10, PRINTING)],
    "PREPARE missed, mid print": [("RUNNING", 4, 57, 0, PRINTING)],
}
"""Each job as a run of polls of gcode_state, stg_cur and layer_num, the seconds since the first poll and what it reads as, from the stock start code in Bambu Studio's machine profiles, ha-bambulab's P2S telemetry and its issue 2161."""


@pytest.mark.parametrize("polls", BAMBU_STARTS.values(), ids=BAMBU_STARTS)
async def test_bambu_is_preparing_from_prepare_until_its_start_code_hands_over_to_the_first_layer(monkeypatch, polls: list[tuple[str, Any, Any, float, DeviceStatus]]) -> None:
    adapter, report, clock = BambuAdapter(), {"mc_percent": 100}, [0.0]
    monkeypatch.setattr(adapter, "_pull_report", lambda config: report)
    monkeypatch.setattr(bambu.time, "monotonic", lambda: 1000.0 + clock[0])
    for gcode_state, stage, layer, clock[0], expected in polls:
        report.update(gcode_state=gcode_state, stg_cur=stage, layer_num=layer)
        report = {key: value for key, value in report.items() if value is not None}
        state = await adapter.fetch_state(None, BAMBU_CONFIG)
        assert state.status is expected, (gcode_state, stage, layer, clock[0])
        assert state.progress == (0.0 if expected is PREPARING else 100.0), "the last print's progress is not this one's"


async def test_bambu_heater_targets_are_gcode_lines(monkeypatch) -> None:
    published: list[dict[str, Any]] = []
    monkeypatch.setattr(INTEGRATIONS["bambu"], "_publish", lambda config, payload: published.append(payload))
    await INTEGRATIONS["bambu"].heat(None, BAMBU_CONFIG, "nozzle", 220.0)
    await INTEGRATIONS["bambu"].heat(None, BAMBU_CONFIG, "bed", 0.0)
    assert published == [
        {"print": {"sequence_id": "0", "command": "gcode_line", "param": "M104 S220\n"}},
        {"print": {"sequence_id": "0", "command": "gcode_line", "param": "M140 S0\n"}},
    ]


async def test_bambu_silent_printer_is_offline(monkeypatch) -> None:
    monkeypatch.setattr(INTEGRATIONS["bambu"], "_pull_report", lambda config: None)
    state = await INTEGRATIONS["bambu"].fetch_state(None, BAMBU_CONFIG)
    assert state.status is DeviceStatus.OFFLINE


async def test_bambu_command_payloads(monkeypatch) -> None:
    published: list[dict[str, Any]] = []
    monkeypatch.setattr(INTEGRATIONS["bambu"], "_publish", lambda config, payload: published.append(payload))
    for action, command in [(DeviceAction.PAUSE, "pause"), (DeviceAction.RESUME, "resume"), (DeviceAction.CANCEL, "stop")]:
        await INTEGRATIONS["bambu"].send(None, BAMBU_CONFIG, action)
        assert published[-1] == {"print": {"sequence_id": "0", "command": command, "param": ""}}


BAMBU_FULL_REPORT = {"command": "push_status", "gcode_state": "RUNNING", "mc_percent": 5, "nozzle_temper": 220.0}


class FakeBambuPrinter:
    """paho client stand-in that answers the way a printer's broker does, on the calling thread."""

    answer = "Success"
    acknowledges = True
    full_report: dict[str, Any] | None = BAMBU_FULL_REPORT
    version_modules: list[dict[str, Any]] = [{"name": "ota", "product_name": "Bambu Lab P1S"}]
    verdict: dict[str, Any] | None = {"result": "success", "reason": ""}

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        self.requests: list[dict[str, Any]] = []
        self.subscriptions: list[str] = []
        self.connected = False
        self.printers.append(self)

    def username_pw_set(self, username: str, password: str) -> None:
        self.credentials = (username, password)

    def tls_set_context(self, context: Any) -> None:
        pass

    def connect(self, host: str, port: int, keepalive: int) -> None:
        self.address = (host, port)

    def loop_start(self) -> None:
        answer = ReasonCode(PacketTypes.CONNACK, self.answer)
        self.connected = not answer.is_failure
        self.on_connect(self, None, None, answer, None)

    def is_connected(self) -> bool:
        return self.connected

    def subscribe(self, topic: str) -> None:
        self.subscriptions.append(topic)

    def report(self, payload: dict[str, Any]) -> None:
        self.on_message(self, None, SimpleNamespace(payload=jsonlib.dumps(payload).encode()))

    def publish(self, topic: str, payload: str, qos: int = 0) -> Any:
        request = jsonlib.loads(payload)
        self.requests.append(request)
        ((kind, body),) = request.items()
        if body["command"] == "pushall" and self.full_report:
            self.report({"print": self.full_report})
        elif body["command"] == "get_version":
            self.report({"info": {"command": "get_version", "sequence_id": "0", "module": self.version_modules}})
        elif kind == "print" and self.verdict:
            self.report({"print": {**body, "result": "failed", "reason": "someone else's command", "sequence_id": "0"}})
            self.report({"print": {**body, **self.verdict}})
        return SimpleNamespace(wait_for_publish=lambda timeout: None, is_published=lambda: self.acknowledges)

    def disconnect(self) -> None:
        self.connected = False

    def loop_stop(self) -> None:
        pass


@pytest.fixture
def bambu_printers(monkeypatch) -> list[FakeBambuPrinter]:
    printers: list[FakeBambuPrinter] = []
    monkeypatch.setattr(FakeBambuPrinter, "printers", printers, raising=False)
    monkeypatch.setattr(bambu.mqtt, "Client", FakeBambuPrinter)
    monkeypatch.setattr(bambu, "_REPLY_TIMEOUT_S", 0.01)
    return printers


def _commands(printer: FakeBambuPrinter) -> list[str]:
    return [body["command"] for request in printer.requests for body in request.values()]


async def test_bambu_holds_one_connection_and_merges_what_changed(bambu_printers) -> None:
    adapter = BambuAdapter()
    assert (await adapter.fetch_state(None, BAMBU_CONFIG)).progress == 5.0
    (printer,) = bambu_printers
    printer.report({"print": {"command": "push_status", "mc_percent": 50}})
    state = await adapter.fetch_state(None, BAMBU_CONFIG)
    assert (state.status, state.progress) == (DeviceStatus.PRINTING, 50.0), "a P1 report carries only what changed"
    assert state.public()["nozzle"] == {"actual": 220.0, "target": 0.0}
    await adapter.send(None, BAMBU_CONFIG, DeviceAction.PAUSE)
    assert len(bambu_printers) == 1, "polls and commands share the connection"
    assert printer.subscriptions == ["device/01S00A/report"]
    assert _commands(printer) == ["get_version", "pushall", "pause"], "the full report is asked for once"
    await adapter.close(BAMBU_CONFIG)
    assert not printer.connected


@pytest.mark.parametrize(
    "report",
    [
        b"[1, 2]",
        b"null",
        b'{"info": {"command": "get_version", "module": [1]}}',
        b'{"info": {"command": "get_version", "module": 1}}',
        b'{"print": {"command": "pause", "sequence_id": [1]}}',
    ],
)
async def test_bambu_report_of_another_shape_is_ignored(bambu_printers, report: bytes) -> None:
    """paho ends its network thread on what on_message raises, and the connection still says it is live."""
    adapter = BambuAdapter()
    await adapter.fetch_state(None, BAMBU_CONFIG)
    (printer,) = bambu_printers
    printer.on_message(printer, None, SimpleNamespace(payload=report))
    printer.report({"print": {"command": "push_status", "mc_percent": 50}})
    assert (await adapter.fetch_state(None, BAMBU_CONFIG)).progress == 50.0
    await adapter.close()


async def test_bambu_printer_that_goes_silent_is_reconnected_not_believed(bambu_printers, monkeypatch) -> None:
    adapter = BambuAdapter()
    assert (await adapter.fetch_state(None, BAMBU_CONFIG)).status is DeviceStatus.PRINTING
    monkeypatch.setattr(FakeBambuPrinter, "full_report", None)
    monkeypatch.setattr(bambu, "_SILENCE_LIMIT_S", -1.0)
    assert (await adapter.fetch_state(None, BAMBU_CONFIG)).status is DeviceStatus.OFFLINE
    silent, reconnected = bambu_printers[:2]
    assert not silent.connected and reconnected.connected
    await adapter.close()


async def test_bambu_dropped_connection_is_offline_until_a_full_report(bambu_printers, monkeypatch) -> None:
    adapter = BambuAdapter()
    await adapter.fetch_state(None, BAMBU_CONFIG)
    monkeypatch.setattr(FakeBambuPrinter, "full_report", None)
    bambu_printers[0].connected = False
    assert (await adapter.fetch_state(None, BAMBU_CONFIG)).status is DeviceStatus.OFFLINE
    bambu_printers[1].report({"print": {"command": "push_status", "mc_percent": 60}})
    assert (await adapter.fetch_state(None, BAMBU_CONFIG)).status is DeviceStatus.OFFLINE, "a change without the full report says nothing of the state"
    bambu_printers[1].report({"print": {**BAMBU_FULL_REPORT, "gcode_state": "FINISH"}})
    assert (await adapter.fetch_state(None, BAMBU_CONFIG)).status is DeviceStatus.IDLE
    await adapter.close()


async def test_bambu_never_waits_for_the_pool_inference_runs_on(bambu_printers) -> None:
    release = threading.Event()
    busy = ThreadPoolExecutor(max_workers=1)
    asyncio.get_running_loop().set_default_executor(busy)
    stuck = asyncio.get_running_loop().run_in_executor(None, release.wait)
    adapter = BambuAdapter()
    try:
        state = await asyncio.wait_for(adapter.fetch_state(None, BAMBU_CONFIG), 2.0)
        assert state.status is DeviceStatus.PRINTING
    finally:
        release.set()
        await stuck
        await adapter.close()
        busy.shutdown()


async def test_bambu_that_never_reports_says_to_check_the_serial(bambu_printers, monkeypatch) -> None:
    monkeypatch.setattr(FakeBambuPrinter, "full_report", None)
    adapter = BambuAdapter()
    with pytest.raises(RuntimeError, match="check the serial number"):
        await adapter.fetch_state(None, BAMBU_CONFIG)
    await adapter.close()


async def test_bambu_refused_connection_raises(bambu_printers, monkeypatch) -> None:
    monkeypatch.setattr(FakeBambuPrinter, "answer", "Not authorized")
    adapter = BambuAdapter()
    with pytest.raises(RuntimeError, match="refused the connection: Not authorized"):
        await adapter.send(None, BAMBU_CONFIG, DeviceAction.PAUSE)
    with pytest.raises(RuntimeError, match="refused the connection"):
        await adapter.fetch_state(None, BAMBU_CONFIG)
    assert all("pause" not in _commands(printer) for printer in bambu_printers)


async def test_bambu_unacknowledged_command_raises(bambu_printers, monkeypatch) -> None:
    monkeypatch.setattr(FakeBambuPrinter, "acknowledges", False)
    adapter = BambuAdapter()
    with pytest.raises(RuntimeError, match="did not acknowledge pause"):
        await adapter.send(None, BAMBU_CONFIG, DeviceAction.PAUSE)
    await adapter.close()


async def test_bambu_command_that_fails_is_never_left_for_the_connection_to_replay(bambu_printers, monkeypatch) -> None:
    """paho resends a queued QoS 1 publish, so a pause reported as failed must lose its session."""
    adapter = BambuAdapter()
    await adapter.fetch_state(None, BAMBU_CONFIG)
    monkeypatch.setattr(FakeBambuPrinter, "acknowledges", False)
    with pytest.raises(RuntimeError, match="did not acknowledge pause"):
        await adapter.send(None, BAMBU_CONFIG, DeviceAction.PAUSE)
    (failed,) = bambu_printers
    assert not failed.connected, "the session holding an unacknowledged pause stayed open to resend it"

    monkeypatch.setattr(FakeBambuPrinter, "acknowledges", True)
    await adapter.send(None, BAMBU_CONFIG, DeviceAction.PAUSE)
    retried = bambu_printers[1]
    assert _commands(failed).count("pause") == 1 and "pause" in _commands(retried), "the next command reused the dropped session"

    retried.connected = False
    await adapter.send(None, BAMBU_CONFIG, DeviceAction.RESUME)
    assert "resume" not in _commands(retried), "a command was queued on a connection already lost"
    assert "resume" in _commands(bambu_printers[2])
    await adapter.close()


async def test_bambu_command_the_printer_fails_raises(bambu_printers, monkeypatch) -> None:
    monkeypatch.setattr(FakeBambuPrinter, "verdict", {"result": "failed", "reason": "mqtt message verify failed", "err_code": 84033543})
    adapter = BambuAdapter()
    with pytest.raises(RuntimeError, match="refused pause: mqtt message verify failed"):
        await adapter.send(None, BAMBU_CONFIG, DeviceAction.PAUSE)
    with pytest.raises(RuntimeError, match="refused gcode_line"):
        await adapter.heat(None, BAMBU_CONFIG, "bed", 60.0)
    await adapter.close()


async def test_bambu_command_without_a_verdict_stands_on_the_acknowledgement(bambu_printers, monkeypatch) -> None:
    monkeypatch.setattr(FakeBambuPrinter, "verdict", None)
    adapter = BambuAdapter()
    await adapter.send(None, BAMBU_CONFIG, DeviceAction.PAUSE)
    (pause,) = [body for request in bambu_printers[0].requests for body in request.values() if body["command"] == "pause"]
    assert pause["sequence_id"] != "0", "a number of its own tells this command's answer from another client's"
    await adapter.close()


async def test_bambu_host_that_never_finishes_connecting_does_not_queue_callers(bambu_printers, monkeypatch) -> None:
    """A host that accepts on 8883 and never finishes TLS holds connect() for paho's keepalive."""
    connecting, release = threading.Event(), threading.Event()

    def connect(self, host: str, port: int, keepalive: int) -> None:
        connecting.set()
        release.wait()

    monkeypatch.setattr(FakeBambuPrinter, "connect", connect)
    monkeypatch.setattr(bambu, "_CONNECT_TIMEOUT_S", 0.01)
    adapter = BambuAdapter()
    stalled = asyncio.ensure_future(adapter.fetch_state(None, BAMBU_CONFIG))
    try:
        await asyncio.to_thread(connecting.wait)
        with pytest.raises(RuntimeError, match="not answering the connection"):
            await asyncio.wait_for(adapter.fetch_state(None, BAMBU_CONFIG), 1.0)
        with pytest.raises(RuntimeError, match="not answering the connection"):
            await asyncio.wait_for(adapter.send(None, BAMBU_CONFIG, DeviceAction.PAUSE), 1.0)
    finally:
        release.set()
        await stalled
    await adapter.close()


async def test_bambu_command_is_not_sent_once_its_caller_has_stopped_waiting(bambu_printers, monkeypatch) -> None:
    def connect(self, host: str, port: int, keepalive: int) -> None:
        time.sleep(0.02)

    monkeypatch.setattr(FakeBambuPrinter, "connect", connect)
    monkeypatch.setattr(bambu, "_DEADLINE_S", 0.01)
    adapter = BambuAdapter()
    with pytest.raises(RuntimeError, match="took too long to connect"):
        await asyncio.to_thread(adapter._publish, BAMBU_CONFIG, {"print": {"sequence_id": "0", "command": "pause", "param": ""}})
    assert "pause" not in _commands(bambu_printers[0]), "a pause reported as timed out reached the printer afterwards"
    await adapter.close()


async def test_bambu_command_is_not_sent_without_time_left_to_hear_it_was_taken(bambu_printers, monkeypatch) -> None:
    """A slow reconnect used to leave the two waits running past the caller, who saw a pause that happened time out."""

    def connect(self, host: str, port: int, keepalive: int) -> None:
        time.sleep(0.2)

    def publish(self, topic: str, payload: str, qos: int = 0) -> Any:
        self.requests.append(jsonlib.loads(payload))
        return SimpleNamespace(wait_for_publish=time.sleep, is_published=lambda: True)

    monkeypatch.setattr(FakeBambuPrinter, "connect", connect)
    monkeypatch.setattr(FakeBambuPrinter, "publish", publish)
    monkeypatch.setattr(bambu, "_REPLY_TIMEOUT_S", 0.2)
    monkeypatch.setattr(bambu, "_DEADLINE_S", 0.5)
    adapter = BambuAdapter()
    with pytest.raises(RuntimeError, match="took too long to connect"):
        await adapter.send(None, BAMBU_CONFIG, DeviceAction.PAUSE)
    assert "pause" not in _commands(bambu_printers[0]), "a pause that could only be reported as timed out was sent"
    await adapter.close()


async def test_bambu_caller_closes_only_the_session_it_was_using(bambu_printers, monkeypatch) -> None:
    """A poll that found its session lost used to close whichever one a command had opened since."""
    adapter = BambuAdapter()
    stale = adapter._session(BAMBU_CONFIG)
    bambu_printers[0].connected = False
    fresh = adapter._session(BAMBU_CONFIG)
    assert fresh is not stale and len(bambu_printers) == 2
    adapter._drop(BAMBU_CONFIG, stale)
    assert bambu_printers[1].connected and adapter._session(BAMBU_CONFIG) is fresh
    await adapter.close(BAMBU_CONFIG)
    assert not bambu_printers[1].connected


def test_bambu_upload_does_not_wait_on_the_data_channels_tls_shutdown(monkeypatch) -> None:
    """The printer leaves the shutdown unanswered, so ftplib's own storbinary raises after the file is stored."""
    import ftplib
    import ssl

    sent: list[bytes] = []
    commands: list[str] = []

    class DataChannel(ssl.SSLSocket):
        session = None

        def __init__(self) -> None:
            self._closed = False
            self._timeout: float | None = None

        def settimeout(self, value: float | None) -> None:
            self._timeout = value

        def gettimeout(self) -> float | None:
            return self._timeout

        def sendall(self, data: bytes) -> None:
            sent.append(data)

        def unwrap(self) -> None:
            raise TimeoutError("The read operation timed out")

        def close(self) -> None:
            self._closed = True

    channels: list[DataChannel] = []
    confirmed_within: list[float | None] = []

    class Context:
        def wrap_socket(self, sock: Any, **kwargs: Any) -> DataChannel:
            channels.append(DataChannel())
            return channels[-1]

    def connect(self, host: str, port: int) -> None:
        self.host, self.sock = host, object()

    monkeypatch.setattr(bambu, "_tls_context", Context)
    monkeypatch.setattr(ftplib.FTP, "connect", connect)
    monkeypatch.setattr(ftplib.FTP, "login", lambda self, user, passwd, acct="": commands.append(f"USER {user}"))
    monkeypatch.setattr(ftplib.FTP_TLS, "prot_p", lambda self: commands.append("PROT P"))
    monkeypatch.setattr(ftplib.FTP, "voidcmd", lambda self, cmd: commands.append(cmd))
    monkeypatch.setattr(ftplib.FTP, "ntransfercmd", lambda self, cmd, rest=None: (commands.append(cmd) or object(), None))
    monkeypatch.setattr(ftplib.FTP, "voidresp", lambda self: confirmed_within.append(self.sock.gettimeout()) or "226 Transfer complete")
    monkeypatch.setattr(ftplib.FTP, "close", lambda self: None)
    BambuAdapter()._upload(BAMBU_CONFIG, "benchy.3mf", b"3mf bytes")
    assert commands == ["USER bblp", "PROT P", "TYPE I", "STOR benchy.3mf"]
    assert sent == [b"3mf bytes"] and channels[-1]._closed
    assert confirmed_within == [bambu._STORED_REPLY_TIMEOUT_S] and bambu._STORED_REPLY_TIMEOUT_S > bambu._CONNECT_TIMEOUT_S, (
        "a printer confirms a large file only after writing it, which the control socket's own timeout must not cut short"
    )


@pytest.mark.parametrize(
    ("product", "url"),
    [
        ("Bambu Lab P1S", "file:///sdcard/benchy.3mf"),
        ("Bambu Lab A1 mini", "file:///sdcard/benchy.3mf"),
        ("Bambu Lab H2D", "ftp:///benchy.3mf"),
        ("Bambu Lab H2D Pro", "ftp:///benchy.3mf"),
        ("Bambu Lab P2S", "ftp:///benchy.3mf"),
        ("Bambu Lab X2D", "ftp:///benchy.3mf"),
        ("Bambu Lab H2S", "ftp:///benchy.3mf"),
        ("Bambu Lab H2C", "ftp:///benchy.3mf"),
        ("", "file:///sdcard/benchy.3mf"),
    ],
)
async def test_bambu_hands_only_the_x1_p1_and_a1_series_a_path_on_the_sd_card(bambu_printers, monkeypatch, product: str, url: str) -> None:
    from test_gcode import sliced_3mf

    monkeypatch.setattr(FakeBambuPrinter, "version_modules", [{"name": "esp32", "product_name": ""}, {"name": "ota", "product_name": product}])
    adapter = BambuAdapter()
    monkeypatch.setattr(adapter, "_upload", lambda config, filename, data: None)
    await adapter.print_file(None, BAMBU_CONFIG, "benchy.3mf", sliced_3mf(plate=1))
    assert bambu_printers[0].requests[-1]["print"]["url"] == url
    await adapter.close()


async def test_bambu_exposes_rtsps_camera_for_x1_h2(monkeypatch) -> None:
    monkeypatch.setattr(INTEGRATIONS["bambu"], "_rtsps_fingerprint", lambda host: "ABCDEF")
    cams = await INTEGRATIONS["bambu"].cameras(None, BAMBU_CONFIG)
    assert cams == [
        {
            "key": "chamber",
            "name": "Chamber camera",
            "source": {
                "kind": "url",
                "url": "rtsps://bblp:12345678@192.168.1.70:322/streaming/live/1",
                "fingerprint": "ABCDEF",
            },
        }
    ]


async def test_bambu_exposes_port6000_camera_for_a1_p1(monkeypatch) -> None:
    monkeypatch.setattr(INTEGRATIONS["bambu"], "_rtsps_fingerprint", lambda host: None)
    monkeypatch.setattr(INTEGRATIONS["bambu"], "_port_open", lambda host, port: port == 6000)
    cams = await INTEGRATIONS["bambu"].cameras(None, BAMBU_CONFIG)
    assert cams == [
        {
            "key": "chamber",
            "name": "Chamber camera",
            "source": {"kind": "bambu", "host": "192.168.1.70", "access_code": "12345678"},
        }
    ], "A1/P1 have no RTSP, so the camera is read over the proprietary port-6000 protocol"


async def test_bambu_without_a_camera_exposes_nothing(monkeypatch) -> None:
    monkeypatch.setattr(INTEGRATIONS["bambu"], "_rtsps_fingerprint", lambda host: None)
    monkeypatch.setattr(INTEGRATIONS["bambu"], "_port_open", lambda host, port: False)
    assert await INTEGRATIONS["bambu"].cameras(None, BAMBU_CONFIG) == []


CREALITY_CONFIG = {"host": "127.0.0.1"}
CREALITY_GCODES = "/usr/data/printer_data/gcodes"
CREALITY_REPORT = {
    "model": "K1C",
    "state": 1,
    "printProgress": 14,
    "printLeftTime": 1800,
    "printFileName": f"{CREALITY_GCODES}/benchy.gcode",
    "nozzleTemp": "219.6",
    "targetNozzleTemp": 220,
    "bedTemp0": "60.1",
    "targetBedTemp0": 60,
}


class FakeCrealityPrinter:
    """A stock-firmware printer's WebSocket on loopback, which pushes its whole state on connect and then what each request changes."""

    def __init__(self) -> None:
        self.report: dict[str, Any] = dict(CREALITY_REPORT)
        self.requests: list[Any] = []
        self.files: dict[str, int] = {}
        self.sockets: list[Any] = []
        self.takes_commands = True
        self.legacy_file_list = False

    async def serve(self, socket: Any) -> None:
        self.sockets.append(socket)
        await socket.send(jsonlib.dumps(self.report))
        async for frame in socket:
            self.requests.append(frame if frame == "ok" else jsonlib.loads(frame))
            if frame != "ok" and self.takes_commands:
                for change in self._changes(jsonlib.loads(frame)["params"]):
                    await self.push(change)

    async def received(self, count: int) -> None:
        async with asyncio.timeout(1.0):
            while len(self.requests) < count:
                await asyncio.sleep(0.001)

    async def push(self, change: dict[str, Any] | str) -> None:
        if isinstance(change, dict):
            self.report.update(change)
        await self.sockets[-1].send(change if isinstance(change, str) else jsonlib.dumps(change))

    def _changes(self, params: dict[str, Any]) -> list[dict[str, Any]]:
        if "pause" in params:
            return [{"state": 6}, {"state": 5}] if params["pause"] else [{"state": 8}, {"state": 1}]
        if "stop" in params:
            return [{"state": 7}, {"state": 4}]
        if "nozzleTempControl" in params:
            return [{"targetNozzleTemp": params["nozzleTempControl"]}]
        if "bedTempControl" in params:
            return [{"targetBedTemp0": params["bedTempControl"]["val"]}]
        if "reqGcodeFile" in params and self.legacy_file_list:
            return [{"retGcodeFileInfo": {"fileInfo": "".join(f"{CREALITY_GCODES}:{name}:{size}:0:1731400000;" for name, size in self.files.items())}}]
        if "reqGcodeFile" in params:
            return [{"retGcodeFileInfo2": [{"name": name, "file_size": size, "path": f"{CREALITY_GCODES}/{name}"} for name, size in self.files.items()]}]
        if "opGcodeFile" in params:
            return [{"state": 1, "printFileName": params["opGcodeFile"].removeprefix("printprt:")}]
        if "ReqPrinterPara" in params:
            return [{"curPosition": "X:0.00 Y:0.00 Z:0.00"}]
        return []


class CrealityUpload:
    """The printer's upload endpoint, which stores the file part of the form it is sent."""

    def __init__(self, printer: FakeCrealityPrinter, status: int = 200, bytes_lost: int = 0) -> None:
        self.printer = printer
        self.status = status
        self.bytes_lost = bytes_lost
        self.calls: list[dict[str, Any]] = []

    async def __call__(self, method: str, url: str, *, headers: dict[str, str], data: Any, timeout: float) -> tuple[int, Any]:
        body = b"".join([chunk async for chunk in data])
        self.calls.append({"method": method, "url": url, "headers": headers, "data": body})
        if self.status == 200:
            stored = body.split(b"\r\n\r\n", 1)[1].rsplit(b"\r\n--", 1)[0]
            self.printer.files[url.rsplit("/", 1)[1]] = len(stored) - self.bytes_lost
        return self.status, {"code": self.status}


@pytest.fixture
async def creality_printer(monkeypatch) -> AsyncIterator[FakeCrealityPrinter]:
    printer = FakeCrealityPrinter()
    async with serve(printer.serve, "127.0.0.1", 0) as server:
        monkeypatch.setattr(creality, "_PORT", server.sockets[0].getsockname()[1])
        yield printer


@pytest.fixture
async def creality_adapter() -> AsyncIterator[CrealityAdapter]:
    adapter = CrealityAdapter()
    yield adapter
    await adapter.close()


async def creality_heard(adapter: CrealityAdapter, check: Any) -> None:
    await adapter._sessions[CREALITY_CONFIG["host"]].until(check, 1.0)


async def test_creality_holds_one_connection_and_merges_what_changed(creality_printer, creality_adapter) -> None:
    state = await creality_adapter.fetch_state(None, CREALITY_CONFIG)
    assert state.public() == {
        "status": "printing",
        "progress": 14.0,
        "job": "benchy.gcode",
        "remaining_s": 1800,
        "nozzle": {"actual": 219.6, "target": 220.0},
        "bed": {"actual": 60.1, "target": 60.0},
        "outcome": None,
    }
    await creality_printer.push({"printProgress": 50})
    await creality_heard(creality_adapter, lambda report: report["printProgress"] == 50)
    state = await creality_adapter.fetch_state(None, CREALITY_CONFIG)
    assert (state.status, state.progress, state.job) == (DeviceStatus.PRINTING, 50.0, "benchy.gcode"), "the printer sends only what changed"
    await creality_adapter.send(None, CREALITY_CONFIG, DeviceAction.PAUSE)
    assert len(creality_printer.sockets) == 1, "polls and commands share the connection"
    await creality_adapter.close(CREALITY_CONFIG)
    await creality_printer.sockets[0].wait_closed()


@pytest.mark.parametrize(
    ("code", "expected", "outcome"),
    [
        (0, DeviceStatus.IDLE, None),
        (1, DeviceStatus.PRINTING, None),
        (2, DeviceStatus.IDLE, PrintOutcome.FINISHED),
        (3, DeviceStatus.IDLE, PrintOutcome.ERROR),
        (4, DeviceStatus.IDLE, PrintOutcome.CANCELLED),
        (5, DeviceStatus.PAUSED, None),
        (6, DeviceStatus.UNKNOWN, None),
        (7, DeviceStatus.UNKNOWN, None),
        (8, DeviceStatus.UNKNOWN, None),
        (9, DeviceStatus.UNKNOWN, None),
    ],
)
async def test_creality_normalises_creality_prints_state_codes(creality_printer, creality_adapter, code: int, expected: DeviceStatus, outcome: PrintOutcome | None) -> None:
    creality_printer.report["state"] = code
    state = await creality_adapter.fetch_state(None, CREALITY_CONFIG)
    assert state.status is expected and state.outcome is outcome


@pytest.mark.parametrize(
    ("code", "self_test", "expected"),
    [
        (1, 50, DeviceStatus.PREPARING),
        (1, "50", DeviceStatus.PREPARING),
        (1, 50.5, DeviceStatus.PREPARING),
        (1, 0, DeviceStatus.PRINTING),
        (1, 100, DeviceStatus.PRINTING),
        (1, None, DeviceStatus.PRINTING),
        (5, 50, DeviceStatus.PAUSED),
    ],
)
async def test_creality_is_preparing_while_its_self_test_runs(creality_printer, creality_adapter, code: int, self_test: Any, expected: DeviceStatus) -> None:
    creality_printer.report.update(state=code, withSelfTest=self_test, printProgress=100)
    state = await creality_adapter.fetch_state(None, CREALITY_CONFIG)
    assert state.status is expected
    assert state.progress == (0.0 if expected is DeviceStatus.PREPARING else 100.0), "the last print's 100% is not this one's"


async def test_creality_skips_what_is_not_state_and_answers_the_heartbeat(creality_printer, creality_adapter) -> None:
    await creality_adapter.fetch_state(None, CREALITY_CONFIG)
    for frame in ("ok", "not json", "[1]", {"ModeCode": "heart_beat"}, {"printProgress": 60}):
        await creality_printer.push(frame)
    await creality_heard(creality_adapter, lambda report: report["printProgress"] == 60)
    await creality_printer.received(1)
    assert creality_printer.requests == ["ok"]
    assert (await creality_adapter.fetch_state(None, CREALITY_CONFIG)).progress == 60.0


@pytest.mark.parametrize(
    ("action", "state", "params", "after"),
    [
        (DeviceAction.PAUSE, 1, {"pause": 1}, DeviceStatus.PAUSED),
        (DeviceAction.RESUME, 5, {"pause": 0}, DeviceStatus.PRINTING),
        (DeviceAction.CANCEL, 5, {"stop": 1}, DeviceStatus.IDLE),
    ],
)
async def test_creality_action_waits_for_the_printer_to_take_it(
    creality_printer, creality_adapter, action: DeviceAction, state: int, params: dict[str, int], after: DeviceStatus
) -> None:
    creality_printer.report["state"] = state
    await creality_adapter.send(None, CREALITY_CONFIG, action)
    assert creality_printer.requests == [{"method": "set", "params": params}]
    await creality_heard(creality_adapter, lambda report: report["state"] in (1, 4, 5))
    assert (await creality_adapter.fetch_state(None, CREALITY_CONFIG)).status is after


async def test_creality_action_already_taken_or_with_no_print_sends_nothing(creality_printer, creality_adapter) -> None:
    creality_printer.report["state"] = 5
    await creality_adapter.send(None, CREALITY_CONFIG, DeviceAction.PAUSE)
    await creality_printer.push({"state": 0})
    await creality_heard(creality_adapter, lambda report: report["state"] == 0)
    await creality_adapter.send(None, CREALITY_CONFIG, DeviceAction.CANCEL)
    with pytest.raises(RuntimeError, match="no print to resume"):
        await creality_adapter.send(None, CREALITY_CONFIG, DeviceAction.RESUME)
    assert creality_printer.requests == []


async def test_creality_action_the_printer_does_not_take_raises(creality_printer, creality_adapter, monkeypatch) -> None:
    creality_printer.takes_commands = False
    monkeypatch.setattr(creality, "_COMMAND_TIMEOUT_S", 0.05)
    with pytest.raises(RuntimeError, match="did not take the pause within 0.05 s"):
        await creality_adapter.send(None, CREALITY_CONFIG, DeviceAction.PAUSE)


async def test_creality_heater_targets_are_sent_in_whole_degrees(creality_printer, creality_adapter) -> None:
    await creality_adapter.heat(None, CREALITY_CONFIG, "nozzle", 215.4)
    await creality_adapter.heat(None, CREALITY_CONFIG, "bed", 0.0)
    await creality_adapter.heat(None, CREALITY_CONFIG, "nozzle", 215.0)
    assert creality_printer.requests == [
        {"method": "set", "params": {"nozzleTempControl": 215}},
        {"method": "set", "params": {"bedTempControl": {"num": 0, "val": 0}}},
    ], "a target the printer already holds is not sent again"
    state = await creality_adapter.fetch_state(None, CREALITY_CONFIG)
    assert (state.nozzle.target, state.bed.target) == (215.0, 0.0)


@pytest.mark.parametrize("legacy_file_list", [False, True])
async def test_creality_starts_an_upload_from_the_path_the_printer_lists(creality_printer, creality_adapter, legacy_file_list: bool) -> None:
    creality_printer.report["state"] = 0
    creality_printer.legacy_file_list = legacy_file_list
    http = CrealityUpload(creality_printer)
    await creality_adapter.print_file(http, CREALITY_CONFIG, "vase.gcode", b"G28\nG1 X10\n")
    ((upload),) = http.calls
    assert (upload["method"], upload["url"]) == ("POST", "http://127.0.0.1/upload/vase.gcode")
    assert b'name="file"; filename="vase.gcode"' in upload["data"] and b"\r\n\r\nG28\nG1 X10\n\r\n--" in upload["data"]
    assert creality_printer.requests == [
        {"method": "get", "params": {"reqGcodeFile": 1}},
        {"method": "set", "params": {"opGcodeFile": f"printprt:{CREALITY_GCODES}/vase.gcode", "enableSelfTest": 0}},
    ]
    state = await creality_adapter.fetch_state(None, CREALITY_CONFIG)
    assert (state.status, state.job) == (DeviceStatus.PRINTING, "vase.gcode")


async def test_creality_never_starts_a_file_listed_at_another_size(creality_printer, creality_adapter, monkeypatch) -> None:
    creality_printer.report["state"] = 0
    monkeypatch.setattr(creality, "_FILE_LIST_TIMEOUT_S", 0.05)
    with pytest.raises(RuntimeError, match="did not list vase.gcode"):
        await creality_adapter.print_file(CrealityUpload(creality_printer, bytes_lost=1), CREALITY_CONFIG, "vase.gcode", b"G28\n")
    assert [request["params"] for request in creality_printer.requests] == [{"reqGcodeFile": 1}]


async def test_creality_refused_upload_is_never_started(creality_printer, creality_adapter) -> None:
    with pytest.raises(RuntimeError, match="rejected vase.gcode: HTTP 500"):
        await creality_adapter.print_file(CrealityUpload(creality_printer, status=500), CREALITY_CONFIG, "vase.gcode", b"G28\n")
    assert creality_printer.sockets == []


async def test_creality_closed_or_silent_connection_is_reopened(creality_printer, creality_adapter, monkeypatch) -> None:
    await creality_adapter.fetch_state(None, CREALITY_CONFIG)
    await creality_printer.sockets[0].close()
    with pytest.raises(ConnectionError):
        await creality_heard(creality_adapter, lambda report: False)
    await creality_adapter.fetch_state(None, CREALITY_CONFIG)
    monkeypatch.setattr(creality, "_SILENCE_LIMIT_S", 0.0)
    await creality_adapter.fetch_state(None, CREALITY_CONFIG)
    assert len(creality_printer.sockets) == 3


async def test_creality_quiet_printer_is_asked_for_a_frame(creality_printer, creality_adapter, monkeypatch) -> None:
    await creality_adapter.fetch_state(None, CREALITY_CONFIG)
    monkeypatch.setattr(creality, "_QUIET_S", 0.0)
    await creality_adapter.fetch_state(None, CREALITY_CONFIG)
    await creality_printer.received(1)
    assert creality_printer.requests == [{"method": "get", "params": {"ReqPrinterPara": 1}}]


async def test_creality_endpoint_that_sends_no_state_raises(creality_printer, creality_adapter, monkeypatch) -> None:
    creality_printer.report = {"model": "K1C"}
    monkeypatch.setattr(creality, "_CONNECT_TIMEOUT_S", 0.05)
    with pytest.raises(RuntimeError, match="answered but sent no printer state"):
        await creality_adapter.fetch_state(None, CREALITY_CONFIG)


@pytest.mark.parametrize(
    ("answer", "cameras"),
    [
        ((200, "/9j/"), [{"key": "camera", "name": "Creality camera", "source": {"kind": "url", "url": "http://10.0.0.7:8080/?action=stream"}}]),
        ((404, "Not Found"), []),
        (httpx.ConnectError("refused"), []),
    ],
)
async def test_creality_exposes_the_mjpeg_camera_only_where_its_snapshot_answers(answer: Any, cameras: list[dict[str, Any]]) -> None:
    asked: list[tuple[str, dict[str, Any]]] = []

    async def http(method: str, url: str, **options: Any) -> tuple[int, Any]:
        asked.append((url, options))
        if isinstance(answer, Exception):
            raise answer
        return answer

    assert await CrealityAdapter().cameras(http, {"host": "10.0.0.7"}) == cameras
    assert asked == [("http://10.0.0.7:8080/?action=snapshot", {"binary": True, "timeout": creality._CONNECT_TIMEOUT_S})]


FLASHFORGE_CONFIG = {"host": "10.0.0.8", "serial_number": "SNADVA5M00001", "check_code": "3f9a0c1e"}
FLASHFORGE_CREDENTIALS = {"serialNumber": "SNADVA5M00001", "checkCode": "3f9a0c1e"}
FLASHFORGE_DETAIL = {
    "status": "printing",
    "printProgress": 0.45,
    "estimatedTime": 1799.6,
    "printFileName": "Benchy.gcode",
    "rightTemp": 209.6,
    "rightTargetTemp": 210,
    "platTemp": 58.2,
    "platTargetTemp": 60,
    "cameraStreamUrl": "",
}


class FakeFlashForgePrinter(RecordingHttp):
    """A stock-firmware printer's HTTP API, which answers /detail with its state and steps through what a command leads to, one state per read."""

    def __init__(self) -> None:
        super().__init__()
        self.detail = dict(FLASHFORGE_DETAIL)
        self.ahead: list[dict[str, Any]] = []
        self.takes_commands = True

    async def __call__(self, method, url, *, headers=None, json=None, data=None, timeout=10.0):
        await super().__call__(method, url, headers=headers, json=json, data=data, timeout=timeout)
        if url.endswith("/control"):
            if self.takes_commands:
                self.ahead = self._changes(json["payload"])
            return 200, {"code": 0, "message": "Success"}
        if self.ahead:
            self.detail.update(self.ahead.pop(0))
        return 200, {"code": 0, "message": "Success", "detail": dict(self.detail)}

    @property
    def sent(self) -> list[dict[str, Any]]:
        controls = [call for call in self.calls if call["url"] == "http://10.0.0.8:8898/control"]
        assert all((call["method"], call["json"]) == ("POST", {**FLASHFORGE_CREDENTIALS, "payload": call["json"]["payload"]}) for call in controls)
        return [call["json"]["payload"] for call in controls]

    def _changes(self, payload: dict[str, Any]) -> list[dict[str, Any]]:
        args = payload["args"]
        if payload["cmd"] == "jobCtl_cmd":
            steps = {"pause": ("pausing", "pause"), "continue": ("heating", "printing"), "cancel": ("canceling", "ready")}[args["action"]]
            return [{"status": status} for status in steps]
        return [{key: 0 if args[arg] == -100 else args[arg] for arg, key in (("rightNozzle", "rightTargetTemp"), ("platform", "platTargetTemp")) if arg in args}]


@pytest.fixture
def flashforge_printer(monkeypatch) -> FakeFlashForgePrinter:
    monkeypatch.setattr(flashforge, "_POLL_S", 0.0)
    return FakeFlashForgePrinter()


@pytest.mark.parametrize(
    ("status", "expected", "outcome"),
    [
        ("ready", DeviceStatus.IDLE, None),
        ("completed", DeviceStatus.IDLE, PrintOutcome.FINISHED),
        ("cancel", DeviceStatus.IDLE, PrintOutcome.CANCELLED),
        ("printing", DeviceStatus.PRINTING, None),
        ("pause", DeviceStatus.PAUSED, None),
        ("error", DeviceStatus.ERROR, PrintOutcome.ERROR),
        ("heating", DeviceStatus.UNKNOWN, None),
        ("pausing", DeviceStatus.UNKNOWN, None),
        ("canceling", DeviceStatus.UNKNOWN, None),
        ("busy", DeviceStatus.UNKNOWN, None),
    ],
)
async def test_flashforge_normalises_the_printers_status(status: str, expected: DeviceStatus, outcome: PrintOutcome | None) -> None:
    http = RecordingHttp(body={"code": 0, "message": "Success", "detail": {**FLASHFORGE_DETAIL, "status": status}})
    state = await INTEGRATIONS["flashforge"].fetch_state(http, FLASHFORGE_CONFIG)
    assert (state.status, state.outcome) == (expected, outcome)
    assert state.remaining_s == (1800 if expected in (DeviceStatus.PRINTING, DeviceStatus.PAUSED) else None), "the printer leaves its last estimate standing"
    public = state.public()
    assert (public["progress"], public["job"], public["nozzle"], public["bed"]) == (45.0, "Benchy.gcode", {"actual": 209.6, "target": 210.0}, {"actual": 58.2, "target": 60.0})
    assert (http.last["method"], http.last["url"], http.last["json"]) == ("POST", "http://10.0.0.8:8898/detail", FLASHFORGE_CREDENTIALS)


async def test_flashforge_without_a_job_or_heaters_reports_none() -> None:
    blank = {"status": "printing", "printProgress": None, "estimatedTime": None, "printFileName": "", "rightTemp": None, "platTemp": None}
    state = await INTEGRATIONS["flashforge"].fetch_state(RecordingHttp(body={"code": 0, "detail": blank}), FLASHFORGE_CONFIG)
    assert state.public() == {"status": "printing", "progress": 0.0, "job": None, "remaining_s": None, "nozzle": None, "bed": None, "outcome": None}
    overdue = await INTEGRATIONS["flashforge"].fetch_state(RecordingHttp(body={"code": 0, "detail": {**FLASHFORGE_DETAIL, "estimatedTime": -2.4}}), FLASHFORGE_CONFIG)
    assert overdue.remaining_s == 0


@pytest.mark.parametrize(
    ("answer", "error", "said"),
    [
        ((200, {"code": -2, "message": "Lan mode error"}), RuntimeError, "Turn on LAN-only mode on the FlashForge printer"),
        ((200, {"code": 1, "message": "SN is different"}), PermissionError, "refused the serial number or check code: SN is different"),
        ((200, {"code": 1, "message": "Access code is different"}), PermissionError, "refused the serial number or check code: Access code is different"),
        ((200, {"code": -1, "message": "Parameters is error"}), RuntimeError, "refused its state: Parameters is error"),
        ((200, {"code": "0", "detail": FLASHFORGE_DETAIL}), RuntimeError, "did not answer its state like its API: HTTP 200"),
        ((200, {"code": False, "detail": FLASHFORGE_DETAIL}), RuntimeError, "did not answer its state like its API: HTTP 200"),
        ((200, {"code": 0, "message": "Success"}), RuntimeError, "did not answer its state like its API: HTTP 200"),
        ((503, "unavailable"), RuntimeError, "rejected its state: HTTP 503"),
        (SIGN_IN_PAGE, RuntimeError, "did not answer its state like its API: HTTP 200"),
    ],
)
async def test_flashforge_that_refuses_or_answers_badly_says_why(answer: tuple[int, Any], error: type[Exception], said: str) -> None:
    with pytest.raises(error, match=said):
        await INTEGRATIONS["flashforge"].fetch_state(RecordingHttp(*answer), FLASHFORGE_CONFIG)


@pytest.mark.parametrize(
    ("action", "before", "sent", "shown"),
    [
        (DeviceAction.PAUSE, "printing", "pause", "pausing"),
        (DeviceAction.RESUME, "pause", "continue", "heating"),
        (DeviceAction.CANCEL, "printing", "cancel", "canceling"),
        (DeviceAction.CANCEL, "canceling", "cancel", "ready"),
    ],
)
async def test_flashforge_action_waits_for_the_printer_to_take_it(flashforge_printer, action: DeviceAction, before: str, sent: str, shown: str) -> None:
    flashforge_printer.detail["status"] = before
    await INTEGRATIONS["flashforge"].send(flashforge_printer, FLASHFORGE_CONFIG, action)
    assert flashforge_printer.sent == [{"cmd": "jobCtl_cmd", "args": {"jobID": "", "action": sent}}]
    assert flashforge_printer.detail["status"] == shown, "a cancel sent while a pause shows canceling waits for the print to end"
    assert all(call["json"].items() >= FLASHFORGE_CREDENTIALS.items() for call in flashforge_printer.calls)


async def test_flashforge_action_already_taken_or_with_no_print_sends_nothing(flashforge_printer) -> None:
    for status, action in (("pause", DeviceAction.PAUSE), ("printing", DeviceAction.RESUME), ("completed", DeviceAction.CANCEL)):
        flashforge_printer.detail["status"] = status
        await INTEGRATIONS["flashforge"].send(flashforge_printer, FLASHFORGE_CONFIG, action)
    flashforge_printer.detail["status"] = "ready"
    for action in (DeviceAction.PAUSE, DeviceAction.RESUME):
        with pytest.raises(RuntimeError, match=f"no print to {action.value}"):
            await INTEGRATIONS["flashforge"].send(flashforge_printer, FLASHFORGE_CONFIG, action)
    assert flashforge_printer.sent == []


async def test_flashforge_heater_targets_are_sent_in_whole_degrees(flashforge_printer) -> None:
    await INTEGRATIONS["flashforge"].heat(flashforge_printer, FLASHFORGE_CONFIG, "nozzle", 215.4)
    await INTEGRATIONS["flashforge"].heat(flashforge_printer, FLASHFORGE_CONFIG, "bed", 0.0)
    await INTEGRATIONS["flashforge"].heat(flashforge_printer, FLASHFORGE_CONFIG, "nozzle", 215.0)
    assert flashforge_printer.sent == [
        {"cmd": "temperatureCtl_cmd", "args": {"rightNozzle": 215}},
        {"cmd": "temperatureCtl_cmd", "args": {"platform": -100}},
    ]
    state = await INTEGRATIONS["flashforge"].fetch_state(flashforge_printer, FLASHFORGE_CONFIG)
    assert (state.nozzle.target, state.bed.target) == (215.0, 0.0)


async def test_flashforge_command_the_printer_does_not_take_raises(flashforge_printer, monkeypatch) -> None:
    flashforge_printer.takes_commands = False
    monkeypatch.setattr(flashforge, "_COMMAND_TIMEOUT_S", 0.05)
    with pytest.raises(RuntimeError, match="did not take the pause within 0.05 s"):
        await INTEGRATIONS["flashforge"].send(flashforge_printer, FLASHFORGE_CONFIG, DeviceAction.PAUSE)
    with pytest.raises(RuntimeError, match="did not take the nozzle target of 215 °C within 0.05 s"):
        await INTEGRATIONS["flashforge"].heat(flashforge_printer, FLASHFORGE_CONFIG, "nozzle", 215.0)


async def test_flashforge_canceling_on_the_way_to_a_pause_is_not_a_cancel(flashforge_printer, monkeypatch) -> None:
    flashforge_printer.takes_commands = False
    flashforge_printer.ahead = [{"status": "pausing"}, {"status": "canceling"}, {"status": "pause"}]
    monkeypatch.setattr(flashforge, "_COMMAND_TIMEOUT_S", 0.05)
    with pytest.raises(RuntimeError, match="did not take the cancel within 0.05 s"):
        await INTEGRATIONS["flashforge"].send(flashforge_printer, FLASHFORGE_CONFIG, DeviceAction.CANCEL)
    assert flashforge_printer.sent == [{"cmd": "jobCtl_cmd", "args": {"jobID": "", "action": "cancel"}}]


@pytest.mark.parametrize(
    ("stream", "cameras"),
    [
        ("", []),
        ("http://10.0.0.8:8080/?action=stream", [{"key": "camera", "name": "FlashForge camera", "source": {"kind": "url", "url": "http://10.0.0.8:8080/?action=stream"}}]),
        ("http://127.0.0.1:8080/?action=stream", [{"key": "camera", "name": "FlashForge camera", "source": {"kind": "url", "url": "http://10.0.0.8:8080/?action=stream"}}]),
    ],
)
async def test_flashforge_exposes_the_camera_the_printer_reports(stream: str, cameras: list[dict[str, Any]]) -> None:
    http = RecordingHttp(body={"code": 0, "detail": {**FLASHFORGE_DETAIL, "cameraStreamUrl": stream}})
    assert await INTEGRATIONS["flashforge"].cameras(http, FLASHFORGE_CONFIG) == cameras


async def test_flashforge_uploads_with_its_credentials_and_print_options_as_headers() -> None:
    http = RecordingHttp(body={"code": 0, "message": "Success"})
    await INTEGRATIONS["flashforge"].print_file(http, FLASHFORGE_CONFIG, "benchy.gcode", b"G28\nG1 X10\n")
    call = http.last
    assert (call["method"], call["url"], call["json"]) == ("POST", "http://10.0.0.8:8898/uploadGcode", None)
    assert call["headers"]["Content-Type"].startswith("multipart/form-data")
    assert {key: value for key, value in call["headers"].items() if not key.startswith("Content-")} == {
        **FLASHFORGE_CREDENTIALS,
        "fileSize": "11",
        "printNow": "true",
        "levelingBeforePrint": "false",
        "flowCalibration": "false",
        "firstLayerInspection": "false",
        "timeLapseVideo": "false",
        "useMatlStation": "false",
        "gcodeToolCnt": "0",
        "materialMappings": "W10=",
    }
    assert b'name="gcodeFile"; filename="benchy.gcode"\r\nContent-Type: application/octet-stream\r\n\r\nG28\nG1 X10\n' in call["data"]


@pytest.mark.parametrize(
    ("reply", "error", "said"),
    [
        ({"code": 2, "message": "Printer is Busy."}, RuntimeError, "refused benchy.gcode: Printer is Busy."),
        ({"code": 1, "message": "Access code is different"}, PermissionError, "refused the serial number or check code"),
    ],
)
async def test_flashforge_refused_upload_says_why(reply: dict[str, Any], error: type[Exception], said: str) -> None:
    with pytest.raises(error, match=said):
        await INTEGRATIONS["flashforge"].print_file(RecordingHttp(body=reply), FLASHFORGE_CONFIG, "benchy.gcode", b"G28\n")


async def test_flashforge_credentials_pasted_with_whitespace_are_sent_without_it() -> None:
    http = RecordingHttp(body={"code": 0, "detail": FLASHFORGE_DETAIL})
    adapter = INTEGRATIONS["flashforge"]
    await adapter.fetch_state(http, adapter.declared({"host": " 10.0.0.8\n", "serial_number": "SNADVA5M00001 ", "check_code": "3f9a0c1e\n"}))
    assert (http.last["url"], http.last["json"]) == ("http://10.0.0.8:8898/detail", FLASHFORGE_CREDENTIALS)


ELEGOO_CENTAURI_CONFIG = {"family": "centauri", "host": "192.168.1.90", "access_code": "Ab3dEf"}
ELEGOO_MOONRAKER_CONFIG = {"family": "moonraker", "host": "192.168.1.91", "api_key": "secret"}


class FakeCentauri:
    """pycentauri client stand-in for adapter contract tests."""

    def __init__(self, print_status: int = 13, camera_port: int = 3031, ack: int = 0) -> None:
        self.ack = ack
        self.state = SimpleNamespace(
            print_status=print_status,
            progress=42,
            filename="boat.gcode",
            temp_nozzle=204.7,
            temp_nozzle_target=205.0,
            temp_bed=None,
            temp_bed_target=None,
            print_info=SimpleNamespace(total_ticks=3000.0, current_ticks=2100.0),
            raw={},
        )
        self.camera_port = camera_port
        self.actions: list[str] = []
        self.targets: list[dict[str, float]] = []
        self.closed = False
        self._closed = False
        self.mainboard_id = "mainboard-id"

    def answer(self) -> Any:
        return SimpleNamespace(inner={"Cmd": 0, "Data": {"Ack": self.ack}})

    async def status(self) -> Any:
        return SimpleNamespace(**vars(self.state))

    async def set_temperatures(self, **targets: float) -> Any:
        self.targets.append(targets)
        return self.answer()

    async def pause(self) -> Any:
        self.actions.append("pause")
        return self.answer()

    async def resume(self) -> Any:
        self.actions.append("resume")
        return self.answer()

    async def stop(self) -> Any:
        self.actions.append("stop")
        return self.answer()

    async def close(self) -> None:
        self.closed = True
        self._closed = True


def _fake_centauri(client: FakeCentauri):
    async def connect(config: dict[str, Any]) -> FakeCentauri:
        return client

    return connect


async def test_elegoo_centauri_past_its_estimate_has_no_negative_time_left(monkeypatch) -> None:
    client = FakeCentauri()
    client.state.print_info = SimpleNamespace(total_ticks=3000.0, current_ticks=3300.0)
    monkeypatch.setattr(INTEGRATIONS["elegoo"], "_connect_centauri", _fake_centauri(client))
    state = await INTEGRATIONS["elegoo"].fetch_state(None, ELEGOO_CENTAURI_CONFIG)
    assert state.remaining_s == 0


@pytest.mark.parametrize(
    ("print_status", "expected", "outcome"),
    [
        (13, DeviceStatus.PRINTING, None),
        (27, DeviceStatus.PRINTING, None),
        (6, DeviceStatus.PAUSED, None),
        (0, DeviceStatus.IDLE, None),
        (8, DeviceStatus.IDLE, PrintOutcome.CANCELLED),
        (9, DeviceStatus.IDLE, PrintOutcome.FINISHED),
        (14, DeviceStatus.ERROR, PrintOutcome.ERROR),
        (99, DeviceStatus.UNKNOWN, None),
    ],
)
async def test_elegoo_centauri_normalises_states(monkeypatch, print_status: int, expected: DeviceStatus, outcome: PrintOutcome | None) -> None:
    client = FakeCentauri(print_status)
    monkeypatch.setattr(INTEGRATIONS["elegoo"], "_connect_centauri", _fake_centauri(client))
    state = await INTEGRATIONS["elegoo"].fetch_state(None, ELEGOO_CENTAURI_CONFIG)
    assert state.status is expected and state.outcome is outcome
    assert state.progress == 42.0
    assert state.job == "boat.gcode"
    assert state.remaining_s == 900
    assert state.public()["nozzle"] == {"actual": 204.7, "target": 205.0}
    assert state.bed is None, "a heater the printer does not report is absent"
    assert not client.closed


@pytest.mark.parametrize(
    ("machine_status", "print_status", "expected"),
    [
        (0, 0, DeviceStatus.UNKNOWN),
        (1, 0, DeviceStatus.IDLE),
        (2, 13, DeviceStatus.PRINTING),
        (2, 6, DeviceStatus.PAUSED),
        (3, 27, DeviceStatus.UNKNOWN),
        (4, 29, DeviceStatus.UNKNOWN),
        (5, 15, DeviceStatus.UNKNOWN),
        (6, 14, DeviceStatus.UNKNOWN),
    ],
)
async def test_elegoo_centauri_carbon_2_reads_a_job_only_from_idle_and_printing(
    monkeypatch, machine_status: int, print_status: int, expected: DeviceStatus
) -> None:
    """The print status is what pycentauri maps each machine state to, 0 being both initialising and a missing one."""
    client = FakeCentauri(print_status)
    client.state.raw = {"_cc2": {"machine_status": machine_status}}
    monkeypatch.setattr(INTEGRATIONS["elegoo"], "_connect_centauri", _fake_centauri(client))
    assert (await INTEGRATIONS["elegoo"].fetch_state(None, ELEGOO_CENTAURI_CONFIG)).status is expected


async def test_elegoo_centauri_heater_targets(monkeypatch) -> None:
    client = FakeCentauri()
    monkeypatch.setattr(INTEGRATIONS["elegoo"], "_connect_centauri", _fake_centauri(client))
    await INTEGRATIONS["elegoo"].heat(None, ELEGOO_CENTAURI_CONFIG, "nozzle", 205.0)
    await INTEGRATIONS["elegoo"].heat(None, ELEGOO_CENTAURI_CONFIG, "bed", 0.0)
    assert client.targets == [{"nozzle": 205.0}, {"bed": 0.0}]
    assert not client.closed


async def test_elegoo_centauri_actions_enable_control(monkeypatch) -> None:
    client = FakeCentauri()
    monkeypatch.setattr(INTEGRATIONS["elegoo"], "_connect_centauri", _fake_centauri(client))
    for action in (DeviceAction.PAUSE, DeviceAction.RESUME, DeviceAction.CANCEL):
        await INTEGRATIONS["elegoo"].send(None, ELEGOO_CENTAURI_CONFIG, action)
    assert client.actions == ["pause", "resume", "stop"]


async def test_elegoo_centauri_refused_commands_raise_and_keep_the_connection() -> None:
    client = FakeCentauri(ack=1)

    async def start_print(filename, *, storage="local"):
        return client.answer()

    async def upload_file(path, *, remote_name=None):
        return remote_name

    client.start_print, client.upload_file = start_print, upload_file
    adapter = ElegooAdapter()
    adapter._connections[adapter.connection_key(ELEGOO_CENTAURI_CONFIG)] = client
    with pytest.raises(RuntimeError, match="refused pause: Ack 1"):
        await adapter.send(None, ELEGOO_CENTAURI_CONFIG, DeviceAction.PAUSE)
    with pytest.raises(RuntimeError, match="refused the bed target"):
        await adapter.heat(None, ELEGOO_CENTAURI_CONFIG, "bed", 60.0)
    with pytest.raises(RuntimeError, match="refused to print benchy.gcode"):
        await adapter.print_file(None, ELEGOO_CENTAURI_CONFIG, "benchy.gcode", b"G1 X1\n")
    assert not client.closed, "a refusal says the connection works, and the poll shares it"


async def test_elegoo_centauri_target_out_of_range_keeps_the_connection() -> None:
    client = FakeCentauri()

    async def set_temperatures(**targets: float) -> Any:
        raise ValueError("bed target 140°C out of safe range 0..110")

    client.set_temperatures = set_temperatures
    adapter = ElegooAdapter()
    adapter._connections[adapter.connection_key(ELEGOO_CENTAURI_CONFIG)] = client
    with pytest.raises(ValueError, match="out of safe range"):
        await adapter.heat(None, ELEGOO_CENTAURI_CONFIG, "bed", 140.0)
    assert not client.closed


class RepeatingCentauri(FakeCentauri):
    """A Centauri Carbon 1 client, which answers status() with its last push for ever."""

    def __init__(self, pushes: list[Any]) -> None:
        super().__init__(print_status=0)
        self.pushes = pushes

    async def status(self) -> Any:
        return self.state

    async def watch(self) -> Any:
        yield self.state
        for push in self.pushes:
            self.state = push
            yield push
        await asyncio.Event().wait()


async def test_elegoo_centauri_waits_out_a_status_it_has_already_read(monkeypatch) -> None:
    adapter = ElegooAdapter()
    printing = SimpleNamespace(**{**vars(FakeCentauri().state), "print_status": 13})
    client = RepeatingCentauri([printing])
    monkeypatch.setattr(adapter, "_connect_centauri", _fake_centauri(client))
    assert (await adapter.fetch_state(None, ELEGOO_CENTAURI_CONFIG)).status is DeviceStatus.IDLE
    assert (await adapter.fetch_state(None, ELEGOO_CENTAURI_CONFIG)).status is DeviceStatus.PRINTING


async def test_elegoo_centauri_that_stops_reporting_fails_the_poll(monkeypatch) -> None:
    adapter = ElegooAdapter()
    client = RepeatingCentauri([])
    adapter._connections[adapter.connection_key(ELEGOO_CENTAURI_CONFIG)] = client
    monkeypatch.setattr("printguard.engine.integrations.elegoo._FRESH_STATUS_TIMEOUT_S", 0.01)
    assert (await adapter.fetch_state(None, ELEGOO_CENTAURI_CONFIG)).status is DeviceStatus.IDLE
    with pytest.raises(RuntimeError, match="stopped reporting"):
        await adapter.fetch_state(None, ELEGOO_CENTAURI_CONFIG)
    assert client.closed, "the poll that fails drops the connection, so the next one starts again"


@pytest.mark.parametrize(
    ("port", "url"),
    [(3031, "http://192.168.1.90:3031/video"), (8080, "http://192.168.1.90:8080/video")],
)
async def test_elegoo_centauri_exposes_built_in_camera(monkeypatch, port: int, url: str) -> None:
    monkeypatch.setattr(INTEGRATIONS["elegoo"], "_connect_centauri", _fake_centauri(FakeCentauri(camera_port=port)))
    cameras = await INTEGRATIONS["elegoo"].cameras(None, ELEGOO_CENTAURI_CONFIG)
    assert cameras == [
        {"key": "chamber", "name": "Chamber camera", "source": {"kind": "url", "url": url}}
    ]


async def test_elegoo_centauri_reuses_one_connection(monkeypatch) -> None:
    adapter = ElegooAdapter()
    client = FakeCentauri()
    connections: list[dict[str, Any]] = []

    async def discover_mainboard_id(host: str) -> str:
        return "discovered-id"

    async def connect_auto(host: str, **kwargs: Any) -> FakeCentauri:
        connections.append({"host": host, **kwargs})
        return client

    monkeypatch.setattr(adapter, "_discover_mainboard_id", discover_mainboard_id)
    monkeypatch.setattr("pycentauri.connect_auto", connect_auto)

    await adapter.fetch_state(None, ELEGOO_CENTAURI_CONFIG)
    await adapter.fetch_state(None, ELEGOO_CENTAURI_CONFIG)
    await adapter.cameras(None, ELEGOO_CENTAURI_CONFIG)

    assert connections == [
        {
            "host": "192.168.1.90",
            "access_code": "Ab3dEf",
            "enable_control": True,
            "mainboard_id": "discovered-id",
        }
    ]
    await adapter.close()
    assert client.closed


async def test_a_cancelled_centauri_connect_closes_what_it_went_on_to_open(monkeypatch) -> None:
    adapter = ElegooAdapter()
    client = FakeCentauri()
    opened = asyncio.Event()

    async def connect_auto(host: str, **kwargs: Any) -> FakeCentauri:
        await asyncio.sleep(0.05)
        opened.set()
        return client

    async def discover_mainboard_id(host: str) -> None:
        return None

    monkeypatch.setattr(adapter, "_discover_mainboard_id", discover_mainboard_id)
    monkeypatch.setattr("pycentauri.connect_auto", connect_auto)
    asked = asyncio.create_task(adapter.fetch_state(None, ELEGOO_CENTAURI_CONFIG))
    await asyncio.sleep(0.01)
    asked.cancel()
    await opened.wait()
    await asyncio.sleep(0.01)
    await asyncio.gather(*adapter._abandoned)
    assert client.closed and not adapter._connections


async def test_closing_a_centauri_carbon_2_that_is_slow_to_stop_does_not_stop_the_loop(monkeypatch) -> None:
    """paho's loop_stop joins a network thread that a printer which is off keeps in a reconnect for up to about 5 s."""
    adapter = ElegooAdapter()
    stopped: list[str] = []

    class SlowMqtt:
        running = True

        def disconnect(self) -> None:
            stopped.append("disconnect")
            time.sleep(0.4 if self.running else 0)

        def loop_stop(self) -> None:
            stopped.append("loop_stop")
            time.sleep(0.4 if self.running else 0)
            self.running = False

    class SlowCentauri(FakeCentauri):
        _mqtt = SlowMqtt()

        async def close(self) -> None:
            self._mqtt.disconnect()
            self._mqtt.loop_stop()
            await super().close()

    client = SlowCentauri()
    monkeypatch.setattr(adapter, "_connect_centauri", _fake_centauri(client))
    await adapter.fetch_state(None, ELEGOO_CENTAURI_CONFIG)
    adapter._connections[adapter.connection_key(ELEGOO_CENTAURI_CONFIG)] = client
    ticks = 0

    async def tick() -> None:
        nonlocal ticks
        while True:
            await asyncio.sleep(0.01)
            ticks += 1

    ticking = asyncio.create_task(tick())
    await adapter.close()
    ticking.cancel()
    assert client.closed and stopped[:2] == ["disconnect", "loop_stop"]
    assert ticks > 50, f"the loop ran {ticks} times in the 0.8 s it took to stop the connection"


async def test_elegoo_centauri_reconnects_after_failure(monkeypatch) -> None:
    adapter = ElegooAdapter()

    class FailingCentauri(FakeCentauri):
        async def status(self) -> Any:
            raise RuntimeError("connection lost")

    failed_client = FailingCentauri()
    clients = [failed_client, FakeCentauri()]

    async def discover_mainboard_id(host: str) -> None:
        return None

    async def connect_auto(host: str, **kwargs: Any) -> FakeCentauri:
        return clients.pop(0)

    monkeypatch.setattr(adapter, "_discover_mainboard_id", discover_mainboard_id)
    monkeypatch.setattr("pycentauri.connect_auto", connect_auto)

    with pytest.raises(RuntimeError, match="connection lost"):
        await adapter.fetch_state(None, ELEGOO_CENTAURI_CONFIG)
    assert failed_client.closed
    state = await adapter.fetch_state(None, ELEGOO_CENTAURI_CONFIG)
    assert state.status is DeviceStatus.PRINTING
    await adapter.close()


async def test_elegoo_centauri_reconnects_with_the_id_of_the_printer_now_at_the_address(monkeypatch) -> None:
    """pycentauri keeps an id it is given, so the last printer's id left a replacement at its address unanswered."""
    adapter = ElegooAdapter()

    class FailingCentauri(FakeCentauri):
        async def status(self) -> Any:
            raise RuntimeError("connection lost")

    discovered = ["first-id", "second-id", None]
    seeded: list[str | None] = []

    async def discover_mainboard_id(host: str) -> str | None:
        return discovered.pop(0)

    async def connect_auto(host: str, **kwargs: Any) -> FakeCentauri:
        seeded.append(kwargs["mainboard_id"])
        client = FailingCentauri()
        client.mainboard_id = kwargs["mainboard_id"]
        return client

    monkeypatch.setattr(adapter, "_discover_mainboard_id", discover_mainboard_id)
    monkeypatch.setattr("pycentauri.connect_auto", connect_auto)
    for _ in range(3):
        with pytest.raises(RuntimeError, match="connection lost"):
            await adapter.fetch_state(None, ELEGOO_CENTAURI_CONFIG)
    assert seeded == ["first-id", "second-id", "second-id"], "a printer discovery does not reach keeps the id it last had"


async def test_elegoo_moonraker_reuses_klipper_protocol() -> None:
    body = {
        "result": {
            "status": {
                "print_stats": {"state": "printing", "filename": "part.gcode", "print_duration": 60.0, "filament_used": 0.0},
                "virtual_sdcard": {"progress": 0.5},
            }
        }
    }
    http = RecordingHttp(body=body)
    state = await INTEGRATIONS["elegoo"].fetch_state(http, ELEGOO_MOONRAKER_CONFIG)
    assert state.status is DeviceStatus.PREPARING
    body["result"]["status"]["print_stats"]["filament_used"] = 4.2
    state = await INTEGRATIONS["elegoo"].fetch_state(http, ELEGOO_MOONRAKER_CONFIG)
    assert state.status is DeviceStatus.PRINTING
    assert state.progress == 50.0
    assert http.last["url"] == "http://192.168.1.91:7125/printer/objects/query?print_stats&virtual_sdcard&toolhead=extruder&extruder&heater_bed"
    assert http.last["headers"] == {"X-Api-Key": "secret"}
    http = RecordingHttp(body=MOONRAKER_OK)
    await INTEGRATIONS["elegoo"].send(http, ELEGOO_MOONRAKER_CONFIG, DeviceAction.PAUSE)
    assert http.last["url"] == "http://192.168.1.91:7125/printer/print/pause"
    await INTEGRATIONS["elegoo"].heat(http, ELEGOO_MOONRAKER_CONFIG, "bed", 60.0)
    assert http.last["url"] == "http://192.168.1.91:7125/printer/gcode/script"
    assert http.last["json"] == {"script": "SET_HEATER_TEMPERATURE HEATER=heater_bed TARGET=60"}


def test_elegoo_offers_both_families_and_hides_their_credentials() -> None:
    adapter = INTEGRATIONS["elegoo"]
    assert adapter.schema["properties"]["family"]["enum"] == ["centauri", "moonraker"]
    assert adapter.secret_keys() == {"access_code", "api_key"}


PRUSA_CONFIG = {"base_url": "http://192.168.1.80", "password": "secret"}
PRUSA_STATUS = {"printer": {"state": "PRINTING", "temp_nozzle": 214.8, "target_nozzle": 215.0, "temp_bed": 59.6, "target_bed": 60.0}}


def _prusa_job(value: Any):
    async def _job(config: dict[str, Any]) -> Any:
        return value

    return _job


def _prusa_read(job: Any, status: Any = PRUSA_STATUS):
    async def _read(config: dict[str, Any]) -> Any:
        return job, status

    return _read


@pytest.mark.parametrize(
    ("job_state", "expected", "outcome"),
    [
        ("PRINTING", DeviceStatus.PRINTING, None),
        ("PAUSED", DeviceStatus.PAUSED, None),
        ("FINISHED", DeviceStatus.IDLE, PrintOutcome.FINISHED),
        ("STOPPED", DeviceStatus.IDLE, PrintOutcome.CANCELLED),
        ("ERROR", DeviceStatus.ERROR, PrintOutcome.ERROR),
        ("", DeviceStatus.UNKNOWN, None),
    ],
)
async def test_prusa_normalises_job_states(monkeypatch, job_state: str, expected: DeviceStatus, outcome: PrintOutcome | None) -> None:
    job = {"id": 3, "state": job_state, "progress": 42, "time_remaining": 1800, "file": {"display_name": "boat.gcode", "name": "BOAT~1.GCO"}}
    monkeypatch.setattr(INTEGRATIONS["prusa"], "_read", _prusa_read(job))
    state = await INTEGRATIONS["prusa"].fetch_state(None, PRUSA_CONFIG)
    assert state.status is expected and state.outcome is outcome
    assert state.progress == 42.0
    assert state.job == "boat.gcode"
    assert state.remaining_s == 1800
    assert state.public()["nozzle"] == {"actual": 214.8, "target": 215.0}
    assert state.public()["bed"] == {"actual": 59.6, "target": 60.0}


async def test_prusa_no_active_job_is_idle(monkeypatch) -> None:
    monkeypatch.setattr(INTEGRATIONS["prusa"], "_read", _prusa_read(None, {"printer": {**PRUSA_STATUS["printer"], "state": "IDLE"}}))
    state = await INTEGRATIONS["prusa"].fetch_state(None, PRUSA_CONFIG)
    assert state.status is DeviceStatus.IDLE
    assert state.job is None, "204 No Content from /api/v1/job is idle, not a phantom job"
    assert state.public()["bed"] == {"actual": 59.6, "target": 60.0}, "an idle printer still reports its heaters"


@pytest.mark.parametrize("status", [{}, {"printer": {}}])
async def test_prusa_that_says_nothing_of_its_state_is_not_idle(monkeypatch, status: dict[str, Any]) -> None:
    monkeypatch.setattr(INTEGRATIONS["prusa"], "_read", _prusa_read(None, status))
    state = await INTEGRATIONS["prusa"].fetch_state(None, PRUSA_CONFIG)
    assert state.status is DeviceStatus.UNKNOWN, "missing data is not a positive not-printing, which would stand a monitor down"


async def test_prusa_unreachable_says_why(monkeypatch) -> None:
    async def boom(config: dict[str, Any]) -> Any:
        raise ConnectionError("no route to printer")

    monkeypatch.setattr(INTEGRATIONS["prusa"], "_read", boom)
    with pytest.raises(ConnectionError, match="no route to printer"):
        await INTEGRATIONS["prusa"].fetch_state(None, PRUSA_CONFIG)


async def _prusa_answering(status_line: str, headers: str = "") -> tuple[asyncio.Server, dict[str, str]]:
    async def answer(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await reader.readuntil(b"\r\n\r\n")
        writer.write(f"HTTP/1.1 {status_line}\r\nContent-Length: 0\r\nConnection: close\r\n{headers}\r\n".encode())
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(answer, "127.0.0.1", 0)
    return server, {"base_url": f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}", "password": "pw"}


async def test_prusa_behind_a_redirect_names_where_it_went() -> None:
    server, config = await _prusa_answering("301 Moved Permanently", "Location: https://printer.local/\r\n")
    async with server:
        with pytest.raises(RuntimeError, match=r"redirects to https://printer\.local"):
            await INTEGRATIONS["prusa"].fetch_state(None, config)


async def test_prusa_upload_behind_a_redirect_names_where_it_went() -> None:
    server, config = await _prusa_answering("301 Moved Permanently", "Location: https://printer.local/\r\n")
    async with server:
        with pytest.raises(RuntimeError, match=r"redirects to https://printer\.local"):
            await INTEGRATIONS["prusa"].print_file(None, config, "benchy.gcode", b"G28")


async def test_prusa_upload_to_something_that_lists_no_storage_says_it_is_not_prusalink() -> None:
    server, config = await _prusa_answering("200 OK")
    async with server:
        with pytest.raises(RuntimeError, match="PrusaLink did not answer like its API$"):
            await INTEGRATIONS["prusa"].print_file(None, config, "benchy.gcode", b"G28")


@pytest.mark.parametrize(("answer", "said"), [("404 Not Found", "PrusaLink did not answer like its API: HTTP 404"), ("200 OK", "PrusaLink did not answer like its API$")])
async def test_prusa_that_answers_like_something_else_says_so(answer: str, said: str) -> None:
    server, config = await _prusa_answering(answer)
    async with server:
        with pytest.raises(RuntimeError, match=said):
            await INTEGRATIONS["prusa"].fetch_state(None, config)


async def test_prusa_refusing_a_pause_says_the_printer_is_in_the_way(monkeypatch) -> None:
    server, config = await _prusa_answering("409 Conflict")
    monkeypatch.setattr(INTEGRATIONS["prusa"], "_job", _prusa_job({"id": 7, "state": "PAUSED"}))
    async with server:
        with pytest.raises(RuntimeError, match="HTTP 409"):
            await INTEGRATIONS["prusa"].send(None, config, DeviceAction.PAUSE)


async def test_prusa_answering_with_an_error_names_the_status() -> None:
    server, config = await _prusa_answering("502 Bad Gateway")
    async with server:
        with pytest.raises(RuntimeError, match="HTTP 502"):
            await INTEGRATIONS["prusa"].fetch_state(None, config)


@pytest.mark.parametrize(
    ("job", "printer_state", "expected"),
    [
        ({"id": 1, "state": "ATTENTION"}, "ATTENTION", DeviceStatus.UNKNOWN),
        ({"id": 1, "state": "PAUSED"}, "ATTENTION", DeviceStatus.UNKNOWN),
        ({"id": 1, "state": "PAUSED"}, "PAUSED", DeviceStatus.PAUSED),
        ({"id": 1, "state": "PRINTING"}, "ATTENTION", DeviceStatus.PRINTING),
        ({"id": 1, "state": "BUSY"}, "BUSY", DeviceStatus.UNKNOWN),
        ({"id": 1, "state": "READY"}, "READY", DeviceStatus.IDLE),
        (None, "IDLE", DeviceStatus.IDLE),
        (None, "READY", DeviceStatus.IDLE),
        (None, "FINISHED", DeviceStatus.IDLE),
        (None, "ERROR", DeviceStatus.ERROR),
        (None, "BUSY", DeviceStatus.UNKNOWN),
        (None, "ATTENTION", DeviceStatus.UNKNOWN),
        (None, "PRINTING", DeviceStatus.PRINTING),
        (None, "PAUSED", DeviceStatus.PAUSED),
    ],
)
async def test_prusa_takes_the_printers_own_state_for_what_the_job_does_not_say(monkeypatch, job: Any, printer_state: str, expected: DeviceStatus) -> None:
    monkeypatch.setattr(INTEGRATIONS["prusa"], "_read", _prusa_read(job, {"printer": {"state": printer_state}}))
    state = await INTEGRATIONS["prusa"].fetch_state(None, PRUSA_CONFIG)
    assert state.status is expected


async def test_prusa_falls_back_to_raw_filename(monkeypatch) -> None:
    job = {"id": 1, "state": "PRINTING", "progress": 0, "file": {"name": "BOAT~1.GCO"}}
    monkeypatch.setattr(INTEGRATIONS["prusa"], "_read", _prusa_read(job, {"printer": {}}))
    state = await INTEGRATIONS["prusa"].fetch_state(None, PRUSA_CONFIG)
    assert state.job == "BOAT~1.GCO", "without a display name the raw 8.3 file name is used"
    assert state.nozzle is None and state.remaining_s is None


async def test_prusa_heaters_are_read_only() -> None:
    assert INTEGRATIONS["prusa"].heater_control is False, "PrusaLink has no endpoint that sets a temperature"
    with pytest.raises(RuntimeError, match="cannot set heater targets"):
        await INTEGRATIONS["prusa"].heat(None, PRUSA_CONFIG, "nozzle", 200.0)


async def test_prusa_commands_target_the_active_job_id(monkeypatch) -> None:
    commands: list[tuple[int, DeviceAction]] = []
    monkeypatch.setattr(INTEGRATIONS["prusa"], "_job", _prusa_job({"id": 7, "state": "PRINTING", "progress": 0}))

    async def record(config: dict[str, Any], job_id: int, action: DeviceAction) -> None:
        commands.append((job_id, action))

    monkeypatch.setattr(INTEGRATIONS["prusa"], "_command", record)
    for action in (DeviceAction.PAUSE, DeviceAction.RESUME, DeviceAction.CANCEL):
        await INTEGRATIONS["prusa"].send(None, PRUSA_CONFIG, action)
    assert commands == [(7, DeviceAction.PAUSE), (7, DeviceAction.RESUME), (7, DeviceAction.CANCEL)]


async def test_prusa_send_without_active_job_raises(monkeypatch) -> None:
    monkeypatch.setattr(INTEGRATIONS["prusa"], "_job", _prusa_job(None))
    with pytest.raises(RuntimeError, match="no active job"):
        await INTEGRATIONS["prusa"].send(None, PRUSA_CONFIG, DeviceAction.PAUSE)


def test_sanitise_monitor_clamps_and_defaults() -> None:
    record = sanitise_monitor(
        "m1",
        {
            "name": "   ",
            "threshold": 9,
            "consecutive": 99,
            "cooldown_s": 10_000,
        },
    )
    assert record["name"] == "Monitor"
    assert record["threshold"] == 0.95
    assert record["consecutive"] == 30
    assert record["cooldown_s"] == 600


def test_persisted_monitor_keeps_only_configuration() -> None:
    record = {**sanitise_monitor("m1", {}), "alert": {"score": 0.9}, "watching": True, "sensitivity": 3.0}
    assert set(persisted_monitor(record)) == {"id", *MONITOR_DEFAULTS}, "runtime and retired fields must not be saved"


def test_sanitise_printer_validates_provider() -> None:
    record = sanitise_printer("p1", {"provider": "octoprint", "config": {"base_url": "http://op"}})
    assert record["provider"] == "octoprint"
    assert record["name"] == INTEGRATIONS["octoprint"].label, "an unnamed printer defaults to its service label"
    assert record["config"] == {"base_url": "http://op"}
    with pytest.raises(ValueError):
        sanitise_printer("p1", {})
    with pytest.raises(ValueError):
        sanitise_printer("p1", {"provider": "nope"})


def test_monitor_watching_follows_the_last_reported_status() -> None:
    printers = PrinterRegistry()
    unlinked = sanitise_monitor("m1", {})
    assert monitor_watching(unlinked, printers), "no printer linked means always watched"

    printer = Printer(id="p1", name="P", provider="octoprint", config={})
    printers.add(printer)
    linked = sanitise_monitor("m1", {"printer_id": "p1"})
    assert monitor_watching(linked, printers), "no state polled yet means watched"
    printer.observe({"status": "unknown", "progress": 0.0, "job": None})
    assert monitor_watching(linked, printers), "nothing readable yet means watched"
    for status, watched in (
        ("printing", True),
        ("offline", True),
        ("unknown", True),
        ("idle", False),
        ("offline", False),
        ("unknown", False),
        ("printing", True),
        ("paused", False),
        ("error", False),
    ):
        printer.observe({"status": status, "progress": 0.0, "job": None})
        assert monitor_watching(linked, printers) is watched, f"{status} should be watched={watched}"

    printer.observe({"status": "printing", "progress": 0.0, "job": None})
    linked["enabled"] = False
    assert not monitor_watching(linked, printers), "disabled monitors are never watched"


def test_an_embedding_is_scored_with_the_prototype_softmax() -> None:
    assets = model_assets({"success": np.zeros(1, np.float32), "failure": np.full(1, 2.0, np.float32)})
    failing = vision.classify(np.array([1.5], np.float32), assets)
    assert failing == {"prediction": "failure", "defect_score": pytest.approx(1 / (1 + np.exp(-2.0)))}
    assert vision.classify(np.array([0.5], np.float32), assets)["defect_score"] == pytest.approx(1 - failing["defect_score"])
    assert vision.classify(np.array([1.0], np.float32), assets)["defect_score"] == 0.5


def test_a_model_that_gives_its_own_probability_is_read_as_it_is() -> None:
    assert vision.classify(np.float32(0.8), model_assets()) == {"prediction": "failure", "defect_score": pytest.approx(0.8)}
    assert vision.classify(np.float32(0.2), model_assets())["prediction"] == "success"


def test_default_threshold_is_reachable_with_the_shipped_prototypes() -> None:
    assets = load_assets(Path("models/legacy"))
    on_failure = vision.classify(assets.prototypes["failure"], assets)["defect_score"]
    assert on_failure > sanitise_monitor("m1", {})["threshold"], "a frame on the failure prototype must be able to alert"


@pytest.mark.parametrize("prototypes", [{"success": np.zeros(4, np.float32), "failure": np.ones(4, np.float32)}, None])
def test_classify_rejects_non_finite_output(prototypes: dict[str, np.ndarray] | None) -> None:
    with pytest.raises(ValueError, match="non-finite"):
        vision.classify(np.array([np.nan, 0, 0, 0], dtype=np.float32) if prototypes else np.float32(np.inf), model_assets(prototypes))


def test_print_formats_and_heater_control_travel_with_adapter_meta() -> None:
    meta = {m["id"]: (m["formats"], m["heater_control"]) for m in (adapter.meta() for adapter in INTEGRATIONS.values())}
    assert meta == {
        "octoprint": (["gcode", "gco", "g"], True),
        "klipper": (["gcode", "gco", "g"], True),
        "prusa": (["gcode", "bgcode"], False),
        "bambu": (["3mf"], True),
        "elegoo": (["gcode"], True),
        "ultimaker": (["gcode"], False),
        "creality": (["gcode"], True),
        "flashforge": (["gcode"], True),
    }


async def test_an_adapter_without_uploads_says_so() -> None:
    class Bare(IntegrationAdapter):
        id, label, docs_url, schema = "bare", "Bare", "", {}

        async def fetch_state(self, http, config):
            return DeviceState(DeviceStatus.IDLE)

        async def send(self, http, config, action):
            pass

    assert Bare().formats == () and Bare().heater_control is False
    with pytest.raises(RuntimeError, match="cannot receive print files"):
        await Bare().print_file(None, {}, "x.gcode", b"")
    with pytest.raises(RuntimeError, match="cannot set heater targets"):
        await Bare().heat(None, {}, "nozzle", 200.0)
    assert DeviceState(DeviceStatus.IDLE).public() == {"status": "idle", "progress": 0.0, "job": None, "remaining_s": None, "nozzle": None, "bed": None, "outcome": None}


async def test_octoprint_uploads_selected_and_printing() -> None:
    http = RecordingHttp(status=201, body=OCTOPRINT_UPLOADED)
    await INTEGRATIONS["octoprint"].print_file(http, {"base_url": "http://op/", "api_key": "k"}, "benchy.gcode", b"G1 X1\n")
    call = http.last
    assert (call["method"], call["url"]) == ("POST", "http://op/api/files/local")
    assert call["headers"]["X-Api-Key"] == "k" and call["headers"]["Content-Type"].startswith("multipart/form-data")
    assert b'name="select"\r\n\r\ntrue\r\n' in call["data"] and b'name="print"\r\n\r\ntrue\r\n' in call["data"]
    assert b'name="file"; filename="benchy.gcode"\r\nContent-Type: application/octet-stream\r\n\r\nG1 X1\n' in call["data"]
    with pytest.raises(RuntimeError, match="HTTP 415"):
        await INTEGRATIONS["octoprint"].print_file(RecordingHttp(status=415), {"base_url": "http://op", "api_key": "k"}, "x.gcode", b"")


@pytest.mark.parametrize("command", ["pause", "resume", "cancel", "nozzle", "bed"])
async def test_octoprint_that_answers_a_command_with_a_page_has_not_taken_it(command: str) -> None:
    http = RecordingHttp(*SIGN_IN_PAGE)
    adapter = INTEGRATIONS["octoprint"]
    with pytest.raises(RuntimeError, match="did not answer .* like its API: HTTP 200"):
        if command in ("nozzle", "bed"):
            await adapter.heat(http, {"base_url": "http://op"}, command, 200.0)
        else:
            await adapter.send(http, {"base_url": "http://op"}, DeviceAction(command))


@pytest.mark.parametrize("answer", [SIGN_IN_PAGE, (201, "<html>Sign in</html>"), (200, OCTOPRINT_UPLOADED), (201, {"effectivePrint": True})])
async def test_octoprint_that_answers_an_upload_with_something_else_has_not_taken_it(answer: tuple[int, Any]) -> None:
    with pytest.raises(RuntimeError, match="did not answer benchy.gcode like its API"):
        await INTEGRATIONS["octoprint"].print_file(RecordingHttp(*answer), {"base_url": "http://op"}, "benchy.gcode", b"G1\n")


async def test_octoprint_upload_it_stored_but_did_not_start_raises() -> None:
    stored = {"files": {"local": {"name": "benchy.gcode"}}, "done": True, "effectiveSelect": False, "effectivePrint": False}
    with pytest.raises(RuntimeError, match="did not start printing"):
        await INTEGRATIONS["octoprint"].print_file(RecordingHttp(status=201, body=stored), {"base_url": "http://op", "api_key": "k"}, "benchy.gcode", b"G1 X1\n")


async def test_octoprint_before_1_8_started_the_print_it_does_not_report() -> None:
    """effectivePrint came with OctoPrint 1.8.0, and an older one's upload reply was refused as not OctoPrint's."""
    stored = {"files": {"local": {"name": "benchy.gcode"}}, "done": True}
    await INTEGRATIONS["octoprint"].print_file(RecordingHttp(status=201, body=stored), {"base_url": "http://op", "api_key": "k"}, "benchy.gcode", b"G1 X1\n")


def test_prusa_signs_in_as_maker_unless_another_username_is_given() -> None:
    from printguard.engine.integrations.prusa import _username

    assert _username({"password": "p"}) == _username({"username": ""}) == "maker"
    assert _username({"username": "olly"}) == "olly"


MOONRAKER_UPLOADED = {"item": {"path": "benchy.gcode", "root": "gcodes"}, "print_started": True, "print_queued": False, "action": "create_file"}


@pytest.mark.parametrize("command", ["pause", "resume", "cancel", "nozzle", "bed"])
async def test_klipper_that_answers_a_command_with_a_page_has_not_taken_it(command: str) -> None:
    http = RecordingHttp(*SIGN_IN_PAGE)
    adapter = INTEGRATIONS["klipper"]
    with pytest.raises(RuntimeError, match="did not answer.* like its API: HTTP 200"):
        if command in ("nozzle", "bed"):
            await adapter.heat(http, {"base_url": "http://kl"}, command, 200.0)
        else:
            await adapter.send(http, {"base_url": "http://kl"}, DeviceAction(command))


@pytest.mark.parametrize("answer", [SIGN_IN_PAGE, (201, "<html>Sign in</html>"), (200, MOONRAKER_UPLOADED), (201, {"result": "ok"})])
async def test_klipper_that_answers_an_upload_with_something_else_has_not_taken_it(answer: tuple[int, Any]) -> None:
    with pytest.raises(RuntimeError, match="did not answer benchy.gcode like its API"):
        await INTEGRATIONS["klipper"].print_file(RecordingHttp(*answer), {"base_url": "http://mr:7125"}, "benchy.gcode", b"G1\n")


async def test_klipper_upload_that_moonraker_queued_says_it_may_start_later() -> None:
    queued = {**MOONRAKER_UPLOADED, "print_started": False, "print_queued": True}
    with pytest.raises(RuntimeError, match="queued benchy.gcode and will print it when the printer is free"):
        await INTEGRATIONS["klipper"].print_file(RecordingHttp(status=201, body=queued), {"base_url": "http://mr:7125"}, "benchy.gcode", b"G1\n")


async def test_klipper_upload_that_does_not_start_the_print_raises() -> None:
    stored = {**MOONRAKER_UPLOADED, "print_started": False}
    with pytest.raises(RuntimeError, match="did not start printing"):
        await INTEGRATIONS["klipper"].print_file(RecordingHttp(status=201, body=stored), {"base_url": "http://mr:7125"}, "benchy.gcode", b"G1 X1\n")


async def test_klipper_uploads_into_gcodes_and_prints() -> None:
    http = RecordingHttp(status=201, body=MOONRAKER_UPLOADED)
    await INTEGRATIONS["klipper"].print_file(http, {"base_url": "http://mr:7125", "api_key": "s"}, "benchy.gcode", b"G1 X1\n")
    call = http.last
    assert (call["method"], call["url"]) == ("POST", "http://mr:7125/server/files/upload")
    assert call["headers"]["X-Api-Key"] == "s"
    assert b'name="root"\r\n\r\ngcodes\r\n' in call["data"] and b'name="print"\r\n\r\ntrue\r\n' in call["data"]
    assert b'filename="benchy.gcode"' in call["data"]
    with pytest.raises(RuntimeError, match="HTTP 400"):
        await INTEGRATIONS["klipper"].print_file(RecordingHttp(status=400), {"base_url": "http://mr:7125"}, "x.gcode", b"")


class FakePrusaLink:
    """A loopback PrusaLink that challenges every request without digest credentials."""

    def __init__(self, storages: list[dict[str, Any]], listing: int = 200, stored: str = "201 Created") -> None:
        self.storages, self.listing, self.stored = storages, listing, stored
        self.received: list[tuple[str, str, bool, dict[str, str], bytes]] = []

    async def __aenter__(self) -> dict[str, str]:
        self.server = await asyncio.start_server(self.answer, "127.0.0.1", 0)
        return {"base_url": f"http://127.0.0.1:{self.server.sockets[0].getsockname()[1]}", "password": "pw"}

    async def __aexit__(self, *_: Any) -> None:
        self.server.close()
        await self.server.wait_closed()

    async def answer(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        head = (await reader.readuntil(b"\r\n\r\n")).decode().split("\r\n")
        method, path, _ = head[0].split(" ")
        headers = {name.lower(): value for name, _, value in (line.partition(": ") for line in head[1:] if line)}
        body = await reader.readexactly(int(headers.get("content-length", 0)))
        authorised = headers.get("authorization", "").startswith("Digest ")
        self.received.append((method, path, authorised, headers, body))
        if not authorised:
            status, extra, payload = "401 Unauthorized", 'WWW-Authenticate: Digest realm="Printer API", nonce="abc123"\r\n', b""
        elif method == "GET":
            status, extra = f"{self.listing} Listing", "Content-Type: application/json\r\n"
            payload = jsonlib.dumps({"storage_list": self.storages}).encode()
        else:
            status, extra, payload = self.stored, "", b""
        writer.write(f"HTTP/1.1 {status}\r\nContent-Length: {len(payload)}\r\nConnection: close\r\n{extra}\r\n".encode() + payload)
        await writer.drain()
        writer.close()


async def test_prusa_puts_onto_the_first_writable_storage_and_sends_the_file_once() -> None:
    printer = FakePrusaLink(
        [
            {"path": "/local", "available": False},
            {"path": "/sdcard", "available": True, "read_only": True},
            {"path": "/usb", "available": True, "read_only": False},
        ]
    )
    async with printer as config:
        await INTEGRATIONS["prusa"].print_file(None, config, "benchy.bgcode", b"GCDE" * 1000)
    assert [(method, path, authorised, len(body)) for method, path, authorised, _, body in printer.received] == [
        ("GET", "/api/v1/storage", False, 0),
        ("GET", "/api/v1/storage", True, 0),
        ("PUT", "/api/v1/files/usb/benchy.bgcode", True, 4000),
    ], "the challenge the listing answered signs the upload, so the file crosses the network once"
    upload = printer.received[-1][3]
    assert (upload["content-type"], upload["print-after-upload"], upload["overwrite"]) == ("text/x.gcode", "?1", "?1"), (
        "PrusaLink on a Raspberry Pi sniffs the destination for any other type, which fails for a new file name"
    )


async def test_prusa_that_answers_an_upload_with_something_else_has_not_taken_it() -> None:
    async with FakePrusaLink([{"path": "/usb", "available": True}], stored="200 OK") as config:
        with pytest.raises(RuntimeError, match="did not answer the file like its API: HTTP 200"):
            await INTEGRATIONS["prusa"].print_file(None, config, "benchy.gcode", b"G1")


async def test_prusa_commands_are_taken_on_a_204_and_on_nothing_else() -> None:
    for action, method, path in (
        (DeviceAction.PAUSE, "PUT", "/api/v1/job/7/pause"),
        (DeviceAction.RESUME, "PUT", "/api/v1/job/7/resume"),
        (DeviceAction.CANCEL, "DELETE", "/api/v1/job/7"),
    ):
        async with FakePrusaLink([], stored="204 No Content") as config:
            await INTEGRATIONS["prusa"]._command(config, 7, action)
        async with FakePrusaLink([], stored="200 OK") as config:
            with pytest.raises(RuntimeError, match=f"did not answer {action.value} like its API: HTTP 200"):
                await INTEGRATIONS["prusa"]._command(config, 7, action)
    commands = FakePrusaLink([], stored="204 No Content")
    async with commands as config:
        await INTEGRATIONS["prusa"]._command(config, 7, DeviceAction.CANCEL)
    assert [(method, path) for method, path, *_ in commands.received] == [("DELETE", "/api/v1/job/7"), ("DELETE", "/api/v1/job/7")]


async def test_prusa_without_storage_raises() -> None:
    printer = FakePrusaLink([{"path": "/usb", "available": False}])
    async with printer as config:
        with pytest.raises(RuntimeError, match="no storage"):
            await INTEGRATIONS["prusa"].print_file(None, config, "benchy.gcode", b"G1")
    assert not [method for method, *_ in printer.received if method == "PUT"]
    async with FakePrusaLink([], listing=403) as config:
        with pytest.raises(RuntimeError, match="refused to list its storage: HTTP 403"):
            await INTEGRATIONS["prusa"].print_file(None, config, "benchy.gcode", b"G1")


async def test_bambu_uploads_over_ftps_then_prints_the_plate(monkeypatch) -> None:
    from test_gcode import sliced_3mf

    steps: list[Any] = []
    monkeypatch.setattr(INTEGRATIONS["bambu"], "_upload", lambda config, filename, data: steps.append(("upload", filename, data)))
    monkeypatch.setattr(INTEGRATIONS["bambu"], "_publish", lambda config, payload: steps.append(("publish", payload)))
    monkeypatch.setattr(INTEGRATIONS["bambu"], "_product", lambda config: "Bambu Lab P1S")
    data = sliced_3mf(plate="03")
    await INTEGRATIONS["bambu"].print_file(None, BAMBU_CONFIG, "benchy.3mf", data)
    assert steps[0] == ("upload", "benchy.3mf", data), "the file is on the SD card before the print is asked for"
    assert steps[1] == (
        "publish",
        {
            "print": {
                "sequence_id": "0",
                "command": "project_file",
                "param": "Metadata/plate_03.gcode",
                "url": "file:///sdcard/benchy.3mf",
                "subtask_name": "benchy",
                "bed_type": "auto",
                "timelapse": False,
                "bed_leveling": True,
                "flow_cali": False,
                "vibration_cali": False,
                "layer_inspect": False,
                "use_ams": False,
                "ams_mapping": [0],
                "profile_id": "0",
                "project_id": "0",
                "subtask_id": "0",
                "task_id": "0",
            }
        },
    )


async def test_bambu_refuses_an_unsliced_3mf_before_touching_the_printer(monkeypatch) -> None:
    import io
    import zipfile

    touched: list[str] = []
    monkeypatch.setattr(INTEGRATIONS["bambu"], "_upload", lambda config, filename, data: touched.append(filename))
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("3D/3dmodel.model", "<model/>")
    with pytest.raises(ValueError, match="not been sliced"):
        await INTEGRATIONS["bambu"].print_file(None, BAMBU_CONFIG, "model.3mf", buffer.getvalue())
    assert touched == []


async def test_elegoo_centauri_uploads_then_starts(monkeypatch) -> None:
    from pathlib import Path

    client = FakeCentauri()
    steps: list[Any] = []

    async def upload_file(path, *, remote_name=None):
        steps.append(("upload", remote_name, Path(path).read_bytes()))
        return remote_name

    async def start_print(filename, *, storage="local"):
        steps.append(("start", filename, storage))
        return client.answer()

    client.upload_file = upload_file
    client.start_print = start_print
    monkeypatch.setattr(INTEGRATIONS["elegoo"], "_connect_centauri", _fake_centauri(client))
    await INTEGRATIONS["elegoo"].print_file(None, ELEGOO_CENTAURI_CONFIG, "benchy.gcode", b"G1 X1\n")
    assert steps == [("upload", "benchy.gcode", b"G1 X1\n"), ("start", "benchy.gcode", "local")]
    assert not client.closed


async def test_elegoo_moonraker_family_uploads_through_moonraker() -> None:
    http = RecordingHttp(status=201, body=MOONRAKER_UPLOADED)
    await INTEGRATIONS["elegoo"].print_file(http, ELEGOO_MOONRAKER_CONFIG, "benchy.gcode", b"G1\n")
    assert http.last["url"] == "http://192.168.1.91:7125/server/files/upload"
    assert http.last["headers"]["X-Api-Key"] == "secret"


@pytest.mark.parametrize(
    ("api_ports", "base_url", "stream", "resolved"),
    [
        (klipper._API_PORTS, "http://pi.lan:7125", "/webcam/?action=stream", "http://pi.lan/webcam/?action=stream"),
        (klipper._API_PORTS, "http://pi.lan:7126", "/webcam2/?action=stream", "http://pi.lan/webcam2/?action=stream"),
        (klipper._API_PORTS, "https://pi.lan:7130", "/webcam/?action=stream", "https://pi.lan/webcam/?action=stream"),
        (klipper._API_PORTS, "http://pi.lan:8080", "/webcam/?action=stream", "http://pi.lan:8080/webcam/?action=stream"),
        (klipper._API_PORTS, "http://pi.lan", "/webcam/?action=stream", "http://pi.lan/webcam/?action=stream"),
        (klipper._API_PORTS, "http://[fd00::7]:7125", "/webcam/?action=stream", "http://[fd00::7]/webcam/?action=stream"),
        (klipper._API_PORTS, "http://[fd00::7]:8080", "/webcam/?action=stream", "http://[fd00::7]:8080/webcam/?action=stream"),
        (klipper._API_PORTS, "http://[fd00::7]", "/webcam/?action=stream", "http://[fd00::7]/webcam/?action=stream"),
        (octoprint._API_PORTS, "http://octopi.local:5000", "/webcam/?action=stream", "http://octopi.local/webcam/?action=stream"),
        (octoprint._API_PORTS, "http://nas.lan:8080", "/webcam/?action=stream", "http://nas.lan:8080/webcam/?action=stream"),
        (octoprint._API_PORTS, "https://print.example.com", "/webcam/?action=stream", "https://print.example.com/webcam/?action=stream"),
        (octoprint._API_PORTS, "http://octopi.local:5000", "http://cam.lan/stream", "http://cam.lan/stream"),
        (octoprint._API_PORTS, "http://octopi.local:5000", "http://127.0.0.1:8080/?action=stream", "http://octopi.local:8080/?action=stream"),
        (octoprint._API_PORTS, "http://[fd00::7]:5000", "http://localhost/webcam/?action=stream", "http://[fd00::7]/webcam/?action=stream"),
        (octoprint._API_PORTS, "http://127.0.0.1:5000", "http://127.0.0.1:8080/?action=stream", "http://127.0.0.1:8080/?action=stream"),
    ],
)
def test_a_relative_webcam_url_resolves_where_the_web_interface_is_served(
    api_ports: Container[int], base_url: str, stream: str, resolved: str
) -> None:
    """The service's own API port serves no webcam, so only a web server's or a proxy's port is kept."""
    assert webcam_url(base_url, stream, api_ports) == resolved


async def test_elegoo_centauri_carbon_1_reports_the_time_left(monkeypatch) -> None:
    """A Carbon 1 pushes the seconds a job takes and has run, and pycentauri hands a Carbon 2's on in the same fields."""
    from pycentauri.models import Status

    client = FakeCentauri()
    payload = {"CurrentStatus": [1], "PrintInfo": {"Status": 13, "Filename": "boat.gcode", "Progress": 42, "CurrentTicks": 2100, "TotalTicks": 3000}}
    client.state = Status.from_payload(payload)
    monkeypatch.setattr(INTEGRATIONS["elegoo"], "_connect_centauri", _fake_centauri(client))
    monkeypatch.setattr(client, "status", lambda: asyncio.sleep(0, client.state))
    assert (await INTEGRATIONS["elegoo"].fetch_state(None, ELEGOO_CENTAURI_CONFIG)).remaining_s == 900
    client.state = Status.from_payload({"CurrentStatus": [0], "PrintInfo": {"Status": 0, "CurrentTicks": 0, "TotalTicks": 0}})
    assert (await INTEGRATIONS["elegoo"].fetch_state(None, ELEGOO_CENTAURI_CONFIG)).remaining_s is None, "no job has no time left"


async def test_a_command_a_centauri_carbon_2_refuses_keeps_the_connection_and_one_it_never_answers_does_not() -> None:
    from pycentauri.client import PrinterError, RequestTimeoutError

    client = FakeCentauri()
    failures: list[Exception] = [PrinterError("CC2 method 1021 returned error_code=1009"), RequestTimeoutError("CC2 method 1021 timed out after 90.0s")]

    async def pause() -> Any:
        raise failures.pop(0)

    client.pause = pause
    adapter = ElegooAdapter()
    adapter._connections[adapter.connection_key(ELEGOO_CENTAURI_CONFIG)] = client
    with pytest.raises(PrinterError, match="error_code=1009"):
        await adapter.send(None, ELEGOO_CENTAURI_CONFIG, DeviceAction.PAUSE)
    assert not client.closed, "a refusal says the connection works, and the poll shares it"
    with pytest.raises(RequestTimeoutError):
        await adapter.send(None, ELEGOO_CENTAURI_CONFIG, DeviceAction.PAUSE)
    assert client.closed, "a connection that stopped answering is opened afresh"


async def test_a_failed_centauri_call_leaves_a_connection_opened_since_alone() -> None:
    failed, current = FakeCentauri(), FakeCentauri()
    asked = asyncio.Event()
    lost = asyncio.Event()

    async def pause() -> Any:
        asked.set()
        await lost.wait()
        raise RuntimeError("connection lost")

    failed.pause = pause
    adapter = ElegooAdapter()
    key = adapter.connection_key(ELEGOO_CENTAURI_CONFIG)
    adapter._connections[key] = failed
    command = asyncio.create_task(adapter.send(None, ELEGOO_CENTAURI_CONFIG, DeviceAction.PAUSE))
    await asked.wait()
    adapter._connections[key] = current
    lost.set()
    with pytest.raises(RuntimeError, match="connection lost"):
        await command
    assert adapter._connections[key] is current and not current.closed


@pytest.mark.parametrize(
    ("provider", "config", "status", "reason"),
    [
        ("octoprint", {"base_url": "http://op", "api_key": "wrong"}, 403, "OctoPrint rejected the API key: HTTP 403"),
        ("klipper", {"base_url": "http://kl"}, 401, "Moonraker rejected the API key: HTTP 401"),
    ],
)
async def test_a_rejected_api_key_says_so_where_an_unreachable_printer_is_offline(provider: str, config: dict[str, Any], status: int, reason: str) -> None:
    with pytest.raises(PermissionError, match=reason):
        await INTEGRATIONS[provider].fetch_state(RecordingHttp(status=status, body={}), config)


async def test_a_rejected_prusalink_password_says_so_on_a_read_and_on_a_command() -> None:
    """A pause PrusaLink answered with 401 surfaced as the bare word InvalidAuth."""
    async def answer(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await reader.readuntil(b"\r\n\r\n")
        writer.write(b"HTTP/1.1 401 Unauthorized\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(answer, "127.0.0.1", 0)
    config = {"base_url": f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}", "password": "wrong"}
    try:
        prusa = INTEGRATIONS["prusa"]
        for call in (lambda: prusa.fetch_state(None, config), lambda: prusa.send(None, config, DeviceAction.PAUSE), lambda: prusa._command(config, 7, DeviceAction.PAUSE)):
            with pytest.raises(PermissionError, match="PrusaLink rejected the username or password"):
                await call()
    finally:
        server.close()


async def test_prusa_reads_the_ca_bundle_once_not_at_every_poll(monkeypatch) -> None:
    import ssl

    built: list[Any] = []
    create = ssl.create_default_context
    monkeypatch.setattr(ssl, "create_default_context", lambda *args, **kwargs: built.append(args) or create(*args, **kwargs))
    for _ in range(2):
        async with INTEGRATIONS["prusa"]._link(PRUSA_CONFIG):
            pass
    assert built == []


async def test_a_bambu_upload_is_not_cut_off_by_a_deadline(monkeypatch) -> None:
    from test_gcode import sliced_3mf

    monkeypatch.setattr(bambu, "_UPLOAD_DEADLINE_S", 0.01, raising=False)
    uploaded: list[str] = []

    def slow_upload(config: dict[str, Any], filename: str, data: bytes) -> None:
        time.sleep(0.1)
        uploaded.append(filename)

    monkeypatch.setattr(INTEGRATIONS["bambu"], "_upload", slow_upload)
    monkeypatch.setattr(INTEGRATIONS["bambu"], "_publish", lambda config, payload: None)
    monkeypatch.setattr(INTEGRATIONS["bambu"], "_product", lambda config: "Bambu Lab A1")
    await INTEGRATIONS["bambu"].print_file(None, BAMBU_CONFIG, "big.3mf", sliced_3mf(plate=1))
    assert uploaded == ["big.3mf"]


@pytest.mark.parametrize("password", ["pa/ss-w0rd", "pa?ss-w0rd", "pa#ss-w0rd", "pa/s?s#w0rd"])
def test_a_password_holding_a_url_delimiter_is_still_scrubbed(password: str) -> None:
    from printguard.engine import reports

    url = f"http://olly:{password}@octopi.local:5000/api"
    scrubbed = reports.scrub_url(url)
    assert password not in scrubbed and "olly" not in scrubbed, "everything before the last @ is credentials"
    assert scrubbed.startswith("http://") and "octopi.local:5000" in scrubbed
    assert {"olly", password} <= reports.url_secrets(url)
    assert reports.scrub_urls({"base_url": url})["base_url"] == scrubbed


async def test_ntfy_marks_only_an_urgent_notice_urgent() -> None:
    for urgent, expected in ((True, {"Priority": "urgent", "Tags": "rotating_light"}), (False, {})):
        http = RecordingHttp(body=NTFY_PUBLISHED)
        await NOTIFIERS["ntfy"].send(http, {"url": "https://ntfy.sh/t"}, "T", "B", None, urgent=urgent)
        assert {name: value for name, value in http.last["headers"].items() if name in ("Priority", "Tags")} == expected
        http = RecordingHttp(body=NTFY_PUBLISHED)
        await NOTIFIERS["ntfy"].send(http, {"url": "https://ntfy.sh/t"}, "T", "B", JPEG, urgent=urgent)
        assert {name: value for name, value in http.last["headers"].items() if name in ("Priority", "Tags")} == expected


@pytest.mark.parametrize(("configured", "expected"), [("1", "0"), ("0", "0"), ("-1", "-1"), ("-2", "-2")])
async def test_pushover_sends_a_quiet_notice_at_normal_priority_at_most(configured: str, expected: str) -> None:
    http = RecordingHttp(body={"status": 1})
    await NOTIFIERS["pushover"].send(http, {"api_token": "ap", "user_key": "uk", "priority": configured}, "T", "B", None, urgent=False)
    assert http.last["data"].endswith(f"priority={expected}".encode())


async def test_pushover_keeps_the_configured_priority_for_an_urgent_notice() -> None:
    http = RecordingHttp(body={"status": 1})
    await NOTIFIERS["pushover"].send(http, {"api_token": "ap", "user_key": "uk"}, "T", "B", None, urgent=True)
    assert http.last["data"].endswith(b"priority=1")


async def test_telegram_sends_a_quiet_notice_silently() -> None:
    http = RecordingHttp(body={"ok": True})
    await NOTIFIERS["telegram"].send(http, {"bot_token": "12:ab", "chat_id": "77"}, "T", "B", None, urgent=False)
    assert http.last["json"]["disable_notification"] is True
    await NOTIFIERS["telegram"].send(http, {"bot_token": "12:ab", "chat_id": "77"}, "T", "B", JPEG, urgent=False)
    assert b'name="disable_notification"\r\n\r\ntrue\r\n' in http.last["data"]
    await NOTIFIERS["telegram"].send(http, {"bot_token": "12:ab", "chat_id": "77"}, "T", "B", None)
    assert "disable_notification" not in http.last["json"]


async def test_discord_sends_a_quiet_notice_with_notifications_suppressed() -> None:
    http = RecordingHttp(status=204)
    await NOTIFIERS["discord"].send(http, {"webhook_url": "https://discord.com/api/webhooks/1/a"}, "T", "B", None, urgent=False)
    assert http.last["json"] == {"content": "**T**\nB", "allowed_mentions": {"parse": []}, "flags": 4096}
    await NOTIFIERS["discord"].send(http, {"webhook_url": "https://discord.com/api/webhooks/1/a"}, "T", "B", JPEG, urgent=False)
    assert jsonlib.dumps({"content": "**T**\nB", "allowed_mentions": {"parse": []}, "flags": 4096}).encode() in http.last["data"]
    await NOTIFIERS["discord"].send(http, {"webhook_url": "https://discord.com/api/webhooks/1/a"}, "T", "B", None)
    assert http.last["json"] == {"content": "**T**\nB", "allowed_mentions": {"parse": []}}


async def test_native_takes_urgent_and_ignores_it(monkeypatch) -> None:
    async def deliver(title: str, body: str, snapshot: Any) -> None:
        return None

    monkeypatch.setattr(NOTIFIERS["native"], "_deliver", deliver)
    await NOTIFIERS["native"].send(None, {}, "Title", "Body", None, urgent=False)


LONG_NAME = "Printer " + "é" * 600


def _field(multipart: bytes, name: str) -> str:
    return multipart.split(f'name="{name}"\r\n\r\n'.encode())[1].split(b"\r\n--")[0].decode()


def test_text_is_cut_to_a_limit_with_an_ellipsis_where_it_was_cut() -> None:
    from printguard.engine.notifiers.base import truncated

    assert truncated("short", 10) == "short" and truncated("x" * 10, 10) == "x" * 10
    assert truncated("x" * 11, 10) == "x" * 9 + "…"
    assert truncated("é" * 10, 10, utf8_bytes=True) == "é" * 3 + "…", "a byte limit never cuts a character in two"
    assert len(truncated("é" * 3000, 4096, utf8_bytes=True).encode()) <= 4096


async def test_pushover_cuts_a_long_title_and_message_to_what_it_takes() -> None:
    from urllib.parse import parse_qs

    http = RecordingHttp(body={"status": 1})
    await NOTIFIERS["pushover"].send(http, {"api_token": "ap", "user_key": "uk"}, f"Defect on {LONG_NAME}", LONG_NAME * 3, None)
    sent = {key: values[0] for key, values in parse_qs(http.last["data"].decode()).items()}
    assert len(sent["title"]) == 250 and sent["title"].endswith("…")
    assert len(sent["message"]) == 1024 and sent["message"].endswith("…")


async def test_telegram_cuts_a_long_caption_and_a_long_text_to_what_it_takes() -> None:
    http = RecordingHttp(body={"ok": True})
    await NOTIFIERS["telegram"].send(http, {"bot_token": "b", "chat_id": "7"}, f"Defect on {LONG_NAME}", LONG_NAME * 6, JPEG)
    caption = _field(http.last["data"], "caption")
    assert len(caption) == 1024 and caption.endswith("…")
    await NOTIFIERS["telegram"].send(http, {"bot_token": "b", "chat_id": "7"}, f"Defect on {LONG_NAME}", LONG_NAME * 6, None)
    text = http.last["json"]["text"]
    assert 1024 < len(text) == 4096 and text.endswith("…")


async def test_discord_cuts_a_long_message_to_what_it_takes() -> None:
    http = RecordingHttp(status=204)
    await NOTIFIERS["discord"].send(http, {"webhook_url": "https://discord.com/api/webhooks/1/x"}, f"Defect on {LONG_NAME}", LONG_NAME * 4, None)
    assert len(http.last["json"]["content"]) == 2000 and http.last["json"]["content"].endswith("…")
    await NOTIFIERS["discord"].send(http, {"webhook_url": "https://discord.com/api/webhooks/1/x"}, "T", LONG_NAME * 4, JPEG)
    assert len(jsonlib.loads(_field(http.last["data"], "payload_json"))["content"]) == 2000


async def test_ntfy_cuts_a_long_message_to_the_bytes_it_takes() -> None:
    http = RecordingHttp(body=NTFY_PUBLISHED)
    await NOTIFIERS["ntfy"].send(http, {"url": "https://ntfy.sh/t"}, "Defect", LONG_NAME * 5, None)
    assert len(http.last["data"]) <= 4096 and http.last["data"].decode().endswith("…")


async def test_ntfy_cuts_a_long_title_before_it_becomes_a_header() -> None:
    import base64

    http = RecordingHttp(body=NTFY_PUBLISHED)
    await NOTIFIERS["ntfy"].send(http, {"url": "https://ntfy.sh/t"}, f"Defect on {LONG_NAME}", "B", None)
    title = base64.b64decode(http.last["headers"]["Title"].removeprefix("=?UTF-8?B?").removesuffix("?=")).decode()
    assert len(title) == 250 and title == f"Defect on {LONG_NAME}"[:249] + "…"


def test_a_config_is_held_to_the_choices_its_schema_offers() -> None:
    pushover, elegoo = NOTIFIERS["pushover"], INTEGRATIONS["elegoo"]
    pushover.require({"api_token": "a", "user_key": "u", "priority": "-1"})
    pushover.require({"api_token": "a", "user_key": "u", "priority": ""})
    with pytest.raises(ValueError, match=r"Priority \(applies to every notice\) is one of -2, -1, 0, 1"):
        pushover.require({"api_token": "a", "user_key": "u", "priority": "7"})
    with pytest.raises(ValueError, match="Printer family is one of centauri, moonraker"):
        elegoo.require({"family": "resin", "host": "10.0.0.9"})


@pytest.mark.parametrize("adapter", [*INTEGRATIONS.values(), *NOTIFIERS.values()], ids=lambda adapter: adapter.id)
def test_a_config_keeps_only_its_declared_fields_without_the_whitespace_around_them(adapter: Any) -> None:
    pasted = {key: " pasted\n" for key in adapter.schema["properties"]}
    assert adapter.declared({**pasted, "undeclared": "x", "api_token ": "y"}) == {key: "pasted" for key in pasted}
    assert adapter.declared({"undeclared": None}) == {}


def test_a_stored_config_is_made_one_a_save_would_take() -> None:
    assert NOTIFIERS["pushover"].restored({"api_token": "ap ", "user_key": "uk", "priority": 1, "left": "over"}) == (
        {"api_token": "ap", "user_key": "uk", "priority": "1"},
        [],
    )
    assert NOTIFIERS["pushover"].restored({"api_token": ["ap"], "user_key": "uk", "priority": 7}) == ({"user_key": "uk"}, ["Application API token", "Priority (applies to every notice)"])
    assert INTEGRATIONS["octoprint"].restored({"base_url": "http://op", "api_key": 12345}) == ({"base_url": "http://op", "api_key": "12345"}, [])
    assert INTEGRATIONS["octoprint"].restored({"base_url": "http://op", "api_key": True}) == ({"base_url": "http://op"}, ["API key"])


@pytest.mark.parametrize(
    ("adapter", "config", "header"),
    [
        (INTEGRATIONS["octoprint"], {"base_url": "http://op ", "api_key": "KEY\n"}, ("X-Api-Key", "KEY")),
        (INTEGRATIONS["klipper"], {"base_url": "http://mr", "api_key": " KEY"}, ("X-Api-Key", "KEY")),
    ],
)
async def test_a_printer_key_pasted_with_whitespace_is_sent_without_it(adapter: Any, config: dict, header: tuple[str, str]) -> None:
    http = RecordingHttp(status=401)
    with pytest.raises(PermissionError):
        await adapter.fetch_state(http, adapter.declared(config))
    assert http.last["url"].startswith(config["base_url"].strip() + "/") and http.last["headers"][header[0]] == header[1]


async def test_a_channel_key_pasted_with_whitespace_is_sent_without_it() -> None:
    http = RecordingHttp(body={"ok": True, "id": "sPs71M8A2T"})
    await NOTIFIERS["ntfy"].send(http, NOTIFIERS["ntfy"].declared({"url": " https://ntfy.sh/t\n", "token": "tk\n"}), "T", "B", None)
    assert (http.last["url"], http.last["headers"]["Authorization"]) == ("https://ntfy.sh/t", "Bearer tk")
    await NOTIFIERS["telegram"].send(http, NOTIFIERS["telegram"].declared({"bot_token": "12:ab \n", "chat_id": " 77"}), "T", "B", None)
    assert http.last["url"] == "https://api.telegram.org/bot12:ab/sendMessage" and http.last["json"]["chat_id"] == "77"


async def test_moonraker_layers_only_describe_an_active_print() -> None:
    stats = {"state": "printing", "filament_used": 0, "info": {"current_layer": 7, "total_layer": 35}}
    http = RecordingHttp(body={"result": {"status": {"print_stats": stats}}})
    adapter = klipper.KlipperAdapter()
    config = {"base_url": "http://kl"}
    assert (await adapter.fetch_state(http, config)).layer is None
    stats["filament_used"] = 10
    state = await adapter.fetch_state(http, config)
    assert (state.public()["layer"], state.public()["layers"]) == (7, 35)
    stats["info"]["current_layer"] = 42
    assert (await adapter.fetch_state(http, config)).layer is None
    stats["state"] = "complete"
    assert (await adapter.fetch_state(http, config)).layers is None


async def test_bambu_withholds_the_previous_jobs_layer_until_a_fresh_reading(monkeypatch) -> None:
    report = {"gcode_state": "PREPARE", "stg_cur": 255, "layer_num": 42, "total_layer_num": 50}
    adapter = BambuAdapter()
    monkeypatch.setattr(adapter, "_pull_report", lambda config: report)
    assert (await adapter.fetch_state(None, BAMBU_CONFIG)).layer is None
    report.update(gcode_state="RUNNING", stg_cur=54)
    assert (await adapter.fetch_state(None, BAMBU_CONFIG)).layer is None
    report.update(layer_num=1, total_layer_num=20)
    state = await adapter.fetch_state(None, BAMBU_CONFIG)
    assert (state.layer, state.layers) == (1, 20)
    report.update(gcode_state="PAUSE")
    assert (await adapter.fetch_state(None, BAMBU_CONFIG)).layer == 1
    report.update(gcode_state="FINISH")
    assert (await adapter.fetch_state(None, BAMBU_CONFIG)).layer is None
