"""The Heavy model's download: a local feed, a simulated release asset, resuming, bad files, space and folder drops."""

from __future__ import annotations

import asyncio
import errno
import gzip
import importlib.util
import json
import os
import shutil
from functools import partial
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from printguard.engine.detector import MODELS
from printguard.server import model_store
from printguard.server.model_store import ModelStore

REPO = Path(__file__).resolve().parent.parent
WEIGHTS = os.urandom(300_000)
SCREEN = b"standard's screen"

_spec = importlib.util.spec_from_file_location("package_models", REPO / "scripts" / "package_models.py")
package_models = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(package_models)


class Release:
    """A simulated GitHub release: the pinned URL redirects to storage that honours ranges."""

    def __init__(self, asset: bytes) -> None:
        self.asset = asset
        self.requests: list[httpx.Request] = []
        self.ranges = True
        self.cut_after: int | None = None
        self.stall = False
        self.status = 200

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.host == "github.com":
            return httpx.Response(302, headers={"Location": "https://storage.test/asset"})
        if self.status != 200:
            return httpx.Response(self.status)
        start = int(request.headers["Range"].removeprefix("bytes=").removesuffix("-")) if self.ranges and "Range" in request.headers else 0
        return httpx.Response(206 if start else 200, stream=Body(self, self.asset[start:]))


class Body(httpx.AsyncByteStream):
    """An asset's bytes, which can break off or stall part way."""

    def __init__(self, release: Release, data: bytes) -> None:
        self._release = release
        self._data = data

    async def __aiter__(self):
        cut = self._release.cut_after
        for start in range(0, len(self._data) if cut is None else cut, 10_000):
            yield self._data[start : start + 10_000]
        if self._release.stall:
            await asyncio.Event().wait()
        if cut is not None:
            raise httpx.ReadError("connection reset")


class Hub:
    """A hub's folders with a packaged Heavy to install."""

    def __init__(self, root: Path) -> None:
        self.models = root / "models"
        self.data = root / "data"
        self.feed = root / "feed"
        exports = root / "exports"
        for folder in (exports, self.models / "standard-3.3", self.data):
            folder.mkdir(parents=True)
        (exports / "d2dense8.onnx").write_bytes(WEIGHTS)
        (exports / "check.onnx").write_bytes(SCREEN)
        (self.models / "standard-3.3" / "check.onnx").write_bytes(SCREEN)
        self.catalogue = package_models.package(exports, self.feed, self.models / "catalogue.json")["heavy-3.3"]
        self.asset = self.feed / self.catalogue["download"]["asset"]
        self.folder = self.data / "models" / "heavy-3.3"
        self.weights = self.folder / "d2dense8.onnx"
        self.partial = self.folder / f"{self.asset.name}.part"
        self.progress: list[dict] = []

    def store(self) -> ModelStore:
        return ModelStore(self.models, self.data)

    async def install(self, store: ModelStore) -> None:
        await store.install(self.progress.append)


@pytest.fixture
def hub(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Hub:
    monkeypatch.delenv("PRINTGUARD_MODEL_FEED", raising=False)
    monkeypatch.setattr(model_store, "CPU_INFO", tmp_path / "cpuinfo")
    monkeypatch.setattr(model_store, "CHUNK_BYTES", 10_000)
    return Hub(tmp_path)


@pytest.fixture
def release(hub: Hub, monkeypatch: pytest.MonkeyPatch) -> Release:
    simulated = Release(hub.asset.read_bytes())
    monkeypatch.setattr(httpx, "AsyncClient", partial(httpx.AsyncClient, transport=httpx.MockTransport(simulated)))
    return simulated


@pytest.fixture
def local_feed(hub: Hub, release: Release, monkeypatch: pytest.MonkeyPatch) -> Release:
    monkeypatch.setenv("PRINTGUARD_MODEL_FEED", str(hub.feed))
    return release


def _free(monkeypatch: pytest.MonkeyPatch, free: int) -> None:
    monkeypatch.setattr(shutil, "disk_usage", lambda path: SimpleNamespace(free=free))


async def test_installs_from_a_local_feed_without_a_request(hub: Hub, local_feed: Release) -> None:
    store = hub.store()
    assert store.status()["installed"] is False
    await hub.install(store)
    assert hub.weights.read_bytes() == WEIGHTS
    assert [path.name for path in hub.folder.iterdir()] == ["d2dense8.onnx"]
    status = store.status()
    assert (status["installed"], status["required_bytes"], status["blocked"]) == (True, 0, None)
    assert local_feed.requests == []


async def test_installs_from_the_pinned_release_asset(hub: Hub, release: Release) -> None:
    store = hub.store()
    await hub.install(store)
    assert store.status()["installed"] is True
    assert str(release.requests[0].url) == hub.catalogue["download"]["url"]
    assert "Range" not in release.requests[0].headers
    fractions = [event["progress"] for event in hub.progress]
    assert {event["status"] for event in hub.progress} == {"downloading"}
    assert fractions == sorted(fractions) and fractions[0] == 0 and fractions[-1] == 1


async def test_installed_model_is_reused_offline(hub: Hub, release: Release) -> None:
    await hub.install(hub.store())
    release.requests.clear()
    restarted = hub.store()
    assert restarted.status()["installed"] is True
    await hub.install(restarted)
    assert release.requests == []


async def test_offline_download_says_so_and_leaves_nothing_installed(hub: Hub, monkeypatch: pytest.MonkeyPatch) -> None:
    def offline(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route to host")

    monkeypatch.setattr(httpx, "AsyncClient", partial(httpx.AsyncClient, transport=httpx.MockTransport(offline)))
    store = hub.store()
    with pytest.raises(RuntimeError, match="no route to host"):
        await hub.install(store)
    assert store.status()["installed"] is False


async def test_missing_release_asset_is_reported(hub: Hub, release: Release) -> None:
    release.status = 404
    with pytest.raises(RuntimeError, match="404"):
        await hub.install(hub.store())


@pytest.mark.parametrize("ranges", [True, False])
async def test_cut_off_download_carries_on_after_a_restart(hub: Hub, release: Release, ranges: bool) -> None:
    release.cut_after = 100_000
    store = hub.store()
    before = store.status()["required_bytes"]
    with pytest.raises(RuntimeError, match="connection reset"):
        await hub.install(store)
    assert hub.partial.stat().st_size == 100_000
    assert store.status()["required_bytes"] == before - 100_000
    release.cut_after, release.ranges = None, ranges
    hub.progress.clear()
    restarted = hub.store()
    await hub.install(restarted)
    assert release.requests[-1].headers["Range"] == "bytes=100000-"
    assert (hub.progress[0]["progress"] > 0) is ranges
    assert restarted.status()["installed"] is True


async def test_download_that_ends_early_without_an_error_is_kept(hub: Hub, release: Release) -> None:
    whole = release.asset
    release.asset = whole[:50_000]
    with pytest.raises(RuntimeError, match="cut off"):
        await hub.install(hub.store())
    release.asset = whole
    store = hub.store()
    await hub.install(store)
    assert store.status()["installed"] is True


async def test_local_feed_resumes_a_partial_download(hub: Hub, local_feed: Release) -> None:
    store = hub.store()
    hub.partial.write_bytes(hub.asset.read_bytes()[:120_000])
    await hub.install(store)
    assert hub.progress[0]["progress"] == pytest.approx(120_000 / hub.asset.stat().st_size)
    assert store.status()["installed"] is True


async def test_cancelled_download_is_kept_and_resumed(hub: Hub, release: Release) -> None:
    release.cut_after, release.stall = 100_000, True
    store = hub.store()
    installing = asyncio.create_task(hub.install(store))
    async with asyncio.timeout(10):
        while not hub.progress or hub.progress[-1]["progress"] < 100_000 / len(release.asset):
            await asyncio.sleep(0.01)
    with pytest.raises(RuntimeError, match="already"):
        await hub.install(store)
    with pytest.raises(RuntimeError, match="already"):
        store.rescan()
    installing.cancel()
    with pytest.raises(asyncio.CancelledError):
        await installing
    assert hub.partial.stat().st_size == 100_000
    release.cut_after, release.stall = None, False
    await hub.install(store)
    assert store.status()["installed"] is True


async def test_cancelled_unpack_stops_its_thread_and_keeps_the_download(
    hub: Hub, local_feed: Release, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = hub.store()
    monkeypatch.setattr(model_store, "CHUNK_BYTES", 1_000)
    unpacking = asyncio.Event()
    loop = asyncio.get_running_loop()
    unpack = store._unpack

    def held(stop) -> None:
        loop.call_soon_threadsafe(unpacking.set)
        stop.wait(10)
        unpack(stop)

    monkeypatch.setattr(store, "_unpack", held)
    installing = asyncio.create_task(hub.install(store))
    await asyncio.wait_for(unpacking.wait(), 10)
    installing.cancel()
    with pytest.raises(asyncio.CancelledError):
        await installing
    assert [path.name for path in hub.folder.iterdir()] == [hub.asset.name]
    monkeypatch.undo()
    hub.asset.unlink()
    await hub.install(store)
    assert store.status()["installed"] is True


async def test_damaged_download_is_deleted_and_never_installed(hub: Hub, release: Release) -> None:
    whole = release.asset
    release.asset = whole[:-1] + bytes([whole[-1] ^ 1])
    store = hub.store()
    with pytest.raises(ValueError, match="damaged"):
        await hub.install(store)
    assert list(hub.folder.iterdir()) == []
    assert store.status()["installed"] is False
    release.asset = whole
    await hub.install(store)
    assert store.status()["installed"] is True


async def test_oversized_download_is_refused(hub: Hub, release: Release) -> None:
    release.asset += b"x" * 50_000
    with pytest.raises(ValueError, match="damaged"):
        await hub.install(hub.store())
    assert list(hub.folder.iterdir()) == []


async def test_archive_holding_another_model_is_refused(hub: Hub, local_feed: Release) -> None:
    hub.asset.write_bytes(gzip.compress(b"another model"))
    entry = {**hub.catalogue, "download": {**hub.catalogue["download"], **package_models.pin(hub.asset)}}
    (hub.models / "catalogue.json").write_text(json.dumps({"heavy-3.3": entry}))
    store = hub.store()
    with pytest.raises(ValueError, match="doesn't hold the model"):
        await hub.install(store)
    assert not hub.weights.exists()
    assert store.status()["installed"] is False


async def test_low_space_blocks_before_anything_is_requested(hub: Hub, release: Release, monkeypatch: pytest.MonkeyPatch) -> None:
    store = hub.store()
    needed = store.status()["required_bytes"]
    assert needed == hub.asset.stat().st_size + len(WEIGHTS) + model_store.SPARE_BYTES
    _free(monkeypatch, needed - 1)
    assert "free space" in store.status()["blocked"]
    with pytest.raises(RuntimeError, match="free space"):
        await hub.install(store)
    assert release.requests == []
    _free(monkeypatch, needed)
    assert store.status()["blocked"] is None


async def test_disk_filling_during_a_download_gives_the_space_back(hub: Hub, release: Release, monkeypatch: pytest.MonkeyPatch) -> None:
    store = hub.store()
    to_thread = asyncio.to_thread

    async def full(work, *args):
        if getattr(work, "__name__", "") == "write":
            raise OSError(errno.ENOSPC, "No space left on device")
        return await to_thread(work, *args)

    monkeypatch.setattr(asyncio, "to_thread", full)
    with pytest.raises(RuntimeError, match="disk filled up"):
        await hub.install(store)
    assert list(hub.folder.iterdir()) == []


async def test_disk_filling_during_unpacking_keeps_the_download(hub: Hub, local_feed: Release, monkeypatch: pytest.MonkeyPatch) -> None:
    store = hub.store()

    def full(descriptor: int) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    with monkeypatch.context() as patched:
        patched.setattr(os, "fsync", full)
        with pytest.raises(RuntimeError, match="disk filled up"):
            await hub.install(store)
    assert [path.name for path in hub.folder.iterdir()] == [hub.asset.name]
    hub.asset.unlink()
    await hub.install(store)
    assert store.status()["installed"] is True


@pytest.mark.parametrize("packed", [False, True])
def test_rescan_picks_up_a_file_put_in_the_folder(hub: Hub, release: Release, packed: bool) -> None:
    store = hub.store()
    dropped = hub.folder / hub.asset.name if packed else hub.weights
    dropped.write_bytes(hub.asset.read_bytes() if packed else WEIGHTS)
    assert store.status()["installed"] is False
    store.rescan()
    assert store.status()["installed"] is True
    assert hub.weights.read_bytes() == WEIGHTS
    assert release.requests == []


@pytest.mark.parametrize("content", [b"wrong size", bytes(len(WEIGHTS))])
async def test_wrong_file_is_refused_until_an_install_replaces_it(hub: Hub, local_feed: Release, content: bytes) -> None:
    hub.weights.parent.mkdir(parents=True)
    hub.weights.write_bytes(content)
    store = hub.store()
    assert store.status()["installed"] is False
    with pytest.raises(ValueError, match="isn't the model"):
        store.rescan()
    assert hub.weights.read_bytes() == content
    await hub.install(store)
    assert hub.weights.read_bytes() == WEIGHTS
    assert store.status()["installed"] is True


def test_damaged_dropped_archive_is_refused_and_left_alone(hub: Hub, release: Release) -> None:
    store = hub.store()
    dropped = hub.folder / hub.asset.name
    dropped.write_bytes(hub.asset.read_bytes()[:1000])
    with pytest.raises(ValueError, match="is damaged"):
        store.rescan()
    assert [path.name for path in hub.folder.iterdir()] == [dropped.name]


async def test_damaged_dropped_archive_is_downloaded_again(hub: Hub, release: Release) -> None:
    store = hub.store()
    (hub.folder / hub.asset.name).write_bytes(b"not the asset")
    await hub.install(store)
    assert store.status()["installed"] is True


async def test_model_changed_or_removed_after_checking_is_not_installed(hub: Hub, local_feed: Release) -> None:
    store = hub.store()
    await hub.install(store)
    hub.weights.write_bytes(bytes(len(WEIGHTS)))
    assert store.status()["installed"] is False
    hub.weights.unlink()
    assert store.status()["installed"] is False


async def test_missing_standard_screen_blocks_heavy(hub: Hub, release: Release) -> None:
    (hub.models / "standard-3.3" / "check.onnx").unlink()
    store = hub.store()
    assert "Standard" in store.status()["blocked"]
    with pytest.raises(RuntimeError, match="Standard"):
        await hub.install(store)
    assert release.requests == []


@pytest.mark.parametrize(
    ("cpuinfo", "expected"),
    [
        ("processor\t: 0\nModel\t\t: Raspberry Pi 5 Model B Rev 1.0\n", package_models.PI_5_CHECKS_PER_S),
        ("processor\t: 0\nModel\t\t: Raspberry Pi 4 Model B Rev 1.4\n", None),
        ("processor\t: 0\nmodel name\t: Intel(R) N100\n", None),
    ],
)
def test_speed_is_only_estimated_on_a_pi_5(hub: Hub, cpuinfo: str, expected: float | None) -> None:
    model_store.CPU_INFO.write_text(cpuinfo)
    assert hub.store().status()["estimated_fps"] == expected


def test_packaging_is_reproducible(hub: Hub, tmp_path: Path) -> None:
    again = package_models.package(tmp_path / "exports", tmp_path / "again", tmp_path / "again.json")
    assert again["heavy-3.3"] == hub.catalogue
    assert (tmp_path / "again" / hub.asset.name).read_bytes() == hub.asset.read_bytes()


def test_shipped_catalogue_pins_the_files_the_detector_runs() -> None:
    entry = json.loads((REPO / "models" / "catalogue.json").read_text())["heavy-3.3"]
    pinned = {file["file"]: (file["bytes"], file["sha256"]) for file in (entry["screen"], entry)}
    assert pinned == {stage["file"]: (stage["bytes"], stage["sha256"]) for stage in MODELS["heavy-3.3"]["stages"]}
    assert package_models.pin(REPO / "models" / entry["screen"]["file"]) == {key: entry["screen"][key] for key in ("bytes", "sha256")}
    assert entry["download"]["url"] == f"https://github.com/oliverbravery/PrintGuard/releases/download/v3.3.0/{entry['download']['asset']}"
