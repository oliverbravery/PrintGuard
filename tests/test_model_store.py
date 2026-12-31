"""The Heavy model's download: a local feed, a simulated release asset, resuming, bad files, space and folder drops.

The scripts that stage and package the weights are held to their licences here too.
"""

from __future__ import annotations

import asyncio
import errno
import gzip
import json
import os
import shutil
import threading
from functools import partial
from pathlib import Path
from types import SimpleNamespace

import httpx
import package_models
import pytest
import stage_models
from tiny_models import repin

from printguard.engine.detector import HEAVY, MODELS
from printguard.server import model_store
from printguard.server.model_store import ModelStore

REPO = Path(__file__).resolve().parent.parent
WEIGHTS = os.urandom(300_000)
SCREEN = {pinned["file"]: pinned["file"].encode() for pinned in MODELS[HEAVY]["stages"][0]["files"]}


def licensed(models: Path) -> Path:
    """Gives a models folder the licences, with terms named for every pinned file."""
    models.mkdir(parents=True, exist_ok=True)
    for notice in stage_models.NOTICES:
        (models / notice).write_text(notice)
    pinned = [pinned["file"] for spec in MODELS.values() for stage in spec["stages"] for pinned in stage["files"]]
    (models / "LICENSE.md").write_text(" ".join(f"`{file}`" for file in pinned))
    return models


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
        for file, data in SCREEN.items():
            (self.models / file).write_bytes(data)
        self.catalogue = package_models.package(exports, self.feed, licensed(self.models))[HEAVY]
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
    repin(monkeypatch, {**SCREEN, "heavy-3.3/d2dense8.onnx": WEIGHTS})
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
    (hub.models / "catalogue.json").write_text(json.dumps({HEAVY: entry}))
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
    store.refresh()
    assert "free space" in store.status()["blocked"]
    with pytest.raises(RuntimeError, match="free space"):
        await hub.install(store)
    assert release.requests == []
    _free(monkeypatch, needed)
    store.refresh()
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
    store.refresh()
    assert store.status()["installed"] is False
    await hub.install(store)
    assert hub.weights.read_bytes() == WEIGHTS
    hub.weights.unlink()
    store.rescan()
    assert store.status()["installed"] is False
    await hub.install(store)
    assert store.status()["installed"] is True


async def test_status_never_touches_the_disk(hub: Hub, monkeypatch: pytest.MonkeyPatch) -> None:
    """It is part of every state event, and raised once the folder had gone."""
    store = hub.store()
    before = store.status()
    shutil.rmtree(hub.data)
    with monkeypatch.context() as patched:
        for name in ("stat", "is_file", "open", "mkdir"):
            patched.setattr(Path, name, None)
        patched.setattr(shutil, "disk_usage", None)
        assert store.status() == before


@pytest.mark.parametrize("again", ["install", "rescan"])
async def test_a_models_folder_that_has_gone_is_made_again(hub: Hub, local_feed: Release, again: str) -> None:
    store = hub.store()
    await hub.install(store)
    shutil.rmtree(hub.data)
    if again == "install":
        await hub.install(store)
        assert hub.weights.read_bytes() == WEIGHTS
    else:
        store.rescan()
        assert hub.folder.is_dir()
    assert store.status()["installed"] is (again == "install")


@pytest.mark.parametrize("packed", [False, True])
async def test_a_file_put_in_the_folder_installs_offline(hub: Hub, release: Release, packed: bool) -> None:
    store = hub.store()
    dropped = hub.folder / hub.asset.name if packed else hub.weights
    dropped.write_bytes(hub.asset.read_bytes() if packed else WEIGHTS)
    await hub.install(store)
    assert store.status()["installed"] is True and hub.weights.read_bytes() == WEIGHTS
    assert release.requests == [] and hub.progress == []


@pytest.mark.parametrize("step", ["_verify", "_unpack"])
async def test_cancelling_again_keeps_the_lock_until_the_thread_stops(
    hub: Hub, local_feed: Release, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    """The user and a print starting can both cancel, and the second let another install in beside the first's thread."""
    store = hub.store()
    entered, release = threading.Event(), threading.Event()

    def held(stop: threading.Event) -> None:
        entered.set()
        release.wait(10)

    monkeypatch.setattr(store, step, held)
    installing = asyncio.create_task(hub.install(store))
    await asyncio.to_thread(entered.wait, 10)
    for _ in range(3):
        installing.cancel()
        await asyncio.sleep(0.02)
        assert not installing.done()
        with pytest.raises(RuntimeError, match="already"):
            store.rescan()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await installing
    monkeypatch.undo()
    store.rescan()


@pytest.mark.parametrize("file", SCREEN)
async def test_missing_standard_screen_blocks_heavy(hub: Hub, release: Release, file: str) -> None:
    (hub.models / file).unlink()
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
    again = package_models.package(tmp_path / "exports", tmp_path / "again", licensed(tmp_path / "again-models"))
    assert again[HEAVY] == hub.catalogue
    assert (tmp_path / "again" / hub.asset.name).read_bytes() == hub.asset.read_bytes()


def test_packaging_refuses_another_export(hub: Hub, tmp_path: Path) -> None:
    (tmp_path / "exports" / "d2dense8.onnx").write_bytes(b"another export")
    with pytest.raises(SystemExit, match="pinned hash"):
        package_models.package(tmp_path / "exports", tmp_path / "again", hub.models)
    assert not (tmp_path / "again").exists()


def test_heavy_is_packaged_with_its_licences(hub: Hub, tmp_path: Path) -> None:
    assert {path.name for path in hub.feed.iterdir()} == {hub.asset.name, *(f"{HEAVY}-{notice}" for notice in stage_models.NOTICES)}
    assert all((hub.feed / f"{HEAVY}-{notice}").read_bytes() == (hub.models / notice).read_bytes() for notice in stage_models.NOTICES)
    (hub.models / "Apache-2.0.txt").unlink()
    with pytest.raises(SystemExit, match="Apache-2.0.txt"):
        package_models.package(tmp_path / "exports", tmp_path / "again", hub.models)
    assert not (tmp_path / "again").exists()


def test_a_failed_notice_copy_leaves_no_heavy_download(hub: Hub, tmp_path: Path) -> None:
    feed = tmp_path / "again"
    (feed / f"{HEAVY}-Apache-2.0.txt").mkdir(parents=True)
    with pytest.raises(OSError):
        package_models.package(tmp_path / "exports", feed, hub.models)
    assert not (feed / hub.asset.name).exists()


def test_shipped_catalogue_only_adds_what_the_detector_does_not_pin() -> None:
    entry = json.loads((REPO / "models" / "catalogue.json").read_text())[HEAVY]
    assert set(entry) == {"download", "estimated_fps"}
    assert entry["estimated_fps"] == {"Raspberry Pi 5": package_models.PI_5_CHECKS_PER_S}
    assert entry["download"]["asset"] == f"{HEAVY}-d2dense8.onnx.gz"
    assert entry["download"]["url"] == f"{package_models.RELEASE_URL}/{entry['download']['asset']}"


def test_the_shipped_licences_set_out_terms_for_every_pinned_file() -> None:
    stage_models.require_licences(REPO / "models")


def test_packages_need_every_bundled_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    files = {
        pinned["file"]: pinned["file"].encode()
        for model in ("light-3.3", "standard-3.3")
        for stage in MODELS[model]["stages"]
        for pinned in stage["files"]
    }
    repin(monkeypatch, files)
    exports, models = tmp_path / "exports", licensed(tmp_path / "models")
    exports.mkdir()
    with pytest.raises(SystemExit) as refused:
        stage_models.stage([], models)
    assert all(file in refused.value.code for file in files)

    for file, data in files.items():
        (exports / Path(file).name).write_bytes(data)
    stage_models.stage([exports], models)
    stage_models.stage([], models)
    changed, *others = files
    (models / changed).write_bytes(b"another export")
    with pytest.raises(SystemExit) as refused:
        stage_models.stage([], models)
    assert changed in refused.value.code and not any(file in refused.value.code for file in others)


@pytest.fixture
def staged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A licensed models folder holding every bundled file and what the earlier models ship."""
    models = licensed(tmp_path / "models")
    files = {pinned["file"]: pinned["file"].encode() for spec in MODELS.values() for stage in spec["stages"] for pinned in stage["files"]}
    repin(monkeypatch, files)
    for file, data in files.items():
        if not file.startswith(f"{HEAVY}/"):
            (models / file).parent.mkdir(exist_ok=True)
            (models / file).write_bytes(data)
    (models / "catalogue.json").write_text("{}")
    for file in stage_models.EARLIER_FILES:
        (models / file).parent.mkdir(exist_ok=True)
        (models / file).write_bytes(file.encode())
    return models


@pytest.mark.parametrize("notice", stage_models.NOTICES)
def test_weights_are_not_staged_or_bundled_without_their_licences(staged: Path, tmp_path: Path, notice: str) -> None:
    exports = tmp_path / "exports"
    shutil.copytree(staged / "light-3.3", exports)
    shutil.rmtree(staged / "light-3.3")
    (staged / notice).unlink()
    with pytest.raises(SystemExit, match=notice.replace(".", r"\.")):
        stage_models.stage([exports], staged, tmp_path / "bundle")
    assert not (staged / "light-3.3").exists() and not (tmp_path / "bundle").exists()


def test_an_empty_licence_stops_packaging(staged: Path, tmp_path: Path) -> None:
    (staged / "Apache-2.0.txt").write_text("  \n")
    with pytest.raises(SystemExit, match="Apache-2.0.txt"):
        stage_models.stage([], staged, tmp_path / "bundle")
    assert not (tmp_path / "bundle").exists()


def test_a_weight_file_with_no_terms_set_out_is_not_packaged(staged: Path, tmp_path: Path) -> None:
    unnamed = MODELS["light-3.3"]["stages"][1]["files"][-1]["file"]
    scope = staged / "LICENSE.md"
    scope.write_text(scope.read_text().replace(f"`{unnamed}`", ""))
    with pytest.raises(SystemExit) as refused:
        stage_models.stage([], staged, tmp_path / "bundle")
    assert unnamed in refused.value.code and "fast-deep" not in refused.value.code
    assert not (tmp_path / "bundle").exists()


def test_a_bundle_holds_only_the_pinned_weights_and_what_ships_with_them(staged: Path, tmp_path: Path) -> None:
    for stray in ("legacy/model.onnx", "light-3.3/an-earlier-export.onnx", "heavy-3.3/d2dense8.onnx", "notes.txt", "backups/check.onnx", "standard/backup.onnx"):
        (staged / stray).parent.mkdir(exist_ok=True)
        (staged / stray).write_bytes(b"not for packaging")
    bundle = tmp_path / "build" / "models"
    stage_models.stage([], staged, bundle)
    assert not (bundle / "legacy").exists()
    bundled = {path.relative_to(bundle).as_posix() for path in bundle.rglob("*") if path.is_file()}
    pinned = {pinned["file"] for model in ("light-3.3", "standard-3.3") for stage in MODELS[model]["stages"] for pinned in stage["files"]}
    assert bundled == {*stage_models.NOTICES, "catalogue.json", *stage_models.EARLIER_FILES, *pinned}
    assert all((bundle / file).read_bytes() == (staged / file).read_bytes() for file in bundled)
    with pytest.raises(FileExistsError):
        stage_models.stage([], staged, bundle)
