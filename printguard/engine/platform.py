"""The complete contract between the engine and the runtime it runs on.

The engine holds the logic and nothing that touches hardware, the network or
disk. Those services live behind these protocols, implemented by the hub in
``printguard.server`` and in memory by the tests.
"""

from __future__ import annotations

from contextlib import AbstractAsyncContextManager, AbstractContextManager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, AsyncIterable, AsyncIterator, Awaitable, Callable, Literal, Protocol

import numpy as np

from . import sockets

if TYPE_CHECKING:
    from .registry import Plugin

CAMERA_OPEN_WAIT_S = 25.0
"""Time allowed for the first frame when opening or waking a camera."""

PLUGIN_HEADER = "X-PrintGuard-Plugin"
"""The header on every request, sign-in and socket made for a plugin. The hub
refuses whatever arrives carrying it, so a plugin that may reach this network
cannot read the dashboard through the hub's own API."""

Redirects = Literal["follow", "answer", "refuse"]
"""What a request does with a 3xx: follow it, hand it back as the answer, or fail naming where it points."""


def plain_failure(failure: Exception, what: str) -> Exception:
    """Rewrites a failed platform call so that nothing a stranger chose is in its message.

    A library's message can quote the address, a header or a name from the other
    end. A ``RuntimeError`` is the platform's own refusal and quotes nothing
    like that, so it stands, and anything else is reduced to its type.

    Args:
        failure: What the platform call raised.
        what: What was being done, in a few words that start the message.

    Returns:
        The error to raise in its place.
    """
    return failure if isinstance(failure, RuntimeError) else RuntimeError(f"{what} failed ({type(failure).__name__})")


@dataclass
class Frame:
    """A single captured video frame.

    Attributes:
        rgb: HxWx3 uint8 frame in RGB channel order.
        seq: Monotonic identity of the frame; equal seq means equal frame,
            which the scheduler uses to never infer the same frame twice.
        ts: Capture wall-clock time in seconds.
    """

    rgb: np.ndarray
    seq: float
    ts: float


@dataclass
class Notice:
    """Something the runtime worked around that the user should know of.

    Attributes:
        message: What happened, as the dashboard shows it.
        recovered: Whether this says an earlier fault is over.
        camera_id: The camera it concerns, which the engine names in front of
            the message, or None when it concerns the whole hub.
    """

    message: str
    recovered: bool = False
    camera_id: str | None = None


class FrameSource(Protocol):
    """Live handle onto a registered camera."""

    fps: float
    online: bool
    standby: bool

    @property
    def size(self) -> tuple[int, int] | None:
        """Width and height of its last frame, or None before the first."""
        ...

    async def grab(self) -> Frame | None:
        """Returns the freshest available frame, or None if not ready."""
        ...

    def set_monitoring(self, active: bool) -> None:
        """Starts or stops capture needed by inference or to see a camera come back."""
        ...

    def close(self) -> None:
        """Releases the underlying capture resources."""
        ...


async def as_chunks(data: bytes) -> AsyncIterator[bytes]:
    """Presents bytes already in memory as the chunks a file store writes."""
    yield data


class FileStore(Protocol):
    """Where uploaded print files, their previews, kept frames and print recordings live.

    A sliced file or a JPEG is far too large for the state the engine persists
    as JSON, so the bytes are kept here under a key the engine chooses and the
    state carries only the record describing them.
    """

    async def store(self, key: str, chunks: AsyncIterable[bytes]) -> int:
        """Writes a file from its chunks, replacing any under that key.

        Args:
            key: Name the file is read back by.
            chunks: The bytes, in order.

        Returns:
            The number of bytes written.
        """
        ...

    async def read(self, key: str) -> bytes:
        """Returns a stored file's bytes.

        Raises:
            FileNotFoundError: If nothing is stored under the key.
        """
        ...

    async def append(self, key: str, data: bytes) -> int:
        """Adds bytes to the end of a file, creating it if there is none.

        Returns:
            Where in the file the bytes begin.
        """
        ...

    async def read_range(self, key: str, offset: int, size: int) -> bytes:
        """Returns part of a stored file's bytes.

        Args:
            key: The file's name.
            offset: Where the part begins.
            size: How many bytes it runs to.

        Raises:
            FileNotFoundError: If nothing is stored under the key.
        """
        ...

    async def remove(self, key: str) -> None:
        """Deletes a stored file, if there is one."""
        ...


class PluginRuntime(Protocol):
    """Sandbox that runs the background half of installed plugins."""

    def attach(self, request: Callable[..., Awaitable[Any]], failed: Callable[[str, str], None]) -> None:
        """Gives the runtime the engine's command channel and failure report."""
        ...

    def on_event(self, event: dict[str, Any]) -> None:
        """Accepts an engine event for delivery to the running plugins."""
        ...

    async def reload(self, running: "list[Plugin]", failed_gates: set[str]) -> None:
        """Replaces the running set, starting and stopping sandboxes to match.

        Args:
            running: The enabled plugins.
            failed_gates: Plugins that were gating and stopped on a failure,
                or that the hub stood down or could not read at start. Every
                request is refused while there is one.
        """
        ...

    async def serve(self, plugin_id: str, request: dict[str, Any]) -> dict[str, Any] | None:
        """Answers a request to a plugin's own routes, or None if it has none."""
        ...

    async def check(self, plugin: "Plugin", kind: Literal["verify", "context"], request: dict[str, Any]) -> Any:
        """Runs a private alert check without applying effects or saving the worker's store.

        Args:
            plugin: The selected plugin, which must still be running.
            kind: The worker hook to call.
            request: The check inputs or a private HTTP reply.

        Returns:
            The worker's result, or None if the check could not run.
        """
        ...

    async def authorise(self, request: dict[str, Any]) -> bool | None:
        """Asks any gating plugin to allow a request, returning None when none gates.

        A gate that has failed refuses."""
        ...

    def gate_paths(self) -> tuple[str, ...]:
        """Returns the route prefixes a gating plugin's own pages are served on."""
        ...

    async def close(self) -> None:
        """Tears every sandbox down."""
        ...


class Updater(Protocol):
    """Installs newer releases of the desktop app over itself."""

    async def download(self) -> str | None:
        """Downloads the newest release, ready to install.

        Returns:
            The version downloaded, or None when no newer release is published.
        """
        ...

    async def install(self) -> None:
        """Quits the app, installs the downloaded release and opens it again."""
        ...


class Scorer(Protocol):
    """Scores frames, on whichever model is loaded or on one held for a whole request."""

    async def screen(self, rgb: np.ndarray) -> bool:
        """Checks whether the frame needs Standard’s main detector."""
        ...

    async def infer(self, rgb: np.ndarray) -> dict[str, Any]:
        """Runs the model on an RGB frame and returns a classify() result.

        A detector scores it as the first frame of a print, both stages on the
        model that was loaded when this was called.
        """
        ...


class Platform(Scorer, Protocol):
    """Runtime services the engine needs but cannot implement portably."""

    host: str
    """Which deployment this is, one of ``plugins.PLATFORMS``. A plugin declares
    the ones it runs on, and the store offers what matches."""

    workers: int
    inference_device: str
    inference_runtime: str
    """The runtime the detection model runs on, ``onnx`` or ``litert``, which
    an ``auto`` setting leaves to the platform."""

    version: str
    update_repo: str
    """GitHub ``owner/name`` whose releases are checked for updates."""

    update_asset: str | None
    """Release asset filename this deployment updates with (the desktop app's
    installer), or None when the deployment updates outside the app."""

    updater: Updater | None
    """Installs releases of the desktop app in place, or None where updates
    are installed outside the app, as in the container image."""

    plugin_runtime: PluginRuntime | None
    """Sandbox for the background half of plugins, or None when plugins are
    switched off at boot."""

    files: FileStore
    """Where uploaded print files and kept frames are stored."""

    secrets: frozenset[str]
    """Credentials the deployment holds outside the engine's state, such as the
    login in the address of an external video server. The engine scrubs them
    from every message and report."""

    async def configure(self, settings: dict[str, Any], *, swapping: AbstractAsyncContextManager[None] = ...) -> None:
        """Loads the detection model and runtime the settings name, keeping the working one if that fails.

        The working one keeps scoring frames while the new one loads.

        Args:
            settings: The engine's settings. ``inference`` is the configuration
                a detector runs on, or None for the platform's own choice.
            swapping: Entered once the new model has loaded and left once it has
                taken over, with nothing awaited in between. It refuses the swap
                by raising, which is raised here too.
        """
        ...

    def default_inference(self, profile: str) -> dict[str, Any]:
        """Gives the configuration a detector runs on until a benchmarked one is applied.

        Args:
            profile: The detector profile it is to run with.

        Returns:
            A whole ``inference`` setting, which ``configure`` takes.
        """
        ...

    def pinned(self) -> AbstractContextManager[Scorer]:
        """Holds the loaded model for a request of several frames, whatever is swapped in meanwhile."""
        ...

    async def run_stage(self, index: int, rgb: np.ndarray) -> np.ndarray:
        """Runs one stage of the loaded detector on a whole frame.

        Args:
            index: 0 for the check every frame gets, 1 for the full one.
            rgb: The transformed frame.

        Returns:
            The stage's raw output as a flat vector, for ``detector.Detector``.
        """
        ...

    def detection_info(self) -> dict[str, Any]:
        """Returns model availability and benchmark results from memory.

        ``downloads`` reports the remaining bytes and free space for each
        model. ``benchmark_downloads`` counts shared files once per selection.
        The running benchmark names the model it's downloading.
        """
        ...

    async def install_model(self, model: str, progress: Callable[[float], None]) -> None:
        """Downloads missing files on request. Cancelling keeps the partial download.

        Args:
            model: The model to install.
            progress: Called with the fraction downloaded so far.
        """
        ...

    async def benchmark(self, camera_count: int, install: list[str], cameras: list[dict[str, Any]], progress: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
        """Measures the detectors on this hardware, stopping when its task is cancelled.

        Args:
            camera_count: How many cameras to measure for.
            install: Model IDs the user authorised the hub to download.
            cameras: Each registered camera's frame size, rate and view, in registry order.
            progress: Called with what has changed as the benchmark goes on.

        Returns:
            The finished benchmark, which ``detection_info`` holds too.
        """
        ...

    def rescan_models(self) -> None:
        """Checks for changes to the model files on disk. Run this off the event loop."""
        ...

    def take_notices(self) -> list[Notice]:
        """Hands over what the runtime has had to work around since the last call.

        The runtime meets these on its own threads, such as an accelerator it
        passed over for the CPU or a live view it cannot publish, so they wait
        here until the engine collects them and raises each as a ``warning``.
        """
        ...

    async def confirm(self, rgb: np.ndarray) -> float:
        """Finds the highest alert threshold the whole view supports for a possible Standard alert."""
        ...

    async def discover_cameras(self) -> list[dict[str, Any]]:
        """Lists attachable camera sources not yet registered."""
        ...

    async def open_camera(self, camera_id: str, source: dict[str, Any]) -> FrameSource:
        """Opens a frame source for a registered camera, measuring its fps."""
        ...

    async def release_camera(self, camera_id: str, source: dict[str, Any]) -> None:
        """Tears down any external resources created for a camera."""
        ...

    async def http(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        json: dict[str, Any] | None = None,
        data: bytes | AsyncIterable[bytes] | None = None,
        binary: bool = False,
        timeout: float = 10.0,
        redirects: Redirects = "follow",
        max_bytes: int | None = None,
        public_only: bool = False,
    ) -> tuple[int, Any]:
        """Performs an HTTP request and returns (status, parsed body).

        A plugin's request passes ``redirects="answer"`` and gets the
        redirect itself back, since only the address it named was checked
        against its grant. An adapter's or a notifier's passes ``"refuse"``,
        so the address that redirects is reported while it is registered and
        no command or key is sent anywhere else. A plugin's request passes
        ``max_bytes`` too, as do a plugin install, the catalogue and the
        update check, since none of those answers comes from anywhere
        PrintGuard trusts.

        A request that may not reach this network passes ``public_only``. The
        name is resolved once, every answer is checked and the connection goes
        to an address that was, so a name that answers differently a second
        time gets nowhere.

        Raises:
            PermissionError: If ``public_only`` is set and the host is, or
                resolves to, an address on this network.
            RuntimeError: If a redirect is refused, if following one would send
                the request under another method, so a command never arrives as
                a read, or if
                the body is larger than ``max_bytes`` once decompressed, which
                is noticed while it arrives and not after, or a capped request
                is answered in an encoding other than gzip. A capped request's
                message quotes nothing the answer chose, since a plugin hears it.
        """
        ...

    async def open_socket(self, url: str, arrived: Callable[[str, str], None], public_only: bool = False) -> sockets.Socket:
        """Opens a plugin's WebSocket and reports every frame through the callback.

        A redirect is a failed handshake, never followed, since only ``url``
        was checked. The handshake carries ``PLUGIN_HEADER``.

        Args:
            url: A ``ws://`` or ``wss://`` URL, already checked against the
                plugin's grant.
            arrived: Called with ``open``, then ``message`` per frame, then
                ``closed`` once, whatever ends it.
            public_only: Whether the connection is refused, as ``http`` refuses
                it, when the host is or resolves to an address on this network.

        Returns:
            The connection, for writing to and closing.

        Raises:
            PermissionError: If ``public_only`` is set and the host is on this
                network.
        """
        ...

    async def encode_jpeg(self, rgb: np.ndarray) -> bytes | None:
        """Encodes an RGB frame as JPEG for alert snapshots."""
        ...

    async def decode_jpeg(self, data: bytes) -> np.ndarray | None:
        """Decodes image bytes to an HxWx3 RGB frame, or None if undecodable."""
        ...

    def load_state(self) -> dict[str, Any]:
        """Loads the persisted engine state, or an empty dict."""
        ...

    def save_state(self, state: dict[str, Any]) -> None:
        """Persists the engine state."""
        ...
