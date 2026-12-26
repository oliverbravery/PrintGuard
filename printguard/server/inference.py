"""Selectable detection models on LiteRT or ONNX Runtime for the hub platform."""

from __future__ import annotations

import asyncio
import ctypes
import importlib
import importlib.util
import json
import logging
import os
import sys
import sysconfig
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import replace
from functools import partial
from pathlib import Path
from typing import Any, Callable, Literal

import numpy as np
import onnxruntime as ort
from ai_edge_litert.interpreter import Interpreter

from ..engine import vision

InferenceRuntime = Literal["auto", "litert", "onnx"]
Model = Callable[[np.ndarray], np.ndarray]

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


def _model_paths(path: Path) -> dict[str, Path]:
    stages = ("model", "screen", "verify") if path.parent.name == "standard" else ("model",)
    return {stage: path.with_stem(stage) for stage in stages}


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

    def __init__(self, model_path: Path) -> None:
        self.skipped: list[str] = []
        self._resources = ExitStack()
        self._paths = _model_paths(model_path)
        self._register_plugins()
        if sys.platform == "win32":
            self._register_windows_providers()

        devices = _execution_devices(ort.get_ep_devices())
        accelerated = [(_device_label(device), partial(self._session_on, [device])) for device in devices]
        if devices:
            logger.info("execution providers offer: %s", ", ".join(label for label, _ in accelerated))
        elif "CoreMLExecutionProvider" in ort.get_available_providers():
            accelerated = [("Apple Core ML", partial(self._session_on, [], CORE_ML_PROVIDERS, CORE_ML_SKIPPED_OPTIMIZERS))]
        for label, build in accelerated:
            self.device = label
            try:
                self._benchmark(build())
                return
            except Exception as exc:
                self.skipped.append(f"{label} cannot run the model, so detection is not using it: {exc}")
        self.device = "ONNX CPU"
        self._benchmark(self._session_on([], [DEFAULT_CPU_PROVIDER]))

    def _session_on(
        self,
        devices: list[ort.OrtEpDevice],
        providers: list[str | tuple[str, dict[str, str]]] | None = None,
        skipped_optimizers: list[str] | None = None,
    ) -> dict[str, ort.InferenceSession]:
        options = ort.SessionOptions()
        options.intra_op_num_threads = 1
        if devices:
            options.add_provider_for_devices(devices, {})
        return {
            stage: ort.InferenceSession(
                str(path), sess_options=options, providers=providers, enable_fallback=0, disabled_optimizers=skipped_optimizers
            )
            for stage, path in self._paths.items()
        }

    def _benchmark(self, sessions: dict[str, ort.InferenceSession]) -> None:
        self._sessions = sessions
        self._inputs = {stage: session.get_inputs()[0] for stage, session in sessions.items()}
        self.measured = _benchmark_stages(self.run, {stage: tuple(info.shape) for stage, info in self._inputs.items()})
        for session in sessions.values():
            session.enable_fallback()

    def _register_plugins(self) -> None:
        _preload_cuda_runtime()
        for module_name in PLUGIN_MODULES:
            if importlib.util.find_spec(module_name) is None:
                continue
            module = importlib.import_module(module_name)
            _register_library(module_name, module.get_library_path())

    def _register_windows_providers(self) -> None:
        if sys.getwindowsversion().build < 26100:
            return
        from winui3.microsoft.windows.applicationmodel.dynamicdependency.bootstrap import initialize
        import winui3.microsoft.windows.ai.machinelearning as winml

        try:
            self._resources.enter_context(initialize())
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

    The model is handed over as bytes: given a path, LiteRT opens it through
    the ANSI code page on Windows and can fail under a user folder whose name
    is outside it.

    Attributes:
        measured: Worker count the processor sustains, and its throughput there.
    """

    runtime = "litert"
    device = "LiteRT CPU"
    skipped: list[str] = []

    def __init__(self, model_path: Path) -> None:
        self._models = {stage: path.read_bytes() for stage, path in _model_paths(model_path).items()}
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


def load_assets(model_dir: Path) -> vision.Assets:
    """Reads a model's preprocessing and scoring from its folder.

    Args:
        model_dir: The folder holding one model's ``metadata.json``, and
            ``prototypes.json`` for a model that gives an embedding.

    Returns:
        The model's assets.
    """
    meta: dict[str, Any] = json.loads((model_dir / "metadata.json").read_text())
    protos = json.loads((model_dir / "prototypes.json").read_text())["prototypes"] if meta["output"] == "embedding" else None
    return vision.assets_from_dicts(meta, protos)


class Inference:
    """Runs one model on the requested runtime at the concurrency it measurably sustains.

    Attributes:
        assets: How the model's frames are prepared and its output read.
        skipped: One message for each accelerator that was offered and passed
            over, whichever runtime was chosen in the end.
    """

    def __init__(self, model_dir: Path, runtime: InferenceRuntime) -> None:
        self.assets = load_assets(model_dir)
        if model_dir.name == "standard":
            meta = json.loads((model_dir / "metadata.json").read_text())
            screen = meta["screen"]
            self._screen_assets = replace(self.assets, size=screen["center_crop_px"], resize_shortest=screen["resize_shortest_edge_px"])
            self._margin = screen["margin"]
            self._verify_threshold = meta["verify"]["threshold"]
        candidates: list[OnnxInference | LiteRtInference] = []
        if runtime in ("auto", "onnx"):
            candidates.append(OnnxInference(model_dir / "model.onnx"))
        if runtime in ("auto", "litert"):
            candidates.append(LiteRtInference(model_dir / "model.tflite"))
        logger.info(
            "inference benchmark of the %s model: %s",
            self.assets.name,
            ", ".join(
                f"{candidate.device} {candidate.measured[1]:.1f} fps across {candidate.measured[0]} workers"
                for candidate in candidates
            ),
        )
        self.skipped = [message for candidate in candidates for message in candidate.skipped]
        selected = max(candidates, key=lambda candidate: candidate.measured[1])
        self.workers, self.capacity_fps = selected.measured
        for candidate in candidates:
            if candidate is not selected:
                candidate.close()
        self._selected = selected
        self.runtime = selected.runtime
        self.device = selected.device
        self._pool = ThreadPoolExecutor(max_workers=self.workers, thread_name_prefix="inference")
        self._running = 0
        self._idle = asyncio.Event()
        self._idle.set()

    async def infer(self, rgb: np.ndarray) -> dict[str, Any]:
        """Prepares one RGB frame for the model, runs it and scores the output.

        The frame counts as in flight from the start, so a switch to another
        model waits for it rather than closing this one under it.

        Args:
            rgb: HxWx3 uint8 frame in RGB channel order.

        Returns:
            The ``vision.classify`` result.
        """
        return vision.classify(await self._run(rgb, self.assets), self.assets)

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
        score = vision.classify(output, self.assets)["defect_score"]
        return 1.0 if score >= self._verify_threshold else score

    async def _run(self, rgb: np.ndarray, assets: vision.Assets, stage: str = "model") -> np.ndarray:
        self._running += 1
        self._idle.clear()
        try:
            tensor = await asyncio.to_thread(vision.preprocess, rgb, assets, whole=stage == "verify")
            return await asyncio.get_running_loop().run_in_executor(self._pool, self._selected.run, tensor, stage)
        finally:
            self._running -= 1
            if not self._running:
                self._idle.set()

    async def drained(self) -> None:
        """Waits until every frame sent to ``infer`` has come back, so closing cannot cut one short."""
        await self._idle.wait()

    def close(self) -> None:
        """Releases the selected model runtime and its worker threads."""
        self._pool.shutdown(wait=False, cancel_futures=True)
        self._selected.close()
