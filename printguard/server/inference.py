"""Selectable detection models on LiteRT or ONNX Runtime for the hub platform."""

from __future__ import annotations

import asyncio
import ctypes
import hashlib
import importlib
import importlib.util
import json
import logging
import os
import queue
import sys
import sysconfig
import threading
import time
from collections.abc import Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable, Literal, Self

import numpy as np
import onnxruntime as ort
from ai_edge_litert.interpreter import Interpreter

from ..engine import detector, logs, vision
from .model_store import model_files

InferenceRuntime = Literal["auto", "litert", "onnx"]
Model = Callable[[np.ndarray], np.ndarray]
Chain = list[tuple[ort.InferenceSession, list[str]]]
"""One stage's sessions in the order they run, each with the names of its inputs."""

BENCHMARK_RUNS = 10
SCALING_GAIN = 1.1
PLUGIN_MODULES = ("onnxruntime_ep_nv_tensorrt_rtx", "onnxruntime_ep_openvino")
CUDA_RUNTIME_LIBRARY = "nvidia/cuda_runtime/lib/libcudart.so.12"
WINDOWS_PROVIDERS = {
    "MIGraphXExecutionProvider",
    "NvTensorRtRtxExecutionProvider",
    "OpenVINOExecutionProvider",
    "QNNExecutionProvider",
    "VitisAIExecutionProvider",
}
DEFAULT_CPU_PROVIDER = "CPUExecutionProvider"
CORE_ML_PROVIDERS = [
    ("CoreMLExecutionProvider", {"ModelFormat": "MLProgram", "MLComputeUnits": "ALL", "RequireStaticInputShapes": "1"}),
    DEFAULT_CPU_PROVIDER,
]
CORE_ML_SKIPPED_OPTIMIZERS = ["MatMulAddFusion"]
DEVICE_PRIORITY = ("GPU", "NPU", "CPU")
SOFTWARE_ADAPTER = (0x1414, 0x8C)
REGISTERED_LIBRARIES: set[str] = set()
CGROUP = Path("/sys/fs/cgroup")
CPU_QUOTA_FILE = CGROUP / "cpu.max"
MEMORY_INFO = Path("/proc/meminfo")
LOAD_MEMORY = 4.0
COPY_MEMORY = 1.5
"""Memory a model needs while it loads, and for each further copy of it, as multiples of its files."""

DEFAULT_THREADS = 4
DEFAULT_WORKERS = 2
MAX_DEVICE_WORKERS = 64
logger = logging.getLogger(__name__)


def _preload_cuda_runtime() -> None:
    """Loads the CUDA runtime that the TensorRT RTX provider library links against.

    The NVIDIA Container Toolkit injects the driver, not the runtime, and the wheel
    carrying `libcudart.so.12` installs it under site-packages where the dynamic linker
    does not look, so the provider library cannot open without it being loaded first.
    """
    library = Path(sysconfig.get_paths()["purelib"], CUDA_RUNTIME_LIBRARY)
    if library.exists():
        ctypes.CDLL(str(library), mode=ctypes.RTLD_GLOBAL)


def _register_library(name: str, path: str) -> bool:
    """Registers a provider library with ONNX Runtime, reporting whether it is usable.

    A provider whose libraries the host cannot supply, such as a GPU image started
    without the drivers passed through, leaves inference on the CPU rather than
    stopping PrintGuard from starting.
    """
    if name in REGISTERED_LIBRARIES:
        return True
    try:
        ort.register_execution_provider_library(name, path)
    except Exception as exc:
        logger.warning("execution provider %s is unavailable: %s", name, exc)
        return False
    REGISTERED_LIBRARIES.add(name)
    return True


def _register_plugins() -> None:
    _preload_cuda_runtime()
    for module_name in PLUGIN_MODULES:
        if importlib.util.find_spec(module_name) is None:
            continue
        module = importlib.import_module(module_name)
        _register_library(module_name, module.get_library_path())


def _register_windows_providers(resources: ExitStack) -> None:
    if sys.getwindowsversion().build < 26100:
        return
    from winui3.microsoft.windows.applicationmodel.dynamicdependency.bootstrap import initialize
    import winui3.microsoft.windows.ai.machinelearning as winml

    try:
        resources.enter_context(initialize())
    except OSError as error:
        logger.warning("Windows ML is unavailable without the Windows App Runtime 2.x: %s", error)
        return
    try:
        providers = [
            provider
            for provider in winml.ExecutionProviderCatalog.get_default().find_all_providers()
            if provider.name in WINDOWS_PROVIDERS
        ]
    except Exception as error:
        logger.warning("Windows ML could not list its providers: %s", error)
        return
    for provider in providers:
        try:
            if provider.ready_state != winml.ExecutionProviderReadyState.READY:
                result = provider.ensure_ready_async().get()
                if result.status != winml.ExecutionProviderReadyResultState.SUCCESS:
                    continue
            library = provider.library_path
        except Exception as error:
            logger.warning("execution provider %s could not be installed: %s", provider.name, error)
            continue
        _register_library(provider.name, library)


def _device_rank(device: ort.OrtEpDevice) -> tuple[int, bool]:
    """Orders one provider device by the throughput its hardware can be expected to reach."""
    return DEVICE_PRIORITY.index(device.device.type.name), device.device.metadata.get("Discrete") != "1"


def _execution_devices(devices: list[ort.OrtEpDevice]) -> list[ort.OrtEpDevice]:
    """Returns the hardware the registered providers offer, fastest first.

    A provider registers one device per piece of hardware it can reach, so a GPU
    missing from this list is one the host's driver never handed to the provider,
    which is the difference between a GPU that is unusable and one that is merely
    slower. ONNX Runtime's own selection policies pick a device without saying which,
    and OpenVINO's meta devices choose again at inference time, so neither can name
    the hardware actually in use: the choice is made here instead, where it is named
    in the `compute` readout and in the log. Microsoft's Basic Render Driver is left
    out, since it is the software adapter Windows falls back to without a GPU driver
    and DirectML ends the process when a session is created on it.
    """
    return sorted(
        (
            device
            for device in devices
            if device.ep_name != DEFAULT_CPU_PROVIDER
            and "ov_meta_device" not in device.ep_metadata
            and (device.device.vendor_id, device.device.device_id) != SOFTWARE_ADAPTER
        ),
        key=_device_rank,
    )


def _device_label(device: ort.OrtEpDevice) -> str:
    """Names the hardware behind a provider device, for example `Intel GPU`."""
    return f"{device.ep_vendor} {device.device.type.name}"


@dataclass(frozen=True)
class Accelerator:
    """One way ONNX Runtime can run a model.

    Attributes:
        id: What a saved configuration calls it.
        label: The hardware's name in the `compute` readout and the log.
        devices: The provider devices a session is pinned to.
        providers: The providers a session names when no device is pinned.
        skipped_optimizers: Graph optimisers the provider cannot live with.
    """

    id: str
    label: str
    devices: list[ort.OrtEpDevice] = field(default_factory=list)
    providers: list[str | tuple[str, dict[str, str]]] | None = None
    skipped_optimizers: list[str] | None = None

    def open(self, model: bytes, options: ort.SessionOptions) -> ort.InferenceSession:
        """Builds a session here, or fails: nothing is retried on the CPU."""
        if self.devices:
            options.add_provider_for_devices(self.devices, {})
        return ort.InferenceSession(
            model, sess_options=options, providers=self.providers, enable_fallback=0, disabled_optimizers=self.skipped_optimizers
        )


CPU = Accelerator("cpu", "ONNX CPU", providers=[DEFAULT_CPU_PROVIDER])


def _accelerators(resources: ExitStack) -> list[Accelerator]:
    """Registers the installed providers and returns the hardware they offer, fastest first.

    Args:
        resources: Holds the provider runtimes open until it is closed.

    Returns:
        Everything but the CPU. Identical cards share an ID, and the first answers to it.
    """
    _register_plugins()
    if sys.platform == "win32":
        _register_windows_providers(resources)
    devices = _execution_devices(ort.get_ep_devices())
    if devices:
        return [
            Accelerator(
                f"{device.ep_name}:{device.device.type.name}:{device.device.vendor_id:04x}:{device.device.device_id:04x}",
                _device_label(device),
                [device],
            )
            for device in devices
        ]
    if "CoreMLExecutionProvider" in ort.get_available_providers():
        return [Accelerator("coreml", "Apple Core ML", providers=CORE_ML_PROVIDERS, skipped_optimizers=CORE_ML_SKIPPED_OPTIMIZERS)]
    return []


def providers() -> list[str]:
    """Lists the provider IDs a detector configuration can name on this host, the CPU first."""
    with ExitStack() as resources:
        return list(dict.fromkeys([CPU.id, *(accelerator.id for accelerator in _accelerators(resources))]))


def cpu_allowance() -> int:
    """Returns how many cores this process may use, under its affinity and any container quota."""
    cores = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count() or 1
    if CPU_QUOTA_FILE.exists():
        quota, period = CPU_QUOTA_FILE.read_text().split()
        if quota != "max":
            cores = min(cores, max(1, int(quota) // int(period)))
    return cores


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


def memory_needed(model: str, copies: int) -> float:
    """Estimates how much memory loading a detector takes.

    Args:
        model: The detector to load.
        copies: How many copies of each stage the workers need between them.

    Returns:
        Bytes to allow for the files, sessions and work buffers.
    """
    return (LOAD_MEMORY + COPY_MEMORY * (copies - 1)) * sum(pinned["bytes"] for stage in detector.MODELS[model]["stages"] for pinned in stage["files"])


def default_config() -> dict[str, Any]:
    """Returns the CPU configuration a detector runs on until a benchmarked one is applied."""
    allowance = cpu_allowance()
    threads = min(DEFAULT_THREADS, allowance)
    return {"provider": CPU.id, "threads": threads, "workers": min(DEFAULT_WORKERS, allowance // threads), "profile": "normal"}


def _throughput(model: Model, tensor: np.ndarray, workers: int) -> float:
    with ThreadPoolExecutor(max_workers=workers) as pool:
        if not all(np.isfinite(output).all() for output in pool.map(lambda _: model(tensor), range(workers))):
            raise ValueError("it returned a non-finite output")
        started = time.perf_counter()
        list(pool.map(lambda _: [model(tensor) for _ in range(BENCHMARK_RUNS)], range(workers)))
        elapsed = time.perf_counter() - started
    return workers * BENCHMARK_RUNS / elapsed


def _measure_concurrency(model: Model, shape: tuple[int, ...]) -> tuple[int, float]:
    """Returns the worker count where throughput stops growing, and that throughput.

    Concurrency is measured rather than derived from the core count because how far
    a runtime scales depends on the execution provider, on whether its Python
    binding releases the GIL, and on any CPU quota the container is under. Doubling
    from one worker and stopping at the first step that fails to pay for itself
    lands on the host's real ceiling in a handful of measurements.
    """
    ceiling = os.cpu_count() or 2
    tensor = np.zeros(shape, dtype=np.float32)
    best, best_fps, workers = 1, 0.0, 1
    while True:
        fps = _throughput(model, tensor, workers)
        if fps < best_fps * SCALING_GAIN:
            return best, best_fps
        best, best_fps = workers, fps
        if workers >= ceiling:
            return best, best_fps
        workers = min(workers * 2, ceiling)


def _benchmark_stages(run: Callable[[np.ndarray, str], np.ndarray], shapes: dict[str, tuple[int, ...]]) -> tuple[int, float]:
    for stage, shape in shapes.items():
        if stage != "model" and not np.isfinite(run(np.zeros(shape, dtype=np.float32), stage)).all():
            raise ValueError(f"{stage} returned a non-finite output")
    return _measure_concurrency(lambda tensor: run(tensor, "model"), shapes["model"])


class OnnxInference:
    """Runs the ONNX model through the fastest execution provider that can run it.

    Every device the providers offer is tried, fastest first, and one that cannot
    build a session or get through the benchmark is skipped with a warning, ending
    on ONNX Runtime's own CPU provider. ONNX Runtime's own fallback is switched off
    while that is decided: it retries on the CPU in silence, which would leave the
    `compute` readout naming hardware the model never ran on.

    Core ML compiles the model on every session rather than into a cache directory.
    Its cache lookup builds the model URL with `NSURL URLWithString`, which yields
    nil for any path holding a space, so a cache under `~/Library/Application
    Support` fails every session it is meant to speed up - and the desktop app,
    which is where that path is used, could not start at all. Compiling costs
    up to 1s per session. ONNX Runtime's MatMulAddFusion is left out there,
    since the reshapes it adds take Core ML 10s to compile in each of
    Standard's TinyViT models, and the hub is frozen while a session builds.

    Attributes:
        device: Name of the hardware the model runs on.
        measured: Worker count the device sustains, and its throughput there.
        skipped: One message for each device that was offered and passed over.
    """

    runtime = "onnx"

    def __init__(self, models: dict[str, bytes]) -> None:
        self.skipped: list[str] = []
        self._resources = ExitStack()
        self._models = models
        accelerators = _accelerators(self._resources)
        if accelerators:
            logger.info("execution providers offer: %s", ", ".join(accelerator.label for accelerator in accelerators))
        for accelerator in accelerators:
            self.device = accelerator.label
            try:
                self._benchmark(self._sessions_on(accelerator))
                return
            except Exception as exc:
                self.skipped.append(f"{self.device} cannot run the model, so detection is not using it: {exc}")
        self.device = CPU.label
        self._benchmark(self._sessions_on(CPU))

    def _sessions_on(self, accelerator: Accelerator) -> dict[str, ort.InferenceSession]:
        sessions = {}
        for stage, model in self._models.items():
            options = ort.SessionOptions()
            options.intra_op_num_threads = 1
            sessions[stage] = accelerator.open(model, options)
        return sessions

    def _benchmark(self, sessions: dict[str, ort.InferenceSession]) -> None:
        self._sessions = sessions
        self._inputs = {stage: session.get_inputs()[0] for stage, session in sessions.items()}
        self.measured = _benchmark_stages(self.run, {stage: tuple(info.shape) for stage, info in self._inputs.items()})
        for session in sessions.values():
            session.enable_fallback()

    def run(self, tensor: np.ndarray, stage: str = "model") -> np.ndarray:
        """Returns the stage's first output for one preprocessed frame."""
        return self._sessions[stage].run(None, {self._inputs[stage].name: tensor})[0][0].copy()

    def close(self) -> None:
        """Releases provider runtimes held for the session lifetime."""
        self._sessions.clear()
        self._resources.close()


class LiteRtInference:
    """Runs the LiteRT model on one single-threaded CPU interpreter per worker thread.

    `Interpreter.invoke` releases the GIL, so interpreters held per thread run
    genuinely in parallel; the `CompiledModel` API does not, and serialises every
    caller onto one core no matter how many workers are given to it.

    Attributes:
        measured: Worker count the processor sustains, and its throughput there.
    """

    runtime = "litert"
    device = "LiteRT CPU"
    skipped: list[str] = []

    def __init__(self, models: dict[str, bytes]) -> None:
        self._models = models
        self._interpreters = threading.local()
        shapes = {}
        for stage, model in self._models.items():
            probe = Interpreter(model_content=model, num_threads=1)
            shapes[stage] = tuple(int(side) for side in probe.get_input_details()[0]["shape"])
        self.measured = _benchmark_stages(self.run, shapes)

    def run(self, tensor: np.ndarray, stage: str = "model") -> np.ndarray:
        """Returns the stage's first output for one preprocessed frame."""
        if not hasattr(self._interpreters, stage):
            interpreter = Interpreter(model_content=self._models[stage], num_threads=1)
            interpreter.allocate_tensors()
            indices = interpreter.get_input_details()[0]["index"], interpreter.get_output_details()[0]["index"]
            setattr(self._interpreters, stage, (interpreter, *indices))
        interpreter, input_index, output_index = getattr(self._interpreters, stage)
        interpreter.set_tensor(input_index, tensor)
        interpreter.invoke()
        return interpreter.get_tensor(output_index)[0].copy()

    def close(self) -> None:
        """Drops the per-thread interpreters."""
        self._interpreters = threading.local()


class DetectorSession:
    """Runs the two stages of one detector on one provider, for any thread that asks.

    Sessions load from the same bytes whose size and digest the hub checks.
    A change to the file after that check can't affect the session.

    ONNX Runtime shares a session's thread pool between concurrent calls. With
    more than one thread each worker therefore gets sessions of its own on the
    CPU. A worker with the CPU to itself can use a second set of sessions
    with more threads once their outputs have matched on the test frames.

    Attributes:
        device: Name of the hardware the detector runs on.
        workers: Calls that run at once. Any more wait their turn.
    """

    def __init__(self, data_dir: Path, model: str, config: dict[str, Any]) -> None:
        """Loads both stages.

        Args:
            data_dir: The hub's data directory.
            model: A detector's ID, as ``detector.MODELS`` names it.
            config: The ``provider`` ID, ``threads`` per call and ``workers``.

        Raises:
            ValueError: If the configuration does not suit this host, a file is
                not the one expected or the provider runs none of a stage.
            OSError: If a file cannot be read.
        """
        cores = os.cpu_count() or 1
        threads = _count(config, "threads", cores)
        self.workers = _count(config, "workers", cores if config["provider"] == CPU.id else MAX_DEVICE_WORKERS)
        self._model = model
        self._stages = detector.MODELS[model]["stages"]
        self._resources = ExitStack()
        self._replicas: queue.LifoQueue[list[Chain] | None] = queue.LifoQueue()
        try:
            accelerator = CPU if config["provider"] == CPU.id else self._accelerator(config["provider"])
            self.device = accelerator.label
            copies = self.workers if accelerator is CPU and threads > 1 else 1
            loaded = [_open_stage(data_dir, stage, accelerator, threads, copies) for stage in self._stages]
        except BaseException:
            self._resources.close()
            raise
        replicas = [list(replica) for replica in zip(*loaded, strict=True)]
        for worker in range(self.workers):
            self._replicas.put(replicas[worker % copies])
        self._alone: dict[int, Chain] = {}
        alone_threads = min(DEFAULT_THREADS, cpu_allowance())
        offered = accelerator is CPU and self.workers > 1 and threads < alone_threads
        self._untested = self._open_alone(data_dir, alone_threads) if offered else {}

    def _open_alone(self, data_dir: Path, threads: int) -> dict[int, Chain]:
        """Loads the extra CPU sessions if there's room.

        Args:
            data_dir: Where the hub keeps the models.
            threads: How many CPU threads a check can use on its own.

        Returns:
            Sessions by stage. An empty result means the memory check or load failed.
        """
        try:
            free = available_memory()
            if free is not None and free < memory_needed(self._model, 1):
                return {}
            return {index: _open_stage(data_dir, stage, CPU, threads, 1)[0] for index, stage in enumerate(self._stages)}
        except Exception as exc:
            logger.warning("%s could not load the extra CPU sessions: %s", self._model, logs.describe(exc))
            return {}

    def _accelerator(self, provider: str) -> Accelerator:
        for accelerator in _accelerators(self._resources):
            if accelerator.id == provider:
                return accelerator
        raise ValueError(f"this computer does not offer {provider}")

    def run_stage(self, index: int, rgb: np.ndarray) -> np.ndarray:
        """Prepares one RGB frame for a stage and runs it.

        If the extra session fails, the worker drops it and retries the same
        frame on its own session.

        Args:
            index: 0 for the stage every frame goes through, 1 for the full check.
            rgb: HxWx3 uint8 frame in RGB channel order.

        Returns:
            The stage's raw output as a flat vector.

        Raises:
            RuntimeError: If the session is closed.
        """
        replica = self._replicas.get()
        try:
            if replica is None:
                raise RuntimeError("the detector is closed")
            frame = detector.preprocess(rgb, self._stages[index])
            if index in self._alone and self._replicas.qsize() == self.workers - 1:
                try:
                    return _run_chain(self._alone[index], frame)
                except Exception as exc:
                    del self._alone[index]
                    logger.warning("%s retrying stage %d on the configured CPU threads: %s", self._model, index, logs.describe(exc))
            return _run_chain(replica[index], frame)
        finally:
            self._replicas.put(replica)

    def validate(self, profiles: Iterable[str], outputs: dict[tuple[str, bytes], np.ndarray]) -> list[str]:
        """Checks the detector and keeps extra threads only where the outputs match.

        Args:
            profiles: The sets of reference decisions to check.
            outputs: Stage outputs for this setup, filled in as each frame runs.

        Returns:
            The profiles that reproduced their reference decisions.

        Raises:
            ValueError: No profile passed.
        """
        untested, self._untested = self._untested, {}
        matched: dict[int, bool] = {}
        compared: set[tuple[str, bytes]] = set()

        def run(index: int, rgb: np.ndarray) -> np.ndarray:
            key = self._stages[index]["name"], hashlib.sha256(np.ascontiguousarray(rgb)).digest()
            if key not in outputs:
                outputs[key] = self.run_stage(index, rgb)
            output = outputs[key]
            if key not in compared and matched.get(index, index in untested):
                compared.add(key)
                try:
                    alone = _run_chain(untested[index], detector.preprocess(rgb, self._stages[index]))
                    matched[index] = np.array_equal(alone, output)
                except Exception as exc:
                    logger.warning("%s could not check the extra CPU sessions: %s", self._model, logs.describe(exc))
                    matched[index] = False
            return output

        valid: list[str] = []
        failure = ""
        for profile in profiles:
            try:
                detector.validate(self._model, profile, run)
            except ValueError as exc:
                failure = failure or str(exc)
            else:
                valid.append(profile)
        if not valid:
            raise ValueError(failure)
        self._alone = {index: untested[index] for index, same in matched.items() if same}
        return valid

    def close(self) -> None:
        """Waits for the calls in flight, then releases the sessions and provider runtimes."""
        for _ in range(self.workers):
            if self._replicas.get() is None:
                break
        self._replicas.put(None)
        self._alone, self._untested = {}, {}
        self._resources.close()


def _count(config: dict[str, Any], name: str, most: int) -> int:
    value = config[name]
    if type(value) is not int or not 1 <= value <= most:
        raise ValueError(f"{name} must be a whole number from 1 to {most} on this computer")
    return value


def _verified_bytes(data_dir: Path, pinned: dict[str, Any]) -> bytes:
    path = data_dir / "models" / pinned["file"]
    if path.exists() and not path.is_file():
        raise ValueError(f"{pinned['file']} is not a file")
    with path.open("rb") as file:
        model = file.read(pinned["bytes"] + 1)
    if len(model) != pinned["bytes"] or hashlib.sha256(model).hexdigest() != pinned["sha256"]:
        raise ValueError(f"{pinned['file']} does not match the model PrintGuard expects")
    return model


def _session(model: bytes, accelerator: Accelerator, threads: int) -> ort.InferenceSession:
    options = ort.SessionOptions()
    options.intra_op_num_threads = threads
    options.inter_op_num_threads = 1
    options.add_session_config_entry("session.intra_op.allow_spinning", "0")
    options.add_session_config_entry("session.inter_op.allow_spinning", "0")
    options.add_session_config_entry("session.record_ep_graph_assignment_info", "1")
    # Without VNNI, x86 can overflow on the detectors' 8-bit weights and shift their scores.
    options.add_session_config_entry("session.x64quantprecision", "1")
    session = accelerator.open(model, options)
    # Kept only for the CPU retry that is switched off, and it is 300 MB for Heavy.
    session._model_bytes = None
    return session


def _open_stage(data_dir: Path, stage: dict[str, Any], accelerator: Accelerator, threads: int, copies: int) -> list[Chain]:
    """Opens the sessions one stage runs, once for each copy its workers need.

    The first file holds the network that does the work, so it alone goes to
    the chosen hardware, which is accepted or refused on it as it was when a
    stage was a single file. A classifier that reads its features is a few
    kilobytes and stays on the CPU. It takes the same threads as the first
    file, because the last bit of Light's scores changes with the thread count.
    """
    verified = [(pinned, _verified_bytes(data_dir, pinned)) for pinned in stage["files"]]
    (first, network), *classifiers = verified
    chains = []
    for _ in range(copies):
        session = _session(network, accelerator, threads)
        if accelerator is not CPU and all(
            subgraph.ep_name == DEFAULT_CPU_PROVIDER for subgraph in session.get_provider_graph_assignment_info()
        ):
            raise ValueError(f"{accelerator.label} runs none of {first['file']}")
        sessions = [session, *(_session(model, CPU, threads) for _, model in classifiers)]
        chains.append([(opened, [given.name for given in opened.get_inputs()]) for opened in sessions])
    return chains


def _run_chain(chain: Chain, frame: np.ndarray) -> np.ndarray:
    """Runs one stage, passing the encoder's outputs to the classifier if separate.

    Args:
        chain: The stage's sessions and input names in order.
        frame: The image prepared for the first session.

    Returns:
        The stage's score followed by its patch map.
    """
    values = [frame]
    for session, names in chain:
        values = session.run(None, dict(zip(names, values, strict=True)))
    return values[0].ravel()


class _Runtime:
    """The worker threads a loaded model runs on, and the frames still on them.

    Attributes:
        name: The model, for the log.
        runtime: ``onnx`` or ``litert``.
        device: Name of the hardware the model runs on.
        workers: Frames that run at once.
        capacity_fps: Frames a second it was measured at, or None if it was not.
        skipped: One message for each accelerator that was offered and passed over.
    """

    name: str
    runtime: str
    device: str
    capacity_fps: float | None = None
    skipped: list[str] = []

    def __init__(self, workers: int) -> None:
        self.workers = workers
        self._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="inference")
        self._running = 0
        self._idle = asyncio.Event()
        self._idle.set()

    @contextmanager
    def in_flight(self) -> Iterator[Self]:
        """Counts a frame as in flight, or a request of several, so a switch to another model waits for it rather than closing this one under it."""
        self._running += 1
        self._idle.clear()
        try:
            yield self
        finally:
            self._running -= 1
            if not self._running:
                self._idle.set()

    async def drained(self) -> None:
        """Waits until every frame in flight has come back, so closing cannot cut one short."""
        await self._idle.wait()

    def close(self) -> None:
        """Stops the worker threads once the frames on them are done."""
        self._pool.shutdown(wait=False, cancel_futures=True)


class DetectorInference(_Runtime):
    """Runs one detector on the configuration it is given, once it has reproduced its reference results."""

    runtime = "onnx"

    def __init__(self, data_dir: Path, model: str, config: dict[str, Any]) -> None:
        """Loads the detector and checks it on this hardware.

        Args:
            data_dir: The hub's data directory.
            model: A detector's ID, as ``detector.MODELS`` names it.
            config: The ``provider``, ``threads``, ``workers`` and ``profile``.

        Raises:
            ValueError: If the configuration or a file is refused, or the
                hardware does not reach the reference decisions.
            OSError: If a file cannot be read.
        """
        self.name, self._profile = model, config["profile"]
        if self._profile not in detector.MODELS[model]["profiles"]:
            raise ValueError(f"{model} has no {self._profile} profile")
        self._session = DetectorSession(data_dir, model, config)
        try:
            self._session.validate([self._profile], {})
        except BaseException:
            self._session.close()
            raise
        self.device = self._session.device
        super().__init__(self._session.workers)

    async def run_stage(self, index: int, rgb: np.ndarray) -> np.ndarray:
        """Runs one stage on a worker thread, as ``DetectorSession.run_stage`` does."""
        with self.in_flight():
            return await asyncio.get_running_loop().run_in_executor(self._pool, self._session.run_stage, index, rgb)

    async def infer(self, rgb: np.ndarray) -> dict[str, Any]:
        """Scores one RGB frame on its own, with no camera's history behind it or left changed.

        Returns:
            The detector's verdict, its score and whether the full check ran.
        """
        with self.in_flight():
            check = detector.Detector(self.name, self._profile)
            full = check.check(await self.run_stage(0, rgb))
            return check.finish(await self.run_stage(1, rgb) if full else None)

    def close(self) -> None:
        """Stops the worker threads and releases the sessions once the calls on them are done."""
        super().close()
        self._session.close()


class Inference(_Runtime):
    """Runs one model on the requested runtime at the concurrency it measurably sustains.

    Attributes:
        assets: How to prepare frames for the model.
        skipped: One message for each accelerator that was offered and passed
            over, whichever runtime was chosen in the end.
    """

    def __init__(self, data_dir: Path, model: str, runtime: InferenceRuntime) -> None:
        """Loads a 3.2 model and measures it.

        Args:
            data_dir: The hub's data directory.
            model: ``light`` or ``standard``.
            runtime: Use ``auto`` to time both runtimes and pick the faster one.

        Raises:
            ValueError: A file failed verification or neither runtime could load the model.
            OSError: If a file cannot be read.
        """
        files = {Path(pinned["file"]).name: _verified_bytes(data_dir, pinned) for pinned in model_files(model)}
        weights = {suffix: {Path(name).stem: data for name, data in files.items() if name.endswith(suffix)} for suffix in (".onnx", ".tflite")}
        meta = json.loads(files["metadata.json"])
        self.name = meta["name"]
        self.assets = vision.assets_from_metadata(meta)
        if model == "standard":
            screen = meta["screen"]
            self._screen_assets = replace(self.assets, size=screen["center_crop_px"], resize_shortest=screen["resize_shortest_edge_px"])
            self._margin = screen["margin"]
            self._verify_threshold = meta["verify"]["threshold"]
        candidates: list[OnnxInference | LiteRtInference] = []
        if runtime in ("auto", "onnx"):
            candidates.append(OnnxInference(weights[".onnx"]))
        if runtime in ("auto", "litert"):
            candidates.append(LiteRtInference(weights[".tflite"]))
        logger.info(
            "inference benchmark of the %s model: %s",
            self.name,
            ", ".join(
                f"{candidate.device} {candidate.measured[1]:.1f} fps across {candidate.measured[0]} workers"
                for candidate in candidates
            ),
        )
        self.skipped = [message for candidate in candidates for message in candidate.skipped]
        selected = max(candidates, key=lambda candidate: candidate.measured[1])
        workers, self.capacity_fps = selected.measured
        for candidate in candidates:
            if candidate is not selected:
                candidate.close()
        self._selected = selected
        self.runtime = selected.runtime
        self.device = selected.device
        super().__init__(workers)

    async def infer(self, rgb: np.ndarray) -> dict[str, Any]:
        """Prepares one RGB frame for the model, runs it and scores the output.

        Args:
            rgb: HxWx3 uint8 frame in RGB channel order.

        Returns:
            The ``vision.classify`` result.
        """
        return vision.classify(await self._run(rgb, self.assets))

    async def screen(self, rgb: np.ndarray) -> bool:
        """Checks whether a quiet scene needs Standard's main detector."""
        output = await self._run(rgb, self._screen_assets, "screen")
        if not np.isfinite(output).all():
            raise ValueError("the model returned a non-finite output")
        return bool(output[1] >= self._margin)

    async def confirm(self, rgb: np.ndarray) -> float:
        """Checks a possible alert against the whole view.

        Returns:
            The highest alert threshold the whole view supports: any of them
            once it passes the model's own check, and its score below that, so
            a monitor set lower is held to its own threshold.
        """
        output = await self._run(rgb, self.assets, "verify")
        score = vision.classify(output)["defect_score"]
        return 1.0 if score >= self._verify_threshold else score

    async def _run(self, rgb: np.ndarray, assets: vision.Assets, stage: str = "model") -> np.ndarray:
        with self.in_flight():
            tensor = await asyncio.to_thread(vision.preprocess, rgb, assets, whole=stage == "verify")
            return await asyncio.get_running_loop().run_in_executor(self._pool, self._selected.run, tensor, stage)

    def close(self) -> None:
        """Releases the selected model runtime and its worker threads."""
        super().close()
        self._selected.close()
