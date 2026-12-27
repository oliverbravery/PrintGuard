"""A private second opinion on a defect alert."""

from __future__ import annotations

import asyncio
import base64
import io
from typing import TYPE_CHECKING, Any

from PIL import Image

from . import layers, plugins, vision
from .platform import Frame
from .registry import Plugin

if TYPE_CHECKING:
    from .engine import Engine

FAILURES = {
    "spaghetti": "Loose strands may be building up above the part.",
    "detachment": "The part may have come loose from the bed.",
    "first_layer": "The first layer may not have stuck to the bed.",
    "blob": "Filament may be collecting around the nozzle.",
    "layer_shift": "The layers may have moved sideways.",
    "warping": "An edge may be lifting off the bed.",
    "stringing": "Fine strands may be crossing gaps in the print.",
    "unknown": "The model couldn't identify a specific failure.",
}


def clear(monitor: dict[str, Any]) -> None:
    """Forgets consent and the last check when a monitor's inputs change."""
    monitor.pop("verification", None)
    monitor.pop("last_verification", None)


def same_choice(monitor: dict[str, Any], selection: dict[str, Any]) -> bool:
    """Whether a monitor would still have an alert checked the way a check already under way was.

    Args:
        monitor: The monitor as it stands now.
        selection: The choice that check started with. Its time limit can
            change without spoiling the answer, and so can whether it names a
            failure, unless that was all it was asked for.

    Returns:
        Whether pictures can still be shared and the answer still counts.
    """
    current = monitor.get("verification", {})
    kept = ("verifier", "context_plugin", "verify") if selection["verify"] else ("verifier", "context_plugin", "verify", "identify")
    return all(current.get(key) == selection[key] for key in kept)


def workers(engine: Engine, selection: dict[str, Any]) -> tuple[Plugin, Plugin | None]:
    """Resolves the two roles, including their mandatory grants.

    Args:
        engine: The hub holding the current grants.
        selection: The workers chosen for this monitor.

    Returns:
        A verifier and an optional provider of layer context.

    Raises:
        PermissionError: If a worker cannot take the selected role.
    """
    def require(name: str, *grants: str) -> Plugin:
        plugin = engine.plugins.get(name)
        if not plugin or not plugin.enabled or "worker.js" not in plugin.sources or not all(plugin.may(g) for g in grants):
            raise PermissionError("Enable the plugin and accept its permissions first")
        return plugin

    verifier = require(selection["verifier"], *plugins.CHECK_PERMISSIONS["verify"])
    source = selection["context_plugin"]
    if source and (source == verifier.id or not verifier.may("print:preview")):
        raise PermissionError("Choose a separate context plugin and a verifier allowed to read print previews")
    return verifier, require(source, *plugins.CHECK_PERMISSIONS["context"]) if source else None


def _context(value: Any) -> dict[str, str]:
    if not isinstance(value, dict):
        raise ValueError("Missing context")
    result = {}
    if "note" in value:
        note = value["note"]
        if not isinstance(note, str) or len(note) > 400 or "{{" in note:
            raise ValueError("Invalid context note")
        result["note"] = note
    if "image" in value:
        image = value["image"]
        if not isinstance(image, str) or not image.startswith(vision.JPEG_PREFIX):
            raise ValueError("Invalid context image")
        data = base64.b64decode(image[len(vision.JPEG_PREFIX):], validate=True)
        if len(data) > vision.VERIFICATION_BYTES:
            raise ValueError("Oversized context image")
        with Image.open(io.BytesIO(data), formats=["JPEG"]) as picture:
            if max(picture.size) > vision.VERIFICATION_EDGE or not (encoded := vision.verification_image(picture)):
                raise ValueError("Invalid context image")
            result["image"] = encoded
    return result


def _picture(frame: Frame) -> str | None:
    return vision.verification_image(Image.fromarray(frame.rgb))


async def check(engine: Engine, monitor: dict[str, Any], frame: Frame, score: float, same_print: bool) -> tuple[str, str | None]:
    """Checks a single detection without broadcasting images, layer data or HTTP replies.

    Args:
        engine: The hub that owns the monitor.
        monitor: The configuration at the time of the detection.
        frame: The transformed frame that triggered the alert.
        score: The local model's defect score.
        same_print: Whether the print in that frame is still the printer's. An
            alert that outlived it is checked on its own picture alone.

    Returns:
        The verdict and an optional suspected failure type.

    Raises:
        ValueError: If a worker fails or returns an invalid answer.
        PermissionError: If the selection or a grant changed during the check.
    """
    runtime = engine.platform.plugin_runtime
    selection = monitor["verification"]
    verifier, source = workers(engine, selection)
    printer = engine.printers.get(monitor["printer_id"]) if same_print else None
    active = printer.active_print if printer else None
    state = (printer.device_state if printer else None) or {}
    config = verifier.config
    grants = tuple(verifier.granted)
    source_grants = tuple(source.granted) if source else ()

    def authorised() -> None:
        current = engine.monitors.get(monitor["id"])
        if not current or not same_choice(current, selection) or verifier.config is not config:
            raise PermissionError("Monitor or verifier changed")
        first, second = workers(engine, selection)
        if tuple(first.granted) != grants or (second and tuple(second.granted) != source_grants):
            raise PermissionError("Permissions changed")
        if first is not verifier or second is not source or (printer and printer.active_print is not active):
            raise PermissionError("Worker or print changed")

    if runtime is None:
        raise ValueError("Plugins are off")
    authorised()
    request = {"monitor_id": monitor["id"], "score": score, "progress": state.get("progress"), "layer": state.get("layer")}
    reference = context = None
    if active and engine.prints.get(active.id) is active and verifier.may("print:preview"):
        raw = verifier.may("print:gcode") or bool(source and source.may("print:gcode"))
        reference = await layers.current(engine.platform, printer, raw=raw)
        authorised()
        if source and reference:
            supplied = reference if source.may("print:gcode") else {**reference, "gcode": None}
            result = await runtime.check(source, "context", {**request, "print": supplied})
            context = await asyncio.to_thread(_context, result)
        if reference and not verifier.may("print:gcode"):
            reference = {**reference, "gcode": None}

    latest = await engine.camera_frame(monitor["camera_id"], frame.seq) if same_print else None
    jpeg = await asyncio.to_thread(_picture, frame)
    if not jpeg:
        raise ValueError("Missing verification picture")
    recent = await asyncio.to_thread(_picture, latest) if latest else None
    authorised()
    identify = selection["identify"]
    evidence = {**request, "print": reference, "context": context, "jpeg": jpeg, "latest_jpeg": recent, "identify": identify}
    answer = await runtime.check(verifier, "verify", evidence)
    authorised()
    if isinstance(answer, dict) and set(answer) == {"http"}:
        response = await engine.plugin_http(plugins.outbound_request(verifier.id, answer["http"]), authorised, selection["timeout_s"])
        authorised()
        if not 200 <= response["status"] < 300:
            raise ValueError("Verification request failed")
        answer = await runtime.check(verifier, "verify", {"response": response, "identify": identify})
        authorised()
    if identify and isinstance(answer, dict) and set(answer) == {"verdict", "failure_type"}:
        if answer["verdict"] == "confirmed" and isinstance(answer["failure_type"], str) and answer["failure_type"] in FAILURES:
            return "confirmed", answer["failure_type"]
    if answer not in ("confirmed", "dismissed", "unsure"):
        raise ValueError("Invalid verdict")
    return answer, None
