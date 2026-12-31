"""Stand-ins for the detector weights that aren't in git: small ONNX files with the real inputs and outputs."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import pytest

from printguard.engine.detector import MODELS

REPO_MODELS = Path(__file__).resolve().parent.parent / "models"
FLOAT, UINT8, INT64 = 1, 2, 7


def needs_weights(model: str) -> Any:
    """Parametrises a test with a model, skipping it where the real weights haven't been staged."""
    staged = all((REPO_MODELS / pinned["file"]).is_file() for stage in MODELS[model]["stages"] for pinned in stage["files"])
    return pytest.param(model, marks=pytest.mark.skipif(not staged, reason="run scripts/stage_models.py to test the weights"))


def repin(monkeypatch: pytest.MonkeyPatch, contents: dict[str, bytes]) -> None:
    """Has every detector expect these contents in the files they name."""
    pins = {file: {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()} for file, data in contents.items()}
    for model, spec in MODELS.items():
        stages = [{**stage, "files": [{**pinned, **pins.get(pinned["file"], {})} for pinned in stage["files"]]} for stage in spec["stages"]]
        monkeypatch.setitem(MODELS, model, {**spec, "stages": stages})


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
