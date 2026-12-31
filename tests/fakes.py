"""In-memory platform and frame source shared across the engine tests."""

from __future__ import annotations

import asyncio
import time
from contextlib import AbstractAsyncContextManager, AbstractContextManager, asynccontextmanager, nullcontext
from typing import Any, AsyncIterable, AsyncIterator, Callable
from urllib.parse import urlparse

import numpy as np
import websockets

from printguard.engine import detector, vision
from printguard.engine.platform import Frame, Notice, Redirects


class FakeSource:
    """Synthetic camera producing frames at a fixed rate."""

    size: tuple[int, int] | None = (64, 48)

    def __init__(self, fps: float) -> None:
        self.fps = fps
        self.online = True
        self.standby = False
        self.frozen = False
        self._born = time.monotonic()

    async def grab(self) -> Frame | None:
        seq = 0 if self.frozen else int((time.monotonic() - self._born) * self.fps)
        rgb = np.full((48, 64, 3), seq % 255, dtype=np.uint8)
        return Frame(rgb=rgb, seq=float(seq), ts=time.time())

    def set_monitoring(self, active: bool) -> None:
        if self.standby == active:
            self.online = active
        self.standby = not active

    def close(self) -> None:
        self.online = False


class FakeSocket:
    """A socket the engine holds, recording what was written to it."""

    def __init__(self, url: str, arrived: Any) -> None:
        self.url = url
        self.arrived = arrived
        self.public_only = False
        self.sent: list[str] = []
        self.closed = False

    async def send(self, text: str) -> None:
        self.sent.append(text)

    async def close(self) -> None:
        self.closed = True
        self.arrived("closed", "")


@asynccontextmanager
async def redirected_socket() -> AsyncIterator[tuple[str, list[str]]]:
    """Serves a WebSocket address on loopback that redirects to a second one.

    Yields:
        The address that redirects, and the path of every handshake that
        reached the address it points at.
    """
    reached: list[str] = []

    async def elsewhere(connection: websockets.ServerConnection) -> None:
        reached.append(connection.request.path)

    async with websockets.serve(elsewhere, "127.0.0.1", 0) as target:
        def redirect(connection: websockets.ServerConnection, request: Any) -> Any:
            response = connection.respond(302, "")
            response.headers["Location"] = f"ws://127.0.0.1:{target.sockets[0].getsockname()[1]}/api/ws"
            return response

        async with websockets.serve(elsewhere, "127.0.0.1", 0, process_request=redirect) as declared:
            yield f"ws://127.0.0.1:{declared.sockets[0].getsockname()[1]}", reached


class FakeFileStore:
    """In-memory print file store."""

    def __init__(self) -> None:
        self.blobs: dict[str, bytes] = {}

    async def store(self, key: str, chunks: Any) -> int:
        data = b"".join([chunk async for chunk in chunks])
        self.blobs[key] = data
        return len(data)

    async def read(self, key: str) -> bytes:
        if key not in self.blobs:
            raise FileNotFoundError(key)
        return self.blobs[key]

    async def append(self, key: str, data: bytes) -> int:
        offset = len(self.blobs.get(key, b""))
        self.blobs[key] = self.blobs.get(key, b"") + data
        return offset

    async def read_range(self, key: str, offset: int, size: int) -> bytes:
        return (await self.read(key))[offset : offset + size]

    async def remove(self, key: str) -> None:
        await asyncio.sleep(0)
        self.blobs.pop(key, None)


class FakeUpdater:
    """Stands in for the desktop app's Velopack updater, counting what it was asked to do."""

    def __init__(self, version: str | None = "2.3.0") -> None:
        self.version = version
        self.failing = False
        self.downloads = 0
        self.installs = 0

    async def download(self) -> str | None:
        self.downloads += 1
        if self.failing:
            raise RuntimeError("the release feed is unreachable")
        return self.version

    async def install(self) -> None:
        self.installs += 1


class FakePluginRuntime:
    """A plugin runtime that runs nothing, so an engine counts as running plugins."""

    def attach(self, request: Any, failed: Any) -> None:
        pass

    def on_event(self, event: dict[str, Any]) -> None:
        pass

    async def reload(self, running: Any, failed_gates: Any) -> None:
        pass

    async def serve(self, plugin_id: str, request: dict[str, Any]) -> None:
        return None

    async def check(self, plugin: Any, kind: str, request: dict[str, Any]) -> None:
        return None

    async def authorise(self, request: dict[str, Any]) -> None:
        return None

    def gate_paths(self) -> tuple[str, ...]:
        return ()

    async def close(self) -> None:
        pass


NOTIFIER_REPLIES: dict[str, tuple[int, Any]] = {
    "ntfy": (200, {"id": "sPs71M8A2T", "time": 1, "event": "message", "topic": "topic"}),
    "://disc/": (204, ""),
    "api.pushover.net": (200, {"status": 1, "request": "r"}),
    "api.telegram.org": (200, {"ok": True, "result": {}}),
}
"""What each alert service answers a delivery with, by what the address the tests reach it on holds."""


def model_assets() -> vision.Assets:
    """Preprocessing for a 224 pixel model."""
    return vision.Assets(
        size=224,
        resize_shortest=256,
        mean=np.array([0.485, 0.456, 0.406], dtype=np.float32),
        std=np.array([0.229, 0.224, 0.225], dtype=np.float32),
    )


def detector_vector(model: str, stage: int, failing: bool) -> np.ndarray:
    """One stage's output for a frame that plainly shows a defect, or plainly does not."""
    vector = np.full(detector.MODELS[model]["stages"][stage]["outputs"], -8.0, dtype=np.float32)
    if failing:
        vector[0] = 8.0
        middle = len(vector) // 2
        vector[middle : middle + 3] = 8.0
    return vector


class FakePlatform:
    """In-memory platform with deterministic latency and HTTP.

    Its saved state is a 3.2 hub's, on the Standard of that version. Empty
    ``state`` for a hub that has never run.
    """

    host = "docker"
    workers = 1
    inference_device = "test"
    version = "2.1.0"
    update_repo = "o/r"
    update_asset: str | None = None
    updater: Any = None
    secrets: frozenset[str] = frozenset()

    def __init__(self, infer_s: float = 0.05, failing: bool = False) -> None:
        self.plugin_runtime: Any = FakePluginRuntime()
        self.infer_s = infer_s
        self.failing = failing
        self.device_status = "Printing"
        self.device_job = "benchy.gcode"
        self.device_progress = 40.0
        self.reject_actions = False
        self.action_delay_s = 0.0
        self.action_started = asyncio.Event()
        self.inference_started = asyncio.Event()
        self.inference_blocked = False
        self.report_status = 200
        self.http_calls: list[tuple[str, str]] = []
        self.http_requests: list[dict[str, Any]] = []
        self.releases: list[dict[str, Any]] = []
        self.responses: dict[str, tuple[int, Any]] = {}
        self.sockets: list[FakeSocket] = []
        self.released_cameras: list[str] = []
        self.devices: list[dict[str, Any]] = []
        self.state: dict[str, Any] = {"settings": {"model": "standard", "auto_update": True, "whats_new_seen": self.version}}
        self.inference_runtime = "onnx"
        self.model = "standard"
        self.inference: dict[str, Any] | None = None
        self.stages: list[int] = []
        self.installed = {"light", "standard", "light-3.3", "standard-3.3"}
        self.on_disk: set[str] | None = None
        self.installs: list[str] = []
        self.install_finishes = asyncio.Event()
        self.install_error: Exception | None = None
        self.benchmark_state: dict[str, Any] = {"status": "idle"}
        self.benchmark_candidates: list[dict[str, Any]] = []
        self.benchmark_calls: list[tuple[int, list[str], list[dict[str, Any]]]] = []
        self.benchmark_finishes = asyncio.Event()
        self.files = FakeFileStore()
        self.notices: list[Notice] = []

    async def configure(self, settings: dict[str, Any], *, swapping: AbstractAsyncContextManager[None] = nullcontext()) -> None:
        """Records the selected model, its configuration and the runtime it runs on, ONNX for ``auto``."""
        if settings["model"] not in self.installed:
            raise FileNotFoundError(settings["model"])
        async with swapping:
            self.inference = settings["inference"]
            self.model = settings["model"]
            self.inference_runtime = "onnx" if settings["inference_runtime"] == "auto" else settings["inference_runtime"]

    def default_inference(self, profile: str) -> dict[str, Any]:
        return {"provider": "cpu", "threads": 4, "workers": 1, "profile": profile}

    def pinned(self) -> AbstractContextManager[FakePlatform]:
        return nullcontext(self)

    def take_notices(self) -> list[Notice]:
        notices, self.notices = self.notices, []
        return notices

    async def screen(self, rgb: np.ndarray) -> bool:
        """Checks whether the frame needs Standard’s main detector."""
        return True

    async def confirm(self, rgb: np.ndarray) -> float:
        """Finds the highest alert threshold the whole view supports for a possible Standard alert."""
        return 1.0

    async def infer(self, rgb: np.ndarray) -> dict[str, Any]:
        self.inference_started.set()
        if self.inference_blocked:
            await asyncio.Event().wait()
        await asyncio.sleep(self.infer_s)
        return {"prediction": "failure", "defect_score": 1.0} if self.failing else {"prediction": "success", "defect_score": 0.0}

    async def run_stage(self, index: int, rgb: np.ndarray) -> np.ndarray:
        """Reads a loose patch in the middle of every frame while ``failing``, and nothing otherwise."""
        self.stages.append(index)
        self.inference_started.set()
        if self.inference_blocked:
            await asyncio.Event().wait()
        await asyncio.sleep(self.infer_s)
        return detector_vector(self.model, index, self.failing)

    def detection_info(self) -> dict[str, Any]:
        downloads = {
            model: {
                "installed": model in self.installed,
                "download_bytes": 0 if model in self.installed else 1_000_000,
                "resumable": False,
                "required_bytes": 0 if model in self.installed else 2_000_000,
                "free_bytes": 3_000_000,
                "blocked": None,
                "estimated_fps": None,
            }
            for model in ("light-3.3", "standard-3.3", "heavy-3.3", "light", "standard")
        }
        return {"downloads": downloads, "benchmark_downloads": {"added_bytes": {}, "choices": []}, "benchmark": dict(self.benchmark_state)}

    async def install_model(self, model: str, progress: Callable[[float], None]) -> None:
        """Gets half way, then waits for ``install_finishes`` before it installs the model or raises ``install_error``."""
        self.installs.append(model)
        progress(0.5)
        await self.install_finishes.wait()
        if self.install_error:
            raise self.install_error
        self.installed.add(model)

    async def benchmark(self, camera_count: int, install: list[str], cameras: list[dict[str, Any]], progress: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
        """Runs until ``benchmark_finishes`` is set, then finds ``benchmark_candidates``."""
        self.benchmark_calls.append((camera_count, install, cameras))

        def report(**changes: Any) -> None:
            self.benchmark_state = {**self.benchmark_state, **changes}
            progress(dict(self.benchmark_state))

        report(status="running", run_id=f"run{len(self.benchmark_calls)}", camera_count=camera_count, progress=0.0)
        try:
            await self.benchmark_finishes.wait()
        except asyncio.CancelledError:
            report(status="cancelled")
            raise
        report(status="done", progress=1.0, candidates=self.benchmark_candidates, cameras=cameras)
        return dict(self.benchmark_state)

    def rescan_models(self) -> None:
        """Finds what is ``on_disk``."""
        if self.on_disk is not None:
            self.installed = set(self.on_disk)

    async def discover_cameras(self) -> list[dict[str, Any]]:
        return list(self.devices)

    async def open_camera(self, camera_id: str, source: dict[str, Any]) -> FakeSource:
        if source["kind"] == "device" and source["device_id"] not in [device["device_id"] for device in self.devices]:
            raise OSError(f"no device at {source['device_id']}")
        return FakeSource(float(source.get("fps", 15.0)))

    async def release_camera(self, camera_id: str, source: dict[str, Any]) -> None:
        self.released_cameras.append(camera_id)

    async def open_socket(self, url: str, arrived: Any, public_only: bool = False) -> "FakeSocket":
        socket = FakeSocket(url, arrived)
        socket.public_only = public_only
        self.sockets.append(socket)
        arrived("open", "")
        return socket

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
        if hasattr(data, "__aiter__"):
            data = b"".join([chunk async for chunk in data])
        self.http_calls.append((method, url))
        self.http_requests.append(
            {"method": method, "url": url, "headers": headers, "json": json, "data": data, "binary": binary,
             "timeout": timeout, "redirects": redirects, "max_bytes": max_bytes, "public_only": public_only}
        )
        hostname = urlparse(url).hostname or ""
        if url in self.responses:
            return self.responses[url]
        if hostname == "api.github.com":
            return 200, self.releases
        for service, reply in NOTIFIER_REPLIES.items():
            if service in url:
                return reply
        if hostname == "sentry.io" or hostname.endswith(".sentry.io"):
            return self.report_status, {}
        if method == "POST" and "/api/job" in url:
            self.action_started.set()
            await asyncio.sleep(self.action_delay_s)
        if self.reject_actions and method == "POST" and "/api/job" in url:
            raise RuntimeError("printer refused")
        if method == "POST" and ("/api/job" in url or "/api/printer/" in url):
            return 204, ""
        if method == "POST" and url.endswith("/api/files/local"):
            return 201, {"files": {}, "done": True, "effectiveSelect": True, "effectivePrint": True}
        return 200, {"state": self.device_status, "progress": {"completion": self.device_progress}, "job": {"file": {"name": self.device_job}}}

    async def encode_jpeg(self, rgb: np.ndarray) -> bytes | None:
        return b"\xff\xd8fake"

    async def decode_jpeg(self, data: bytes) -> np.ndarray | None:
        return np.zeros((48, 64, 3), dtype=np.uint8) if data.startswith(b"\xff\xd8") else None

    def load_state(self) -> dict[str, Any]:
        return self.state

    def save_state(self, state: dict[str, Any]) -> None:
        self.state = state
