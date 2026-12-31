"""Copies the bundled detector weights, which aren't in git, into ``models/``.

With no folder it only checks they're there, which every package build does first:

    uv run --locked scripts/stage_models.py [folder holding the .onnx files]
"""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

from printguard.engine.detector import HEAVY, MODELS
from printguard.server.model_store import matches

ROOT = Path(__file__).resolve().parent.parent / "models"


def stage(source: Path | None, root: Path) -> None:
    """Checks every bundled file against its pinned size and hash, copying them all in if they're from elsewhere.

    Args:
        source: The folder to copy them from, or None to check the ones in ``root``.
        root: The folder of bundled models.

    Raises:
        SystemExit: Any of them is missing or isn't the pinned file.
    """
    bundled = [pinned for model, spec in MODELS.items() if model != HEAVY for stage in spec["stages"] for pinned in stage["files"]]
    files = {root / pinned["file"]: (source / Path(pinned["file"]).name if source else root / pinned["file"], pinned) for pinned in bundled}
    if wrong := [str(path) for path, pinned in files.values() if not path.is_file() or not matches(path, pinned)]:
        sys.exit("\n  ".join(["These model files are missing or don't match their pinned hashes:", *wrong]))
    if source:
        for target, (path, _) in files.items():
            target.parent.mkdir(exist_ok=True)
            shutil.copyfile(path, target)
            print(target)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("source", type=Path, nargs="?")
    stage(parser.parse_args().source, ROOT)
