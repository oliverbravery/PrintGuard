"""Times the detection models on this hardware, in a process of its own so a test can be stopped mid-check."""

from __future__ import annotations

import asyncio
import hashlib
import itertools
import json
import logging
import math
import multiprocessing
import platform
import signal
import statistics
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from importlib import metadata
from multiprocessing.connection import Connection
from pathlib import Path
from typing import Any, Callable, Iterator

import numpy as np
from PIL import Image

from ..engine import benchmark, logs, vision
from ..engine.detector import HEAVY, MODELS, STANDARD, Detector, synthetic, validate
from .inference import CPU, DetectorSession, cpu_allowance, providers
from .model_store import ModelStore, _board, _until_stopped

Progress = Callable[[dict[str, Any]], None]

TIMING_REVISION = 2
"""Raise when timings or the rates worked out from them change meaning, so older results are dropped."""

MEASURE_S = 0.75
FULL_CHECKS = 3
"""Full checks each worker makes, since one alone can land either side of a recommendation's limit."""

MEASURE_LIMIT_S = 8.0
"""When a slow device can stop after one full check and its quiet ones."""

QUIET_CHECKS = 4
"""Checks each worker makes on the first model alone for every full one, close to the share seen on saved prints."""

LOAD_MEMORY = 4.0
COPY_MEMORY = 1.5
"""Memory a model needs while it loads, and for each further copy of it, as multiples of its files."""

NEEDS_STANDARD = "Heavy's test needs Standard's timings. Install Standard to test it"

STOP_WAIT_S = 2.0
SYNTHETIC_FRAMES = 6
VIEW_KEYS = ("brightness", "contrast", "sharpness", "rotation", "crop")
CGROUP = Path("/sys/fs/cgroup")
MEMORY_INFO = Path("/proc/meminfo")
OOM_SCORE = Path("/proc/self/oom_score_adj")
THERMAL_ZONES = Path("/sys/class/thermal")
FIRMWARE = Path("/sys/devices/platform")
THROTTLED_NOW = 0xF
"""The Raspberry Pi firmware's flags for low voltage, a capped clock, throttling and the soft temperature limit, as they are now."""

PI_SLOWS_AT_C = 80.0
"""Where a Raspberry Pi starts lowering its clock. Containers often can't read the flags, so heat has to stand in for them."""

CONDITION_INTERVAL_S = 0.5

logger = logging.getLogger(__name__)


class NothingTested(RuntimeError):
    """No model could be timed."""


class ProbeStopped(RuntimeError):
    """The test process ended by itself, as a driver that crashes or a lack of memory makes it."""


def available_memory() -> int | None:
    """Reads the bytes free for a model on Linux, within the container's limit, or None elsewhere."""
    if not MEMORY_INFO.is_file():
        return None
    fields = dict(line.split(":", 1) for line in MEMORY_INFO.read_text().splitlines())
    free = int(fields["MemAvailable"].split()[0]) * 1024
    limit = CGROUP / "memory.max"
    if limit.is_file() and (allowed := limit.read_text().strip()) != "max":
        stats = dict(line.split() for line in (CGROUP / "memory.stat").read_text().splitlines())
        used = int((CGROUP / "memory.current").read_text()) - int(stats["inactive_file"])
        free = min(free, int(allowed) - used)
    return free


def temperature() -> float | None:
    """Reads the hottest sensor Linux exposes in Celsius, or None if there isn't one."""
    readings = []
    for zone in THERMAL_ZONES.glob("thermal_zone*/temp"):
        try:
            readings.append(int(zone.read_text()) / 1000)
        except OSError:
            continue
    return max(readings, default=None)


def throttled() -> bool | None:
    """Says whether a Raspberry Pi is being slowed right now, or None on other hardware."""
    flags = next(FIRMWARE.glob("soc*/*firmware/get_throttled"), None)
    try:
        return None if flags is None else bool(int(flags.read_text(), 16) & THROTTLED_NOW)
    except OSError:
        return None


def condition() -> dict[str, Any]:
    """Reads the heat and throttling the timings are being taken in."""
    return {"temperature_c": temperature(), "throttled": throttled()}


async def _watch(conditions: list[dict[str, Any]]) -> None:
    """Adds a reading at each interval until it's cancelled, since a hot board slows down and recovers within a second."""
    while True:
        await asyncio.sleep(CONDITION_INTERVAL_S)
        conditions.append(await asyncio.to_thread(condition))


def slowed(conditions: list[dict[str, Any]]) -> bool:
    """Says whether heat or low power is likely to have slowed the test."""
    hottest = max((item["temperature_c"] for item in conditions if item["temperature_c"] is not None), default=0.0)
    return any(item["throttled"] for item in conditions) or (hottest >= PI_SLOWS_AT_C and "Raspberry Pi" in _board())


def _hardware() -> list[str]:
    """Names what decides the timings and can be read without loading a driver."""
    devices = (str(path) for pattern in ("dri/render*", "nvidia[0-9]*", "accel/*") for path in Path("/dev").glob(pattern))
    return [
        platform.system(),
        platform.machine(),
        platform.processor(),
        _board(),
        str(cpu_allowance()),
        *sorted(devices),
    ]


def _identity() -> str:
    """Fingerprints the models, runtimes and hardware a result belongs to."""
    runtimes = sorted({f"{name} {item.version}" for item in metadata.distributions() if (name := item.metadata["Name"] or "").startswith("onnxruntime")})
    return hashlib.sha256(json.dumps([TIMING_REVISION, MODELS, runtimes, _hardware()], sort_keys=True).encode()).hexdigest()


def _view(camera: dict[str, Any]) -> dict[str, Any]:
    """Keeps what decides how long a camera's frame takes to prepare."""
    return {key: camera[key] for key in ("width", "height", *VIEW_KEYS)}


def _verify_ms(measurement: dict[str, Any]) -> float:
    return measurement["verify_ms"]


def cpu_shapes(cores: int, cameras: int) -> Iterator[tuple[int, int]]:
    """Lists the threads per check and checks at once worth trying, from the most threads down."""
    threads = cores
    while threads:
        yield threads, min(cameras, cores // threads)
        threads //= 2


def device_shapes(cameras: int) -> Iterator[tuple[int, int]]:
    """Lists the same for an accelerator, which one CPU thread per check feeds."""
    workers = 1
    while workers < cameras:
        yield 1, workers
        workers *= 2
    yield 1, cameras


class Probe:
    """Loads one model at a time and times whole checks on it, from the camera's frame to the decision."""

    def __init__(self, data_dir: Path) -> None:
        self._data_dir = data_dir
        self._session: DetectorSession | None = None
        self._model = ""
        self._provider = ""
        self._warm: set[int] = set()
        self._outputs: dict[tuple[str, str, bytes], np.ndarray] = {}

    def providers(self) -> list[str]:
        """Lists the devices that can be tested."""
        return providers()

    def open(self, model: str, config: dict[str, Any]) -> None:
        """Loads a model, releasing the last one first."""
        if self._session is not None:
            self._session.close()
            self._session = None
        self._warm.clear()
        self._session = DetectorSession(self._data_dir, model, config)
        self._model, self._provider = model, config["provider"]

    def _run(self, stage: int, rgb: np.ndarray) -> np.ndarray:
        self._warm.add(stage)
        return self._session.run_stage(stage, rgb)

    def validate(self, profile: str) -> None:
        """Checks that the loaded model reaches the decisions it should on this device.

        Outputs are kept, so profiles and models that share a stage don't run it
        again on the same picture.
        """

        def run(stage: int, rgb: np.ndarray) -> np.ndarray:
            name = MODELS[self._model]["stages"][stage]["name"]
            key = self._provider, name, hashlib.sha256(np.ascontiguousarray(rgb)).digest()
            if key not in self._outputs:
                self._outputs[key] = self._run(stage, rgb)
            return self._outputs[key]

        validate(self._model, profile, run)

    def measure(self, workers: int, views: list[dict[str, Any]]) -> dict[str, Any]:
        """Times checks with every worker busy.

        The workers start on a full check together, which is the most they ever
        compete, then mix in quiet ones. Each keeps going until all of them
        have enough, so no check is timed on a machine that's gone quiet. Three
        full checks each are enough, or one on a device too slow for that.

        Args:
            workers: Checks to run at once.
            views: The distinct camera views, each with its frame size.

        Returns:
            The mean milliseconds to prepare and screen each view, the mean the
            second model adds, the mean check that ran both and the longest check.
        """
        frames = [
            np.asarray(Image.fromarray(synthetic(index % SYNTHETIC_FRAMES)).resize((view["width"], view["height"]), Image.Resampling.BILINEAR))
            for index, view in enumerate(views)
        ]
        settings = [{key: view[key] for key in VIEW_KEYS} for view in views]
        for stage in {0, 1} - self._warm:
            self._run(stage, frames[0])
        quiet = max(QUIET_CHECKS, math.ceil(len(views) / workers))
        start = threading.Barrier(workers)
        busy = set(range(workers))

        def work(worker: int) -> list[tuple[int, float, float | None]]:
            detector = Detector(self._model)
            samples: list[tuple[int, float, float | None]] = []
            try:
                start.wait()
                started = time.perf_counter()
                for count in itertools.count():
                    elapsed = time.perf_counter() - started
                    enough = count > (FULL_CHECKS - 1) * (quiet + 1) and elapsed >= MEASURE_S
                    if enough or (count > quiet and elapsed >= MEASURE_LIMIT_S):
                        busy.discard(worker)
                    if not busy:
                        return samples
                    full = worker in busy and count % (quiet + 1) == 0
                    view = (worker + count * workers) % len(views)
                    began = time.perf_counter()
                    rgb = vision.transform(frames[view], **settings[view])
                    detector.check(self._run(0, rgb), force=full)
                    screened = time.perf_counter()
                    detector.finish(self._run(1, rgb) if full else None)
                    finished = time.perf_counter()
                    samples.append((view, (screened - began) * 1000, (finished - screened) * 1000 if full else None))
            finally:
                busy.discard(worker)

        with ThreadPoolExecutor(workers) as pool:
            samples = [sample for done in pool.map(work, range(workers)) for sample in done]
        return {
            "first_ms": [statistics.fmean(first for view, first, _ in samples if view == index) for index in range(len(views))],
            "verify_ms": statistics.fmean(verify for *_, verify in samples if verify is not None),
            "full_ms": statistics.fmean(first + verify for _, first, verify in samples if verify is not None),
            "longest_ms": max(first + (verify or 0.0) for _, first, verify in samples),
        }


def _serve(connection: Connection, data_dir: Path) -> None:
    """Answers the hub's calls until it hangs up. Should memory run out, this process goes before the hub."""
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    if OOM_SCORE.exists():
        OOM_SCORE.write_text("1000")
    probe = Probe(data_dir)
    while True:
        try:
            name, arguments = connection.recv()
        except EOFError:
            return
        try:
            answer = True, getattr(probe, name)(*arguments)
        except Exception as exc:
            answer = False, logs.describe(exc)
        connection.send(answer)


class ProbeProcess:
    """A ``Probe`` in a spawned process."""

    def __init__(self, data_dir: Path) -> None:
        context = multiprocessing.get_context("spawn")
        self._connection, served = context.Pipe()
        self._process = context.Process(target=_serve, args=(served, data_dir), name="benchmark", daemon=True)
        self._process.start()
        served.close()

    async def call(self, name: str, *arguments: Any) -> Any:
        """Runs one of the probe's methods.

        Raises:
            ValueError: The method failed, with its reason.
            ProbeStopped: The process ended before it answered.
        """
        try:
            self._connection.send((name, arguments))
            succeeded, value = await asyncio.to_thread(self._connection.recv)
        except (EOFError, OSError):
            raise ProbeStopped("the test stopped early. It may have run out of memory") from None
        if not succeeded:
            raise ValueError(value)
        return value

    async def stop(self) -> None:
        """Ends the process at once, whatever it's running."""
        self._process.kill()
        await asyncio.to_thread(self._process.join, STOP_WAIT_S)


class Benchmark:
    """Runs the hardware test and keeps its last result.

    Args:
        data_dir: The hub's data directory, where the models are and the result is saved.
        store: Installs the models a test asks for.
    """

    def __init__(self, data_dir: Path, store: ModelStore) -> None:
        self._data_dir = data_dir
        self._store = store
        self._path = data_dir / "benchmarks.json"
        self._probe: ProbeProcess | None = None
        self._completed = self._restore()
        self._state = self._completed or self._blank("idle", "", 0)

    @staticmethod
    def _blank(status: str, run_id: str, camera_count: int) -> dict[str, Any]:
        return {
            "status": status,
            "run_id": run_id,
            "camera_count": camera_count,
            "progress": 0.0,
            "downloading": None,
            "candidates": [],
            "recommendations": dict.fromkeys(benchmark.PRIORITIES),
            "skipped": [],
            "slowed": False,
            "error": None,
        }

    def _restore(self) -> dict[str, Any] | None:
        """Restores results if the hardware, runtime and tested models still match."""
        try:
            saved = json.loads(self._path.read_text())
            result = saved["result"]
            usable = saved["identity"] == _identity() and self._still_installed(result)
        except FileNotFoundError:
            return None
        except (OSError, ValueError, KeyError, TypeError) as exc:
            logger.warning("the last hardware test could not be read: %s", exc)
            return None
        return result if usable else None

    def _still_installed(self, result: dict[str, Any]) -> bool:
        return all(self._store.installed(item["model"]) for item in result["candidates"])

    def drop_missing(self) -> None:
        """Drops the last result if any model it tested is missing."""
        if self._completed and not self._still_installed(self._completed):
            self._completed = None
            self._state = self._blank("idle", "", 0)

    async def _save(self, identity: str, result: dict[str, Any], diagnostics: dict[str, Any]) -> None:
        """Saves a result, keeping the last one if it's cancelled. Nothing is awaited once the file is replaced."""
        partial = self._path.with_suffix(".tmp")
        try:
            await _until_stopped(lambda _: partial.write_text(json.dumps({"identity": identity, "result": result, "diagnostics": diagnostics})))
            partial.replace(self._path)
        except OSError as exc:
            logger.warning("the hardware test's result could not be saved: %s", exc)

    def snapshot(self) -> dict[str, Any]:
        """Describes the test that's running, or the last one that finished.

        A test that was cancelled or failed leaves the results and run ID of
        the one before it. ``skipped`` has a failed test's own reasons.
        """
        return dict(self._state)

    async def run(self, camera_count: int, install: list[str], cameras: list[dict[str, Any]], progress: Progress) -> dict[str, Any]:
        """Tests each model on each device and recommends one for every priority.

        Every installed 3.3 model is tested, and one that's missing is only
        downloaded if it's in ``install``. Cancelling the task stops the test
        at once. The outcome is only reported once the test process has stopped
        and the result is saved, with nothing awaited after it, so whoever
        hears of it can apply it or start another test.

        Args:
            camera_count: How many cameras to test for.
            install: The models to install first if they're missing.
            cameras: The registered cameras, in registry order.
            progress: Called with the whole benchmark state each time it changes.

        Returns:
            The state it ended in, whose status is ``done`` or ``error``.
        """
        self._state = self._blank("running", uuid.uuid4().hex, camera_count)
        skipped: list[dict[str, str]] = []

        def report(**changes: Any) -> None:
            self._state = {**self._state, **changes}
            progress(self.snapshot())

        def stopped(status: str, **changes: Any) -> None:
            report(**{**(self._completed or {}), "status": status, "downloading": None, **changes})

        report()
        try:
            try:
                identity = await asyncio.to_thread(_identity)
                results, diagnostics = await self._test(benchmark.workload(camera_count, cameras), install, skipped, report)
            finally:
                await self._stop_probe()
            if not results["candidates"]:
                raise NothingTested("None of the models could run on this hardware")
            completed = {**self._state, **results, "skipped": skipped, "status": "done", "progress": 1.0, "cameras": cameras}
            await self._save(identity, completed, diagnostics)
        except asyncio.CancelledError:
            stopped("cancelled")
            raise
        except NothingTested as exc:
            stopped("error", error=str(exc), skipped=skipped)
        except Exception as exc:
            logger.exception("the hardware test failed")
            stopped("error", error=logs.describe(exc), skipped=skipped)
        else:
            self._completed = completed
            report(**completed)
        return self.snapshot()

    async def _stop_probe(self) -> None:
        probe, self._probe = self._probe, None
        if probe is not None:
            await probe.stop()

    async def _call(self, name: str, *arguments: Any) -> Any:
        """Calls the test process, starting one if there isn't one or the last one crashed."""
        if self._probe is None:
            self._probe = ProbeProcess(self._data_dir)
        try:
            return await self._probe.call(name, *arguments)
        except ProbeStopped:
            await self._stop_probe()
            raise

    async def _models(self, install: list[str], skipped: list[dict[str, str]], report: Callable[..., None]) -> list[str]:
        """Installs the requested models and lists the ones the hub can test, adding why the others can't be to ``skipped``.

        Skip Heavy if Standard failed to install. Its test needs Standard's timings.

        Raises:
            NothingTested: The download needs more space or no model can run.
        """
        await asyncio.to_thread(self._store.refresh)
        if not self._store.fits(install):
            raise NothingTested("Free up space on the hub or choose fewer models")
        for model in install:
            if self._store.installed(model) or (model == HEAVY and not self._store.installed(STANDARD)):
                continue
            report(status="downloading", downloading=model, progress=0.0)
            try:
                await self._store.install(model, lambda fraction: report(progress=fraction))
            except Exception as exc:
                logger.warning("%s could not be installed for the hardware test: %s", model, logs.describe(exc))
                skipped.append({"model": model, "reason": logs.describe(exc)})
        installed = [model for model in MODELS if self._store.installed(model)]
        failures = dict.fromkeys(item["reason"] for item in skipped)
        if STANDARD not in installed and HEAVY in (*installed, *install):
            installed = [model for model in installed if model != HEAVY]
            skipped.append({"model": HEAVY, "reason": NEEDS_STANDARD})
        if not installed:
            raise NothingTested(". ".join(failures or [item["reason"] for item in skipped]) or "Choose at least one model to download and test")
        report(status="running", downloading=None, progress=0.0)
        return installed

    async def _devices(self, models: list[str], skipped: list[dict[str, str]]) -> list[str]:
        """Lists the devices to test, leaving the CPU if a driver stops the others being found."""
        try:
            return await self._call("providers")
        except (ValueError, ProbeStopped) as exc:
            logger.warning("the hardware test could not look for accelerators: %s", exc)
            skipped += [{"model": model, "provider": "accelerator", "reason": str(exc)} for model in models]
            return [CPU.id]

    async def _test(
        self, cameras: list[dict[str, Any]], install: list[str], skipped: list[dict[str, str]], report: Callable[..., None]
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Times every model on every device, adding what fails to ``skipped`` with its reason.

        Returns:
            What the dashboard is told, and the raw readings kept in the file.
        """
        models = await self._models(install, skipped, report)
        measurements: list[dict[str, Any]] = []
        conditions = [await asyncio.to_thread(condition)]
        watching = asyncio.create_task(_watch(conditions))
        try:
            devices = await self._devices(models, skipped)
            for step, (device, model) in enumerate(itertools.product(devices, models)):
                try:
                    await self._measure(model, device, cameras, measurements)
                except (ValueError, ProbeStopped) as exc:
                    logger.warning("the hardware test left out %s on %s: %s", model, device, exc)
                    if not any((item["model"], item["config"]["provider"]) == (model, device) for item in measurements):
                        skipped.append({"model": model, "provider": device, "reason": str(exc)})
                report(progress=(step + 1) / (len(devices) * len(models)))
        finally:
            watching.cancel()
        conditions.append(await asyncio.to_thread(condition))
        candidates = benchmark.worthwhile(
            [
                benchmark.candidate(item["model"], profile, item["config"], item, cameras)
                for item in measurements
                for profile in MODELS[item["model"]]["profiles"]
            ]
        )
        results = {
            "candidates": candidates,
            "recommendations": benchmark.recommend(candidates, cameras),
            "slowed": slowed(conditions),
        }
        return results, {"measurements": measurements, "cores": cpu_allowance(), "conditions": conditions}

    async def _measure(self, model: str, device: str, cameras: list[dict[str, Any]], measurements: list[dict[str, Any]]) -> None:
        """Times one model on one device until fewer threads or more checks at once stop helping.

        Heavy only runs in the arrangement that gave Standard its quickest full
        check, since a single Heavy check can take seconds and they share a
        screen. An accelerator that was slower than the CPU on Standard's second
        model is left out, since Heavy can take longer to compile there than
        the rest of the test takes to run.

        Args:
            model: The model to test.
            device: The provider to run it on.
            cameras: The cameras to test for.
            measurements: Every timing so far, which each arrangement tried is
                added to, so a crash on a later one doesn't lose it.

        Raises:
            ValueError: The model doesn't fit, doesn't load or gives the wrong answers here.
            ProbeStopped: The test process crashed.
        """
        views: list[dict[str, Any]] = []
        for camera in cameras:
            if _view(camera) not in views:
                views.append(_view(camera))
        shapes = cpu_shapes(cpu_allowance(), len(cameras)) if device == CPU.id else device_shapes(len(cameras))
        if model == HEAVY:
            screened = [item for item in measurements if item["model"] == STANDARD]
            here = [item for item in screened if item["config"]["provider"] == device]
            if not here:
                raise ValueError("Heavy needs Standard, which couldn't run here")
            if device != CPU.id and min(here, key=_verify_ms)["verify_ms"] > min(screened, key=_verify_ms)["verify_ms"]:
                raise ValueError("Heavy was skipped here because another device ran Standard's second check faster")
            quickest = min(here, key=lambda item: statistics.fmean(item["first_ms"]) + item["verify_ms"])["config"]
            shapes = iter([(quickest["threads"], quickest["workers"])])
        extra_pct = MODELS[model]["profiles"]["normal"]["extra_pct"]
        best = 0.0
        for threads, workers in shapes:
            config = {"provider": device, "threads": threads, "workers": workers, "profile": "normal"}
            if device == CPU.id or not best:
                copies = workers if device == CPU.id and threads > 1 else 1
                needed = (LOAD_MEMORY + COPY_MEMORY * (copies - 1)) * sum(pinned["bytes"] for stage in MODELS[model]["stages"] for pinned in stage["files"])
                free = available_memory()
                if free is not None and free < needed:
                    if best:
                        break
                    raise ValueError(f"it needs about {needed / 1e6:.0f} MB of free memory. Only {free / 1e6:.0f} MB is available")
                await self._call("open", model, config if device == CPU.id else {**config, "workers": len(cameras)})
            if not best:
                for profile in MODELS[model]["profiles"]:
                    await self._call("validate", profile)
            timing = await self._call("measure", workers, views)
            first_ms = [timing["first_ms"][views.index(_view(camera))] for camera in cameras]
            measurements.append({"model": model, "config": config, **timing, "first_ms": first_ms})
            speed = workers / statistics.fmean(benchmark.check_costs(first_ms, timing["verify_ms"], extra_pct))
            if speed <= best:
                break
            best = speed
