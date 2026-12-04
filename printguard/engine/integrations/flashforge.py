"""FlashForge integration over the local HTTP API of the printer's stock firmware.

The Adventurer 5M, 5M Pro and AD5X serve a JSON API on port 8898 once LAN-only
mode is on. Every endpoint is a POST carrying the printer's serial number and
check code, and answers HTTP 200 with a ``code`` that says whether it worked.
``/control`` answers success whatever the command does, even one it does not
know, so an action is taken once ``/detail`` reports the state or target it
leads to.

A sliced file is uploaded to ``/uploadGcode`` with the credentials and print
options as headers, and printed as soon as it arrives.

API reference: https://github.com/Parallel-7/flashforge-api-docs/wiki/HTTP-REST-API
"""

from __future__ import annotations

import asyncio
from typing import Any, Callable

from ..adapters import multipart_form
from .base import DeviceAction, DeviceState, DeviceStatus, Heater, HttpFn, IntegrationAdapter, PrintOutcome, require_reply, webcam_url

_PORT = 8898
_COMMAND_TIMEOUT_S = 10.0
_POLL_S = 1.0
_UPLOAD_TIMEOUT_S = 180.0
_OFF = -100
"""The target that turns a heater off."""
_STATUS = {
    "ready": DeviceStatus.IDLE,
    "completed": DeviceStatus.IDLE,
    "cancel": DeviceStatus.IDLE,
    "printing": DeviceStatus.PRINTING,
    "pause": DeviceStatus.PAUSED,
    "error": DeviceStatus.ERROR,
}
"""The printer's own status. Pausing, canceling and the rest say nothing of where the print ends up.

Heating comes before a print and may come with a manual preheat, so it never starts a monitor watching an empty bed.
"""
_OUTCOMES = {"completed": PrintOutcome.FINISHED, "cancel": PrintOutcome.CANCELLED}
_ENDED = {"ready", "completed", "cancel"}
_ACTIONS = {
    DeviceAction.PAUSE: ("pause", {"pausing", "pause"}, {"pausing", "pause"}),
    DeviceAction.RESUME: ("continue", {"printing"}, {"printing", "heating"}),
    DeviceAction.CANCEL: ("cancel", _ENDED, {"canceling", *_ENDED}),
}
"""Each action's ``jobCtl_cmd`` action, the states that need nothing sent and the states that show the printer took it.

A cooled hotend reheats before a resumed print moves, so heating counts as taking a resume.
"""
_HEATERS = {"nozzle": ("rightNozzle", "rightTargetTemp"), "bed": ("platform", "platTargetTemp")}
"""Each heater's ``temperatureCtl_cmd`` argument and its reported target."""
_UPLOAD_HEADERS = {
    "printNow": "true",
    "levelingBeforePrint": "false",
    "flowCalibration": "false",
    "firstLayerInspection": "false",
    "timeLapseVideo": "false",
    "useMatlStation": "false",
    "gcodeToolCnt": "0",
    "materialMappings": "W10=",
}
"""The print options an upload carries, which firmware 3.1.3 and later wants in full. ``W10=`` is an empty list in base64."""


def _base(config: dict[str, Any]) -> str:
    return f"http://{config['host']}:{_PORT}"


def _credentials(config: dict[str, Any]) -> dict[str, str]:
    return {"serialNumber": config["serial_number"], "checkCode": config["check_code"]}


def _checked(status: int, reply: Any, doing: str) -> dict[str, Any]:
    """Raises unless the printer answered with its own reply and a code of 0.

    Args:
        status: The HTTP status of the answer.
        reply: The answer's body.
        doing: What was asked, for the error.

    Returns:
        The reply.

    Raises:
        PermissionError: If the printer refuses the serial number or check code.
        RuntimeError: If LAN-only mode is off, the printer refuses the request
            or something else answered.
    """
    require_reply("FlashForge printer", doing, status, status == 200 and isinstance(reply, dict) and type(reply.get("code")) is int)
    if reply["code"] == -2:
        raise RuntimeError("Turn on LAN-only mode on the FlashForge printer, then restart it if it still doesn't answer")
    if reply["code"] == 1:
        raise PermissionError(f"FlashForge printer refused the serial number or check code: {reply.get('message')}")
    if reply["code"] != 0:
        raise RuntimeError(f"FlashForge printer refused {doing}: {reply.get('message')}")
    return reply


async def _post(http: HttpFn, config: dict[str, Any], path: str, doing: str, **fields: Any) -> dict[str, Any]:
    """Posts to one endpoint with the printer's credentials.

    Args:
        http: Platform HTTP function.
        config: The printer's configuration.
        path: The endpoint, without its slash.
        doing: What is asked, for the error.
        **fields: The request's fields besides the credentials.

    Returns:
        The printer's reply.

    Raises:
        PermissionError: If the printer refuses the serial number or check code.
        RuntimeError: If it refuses the request or something else answers.
    """
    status, reply = await http("POST", f"{_base(config)}/{path}", json={**_credentials(config), **fields})
    return _checked(status, reply, doing)


async def _detail(http: HttpFn, config: dict[str, Any]) -> dict[str, Any]:
    """Reads the printer's state from /detail.

    Args:
        http: Platform HTTP function.
        config: The printer's configuration.

    Returns:
        The printer's ``detail`` object.

    Raises:
        PermissionError: If the printer refuses the serial number or check code.
        RuntimeError: If it refuses the request or answers without its state.
    """
    reply = await _post(http, config, "detail", "its state")
    require_reply("FlashForge printer", "its state", 200, isinstance(reply.get("detail"), dict))
    return reply["detail"]


async def _command(
    http: HttpFn, config: dict[str, Any], cmd: str, args: dict[str, Any], taken: Callable[[dict[str, Any]], bool], what: str
) -> None:
    """Sends a command and polls /detail until it shows the printer took it.

    Args:
        http: Platform HTTP function.
        config: The printer's configuration.
        cmd: The ``/control`` command.
        args: Its arguments.
        taken: The check on the printer's state that shows it took the command.
        what: The command, for the error.

    Raises:
        PermissionError: If the printer refuses the serial number or check code.
        RuntimeError: If the printer refuses the command or does not show it
            taken in time.
    """
    await _post(http, config, "control", what, payload={"cmd": cmd, "args": args})
    try:
        async with asyncio.timeout(_COMMAND_TIMEOUT_S):
            while not taken(await _detail(http, config)):
                await asyncio.sleep(_POLL_S)
    except TimeoutError:
        raise RuntimeError(f"FlashForge printer did not take {what} within {_COMMAND_TIMEOUT_S:g} s") from None


class FlashForgeAdapter(IntegrationAdapter):
    """Talks to a FlashForge Adventurer 5M series or AD5X printer on stock firmware over its local HTTP API."""

    id = "flashforge"
    label = "FlashForge"
    docs_url = "https://github.com/Parallel-7/flashforge-api-docs/wiki/HTTP-REST-API"
    setup_hint = (
        "Works with the Adventurer 5M, 5M Pro and AD5X on stock firmware. Turn on LAN-only mode, and find the serial "
        "number and check code (Verify Code on some firmware) on the printer's network screen. A printer running "
        "Moonraker (Forge-X or ZMod) connects as Klipper."
    )
    experimental = True
    formats = ("gcode",)
    heater_control = True
    slow_action_s = _COMMAND_TIMEOUT_S
    schema = {
        "type": "object",
        "properties": {
            "host": {"type": "string", "title": "Printer IP or hostname", "placeholder": "192.168.1.80"},
            "serial_number": {"type": "string", "title": "Serial number", "placeholder": "Network screen"},
            "check_code": {"type": "string", "title": "Check code", "secret": True, "placeholder": "8-character check code"},
        },
        "required": ["host", "serial_number", "check_code"],
    }

    async def fetch_state(self, http: HttpFn, config: dict[str, Any]) -> DeviceState:
        """Normalises the printer's /detail.

        Heating, pausing, canceling and the rest read as unknown, so the last
        answer stands. A completed or cancelled print is over, so both read as
        idle with how it ended, though the printer refuses the next until its
        plate is cleared on screen. The
        time left is only read while a print is running or paused, since the
        printer leaves its last estimate standing.

        Raises:
            PermissionError: If the printer refuses the serial number or check code.
            RuntimeError: If LAN-only mode is off or it answers with anything but its state.
        """
        detail = await _detail(http, config)
        status = _STATUS.get(detail.get("status"), DeviceStatus.UNKNOWN)
        remaining = detail.get("estimatedTime") if status in (DeviceStatus.PRINTING, DeviceStatus.PAUSED) else None
        return DeviceState(
            status,
            float(detail.get("printProgress") or 0.0) * 100,
            detail.get("printFileName") or None,
            remaining_s=max(0, round(float(remaining))) if remaining is not None else None,
            nozzle=Heater.reported(detail.get("rightTemp"), detail.get("rightTargetTemp")),
            bed=Heater.reported(detail.get("platTemp"), detail.get("platTargetTemp")),
            outcome=_OUTCOMES.get(detail.get("status")),
        )

    async def send(self, http: HttpFn, config: dict[str, Any], action: DeviceAction) -> None:
        """Pauses, resumes or cancels the print and waits for the printer to take it.

        A printer already in a state the action leads to is sent nothing. Only
        a state the printer was not already in counts as taking it, and
        canceling never counts while it is pausing, since the printer can show
        canceling for a moment on its way to a pause.

        Raises:
            PermissionError: If the printer refuses the serial number or check code.
            RuntimeError: If there is no print to pause or resume, or the
                printer refuses the action or does not report taking it in time.
        """
        name, done, taken = _ACTIONS[action]
        before = (await _detail(http, config)).get("status")
        if before in done:
            return
        if before in _ENDED:
            raise RuntimeError(f"FlashForge printer has no print to {action.value}")
        unclear = {before, "canceling"} if before == "pausing" else {before}
        await _command(
            http, config, "jobCtl_cmd", {"jobID": "", "action": name}, lambda detail: detail.get("status") in taken - unclear, f"the {action.value}"
        )

    async def heat(self, http: HttpFn, config: dict[str, Any], heater: str, target: float) -> None:
        """Sets a heater target in whole degrees and waits for the printer to report it.

        Raises:
            PermissionError: If the printer refuses the serial number or check code.
            RuntimeError: If the printer refuses the target or does not report it in time.
        """
        arg, key = _HEATERS[heater]
        degrees = round(target)
        if (await _detail(http, config)).get(key) == degrees:
            return
        await _command(
            http, config, "temperatureCtl_cmd", {arg: degrees or _OFF}, lambda detail: detail.get(key) == degrees, f"the {heater} target of {degrees} °C"
        )

    async def print_file(self, http: HttpFn, config: dict[str, Any], filename: str, data: bytes) -> None:
        """Uploads sliced G-code to /uploadGcode and prints it straight away, without levelling first.

        A printer still waiting for its plate to be cleared refuses it as busy.

        Raises:
            PermissionError: If the printer refuses the serial number or check code.
            RuntimeError: If it refuses the file.
        """
        headers, body = multipart_form({}, "gcodeFile", filename, data, "application/octet-stream")
        status, reply = await http(
            "POST",
            f"{_base(config)}/uploadGcode",
            headers={**headers, **_credentials(config), "fileSize": str(len(data)), **_UPLOAD_HEADERS},
            data=body,
            timeout=_UPLOAD_TIMEOUT_S,
        )
        _checked(status, reply, filename)

    async def cameras(self, http: HttpFn, config: dict[str, Any]) -> list[dict[str, Any]]:
        """Exposes the MJPEG stream /detail reports, which is empty without a camera.

        Raises:
            PermissionError: If the printer refuses the serial number or check code.
            RuntimeError: If LAN-only mode is off or it answers with anything but its state.
        """
        stream = (await _detail(http, config)).get("cameraStreamUrl")
        if not stream:
            return []
        return [{"key": "camera", "name": "FlashForge camera", "source": {"kind": "url", "url": webcam_url(_base(config), stream, (_PORT,))}}]
