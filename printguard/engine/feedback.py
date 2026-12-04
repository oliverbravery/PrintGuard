"""Sends reviewed frames to the training inbox, a Cloudflare Worker.

The Worker issues each hub a token on first use and holds every limit, so this
module only registers, uploads and reports what the Worker said. Frames leave
the hub only when a person has reviewed a print and pressed Send. A frame sent
with context frames or its print's score trace goes as one multipart body,
which the Worker stores as one object.
"""

from __future__ import annotations

import json
import unicodedata
import uuid
from collections.abc import Sequence
from typing import Any

from .adapters import HttpFn

ENDPOINT = "https://printguard-feedback.oliverbravery.uk"
FRAME_BYTES_MAX = 150 * 1024
CONTEXT_BYTES_MAX = 60 * 1024
TRACE_BYTES_MAX = 32 * 1024
FRAMES_PER_DAY = 60
PRINTER_MODEL_MAX = 80
TIMEOUT_S = 20.0


class Refused(Exception):
    """The inbox did not take a frame.

    Attributes:
        code: Why, as the Worker names it, or ``offline`` when it could not be reached.
        retry_at: Wall-clock time the limit resets, when the Worker gave one.
    """

    def __init__(self, code: str, retry_at: float | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.retry_at = retry_at


def printer_model(typed: Any) -> str:
    """Cleans the printer model typed on a printer into what the Worker accepts.

    Args:
        typed: The text as typed, or None.

    Returns:
        The text with whitespace collapsed, control characters removed and no more
        than ``PRINTER_MODEL_MAX`` characters.
    """
    collapsed = " ".join(str(typed or "").split())
    return "".join(char for char in collapsed if unicodedata.category(char) != "Cc")[:PRINTER_MODEL_MAX]


async def _call(http: HttpFn, method: str, path: str, **request: Any) -> Any:
    try:
        status, body = await http(method, f"{ENDPOINT}{path}", timeout=TIMEOUT_S, **request)
    except Exception as exc:
        raise Refused("offline") from exc
    if status >= 300:
        answer = body if isinstance(body, dict) else {}
        raise Refused(str(answer.get("code") or "offline"), answer.get("retry_at"))
    return body


async def register(http: HttpFn) -> str:
    """Asks the inbox for this hub's token.

    Raises:
        Refused: If the network has registered too many hubs today, or the inbox is unreachable.
    """
    return str((await _call(http, "POST", "/register", json={}))["token"])


def bundle(jpeg: bytes, context: Sequence[bytes], trace: bytes | None) -> tuple[str, bytes]:
    """Packs a frame with its context frames and its print's trace as ``multipart/form-data``.

    Args:
        jpeg: The frame.
        context: The recorded frames from before it, each its own ``context`` part, in order.
        trace: The print's gzipped score trace, or None.

    Returns:
        The content type naming the boundary, and the body.
    """
    boundary = uuid.uuid4().hex
    parts = [("frame", "image/jpeg", jpeg), *(("context", "image/jpeg", item) for item in context)]
    if trace is not None:
        parts.append(("trace", "application/gzip", trace))
    body = b"".join(
        f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; filename="{name}"\r\nContent-Type: {kind}\r\n\r\n'.encode() + data + b"\r\n"
        for name, kind, data in parts
    )
    return f"multipart/form-data; boundary={boundary}", body + f"--{boundary}--\r\n".encode()


async def put_frame(http: HttpFn, token: str, jpeg: bytes, details: dict[str, Any], context: Sequence[bytes] = (), trace: bytes | None = None) -> None:
    """Uploads one labelled frame, bundled with its context frames and the print's trace when it has either.

    Args:
        http: Platform HTTP function.
        token: The hub's token from ``register``.
        jpeg: The frame, no larger than ``FRAME_BYTES_MAX``.
        details: The frame's print and frame ids, label, kind, score and
            context, with ``context_offsets`` when ``context`` is sent.
        context: Recorded frames from before it, each no larger than ``CONTEXT_BYTES_MAX``.
        trace: The print's gzipped score trace, no larger than ``TRACE_BYTES_MAX``, or None.

    Raises:
        Refused: If a limit was hit, the token was not recognised or the inbox is unreachable.
    """
    content_type, body = bundle(jpeg, context, trace) if context or trace is not None else ("image/jpeg", jpeg)
    await _call(
        http,
        "PUT",
        "/frame",
        headers={"Authorization": f"Bearer {token}", "Content-Type": content_type, "X-Frame": json.dumps(details)},
        data=body,
    )
