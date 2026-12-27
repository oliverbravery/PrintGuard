"""One optional build plate photo per print, independent of defect scoring."""

from __future__ import annotations

import asyncio
import time
from collections import Counter
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from .monitors import monitor_on
from .platform import CAMERA_OPEN_WAIT_S, Frame

if TYPE_CHECKING:
    from .engine import Engine
    from .registry import Printer, PrintFile, PrintRun
    from .reviews import Review


@dataclass
class _Pending:
    """A pre-print photo waiting for its monitor to see the job start."""

    camera_id: str
    stage: str
    ts: float
    jpeg: bytes
    record: PrintFile | None


class BedPhotos:
    """Wakes cameras for a single picture and pairs a start picture with the next watched print."""

    def __init__(self, engine: Engine) -> None:
        self.engine = engine
        self.waking: Counter[str] = Counter()
        self.pending: dict[str, _Pending] = {}

    @property
    def automatic(self) -> bool:
        """Whether the hub may take photos without a manual request."""
        return self.engine.settings["feedback"] == "ask" and self.engine.settings["bed_photos"]

    async def fresh(self, camera_id: str) -> Frame | None:
        """Waits for a new frame, leaving inference and other viewers alone."""
        start = time.time()
        self.waking[camera_id] += 1
        self.engine.sync_cameras()
        try:
            async with asyncio.timeout(CAMERA_OPEN_WAIT_S):
                while True:
                    frame = await self.engine.camera_frame(camera_id)
                    if frame and frame.ts >= start:
                        return frame
                    await asyncio.sleep(0.1)
        except TimeoutError:
            return None
        finally:
            self.waking[camera_id] -= 1
            if not self.waking[camera_id]:
                del self.waking[camera_id]
            self.engine.sync_cameras()

    def transition(self, printer: Printer, previous: str | None, status: str, outcome: str | None) -> None:
        """Uses consecutive live observations so a restart or reconnect cannot stand in for a print starting."""
        if not self.automatic or previous == status:
            return
        for monitor in self.engine.monitors.values():
            if monitor["printer_id"] != printer.id or not monitor_on(monitor):
                continue
            mid = monitor["id"]
            if status not in ("preparing", "printing"):
                self.pending.pop(mid, None)
            if previous == "idle" and status == "preparing" and mid not in self.pending:
                self.engine._hold("capture the preparing plate", self._capture(monitor, printer, printer.print_run))
            if previous == "printing" and status == "idle" and outcome == "finished":
                review = self.engine.reviews.running(mid)
                if review and not review.bed:
                    self.engine._hold("capture the finished print", self._capture(monitor, printer, printer.print_run, review))

    def before_start(self, printer: Printer, record: PrintFile) -> None:
        """Uses only frames already captured before the file is sent to the printer."""
        if not self.automatic:
            return
        cutoff = time.time()
        for monitor in self.engine.monitors.values():
            if monitor["printer_id"] == printer.id and monitor_on(monitor):
                self.pending.pop(monitor["id"], None)
                self.engine._hold("keep the bed check", self._before(monitor, record, cutoff))

    def _enabled(self, monitor: dict[str, Any]) -> bool:
        return self.automatic and self.engine.monitors.get(monitor["id"]) is monitor and monitor_on(monitor)

    async def _before(self, monitor: dict[str, Any], record: PrintFile, cutoff: float) -> None:
        frame = await self.engine.camera_frame(monitor["camera_id"])
        if frame and cutoff - 3 <= frame.ts <= cutoff:
            await self._remember(monitor, frame, record)

    async def _capture(self, monitor: dict[str, Any], printer: Printer, run: PrintRun, review: Review | None = None) -> None:
        frame = await self.fresh(monitor["camera_id"])
        if not frame or not self._enabled(monitor) or printer.print_run != run:
            return
        if (printer.device_state or {}).get("status") != ("idle" if review else "preparing"):
            return
        if not review:
            await self._remember(monitor, frame, None)
        elif not review.bed and review.status == "ready":
            await self.engine.reviews.set_bed(review, "finished", frame.ts, frame)
            self.engine.save()

    async def _remember(self, monitor: dict[str, Any], frame: Frame, record: PrintFile | None) -> None:
        jpeg = await self.engine.reviews.jpeg(frame)
        mid = monitor["id"]
        if jpeg and self._enabled(monitor) and (record or mid not in self.pending):
            self.pending[mid] = _Pending(monitor["camera_id"], "before" if record else "preparing", frame.ts, jpeg, record)

    def expire(self) -> None:
        """Forgets starts that never turned into a watched print."""
        for mid, photo in list(self.pending.items()):
            if time.time() - photo.ts >= 30 * 60:
                del self.pending[mid]

    async def attach(self, monitor: dict[str, Any], printer: Printer) -> bool:
        """Consumes a pre-print candidate once, when the printer actually starts printing."""
        mid = monitor["id"]
        candidate = self.pending.pop(mid, None)
        if candidate is None:
            return False
        if candidate.record and printer.active_print is not candidate.record:
            return False
        review = self.engine.reviews.running(mid)
        if review and not review.bed and candidate.camera_id == monitor["camera_id"]:
            await self.engine.reviews.set_bed(review, candidate.stage, candidate.ts, candidate.jpeg)
            return True
        return False
