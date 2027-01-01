"""Small test models with the same inputs and outputs as the real ones."""

from __future__ import annotations

import hashlib
import json
from typing import Any

import flatbuffers
import numpy as np
import pytest
from ai_edge_litert import schema_py_generated as tflite

from printguard.engine.detector import MODELS
from printguard.server.model_store import PREVIOUS_FILES

FLOAT, UINT8, INT64 = 1, 2, 7
SIDES = {"light": 256, "standard": 224}
SCREEN_SIDE = 256


def repin(monkeypatch: pytest.MonkeyPatch, contents: dict[str, bytes]) -> None:
    """Pins the test files in place of the release weights."""
    pins = {file: {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()} for file, data in contents.items()}
    for model, spec in MODELS.items():
        stages = [{**stage, "files": [{**pinned, **pins.get(pinned["file"], {})} for pinned in stage["files"]]} for stage in spec["stages"]]
        monkeypatch.setitem(MODELS, model, {**spec, "stages": stages})
    for model, files in PREVIOUS_FILES.items():
        monkeypatch.setitem(PREVIOUS_FILES, model, [{**pinned, **pins.get(pinned["file"], {})} for pinned in files])


def _varint(value: int) -> bytes:
    encoded = b""
    while value > 0x7F:
        encoded += bytes([value & 0x7F | 0x80])
        value >>= 7
    return encoded + bytes([value])


def _message(*fields: tuple[int, int | str | bytes]) -> bytes:
    """Encodes a protobuf message from its field numbers and values."""
    encoded = b""
    for number, value in fields:
        if isinstance(value, int):
            encoded += _varint(number << 3) + _varint(value)
        else:
            data = value.encode() if isinstance(value, str) else value
            encoded += _varint(number << 3 | 2) + _varint(len(data)) + data
    return encoded


def _tensor(name: str, kind: int, shape: tuple[int, ...]) -> bytes:
    sides = _message(*((1, _message((1, side))) for side in shape))
    return _message((1, name), (2, _message((1, _message((1, kind), (2, sides))))))


def _model(given: bytes, returned: bytes, *contents: tuple[int, bytes]) -> bytes:
    graph = _message(*contents, (2, "tiny"), (11, given), (12, returned))
    return _message((1, 8), (7, graph), (8, _message((2, 17))))


def tiny_files(stage: dict[str, Any]) -> dict[str, bytes]:
    """Builds ONNX files that repeat a frame's mean brightness across a stage's outputs.

    A stage of two files gets an encoder that takes the mean and a classifier that repeats it.
    """
    side, outputs = stage["size"], stage["outputs"]
    frame = _tensor("frame", UINT8 if stage["nhwc"] else FLOAT, (1, side, side, 3) if stage["nhwc"] else (1, 3, side, side))
    mean, output = _tensor("mean", FLOAT, ()), _tensor("output", FLOAT, (1, outputs))
    whole = _message((1, "keepdims"), (3, 0), (20, 2))
    as_float = _message((1, "to"), (3, FLOAT), (20, 2))
    encoder = [
        (1, _message((1, "frame"), (2, "pixels"), (4, "Cast"), (5, as_float))),
        (1, _message((1, "pixels"), (2, "mean"), (4, "ReduceMean"), (5, whole))),
    ]
    classifier = [
        (1, _message((1, "mean"), (1, "shape"), (2, "output"), (4, "Expand"))),
        (5, _message((1, 2), (2, INT64), (8, "shape"), (9, b"".join(size.to_bytes(8, "little") for size in (1, outputs))))),
    ]
    files = [pinned["file"] for pinned in stage["files"]]
    models = [_model(frame, output, *encoder, *classifier)] if len(files) == 1 else [_model(frame, mean, *encoder), _model(mean, output, *classifier)]
    return dict(zip(files, models, strict=True))


def _previous_onnx(side: int, axes: tuple[int, ...], returned: tuple[int, ...]) -> bytes:
    mean = _message((1, "axes"), *((8, axis) for axis in axes), (20, 7))
    return _model(
        _tensor("frame", FLOAT, (1, 3, side, side)),
        _tensor("output", FLOAT, returned),
        (1, _message((1, "frame"), (2, "mean"), (4, "ReduceMean"), (5, mean), (5, _message((1, "keepdims"), (3, 0), (20, 2))))),
        (1, _message((1, "mean"), (2, "output"), (4, "Sigmoid"))),
    )


def _previous_tflite(side: int, axes: tuple[int, ...], returned: tuple[int, ...]) -> bytes:
    def tensor(name: str, shape: tuple[int, ...], kind: int = tflite.TensorType.FLOAT32, buffer: int = 0) -> Any:
        made = tflite.TensorT()
        made.name, made.shape, made.type, made.buffer = name.encode(), list(shape), kind, buffer
        return made

    def buffer(data: bytes | None = None) -> Any:
        made = tflite.BufferT()
        made.data = None if data is None else np.frombuffer(data, np.uint8)
        return made

    def code(operator: int) -> Any:
        made = tflite.OperatorCodeT()
        made.builtinCode = made.deprecatedBuiltinCode = operator
        made.version = 1
        return made

    def operation(index: int, inputs: list[int], output: int) -> Any:
        made = tflite.OperatorT()
        made.opcodeIndex, made.inputs, made.outputs = index, inputs, [output]
        return made

    reduce = operation(0, [0, 1], 2)
    reduce.builtinOptionsType, reduce.builtinOptions = tflite.BuiltinOptions.ReducerOptions, tflite.ReducerOptionsT()
    graph = tflite.SubGraphT()
    graph.tensors = [
        tensor("frame", (1, 3, side, side)),
        tensor("axes", (len(axes),), tflite.TensorType.INT32, 1),
        tensor("mean", returned),
        tensor("output", returned),
    ]
    graph.inputs, graph.outputs = [0], [3]
    graph.operators = [reduce, operation(1, [2], 3)]
    model = tflite.ModelT()
    model.version, model.subgraphs = 3, [graph]
    model.operatorCodes = [code(tflite.BuiltinOperator.MEAN), code(tflite.BuiltinOperator.LOGISTIC)]
    model.buffers = [buffer(), buffer(np.array(axes, np.int32).tobytes())]
    builder = flatbuffers.Builder(1024)
    builder.Finish(model.Pack(builder), b"TFL3")
    return bytes(builder.Output())


def previous_files(model: str) -> dict[str, bytes]:
    """Builds a 3.2 model whose score follows a frame's mean brightness, for both runtimes."""

    def preprocessing(side: int) -> dict[str, Any]:
        return {"resize_shortest_edge_px": side, "center_crop_px": side, "normalise_mean": [0.5] * 3, "normalise_std": [0.25] * 3}

    metadata = {
        "name": model.capitalize(),
        "preprocessing": preprocessing(SIDES[model]),
        "screen": {**preprocessing(SCREEN_SIDE), "margin": 0.0},
        "verify": {"threshold": 0.75},
    }
    files = {f"{model}/metadata.json": json.dumps(metadata).encode()}
    for stage in ("model", "screen", "verify") if model == "standard" else ("model",):
        shape = (SCREEN_SIDE, (2, 3), (1, 3)) if stage == "screen" else (SIDES[model], (1, 2, 3), (1,))
        files[f"{model}/{stage}.onnx"] = _previous_onnx(*shape)
        files[f"{model}/{stage}.tflite"] = _previous_tflite(*shape)
    return files


def every_tiny_file() -> dict[str, bytes]:
    """Builds the test files keyed by model path."""
    detectors = {file: data for spec in MODELS.values() for stage in spec["stages"] for file, data in tiny_files(stage).items()}
    return detectors | previous_files("light") | previous_files("standard")
