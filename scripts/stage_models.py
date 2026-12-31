"""Stages the bundled detector weights, which aren't in git, and writes the models folder a build ships.

With no folder it only checks the weights in ``models/`` and their licences. Every package build
bundles, so nothing else that is in ``models/`` reaches an image or an installer:

    uv run --locked scripts/stage_models.py [folders holding the .onnx files] [--bundle folder]
"""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

from printguard.engine.detector import HEAVY, MODELS
from printguard.server.model_store import matches

ROOT = Path(__file__).resolve().parent.parent / "models"
NOTICES = ("LICENSE.md", "AGPL-3.0.txt", "Apache-2.0.txt", "DINOv3-LICENSE.md")
"""The licences that go wherever the weights go."""

EARLIER_FILES = (
    *(f"{folder}/{file}" for folder in ("legacy", "light", "standard") for file in ("metadata.json", "model.onnx", "model.tflite")),
    "legacy/prototypes.json",
    "standard/screen.onnx",
    "standard/screen.tflite",
    "standard/verify.onnx",
    "standard/verify.tflite",
)
"""The files needed to keep running each earlier model after an update."""


def require_licences(root: Path) -> None:
    """Stops unless the licences are in a models folder and its ``LICENSE.md`` sets out terms for every pinned file.

    Args:
        root: The folder of bundled models.

    Raises:
        SystemExit: A licence is missing or empty, or a weight file isn't named in ``LICENSE.md``.
    """
    texts = {name: (root / name).read_text(encoding="utf-8").strip() for name in NOTICES if (root / name).is_file()}
    if missing := [name for name in NOTICES if not texts.get(name)]:
        sys.exit(f"{root} needs {', '.join(missing)} before any weights are packaged")
    scope = texts["LICENSE.md"]
    pinned = {pinned["file"] for spec in MODELS.values() for stage in spec["stages"] for pinned in stage["files"]}
    if unnamed := sorted(file for file in pinned if f"`{file}`" not in scope):
        sys.exit("\n  ".join([f"{root / 'LICENSE.md'} sets out no terms for these files, so they can't be packaged:", *unnamed]))


def stage(sources: list[Path], root: Path, bundle: Path | None = None) -> None:
    """Checks the licences and every bundled file's pinned size and hash, copying the weights in first if they're from elsewhere.

    Args:
        sources: Folders to copy the weights from, each file from the first that holds it, or none to check the ones in ``root``.
        root: The folder of bundled models.
        bundle: Where to write the folder a build ships, which mustn't exist yet.

    Raises:
        SystemExit: A licence is missing, or a file is missing or isn't the pinned one.
    """
    require_licences(root)
    pins = {pinned["file"]: pinned for spec in MODELS.values() for stage in spec["stages"] for pinned in stage["files"] if not pinned["file"].startswith(f"{HEAVY}/")}
    found = {file: next((folder / Path(file).name for folder in sources if (folder / Path(file).name).is_file()), root / file) for file in pins}
    if wrong := [str(path) for file, path in found.items() if not path.is_file() or not matches(path, pins[file])]:
        sys.exit("\n  ".join(["These model files are missing or don't match their pinned hashes:", *wrong]))
    for file, path in found.items():
        if path != root / file:
            (root / file).parent.mkdir(exist_ok=True)
            shutil.copyfile(path, root / file)
            print(root / file)
    if bundle:
        bundle.mkdir(parents=True)
        for file in (*NOTICES, "catalogue.json", *EARLIER_FILES, *pins):
            (bundle / file).parent.mkdir(exist_ok=True)
            shutil.copyfile(root / file, bundle / file)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("sources", type=Path, nargs="*")
    parser.add_argument("--bundle", type=Path)
    arguments = parser.parse_args()
    stage(arguments.sources, ROOT, arguments.bundle)
