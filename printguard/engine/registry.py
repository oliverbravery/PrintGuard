"""Resource registries - cameras, integrated printers, print files, API tokens
and installed plugins - each an id-keyed collection of records carrying
identity, access details and any live runtime state."""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Generic, Protocol, TypeVar

from . import credentials
from .cameras import CAMERA_DEFAULTS
from .integrations import INTEGRATIONS
from .monitors import ENDED_STATUSES, monitor_watching
from .platform import Frame, FrameSource

if TYPE_CHECKING:
    from .layers import LayerIndex

logger = logging.getLogger(__name__)
START_CONFIRM_S = 120.0
DEFAULT_FRAME_SIZE = (848, 480)
PrintRun = tuple[tuple[str, dict[str, Any]], int]


def stored_frame_size(record: dict[str, Any]) -> tuple[int, int] | None:
    """Reads the size of a stored camera's frames, or None for one saved without it."""
    match record.get("frame_size"):
        case [int(width), int(height)] if width > 0 and height > 0:
            return width, height
    return None


class _Identified(Protocol):
    id: str


T = TypeVar("T", bound=_Identified)


class Registry(Generic[T]):
    """An id-keyed collection of registered resources."""

    def __init__(self) -> None:
        self.items: dict[str, T] = {}

    def add(self, item: T) -> None:
        """Registers a resource."""
        self.items[item.id] = item
        logger.info("%s %s registered", type(item).__name__.lower(), item.id)

    def get(self, item_id: str) -> T | None:
        """Looks up a resource by id."""
        return self.items.get(item_id)

    def remove(self, item_id: str) -> T | None:
        """Deregisters a resource, returning it or None if absent."""
        item = self.items.pop(item_id, None)
        if item is not None:
            logger.info("%s %s removed", type(item).__name__.lower(), item_id)
        return item

    def values(self) -> list[T]:
        """All registered resources."""
        return list(self.items.values())


@dataclass
class Camera:
    """A registered camera and its runtime statistics.

    Attributes:
        id: Stable identifier used across the protocol and as the MediaMTX
            path name.
        name: Display name.
        source: Access details - {"kind": "device", "device_id": ...} for a
            camera plugged into the hub, {"kind": "url", "url": ...} for a
            stream, {"kind": "path", "path": ...} for one a browser publishes.
        printer_id: Owning printer when the camera was exposed by a printer
            integration, else None. Such cameras are managed by their printer:
            they cannot be removed on their own and are dropped with it.
        declared: Whether the deployment declares this device rather than a user
            registering it, as the Docker image does for every camera passed
            into the container. Such cameras are managed by the deployment and
            cannot be removed on their own. One whose device is missing at boot
            stops being declared until the device is back, so it can be removed.
        frame_size: Width and height of its last frame before its view is
            applied, or None while it has given none. Persisted, so a benchmark
            still describes the camera after a restart.
        max_fps: Native frame rate measured when the camera was registered.
        detect_fps: Most inferences a second the user wants spent on this
            camera, to hold down the load on a shared host.
        target_fps: Inference rate currently allocated by the scheduler.
        achieved_fps: Smoothed rate of completed inferences.
        inferring: Whether an inference on this camera is in flight.
        in_use: Whether an enabled monitor is bound to this camera.
        dispatched_at: When its last new frame was dispatched, which holds the
            camera to its effective rate while it catches up.
        online: Whether the frame source is currently delivering frames.
        reason: Why the last attempt to open the source failed, or None while
            it has not or the camera is open. Not persisted.
    """

    id: str
    name: str
    source: dict[str, Any]
    max_fps: float
    detect_fps: float = CAMERA_DEFAULTS["detect_fps"]
    printer_id: str | None = None
    declared: bool = False
    brightness: float = CAMERA_DEFAULTS["brightness"]
    contrast: float = CAMERA_DEFAULTS["contrast"]
    sharpness: float = CAMERA_DEFAULTS["sharpness"]
    crop: dict[str, float] | None = CAMERA_DEFAULTS["crop"]
    rotation: int = CAMERA_DEFAULTS["rotation"]
    target_fps: float = 0.0
    achieved_fps: float = 0.0
    inferring: bool = False
    in_use: bool = False
    last_seq: float = -1.0
    next_due: float = 0.0
    dispatched_at: float = float("-inf")
    last_done: float = 0.0
    last_result: dict[str, Any] | None = None
    frame_size: tuple[int, int] | None = None
    reason: str | None = None
    frame_source: FrameSource | None = field(default=None, repr=False)

    @property
    def effective_fps(self) -> float:
        """The most inferences a second worth allocating: the native rate, held to the user's cap."""
        return min(self.max_fps, self.detect_fps)

    @property
    def online(self) -> bool:
        """Whether the camera's frame source is attached and healthy."""
        return self.frame_source is not None and self.frame_source.online

    @property
    def standby(self) -> bool:
        """Whether capture is intentionally sleeping until it is needed."""
        return self.frame_source is not None and self.frame_source.standby

    async def grab(self) -> Frame | None:
        """Takes the freshest frame, noting its size, or None if the camera has none ready."""
        frame = await self.frame_source.grab() if self.frame_source else None
        if frame is not None:
            self.frame_size = frame.rgb.shape[1], frame.rgb.shape[0]
        return frame

    def mark_inferred(self, result: dict[str, Any]) -> None:
        """Records a completed inference and updates the achieved rate."""
        now = time.monotonic()
        if self.last_done:
            inst = 1.0 / max(1e-6, now - self.last_done)
            self.achieved_fps = inst if not self.achieved_fps else 0.75 * self.achieved_fps + 0.25 * inst
        self.last_done = now
        self.last_result = result

    def public(self) -> dict[str, Any]:
        """Serialises the camera with live stats for the state event, its source without credentials.

        The allocated and achieved rates read 0 while the camera is offline,
        since the last ones measured are not being achieved.
        """
        return {
            "id": self.id,
            "name": self.name,
            "source": credentials.public_config(self.source, credentials.SOURCE_SECRETS),
            "printer_id": self.printer_id,
            "declared": self.declared,
            "max_fps": round(self.max_fps, 2),
            "detect_fps": round(self.detect_fps, 2),
            "target_fps": round(self.target_fps if self.online else 0.0, 2),
            "achieved_fps": round(self.achieved_fps if self.online else 0.0, 2),
            "inferring": self.inferring,
            "in_use": self.in_use,
            "online": self.online,
            "standby": self.standby,
            "reason": self.reason,
            "last_result": self.last_result,
            "brightness": round(self.brightness, 2),
            "contrast": round(self.contrast, 2),
            "sharpness": round(self.sharpness, 2),
            "crop": self.crop,
            "rotation": self.rotation,
        }

    def persisted(self) -> dict[str, Any]:
        """Serialises only what is needed to restore the camera on boot."""
        return {
            "id": self.id,
            "name": self.name,
            "source": self.source,
            "printer_id": self.printer_id,
            "declared": self.declared,
            "max_fps": self.max_fps,
            "detect_fps": self.detect_fps,
            "frame_size": self.frame_size,
            **self.view(),
        }

    def workload(self) -> dict[str, Any]:
        """Describes what a benchmark needs to stand in for this camera, a common size until it has given a frame."""
        width, height = self.frame_size or DEFAULT_FRAME_SIZE
        return {"width": width, "height": height, "effective_fps": round(self.effective_fps, 1), **self.view()}

    def view(self) -> dict[str, Any]:
        """Returns the settings that determine which pixels reach the detector."""
        return {
            "brightness": self.brightness,
            "contrast": self.contrast,
            "sharpness": self.sharpness,
            "crop": self.crop,
            "rotation": self.rotation,
        }


@dataclass
class Printer:
    """A registered integrated printer and its last polled state.

    Attributes:
        id: Stable identifier used across the protocol.
        name: Display name.
        provider: Integration adapter id (octoprint, klipper, elegoo, prusa, bambu, …).
        model: The printer model the user typed, sent with reviewed frames, or empty.
        config: Connection values matching the adapter's schema.
        device_state: Last normalised state polled from the service, or None.
        reported_status: The last status the service could actually report,
            kept through an outage and a restart, or None before the first.
        commanding: Held while PrintGuard pauses or cancels its print, so two
            monitors on it take turns.
        tracked_print: A library start awaiting confirmation or in progress.
        layer_index: The preview data for that start, built on demand.
        indexing: Held while it is built, so checks that overlap share one.
    """

    id: str
    name: str
    provider: str
    config: dict[str, Any]
    model: str = ""
    device_state: dict[str, Any] | None = None
    reported_status: str | None = None
    commanding: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False, compare=False)
    tracked_print: PrintFile | None = None
    layer_index: LayerIndex | None = None
    indexing: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False, compare=False)
    _runs: int = 0
    _last_job: str | None = None
    _last_layer: int = 0
    _layer_progress: float = 0.0
    _expected_job: str | None = None
    _pending_until: float | None = None

    def track_print(self, record: PrintFile, filename: str) -> None:
        """Waits for confirmation of a successful library start.

        Args:
            record: The exact file sent.
            filename: Its name on the printer.
        """
        self.clear_print()
        self.tracked_print = record
        self._expected_job = INTEGRATIONS[self.provider].job_name(filename)
        self._pending_until = time.monotonic() + START_CONFIRM_S

    def forget_service(self) -> None:
        """Drops everything read through a connection it no longer has."""
        self.device_state = self.reported_status = self._last_job = None
        self._last_layer = 0
        self.commanding = asyncio.Lock()
        self.clear_print()

    def clear_print(self) -> None:
        """Drops the library link and its preview data together."""
        self.tracked_print = None
        self.layer_index = None
        self._expected_job = None
        self._pending_until = None

    @property
    def starting(self) -> bool:
        """Whether a library start has not shown up in what the printer reports yet."""
        return self._pending_until is not None

    @property
    def active_print(self) -> PrintFile | None:
        """The library file whose start this printer has confirmed."""
        return self.tracked_print if self._pending_until is None else None

    @property
    def connection(self) -> tuple[str, dict[str, Any]]:
        """The service it is reached through and how, which an edit replaces."""
        return self.provider, self.config

    @property
    def print_run(self) -> PrintRun:
        """What tells the print it is on from the next one, and from one on the printer an edit replaces it with.

        It changes when a print starts, ends, goes back to preparing or an
        earlier layer with progress reset, or is swapped for another job.
        """
        return self.connection, self._runs

    @property
    def online(self) -> bool:
        """Whether the service last reported a reachable state."""
        return bool(self.device_state) and self.device_state["status"] not in ("offline", "unknown")

    @property
    def identified(self) -> bool:
        """Whether its last answer named the print it is on, which one that never named its print does not have to."""
        return self._last_job is None or bool(self.device_state and self.device_state.get("job"))

    def observe(self, state: dict[str, Any]) -> bool:
        """Records a state just read from the service.

        Args:
            state: The normalised state, offline when the service was unreachable.

        Returns:
            Whether it differs from the state before it.
        """
        layer = state.get("layer") or 0
        restarted = state["status"] == "preparing" and self.reported_status in ("printing", "paused")
        progress = state.get("progress", 0.0)
        # A slicer can restart the layer count for each object on the plate.
        layer_reset = 0 < layer < self._last_layer
        restarted |= layer_reset and (progress == 0 or progress < self._layer_progress)
        changed = state != self.device_state
        self.device_state = state
        over = state["status"] in ENDED_STATUSES
        job = None if over else state.get("job") or self._last_job
        swapped = self._last_job is not None and job != self._last_job
        if restarted or swapped or (self.online and over != (self.reported_status in ENDED_STATUSES)):
            self._runs += 1
            self._last_layer = 0
        if layer:
            self._last_layer, self._layer_progress = layer, progress
        self._last_job = job
        if self.online:
            self.reported_status = state["status"]
        if self.tracked_print:
            pending = self._pending_until
            if pending is not None and time.monotonic() >= pending:
                self.clear_print()
            elif pending is None and (restarted or layer_reset):
                self.clear_print()
            elif state["status"] in ("printing", "preparing", "paused") and state.get("job") == self._expected_job:
                self._pending_until = None
            elif pending is None or state["status"] not in ("idle", "offline", "unknown"):
                self.clear_print()
        return changed

    def public(self) -> dict[str, Any]:
        """Serialises the printer with its live state for the state event.

        The config goes without its secret fields, which ``secrets_set`` names
        where one is stored. A provider this version has no adapter for
        declares none, so every field of its config is taken as one.
        """
        secrets = INTEGRATIONS[self.provider].secret_keys() if self.provider in INTEGRATIONS else set(self.config)
        return {
            "id": self.id,
            "name": self.name,
            "provider": self.provider,
            "model": self.model,
            "config": credentials.public_config(self.config, secrets),
            "secrets_set": credentials.secrets_set(self.config, secrets),
            "device_state": self.device_state,
            "online": self.online,
        }

    def persisted(self) -> dict[str, Any]:
        """Serialises only what is needed to restore the printer on boot."""
        return {"id": self.id, "name": self.name, "provider": self.provider, "model": self.model, "config": self.config, "reported_status": self.reported_status}


@dataclass
class PrintFile:
    """A sliced file in the print library, ready to send to a printer.

    Attributes:
        id: Stable identifier, which also names the stored bytes.
        name: Display name, and the name the printer is given for the job.
        filename: The name it was uploaded as.
        ext: Its format, which decides which services can print it.
        size: Bytes.
        printer_ids: Printers it was sliced for. Empty means any that prints
            the format. A printer that is removed keeps its place here, so a
            file tagged only for it starts nowhere until it is tagged again.
        uploaded: Unix timestamp of the upload.
        meta: What the slicer wrote into it: slicer, time_s, filament_g,
            filament_mm and printer_model, each None where it did not say.
        thumbnail: Media type of the stored preview image, or None when the
            file carries none.
    """

    id: str
    name: str
    filename: str
    ext: str
    size: int
    printer_ids: list[str]
    uploaded: float
    meta: dict[str, Any]
    thumbnail: str | None = None

    @property
    def file_key(self) -> str:
        """The file store key its bytes live under."""
        return f"{self.id}.{self.ext}"

    @property
    def thumbnail_key(self) -> str:
        """The file store key its preview image lives under."""
        return f"{self.id}.thumb"

    def public(self) -> dict[str, Any]:
        """Serialises the record for the state event."""
        return {
            "id": self.id,
            "name": self.name,
            "filename": self.filename,
            "ext": self.ext,
            "size": self.size,
            "printer_ids": list(self.printer_ids),
            "uploaded": self.uploaded,
            "meta": self.meta,
            "thumbnail": self.thumbnail,
        }

    def persisted(self) -> dict[str, Any]:
        """Serialises the record to restore it on boot, which is all of it."""
        return self.public()


@dataclass
class Token:
    """A scoped bearer token gating the hub's REST and MCP transports.

    Only the secret's hash is retained; the secret itself is surfaced once at
    creation and is unrecoverable thereafter.

    Attributes:
        id: Stable identifier used to name and revoke the token.
        name: Display name.
        scope: Granted capability - one of read, control or manage.
        hash: SHA-256 of the bearer secret, matched at auth time.
        hint: Short non-secret prefix shown in the UI.
        created: Unix timestamp the token was minted.
    """

    id: str
    name: str
    scope: str
    hash: str
    hint: str
    created: float

    def public(self) -> dict[str, Any]:
        """Serialises the token without its secret hash for the state event."""
        return {"id": self.id, "name": self.name, "scope": self.scope, "hint": self.hint, "created": self.created}

    def persisted(self) -> dict[str, Any]:
        """Serialises the token, hash included, to restore it on boot."""
        return {
            "id": self.id,
            "name": self.name,
            "scope": self.scope,
            "hash": self.hash,
            "hint": self.hint,
            "created": self.created,
        }


@dataclass
class Plugin:
    """An installed plugin, where it came from, what it may do, and its code.

    Attributes:
        id: The manifest's plugin id, unique across installed plugins.
        manifest: The validated manifest, carrying the permissions the plugin
            asks for and the surfaces it draws on.
        sources: Plugin source files keyed by filename. Held here rather than
            re-fetched so an installed plugin keeps working offline and the
            bytes stay the ones that were hashed at install.
        assets: The files the plugin ships beside its code, base64 encoded and
            keyed by name, held for the same reason.
        page: The icon, media and README presenting a zip-installed plugin,
            base64 encoded and keyed by manifest path. Empty for repository
            installs, whose page is read from the repository at the pinned
            commit.
        digests: SHA-256 of the canonical manifest and of every file with it.
        source: Where it was installed from, for reinstalling and for display.
        granted: Permissions the user has actually granted, a subset of those
            the manifest asks for.
        config: The plugin's own stored data, opaque to PrintGuard.
        secrets: Credentials the user gave it, and the tokens an OAuth sign-in
            returned. Named in the manifest, referenced by the plugin, and never
            in anything the plugin or the dashboard reads back.
        verified: Whether these exact bytes matched a catalogue entry.
        enabled: Whether the plugin runs.
        installed: Unix timestamp of the install.
    """

    id: str
    manifest: dict[str, Any]
    sources: dict[str, str]
    digests: dict[str, str]
    source: dict[str, Any]
    assets: dict[str, str] = field(default_factory=dict)
    page: dict[str, str] = field(default_factory=dict)
    granted: list[str] = field(default_factory=list)
    config: dict[str, Any] = field(default_factory=dict)
    secrets: dict[str, str] = field(default_factory=dict)
    verified: bool = False
    enabled: bool = True
    installed: float = 0.0
    failure: str | None = None

    def public(self) -> dict[str, Any]:
        """Serialises the plugin without its code for the state event.

        The state snapshot broadcasts every second, so the source travels on
        request instead, through ``plugin.code``.
        """
        return {
            "id": self.id,
            "manifest": self.manifest,
            "files": sorted(self.sources),
            "digests": self.digests,
            "source": self.source,
            "granted": self.granted,
            "config": self.config,
            "secrets_set": sorted(self.secrets),
            "verified": self.verified,
            "enabled": self.enabled,
            "installed": self.installed,
            "failure": self.failure,
        }

    def persisted(self) -> dict[str, Any]:
        """Serialises the plugin, code included, to restore it on boot."""
        return {
            "id": self.id,
            "manifest": self.manifest,
            "sources": self.sources,
            "assets": self.assets,
            "page": self.page,
            "digests": self.digests,
            "source": self.source,
            "granted": self.granted,
            "config": self.config,
            "secrets": self.secrets,
            "verified": self.verified,
            "enabled": self.enabled,
            "failure": self.failure,
            "installed": self.installed,
        }

    def may(self, permission: str) -> bool:
        """Whether the plugin was granted a permission it asked for."""
        return permission in self.granted and permission in self.manifest["permissions"]


class CameraRegistry(Registry[Camera]):
    """Holds all registered cameras keyed by id."""

    def remove(self, camera_id: str) -> Camera | None:
        """Deregisters a camera, closing its frame source."""
        camera = super().remove(camera_id)
        if camera and camera.frame_source:
            camera.frame_source.close()
            camera.frame_source = None
        return camera

    def schedulable(self) -> list[Camera]:
        """Cameras eligible for inference, meaning in use, online and attached."""
        return [c for c in self.values() if c.in_use and c.online]

    def sync_in_use(self, monitors: dict[str, dict[str, Any]], printers: "PrinterRegistry", awaited: set[str]) -> None:
        """Recomputes in_use flags from the monitors currently watching.

        A camera nothing watches is no longer inferred on, so its achieved rate
        goes back to zero and is measured afresh when it is watched again.

        Args:
            monitors: Every monitor, keyed by id.
            printers: The printers those monitors may be linked to.
            awaited: Ids of cameras that keep capturing though nothing watches
                them, so a paused print is told when its camera is back.
        """
        bound = {m["camera_id"] for m in monitors.values() if monitor_watching(m, printers)}
        for camera in self.values():
            camera.in_use = camera.id in bound
            if not camera.in_use:
                camera.achieved_fps = camera.last_done = 0.0
            if camera.frame_source:
                camera.frame_source.set_monitoring(camera.in_use or camera.id in awaited)


class PrinterRegistry(Registry[Printer]):
    """Holds all registered integrated printers keyed by id."""


class PrintRegistry(Registry[PrintFile]):
    """Holds every sliced file in the library keyed by id."""


class TokenRegistry(Registry[Token]):
    """Holds all issued API tokens keyed by id."""


class PluginRegistry(Registry[Plugin]):
    """Holds all installed plugins keyed by their manifest id."""

    def running(self) -> list[Plugin]:
        """Enabled plugins, in install order."""
        return [p for p in self.values() if p.enabled]
