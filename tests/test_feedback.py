"""What the hub sends the training inbox, held to what the Worker accepts."""

from __future__ import annotations

import email.policy
import json
from email.parser import BytesParser
from typing import Any

from printguard.engine import feedback

EMOJI = "\U0001f600"


def test_a_printer_model_is_trimmed_to_80_characters_not_utf16_units() -> None:
    assert feedback.printer_model(EMOJI * 81) == EMOJI * 80
    assert len(feedback.printer_model("x" * 79 + EMOJI + "y")) == 80


def test_a_printer_model_keeps_its_words_and_loses_control_characters() -> None:
    assert feedback.printer_model("  Prusa \t MK4\x00\n ") == "Prusa MK4"
    assert feedback.printer_model(None) == ""


async def test_the_frame_header_is_plain_ascii_that_decodes_to_the_trimmed_model() -> None:
    sent: dict[str, Any] = {}

    async def http(method: str, url: str, **request: Any) -> tuple[int, Any]:
        sent.update(request)
        return 201, {}

    await feedback.put_frame(http, "token", b"jpeg", {"printer": feedback.printer_model(EMOJI * 100)})

    header = sent["headers"]["X-Frame"]
    assert header.isascii()
    assert len(json.loads(header)["printer"]) == feedback.PRINTER_MODEL_MAX


async def test_a_frame_goes_alone_as_a_jpeg_unless_it_has_context_or_a_trace() -> None:
    sent: list[dict[str, Any]] = []

    async def http(method: str, url: str, **request: Any) -> tuple[int, Any]:
        sent.append(request)
        return 201, {}

    await feedback.put_frame(http, "token", b"jpeg", {})
    await feedback.put_frame(http, "token", b"jpeg\r\n--", {}, context=[b"\x00ctx0", b"ctx1\r\n"], trace=b"\x1f\x8bgz")
    await feedback.put_frame(http, "token", b"jpeg", {}, trace=b"\x1f\x8bgz")

    assert (sent[0]["headers"]["Content-Type"], sent[0]["data"]) == ("image/jpeg", b"jpeg")
    for request, expected in zip(sent[1:], ([("frame", b"jpeg\r\n--"), ("context", b"\x00ctx0"), ("context", b"ctx1\r\n"), ("trace", b"\x1f\x8bgz")], [("frame", b"jpeg"), ("trace", b"\x1f\x8bgz")])):
        content_type = request["headers"]["Content-Type"]
        assert content_type.startswith("multipart/form-data; boundary=")
        message = BytesParser(policy=email.policy.default).parsebytes(f"Content-Type: {content_type}\r\n\r\n".encode() + request["data"])
        assert [(part.get_param("name", header="content-disposition"), part.get_payload(decode=True)) for part in message.iter_parts()] == expected
