"""Demand-driven inference scheduling with max-min fair rate allocation.

Capacity is never benchmarked up front: a smoothed estimate of observed
inference latency, a camera's own image adjustments included, continuously
yields the sustainable total rate, which is water-filled across cameras so no
camera is allocated beyond its effective rate (its native frame rate, held to
the cap its user set) and spare capacity flows to cameras that can use it.
Frames are grabbed at dispatch time and identified by sequence, so a frame is
never inferred twice and results always describe the present. A camera cropped
wider than a square is scored square by square, which the latency estimate
takes in like any other cost. A configuration a benchmark picked keeps the
share of the hardware its rates were worked out without, and a camera a slow
check held up there makes up a few intervals on fresh frames, still within its
effective rate.
"""

from __future__ import annotations

import asyncio
import functools
import logging
import math
import time
from collections import deque
from contextlib import asynccontextmanager
from dataclasses import replace
from typing import Any, AsyncIterator, Awaitable, Callable

import numpy as np

from . import logs, vision
from .platform import Frame, Platform, Scorer
from .registry import Camera, CameraRegistry
from .watchdog import Capture, Supports

logger = logging.getLogger(__name__)

LATENCY_SMOOTHING = 0.25
IDLE_POLL_S = 0.25
STALE_RETRY_S = 0.1
CATCH_UP_INTERVALS = 4
ERROR_THROTTLE_S = 30.0
RECENT_CHECKS_S = 3
MINUTE_CHECKS_S = 60

Watching = Callable[[Camera], dict[str, Capture]]
Evaluate = Callable[[Camera, np.ndarray, dict[str, Capture]], Awaitable[tuple[dict[str, Any], Supports]]]
ResultSink = Callable[[Camera, Frame, dict[str, Any], Supports], Awaitable[None]]
ErrorSink = Callable[[str], None]


async def infer_squares(model: Scorer, frames: list[np.ndarray], *, screen: bool = False) -> dict[str, Any]:
    """Scores each square of a frame and answers with the riskiest.

    A defect anywhere in the frame is a defect, so the frame is as risky as
    its worst square.

    Args:
        model: The platform, or the one model it pinned.
        frames: The squares, as ``vision.squares`` gives them, or the whole
            frame when only its middle square is watched.
        screen: Let Standard skip quiet squares when there is no recent detection.

    Returns:
        The classify() result of the square with the highest defect score.
    """
    results = [await model.infer(frame) for frame in frames if not screen or await model.screen(frame)]
    return max(results, key=lambda result: result["defect_score"], default={"prediction": "success", "defect_score": 0.0})


def _interval(camera: Camera) -> float:
    """Seconds between a camera's inferences at the rate it is allocated."""
    return 1.0 / max(0.1, camera.target_fps or camera.effective_fps)


def _ready_at(camera: Camera) -> float:
    """When a camera can next be dispatched, however far behind it is."""
    return max(camera.next_due, camera.dispatched_at + 1.0 / max(0.1, camera.effective_fps))


class Scheduler:
    """Allocates inference slots across registered cameras.

    Attributes:
        model: ID of the model scoring frames, or None to suspend scoring.
    """

    def __init__(self, platform: Platform, registry: CameraRegistry, watching: Watching, evaluate: Evaluate, on_result: ResultSink, on_error: ErrorSink) -> None:
        self._platform = platform
        self._registry = registry
        self._watching = watching
        self._evaluate = evaluate
        self._on_result = on_result
        self._on_error = on_error
        self._last_error_at: dict[str, float] = {}
        self._dispatch_lock = asyncio.Lock()
        self._jobs: set[asyncio.Task[None]] = set()
        self._camera_jobs: dict[str, asyncio.Task[None]] = {}
        self._slots = asyncio.Semaphore(platform.workers)
        self._job_finished = asyncio.Event()
        self._started_at = time.monotonic()
        self._checks_by_second: deque[tuple[int, int]] = deque(maxlen=MINUTE_CHECKS_S + 1)
        self.infer_ms = 0.0
        self.capacity_share = 1.0
        self.model: str | None = None

    def reset(self) -> None:
        """Resets concurrency and latency after the inference runtime changes."""
        self._slots = asyncio.Semaphore(self._platform.workers)
        self.infer_ms = 0.0

    @asynccontextmanager
    async def drained(self, timeout_s: float) -> AsyncIterator[None]:
        """Holds every camera still with no inference in flight, for the inference runtime to be swapped.

        Nothing is dispatched until the block ends, so it must be short. An
        inference cancelled while it drains, as a camera restart does, has
        finished as far as the swap is concerned.

        Args:
            timeout_s: How long the inferences in flight have to come back.

        Raises:
            TimeoutError: If one did not, in which case they are cancelled.
        """
        async with asyncio.timeout(timeout_s) as limit, self._dispatch_lock:
            await asyncio.gather(*self._jobs, return_exceptions=True)
            limit.reschedule(None)
            yield
            self.reset()

    def _schedulable(self) -> list[Camera]:
        return self._registry.schedulable() if self.model else []

    def capacity_fps(self) -> float:
        """Total sustainable inferences per second given observed latency."""
        if self.infer_ms <= 0:
            return 0.0
        return self.capacity_share * self._platform.workers * 1000.0 / self.infer_ms

    def _count_check(self, completed_at: float) -> None:
        second = int(completed_at - self._started_at)
        count = 1
        if self._checks_by_second and self._checks_by_second[-1][0] == second:
            count += self._checks_by_second.pop()[1]
        self._checks_by_second.append((second, count))

    def _checks_per_second(self, current_second: int, window_s: int) -> float:
        complete_seconds = min(window_s, current_second)
        if not complete_seconds:
            return 0.0
        first_second = current_second - complete_seconds
        return sum(count for second, count in self._checks_by_second if first_second <= second < current_second) / complete_seconds

    def stats(self) -> dict[str, Any]:
        """Hub speeds over complete seconds, alongside the scheduler's capacity estimate."""
        current_second = int(time.monotonic() - self._started_at)
        return {
            "inference_device": self._platform.inference_device,
            "infer_ms": round(self.infer_ms, 1),
            "capacity_fps": round(self.capacity_fps(), 2),
            "checks_per_second": round(self._checks_per_second(current_second, RECENT_CHECKS_S), 2),
            "checks_per_second_minute": round(self._checks_per_second(current_second, MINUTE_CHECKS_S), 2),
        }

    def allocate(self) -> None:
        """Water-fills capacity into per-camera target rates.

        Cameras are visited in ascending order of effective rate; each takes
        the smaller of its effective rate and an equal share of what remains,
        releasing any surplus to faster cameras. Until the first latency
        observation exists, targets fall back to effective rates and
        the worker semaphore alone provides backpressure.
        """
        cameras = self._schedulable()
        if not cameras:
            return
        remaining = self.capacity_fps()
        if remaining <= 0:
            for camera in cameras:
                camera.target_fps = camera.effective_fps
            return
        # A camera has one inference in flight, so spare workers cannot keep the reserve free for it.
        alone = math.inf if self.capacity_share == 1.0 else self.capacity_share * 1000.0 / self.infer_ms
        for index, camera in enumerate(sorted(cameras, key=lambda c: c.effective_fps)):
            share = remaining / (len(cameras) - index)
            camera.target_fps = min(camera.effective_fps, share, alone)
            remaining -= camera.target_fps

    def cancel_camera(self, camera: Camera) -> None:
        """Cancels the active inference job of a camera that is restarted or removed."""
        if task := self._camera_jobs.get(camera.id):
            task.cancel()

    def cancel_all(self) -> None:
        """Cancels every inference job, including one whose camera is no longer registered."""
        for task in self._jobs:
            task.cancel()

    async def dispatch(self) -> float:
        """Hands the most overdue camera to a free worker, or waits for one to fall due.

        A camera can be dispatched again once its interval has passed and its
        last inference has come back. Only the first has a known time, so a
        pass that finds nothing due sleeps until the earliest idle camera's
        interval is up or any inference finishes, whichever comes first.
        Sleeping on the idle cameras alone would hold a fast camera that is
        mid-inference to the pace of a slow one beside it. A camera whose rate
        was raised is due within its new interval, not the one it was
        dispatched at. In a benchmarked setup the next interval counts from
        when a camera was due, so it catches up with the reserve.

        Returns:
            Seconds until another pass is worth making, which is always none.
        """
        async with self._dispatch_lock:
            self._job_finished.clear()
            self.allocate()
            now = time.monotonic()
            idle = [c for c in self._schedulable() if not c.inferring]
            for camera in idle:
                camera.next_due = min(camera.next_due, now + _interval(camera))
            due = [c for c in idle if now >= _ready_at(c)]
            if due:
                camera = min(due, key=_ready_at)
                await self._slots.acquire()
                camera.inferring = True
                now = time.monotonic()
                backlog = CATCH_UP_INTERVALS if self.capacity_share < 1.0 else 0
                camera.next_due = max(camera.next_due, now - backlog * _interval(camera)) + _interval(camera)
                task = asyncio.create_task(self._job(camera, now))
                self._jobs.add(task)
                task.add_done_callback(self._jobs.discard)
                self._camera_jobs[camera.id] = task

                def forget(done: asyncio.Task[None]) -> None:
                    if self._camera_jobs.get(camera.id) is done:
                        self._camera_jobs.pop(camera.id)

                task.add_done_callback(forget)
                task.add_done_callback(functools.partial(self._release, camera))
                return 0.0
            wait = min((_ready_at(c) - now for c in idle), default=IDLE_POLL_S)
        try:
            async with asyncio.timeout(min(wait, IDLE_POLL_S)):
                await self._job_finished.wait()
        except TimeoutError:
            pass
        return 0.0

    async def _job(self, camera: Camera, dispatched_at: float) -> None:
        try:
            watching = self._watching(camera)
            frame = await camera.grab()
            if frame is None or frame.seq == camera.last_seq:
                camera.next_due = time.monotonic() + STALE_RETRY_S
                return
            camera.last_seq = frame.seq
            camera.dispatched_at = dispatched_at
            started = time.monotonic()
            view = camera.view()
            rgb = await asyncio.to_thread(vision.transform, frame.rgb, **view)
            if view != camera.view():
                return
            result, supports = await self._evaluate(camera, rgb, watching)
            if view != camera.view():
                return
            elapsed_ms = (time.monotonic() - started) * 1000.0
            self.infer_ms = (
                elapsed_ms
                if not self.infer_ms
                else (1 - LATENCY_SMOOTHING) * self.infer_ms + LATENCY_SMOOTHING * elapsed_ms
            )
            camera.mark_inferred(result)
            self._count_check(camera.last_done)
            await self._on_result(camera, replace(frame, rgb=rgb), result, supports)
        except Exception as exc:
            camera.next_due = time.monotonic() + STALE_RETRY_S
            logger.debug("inference failed on '%s'", camera.name, exc_info=True)
            if time.monotonic() - self._last_error_at.get(camera.id, float("-inf")) > ERROR_THROTTLE_S:
                self._last_error_at[camera.id] = time.monotonic()
                self._on_error(f"inference failed on '{camera.name}': {logs.describe(exc)}")

    def _release(self, camera: Camera, _: asyncio.Task[None]) -> None:
        """Frees a job's worker slot and camera, even for a job cancelled before it ran a step."""
        camera.inferring = False
        self._slots.release()
        self._job_finished.set()
