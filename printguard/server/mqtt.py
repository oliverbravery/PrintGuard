"""Home Assistant MQTT bridge.

A thin layer over the engine's event sink and ``request()``
surface that owns no monitoring logic of its own. It reconciles one Home
Assistant device per monitor through MQTT *device-based* discovery, publishes
each monitor's state and failure snapshot, and routes inbound Home Assistant
commands (the Detection and Auto-detect switches and the printer Pause/Resume/Cancel buttons) back
through ``engine.request()`` - so PrintGuard appears as a first-class,
controllable device in Home Assistant without the engine knowing MQTT exists.

Connection settings live in engine settings under ``mqtt`` and are edited from
the dashboard like notifier channels; the bridge reconnects when they change.

The protocol shapes are pure functions tested in ``tests/test_mqtt.py``; this
module wraps them in an ``aiomqtt`` session that reconnects on failure and on a
settings change. Control is gated only by access to the broker, which is the
standard Home Assistant MQTT trust model.

Discovery format: https://www.home-assistant.io/integrations/mqtt/#device-discovery
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import secrets
import ssl
from collections import defaultdict
from typing import TYPE_CHECKING, Any, Callable

import aiomqtt

from ..engine import logs
from ..engine.credentials import port_in_effect
from ..engine.integrations import HEATERS
from ..engine.monitors import monitor_on
from .events import ConflatedEventQueue

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from ..engine.engine import Engine

RECONNECT_DELAY_S = 5.0
COMMANDS_IN_FLIGHT = 8
GOODBYE_TIMEOUT_S = 2.0
KEEPALIVE_S = 30
STATE_DEADBAND = 5.0
BRIDGED_EVENTS = ("state", "result", "alert", "diagnosis")
"""The engine events the bridge acts on. Nothing else is queued, so a plugin
socket's frames or a run of warnings cannot fill a queue a slow broker is draining."""
CONTINUOUS_FIELDS = ("score", "progress", "nozzle_temp", "bed_temp")
MANUFACTURER = "PrintGuard"
MODEL = "Print monitor"
SUPPORT_URL = "https://github.com/oliverbravery/PrintGuard"
SWITCH_PAYLOADS = {"on": True, "true": True, "1": True, "off": False, "false": False, "0": False}
SWITCH_FIELDS = {"enabled": "enabled", "detection": "override"}
"""The monitor field each switch's command topic sets."""


def bridge_enabled(config: dict[str, Any]) -> bool:
    """Whether the bridge has somewhere to connect and is switched on."""
    return bool(config.get("enabled")) and bool(str(config.get("host", "")).strip())


def base_topic(config: dict[str, Any]) -> str:
    """Root topic every PrintGuard topic hangs off, defaulting to ``printguard``."""
    return str(config.get("base_topic") or "printguard").strip("/")


def discovery_prefix(config: dict[str, Any]) -> str:
    """Home Assistant discovery prefix, defaulting to ``homeassistant``."""
    return str(config.get("discovery_prefix") or "homeassistant").strip("/")


def status_topic(base: str) -> str:
    """Retained availability topic backing the last-will message."""
    return f"{base}/status"


def state_topic(base: str, monitor_id: str) -> str:
    """Topic carrying the JSON blob a monitor's entities template from."""
    return f"{base}/monitor/{monitor_id}/state"


def snapshot_topic(base: str, monitor_id: str) -> str:
    """Topic carrying a monitor's latest defect snapshot as a JPEG."""
    return f"{base}/monitor/{monitor_id}/snapshot"


def command_topic(base: str, monitor_id: str, field: str) -> str:
    """Topic Home Assistant publishes a monitor's switch state or printer action (pause/resume/cancel) to."""
    return f"{base}/monitor/{monitor_id}/{field}/set"


def device_config_topic(prefix: str, monitor_id: str) -> str:
    """Retained device-discovery config topic for a monitor's Home Assistant device."""
    return f"{prefix}/device/printguard_{monitor_id}/config"


def monitor_state(monitor: dict[str, Any], printer: dict[str, Any] | None) -> dict[str, Any]:
    """Builds the state blob a monitor's Home Assistant entities read.

    Defect, detection and watching follow the monitor's own ``alert``,
    ``detecting`` and ``watching`` fields from the engine snapshot, which the
    engine already maintains and clears, so the bridge derives no monitoring
    state of its own.
    """
    if not monitor_on(monitor):
        phase = "disabled"
    elif monitor.get("alert"):
        phase = "triggered"
    elif monitor.get("watching"):
        phase = "watching"
    else:
        phase = "idle"
    score = monitor["result"]["score"] if monitor.get("result") else None
    payload: dict[str, Any] = {
        "enabled": "on" if monitor.get("enabled") else "off",
        "detection": "on" if monitor.get("detecting") else "off",
        "watching": "on" if monitor.get("watching") else "off",
        "defect": "on" if monitor.get("alert") else "off",
        "state": phase,
        "score": round((score or 0.0) * 100, 1),
    }
    if printer:
        device = printer.get("device_state") or {}
        payload["printer_status"] = device.get("status", "unknown")
        payload["progress"] = round(float(device.get("progress") or 0.0), 1)
        payload["job"] = device.get("job")
        for heater in HEATERS:
            if device.get(heater):
                payload[f"{heater}_temp"] = round(float(device[heater]["actual"]), 1)
    return payload


def state_changed(previous: dict[str, Any] | None, current: dict[str, Any], deadband: float = STATE_DEADBAND) -> bool:
    """Whether a new state blob is worth publishing under report-by-exception.

    Any categorical field flips immediately; a continuous reading (``score``,
    ``progress``) counts only once it has moved past ``deadband`` percentage
    points, so a defect score that drifts every inference frame never floods the
    broker while a genuine transition still publishes at once.
    """
    if previous is None:
        return True
    for field in previous.keys() | current.keys():
        if field in CONTINUOUS_FIELDS:
            if abs(float(current.get(field) or 0.0) - float(previous.get(field) or 0.0)) >= deadband:
                return True
        elif previous.get(field) != current.get(field):
            return True
    return False


def discovery_config(monitor: dict[str, Any], printer: dict[str, Any] | None, version: str, base: str) -> dict[str, Any]:
    """Builds a monitor's Home Assistant device-discovery payload.

    One device per monitor, its components sharing a single state topic and
    templating their own field out of it. Printer controls and sensors appear
    only when the monitor is bound to a printer, and a heater's temperature
    sensor only once the printer has reported that heater. The Detection
    switch starts and stops a monitor by hand, while Auto-detect, which
    follows the printer, appears only with one.
    """
    monitor_id = monitor["id"]

    def unique(key: str) -> str:
        return f"printguard_{monitor_id}_{key}"

    components: dict[str, dict[str, Any]] = {
        "defect": {
            "p": "binary_sensor",
            "unique_id": unique("defect"),
            "name": "Defect",
            "device_class": "problem",
            "value_template": "{{ value_json.defect }}",
            "payload_on": "on",
            "payload_off": "off",
        },
        "score": {
            "p": "sensor",
            "unique_id": unique("score"),
            "name": "Defect score",
            "unit_of_measurement": "%",
            "state_class": "measurement",
            "value_template": "{{ value_json.score }}",
            "icon": "mdi:image-search",
        },
        "phase": {
            "p": "sensor",
            "unique_id": unique("phase"),
            "name": "State",
            "value_template": "{{ value_json.state }}",
            "icon": "mdi:cctv",
        },
        "detection": {
            "p": "switch",
            "unique_id": unique("detection"),
            "name": "Detection",
            "value_template": "{{ value_json.detection }}",
            "payload_on": "on",
            "payload_off": "off",
            "command_topic": command_topic(base, monitor_id, "detection"),
            "icon": "mdi:eye",
        },
        "snapshot": {
            "p": "camera",
            "unique_id": unique("snapshot"),
            "name": "Snapshot",
            "topic": snapshot_topic(base, monitor_id),
        },
    }
    if printer:
        action_topic = command_topic(base, monitor_id, "printer_action")
        components |= {
            "enabled": {
                "p": "switch",
                "unique_id": unique("enabled"),
                "name": "Auto-detect",
                "value_template": "{{ value_json.enabled }}",
                "payload_on": "on",
                "payload_off": "off",
                "command_topic": command_topic(base, monitor_id, "enabled"),
                "icon": "mdi:motion-sensor",
            },
            "printer_status": {
                "p": "sensor",
                "unique_id": unique("printer_status"),
                "name": "Printer",
                "value_template": "{{ value_json.printer_status }}",
                "icon": "mdi:printer-3d",
            },
            "progress": {
                "p": "sensor",
                "unique_id": unique("progress"),
                "name": "Progress",
                "unit_of_measurement": "%",
                "state_class": "measurement",
                "value_template": "{{ value_json.progress }}",
                "icon": "mdi:progress-clock",
            },
            "pause": {"p": "button", "unique_id": unique("pause"), "name": "Pause", "command_topic": action_topic, "payload_press": "pause", "icon": "mdi:pause"},
            "resume": {"p": "button", "unique_id": unique("resume"), "name": "Resume", "command_topic": action_topic, "payload_press": "resume", "icon": "mdi:play"},
            "cancel": {"p": "button", "unique_id": unique("cancel"), "name": "Cancel", "command_topic": action_topic, "payload_press": "cancel", "icon": "mdi:stop"},
        }
        for heater in HEATERS:
            if (printer.get("device_state") or {}).get(heater):
                components[heater] = {
                    "p": "sensor",
                    "unique_id": unique(heater),
                    "name": heater.capitalize(),
                    "device_class": "temperature",
                    "unit_of_measurement": "°C",
                    "state_class": "measurement",
                    "value_template": f"{{{{ value_json.{heater}_temp }}}}",
                }
    return {
        "device": {"identifiers": [f"printguard_{monitor_id}"], "name": monitor.get("name") or "Monitor", "manufacturer": MANUFACTURER, "model": MODEL, "sw_version": version},
        "origin": {"name": "PrintGuard", "sw_version": version, "support_url": SUPPORT_URL},
        "availability_topic": status_topic(base),
        "payload_available": "online",
        "payload_not_available": "offline",
        "state_topic": state_topic(base, monitor_id),
        "components": components,
    }


def route_command(topic: str, payload: str, monitors: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Maps an inbound Home Assistant command topic to an engine command.

    Returns None for any topic, payload or monitor that does not resolve to a
    valid command, so an unexpected message is ignored rather than acted on.
    """
    parts = topic.split("/")
    if len(parts) < 5 or parts[-1] != "set" or parts[-4] != "monitor":
        return None
    monitor_id, field = parts[-3], parts[-2]
    monitor = next((m for m in monitors if m.get("id") == monitor_id), None)
    if monitor is None:
        return None
    value = payload.strip().lower()
    if field in SWITCH_FIELDS and value in SWITCH_PAYLOADS:
        return {"cmd": "monitor.update", "id": monitor_id, "patch": {SWITCH_FIELDS[field]: SWITCH_PAYLOADS[value]}}
    if field == "printer_action" and value in ("pause", "resume", "cancel") and monitor.get("printer_id"):
        return {"cmd": "printer.action", "id": monitor["printer_id"], "action": value}
    return None


def _signature(config: dict[str, Any]) -> tuple:
    """Connection-affecting settings, where a change tears the session down to reconnect."""
    return (
        bool(config.get("enabled")),
        str(config.get("host", "")).strip(),
        int(config.get("port") or 0),
        str(config.get("username") or ""),
        str(config.get("password") or ""),
        bool(config.get("tls")),
        base_topic(config),
        discovery_prefix(config),
    )


class _Reconnect(Exception):
    """Raised to drop the session cleanly when the broker settings change."""


class MqttBridge:
    """Publishes monitor state to MQTT and routes Home Assistant commands back.

    The bridge subscribes to engine events as a transport sink, draining them
    through a queue so the synchronous sink never blocks the engine, and keeps
    one ``aiomqtt`` session alive while the bridge is enabled, reconnecting on
    failure and on a settings change. An outage raises one warning when it
    starts or its cause changes and one when the broker is back, because a
    warning per attempt would push every alert out of the engine's recent events.

    The broker only publishes the last will when a connection drops, so a
    session the bridge ends itself says ``offline`` first. The client id is
    random per bridge because a broker gives a session to the newest client
    using an id, and a process id is 1 in every container.

    Everything a monitor is announced by is retained, so the broker keeps it
    until it is cleared. The monitors announced are remembered from one session
    to the next for that, since one can be removed while the broker is away.

    Home Assistant keeps a component a newer config merely leaves out, such as
    the printer's buttons once the printer is unlinked. It drops one only when
    told to by a config naming it with nothing but its platform, so that goes
    out once ahead of the config without it. The components announced are
    remembered between sessions as the monitors are.
    """

    def __init__(self, engine: "Engine", get_config: Callable[[], dict[str, Any]]) -> None:
        self._engine = engine
        self._get_config = get_config
        self._queue = ConflatedEventQueue()
        self._reported: dict[str, dict[str, Any]] = {}
        self._published: dict[str, str] = {}
        self._announced: dict[str, dict[str, str]] = {}
        self._state: dict[str, Any] = {}
        self._task: asyncio.Task | None = None
        self._client_id = f"printguard-{secrets.token_hex(4)}"
        self._outage: str | None = None

    def start(self) -> None:
        """Launches the connection loop, which idles until the bridge is configured."""
        self._task = asyncio.ensure_future(self._run())

    async def stop(self) -> None:
        """Cancels the connection loop, marking the hub offline on the way out of a live session."""
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)

    def _sink(self, event: dict[str, Any]) -> None:
        if event.get("event") in BRIDGED_EVENTS:
            self._queue.put(event)

    async def _run(self) -> None:
        while True:
            config = self._get_config()
            if not bridge_enabled(config):
                self._outage = None
                await asyncio.sleep(RECONNECT_DELAY_S)
                continue
            try:
                await self._session(config)
            except _Reconnect:
                continue
            except Exception as exc:
                outage = f"Home Assistant MQTT unavailable: {exc}"
                if outage != self._outage:
                    self._outage = outage
                    self._engine.emit({"event": "warning", "message": outage, "recovered": False})
                await asyncio.sleep(RECONNECT_DELAY_S)

    async def _session(self, config: dict[str, Any]) -> None:
        base = base_topic(config)
        prefix = discovery_prefix(config)
        for name, topic in (("base_topic", base), ("discovery_prefix", prefix)):
            if "+" in topic or "#" in topic:
                raise ValueError(f"MQTT {name} cannot contain + or #")
        signature = _signature(config)
        tls_context = ssl.create_default_context() if config.get("tls") else None
        async with aiomqtt.Client(
            hostname=str(config["host"]).strip(),
            port=port_in_effect(config),
            username=str(config.get("username") or "") or None,
            password=str(config.get("password") or "") or None,
            identifier=self._client_id,
            tls_context=tls_context,
            will=aiomqtt.Will(status_topic(base), "offline", qos=1, retain=True),
            keepalive=KEEPALIVE_S,
        ) as client:
            self._published.clear()
            self._reported.clear()
            self._state = {}
            self._queue = ConflatedEventQueue()
            logger.info("Home Assistant MQTT bridge connected to %s", config["host"])
            await client.publish(status_topic(base), "online", qos=1, retain=True)
            await client.subscribe(f"{base}/monitor/+/+/set", qos=1)
            if self._outage is not None:
                self._outage = None
                self._engine.emit({"event": "warning", "message": "Home Assistant MQTT reconnected", "recovered": True})
            self._engine.add_sink(self._sink)
            tasks = [
                asyncio.ensure_future(self._publish_loop(client, base, prefix, signature)),
                asyncio.ensure_future(self._command_loop(client, base)),
                asyncio.ensure_future(self._queue.overflow()),
            ]
            try:
                done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_EXCEPTION)
                for task in done:
                    task.result()
            except (_Reconnect, asyncio.CancelledError):
                with contextlib.suppress(aiomqtt.MqttError):
                    await client.publish(status_topic(base), "offline", qos=1, retain=True, timeout=GOODBYE_TIMEOUT_S)
                raise
            finally:
                self._engine.remove_sink(self._sink)
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)

    async def _publish_loop(self, client: aiomqtt.Client, base: str, prefix: str, signature: tuple) -> None:
        while True:
            event = await self._queue.get()
            if _signature(self._get_config()) != signature:
                raise _Reconnect
            await self._handle(client, event, base, prefix)

    async def _command_loop(self, client: aiomqtt.Client, base: str) -> None:
        """Runs Home Assistant's commands side by side, in order for any one monitor or printer.

        One command waiting on a slow printer must not hold up a button pressed
        for another, so up to COMMANDS_IN_FLIGHT run at once. A burst for one
        target still runs in the order it arrived, so pause then resume cannot
        be reversed. A retained message is dropped: the broker replays it on
        every connect, so a retained cancel would end a print at each restart.

        Raises:
            aiomqtt.MqttError: If the broker drops the session, as itself and not
                in the group the task group wraps it in, so the warning gives the reason.
        """
        slots = asyncio.Semaphore(COMMANDS_IN_FLIGHT)
        targets: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        try:
            async with asyncio.TaskGroup() as running:
                async for message in client.messages:
                    if message.retain:
                        continue
                    command = route_command(str(message.topic), bytes(message.payload).decode("utf-8", "ignore"), self._state.get("monitors", []))
                    if command is None:
                        continue
                    await slots.acquire()
                    running.create_task(self._run_command(command, slots, targets[command["id"]]))
        except ExceptionGroup as dropped:
            raise dropped.exceptions[0] from None

    async def _run_command(self, command: dict[str, Any], slots: asyncio.Semaphore, target: asyncio.Lock) -> None:
        try:
            async with target:
                await self._engine.request(command)
        except Exception as exc:
            self._engine.emit({"event": "error", "message": f"Home Assistant command failed: {logs.describe(exc)}"})
        finally:
            slots.release()

    async def _handle(self, client: aiomqtt.Client, event: dict[str, Any], base: str, prefix: str) -> None:
        kind = event.get("event")
        if kind == "state":
            await self._reconcile(client, event, base, prefix)
        elif kind == "result":
            monitor = next((monitor for monitor in self._state.get("monitors", []) if monitor["id"] == event["monitor_id"]), None)
            if monitor is not None:
                monitor["result"] = {"score": event["score"], "ts": event["ts"]}
            await self._publish_state(client, event["monitor_id"], base)
        elif kind == "alert":
            await self._publish_snapshot(client, event["monitor_id"], base)
        elif kind == "diagnosis":
            payload = {key: event[key] for key in ("ts", "failure_type", "reason")}
            await client.publish(f"{base}/monitor/{event['monitor_id']}/diagnosis", json.dumps(payload), qos=1, retain=False)

    async def _reconcile(self, client: aiomqtt.Client, state: dict[str, Any], base: str, prefix: str) -> None:
        self._state = state
        version = state.get("version", "")
        printers = {p["id"]: p for p in state.get("printers", [])}
        desired: dict[str, dict[str, str]] = {}
        for monitor in state.get("monitors", []):
            monitor_id = monitor["id"]
            printer = printers.get(monitor.get("printer_id") or "")
            config = discovery_config(monitor, printer, version, base)
            topic = device_config_topic(prefix, monitor_id)
            desired[monitor_id] = {key: component["p"] for key, component in config["components"].items()}
            removed = {key: {"p": platform} for key, platform in self._announced.get(monitor_id, {}).items() if key not in desired[monitor_id]}
            if removed:
                await client.publish(topic, json.dumps({**config, "components": config["components"] | removed}), qos=1, retain=True)
            await self._publish(client, topic, json.dumps(config))
            self._announced[monitor_id] = desired[monitor_id]
            await self._publish_state(client, monitor_id, base)
        for monitor_id in self._announced.keys() - desired.keys():
            for topic in (device_config_topic(prefix, monitor_id), state_topic(base, monitor_id), snapshot_topic(base, monitor_id)):
                await client.publish(topic, "", qos=1, retain=True)
            self._published.pop(device_config_topic(prefix, monitor_id), None)
            self._reported.pop(monitor_id, None)
        self._announced = desired

    async def _publish_state(self, client: aiomqtt.Client, monitor_id: str, base: str) -> None:
        monitor = next((m for m in self._state.get("monitors", []) if m["id"] == monitor_id), None)
        if monitor is None:
            return
        printer = next((p for p in self._state.get("printers", []) if p["id"] == monitor.get("printer_id")), None)
        payload = monitor_state(monitor, printer)
        if not state_changed(self._reported.get(monitor_id), payload):
            return
        self._reported[monitor_id] = payload
        await client.publish(state_topic(base, monitor_id), json.dumps(payload), qos=1, retain=True)

    async def _publish_snapshot(self, client: aiomqtt.Client, monitor_id: str, base: str) -> None:
        monitor = next((m for m in self._state.get("monitors", []) if m["id"] == monitor_id), None)
        if monitor is None or not monitor.get("camera_id"):
            return
        jpeg = await self._engine.snapshot(monitor["camera_id"])
        if jpeg:
            await client.publish(snapshot_topic(base, monitor_id), jpeg, qos=1, retain=True)

    async def _publish(self, client: aiomqtt.Client, topic: str, payload: str) -> None:
        """Publishes a retained topic only when its payload has changed."""
        if self._published.get(topic) == payload:
            return
        self._published[topic] = payload
        await client.publish(topic, payload, qos=1, retain=True)
