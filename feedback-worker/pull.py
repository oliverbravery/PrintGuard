# /// script
# requires-python = ">=3.12"
# dependencies = ["boto3==1.43.108", "pillow==12.3.0"]
# ///
"""Empties the training inbox into a local dataset.

Every object is downloaded, decoded with Pillow and written back out as a fresh
JPEG, so nothing a stranger uploaded is ever opened by anything else. The clean
copy lands in ``<out>/<hub>/<print>/<frame>.jpg`` beside a row in
``<out>/frames.jsonl`` carrying its labels (bed.jsonl for bed photos), and the object is then deleted from
the bucket. Grouping by hub and print is what lets a train and test split keep
a whole print on one side.

A frame from 3.1.0 on is a multipart bundle that can also hold up to two
unlabelled frames from earlier in the print, written as ``<frame>_ctx0.jpg``
and ``<frame>_ctx1.jpg``, and the print's score trace, inflated, checked and
written as ``trace.json``. Its row names them under ``context`` and ``trace``.

Run it with ``uv run feedback-worker/pull.py <out>``. It reads an R2 API token
that can read and delete in this one bucket from ``R2_ACCOUNT_ID``,
``R2_ACCESS_KEY_ID`` and ``R2_SECRET_ACCESS_KEY``.
"""

from __future__ import annotations

import argparse
import email.policy
import io
import json
import math
import os
import re
import unicodedata
import zlib
from email.errors import HeaderParseError
from email.header import decode_header, make_header
from email.parser import BytesParser
from pathlib import Path
from typing import Any, Iterator

import boto3
from PIL import Image

BUCKET = "printguard-feedback"
JURISDICTION = "eu"
PIXELS_MAX = 4096 * 4096
JPEG_QUALITY = 92
FRAME_KEY = re.compile(r"[0-9a-f]{32}/[0-9a-f]{12}/[0-9a-f]{12}\.jpg")
BUNDLE_TYPE = re.compile(r"multipart/form-data; boundary=[0-9A-Za-z_-]{1,70}")
FRAME_ID = re.compile(r"[0-9a-f]{12}")
MODEL = re.compile(r"[\w.-]{1,20}", re.ASCII)
TRACE_INFLATED_MAX = 2 * 1024 * 1024
STATUSES = (None, "printing", "preparing", "paused", "idle", "error", "offline", "unknown")
ON_DEFECT = ("none", "pause", "cancel")


def sanitised(raw: bytes) -> bytes | None:
    """Re-encodes an uploaded file as a clean JPEG.

    Args:
        raw: The bytes exactly as they were uploaded.

    Returns:
        A JPEG holding only the decoded pixels, or None if the upload is not an
        image Pillow can decode or one over ``PIXELS_MAX`` pixels.
    """
    try:
        image = Image.open(io.BytesIO(raw))
        if image.width * image.height > PIXELS_MAX:
            return None
        image.load()
    except Exception:
        return None
    clean = io.BytesIO()
    pixels = image.convert("RGB")
    pixels.info.clear()
    pixels.save(clean, "JPEG", quality=JPEG_QUALITY)
    return clean.getvalue()


def labels(metadata: dict[str, str]) -> dict[str, str]:
    """Decodes an object's labels, which R2 hands back RFC 2047 encoded when they are not ASCII, and drops control characters."""
    return {name: _decoded(value) for name, value in metadata.items()}


def _decoded(value: str) -> str:
    """Decodes one label, keeping it as sent when it only looks encoded, such as one naming a charset there isn't or holding broken base64."""
    try:
        decoded = str(make_header(decode_header(value)))
    except (HeaderParseError, LookupError, ValueError):
        decoded = value
    return "".join(char for char in decoded if unicodedata.category(char) != "Cc")


def unbundled(raw: bytes, content_type: str) -> tuple[bytes, list[bytes], bytes | None] | None:
    """Splits a stored object into the frame, its context frames and the print's trace.

    Args:
        raw: The object's bytes.
        content_type: The type the Worker stored it under.

    Returns:
        The frame, its context frames in order and the gzipped trace or None,
        or None for a bundle not shaped as the Worker accepts one.
    """
    if not BUNDLE_TYPE.fullmatch(content_type):
        return raw, [], None
    message = BytesParser(policy=email.policy.default).parsebytes(f"Content-Type: {content_type}\r\n\r\n".encode() + raw)
    parts: dict[str, list[bytes]] = {"frame": [], "context": [], "trace": []}
    for part in message.iter_parts():
        payload = part.get_payload(decode=True)
        name = part.get_param("name", header="content-disposition")
        if name not in parts or not isinstance(payload, bytes):
            return None
        parts[name].append(payload)
    if len(parts["frame"]) != 1 or len(parts["context"]) > 2 or len(parts["trace"]) > 1:
        return None
    return parts["frame"][0], parts["context"], next(iter(parts["trace"]), None)


def checked_trace(gzipped: bytes) -> dict[str, Any] | None:
    """Inflates a print's score trace, at most ``TRACE_INFLATED_MAX`` bytes, and rebuilds it from the fields it should have.

    Returns:
        The trace, or None if it does not inflate or any field is not of its kind.
    """
    inflater = zlib.decompressobj(wbits=zlib.MAX_WBITS | 16)
    try:
        trace = json.loads(inflater.decompress(gzipped, TRACE_INFLATED_MAX))
        if inflater.unconsumed_tail or not inflater.eof or trace["v"] != 1:
            return None
        settings = trace["settings"]
        return {
            "v": 1,
            "started": _number(trace["started"]),
            "ended": _number(trace["ended"]),
            "bucket_s": _number(trace["bucket_s"], 1, math.inf, int),
            "settings": None
            if settings is None
            else {
                "threshold": _number(settings["threshold"], 0, 1),
                "consecutive": _number(settings["consecutive"], 1, 30, int),
                "cooldown_s": _number(settings["cooldown_s"], 0, 600, int),
                "on_defect": _one_of(settings["on_defect"], ON_DEFECT),
                "model": _matching(settings["model"], MODEL),
                **({"standard_vote": settings["standard_vote"]} if isinstance(settings.get("standard_vote"), bool) else {}),
            },
            "alerts": [_matching(alert, FRAME_ID) for alert in trace["alerts"]],
            "buckets": [
                [
                    _number(start, 0, math.inf, int),
                    _number(top, 0, 1),
                    _number(scored, 0, math.inf, int),
                    _number(over, 0, scored, int),
                    _one_of(status, STATUSES),
                    None if progress is None else _number(progress, 0, 100),
                ]
                for start, top, scored, over, status, progress in trace["buckets"]
            ],
        }
    except (zlib.error, ValueError, TypeError, KeyError, RecursionError):
        return None


def _number(value: Any, low: float = 0, high: float = math.inf, kind: type = float) -> Any:
    """Passes a JSON number between ``low`` and ``high``, a whole one when ``kind`` is int.

    Raises:
        ValueError: If it is not one.
    """
    if type(value) not in ((int,) if kind is int else (int, float)) or not low <= value <= high:
        raise ValueError(value)
    return value


def _one_of(value: Any, allowed: tuple[Any, ...]) -> Any:
    """Passes a value that is one of those allowed.

    Raises:
        ValueError: If it is not.
    """
    if value not in allowed:
        raise ValueError(value)
    return value


def _matching(value: Any, pattern: re.Pattern[str]) -> str:
    """Passes a string the whole of which matches ``pattern``.

    Raises:
        ValueError: If it is not one.
    """
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise ValueError(value)
    return value


def inbox(client: Any) -> Iterator[str]:
    """Yields the key of every object waiting in the bucket."""
    for page in client.get_paginator("list_objects_v2").paginate(Bucket=BUCKET):
        for entry in page.get("Contents", []):
            yield entry["Key"]


def cleaned(key: str, stored: dict[str, Any], offsets: str | None) -> tuple[bytes, list[tuple[bytes, float]], dict[str, Any] | None] | None:
    """Checks and cleans every part of a stored object before any of it is written.

    Args:
        key: The object's key.
        stored: The object as S3 returns it.
        offsets: The ``context_offsets`` label, how many seconds before the
            frame each context frame was taken, comma separated.

    Returns:
        The clean frame, each clean context frame with its offset and the
        trace, or None if any part is not what a hub sends.
    """
    if not FRAME_KEY.fullmatch(key):
        return None
    parts = unbundled(stored["Body"].read(), stored.get("ContentType", "image/jpeg"))
    if parts is None:
        return None
    frame, context, gzipped = parts
    try:
        seconds = [float(offset) for offset in offsets.split(",")] if offsets is not None else []
    except ValueError:
        return None
    clean = [sanitised(jpeg) for jpeg in (frame, *context)]
    trace = checked_trace(gzipped) if gzipped is not None else None
    if None in clean or len(seconds) != len(context) or (gzipped is not None and trace is None):
        return None
    return clean[0], list(zip(clean[1:], seconds)), trace


def pull(client: Any, out: Path) -> tuple[int, int]:
    """Moves every waiting frame into the dataset directory.

    Args:
        client: An S3 client for the bucket's jurisdiction.
        out: The dataset directory.

    Returns:
        How many frames were kept and how many were discarded as undecodable. An
        object that expired between the listing and the download is skipped with
        a note and counted as neither.
    """
    kept = discarded = 0
    out.mkdir(parents=True, exist_ok=True)
    with (out / "frames.jsonl").open("a") as frames:
        for key in list(inbox(client)):
            try:
                stored = client.get_object(Bucket=BUCKET, Key=key)
            except client.exceptions.NoSuchKey:
                print(f"{key} expired before it could be pulled, skipped")
                continue
            meta = labels(stored["Metadata"])
            unpacked = cleaned(key, stored, meta.pop("context_offsets", None))
            if unpacked is None:
                discarded += 1
            else:
                clean, context, trace = unpacked
                hub, print_id, name = key.split("/")
                target = out / hub / print_id / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(clean)
                context_rows = []
                for slot, (jpeg, offset) in enumerate(context):
                    path = target.with_name(f"{target.stem}_ctx{slot}.jpg")
                    path.write_bytes(jpeg)
                    context_rows.append({"file": str(path.relative_to(out)), "offset_s": offset})
                trace_path = target.with_name("trace.json")
                if trace is not None:
                    trace_path.write_text(json.dumps(trace))
                row = {
                    **meta,
                    "hub": hub,
                    "print": print_id,
                    "file": str(target.relative_to(out)),
                    "uploaded": stored["LastModified"].isoformat(),
                    "context": context_rows or None,
                    "trace": str(trace_path.relative_to(out)) if trace is not None else None,
                }
                line = json.dumps({field: value for field, value in row.items() if value is not None}) + "\n"
                if meta.get("kind") == "bed":
                    with (out / "bed.jsonl").open("a") as beds:
                        beds.write(line)
                else:
                    frames.write(line)
                    frames.flush()
                kept += 1
            client.delete_object(Bucket=BUCKET, Key=key)
    _keep_latest_rows(out / "frames.jsonl")
    if (out / "bed.jsonl").exists():
        _keep_latest_rows(out / "bed.jsonl")
    return kept, discarded


def _keep_latest_rows(path: Path) -> None:
    """Leaves one row for each file, the newest, since a frame sent again after a pull replaces its JPEG."""
    latest = {json.loads(row)["file"]: row for row in path.read_text().splitlines()}
    path.write_text("".join(f"{row}\n" for row in latest.values()))


def main() -> None:
    """Pulls the inbox into the directory named on the command line."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("out", type=Path, help="the dataset directory")
    client = boto3.client(
        "s3",
        endpoint_url=f"https://{os.environ['R2_ACCOUNT_ID']}.{JURISDICTION}.r2.cloudflarestorage.com",
        aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"],
        aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"],
        region_name="auto",
    )
    kept, discarded = pull(client, parser.parse_args().out)
    print(f"kept {kept} frames, discarded {discarded}")


if __name__ == "__main__":
    main()
