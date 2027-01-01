"""The model downloads: a local feed, a simulated release, shared files, resuming, damage, space and files put there by hand.

The script that prepares a build and the release is held to its licences and pins here too.
"""

from __future__ import annotations

import asyncio
import errno
import hashlib
import io
import os
import shutil
import threading
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
import stage_models
from test_state_file import needs_an_unprivileged_user
from tiny_models import repin

from printguard.engine.detector import HEAVY, MODELS, STANDARD, synthetic
from printguard.server import model_store
from printguard.server.inference import DetectorInference, Inference, default_config
from printguard.server.model_store import PREVIOUS_FILES, ModelStore, asset_name, inventory, model_files

REPO = Path(__file__).resolve().parent.parent
LIGHT = "light-3.3"
WEIGHTS = "heavy-3.3/d2dense8.onnx"
CONTENTS = {file: os.urandom(299_999) if file == WEIGHTS else file.encode() * 100 for file in inventory()}
SHARED = [pinned["file"] for pinned in MODELS[HEAVY]["stages"][0]["files"]]


def licensed(models: Path) -> Path:
    """Gives a models folder the licences, with terms named for every pinned file."""
    models.mkdir(parents=True, exist_ok=True)
    for notice in stage_models.NOTICES:
        (models / notice).write_text(notice)
    (models / "LICENSE.md").write_text(" ".join(f"`{file}`" for file in inventory()))
    return models


class Release:
    """A simulated GitHub release: each pinned URL redirects to storage that honours ranges."""

    def __init__(self) -> None:
        self.assets = {asset_name(file): data for file, data in CONTENTS.items()}
        self.requests: list[httpx.Request] = []
        self.ranges = True
        self.cut_after: int | None = None
        self.stall = False
        self.status = 200
        self.headers: dict[str, str | None] = {}
        """Replaces the headers a reply would have, leaving out any set to None."""

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        asset = request.url.path.rpartition("/")[2]
        if request.url.host == "github.com":
            return httpx.Response(302, headers={"Location": f"https://storage.test/{asset}"})
        if self.status != 200:
            return httpx.Response(self.status, headers=self.headers, content=b"<html>Sign in</html>")
        start = int(request.headers["Range"].removeprefix("bytes=").removesuffix("-")) if self.ranges and "Range" in request.headers else 0
        data = self.assets[asset]
        headers = ({"Content-Range": f"bytes {start}-{len(data) - 1}/{len(data)}"} if start else {}) | self.headers
        sent = {name: value for name, value in headers.items() if value is not None}
        return httpx.Response(206 if start else 200, headers=sent, stream=Body(self, data[start:]))

    def asked_for(self) -> list[str]:
        """Lists the pinned URLs requested, in order."""
        return [str(request.url) for request in self.requests if request.url.host == "github.com"]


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
    """A hub's data directory, with Heavy's shared screen already there unless a test removes it."""

    def __init__(self, root: Path) -> None:
        self.data = root / "data"
        self.models = self.data / "models"
        self.feed = root / "feed"
        self.feed.mkdir()
        for file, data in CONTENTS.items():
            (self.feed / asset_name(file)).write_bytes(data)
        self.put(*SHARED)
        self.asset = self.feed / asset_name(WEIGHTS)
        self.weights = self.models / WEIGHTS
        self.folder = self.weights.parent
        self.folder.mkdir()
        self.partial = self.folder / "d2dense8.onnx.part"
        self.progress: list[float] = []

    def put(self, *files: str) -> None:
        for file in files:
            (self.models / file).parent.mkdir(parents=True, exist_ok=True)
            (self.models / file).write_bytes(CONTENTS[file])

    def files(self) -> set[str]:
        return {path.relative_to(self.models).as_posix() for path in self.models.rglob("*") if path.is_file()}

    def store(self) -> ModelStore:
        return ModelStore(self.data)

    async def install(self, store: ModelStore, model: str = HEAVY) -> None:
        await store.install(model, self.progress.append)


@pytest.fixture
def hub(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Hub:
    monkeypatch.delenv("PRINTGUARD_MODEL_FEED", raising=False)
    monkeypatch.setattr(model_store, "CPU_INFO", tmp_path / "cpuinfo")
    monkeypatch.setattr(model_store, "CHUNK_BYTES", 10_000)
    repin(monkeypatch, CONTENTS)
    return Hub(tmp_path)


@pytest.fixture
def release(hub: Hub, monkeypatch: pytest.MonkeyPatch) -> Release:
    simulated = Release()
    monkeypatch.setattr(httpx, "AsyncClient", partial(httpx.AsyncClient, transport=httpx.MockTransport(simulated)))
    return simulated


@pytest.fixture
def local_feed(hub: Hub, release: Release, monkeypatch: pytest.MonkeyPatch) -> Release:
    monkeypatch.setenv("PRINTGUARD_MODEL_FEED", str(hub.feed))
    return release


def _free(monkeypatch: pytest.MonkeyPatch, free: int) -> None:
    monkeypatch.setattr(shutil, "disk_usage", lambda path: SimpleNamespace(free=free))


def test_a_new_hub_has_no_models_and_asks_for_none(hub: Hub, release: Release) -> None:
    shutil.rmtree(hub.data)
    status = hub.store().status()
    assert set(status) == {*MODELS, *PREVIOUS_FILES}
    for model, described in status.items():
        size = sum(len(CONTENTS[pinned["file"]]) for pinned in model_files(model))
        assert (described["installed"], described["download_bytes"], described["resumable"]) == (False, size, False)
    assert release.requests == []


@pytest.mark.parametrize("model", [*MODELS, *PREVIOUS_FILES])
async def test_every_model_installs_only_its_own_files_from_a_local_feed(hub: Hub, local_feed: Release, model: str) -> None:
    shutil.rmtree(hub.data)
    store = hub.store()
    await hub.install(store, model)
    assert store.installed(model) and hub.store().installed(model)
    assert hub.files() == {pinned["file"] for pinned in model_files(model)}
    assert all((hub.models / file).read_bytes() == CONTENTS[file] for file in hub.files())
    status = store.status()[model]
    assert (status["download_bytes"], status["required_bytes"], status["blocked"]) == (0, 0, None)
    assert local_feed.requests == []


async def test_files_two_models_share_are_downloaded_once(hub: Hub, release: Release) -> None:
    shutil.rmtree(hub.data)
    store = hub.store()
    await hub.install(store, HEAVY)
    assert not store.installed(STANDARD)
    left = [pinned["file"] for pinned in model_files(STANDARD) if pinned["file"] not in SHARED]
    assert store.status()[STANDARD]["download_bytes"] == sum(len(CONTENTS[file]) for file in left)
    release.requests.clear()
    await hub.install(store, STANDARD)
    assert release.asked_for() == [f"{model_store.RELEASE_URL}/{asset_name(file)}" for file in left]


def _bytes(*files: str) -> int:
    return sum(len(CONTENTS[file]) for file in files)


def _together(store: ModelStore, *models: str) -> dict[str, Any]:
    return next(choice for choice in store.benchmark_downloads()["choices"] if choice["models"] == list(models))


def test_a_benchmark_counts_shared_and_partly_downloaded_files_once(hub: Hub, monkeypatch: pytest.MonkeyPatch) -> None:
    shutil.rmtree(hub.data)
    store = hub.store()
    standard = _bytes(*(pinned["file"] for pinned in model_files(STANDARD)))
    assert store.benchmark_downloads()["added_bytes"][HEAVY] == _bytes(WEIGHTS)
    assert _together(store, STANDARD, HEAVY)["download_bytes"] == standard + _bytes(WEIGHTS)
    assert not any(HEAVY in choice["models"] and STANDARD not in choice["models"] for choice in store.benchmark_downloads()["choices"])
    partial = hub.models / f"{SHARED[0]}.part"
    partial.parent.mkdir(parents=True)
    partial.write_bytes(CONTENTS[SHARED[0]][:100])
    store.refresh()
    needed = standard + _bytes(WEIGHTS) - 100
    assert store.benchmark_downloads()["added_bytes"] == {LIGHT: _bytes(*(pinned["file"] for pinned in model_files(LIGHT))), STANDARD: standard - 100, HEAVY: _bytes(WEIGHTS)}
    assert (_together(store, STANDARD, HEAVY)["download_bytes"], _together(store, STANDARD, HEAVY)["required_bytes"]) == (needed, needed + model_store.SPARE_BYTES)
    _free(monkeypatch, needed + model_store.SPARE_BYTES - 1)
    store.refresh()
    assert _together(store, STANDARD)["fits"] and not store.status()[HEAVY]["blocked"]
    assert not _together(store, STANDARD, HEAVY)["fits"] and not store.fits([STANDARD, HEAVY])
    _free(monkeypatch, needed + model_store.SPARE_BYTES)
    store.refresh()
    assert _together(store, STANDARD, HEAVY)["fits"] and store.fits([STANDARD, HEAVY])


def test_a_benchmark_only_adds_heavys_own_file_once_standard_is_installed(hub: Hub) -> None:
    hub.put(*(pinned["file"] for pinned in model_files(STANDARD)))
    hub.partial.write_bytes(CONTENTS[WEIGHTS][:1000])
    store = hub.store()
    assert store.benchmark_downloads()["added_bytes"][HEAVY] == _bytes(WEIGHTS) - 1000 == _together(store, HEAVY)["download_bytes"]


async def test_installs_from_the_pinned_release_assets(hub: Hub, release: Release) -> None:
    store = hub.store()
    await hub.install(store, LIGHT)
    assert store.installed(LIGHT)
    assert release.asked_for() == [f"{model_store.RELEASE_URL}/{asset_name(pinned['file'])}" for pinned in model_files(LIGHT)]
    assert not any("Range" in request.headers for request in release.requests)
    assert hub.progress == sorted(hub.progress) and hub.progress[0] == 0 and hub.progress[-1] == 1


async def test_installed_model_is_reused_offline(hub: Hub, release: Release) -> None:
    await hub.install(hub.store())
    release.requests.clear()
    restarted = hub.store()
    assert restarted.installed(HEAVY) is True
    await hub.install(restarted)
    assert release.requests == []


async def test_offline_download_says_so_and_leaves_nothing_installed(hub: Hub, monkeypatch: pytest.MonkeyPatch) -> None:
    def offline(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route to host")

    monkeypatch.setattr(httpx, "AsyncClient", partial(httpx.AsyncClient, transport=httpx.MockTransport(offline)))
    store = hub.store()
    with pytest.raises(RuntimeError, match="no route to host"):
        await hub.install(store)
    assert store.installed(HEAVY) is False


async def test_missing_release_asset_is_reported(hub: Hub, release: Release) -> None:
    release.status = 404
    with pytest.raises(RuntimeError, match="404"):
        await hub.install(hub.store())


@pytest.mark.parametrize("ranges", [True, False])
async def test_cut_off_download_carries_on_after_a_restart(hub: Hub, release: Release, ranges: bool) -> None:
    release.cut_after = 100_000
    store = hub.store()
    before = store.status()[HEAVY]["required_bytes"]
    with pytest.raises(RuntimeError, match="connection reset"):
        await hub.install(store)
    assert hub.partial.stat().st_size == 100_000
    assert store.status()[HEAVY]["required_bytes"] == before - 100_000
    release.cut_after, release.ranges = None, ranges
    hub.progress.clear()
    restarted = hub.store()
    await hub.install(restarted)
    assert release.requests[-1].headers["Range"] == "bytes=100000-"
    assert (hub.progress[0] > 0) is ranges
    assert restarted.installed(HEAVY) is True


async def test_download_that_ends_early_without_an_error_is_kept(hub: Hub, release: Release) -> None:
    whole = CONTENTS[WEIGHTS]
    release.assets[hub.asset.name] = whole[:50_000]
    with pytest.raises(RuntimeError, match="cut off"):
        await hub.install(hub.store())
    release.assets[hub.asset.name] = whole
    store = hub.store()
    await hub.install(store)
    assert store.installed(HEAVY) is True


@pytest.mark.parametrize(
    ("ranges", "headers"),
    [
        (False, {"Content-Type": "text/html; charset=utf-8"}),
        (False, {"Content-Type": "Application/XHTML+xml"}),
        (False, {"Content-Length": "21"}),
        (True, {"Content-Type": "text/html"}),
        (True, {"Content-Length": "299999"}),
        (True, {"Content-Range": None}),
        (True, {"Content-Range": "bytes 0-299998/299999"}),
        (True, {"Content-Range": "bytes 100000-299998/300000"}),
        (True, {"Content-Range": "bytes 100000-299999/*"}),
        (True, {"Content-Range": "bytes 100000-99999/299999"}),
        (True, {"Content-Range": "bytes */299999"}),
        (True, {"Content-Range": "bytes 100000-199999/299999", "Content-Length": "199999"}),
    ],
)
async def test_a_reply_that_is_not_the_file_never_touches_a_partial_download(hub: Hub, release: Release, ranges: bool, headers: dict[str, str | None]) -> None:
    hub.partial.write_bytes(CONTENTS[WEIGHTS][:100_000])
    release.ranges, release.headers = ranges, headers
    store = hub.store()
    with pytest.raises(RuntimeError, match="didn't send the model file"):
        await hub.install(store)
    assert hub.partial.read_bytes() == CONTENTS[WEIGHTS][:100_000]
    release.ranges, release.headers = True, {}
    await hub.install(store)
    assert release.requests[-1].headers["Range"] == "bytes=100000-"
    assert store.installed(HEAVY)


@pytest.mark.parametrize("status", [203, 204])
async def test_only_a_whole_or_partial_reply_is_downloaded(hub: Hub, release: Release, status: int) -> None:
    hub.partial.write_bytes(CONTENTS[WEIGHTS][:100_000])
    release.status = status
    with pytest.raises(RuntimeError, match="didn't send the model file"):
        await hub.install(hub.store())
    assert hub.partial.stat().st_size == 100_000


@pytest.mark.parametrize(
    "headers",
    [
        {"Content-Range": "bytes 100000-299998/299999", "Content-Length": "199999", "Content-Type": "application/octet-stream"},
        {"Content-Range": "Bytes 100000-299998/*"},
    ],
)
async def test_a_reply_that_describes_the_rest_of_the_file_resumes_it(hub: Hub, release: Release, headers: dict[str, str]) -> None:
    hub.partial.write_bytes(CONTENTS[WEIGHTS][:100_000])
    release.headers = headers
    store = hub.store()
    await hub.install(store)
    assert store.installed(HEAVY)


async def test_a_server_can_send_less_of_the_file_than_was_asked_for(hub: Hub, release: Release) -> None:
    hub.partial.write_bytes(CONTENTS[WEIGHTS][:100_000])
    release.headers = {"Content-Range": "bytes 100000-199999/299999", "Content-Length": "100000"}
    release.assets[hub.asset.name] = CONTENTS[WEIGHTS][:200_000]
    store = hub.store()
    with pytest.raises(RuntimeError, match="cut off"):
        await hub.install(store)
    assert hub.partial.read_bytes() == CONTENTS[WEIGHTS][:200_000]
    release.headers, release.assets[hub.asset.name] = {}, CONTENTS[WEIGHTS]
    await hub.install(store)
    assert store.installed(HEAVY)


async def test_local_feed_resumes_a_partial_download(hub: Hub, local_feed: Release) -> None:
    store = hub.store()
    hub.partial.write_bytes(hub.asset.read_bytes()[:120_000])
    await hub.install(store)
    assert hub.progress[0] == pytest.approx(120_000 / hub.asset.stat().st_size)
    assert store.installed(HEAVY) is True


async def test_cancelled_download_is_kept_and_resumed(hub: Hub, release: Release) -> None:
    release.cut_after, release.stall = 100_000, True
    store = hub.store()
    installing = asyncio.create_task(hub.install(store))
    async with asyncio.timeout(10):
        while not hub.progress or hub.progress[-1] < 100_000 / len(CONTENTS[WEIGHTS]):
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
    assert store.installed(HEAVY) is True


async def test_damaged_download_is_deleted_and_never_installed(hub: Hub, release: Release) -> None:
    whole = CONTENTS[WEIGHTS]
    release.assets[hub.asset.name] = whole[:-1] + bytes([whole[-1] ^ 1])
    store = hub.store()
    with pytest.raises(ValueError, match="couldn't verify"):
        await hub.install(store)
    assert list(hub.folder.iterdir()) == []
    assert store.installed(HEAVY) is False
    release.assets[hub.asset.name] = whole
    await hub.install(store)
    assert store.installed(HEAVY) is True


async def test_oversized_download_is_refused(hub: Hub, release: Release) -> None:
    release.assets[hub.asset.name] += b"x" * 50_000
    with pytest.raises(ValueError, match="couldn't verify"):
        await hub.install(hub.store())
    assert list(hub.folder.iterdir()) == []


async def test_low_space_blocks_before_anything_is_requested(hub: Hub, release: Release, monkeypatch: pytest.MonkeyPatch) -> None:
    store = hub.store()
    needed = store.status()[HEAVY]["required_bytes"]
    assert needed == len(CONTENTS[WEIGHTS]) + model_store.SPARE_BYTES
    _free(monkeypatch, needed - 1)
    store.refresh()
    assert "free space" in store.status()[HEAVY]["blocked"]
    with pytest.raises(RuntimeError, match="free space"):
        await hub.install(store)
    assert release.requests == []
    _free(monkeypatch, needed)
    store.refresh()
    assert store.status()[HEAVY]["blocked"] is None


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


def test_rescan_picks_up_a_file_put_in_the_folder(hub: Hub, release: Release) -> None:
    store = hub.store()
    hub.put(WEIGHTS)
    assert store.installed(HEAVY) is False
    store.rescan()
    assert store.installed(HEAVY) is True
    assert hub.weights.read_bytes() == CONTENTS[WEIGHTS]
    assert release.requests == []


@pytest.mark.parametrize("content", [b"wrong size", bytes(len(CONTENTS[WEIGHTS]))])
async def test_wrong_file_is_refused_until_an_install_replaces_it(hub: Hub, local_feed: Release, content: bytes) -> None:
    hub.weights.write_bytes(content)
    store = hub.store()
    assert store.installed(HEAVY) is False
    with pytest.raises(ValueError, match="couldn't verify heavy-3.3/d2dense8.onnx"):
        store.rescan()
    assert hub.weights.read_bytes() == content
    await hub.install(store)
    assert hub.weights.read_bytes() == CONTENTS[WEIGHTS]
    assert store.installed(HEAVY) is True


async def test_model_changed_or_removed_after_checking_is_not_installed(hub: Hub, local_feed: Release) -> None:
    store = hub.store()
    await hub.install(store)
    hub.weights.write_bytes(bytes(len(CONTENTS[WEIGHTS])))
    store.refresh()
    assert store.installed(HEAVY) is False
    await hub.install(store)
    assert hub.weights.read_bytes() == CONTENTS[WEIGHTS]
    hub.weights.unlink()
    store.rescan()
    assert store.installed(HEAVY) is False
    await hub.install(store)
    assert store.installed(HEAVY) is True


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
        assert hub.weights.read_bytes() == CONTENTS[WEIGHTS]
    else:
        store.rescan()
        assert hub.models.is_dir()
    assert store.installed(HEAVY) is (again == "install")


async def test_a_file_put_in_the_folder_installs_offline(hub: Hub, release: Release) -> None:
    store = hub.store()
    hub.put(WEIGHTS)
    await hub.install(store)
    assert store.installed(HEAVY) is True and hub.weights.read_bytes() == CONTENTS[WEIGHTS]
    assert release.requests == [] and hub.progress == []


@pytest.mark.parametrize("step", ["_verify", "_place"])
async def test_cancelling_again_keeps_the_lock_until_the_thread_stops(
    hub: Hub, local_feed: Release, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    """The user and a print starting can both cancel, and the second let another install in beside the first's thread."""
    store = hub.store()
    entered, release = threading.Event(), threading.Event()

    def held(*_: Any) -> None:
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


async def test_a_damaged_shared_file_takes_both_models_out_until_one_is_repaired(hub: Hub, local_feed: Release) -> None:
    hub.put(*CONTENTS)
    (hub.models / SHARED[0]).write_bytes(b"cut short")
    store = hub.store()
    assert {model for model in (*MODELS, *PREVIOUS_FILES) if not store.installed(model)} == {STANDARD, HEAVY}
    assert store.status()[STANDARD]["download_bytes"] == len(CONTENTS[SHARED[0]])
    await hub.install(store, STANDARD)
    assert store.installed(STANDARD) and store.installed(HEAVY)


class Unreadable(io.FileIO):
    """A file on a failing card, which opens and then can't be read."""

    def read(self, size: int = -1) -> bytes:
        raise OSError(errno.EIO, os.strerror(errno.EIO))


def _break(monkeypatch: pytest.MonkeyPatch, path: Path, step: str, code: int) -> None:
    """Keep a link to the broken file so its replacement can't reuse the inode."""
    broken = path.with_suffix(".broken")
    broken.hardlink_to(path)
    real = {name: getattr(Path, name) for name in ("open", "stat")}

    def failing(name: str, self: Path, *args: Any, **kwargs: Any) -> Any:
        if self != path or not os.path.exists(path) or not os.path.samefile(path, broken):
            return real[name](self, *args, **kwargs)
        if step == "read" and name == "open":
            return Unreadable(path)
        if step == name:
            raise OSError(code, os.strerror(code), str(path))
        return real[name](self, *args, **kwargs)

    for name in real:
        monkeypatch.setattr(Path, name, lambda self, *args, _name=name, **kwargs: failing(_name, self, *args, **kwargs))


FAULTS = [("open", errno.EACCES), ("open", errno.EIO), ("stat", errno.EACCES), ("stat", errno.EIO), ("read", errno.EIO)]


@pytest.mark.parametrize(("step", "code"), FAULTS)
async def test_an_unreadable_file_only_takes_its_own_model_out_until_it_is_repaired(
    hub: Hub, local_feed: Release, monkeypatch: pytest.MonkeyPatch, step: str, code: int
) -> None:
    hub.put(*CONTENTS)
    _break(monkeypatch, hub.weights, step, code)
    store = hub.store()
    assert [model for model in (*MODELS, *PREVIOUS_FILES) if not store.installed(model)] == [HEAVY]
    assert store.damage_at_start == f"PrintGuard couldn't verify {WEIGHTS}"
    with pytest.raises(ValueError, match=f"couldn't verify {WEIGHTS}$"):
        store.rescan()
    await hub.install(store)
    assert store.installed(HEAVY) and hub.store().damage_at_start is None
    assert hub.weights.read_bytes() == CONTENTS[WEIGHTS]


@pytest.mark.parametrize("code", [errno.EACCES, errno.EIO])
async def test_a_file_that_stops_opening_is_no_longer_installed(hub: Hub, local_feed: Release, monkeypatch: pytest.MonkeyPatch, code: int) -> None:
    hub.put(*CONTENTS)
    store = hub.store()
    _break(monkeypatch, hub.weights, "open", code)
    store.refresh()
    assert [model for model in (*MODELS, *PREVIOUS_FILES) if not store.installed(model)] == [HEAVY]
    with pytest.raises(ValueError, match="couldn't verify"):
        store.rescan()
    await hub.install(store)
    assert store.installed(HEAVY)


@needs_an_unprivileged_user
def test_a_closed_folder_does_not_stop_the_hub(hub: Hub) -> None:
    hub.put(*CONTENTS)
    hub.folder.chmod(0)
    try:
        store = hub.store()
        assert [model for model in (*MODELS, *PREVIOUS_FILES) if not store.installed(model)] == [HEAVY]
        assert WEIGHTS in store.damage_at_start
    finally:
        hub.folder.chmod(0o755)
    store.rescan()
    assert store.installed(HEAVY)


@pytest.mark.parametrize("size", [100_000, len(CONTENTS[WEIGHTS])])
@pytest.mark.parametrize(("step", "code"), [("open", errno.EACCES), ("open", errno.EIO)])
async def test_a_partial_download_that_cannot_be_opened_starts_again(
    hub: Hub, release: Release, monkeypatch: pytest.MonkeyPatch, step: str, code: int, size: int
) -> None:
    hub.partial.write_bytes(CONTENTS[WEIGHTS][:size])
    _break(monkeypatch, hub.partial, step, code)
    store = hub.store()
    assert store.status()[HEAVY]["resumable"] is False
    await hub.install(store)
    assert "Range" not in release.requests[-1].headers and store.installed(HEAVY)


async def test_a_finished_download_that_cannot_be_read_is_deleted(hub: Hub, release: Release, monkeypatch: pytest.MonkeyPatch) -> None:
    hub.partial.write_bytes(CONTENTS[WEIGHTS])
    _break(monkeypatch, hub.partial, "read", errno.EIO)
    store = hub.store()
    with pytest.raises(ValueError, match="couldn't verify"):
        await hub.install(store)
    assert not hub.partial.exists() and not store.installed(HEAVY)
    await hub.install(store)
    assert store.installed(HEAVY)


def test_missing_files_are_not_damage(hub: Hub) -> None:
    store = hub.store()
    assert store.damage_at_start is None
    shutil.rmtree(hub.models)
    store.rescan()


@pytest.mark.parametrize(
    ("cpuinfo", "expected"),
    [
        ("processor\t: 0\nModel\t\t: Raspberry Pi 5 Model B Rev 1.0\n", 1.1),
        ("processor\t: 0\nModel\t\t: Raspberry Pi 4 Model B Rev 1.4\n", None),
        ("processor\t: 0\nmodel name\t: Intel(R) N100\n", None),
    ],
)
def test_speed_is_only_estimated_for_heavy_on_a_pi_5(hub: Hub, cpuinfo: str, expected: float | None) -> None:
    model_store.CPU_INFO.write_text(cpuinfo)
    estimates = {model: described["estimated_fps"] for model, described in hub.store().status().items()}
    assert estimates == dict.fromkeys(estimates) | {HEAVY: expected}


def test_the_shipped_licences_set_out_terms_for_every_pinned_file() -> None:
    stage_models.require_licences(REPO / "models")


@pytest.fixture
def exports(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A folder holding every pinned file at its path."""
    repin(monkeypatch, CONTENTS)
    folder = tmp_path / "exports"
    for file, data in CONTENTS.items():
        (folder / file).parent.mkdir(parents=True, exist_ok=True)
        (folder / file).write_bytes(data)
    return folder


def test_the_feed_holds_every_file_flattened_beside_its_licences(exports: Path, tmp_path: Path) -> None:
    feed, models = tmp_path / "feed", licensed(tmp_path / "models")
    stage_models.write_feed(models, exports, feed)
    notices = {*stage_models.NOTICES, "THIRD_PARTY_NOTICES.md"}
    assert {path.name for path in feed.iterdir()} == notices | {asset_name(file) for file in CONTENTS}
    assert all((feed / asset_name(file)).read_bytes() == data for file, data in CONTENTS.items())
    assert len({asset_name(file) for file in CONTENTS}) == len(CONTENTS)


def test_the_feed_refuses_missing_and_changed_exports(exports: Path, tmp_path: Path) -> None:
    missing, changed, *others = CONTENTS
    (exports / missing).unlink()
    (exports / changed).write_bytes(b"another export")
    with pytest.raises(SystemExit) as refused:
        stage_models.write_feed(licensed(tmp_path / "models"), exports, tmp_path / "feed")
    assert missing in refused.value.code and changed in refused.value.code
    assert not any(file in refused.value.code for file in others)
    assert not (tmp_path / "feed").exists()


def test_a_build_carries_the_licences_and_no_weights(tmp_path: Path) -> None:
    models = licensed(tmp_path / "models")
    for file in CONTENTS:
        (models / file).parent.mkdir(exist_ok=True)
        (models / file).write_bytes(CONTENTS[file])
    stage_models.bundle(models, tmp_path / "build" / "models")
    assert {path.name for path in (tmp_path / "build" / "models").rglob("*")} == set(stage_models.NOTICES)


@pytest.mark.parametrize("notice", stage_models.NOTICES)
@pytest.mark.parametrize("content", [None, "  \n"])
def test_a_missing_or_empty_licence_stops_everything(tmp_path: Path, notice: str, content: str | None) -> None:
    models = licensed(tmp_path / "models")
    (models / notice).unlink()
    if content is not None:
        (models / notice).write_text(content)
    with pytest.raises(SystemExit, match=notice.replace(".", r"\.")):
        stage_models.require_licences(models)


def test_a_weight_file_with_no_terms_set_out_stops_everything(tmp_path: Path) -> None:
    models = licensed(tmp_path / "models")
    scope = models / "LICENSE.md"
    scope.write_text(scope.read_text().replace(f"`{WEIGHTS}`", ""))
    with pytest.raises(SystemExit) as refused:
        stage_models.require_licences(models)
    assert WEIGHTS in refused.value.code and "light" not in refused.value.code


@pytest.fixture
def published(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """The models release as GitHub's API describes it, holding every asset."""
    names = {asset_name(file): data for file, data in CONTENTS.items()} | {
        name: name.encode() for name in (*stage_models.NOTICES, "THIRD_PARTY_NOTICES.md")
    }
    assets = [{"name": name, "size": len(data), "digest": f"sha256:{hashlib.sha256(data).hexdigest()}", "state": "uploaded"} for name, data in names.items()]
    release = {"status": 200, "draft": False, "prerelease": True, "assets": assets}
    repin(monkeypatch, CONTENTS)
    monkeypatch.setattr(httpx, "get", lambda url, **_: httpx.Response(release["status"], json=release))
    return release


def test_an_app_release_is_allowed_once_every_model_is_published(published: dict[str, Any]) -> None:
    stage_models.require_published()


def test_an_app_release_waits_for_the_models_release(published: dict[str, Any]) -> None:
    published["status"] = 404
    with pytest.raises(SystemExit, match="404"):
        stage_models.require_published()


def test_a_draft_models_release_stops_the_app_release(published: dict[str, Any]) -> None:
    published["draft"] = True
    with pytest.raises(SystemExit, match="Publish the models release before releasing the app"):
        stage_models.require_published()


def test_the_models_release_must_never_be_the_latest(published: dict[str, Any]) -> None:
    published["prerelease"] = False
    with pytest.raises(SystemExit, match="pre-release"):
        stage_models.require_published()


@pytest.mark.parametrize(
    ("asset", "change"),
    [
        *((asset_name(WEIGHTS), change) for change in ({"digest": "sha256:0"}, {"size": 1}, {"state": "starter"}, {"name": "renamed"})),
        *(("LICENSE.md", change) for change in ({"state": "starter"}, {"name": "renamed"})),
    ],
)
def test_a_wrong_or_missing_asset_stops_the_app_release(published: dict[str, Any], asset: str, change: dict[str, Any]) -> None:
    next(item for item in published["assets"] if item["name"] == asset).update(change)
    with pytest.raises(SystemExit) as refused:
        stage_models.require_published()
    assert asset in refused.value.code


@pytest.mark.skipif("PRINTGUARD_TEST_WEIGHTS" not in os.environ, reason="needs a folder of the real release assets")
@pytest.mark.parametrize("model", [*MODELS, *PREVIOUS_FILES])
async def test_the_real_model_downloads_loads_and_scores(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, model: str) -> None:
    monkeypatch.setenv("PRINTGUARD_MODEL_FEED", os.environ["PRINTGUARD_TEST_WEIGHTS"])
    await ModelStore(tmp_path).install(model, lambda _: None)
    loads = (
        [partial(Inference, tmp_path, model, runtime) for runtime in ("onnx", "litert")]
        if model in PREVIOUS_FILES
        else [partial(DetectorInference, tmp_path, model, default_config() | {"profile": profile}) for profile in MODELS[model]["profiles"]]
    )
    for load in loads:
        running = await asyncio.to_thread(load)
        try:
            assert 0 <= (await running.infer(synthetic(0)))["defect_score"] <= 1
        finally:
            running.close()
