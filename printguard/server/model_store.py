"""Downloads and verifies detection models on request."""

from __future__ import annotations

import asyncio
import errno
import hashlib
import itertools
import logging
import os
import re
import shutil
import threading
from contextlib import asynccontextmanager, contextmanager, suppress
from pathlib import Path
from typing import Any, AsyncIterator, BinaryIO, Callable, Iterable, Iterator

import httpx

from ..engine import logs
from ..engine.detector import HEAVY, MODELS, STANDARD

RELEASE_URL = "https://github.com/oliverbravery/PrintGuard/releases/download/models-3.3"
PREVIOUS_FILES: dict[str, list[dict[str, Any]]] = {
    "light": [
        {"file": "light/metadata.json", "bytes": 745, "sha256": "5b485cada7ee37d6a97895d48c1924a705437943948f8d3af1481722304346e4"},
        {"file": "light/model.onnx", "bytes": 9954360, "sha256": "068811f1e929406669c514fe4793c54f816ba6eaafb3f082185d463bab893a42"},
        {"file": "light/model.tflite", "bytes": 10061200, "sha256": "52a5c726d47a07e57e3d8baf9bd29cbe901e74dbbdcefa5aa2e376dc093a6ef7"},
    ],
    "standard": [
        {"file": "standard/metadata.json", "bytes": 1002, "sha256": "53370a830a77b81428b9da54c11f46508421f2f4fd61855bb347167cf22ed7f6"},
        {"file": "standard/model.onnx", "bytes": 20779219, "sha256": "6a6c64c4179fdb6c4a9d451ccefceed09925554c3571368786b8fa5cfa30817b"},
        {"file": "standard/model.tflite", "bytes": 25426256, "sha256": "8327f7f187e915d57cafe2622f5abe887f009fe2fe3fe7b202ede82e89ca5644"},
        {"file": "standard/screen.onnx", "bytes": 9959841, "sha256": "7386a1cc9d506a7e2d37a6dddc1a50a95aa0d2cb947f1701ff35461d105367b2"},
        {"file": "standard/screen.tflite", "bytes": 10078116, "sha256": "462bfb0e3bdca6781253696724d51409c640430b3c0c089f85a2c6e4871243be"},
        {"file": "standard/verify.onnx", "bytes": 20779219, "sha256": "794155073c7229f656cb9875f3f556f58f3ae4a290f9e5cee7504808ecc153a3"},
        {"file": "standard/verify.tflite", "bytes": 25426256, "sha256": "c47a39e2e14f6b9444dbd58fe3221d65fa84c37ae3e4c1028f2d822d51ebeaf7"},
    ],
}
"""File sizes and SHA-256 hashes from the 3.2 release."""

ESTIMATED_FPS = {"Raspberry Pi 5": {HEAVY: 1.1}}
"""Measured checks per second with one camera on each board."""

CHUNK_BYTES = 1024 * 1024
DOWNLOAD_TIMEOUT_S = 30.0
PROGRESS_STEP = 0.01
SPARE_BYTES = 64 * 1024 * 1024
"""Space an install leaves free, so the hub can still save its settings."""

CPU_INFO = Path("/proc/cpuinfo")
CONTENT_RANGE = re.compile(r"bytes (\d+)-(\d+)/(\d+|\*)", re.IGNORECASE)

logger = logging.getLogger(__name__)


def _board() -> str:
    """Names the single-board computer this runs on, or nothing on other hardware."""
    if not CPU_INFO.is_file():
        return ""
    models = (line.partition(":")[2].strip() for line in CPU_INFO.read_text().splitlines() if line.startswith("Model\t"))
    return next(models, "")


def model_files(model: str) -> list[dict[str, Any]]:
    """Lists the files needed to run a model, including shared stages.

    Args:
        model: One of the 3.3 detectors or a 3.2 model.

    Returns:
        Each file's path under the models folder with its size and SHA-256.
    """
    if model in PREVIOUS_FILES:
        return PREVIOUS_FILES[model]
    return [pinned for stage in MODELS[model]["stages"] for pinned in stage["files"]]


def inventory() -> dict[str, dict[str, Any]]:
    """Indexes the model files by path, counting shared files once."""
    return {pinned["file"]: pinned for model in (*MODELS, *PREVIOUS_FILES) for pinned in model_files(model)}


def asset_name(file: str) -> str:
    """Converts a model path to its filename on GitHub Releases."""
    return file.replace("/", "-")


async def _read_chunks(handle: BinaryIO) -> AsyncIterator[bytes]:
    while chunk := await asyncio.to_thread(handle.read, CHUNK_BYTES):
        yield chunk


def matches(path: Path, pinned: dict[str, Any], stop: threading.Event | None = None) -> bool:
    """Says whether a file is the pinned one.

    Args:
        path: The file to read.
        pinned: The ``bytes`` and ``sha256`` it should have.
        stop: Set to give up early, which returns False.

    Returns:
        Whether the size and hash both match.
    """
    stop = stop or threading.Event()
    if path.stat().st_size != pinned["bytes"]:
        return False
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while not stop.is_set() and (chunk := handle.read(CHUNK_BYTES)):
            digest.update(chunk)
    return digest.hexdigest() == pinned["sha256"]


def _response_start(response: httpx.Response, offset: int, total: int) -> int:
    """Finds where a download's bytes belong in the file, before any of it is overwritten.

    Args:
        response: The reply, with its body still unread.
        offset: The offset asked for.
        total: The size of the whole file.

    Returns:
        ``offset``, or 0 if the server sent the whole file.

    Raises:
        httpx.HTTPError: The reply is an error, a web page or the wrong part of the file.
    """
    response.raise_for_status()
    start = end = 0
    if response.status_code == httpx.codes.OK:
        end = total
    elif response.status_code == httpx.codes.PARTIAL_CONTENT:
        part = CONTENT_RANGE.fullmatch(response.headers.get("Content-Range", f"bytes {offset}-{total - 1}/{total}"))
        if part and int(part[1]) == offset and part[3] in ("*", str(total)):
            start, end = offset, int(part[2]) + 1
    length = str(end - start)
    if not start < end <= total or "html" in response.headers.get("Content-Type", "").lower() or response.headers.get("Content-Length", length) != length:
        raise httpx.RemoteProtocolError("The server didn't send the model file")
    return start


async def _until_stopped(work: Callable[[threading.Event], Any]) -> Any:
    """Runs work on a thread and, however often it's cancelled, waits for the thread to stop.

    Args:
        work: Called with the event that is set once it should give up.

    Returns:
        What the work returned.
    """
    stop = threading.Event()
    working = asyncio.get_running_loop().run_in_executor(None, work, stop)
    try:
        return await asyncio.shield(working)
    except asyncio.CancelledError:
        stop.set()
        while not working.done():
            with suppress(asyncio.CancelledError):
                await asyncio.wait([working])
        raise


class ModelStore:
    """Installs models from GitHub Releases or a local folder.

    A file counts as installed only once its SHA-256 matches its pin, and only
    while it stays the file that was checked. ``status`` answers from memory,
    so a file changed behind the hub's back is noticed by ``refresh``,
    ``rescan`` or ``install``. ``PRINTGUARD_MODEL_FEED`` points downloads at a
    folder holding the release assets instead of GitHub.

    Args:
        data_dir: The hub's data directory.
    """

    def __init__(self, data_dir: Path) -> None:
        self._root = data_dir / "models"
        self._inventory = inventory()
        self._feed = os.environ.get("PRINTGUARD_MODEL_FEED")
        self._verified: dict[Path, tuple[int, int, int]] = {}
        self._busy = threading.Lock()
        board = _board()
        self._estimated_fps = next((rates for name, rates in ESTIMATED_FPS.items() if board.startswith(name)), {})
        self.damage_at_start = self._verify()
        """Names the files that failed the first check, or None if none did."""
        self.refresh()

    def status(self) -> dict[str, dict[str, Any]]:
        """Returns the cached download status for each model.

        Returns:
            Availability, remaining bytes and free space for each model,
            with a speed estimate on hardware I've tested.
        """
        return {model: dict(described) for model, described in self._status.items()}

    def benchmark_downloads(self) -> dict[str, Any]:
        """Returns download sizes for the benchmark picker.

        Returns:
            Extra bytes per model and total space for each selection. The
            benchmark counts the shared files towards Standard.
        """
        return self._benchmark_downloads

    def fits(self, models: Iterable[str]) -> bool:
        """Checks whether the requested models fit in the available space.

        Args:
            models: IDs selected for download.

        Returns:
            Whether the last space check allows the full download."""
        return self._size(models)[1] <= self._free

    def installed(self, model: str) -> bool:
        """Whether all the model's files passed the last check."""
        return self._status[model]["installed"]

    def refresh(self) -> None:
        """Refreshes file sizes and free space without hashing the weights again."""
        self._free = self._free_bytes()
        self._status = {model: self._describe(model) for model in (*MODELS, *PREVIOUS_FILES)}
        self._benchmark_downloads = self._describe_benchmark()

    def rescan(self) -> None:
        """Verifies new or changed files in the model folder.

        Raises:
            ValueError: A file failed verification.
            RuntimeError: An install is running.
        """
        with self._exclusive():
            if damage := self._verify():
                raise ValueError(damage)

    async def install(self, model: str, progress: Callable[[float], None]) -> None:
        """Downloads the files a model still needs, doing nothing if it's already installed.

        A download that is cancelled or cut off is kept, and the next install
        carries on from there. A damaged file is replaced.

        Args:
            model: The model to install.
            progress: Called with the fraction downloaded so far.

        Raises:
            ValueError: What was downloaded isn't the file PrintGuard expects.
            RuntimeError: There isn't enough space, the download was cut off
                or an install is already running.
        """
        with self._exclusive():
            await _until_stopped(self._verify)
            self.refresh()
            if self.installed(model):
                return
            if blocked := self._status[model]["blocked"]:
                raise RuntimeError(blocked)
            missing = self._missing([model])
            total = sum(pinned["bytes"] for pinned in missing)
            finished, reported = 0, -1.0

            def report(received: int) -> None:
                nonlocal reported
                fraction = (finished + received) / total
                if fraction == 1 or fraction - reported >= PROGRESS_STEP:
                    reported = fraction
                    progress(fraction)

            for pinned in missing:
                await self._fetch(pinned, report)
                finished += pinned["bytes"]

    @contextmanager
    def _exclusive(self) -> Iterator[None]:
        if not self._busy.acquire(blocking=False):
            raise RuntimeError("A model is already being installed")
        try:
            yield
        finally:
            try:
                self.refresh()
            finally:
                self._busy.release()

    @staticmethod
    def _signature(path: Path) -> tuple[int, int, int]:
        """Identifies a file's contents, raising OSError if it's missing or can't be opened."""
        with path.open("rb") as handle:
            described = os.fstat(handle.fileno())
        return described.st_ino, described.st_size, described.st_mtime_ns

    def _is_verified(self, file: str) -> bool:
        path = self._root / file
        with suppress(OSError):
            return path in self._verified and self._verified[path] == self._signature(path)
        return False

    def _verify(self, stop: threading.Event | None = None) -> str | None:
        """Hashes each file that has changed since it was last checked.

        Returns:
            A message naming the files that can't be read or aren't the ones
            PrintGuard expects, or None. Missing files aren't named.
        """
        stop = stop or threading.Event()
        damaged = []
        for file, pinned in self._inventory.items():
            path = self._root / file
            if stop.is_set() or self._is_verified(file):
                continue
            try:
                signature = self._signature(path)
                if matches(path, pinned, stop):
                    self._verified[path] = signature
                    continue
            except (FileNotFoundError, NotADirectoryError):
                continue
            except OSError as exc:
                logger.warning("%s could not be read: %s", file, logs.describe(exc))
            damaged.append(file)
        return f"These model files are damaged or from another version: {', '.join(damaged)}" if damaged else None

    def _missing(self, models: Iterable[str]) -> list[dict[str, Any]]:
        """Lists the files these models still need, with one they share listed once."""
        needed = {pinned["file"]: pinned for model in models for pinned in model_files(model)}
        return [pinned for file, pinned in needed.items() if not self._is_verified(file)]

    def _partial(self, file: str) -> Path:
        path = self._root / file
        return path.with_name(f"{path.name}.part")

    def _received(self, pinned: dict[str, Any]) -> int:
        """Returns the resume offset, ignoring partial files that are oversized or can't be opened."""
        try:
            _, size, _ = self._signature(self._partial(pinned["file"]))
        except OSError:
            return 0
        return size if size <= pinned["bytes"] else 0

    def _size(self, models: Iterable[str]) -> tuple[int, int]:
        """Returns the remaining download size and the space needed to install it."""
        missing = self._missing(models)
        remaining = sum(pinned["bytes"] - self._received(pinned) for pinned in missing)
        return remaining, remaining + SPARE_BYTES if missing else 0

    def _describe_benchmark(self) -> dict[str, Any]:
        missing = [model for model in MODELS if not self.installed(model)]

        def added(model: str) -> int:
            return self._size([STANDARD, HEAVY])[0] - self._size([STANDARD])[0] if model == HEAVY else self._size([model])[0]

        def described(models: tuple[str, ...]) -> dict[str, Any]:
            remaining, required = self._size(models)
            return {"models": list(models), "download_bytes": remaining, "required_bytes": required, "fits": required <= self._free}

        choices = itertools.chain.from_iterable(itertools.combinations(missing, count) for count in range(1, len(missing) + 1))
        return {
            "added_bytes": {model: added(model) for model in missing},
            "choices": [described(models) for models in choices if HEAVY not in models or STANDARD in models or self.installed(STANDARD)],
        }

    def _describe(self, model: str) -> dict[str, Any]:
        missing = self._missing([model])
        remaining, required = self._size([model])
        free = self._free
        return {
            "installed": not missing,
            "download_bytes": remaining,
            "resumable": any(map(self._received, missing)),
            "required_bytes": required,
            "free_bytes": free,
            "blocked": f"This model needs {required / 1e6:.0f} MB of free space. You have {free / 1e6:.0f} MB" if free < required else None,
            "estimated_fps": self._estimated_fps.get(model),
        }

    def _free_bytes(self) -> int:
        self._root.mkdir(parents=True, exist_ok=True)
        return shutil.disk_usage(self._root).free

    @asynccontextmanager
    async def _source(self, pinned: dict[str, Any], offset: int) -> AsyncIterator[tuple[int, AsyncIterator[bytes]]]:
        """Opens a file's release asset part way through.

        Args:
            pinned: The file, with its size.
            offset: The bytes already downloaded.

        Yields:
            Where the bytes begin, which is 0 if the server ignored the offset, and the bytes.
        """
        asset = asset_name(pinned["file"])
        if self._feed:
            with (Path(self._feed) / asset).open("rb") as handle:
                handle.seek(offset)
                yield offset, _read_chunks(handle)
            return
        headers = {"Accept-Encoding": "identity"} | ({"Range": f"bytes={offset}-"} if offset else {})
        async with (
            httpx.AsyncClient(follow_redirects=True, timeout=DOWNLOAD_TIMEOUT_S) as client,
            client.stream("GET", f"{RELEASE_URL}/{asset}", headers=headers) as response,
        ):
            yield _response_start(response, offset, pinned["bytes"]), response.aiter_raw(CHUNK_BYTES)

    async def _fetch(self, pinned: dict[str, Any], progress: Callable[[int], None]) -> None:
        """Downloads one file, moving it into place once it's checked and synced.

        Sync before renaming so a power cut can't leave an empty model file.

        Args:
            pinned: The file, with its size and hash.
            progress: Called with the bytes received so far.
        """
        total = pinned["bytes"]
        partial = self._partial(pinned["file"])
        partial.parent.mkdir(exist_ok=True)
        offset = self._received(pinned)
        try:
            if offset < total:
                async with self._source(pinned, offset) as (received, chunks):
                    progress(received)
                    if not received:
                        # One that can't be opened can still be deleted.
                        partial.unlink(missing_ok=True)
                    with partial.open("ab") as handle:
                        async for chunk in chunks:
                            received += len(chunk)
                            if received > total:
                                break
                            await asyncio.to_thread(handle.write, chunk)
                            progress(received)
                if received < total:
                    raise RuntimeError("The connection was cut off. Resume the download to try again.")
        except httpx.HTTPError as exc:
            raise RuntimeError(f"{logs.describe(exc)}. Try again to resume the download.") from exc
        except OSError as exc:
            if exc.errno != errno.ENOSPC:
                raise
            partial.unlink(missing_ok=True)
            raise RuntimeError("The disk filled up. Free some space and try again.") from exc
        try:
            intact = await _until_stopped(lambda stop: matches(partial, pinned, stop))
        except OSError as exc:
            logger.warning("%s could not be read: %s", partial.name, logs.describe(exc))
            intact = False
        if not intact:
            partial.unlink(missing_ok=True)
            raise ValueError("The file was damaged. Download it again.")
        await _until_stopped(lambda _: self._place(partial, self._root / pinned["file"]))

    def _place(self, partial: Path, path: Path) -> None:
        with partial.open("rb+") as handle:
            os.fsync(handle.fileno())
        partial.replace(path)
        self._verified[path] = self._signature(path)
