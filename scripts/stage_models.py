"""Copies the bundled detector weights, which aren't in git, from a local folder into ``models/``.

    uv run --locked scripts/stage_models.py <folder holding the .onnx files>
"""

from __future__ import annotations

import hashlib
import shutil
import sys
from pathlib import Path

from printguard.engine.detector import MODELS

BUNDLED = ("light-3.3", "standard-3.3")


def main() -> None:
    """Checks every file against its pinned size and hash, then copies them all."""
    source, root = Path(sys.argv[1]), Path(__file__).resolve().parent.parent / "models"
    stages = [stage for model in BUNDLED for stage in MODELS[model]["stages"]]
    for stage in stages:
        data = (source / Path(stage["file"]).name).read_bytes()
        if len(data) != stage["bytes"] or hashlib.sha256(data).hexdigest() != stage["sha256"]:
            sys.exit(f"{stage['file']} doesn't match its pinned hash")
    for stage in stages:
        target = root / stage["file"]
        target.parent.mkdir(exist_ok=True)
        shutil.copyfile(source / target.name, target)
        print(target)


if __name__ == "__main__":
    main()
