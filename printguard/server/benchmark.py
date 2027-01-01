"""Times the detection models on this hardware, in a process of its own so a test can be stopped mid-check."""

from __future__ import annotations

import asyncio
import hashlib
import itertools
import json
import logging
import multiprocessing
import platform
import signal
import statistics
import threading
import time
import uuid
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from importlib import metadata
from multiprocessing.connection import Connection
from pathlib import Path
from typing import Any, Callable, Iterator

import numpy as np

from ..engine import benchmark, logs, vision
from ..engine.detector import HEAVY, MODELS, STANDARD, Detector, synthetic
from .inference import CPU, MAX_DEVICE_WORKERS, DetectorSession, available_memory, cpu_allowance, memory_needed, providers
from .model_store import ModelStore, _board, _until_stopped

Progress = Callable[[dict[str, Any]], None]

TIMING_REVISION = 4
"""Raise when timings or the rates worked out from them change meaning, so older results are dropped."""

MEASURE_S = 0.75
FULL_CHECKS = 3
"""Full checks each worker makes, since one alone can land either side of a recommendation's limit."""

MEASURE_LIMIT_S = 8.0
"""When a slow device can stop after one full check and its quiet ones."""

QUIET_CHECKS = 4
"""Checks each worker makes on the first model alone for every full one, close to the share seen on saved prints."""

NEEDS_STANDARD = "Heavy's test needs Standard's timings. Install Standard to test it"

STOP_WAIT_S = 2.0
SYNTHETIC_FRAMES = 6
TEST_VIEW = {
    "rotation": 180,
    "crop": {"x": 0.1, "y": 0.1, "w": 0.8, "h": 0.8},
    "brightness": 1.1,
    "contrast": 1.1,
    "sharpness": 0.5,
}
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


def _verify_ms(measurement: dict[str, Any]) -> float:
    return measurement["verify_ms"]


def cpu_shapes(cores: int) -> Iterator[tuple[int, int]]:
    """Lists the threads per check and checks at once worth trying, from the most threads down."""
    threads = cores
    while threads:
        yield threads, cores // threads
        threads //= 2


def device_shapes(limit: int) -> Iterator[tuple[int, int]]:
    """Lists the same for an accelerator, which one CPU thread per check feeds."""
    workers = 1
    while workers < limit:
        yield 1, workers
        workers *= 2
    yield 1, limit


class Probe:
    """Loads one model at a time and times whole checks on it, from the camera's frame to the decision."""

    def __init__(self, data_dir: Path) -> None:
        self._data_dir = data_dir
        self._session: DetectorSession | None = None
        self._model = ""
        self._setup = "", 0, 0
        self._frames = [synthetic(index) for index in range(SYNTHETIC_FRAMES)]
        self._warm: set[int] = set()
        self._outputs: defaultdict[tuple[str, int, int], dict[tuple[str, bytes], np.ndarray]] = defaultdict(dict)

    def providers(self) -> list[str]:
        """Lists the devices that can be tested."""
        return providers()

    def close(self) -> None:
        """Releases the model before the next memory check."""
        if self._session is not None:
            self._session.close()
            self._session = None

    def open(self, model: str, config: dict[str, Any]) -> None:
        """Loads a model, releasing the last one first."""
        self.close()
        self._warm.clear()
        self._session = DetectorSession(self._data_dir, model, config)
        self._model = model
        self._setup = config["provider"], config["threads"], config["workers"]

    def validate(self) -> list[str]:
        """Returns the profiles that passed on this setup.

        Models sharing a stage can reuse its outputs with the same provider,
        thread count and worker count.
        """
        outputs = self._outputs[self._setup]
        kept = {name for name, _ in outputs}
        profiles = self._session.validate(MODELS[self._model]["profiles"], outputs)
        self._warm = {index for index, stage in enumerate(MODELS[self._model]["stages"]) if stage["name"] not in kept}
        return profiles

    def measure(self, workers: int) -> dict[str, float]:
        """Times checks with every worker busy.

        The workers start on a full check together, which is the most they ever
        compete, then mix in quiet ones. Each keeps going until all of them
        have enough, so no check is timed on a machine that's gone quiet. Three
        full checks each are enough, or one on a device too slow for that.

        Args:
            workers: Checks to run at once.

        Returns:
            Mean milliseconds for the first check, verification and a full check,
            plus the longest check seen. The first check includes image adjustments.
        """
        for stage in {0, 1} - self._warm:
            self._session.run_stage(stage, self._frames[0])
        start = threading.Barrier(workers)
        busy = set(range(workers))

        def work(worker: int) -> list[tuple[float, float | None]]:
            detector = Detector(self._model)
            samples: list[tuple[float, float | None]] = []
            try:
                start.wait()
                started = time.perf_counter()
                for count in itertools.count():
                    elapsed = time.perf_counter() - started
                    enough = count > (FULL_CHECKS - 1) * (QUIET_CHECKS + 1) and elapsed >= MEASURE_S
                    if enough or (count > QUIET_CHECKS and elapsed >= MEASURE_LIMIT_S):
                        busy.discard(worker)
                    if not busy:
                        return samples
                    full = worker in busy and count % (QUIET_CHECKS + 1) == 0
                    frame = self._frames[(worker + count) % SYNTHETIC_FRAMES]
                    began = time.perf_counter()
                    rgb = vision.transform(frame, **TEST_VIEW)
                    detector.check(self._session.run_stage(0, rgb), force=full)
                    screened = time.perf_counter()
                    detector.finish(self._session.run_stage(1, rgb) if full else None)
                    finished = time.perf_counter()
                    samples.append(((screened - began) * 1000, (finished - screened) * 1000 if full else None))
            finally:
                busy.discard(worker)

        with ThreadPoolExecutor(workers) as pool:
            try:
                running = pool.map(work, range(workers))
            except BaseException:
                start.abort()
                raise
            samples = [sample for done in running for sample in done]
        return {
            "first_ms": statistics.fmean(first for first, _ in samples),
            "verify_ms": statistics.fmean(verify for _, verify in samples if verify is not None),
            "full_ms": statistics.fmean(first + verify for first, verify in samples if verify is not None),
            "longest_ms": max(first + (verify or 0.0) for first, verify in samples),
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
        """Kills the test process and waits up to STOP_WAIT_S even if cancelled again."""
        self._process.kill()
        await _until_stopped(lambda _: self._process.join(STOP_WAIT_S))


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
        self._state = self._completed or self._blank("idle", "")

    @staticmethod
    def _blank(status: str, run_id: str) -> dict[str, Any]:
        return {
            "status": status,
            "run_id": run_id,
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
            self._state = self._blank("idle", "")

    async def _save(self, identity: str, result: dict[str, Any], diagnostics: dict[str, Any]) -> None:
        """Keeps the last result on disk until the new one is ready to replace it."""
        partial = self._path.with_suffix(".tmp")
        try:
            await _until_stopped(lambda _: partial.write_text(json.dumps({"identity": identity, "result": result, "diagnostics": diagnostics})))
            partial.replace(self._path)
        except OSError as exc:
            logger.warning("the hardware test's result could not be saved: %s", exc)

    def snapshot(self) -> dict[str, Any]:
        """Describes the test that's running, or the last one that finished.

        Failed and cancelled tests keep the last completed results and run ID.
        On failure, ``skipped`` lists the reasons from the failed test.
        """
        return dict(self._state)

    async def run(self, install: list[str], progress: Progress) -> dict[str, Any]:
        """Tests each model on each device and recommends one for every priority.

        Tests installed 3.3 models and downloads only those in ``install``.
        Report the outcome last so the dashboard can apply a result or
        start another test immediately.

        Args:
            install: The models to install first if they're missing.
            progress: Called with the whole benchmark state each time it changes.

        Returns:
            The state it ended in, whose status is ``done`` or ``error``.
        """
        self._state = self._blank("running", uuid.uuid4().hex)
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
                results, diagnostics = await self._test(install, skipped, report)
            finally:
                await self._stop_probe()
            if not results["candidates"]:
                raise NothingTested("None of the models could run on this hardware")
            completed = {**self._state, **results, "skipped": skipped, "status": "done", "progress": 1.0}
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
        """Installs the requested models and records why any were skipped.

        Skip Heavy if Standard failed to install. Its test needs Standard's timings.

        Returns:
            The models the hub can test.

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
        self, install: list[str], skipped: list[dict[str, str]], report: Callable[..., None]
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Times each model on each device and records any failures in ``skipped``.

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
                    await self._measure(model, device, measurements)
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
                benchmark.candidate(item["model"], profile, item["config"], item)
                for item in measurements
                for profile in item["profiles"]
            ]
        )
        results = {
            "candidates": candidates,
            "recommendations": benchmark.recommend(candidates),
            "slowed": slowed(conditions),
        }
        return results, {"measurements": measurements, "cores": cpu_allowance(), "conditions": conditions}

    async def _load(self, model: str, config: dict[str, Any]) -> list[str]:
        """Loads a detector after checking how much memory the last one freed.

        Args:
            model: The detector to test.
            config: The provider, threads and workers to use.

        Returns:
            Profiles that reproduced the reference decisions.

        Raises:
            ValueError: The detector won't fit, failed to load or passed no profile.
            ProbeStopped: The test process stopped.
        """
        await self._call("close")
        needed = memory_needed(model, config["workers"] if config["provider"] == CPU.id and config["threads"] > 1 else 1)
        free = None
        with suppress(OSError):
            free = available_memory()
        if free is not None and free < needed:
            raise ValueError(f"it needs about {needed / 1e6:.0f} MB of free memory. Only {free / 1e6:.0f} MB is available")
        await self._call("open", model, config)
        return await self._call("validate")

    async def _measure(self, model: str, device: str, measurements: list[dict[str, Any]]) -> None:
        """Times each CPU split and increases accelerator concurrency while throughput improves.

        The test skips CPU setups that fail and tries the next split. Heavy
        skips accelerators that ran its shared stage slower on Standard.

        Args:
            model: The model to test.
            device: The provider to run it on.
            measurements: Every timing so far, which each arrangement tried is
                added to, so a crash on a later one doesn't lose it.

        Raises:
            ValueError: No CPU setup worked or the accelerator couldn't run the test.
            ProbeStopped: The test process crashed.
        """
        cores = cpu_allowance()
        limit = min(cores, MAX_DEVICE_WORKERS)
        shapes = cpu_shapes(cores) if device == CPU.id else device_shapes(limit)
        if model == HEAVY:
            screened = [item for item in measurements if item["model"] == STANDARD]
            here = [item for item in screened if item["config"]["provider"] == device]
            if not here:
                raise ValueError("Heavy needs Standard, which couldn't run here")
            if device != CPU.id and min(here, key=_verify_ms)["verify_ms"] > min(screened, key=_verify_ms)["verify_ms"]:
                raise ValueError("Heavy was skipped here because another device ran Standard's second check faster")
        extra_pct = MODELS[model]["profiles"]["normal"]["extra_pct"]
        best = 0.0
        problem = ""
        for threads, workers in shapes:
            config = {"provider": device, "threads": threads, "workers": workers, "profile": "normal"}
            try:
                if device == CPU.id or not best:
                    profiles = await self._load(model, config if device == CPU.id else {**config, "workers": limit})
                timing = await self._call("measure", workers)
            except ValueError as exc:
                if device != CPU.id:
                    raise
                logger.warning("Benchmark skipped %s on %s with %d threads and %d workers: %s", model, device, threads, workers, exc)
                problem = problem or str(exc)
                continue
            measurements.append({"model": model, "config": config, "profiles": profiles, **timing})
            speed = benchmark.throughput(timing, workers, extra_pct)
            if device != CPU.id and speed <= best:
                break
            best = speed
        if problem and not best:
            raise ValueError(problem)
