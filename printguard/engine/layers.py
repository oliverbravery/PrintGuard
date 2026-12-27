"""Bounded, on-demand layer context for a confirmed library print."""

from __future__ import annotations

import asyncio
import io
import re
import time
from array import array
from dataclasses import dataclass
from typing import Any

import numpy as np
from PIL import Image, ImageDraw

from . import gcode, vision
from .platform import Platform
from .registry import Printer

MAX_FILE_BYTES = 32 * 1024 * 1024
MAX_RAW_BYTES = 128 * 1024
MAX_SEGMENTS = 1_000_000
MAX_LAYERS = 20_000
MAX_PARSE_S = 8.0
_MOVE = re.compile(rb"^(G0?[0123]|G90|G91|G92|M82|M83)(?!\d)")
_AXIS = re.compile(rb"([XYE])\s*([-+]?(?:\d+(?:\.\d*)?|\.\d+))")


@dataclass
class LayerIndex:
    """Byte and extrusion offsets for each layer, with packed XY line segments.

    A toolpath that cannot be read is kept as an index with no layers, so it is only tried once a print.
    """

    offsets: list[tuple[int, int]]
    lines: array[float]
    unsupported: int | None
    thumbnail: str | None

    def preview(self, layer: int) -> str | None:
        """Draws the expected footprint, highlighting the requested layer.

        Args:
            layer: One-based layer to include through.

        Returns:
            A JPEG data URL or None for empty or unsupported paths.
        """
        start, end = self.offsets[layer - 1][1], self.offsets[layer][1]
        if not end or (self.unsupported and layer >= self.unsupported):
            return None
        points = np.frombuffer(self.lines, dtype=np.float32, count=end).reshape(-1, 2)
        low, high = points.min(axis=0), points.max(axis=0)
        if not (low.min() >= -gcode.MAX_MILLIMETRES and high.max() <= gcode.MAX_MILLIMETRES):
            return None
        edge = vision.VERIFICATION_EDGE
        scale = (edge - 24) / max(float((high - low).max()), 1.0)
        pixels = ((points - (low + high) / 2) * np.array([scale, -scale], dtype=np.float32) + edge / 2).astype(np.int32)
        image = Image.new("RGB", (edge, edge), "white")
        draw = ImageDraw.Draw(image)
        for i, segment in enumerate(pixels.reshape(-1, 4)):
            draw.line(segment.tolist(), fill=(192, 64, 22) if i * 4 >= start else (85, 101, 119), width=2)
        return vision.verification_image(image)


def _thumbnail(data: bytes | None) -> str | None:
    if not data:
        return None
    try:
        with Image.open(io.BytesIO(data), formats=("JPEG", "PNG")) as image:
            if image.width * image.height <= 4096 * 4096:
                return vision.verification_image(image)
    except (OSError, ValueError, Image.DecompressionBombError):
        return None
    return None


def _index(data: bytes, ext: str, thumbnail: bytes | None) -> LayerIndex:
    offsets: list[tuple[int, int]] = []
    lines = array("f")
    unsupported = None
    x = y = e = 0.0
    relative = relative_e = False
    deadline = time.monotonic() + MAX_PARSE_S
    position = 0
    expected_number = None
    with gcode.toolpath(data, ext, MAX_FILE_BYTES) as source:
        for number, line in enumerate(source):
            if number % 4096 == 0 and time.monotonic() > deadline:
                raise ValueError("the toolpath took too long to read")
            if len(line) > MAX_RAW_BYTES:
                raise ValueError("an instruction exceeds the layer budget")
            if line.startswith(b";") and (marker := gcode.LAYER_MARKER.match(line)):
                if len(offsets) >= MAX_LAYERS or (not offsets and gcode.first_layer_offset(line) is None):
                    raise ValueError("unusable layer numbering")
                if not marker["every_layer"]:
                    actual = int(marker["cura"] or marker["simplify"])
                    if expected_number is not None and actual != expected_number:
                        raise ValueError("inconsistent layer numbering")
                    expected_number = actual + 1
                offsets.append((position, len(lines)))
            position += len(line)
            if unsupported or line.startswith(b";"):
                continue
            code = line.partition(b";")[0].strip().upper()
            match = _MOVE.match(code)
            if not match:
                continue
            cmd = match[1]
            if cmd in (b"G90", b"G91"):
                relative = cmd == b"G91"
                continue
            if cmd in (b"M82", b"M83"):
                relative_e = cmd == b"M83"
                continue
            axis = {name: float(value) for name, value in _AXIS.findall(code)}
            if cmd == b"G92":
                x, y, e = axis.get(b"X", x), axis.get(b"Y", y), axis.get(b"E", e)
                continue
            old_x, old_y, old_e = x, y, e
            x = x + axis.get(b"X", 0) if relative else axis.get(b"X", x)
            y = y + axis.get(b"Y", 0) if relative else axis.get(b"Y", y)
            e = e + axis.get(b"E", 0) if relative or relative_e else axis.get(b"E", e)
            if not offsets or e <= old_e:
                continue
            if cmd.endswith((b"2", b"3")) or len(lines) >= MAX_SEGMENTS * 4:
                unsupported = len(offsets)
            elif (x, y) != (old_x, old_y):
                lines.extend((old_x, old_y, x, y))
    offsets.append((position, len(lines)))
    return LayerIndex(offsets, lines, unsupported, _thumbnail(thumbnail))


def _plate_slice(data: bytes, start: int, size: int) -> bytes:
    with gcode.toolpath(data, "3mf", MAX_FILE_BYTES) as stream:
        stream.seek(start)
        return stream.read(size)


async def current(platform: Platform, printer: Printer, *, raw: bool) -> dict[str, Any] | None:
    """Reads the current layer only for a job confirmed by the printer.

    Args:
        platform: Hub services.
        printer: Printer linked to the monitor.
        raw: Whether a worker may read the current layer's G-code.

    Returns:
        A layer reference or None where no trustworthy match exists.
    """
    record = printer.active_print
    state = printer.device_state or {}
    layer = state.get("layer")
    if not record or not layer or record.ext == "bgcode" or record.size > MAX_FILE_BYTES:
        return None
    files = platform.files
    try:
        data = None
        async with printer.indexing:
            if printer.active_print is not record:
                return None
            index = printer.layer_index
            if index is None:
                data = await files.read(record.file_key)
                thumbnail = await files.read_range(record.thumbnail_key, 0, gcode.MAX_BLOCK_BYTES) if record.thumbnail else None
                try:
                    index = await asyncio.to_thread(_index, data, record.ext, thumbnail)
                except ValueError:
                    index = LayerIndex([], array("f"), None, None)
                if printer.active_print is not record:
                    return None
                printer.layer_index = index
        count = len(index.offsets) - 1
        if not 1 <= layer <= count or state.get("layers", count) != count:
            return None
        start = index.offsets[layer - 1][0]
        size = index.offsets[layer][0] - start
        text = None
        if raw and size <= MAX_RAW_BYTES:
            if record.ext == "3mf":
                chunk = await asyncio.to_thread(_plate_slice, data or await files.read(record.file_key), start, size)
            else:
                chunk = await files.read_range(record.file_key, start, size)
            text = chunk.decode("utf-8", "replace")
        preview = await asyncio.to_thread(index.preview, layer)
    except (OSError, ValueError):
        return None
    if printer.active_print is not record or (printer.device_state or {}).get("layer") != layer:
        return None
    return {"layer": layer, "layers": count, "preview": preview, "thumbnail": index.thumbnail, "meta": record.meta, "gcode": text}
