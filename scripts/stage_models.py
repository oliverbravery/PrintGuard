"""Checks model licences and prepares files for builds and GitHub Releases.

Run without arguments to check the licences in ``models/``.

    uv run --locked scripts/stage_models.py [exports --feed folder] [--bundle folder] [--published]
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path

import httpx

from printguard.server.model_store import asset_name, inventory, matches

ROOT = Path(__file__).resolve().parent.parent / "models"
NOTICES = ("LICENSE.md", "AGPL-3.0.txt", "Apache-2.0.txt", "DINOv3-LICENSE.md")
"""Licences included with the app and the model files."""

UPSTREAM_NOTICES = ROOT.parent / "THIRD_PARTY_NOTICES.md"
"""The notices ``LICENSE.md`` points to for the 3.2 models. Builds already carry it at their root."""

RELEASE_API = "https://api.github.com/repos/oliverbravery/PrintGuard/releases/tags/models-3.3"


def require_licences(root: Path) -> None:
    """Stops unless the licences are in a models folder and its ``LICENSE.md`` sets out terms for every pinned file.

    Args:
        root: The folder of licences.

    Raises:
        SystemExit: A licence is missing or empty, or neither a pinned file nor its folder is named in ``LICENSE.md``.
    """
    texts = {name: (root / name).read_text(encoding="utf-8").strip() for name in NOTICES if (root / name).is_file()}
    if missing := [name for name in NOTICES if not texts.get(name)]:
        sys.exit(f"{root} needs {', '.join(missing)}")
    scope = texts["LICENSE.md"]
    if unnamed := sorted(file for file in inventory() if f"`{file}`" not in scope and f"`{file.partition('/')[0]}/`" not in scope):
        sys.exit("\n  ".join([f"{root / 'LICENSE.md'} sets out no terms for these files:", *unnamed]))


def bundle(root: Path, target: Path) -> None:
    """Copies the licences into the build.

    Args:
        root: The folder of licences.
        target: The folder to write, which mustn't exist yet.
    """
    target.mkdir(parents=True)
    for notice in NOTICES:
        shutil.copyfile(root / notice, target / notice)


def write_feed(root: Path, exports: Path, feed: Path) -> None:
    """Checks the exports and writes the model files and notices for GitHub Releases.

    Args:
        root: The folder of licences.
        exports: The folder holding each pinned file at its path.
        feed: The folder the assets are written to, which mustn't exist yet.

    Raises:
        SystemExit: An export is missing or isn't the pinned file.
    """
    pins = inventory()
    if wrong := [str(exports / file) for file, pinned in pins.items() if not (exports / file).is_file() or not matches(exports / file, pinned)]:
        sys.exit("\n  ".join(["These model files are missing or don't match their pinned hashes:", *wrong]))
    bundle(root, feed)
    shutil.copyfile(UPSTREAM_NOTICES, feed / UPSTREAM_NOTICES.name)
    for file in pins:
        shutil.copyfile(exports / file, feed / asset_name(file))


def require_published() -> None:
    """Checks the published pre-release against the pinned model files.

    Raises:
        SystemExit: The pre-release is unavailable, incomplete or has a mismatched file.
    """
    token = os.environ.get("GITHUB_TOKEN")
    response = httpx.get(RELEASE_API, headers={"Authorization": f"Bearer {token}"} if token else {}, timeout=30, follow_redirects=True)
    if response.status_code != httpx.codes.OK:
        sys.exit(f"{RELEASE_API} answered {response.status_code}, so the app can't be released before its models")
    release = response.json()
    if release["draft"]:
        sys.exit("Publish the models release before releasing the app")
    if not release["prerelease"]:
        sys.exit("The models release must be marked as a pre-release")
    published = {asset["name"]: (asset["size"], asset["digest"]) for asset in release["assets"] if asset["state"] == "uploaded"}
    wrong = [name for file, pinned in inventory().items() if published.get(name := asset_name(file)) != (pinned["bytes"], f"sha256:{pinned['sha256']}")]
    wrong += [name for name in (*NOTICES, UPSTREAM_NOTICES.name) if name not in published]
    if wrong:
        sys.exit("\n  ".join(["These release assets are missing or don't match their pinned hashes:", *wrong]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("exports", type=Path, nargs="?")
    parser.add_argument("--feed", type=Path)
    parser.add_argument("--bundle", type=Path)
    parser.add_argument("--published", action="store_true")
    arguments = parser.parse_args()
    if bool(arguments.exports) != bool(arguments.feed):
        parser.error("exports and --feed go together")
    require_licences(ROOT)
    if arguments.feed:
        write_feed(ROOT, arguments.exports, arguments.feed)
    if arguments.bundle:
        bundle(ROOT, arguments.bundle)
    if arguments.published:
        require_published()
