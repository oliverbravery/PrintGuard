"""Shared fixtures: tests may shrink the watchdog's timing constants
(poll intervals, grace periods) to run fast; restore them afterwards so
test order can never matter.
"""

from pathlib import Path

import pytest
from tiny_models import every_tiny_file, repin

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
    """Installs a small stand-in for each model in the test data directory."""
    data = tmp_path / "data"
    contents = every_tiny_file()
    for file, content in contents.items():
        (data / "models" / file).parent.mkdir(parents=True, exist_ok=True)
        (data / "models" / file).write_bytes(content)
    repin(monkeypatch, contents)
    return data


@pytest.fixture
def unvalidated(monkeypatch: pytest.MonkeyPatch) -> None:
    """Skips the reference frames for tests about what happens around a load."""
    monkeypatch.setattr(detector, "validate", lambda *_: None)
