"""Layer references belong to one confirmed start from the library."""

from __future__ import annotations

import asyncio
import base64
import io
import zipfile
from unittest.mock import Mock

import pytest
from PIL import Image

from fakes import FakePlatform
from printguard.engine import layers, registry, vision
from printguard.engine.registry import Printer, PrintFile

FIRST = b";LAYER_CHANGE\nG1 X0 Y0\nG1 X20 E5\nG1 X22 E4\nG1 E5\nG92 E0\n"
SECOND = b";LAYER_CHANGE\nG91\nM83\nG1 X-2\nG1 Y20 E1\nG90\nM82\nG1 X0 E2\n"
PART = b"G90\nM82\nG1 X50 Y30 E20\nG92 E0\n" + FIRST + SECOND


def started(data: bytes = PART, ext: str = "gcode") -> tuple[FakePlatform, Printer, PrintFile]:
    platform = FakePlatform()
    record = PrintFile("f", "cube", f"cube.{ext}", ext, len(data), [], 0, {"slicer": "OrcaSlicer"})
    platform.files.blobs[record.file_key] = data
    printer = Printer("p", "Workshop", "bambu" if ext == "3mf" else "klipper", {})
    printer.track_print(record, record.filename)
    return platform, printer, record


def printing(layer: int = 1, job: str = "cube.gcode") -> dict:
    return {"status": "printing", "job": job, "layer": layer}


def plate(data: bytes) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("Metadata/plate_2.gcode", b"not the first plate")
        archive.writestr("Metadata/plate_1.gcode", data)
    return buffer.getvalue()


def picture(url: str) -> Image.Image:
    assert url.startswith(vision.JPEG_PREFIX)
    return Image.open(io.BytesIO(base64.b64decode(url.removeprefix(vision.JPEG_PREFIX))))


@pytest.mark.parametrize("reads, prints", [
    (["printing a", "paused a", "printing a"], 1),
    (["printing a", "offline", "printing a"], 1),
    (["preparing", "printing a"], 1),
    (["printing a", "idle a", "idle b", "printing b"], 2),
    (["printing a", "idle", "printing", "printing b"], 2),
    (["printing a", "printing b"], 2),
    (["printing a", "offline", "printing b"], 2),
    (["printing a", "unknown a", "printing a"], 1),
    (["printing a", "unknown b"], 2),
    (["printing a", "preparing a", "printing a"], 2),
    (["paused", "offline", "preparing", "printing"], 2),
])
def test_a_print_is_told_apart_from_the_one_before_it(reads: list[str], prints: int) -> None:
    printer = Printer("p", "Workshop", "klipper", {})
    runs = []
    for read in reads:
        status, _, job = read.partition(" ")
        printer.observe({"status": status, "job": job or None})
        if status not in ("idle", "offline") and printer.print_run not in runs:
            runs.append(printer.print_run)
    assert len(runs) == prints


@pytest.mark.parametrize("status", ["idle", "error", "offline", "unknown", "printing"])
def test_a_link_to_the_library_only_lasts_for_one_confirmed_job(status: str) -> None:
    _, printer, record = started()
    printer.observe({"status": "idle", "job": "previous.gcode"})
    assert printer.active_print is None
    printer.observe({"status": "preparing", "job": record.filename})
    assert printer.active_print is record
    printer.observe({"status": "paused", "job": record.filename})
    assert printer.active_print is record
    printer.observe({"status": status, "job": "other.gcode"})
    printer.observe(printing())
    assert printer.active_print is None
    assert printer.public().get("tracked_print") is None
    assert Printer(**printer.persisted()).active_print is None


def test_a_late_or_different_job_cannot_claim_an_old_start(monkeypatch) -> None:
    _, printer, record = started()
    printer.observe(printing(job="other.gcode"))
    printer.observe(printing())
    assert printer.active_print is None
    monkeypatch.setattr(registry, "START_CONFIRM_S", 0)
    printer.track_print(record, record.filename)
    printer.observe(printing())
    assert printer.active_print is None


@pytest.mark.parametrize("progress", [0, 45])
def test_a_layer_reset_cannot_reuse_the_previous_layer_index(progress: int) -> None:
    _, printer, _ = started()
    printer.observe({**printing(2), "progress": 40})
    run = printer.print_run
    printer.observe({**printing(1), "progress": progress})
    assert (printer.print_run == run) == (progress == 45)
    assert printer.active_print is None


@pytest.mark.parametrize("data", [b";LAYER:0\n;LAYER:2\n", b"; layer 2, Z = 0.5\n", b"G1 X1 E1\n"])
async def test_incomplete_or_missing_layer_markers_cannot_identify_a_layer(data: bytes) -> None:
    platform, printer, _ = started(data)
    printer.observe(printing())
    assert await layers.current(platform, printer, raw=True) is None


async def test_layer_preview_uses_extrusions_through_the_requested_layer_and_only_shares_raw_text_on_request() -> None:
    platform, printer, record = started()
    printer.observe(printing())
    first = await layers.current(platform, printer, raw=False)
    assert first["layer"] == 1 and first["layers"] == 2 and first["gcode"] is None
    assert first["meta"] == record.meta and first["thumbnail"] is None
    image = picture(first["preview"])
    assert image.size == (512, 512)
    assert image.getpixel((250, 256))[2] < 100
    assert image.getpixel((250, 20))[2] > 200
    assert (await layers.current(platform, printer, raw=True))["gcode"] == FIRST.decode()
    printer.observe(printing(2))
    second = await layers.current(platform, printer, raw=True)
    assert second["gcode"] == SECOND.decode()
    image = picture(second["preview"])
    assert image.getpixel((250, 500))[2] > image.getpixel((250, 500))[0]
    assert image.getpixel((250, 12))[0] > image.getpixel((250, 12))[2]
    printer.observe({"status": "idle"})
    assert printer.layer_index is None


async def test_absolute_moves_keep_extrusion_relative_as_klipper_and_bambu_do() -> None:
    platform, printer, _ = started(b"G90\nM83\n;LAYER_CHANGE\nG1 X20 E5\nG91\nG1 Y20 E5\nG90\nG1 X0 E1\nG1 Y0 E1\n")
    printer.observe(printing())
    assert await layers.current(platform, printer, raw=False)
    assert list(printer.layer_index.lines) == [0, 0, 20, 0, 20, 0, 20, 20, 20, 20, 0, 20, 0, 20, 0, 0]


async def test_bambu_subtask_uses_the_stem_and_first_3mf_plate() -> None:
    data = PART.replace(b";LAYER_CHANGE", b"; CHANGE_LAYER")
    platform, printer, record = started(plate(data), "3mf")
    thumb = io.BytesIO()
    Image.new("RGB", (768, 384), "green").save(thumb, "PNG")
    record.thumbnail = "image/png"
    platform.files.blobs[record.thumbnail_key] = thumb.getvalue()
    printer.observe(printing(job="cube"))
    first = await layers.current(platform, printer, raw=True)
    assert first["gcode"].startswith("; CHANGE_LAYER\n")
    assert picture(first["thumbnail"]).size == (512, 256)
    printer.observe(printing(2, "cube"))
    second = await layers.current(platform, printer, raw=True)
    assert second["gcode"] == SECOND.decode().replace("LAYER_CHANGE", " CHANGE_LAYER")


@pytest.mark.parametrize("data", [b";LAYER:0\r\nG1 X2 E3\r\n;LAYER:1\r\n", b"; layer 1, Z = 0.20\nG1 X2 E3\n; layer 2, Z = 0.40\n"])
async def test_numbered_markers_are_one_based_in_the_api(data: bytes) -> None:
    platform, printer, _ = started(data)
    printer.observe(printing())
    first = await layers.current(platform, printer, raw=True)
    assert first["layer"] == 1 and first["layers"] == 2
    assert first["gcode"] == data[:data.rindex(b";")].decode()


@pytest.mark.parametrize("state", [printing(0), printing(3), {**printing(), "layers": 3}, {"status": "printing", "job": "cube.gcode", "progress": 75}])
async def test_no_estimate_from_progress_or_inconsistent_reports(state: dict) -> None:
    platform, printer, _ = started()
    printer.observe(state)
    assert await layers.current(platform, printer, raw=True) is None


async def test_unsupported_arcs_and_oversized_raw_layers_are_withheld() -> None:
    platform, printer, _ = started(FIRST + b"G2 X3 I4 E3\n" + b";\n" * (layers.MAX_RAW_BYTES // 2))
    printer.observe(printing())
    result = await layers.current(platform, printer, raw=True)
    assert result["preview"] is None and result["gcode"] is None


async def test_size_limit_is_checked_before_reading_and_before_inflating(monkeypatch) -> None:
    platform, printer, record = started(plate(PART + b";\n" * 5000), "3mf")
    printer.observe(printing(job="cube"))
    monkeypatch.setattr(layers, "MAX_FILE_BYTES", record.size)
    assert await layers.current(platform, printer, raw=True) is None
    monkeypatch.setattr(platform.files, "read", lambda key: pytest.fail("read an oversized file"))
    record.size += 1
    assert await layers.current(platform, printer, raw=True) is None


async def test_a_reference_is_discarded_if_the_job_finishes_during_a_read(monkeypatch) -> None:
    platform, printer, _ = started()
    printer.observe(printing())

    async def read(key: str) -> bytes:
        printer.observe({"status": "idle"})
        return PART

    monkeypatch.setattr(platform.files, "read", read)
    assert await layers.current(platform, printer, raw=True) is None
    assert printer.layer_index is None


@pytest.mark.parametrize("data", [PART, b";LAYER:0\n;LAYER:2\n"])
async def test_a_file_is_only_read_through_once_a_print(monkeypatch, data: bytes) -> None:
    platform, printer, _ = started(data)
    printer.observe(printing())
    index = Mock(side_effect=layers._index)
    monkeypatch.setattr(layers, "_index", index)
    await asyncio.gather(*(layers.current(platform, printer, raw=False) for _ in range(2)))
    assert bool(await layers.current(platform, printer, raw=False)) == (data is PART)
    index.assert_called_once()
