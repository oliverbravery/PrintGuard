"""The Heavy model, which is downloaded into the data directory only when asked for."""

from __future__ import annotations

import asyncio
import errno
import gzip
import hashlib
import json
import logging
import os
import shutil
import threading
import zlib
from contextlib import asynccontextmanager, contextmanager, suppress
from pathlib import Path
from typing import Any, AsyncIterator, BinaryIO, Callable, Iterator

import httpx

from ..engine import logs
from ..engine.detector import HEAVY, MODELS

CHUNK_BYTES = 1024 * 1024
DOWNLOAD_TIMEOUT_S = 30.0
SPARE_BYTES = 64 * 1024 * 1024
"""Space an install leaves free, so the hub can still save its settings."""

CPU_INFO = Path("/proc/cpuinfo")

logger = logging.getLogger(__name__)


def _board() -> str:
    """Names the single-board computer this runs on, or nothing on other hardware."""
    if not CPU_INFO.is_file():
        return ""
    models = (line.partition(":")[2].strip() for line in CPU_INFO.read_text().splitlines() if line.startswith("Model\t"))
    return next(models, "")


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
    """Installs Heavy from its pinned release asset, a local feed or a file the user put there.

    A file counts as installed only once its SHA-256 matches the one in
    ``detector.MODELS``, and only while it stays the file that was checked.
    ``status`` answers from memory, so a file changed behind the hub's back is
    noticed by ``refresh``, ``rescan`` or ``install``. ``PRINTGUARD_MODEL_FEED``
    points downloads at a folder holding the release asset instead of GitHub.

    Args:
        model_dir: The folder of bundled models, holding ``catalogue.json``.
        data_dir: The hub's data directory, whose ``models`` folder keeps the download.
    """

    def __init__(self, model_dir: Path, data_dir: Path) -> None:
        entry = json.loads((model_dir / "catalogue.json").read_text())[HEAVY]
        self._download: dict[str, Any] = entry["download"]
        screen, weights = MODELS[HEAVY]["stages"]
        self._screen = {model_dir / pinned["file"]: pinned for pinned in screen["files"]}
        (self._weights_pin,) = weights["files"]
        self._weights = data_dir / "models" / self._weights_pin["file"]
        self._archive = self._weights.with_name(self._download["asset"])
        self._partial = self._weights.with_name(f"{self._download['asset']}.part")
        self._feed = os.environ.get("PRINTGUARD_MODEL_FEED")
        self._verified: dict[Path, tuple[int, int, int]] = {}
        self._busy = threading.Lock()
        board = _board()
        self._estimated_fps = next((fps for name, fps in entry["estimated_fps"].items() if board.startswith(name)), None)
        try:
            self._verify()
        except ValueError as exc:
            logger.warning("%s", exc)
        self.refresh()

    def status(self) -> dict[str, Any]:
        """Describes Heavy as it was when last looked at, without touching the disk.

        Returns:
            Whether it can run, the size of the download, the space an install
            still needs, the space free, why it can't be installed and the
            checks per second to expect, where hardware like this was measured.
        """
        return dict(self._status)

    def refresh(self) -> None:
        """Looks at the files and the free space again, without reading either model."""
        installed = all(map(self._is_verified, (self._weights, *self._screen)))
        required = 0 if installed else self._required_bytes()
        free = self._free_bytes()
        self._status = {
            "installed": installed,
            "download_bytes": self._download["bytes"],
            "required_bytes": required,
            "free_bytes": free,
            "blocked": None if installed else self._blocked(required, free),
            "estimated_fps": self._estimated_fps,
        }

    def rescan(self) -> None:
        """Checks the models on disk again and unpacks a release asset the user put beside them.

        Raises:
            ValueError: A file there isn't the one PrintGuard expects.
            RuntimeError: An install is running, or there's no space to unpack.
        """
        with self._exclusive():
            if self._archive.is_file() and not self._weights.is_file():
                self._require_space()
                self._unpack(threading.Event())
            self._verify()

    async def install(self, progress: Callable[[dict[str, Any]], None]) -> None:
        """Downloads, checks and unpacks Heavy, doing nothing if it's already installed.

        A download that is cancelled or cut off is kept, and the next install
        carries on from there.

        Args:
            progress: Called with the status and the fraction downloaded so far.

        Raises:
            ValueError: What was downloaded isn't the file PrintGuard expects.
            RuntimeError: There isn't enough space, the download was cut off,
                Standard's screen is missing or an install is already running.
        """
        with self._exclusive():
            try:
                await _until_stopped(self._verify)
            except ValueError as exc:
                logger.warning("%s, so it is being replaced", exc)
            self.refresh()
            if self._status["installed"]:
                return
            self._require_space()
            if not self._archive.is_file() or not await _until_stopped(lambda stop: matches(self._archive, self._download, stop)):
                await self._fetch(progress)
            await _until_stopped(self._unpack)

    @contextmanager
    def _exclusive(self) -> Iterator[None]:
        if not self._busy.acquire(blocking=False):
            raise RuntimeError("Heavy is already being installed")
        try:
            yield
        finally:
            try:
                self.refresh()
            finally:
                self._busy.release()

    @staticmethod
    def _signature(path: Path) -> tuple[int, int, int]:
        described = path.stat()
        return described.st_ino, described.st_size, described.st_mtime_ns

    def _is_verified(self, path: Path) -> bool:
        return path.is_file() and self._verified.get(path) == self._signature(path)

    def _verify(self, stop: threading.Event | None = None) -> None:
        """Hashes each model that has changed since it was last checked.

        Raises:
            ValueError: One of them isn't the file PrintGuard expects.
        """
        stop = stop or threading.Event()
        for path, pinned in {**self._screen, self._weights: self._weights_pin}.items():
            if not path.is_file() or self._is_verified(path):
                continue
            signature = self._signature(path)
            if matches(path, pinned, stop):
                self._verified[path] = signature
            elif not stop.is_set():
                raise ValueError(f"{path} isn't the model PrintGuard expects")

    def _downloaded_bytes(self) -> int:
        kept = self._archive if self._archive.is_file() else self._partial
        size = kept.stat().st_size if kept.is_file() else 0
        return size if size <= self._download["bytes"] else 0

    def _required_bytes(self) -> int:
        return self._download["bytes"] - self._downloaded_bytes() + self._weights_pin["bytes"] + SPARE_BYTES

    def _blocked(self, required: int, free: int) -> str | None:
        if not all(map(self._is_verified, self._screen)):
            return "Heavy needs the Standard model, which is missing or damaged"
        if free < required:
            return f"Heavy needs {required / 1e6:.0f} MB of free space and there is {free / 1e6:.0f} MB"
        return None

    def _free_bytes(self) -> int:
        self._weights.parent.mkdir(parents=True, exist_ok=True)
        return shutil.disk_usage(self._weights.parent).free

    def _require_space(self) -> None:
        if blocked := self._blocked(self._required_bytes(), self._free_bytes()):
            raise RuntimeError(blocked)

    @asynccontextmanager
    async def _source(self, offset: int) -> AsyncIterator[tuple[int, AsyncIterator[bytes]]]:
        """Opens the release asset part way through.

        Args:
            offset: The bytes already downloaded.

        Yields:
            Where the bytes begin, which is 0 if the server ignored the offset, and the bytes.
        """
        if self._feed:
            with (Path(self._feed) / self._download["asset"]).open("rb") as handle:
                handle.seek(offset)
                yield offset, _read_chunks(handle)
            return
        headers = {"Accept-Encoding": "identity"} | ({"Range": f"bytes={offset}-"} if offset else {})
        async with (
            httpx.AsyncClient(follow_redirects=True, timeout=DOWNLOAD_TIMEOUT_S) as client,
            client.stream("GET", self._download["url"], headers=headers) as response,
        ):
            response.raise_for_status()
            yield offset if response.status_code == httpx.codes.PARTIAL_CONTENT else 0, response.aiter_raw(CHUNK_BYTES)

    async def _fetch(self, progress: Callable[[dict[str, Any]], None]) -> None:
        """Downloads the release asset, moving it into place once it matches the catalogue."""
        total = self._download["bytes"]
        offset = self._partial.stat().st_size if self._partial.is_file() else 0
        if offset > total:
            offset = 0
        try:
            if offset < total:
                async with self._source(offset) as (received, chunks):
                    reported = received / total
                    progress({"status": "downloading", "progress": reported})
                    with self._partial.open("ab" if received else "wb") as handle:
                        async for chunk in chunks:
                            received += len(chunk)
                            if received > total:
                                break
                            await asyncio.to_thread(handle.write, chunk)
                            if received == total or received / total - reported >= 0.01:
                                reported = received / total
                                progress({"status": "downloading", "progress": reported})
                if received < total:
                    raise RuntimeError("Heavy's download was cut off. Start it again to carry on from there")
        except httpx.HTTPError as exc:
            raise RuntimeError(f"Heavy couldn't be downloaded ({logs.describe(exc)}). Start it again to carry on from there") from exc
        except OSError as exc:
            if exc.errno != errno.ENOSPC:
                raise
            self._partial.unlink(missing_ok=True)
            raise RuntimeError("The disk filled up while Heavy was downloading") from exc
        if not await _until_stopped(lambda stop: matches(self._partial, self._download, stop)):
            self._partial.unlink()
            raise ValueError("Heavy's download was damaged, so it was deleted. Start it again")
        self._partial.replace(self._archive)

    def _unpack(self, stop: threading.Event) -> None:
        """Unpacks the release asset and moves the model into place once its hash matches.

        It is synced before the rename, or a power cut can leave the model's
        name on a file with nothing in it.

        Args:
            stop: Set to give up, which leaves the asset to unpack next time.

        Raises:
            ValueError: It doesn't hold the model PrintGuard expects.
            RuntimeError: The disk filled up.
        """
        unpacked = self._weights.with_name(f"{self._weights.name}.tmp")
        digest = hashlib.sha256()
        size = 0
        try:
            with gzip.open(self._archive, "rb") as packed, unpacked.open("wb") as handle:
                while size <= self._weights_pin["bytes"] and (chunk := packed.read(CHUNK_BYTES)):
                    if stop.is_set():
                        return
                    handle.write(chunk)
                    digest.update(chunk)
                    size += len(chunk)
                handle.flush()
                os.fsync(handle.fileno())
            if digest.hexdigest() != self._weights_pin["sha256"]:
                raise ValueError(f"{self._archive} doesn't hold the model PrintGuard expects")
            unpacked.replace(self._weights)
            self._verified[self._weights] = self._signature(self._weights)
            self._archive.unlink()
        except (gzip.BadGzipFile, EOFError, zlib.error) as exc:
            raise ValueError(f"{self._archive} is damaged") from exc
        except OSError as exc:
            if exc.errno != errno.ENOSPC:
                raise
            raise RuntimeError("The disk filled up while Heavy was being unpacked") from exc
        finally:
            unpacked.unlink(missing_ok=True)
