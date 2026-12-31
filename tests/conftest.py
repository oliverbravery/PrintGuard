"""Shared fixtures: tests may shrink the watchdog's timing constants
(poll intervals, grace periods) to run fast; restore them afterwards so
test order can never matter.
"""

from pathlib import Path

import pytest
from tiny_models import REPO_MODELS, repin, tiny_files

from printguard.engine import detector, watchdog

_TIMING_DEFAULTS = {
    name: getattr(watchdog, name)
    for name in (
        "DEVICE_POLL_S",
        "NOTIFY_COOLDOWN_S",
        "WATCH_TICK_S",
        "GRACE_MIN_S",
        "STALL_GRACE_S",
        "REPEAT_EVERY_S",
        "RESTART_AFTER_S",
        "RESTART_COOLDOWN_S",
        "COVERAGE_SAMPLES",
        "ACT_ATTEMPTS",
        "ACT_RETRY_S",
    )
}


@pytest.fixture(autouse=True)
def restore_timing_constants():
    yield
    for name, value in _TIMING_DEFAULTS.items():
        setattr(watchdog, name, value)


@pytest.fixture
def tiny_models(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A models folder that loads without the detector weights, which aren't in git."""
    models = tmp_path / "tiny-models"
    contents = {file: data for spec in detector.MODELS.values() for stage in spec["stages"] for file, data in tiny_files(stage).items()}
    for file, data in contents.items():
        (models / file).parent.mkdir(parents=True, exist_ok=True)
        (models / file).write_bytes(data)
    for shared in ("legacy", "light", "standard", "catalogue.json"):
        (models / shared).symlink_to(REPO_MODELS / shared)
    repin(monkeypatch, contents)
    return models


@pytest.fixture
def unvalidated(monkeypatch: pytest.MonkeyPatch) -> None:
    """Skips the reference frames for tests about what happens around a load."""
    monkeypatch.setattr(detector, "validate", lambda *_: None)
