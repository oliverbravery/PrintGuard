"""Saved state from every earlier release: today's engine starts on it and keeps every record, setting and file."""

from __future__ import annotations

import json
import re
import shutil
from importlib import metadata
from pathlib import Path
from typing import Any

import pytest
from fakes import FakePlatform

from printguard.engine.engine import Engine
from printguard.server import prints
from printguard.server.platform import DiskFileStore
from printguard.server.state_file import StateFile

REPO_ROOT = Path(__file__).resolve().parent.parent
SAVED_STATES = Path(__file__).parent / "saved_states"
REWRITTEN: dict[str, str] = {
    "monitors[].sensitivity": "2.5.0 retired it, since it only ever moved the same line as the alert threshold",
    "cameras[].max_fps": "the stream's frame rate, measured again each time the camera opens",
}


def _lost(saved: Any, resaved: Any, path: str) -> set[str]:
    """Where a value a release saved is missing or different after today's hub saves it again.

    Records are matched by id and named generically, so one REWRITTEN entry covers every record.
    A record that is gone entirely is named by its id, which REWRITTEN can never excuse.

    Args:
        saved: What the release saved at this path.
        resaved: What today's hub saved there.
        path: Where in the state this is, empty at its root.

    Returns:
        Every path whose value did not survive.
    """
    if isinstance(saved, dict) and isinstance(resaved, dict):
        lost: set[str] = set()
        for key, value in saved.items():
            here = f"{path}.{key}" if path else key
            lost |= _lost(value, resaved[key], here) if key in resaved else {here}
        return lost
    if _records(saved) and _records(resaved):
        kept = {record["id"]: record for record in resaved}
        lost = set()
        for record in saved:
            lost |= _lost(record, kept[record["id"]], f"{path}[]") if record["id"] in kept else {f"{path}[{record['id']}]"}
        return lost
    return set() if isinstance(saved, bool) == isinstance(resaved, bool) and saved == resaved else {path}


def _records(value: Any) -> bool:
    """Whether a value is a non-empty list of records with ids."""
    return isinstance(value, list) and bool(value) and all(isinstance(item, dict) and "id" in item for item in value)


@pytest.mark.parametrize("release", sorted(path.name for path in SAVED_STATES.iterdir() if path.is_dir()))
async def test_a_hub_updated_from_an_earlier_release_keeps_everything_it_saved(release: str, tmp_path: Path) -> None:
    """Start drops a record it cannot read and the next save loses it for good.

    So the release's state must load untouched, start with no warning, keep every
    record and stored value through the next save and keep every file it names.
    """
    data = shutil.copytree(SAVED_STATES / release, tmp_path / "data")
    saved = json.loads((data / "state.json").read_text())
    loaded = StateFile(data / "state.json", lambda message, recovered: None).load()
    assert loaded == saved and saved
    platform = FakePlatform()
    platform.version = metadata.version("printguard")
    platform.files = DiskFileStore(data / "prints")
    platform.state = loaded
    kept = sorted(path.name for path in (data / "prints").iterdir())
    engine = Engine(platform)
    await engine.start()
    try:
        engine.save()
        resaved = json.loads(json.dumps(platform.state, allow_nan=False))
        await prints.sweep_orphans(engine, unnamed=True)

        assert engine.startup_warnings == []
        assert not _lost(saved, resaved, "") - REWRITTEN.keys(), f"{release} saved values today's hub loses"
        assert sorted(path.name for path in (data / "prints").iterdir()) == kept, "a starting hub deleted a file a saved print or review names"
    finally:
        await engine.stop()


@pytest.mark.parametrize("release", sorted(path.name for path in SAVED_STATES.iterdir() if path.is_dir()))
async def test_a_hub_updated_before_any_model_is_downloaded_keeps_its_choice_and_fetches_nothing(release: str) -> None:
    platform = FakePlatform()
    platform.state = json.loads((SAVED_STATES / release / "state.json").read_text())
    platform.installed = platform.on_disk = set()
    before = platform.state["settings"].get("model", "standard")
    engine = Engine(platform)
    await engine.start()
    try:
        chosen = engine.settings["model"]
        assert chosen == before
        detection = engine.state_event()["detection"]
        assert detection["loaded"] is None and platform.installs == []
        engine.save()
        assert platform.state["settings"]["model"] == chosen
        assert not any(monitor["watching"] for monitor in engine.state_event()["monitors"])
    finally:
        await engine.stop()


def test_the_newest_release_has_saved_state_to_update_from() -> None:
    """Each release branch captures the release before it with capture.sh."""
    released = re.findall(r"^## \[(\d+\.\d+\.\d+)\]", (REPO_ROOT / "CHANGELOG.md").read_text(), re.M)
    newest = next(version for version in released if version != metadata.version("printguard"))
    assert (SAVED_STATES / newest / "state.json").is_file(), f"run: bash tests/saved_states/capture.sh {newest}"
