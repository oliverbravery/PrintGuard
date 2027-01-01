"""The scheduler on its own: the rate it keeps when some checks are slow, and the caps it never passes."""

from __future__ import annotations

import asyncio
import itertools
import time
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from printguard.engine import registry, scheduler
from printguard.engine.benchmark import RESERVE
from printguard.engine.platform import Frame
from printguard.engine.registry import Camera
from printguard.engine.scheduler import CATCH_UP_INTERVALS, MINUTE_CHECKS_S, STALE_RETRY_S, Scheduler, infer_squares

RGB = np.zeros((8, 8, 3), np.uint8)
QUICK_S, SLOW_S = 0.02, 0.26
CHECKS_S = (SLOW_S, *[QUICK_S] * 4)


class Source:
    """A camera with a new frame every time, unless it's frozen."""

    online = True
    standby = False

    def __init__(self) -> None:
        self.seq = 0
        self.frozen = False

    async def grab(self) -> Frame:
        self.seq += not self.frozen
        return Frame(rgb=RGB, seq=self.seq, ts=time.time())


class Rig:
    """A scheduler over cameras whose checks take the times they're given."""

    def __init__(self, caps: list[float], checks_s: tuple[float, ...], share: float = RESERVE) -> None:
        self.cameras = [Camera(str(index), str(index), {}, 60.0, detect_fps=cap, frame_source=Source()) for index, cap in enumerate(caps)]
        self.started: dict[str, list[float]] = {camera.id: [] for camera in self.cameras}
        self.seen: dict[str, list[float]] = {camera.id: [] for camera in self.cameras}
        self.errors: list[str] = []
        self.fails = False
        durations = {camera.id: itertools.cycle(checks_s) for camera in self.cameras}

        async def evaluate(camera: Camera, rgb: np.ndarray, watching: dict[str, Any]) -> tuple[dict[str, Any], None]:
            self.started[camera.id].append(camera.dispatched_at)
            await asyncio.sleep(next(durations[camera.id]))
            if self.fails:
                raise RuntimeError("broken")
            return {"defect_score": 0.0}, None

        async def record(camera: Camera, frame: Frame, result: dict[str, Any], supports: None) -> None:
            self.seen[camera.id].append(frame.seq)

        registry = SimpleNamespace(schedulable=lambda: self.cameras)
        platform = SimpleNamespace(workers=1, inference_device="fake")
        self.scheduler = Scheduler(platform, registry, lambda camera: {}, evaluate, record, self.errors.append)
        self.scheduler.model = "standard-3.3"
        self.scheduler.capacity_share = share

    async def run(self, seconds: float) -> None:
        ends = time.monotonic() + seconds
        while time.monotonic() < ends:
            await self.scheduler.dispatch()
        async with self.scheduler.drained(1.0):
            pass

    async def check_all(self) -> None:
        for camera in self.cameras:
            camera.next_due = camera.dispatched_at = 0.0
        for _ in self.cameras:
            await self.scheduler.dispatch()
        await asyncio.gather(*self.scheduler._jobs)

    def speeds(self) -> tuple[float, float]:
        stats = self.scheduler.stats()
        return stats["checks_per_second"], stats["checks_per_second_minute"]

    def gaps(self, camera: Camera) -> list[float]:
        return [later - earlier for earlier, later in itertools.pairwise(self.started[camera.id])]


async def test_slow_checks_do_not_cost_a_benchmarked_setup_its_rate() -> None:
    rig = Rig([60.0], CHECKS_S)
    settled = time.monotonic() + 1.5
    await rig.run(5.5)
    promised = RESERVE * len(CHECKS_S) / sum(CHECKS_S)
    assert sum(started >= settled for started in rig.started["0"]) / 4.0 >= 0.85 * promised
    seen = rig.seen["0"]
    assert seen == sorted(set(seen)) and not rig.errors


async def test_catching_up_never_passes_a_cameras_cap() -> None:
    rig = Rig([8.0, 3.0], CHECKS_S)
    await rig.run(4.0)
    for camera in rig.cameras:
        assert len(rig.gaps(camera)) > 5
        assert min(rig.gaps(camera)) >= 1 / camera.effective_fps - 1e-6


async def test_a_failing_check_is_not_retried_past_the_cap() -> None:
    rig = Rig([4.0], (0.0,))
    rig.fails = True
    await rig.run(1.2)
    assert rig.errors and min(rig.gaps(rig.cameras[0])) >= 0.25 - 1e-6


async def test_a_repeated_frame_is_never_checked_and_soon_looked_at_again() -> None:
    rig = Rig([1.0], (0.0,))
    camera = rig.cameras[0]
    camera.frame_source.frozen = True
    camera.last_seq = camera.frame_source.seq
    await rig.scheduler.dispatch()
    await asyncio.gather(*rig.scheduler._jobs)
    assert not rig.started["0"]
    assert camera.next_due <= time.monotonic() + STALE_RETRY_S
    camera.frame_source.frozen = False
    await rig.run(2 * STALE_RETRY_S)
    assert len(rig.seen["0"]) == 1


@pytest.mark.parametrize(("share", "behind"), [(RESERVE, CATCH_UP_INTERVALS), (1.0, 0)])
async def test_only_a_benchmarked_setup_catches_up_and_only_so_far(share: float, behind: int) -> None:
    rig = Rig([10.0], (0.0,), share)
    camera = rig.cameras[0]
    camera.next_due = time.monotonic() - 60.0
    before = time.monotonic()
    await rig.scheduler.dispatch()
    assert before + (1 - behind) * 0.1 <= camera.next_due <= time.monotonic() + (1 - behind) * 0.1
    await asyncio.gather(*rig.scheduler._jobs)


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    clock = SimpleNamespace(now=1000.25)
    fake_time = SimpleNamespace(monotonic=lambda: clock.now)
    monkeypatch.setattr(scheduler, "time", fake_time)
    monkeypatch.setattr(registry, "time", fake_time)
    return clock


async def test_speed_averages_only_the_complete_seconds_since_startup(clock: SimpleNamespace) -> None:
    rig = Rig([60.0], (0.0,))
    await rig.check_all()
    clock.now += 0.5
    await rig.check_all()
    assert rig.speeds() == (0.0, 0.0)
    clock.now += 0.5
    assert rig.speeds() == (2.0, 2.0)
    await rig.check_all()
    assert rig.speeds() == (2.0, 2.0)
    clock.now += 1.0
    assert rig.speeds() == (1.5, 1.5)
    clock.now += 1.0
    assert rig.speeds() == (1.0, 1.0)


async def test_speed_expires_through_idle_seconds_and_long_gaps(clock: SimpleNamespace) -> None:
    rig = Rig([60.0], (0.0,))
    for _ in range(2 * MINUTE_CHECKS_S):
        await rig.check_all()
        clock.now += 1.0
    assert rig.speeds() == (1.0, 1.0)
    assert len(rig.scheduler._checks_by_second) == MINUTE_CHECKS_S + 1
    clock.now += 1.0
    assert rig.speeds() == (0.67, 0.98)
    clock.now += 2.0
    assert rig.speeds() == (0.0, 0.95)
    clock.now += 56.0
    assert rig.speeds() == (0.0, 0.02)
    clock.now += 1.0
    assert rig.speeds() == (0.0, 0.0)
    clock.now += 10_000.0
    await rig.check_all()
    clock.now += 1.0
    assert rig.speeds() == (0.33, 0.02)


async def test_speed_counts_each_camera_frame_once_however_it_is_scored_or_shared(clock: SimpleNamespace) -> None:
    rig = Rig([60.0, 60.0], (0.0,))
    passes: list[str] = []

    class Model:
        async def screen(self, frame: np.ndarray) -> bool:
            passes.append("screen")
            return True

        async def infer(self, frame: np.ndarray) -> dict[str, Any]:
            passes.append("infer")
            return {"defect_score": 0.0}

    async def evaluate(camera: Camera, rgb: np.ndarray, watching: dict[str, Any]) -> tuple[dict[str, Any], dict[str, float]]:
        return await infer_squares(Model(), [rgb] * 3, screen=True), dict.fromkeys(watching, 0.0)

    rig.scheduler._watching = lambda camera: {"first": None, "second": None}
    rig.scheduler._evaluate = evaluate
    await rig.check_all()
    clock.now += 1.0
    assert len(passes) == 12 and not rig.errors
    assert rig.speeds() == (2.0, 2.0)


async def test_speed_leaves_out_duplicate_missing_and_failed_frames(clock: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    rig = Rig([60.0], (0.0,))
    source = rig.cameras[0].frame_source
    await rig.check_all()
    source.frozen = True
    await rig.check_all()
    source.frozen = False
    rig.fails = True
    await rig.check_all()
    rig.fails = False

    async def missing() -> None:
        return None

    async def broken() -> None:
        raise RuntimeError("no frame")

    for grab in (missing, broken):
        monkeypatch.setattr(source, "grab", grab)
        await rig.check_all()
    clock.now += 1.0
    assert len(rig.started["0"]) == 2
    assert rig.speeds() == (1.0, 1.0)
