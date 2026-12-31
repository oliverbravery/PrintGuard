"""Packages the downloadable Heavy model with its licences and pins it in the model catalogue.

Run it with the folder holding ``d2dense8.onnx`` and the folder to write the
release assets to. Nothing is uploaded:

    uv run --locked scripts/package_models.py path/to/exports path/to/feed
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import shutil
import sys
from pathlib import Path
from typing import Any

from stage_models import NOTICES, ROOT, require_licences

from printguard.engine.detector import HEAVY, MODELS
from printguard.server.model_store import matches

RELEASE_URL = "https://github.com/oliverbravery/PrintGuard/releases/download/v3.3.0"
PI_5_CHECKS_PER_S = 1.1
"""One camera in the running app on a Pi 5 got 1.14, on the normal profile."""


def pin(path: Path) -> dict[str, Any]:
    """Returns the size and SHA-256 a file is held to."""
    with path.open("rb") as handle:
        return {"bytes": path.stat().st_size, "sha256": hashlib.file_digest(handle, "sha256").hexdigest()}


def compress(source: Path, target: Path) -> None:
    """Gzips a file with no name or time in the header, so the same input and zlib give the same bytes."""
    with source.open("rb") as plain, target.open("wb") as raw:
        with gzip.GzipFile(filename="", mode="wb", compresslevel=6, fileobj=raw, mtime=0) as packed:
            shutil.copyfileobj(plain, packed, 1024 * 1024)


def package(exports: Path, feed: Path, models: Path) -> dict[str, Any]:
    """Writes the release asset, the licences that go with it and the catalogue that pins it.

    Args:
        exports: The folder holding the exported model.
        feed: The folder the release assets are written to.
        models: The folder of bundled models, which holds the licences and takes the catalogue.

    Returns:
        The catalogue.

    Raises:
        SystemExit: The licences aren't all there, or the export isn't the pinned one.
    """
    require_licences(models)
    (pinned,) = MODELS[HEAVY]["stages"][1]["files"]
    weights = exports / Path(pinned["file"]).name
    if not matches(weights, pinned):
        sys.exit(f"{weights} doesn't match its pinned hash")
    feed.mkdir(parents=True, exist_ok=True)
    asset = feed / f"{HEAVY}-{weights.name}.gz"
    compress(weights, asset)
    for notice in NOTICES:
        shutil.copyfile(models / notice, feed / f"{HEAVY}-{notice}")
    entry = {
        "download": {"asset": asset.name, "url": f"{RELEASE_URL}/{asset.name}", **pin(asset)},
        "estimated_fps": {"Raspberry Pi 5": PI_5_CHECKS_PER_S},
    }
    contents = {HEAVY: entry}
    (models / "catalogue.json").write_text(json.dumps(contents, indent=2) + "\n")
    return contents


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("exports", type=Path)
    parser.add_argument("feed", type=Path)
    parser.add_argument("--models", type=Path, default=ROOT)
    arguments = parser.parse_args()
    print(json.dumps(package(arguments.exports, arguments.feed, arguments.models), indent=2))
