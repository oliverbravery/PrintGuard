"""Defect response, covering streak detection, printer actions, notifications
and the health watchdog that keeps failures loud.

Nothing in the alert path fails silently. Failed printer actions, failed
notification deliveries and dropped-out cameras or printer services all
emit protocol events, and sustained outages are pushed through the
configured notifiers so the user hears about them away from the dashboard.
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import itertools
import logging
import time
from collections import deque
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable, Coroutine, Iterable, NamedTuple

from . import logs, verification
from .bounds import clamp
from .integrations import INTEGRATIONS, DeviceAction, DeviceState, DeviceStatus
from .monitors import ENDED_STATUSES, ON_DEFECT, defect_action, monitor_on, monitor_watching
from .platform import Frame

if TYPE_CHECKING:
    from .engine import Engine
    from .registry import Camera, Printer, PrintRun

logger = logging.getLogger(__name__)

DEVICE_POLL_S = 5.0
NOTIFY_COOLDOWN_S = 30.0
WATCH_TICK_S = 2.0
GRACE_DEFAULT_S = 120.0
GRACE_MIN_S = 30.0
GRACE_MAX_S = 900.0
REPEAT_EVERY_S = 1800.0
RESTART_AFTER_S = 15.0
RESTART_COOLDOWN_S = 60.0
RECOVER_HOLD_S = 60.0
FLAP_HOLD_MAX_S = 900.0
STALL_GRACE_S = 30.0
COVERAGE_WINDOW_S = 600.0
COVERAGE_SAMPLES = int(COVERAGE_WINDOW_S / WATCH_TICK_S)
COVERAGE_MIN = 0.9
ACT_ATTEMPTS = 3
ACT_RETRY_S = 1.0
ACT_FAILED_COOLDOWN_S = 30.0
ACT_DEADLINE_S = 45.0
CLOSE_PUSH_S = 5.0
CONFIRM_GAP_S = 2.0
CONFIRM_WINDOW_S = 20.0
"""How long after the frame that set an alert off another one can confirm it, from ``CONFIRM_GAP_S`` on."""


def clamp_grace(seconds: Any) -> float:
    """Clamps the configured fault grace period to a range that stays safe.

    The floor keeps a fault from going unreported for long enough to matter and
    the ceiling stops the grace period being turned into an off switch: an
    unwatched print is the one thing the user always has to hear about.

    Args:
        seconds: The grace period the user asked for.

    Returns:
        The grace period the watchdog will actually apply.
    """
    return clamp("fault_grace_s", seconds, GRACE_MIN_S, GRACE_MAX_S)


def _stopped_statuses(wanted: str) -> tuple[str, ...]:
    """The statuses that show a defect action has done its work: a paused print counts for a pause and not for a cancel."""
    return ENDED_STATUSES if wanted == "cancel" else (*ENDED_STATUSES, "paused")


def _asks_first(monitor: dict[str, Any]) -> bool:
    """Whether a verifier is asked before this monitor acts on its printer."""
    return defect_action(monitor) != "none" and bool(monitor.get("verification", {}).get("verify"))


def _cooldown(monitor: dict[str, Any]) -> float:
    """Seconds between a monitor's alerts, long enough to limit how often a verifier is asked."""
    return max(monitor["cooldown_s"], NOTIFY_COOLDOWN_S if _asks_first(monitor) else 0)


@dataclass(frozen=True, eq=False)
class _Check:
    """An alert being checked without holding up the printer.

    Attributes:
        alert: The alert, which takes the diagnosis when there is one.
        pending: Whether its push waits for the verdict.
        wanted: The action the alert called for.
    """

    alert: dict[str, Any]
    pending: bool
    wanted: str


@dataclass(eq=False)
class _Confirmation:
    """An alert whose pause or cancellation waits for a second frame to show the defect.

    Attributes:
        captured: When the frame that set the alert off was captured.
        outcome: ``confirmed``, ``called_off``, or ``unconfirmed`` if the window
            closes with neither or what the frames showed no longer counts.
        settled: Set once the wait is over.
    """

    captured: float
    outcome: str = "unconfirmed"
    settled: asyncio.Event = field(default_factory=asyncio.Event)

    def settle(self, outcome: str) -> None:
        """Ends the wait, unless it has already ended."""
        if not self.settled.is_set():
            self.outcome = outcome
            self.settled.set()

    def withdraw(self) -> None:
        """Discounts the frames seen so far, even once they confirmed the defect, so an action still to be sent is not."""
        self.outcome = "unconfirmed"
        self.settled.set()


@dataclass(eq=False)
class Watch:
    """What a monitor's alerts share while it watches one print.

    A new one takes its place once that print ends or the monitor gets another
    camera or printer, so nothing decided about one print carries into the next.

    Attributes:
        print_run: That print, or None without a printer.
        cooldown_until: When the monitor can alert again.
        quiet_until: When it can announce another alert no second frame confirmed.
        last_checked: When its last check that held up no printer action began.
        check: The check of that kind still running.
        deadline: The time limit of the check a pause or cancellation is waiting on.
        called_off: How often the print was paused or cancelled, or the monitor
            stood down. Any action from before the last time is not sent.
        discarded: How often the monitor has ruled out frames still being checked.
        confirmation: The second frame an alert's action needs, held until that
            action is sent or ruled out.
    """

    print_run: PrintRun | None
    cooldown_until: float = 0.0
    quiet_until: float = 0.0
    last_checked: float = float("-inf")
    check: _Check | None = None
    deadline: asyncio.Timeout | None = None
    called_off: int = 0
    discarded: int = 0
    confirmation: _Confirmation | None = None

    def call_off(self) -> None:
        """Rules out every action decided on so far, letting an alert waiting to be confirmed go out without its own."""
        self.called_off += 1
        if self.confirmation:
            self.confirmation.settle("called_off")


class Capture(NamedTuple):
    """The watch and its reset count when the scheduler asked for a frame."""

    watch: Watch
    discarded: int


Supports = dict[str, tuple[Capture, float]]
"""Each monitor's capture and the highest alert threshold the whole view supports."""


class Watchdog:
    """Watches inference scores per monitor and reacts to sustained defects."""

    def __init__(self, engine: "Engine") -> None:
        self._engine = engine
        self._recent: dict[str, deque[bool]] = {}
        self._streaks: dict[str, int] = {}
        self._watches: dict[str, Watch] = {}
        self._responses: dict[Watch | _Confirmation, str] = {}
        self._camera_pauses: dict[Watch, str] = {}
        self._last_notified: dict[tuple[str, str], float] = {}
        self._check_slots = asyncio.Semaphore(2)
        self._cameras_unchecked: set[str] = set()
        self._down_since: dict[str, float] = {}
        self._healthy_since: dict[str, float] = {}
        self._flaps: dict[str, int] = {}
        self._warned: set[str] = set()
        self._last_warned: dict[str, float] = {}
        self._restarted: dict[str, float] = {}
        self._reads = itertools.count()
        self._answered: dict[str, int] = {}
        self._online_since: dict[str, float] = {}
        self._coverage: dict[str, deque[bool]] = {}
        self._camera_back_since: dict[str, float | None] = {}
        self._tasks: set[asyncio.Task[None]] = set()
        self._polls: dict[str, asyncio.Task[None]] = {}
        self._closing = False

    @property
    def responding(self) -> set[str]:
        """Ids of the monitors with a defect response or printer action in flight."""
        return {*self._responses.values(), *self._camera_pauses.values()}

    def reconcile_cameras_once_read(self, printer_ids: Iterable[str]) -> None:
        """Has these printers' cameras listed once each, after the first read that gets an answer.

        A printer switched off at boot is not asked, so it is not warned about.
        """
        self._cameras_unchecked.update(printer_ids)

    def _schedule(self, what: str, coroutine: Coroutine[Any, Any, None]) -> asyncio.Task[None]:
        task = asyncio.create_task(coroutine)
        self._tasks.add(task)

        def finished(done: asyncio.Task[None]) -> None:
            self._tasks.discard(done)
            if not done.cancelled() and done.exception():
                self._engine.report_failure(what, done.exception())

        task.add_done_callback(finished)
        return task

    async def close(self) -> None:
        """Cancels pending printer actions and notifications, giving an alert held for a check or a second frame CLOSE_PUSH_S to go ahead without it."""
        self._closing = True
        tasks = tuple(self._tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            _, unsent = await asyncio.wait(tasks, timeout=CLOSE_PUSH_S)
            for task in unsent:
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def poll_devices(self) -> float:
        """Refreshes every registered printer's state.

        They are read together and each is followed as soon as it answers, so
        one that does not answer holds up nobody else's state or camera. A
        printer whose last read is still in flight is not read again, and the
        pass waits no longer than DEVICE_POLL_S for it, so a printer that takes
        long to fail does not stretch how often the others are read.

        Returns:
            Seconds until the next poll.
        """
        began = time.monotonic()
        started = []
        for printer in self._engine.printers.values():
            if printer.id not in self._polls:
                task = self._schedule("printer polling", self.refresh(printer))
                self._polls[printer.id] = task
                task.add_done_callback(functools.partial(self._poll_finished, printer.id))
                started.append(task)
        if started:
            await asyncio.wait(started, timeout=DEVICE_POLL_S)
        return max(0.0, DEVICE_POLL_S - (time.monotonic() - began))

    def _poll_finished(self, printer_id: str, task: asyncio.Task[None]) -> None:
        if self._polls.get(printer_id) is task:
            del self._polls[printer_id]

    async def refresh(self, printer: "Printer", after_command: bool = False) -> None:
        """Reads a printer and re-gates its monitors when its state changed.

        A change in the status it last reported is saved, so a hub restarted
        while the printer is switched off still knows it was idle.

        Args:
            printer: The printer to read.
            after_command: Whether this is the read that follows a command sent
                to it, which a failure leaves to the next poll instead of
                taking the printer offline.
        """
        reported = printer.reported_status
        if await self._read(printer, after_command):
            self.follow_printers()
        if printer.reported_status != reported:
            self._save()

    async def _read(self, printer: "Printer", after_command: bool = False) -> bool:
        """Reads a printer's state, taking a service that cannot be reached as offline.

        A printer removed by the time its turn comes is not read, since
        reading it would open the connection its removal just closed, and one
        removed while it was answering has its answer dropped. So has one whose
        connection details were edited meanwhile, since the answer came from
        an address it no longer has, and one that lands after the answer to a
        read begun later, such as a poll still in flight when the re-read that
        follows a pause has already answered. A read that fails is logged when
        it takes the printer offline, not on every poll after that. One that
        follows a command that already went through is never taken as the
        printer being offline.

        Returns:
            Whether the state changed.
        """
        adapter = INTEGRATIONS.get(printer.provider)
        if not adapter or self._engine.printers.get(printer.id) is not printer:
            return False
        asked = printer.connection
        turn = next(self._reads)
        failure: Exception | None = None
        try:
            snapshot = (await adapter.fetch_state(self._engine.service_http, printer.config)).public()
        except Exception as exc:
            if after_command:
                logger.warning("printer '%s' took a command but could not be read back: %s", printer.name, logs.describe(exc))
                return False
            failure = exc
            snapshot = DeviceState(DeviceStatus.OFFLINE).public()
        if (
            self._engine.printers.get(printer.id) is not printer
            or printer.connection != asked
            or turn < self._answered.get(printer.id, 0)
        ):
            return False
        self._answered[printer.id] = turn
        if failure is None and printer.id in self._cameras_unchecked:
            self._cameras_unchecked.discard(printer.id)
            self._schedule(f"listing the cameras of '{printer.name}'", self._engine.reconcile_printer_cameras(printer, keep_working=True))
        previous = (printer.device_state or {}).get("status")
        changed = printer.observe(snapshot)
        self._engine.bed_photos.transition(printer, previous, snapshot["status"], snapshot.get("outcome"))
        if changed:
            if failure:
                logger.warning("printer '%s' could not be read: %s", printer.name, logs.describe(failure))
            self._engine.emit({"event": "device", "printer_id": printer.id, **snapshot})
        return changed

    def follow_printers(self) -> None:
        """Re-syncs which cameras are scheduled after a printer's state changed.

        Inference stops while a printer is idle, paused or preparing a print and
        resumes when it prints, and a monitor that stands down drops its defect
        streak. One whose print is over starts over for the next. A monitor
        started or stopped by hand goes back to Auto-detect once the print it
        was held for has started or ended.
        """
        settled = self._engine.settle_overrides()
        self._engine.sync_cameras()
        for monitor in self._engine.monitors.values():
            self.watch_of(monitor)
            if not monitor_watching(monitor, self._engine.printers):
                self.stand_down(monitor["id"])
        if self._engine.settle_reviews() or settled:
            self._save()

    def _save(self) -> None:
        """Saves the state without letting a failed write interrupt the alert path, reporting it instead."""
        try:
            self._engine.save()
        except OSError as exc:
            self._engine.report_failure("saving the state", exc)

    def awaited_cameras(self) -> set[str]:
        """Ids of the cameras paused prints are waiting on, which keep capturing so their return is seen."""
        return {self._engine.monitors[mid]["camera_id"] for mid in self._camera_back_since if mid in self._engine.monitors}

    def forget(self, monitor_id: str) -> None:
        """Drops everything the watchdog holds for a monitor that was removed."""
        self.start_over(monitor_id)
        for held in (self._online_since, self._coverage, self._camera_back_since):
            held.pop(monitor_id, None)
        for fault in ("device", "model", "offline", "stalled", "unstable"):
            self._forget(f"{fault}:{monitor_id}")
            self._flaps.pop(f"{fault}:{monitor_id}", None)
        for outcome in [outcome for outcome in self._last_notified if outcome[0] == monitor_id]:
            del self._last_notified[outcome]

    def start_over(self, monitor_id: str) -> None:
        """Forgets what belonged to a print that is over, or to a camera or printer that was changed.

        The cooldown goes, so the next print can alert at once. A pause keeps
        it, so a print resumed after a false alarm is not paused again at once.
        A pause or cancellation still waiting on its verifier stops waiting and
        is not sent.

        Args:
            monitor_id: The monitor, which need not be registered any more.
        """
        self.drop_streak(monitor_id)
        self._engine.forget_result(monitor_id)
        over = self._watches.pop(monitor_id, None)
        if over:
            over.call_off()
        if over and over.deadline and not over.deadline.expired():
            over.deadline.reschedule(0)

    def watch_of(self, monitor: dict[str, Any]) -> Watch:
        """What a monitor holds about the print its printer is on, starting over if that is a new one.

        A new print has a grace period of its own for a camera that is already down.

        Args:
            monitor: The monitor as it stands now.

        Returns:
            The same object for as long as the monitor watches that print.
        """
        mid = monitor["id"]
        printer = self._engine.printers.get(monitor["printer_id"])
        print_run = printer.print_run if printer else None
        if mid in self._watches and self._watches[mid].print_run != print_run:
            self.start_over(mid)
            self._forget(f"offline:{mid}")
            self._forget(f"stalled:{mid}")
        return self._watches.setdefault(mid, Watch(print_run))

    def capture(self, monitor: dict[str, Any]) -> Capture:
        """Records which frames can still count for a monitor.

        Args:
            monitor: The monitor watching the camera.

        Returns:
            The current watch and its count of evidence resets.
        """
        watch = self.watch_of(monitor)
        return Capture(watch, watch.discarded)

    def _still_acting(self, monitor_id: str, watch: Watch, called_off: int) -> dict[str, Any] | None:
        """The monitor as it stands now, if its printer can still be sent an action from when ``watch.called_off`` was that."""
        monitor = self._engine.monitors.get(monitor_id)
        if monitor is None or watch.called_off != called_off or self.watch_of(monitor) is not watch or not monitor_watching(monitor, self._engine.printers):
            return None
        return monitor

    def stand_down(self, monitor_id: str) -> None:
        """Clears the live score, discards unfinished checks and calls off pending actions.

        Args:
            monitor_id: The monitor, whose defect streak goes too.
        """
        self.drop_streak(monitor_id)
        self._engine.forget_result(monitor_id)
        if watch := self._watches.get(monitor_id):
            watch.discarded += 1
            watch.call_off()

    def drop_streak(self, monitor_id: str) -> None:
        """Forgets the defect frames a monitor has counted towards an alert."""
        self._recent.pop(monitor_id, None)
        self._streaks.pop(monitor_id, None)

    def discard_evidence(self, monitor_id: str, *, keep_confirmed: bool = False, keep_in_flight: bool = False) -> None:
        """Forgets what a monitor saw before a gap in its feed or a change to its view or alert rule.

        A pause or cancellation that rests on it is not sent.

        Args:
            monitor_id: The monitor, which needs two new frames before it acts.
            keep_confirmed: Whether an action two frames already confirmed
                still goes ahead, as when the camera drops out after them.
            keep_in_flight: Count the frame being checked. A slow camera can
                still finish a check, and 3.2 applies an edited rule to it.
        """
        self.drop_streak(monitor_id)
        watch = self._watches.get(monitor_id)
        if watch and not keep_in_flight:
            watch.discarded += 1
        if watch and watch.confirmation:
            if keep_confirmed:
                watch.confirmation.settle("unconfirmed")
            else:
                watch.confirmation.withdraw()

    async def watch_health(self) -> float:
        """Warns when a watched camera drops out, a printer stops reporting or no detection model is running.

        A fault has to hold for the configured grace period before it is
        announced, so the blips a wireless camera produces pass unremarked,
        and it is then repeated every REPEAT_EVERY_S for as long as it lasts,
        so an outage slept through is not announced only once. Recovery is
        announced once health has held for _recover_hold(). Re-attaching a
        failed camera is on its own timer, so lengthening the grace period
        delays the notification and never the recovery.

        A camera that stays online but stops producing fresh frames counts as
        stalled - frozen feeds must not pass for monitoring. A stall lasts
        until an inference completes again, so the watchdog's own re-attach of
        the camera neither restarts its grace period nor reads as recovery.
        A stall is not announced while its camera is offline, and an announced
        outage takes over from it, so a feed that froze and then dropped is
        reported as one fault. One that keeps dropping or freezing and
        returning clears the grace period every time yet is only watching part
        of the print, so the share of the last COVERAGE_WINDOW_S it delivered
        frames for is warned on separately. A printer that reports nothing
        usable only counts while its monitor is watching, since one switched
        off after a print leaves its monitor in standby. A monitor switched
        off or unlinked from its printer forgets that fault.

        A watching monitor whose camera is not registered is as unwatched as
        one whose camera is offline, and is warned about the same way. A
        monitor that stands down forgets its camera faults, so the next print
        starts with a full grace period. A camera that drops out or stalls
        also ends the defect streak and the wait for a second frame, so the
        frames either side of the gap are not counted together.

        A monitor set to pause on camera loss pauses its printer when its
        camera's outage or stall, or its missing camera, is first announced,
        so the grace period is all a print is left unwatched for. One paused
        for an outage or a missing camera says when the camera is back.

        Report a missing model separately. With no scores to measure, the
        stall check could restart a healthy camera or pause a print.

        Each monitor is read when its turn comes, and re-attaching its camera
        is the last thing done for it, since that is awaited and a monitor
        edited or removed meanwhile must not be warned about as it was.

        Returns:
            Seconds until the next check.
        """
        now = time.monotonic()
        grace = self._engine.settings["fault_grace_s"]
        for mid in list(self._engine.monitors):
            monitor = self._engine.monitors.get(mid)
            if monitor is None:
                continue
            watching = monitor_watching(monitor, self._engine.printers)
            printer = self._engine.printers.get(monitor["printer_id"]) if monitor.get("printer_id") else None
            device_key = f"device:{mid}"
            if not monitor_on(monitor) or printer is None:
                self._forget(device_key)
            else:
                await self._edge(
                    device_key,
                    printer.online or not watching,
                    now,
                    grace,
                    monitor,
                    f"Cannot tell whether the printer for '{monitor['name']}' is printing, so it keeps watching and a defect cannot pause the print",
                    f"Printer for '{monitor['name']}' is reporting its state again",
                )
            scoring = self._engine.scheduler.model is not None
            if watching:
                await self._edge(
                    f"model:{mid}",
                    scoring,
                    now,
                    grace,
                    monitor,
                    f"No detection model is running. To check prints on '{monitor['name']}', choose one under Detection in Settings.",
                    f"A detection model is running again for '{monitor['name']}'.",
                )
            else:
                self._forget(f"model:{mid}")
            camera = self._engine.cameras.get(monitor["camera_id"])
            self._offer_resume(monitor, camera, watching, now)
            offline_key = f"offline:{mid}"
            stall_key = f"stalled:{mid}"
            if not watching or camera is None:
                self._online_since.pop(mid, None)
                self._coverage.pop(mid, None)
                self._forget(stall_key)
                self._forget(f"unstable:{mid}")
                if watching:
                    self.discard_evidence(mid, keep_confirmed=True)
                    lost = await self._edge(
                        offline_key,
                        False,
                        now,
                        grace,
                        monitor,
                        f"'{monitor['name']}' has no camera, so it is NOT being monitored",
                        "",
                    )
                    self._pause_for_lost_camera(monitor, offline=lost, stalled=False)
                else:
                    self._forget(offline_key)
                continue
            if camera.online:
                self._online_since.setdefault(mid, now)
            else:
                self._online_since.pop(mid, None)
            offline = await self._edge(
                offline_key,
                camera.online,
                now,
                grace,
                monitor,
                f"Camera '{camera.name}' is offline, so '{monitor['name']}' is NOT being monitored",
                f"Camera '{camera.name}' is back" + (f", so '{monitor['name']}' is monitored again" if scoring else ""),
            )
            restart = not camera.online and self._due_restart(offline_key, camera, now)
            if not scoring:
                self._online_since.pop(mid, None)
                self._coverage.pop(mid, None)
                self._forget(f"unstable:{mid}")
            if not scoring or (not camera.online and offline_key in self._warned):
                self._forget(stall_key)
            progressing = not scoring or (
                camera.online and self._down_since[stall_key] < camera.last_done > now - STALL_GRACE_S
                if stall_key in self._down_since
                else not camera.online or now - max(camera.last_done, self._online_since.get(mid, now)) < STALL_GRACE_S
            )
            stalled = False
            if scoring and (camera.online or stall_key in self._warned):
                stalled = await self._edge(
                    stall_key,
                    progressing,
                    now,
                    grace,
                    monitor,
                    f"Camera '{camera.name}' feed has stalled, so '{monitor['name']}' is NOT being monitored",
                    f"Camera '{camera.name}' feed recovered, so '{monitor['name']}' is monitored again",
                )
            self._pause_for_lost_camera(monitor, offline=offline, stalled=stalled)
            restart = restart or (camera.online and not progressing and self._due_restart(stall_key, camera, now))
            if not (camera.online and progressing):
                self.discard_evidence(mid, keep_confirmed=True, keep_in_flight=camera.online)
            if scoring:
                await self._cover(monitor, camera, offline_key in self._warned or stall_key in self._warned, camera.online and progressing, now)
            if restart:
                await self._engine.restart_camera(camera)
        return WATCH_TICK_S

    def _forget(self, key: str) -> None:
        """Clears a fault condition's clocks and its announced state."""
        self._down_since.pop(key, None)
        self._healthy_since.pop(key, None)
        self._last_warned.pop(key, None)
        self._warned.discard(key)

    async def _cover(self, monitor: dict[str, Any], camera: "Camera", announced: bool, delivering: bool, now: float) -> None:
        """Warns when a camera has delivered frames for too little of the recent window.

        A camera that drops for a minute every few minutes, or freezes and
        gives one frame each time it is attached again, never holds a fault
        long enough to be announced, yet leaves the print unwatched for a real
        share of its run. Sampling how much of the last COVERAGE_WINDOW_S it
        delivered frames for catches that as one warning about an unreliable
        feed rather than one per drop. A window that has not filled yet says
        nothing, and an announced outage or stall empties it and takes over
        from an unreliable feed already warned about, so this only ever speaks
        about gaps that were too short to announce on their own. A feed is only
        called steady again while its camera is delivering frames.

        Args:
            monitor: The monitor the camera is bound to.
            camera: The camera being sampled.
            announced: Whether the camera's outage or stall has itself been warned about.
            delivering: Whether the camera is online and its feed has not stalled.
            now: Current monotonic time.
        """
        key = f"unstable:{monitor['id']}"
        samples = self._coverage.setdefault(monitor["id"], deque(maxlen=COVERAGE_SAMPLES))
        if announced:
            samples.clear()
            self._forget(key)
            return
        samples.append(delivering)
        covered = sum(samples) / len(samples)
        steady = len(samples) < samples.maxlen or covered >= COVERAGE_MIN
        await self._edge(
            key,
            steady and (delivering or key not in self._warned),
            now,
            0.0,
            monitor,
            f"Camera '{camera.name}' dropped out for {(1 - covered) * 100:.0f}% of the last {COVERAGE_WINDOW_S / 60:.0f} minutes, so '{monitor['name']}' is not being monitored reliably",
            f"Camera '{camera.name}' is steady again, so '{monitor['name']}' is monitored reliably",
        )

    def _due_restart(self, key: str, camera: "Camera", now: float) -> bool:
        """Whether a faulting camera is due to be torn down and attached afresh.

        A camera source reconnects on its own, so re-attaching is the heavier
        fallback for one that has wedged rather than the first response. It
        runs on its own timer and is rate limited per camera, so it neither
        waits for the grace period nor fires repeatedly at a camera that is
        flapping or that several monitors watch.

        Args:
            key: Watch key for the fault condition.
            camera: The camera the fault is on.
            now: Current monotonic time.

        Returns:
            Whether to re-attach, recording the attempt when it says yes.
        """
        if now - self._down_since.get(key, now) < RESTART_AFTER_S:
            return False
        restarted = self._restarted.get(camera.id)
        if restarted is not None and now - restarted < RESTART_COOLDOWN_S:
            return False
        self._restarted[camera.id] = now
        return True

    async def _edge(
        self,
        key: str,
        healthy: bool,
        now: float,
        grace: float,
        monitor: dict[str, Any],
        down_message: str,
        up_message: str,
    ) -> bool:
        """Follows one fault condition, announcing it once it outlasts the grace period and again once it has recovered.

        Args:
            key: The fault and the monitor it is on, such as ``offline:<id>``.
            healthy: Whether the condition is clear on this tick.
            now: Current monotonic time.
            grace: How long the fault has to last before it is announced.
            monitor: The monitor the fault is announced for.
            down_message: What is said when the fault is announced.
            up_message: What is said once it has recovered.

        Returns:
            Whether this call announced the fault for the first time.
        """
        if not healthy:
            self._healthy_since.pop(key, None)
            down_since = self._down_since.setdefault(key, now)
            if key in self._warned:
                if now - self._last_warned[key] >= REPEAT_EVERY_S:
                    await self._warn(key, monitor, down_message)
                return False
            if now - down_since < grace:
                return False
            self._warned.add(key)
            await self._warn(key, monitor, down_message)
            return True
        healthy_since = self._healthy_since.setdefault(key, now)
        if key not in self._warned:
            self._down_since.pop(key, None)
            if now - healthy_since >= FLAP_HOLD_MAX_S:
                self._flaps.pop(key, None)
            return False
        if now - healthy_since < self._recover_hold(key):
            return False
        self._warned.discard(key)
        self._down_since.pop(key, None)
        self._flaps[key] = self._flaps.get(key, 0) + 1
        await self._warn(key, monitor, up_message, recovered=True)
        return False

    def _recover_hold(self, key: str) -> float:
        """How long a condition must stay healthy before its recovery is announced.

        Every recovery doubles what the next one has to prove, up to
        FLAP_HOLD_MAX_S, so a source that keeps dropping and reconnecting is
        announced once for the whole unstable episode instead of on every
        cycle. The requirement lapses once the condition has held for the
        maximum without faulting again.
        """
        return min(FLAP_HOLD_MAX_S, RECOVER_HOLD_S * 2 ** self._flaps.get(key, 0))

    async def _warn(self, key: str, monitor: dict[str, Any], message: str, recovered: bool = False) -> None:
        self._last_warned[key] = time.monotonic()
        self._announce(monitor, message, recovered)

    def _announce(self, monitor: dict[str, Any], message: str, recovered: bool = False) -> None:
        """Shows a warning on the dashboard and pushes it when the monitor notifies.

        Args:
            monitor: The monitor the warning is about.
            message: What the warning says.
            recovered: Whether it says a fault has cleared.
        """
        self._engine.emit({"event": "warning", "monitor_id": monitor["id"], "message": message, "recovered": recovered})
        if monitor.get("notify"):
            self._schedule(f"the warning for '{monitor['name']}'", self._engine.send_alerts(f"PrintGuard {'recovered' if recovered else 'warning'}", message, None, urgent=not recovered))

    def supported(self, mid: str, *, complete: bool = False) -> bool:
        """Checks for a hit in the previous two frames, requiring both observations for a vote."""
        recent = self._recent.get(mid, ())
        return (not complete or len(recent) == 2) and any(recent)

    def uses_vote(self, monitor: dict[str, Any]) -> bool:
        """Whether this monitor uses the two-of-three rule in place of a streak."""
        return self._engine.settings["model"] == "standard" and monitor["standard_vote"]

    def _confirms(self, monitor: dict[str, Any]) -> bool:
        """Whether a second frame has to show the defect before this monitor acts on its printer."""
        return self._engine.uses_detector and defect_action(monitor) != "none"

    def would_respond(self, monitor: dict[str, Any], score: float) -> bool:
        """Whether a score sets off a response, short of Standard's check of the whole view.

        Args:
            monitor: The monitor the score is for.
            score: Defect score of the frame after the last one counted.
        """
        mid = monitor["id"]
        watch = self.watch_of(monitor)
        cooling_until = watch.cooldown_until if self._confirms(monitor) else max(watch.cooldown_until, watch.quiet_until)
        if score < self._engine.alert_threshold(monitor) or watch in self._responses or watch in self._camera_pauses or time.monotonic() < cooling_until:
            return False
        if self._engine.uses_detector:
            return True
        if self.uses_vote(monitor):
            return self.supported(mid, complete=True)
        return self._streaks.get(mid, 0) + 1 >= monitor["consecutive"]

    async def on_score(self, monitor: dict[str, Any], frame: Frame, score: float, ts: float, confirmed: bool) -> tuple[int, bool]:
        """Advances the defect streak for a monitor and triggers responses.

        Apply one rule per monitor. A detector has already weighed the frames
        before, so one score over the threshold sets off an alert, but a pause
        or cancellation waits for another captured CONFIRM_GAP_S to
        CONFIRM_WINDOW_S after it. Standard's second view can veto a response
        without losing the score as evidence for later frames or starting a cooldown.

        A response still in flight is the only one a monitor has for a print, so
        a defect frame that arrives before the printer has answered sends no
        second command. The response is scheduled before this returns and runs once
        the caller next waits on anything, for the print the printer is on now.
        The cooldown is never shorter than NOTIFY_COOLDOWN_S when a verifier is
        asked first, which limits how often it is.

        Args:
            monitor: The monitor record the score belongs to.
            frame: The frame that produced the score, used for snapshots.
            score: Defect score in [0, 1].
            ts: When the frame was scored, which dates the alert.
            confirmed: Whether the whole view allows a response.

        Returns:
            The monitor's defect streak with this frame counted, 0 for one under
            the threshold, and whether this frame fired an alert.
        """
        mid = monitor["id"]
        fired = confirmed and self.would_respond(monitor, score)
        over = score >= self._engine.alert_threshold(monitor)
        watch = self.watch_of(monitor)
        if over and watch.confirmation and CONFIRM_GAP_S <= frame.ts - watch.confirmation.captured <= CONFIRM_WINDOW_S:
            watch.confirmation.settle("confirmed")
        streak = self._streaks[mid] = self._streaks.get(mid, 0) + 1 if over else 0
        if not over:
            monitor["alert"] = None
        if self._engine.settings["model"] == "standard":
            self._recent.setdefault(mid, deque(maxlen=2)).append(over)
        if not fired:
            return streak, False
        if self._confirms(monitor):
            watch.confirmation = _Confirmation(frame.ts)
        watch.cooldown_until = time.monotonic() + _cooldown(monitor)
        self._responses[watch] = mid
        self._schedule(f"the defect response for '{monitor['name']}'", self._respond(monitor, watch, watch.called_off, frame, score, ts))
        return streak, True

    async def _confirmation(self, waiting: _Confirmation) -> str:
        """Waits for the second frame an alert's printer action needs.

        Only ``close`` cancels the wait, and the alert still has to go out then.

        Args:
            waiting: The confirmation it is waiting on.

        Returns:
            The outcome.
        """
        with contextlib.suppress(TimeoutError, asyncio.CancelledError):
            async with asyncio.timeout(CONFIRM_WINDOW_S):
                await waiting.settled.wait()
        waiting.settled.set()
        return waiting.outcome

    def _release(self, monitor: dict[str, Any], watch: Watch, waiting: _Confirmation) -> bool:
        """Lets a monitor act on its next defect while an alert whose action was ruled out is still being announced.

        The alert's response stays in flight under its confirmation, which
        keeps the print's review open.

        Args:
            monitor: The monitor that alerted.
            watch: What it holds about the print the alert is for.
            waiting: The alert's confirmation.

        Returns:
            Whether an unconfirmed alert is due to be announced, which starts the wait for the next.
        """
        self._responses[waiting] = self._responses.pop(watch)
        watch.confirmation, watch.cooldown_until = None, 0.0
        now = time.monotonic()
        if now < watch.quiet_until:
            return False
        watch.quiet_until = now + _cooldown(monitor)
        return True

    async def _respond(self, monitor: dict[str, Any], watch: Watch, called_off: int, frame: Frame, score: float, ts: float) -> None:
        """Acts on the printer, announces the alert, notifies and then records it.

        A detector's alert first waits for a second frame when it is to pause
        or cancel. One that is not confirmed goes out with no printer action,
        and either way the alert is the first frame's and goes out once. The
        cooldown after an unconfirmed one covers only others like it, which are
        recorded without being announced, so a defect that is confirmed
        meanwhile still stops the print. A change of view or alert rule rules
        the action out until two new frames show the defect. The printer is
        read again after the wait or a verifier's check, since its last answer
        may be about the print before, and nothing is sent until it answers.

        A monitor that verifies its alerts asks before it pauses or cancels.
        An unconfirmed alert has nothing to hold up, so it is checked like one
        from an alert-only monitor.
        Only a dismissal leaves the printer alone and sends no notification.
        Nothing is sent to a printer whose print ended or was paused meanwhile,
        which losing the camera or another monitor's alert can do, or once the
        monitor has another camera or printer. An edit made meanwhile can only
        soften the action.

        The notification goes out before anything is written to disk, so a
        full disk cannot hold it back. The monitor is read again after
        anything awaited, since an edit made meanwhile replaced its record
        and a removal means there is nothing left to alert on. A printer that
        took the command is read again without waiting for the poll, so a
        paused or cancelled print stands its monitor down before another
        defect frame can repeat the command. When that read does not show the
        print stopped, as when it fails, the command is not sent again for
        ACT_FAILED_COOLDOWN_S whatever the monitor's own cooldown, and the
        failed read does not take the printer offline. The print's review stays open
        for as long as its monitor is responding, so a printer read idle while
        the notifiers are still answering cannot close it before the frame
        that stopped the print is kept, and it is settled once that is done.

        The alert stays on the monitor unless a clean frame arrived while the
        printer was answering. A monitor stood down by the pause or cancel it
        sent keeps it, since that is what is being announced, while one
        switched off or stopped meanwhile had its alert cleared and stays clear. A command the
        printer did not take is tried again after ACT_FAILED_COOLDOWN_S, whatever
        the monitor's own cooldown.

        Args:
            monitor: The monitor that alerted.
            watch: What it holds about the print the alert is for.
            called_off: What ``watch.called_off`` was when it alerted.
            frame: The frame that set the alert off.
            score: That frame's defect score.
            ts: When the frame was scored.
        """
        mid = monitor["id"]
        action, waiting, outcome = defect_action(monitor), watch.confirmation, "confirmed"
        try:
            if waiting:
                outcome = await self._confirmation(waiting)
                monitor = self._engine.monitors.get(mid)
                if monitor is None:
                    return
            unconfirmed = outcome == "unconfirmed"
            if unconfirmed and not self._release(monitor, watch, waiting):
                await self._engine.note_alert(mid, {"score": round(score, 3), "action": "none", "ts": ts, "unconfirmed": True}, frame)
                return
            selection = monitor.get("verification")
            asks_first = not unconfirmed and _asks_first(monitor) and self._watches.get(mid) is watch and not self._closing
            verdict = failure = None
            if asks_first:
                watch.deadline = asyncio.timeout(selection["timeout_s"])
                verdict, failure = await self._check(monitor, selection, watch, watch.deadline, frame, score)
                watch.deadline = None

            def wanted() -> str:
                evident = waiting is None or waiting.outcome == "confirmed"
                current = self._still_acting(mid, watch, called_off) if evident and verdict != "dismissed" else None
                return min(action, defect_action(current), key=ON_DEFECT.index) if current else "none"

            delayed = asks_first or waiting is not None
            taken, failed_action = await self._act(monitor, wanted, read_first=delayed, read_required=delayed)
            monitor = self._engine.monitors.get(mid)
            if monitor is None:
                return
            if taken == "failed":
                watch.cooldown_until = time.monotonic() + ACT_FAILED_COOLDOWN_S
            elif waiting and waiting.outcome == "unconfirmed" and not unconfirmed and taken == "none":
                self._release(monitor, watch, waiting)
                watch.cooldown_until = time.monotonic() + NOTIFY_COOLDOWN_S if asks_first else 0.0
            alert = {"score": round(score, 3), "action": taken, "ts": ts, **({"unconfirmed": True} if unconfirmed else {})}
            watching = self._watches.get(mid) is watch and monitor_watching(monitor, self._engine.printers)
            if self._streaks.get(mid) != 0 and monitor_on(monitor) and (taken in ("pause", "cancel") or watching):
                monitor["alert"] = alert
            self._engine.emit({"event": "alert", "monitor_id": mid, **alert})
            if failure:
                self._diagnose(mid, alert, failure)
            if verdict != "dismissed":
                picture = await self._engine.platform.encode_jpeg(frame.rgb)
                monitor = self._engine.monitors.get(mid)
                if monitor is None:
                    return
                if picture is None:
                    self._engine.emit({"event": "warning", "monitor_id": mid, "message": f"The alert for '{monitor['name']}' went without a picture, since its frame could not be encoded", "recovered": False})
                unchecked = not asks_first and not self._closing and selection and verification.same_choice(monitor, selection)
                await self._notify(monitor, watch, alert, failed_action or action, score, picture, frame if unchecked else None)
            try:
                await self._engine.note_alert(mid, alert, frame)
            finally:
                printer = self._engine.printers.get(monitor["printer_id"])
                if taken not in ("none", "failed") and printer:
                    await self.refresh(printer, after_command=True)
                    if printer.reported_status not in _stopped_statuses(taken):
                        watch.cooldown_until = max(watch.cooldown_until, time.monotonic() + ACT_FAILED_COOLDOWN_S)
        finally:
            del self._responses[waiting if waiting in self._responses else watch]
            if watch.confirmation is waiting:
                watch.confirmation = None
            if self._engine.settle_reviews():
                self._save()

    def _pause_for_lost_camera(self, monitor: dict[str, Any], offline: bool, stalled: bool) -> None:
        """Pauses a monitor's printer once losing its camera has been announced, when the monitor is set to.

        A pause that fails is pushed, since the error event only reaches the
        dashboard. A pause already in flight is the only one sent, and the
        printer is read again once it has answered, so the paused print stands
        its monitor down and a print resumed with the camera still gone gets a
        full grace period before it is paused again. A print paused for an
        outage is watched for its camera coming back, which a stall cannot
        be, since a paused monitor scores no frames to show its feed moving.
        It waits out a defect's pause or cancel already being sent, and goes
        ahead only if the printer did not take that. A response still waiting
        on its verifier sends nothing after it.

        Args:
            monitor: The monitor that lost its camera.
            offline: Whether its camera's outage or absence was just announced.
            stalled: Whether its camera's stall was just announced.
        """
        mid = monitor["id"]
        printer = self._engine.printers.get(monitor["printer_id"])
        watch = self.watch_of(monitor)
        if not ((offline or stalled) and monitor["pause_on_camera_loss"] and printer) or watch in self._camera_pauses:
            return
        called_off = watch.called_off

        def wanted() -> str:
            current = self._still_acting(mid, watch, called_off)
            return "pause" if current and current["pause_on_camera_loss"] else "none"

        async def pause() -> None:
            try:
                taken, _ = await self._act(monitor, wanted, read_first=True)
                if taken == "failed" and monitor["notify"]:
                    message = f"AUTOMATIC PAUSE FAILED for '{monitor['name']}' after losing its camera, check the printer"
                    self._schedule(f"the warning for '{monitor['name']}'", self._engine.send_alerts("PrintGuard warning", message, None))
                if taken != "pause":
                    return
                self._announce(monitor, f"Paused '{printer.name}' since '{monitor['name']}' can't see its print")
                if offline:
                    self._camera_back_since[mid] = None
                    self._engine.sync_cameras()
                await self.refresh(printer, after_command=True)
            finally:
                del self._camera_pauses[watch]
                if self._engine.settle_reviews():
                    self._save()

        self._camera_pauses[watch] = mid
        self._schedule(f"the camera loss pause for '{monitor['name']}'", pause())

    def _offer_resume(self, monitor: dict[str, Any], camera: "Camera | None", watching: bool, now: float) -> None:
        """Says a print paused for losing its camera can be resumed, once the camera has held online for RECOVER_HOLD_S.

        The print is left paused, since one stood for a while needs checking
        before it carries on. Nothing is said once the print has ended, or
        once it was resumed with the camera back.

        Args:
            monitor: The monitor whose print may have been paused.
            camera: The camera the monitor is bound to now, if any.
            watching: Whether the monitor is watching.
            now: Current monotonic time.
        """
        mid = monitor["id"]
        if mid not in self._camera_back_since:
            return
        printer = self._engine.printers.get(monitor["printer_id"])
        online = camera is not None and camera.online
        if printer is None or printer.reported_status in ENDED_STATUSES or (online and watching):
            del self._camera_back_since[mid]
            self._engine.sync_cameras()
            return
        if not online or printer.reported_status != DeviceStatus.PAUSED.value:
            self._camera_back_since[mid] = None
            return
        since = self._camera_back_since[mid]
        if since is None:
            self._camera_back_since[mid] = now
        elif now - since >= RECOVER_HOLD_S:
            del self._camera_back_since[mid]
            self._engine.sync_cameras()
            self._announce(monitor, f"Camera '{camera.name}' is back, so you can resume '{printer.name}' when you're ready", recovered=True)

    async def _reread(self, printer: "Printer") -> bool:
        """Reads a printer again, waiting no longer than DEVICE_POLL_S.

        Returns:
            Whether the reply identifies the print. Once the printer gives a
            job name, omitting it could hide a change of print. An unknown
            status also requires a name, as on a Prusa showing a warning.
        """
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(DEVICE_POLL_S):
                await self.refresh(printer)
                state = printer.device_state or {}
                return printer.identified and (printer.online or (state.get("status") == DeviceStatus.UNKNOWN.value and bool(state.get("job"))))
        return False

    async def _act(self, monitor: dict[str, Any], wanted: Callable[[], str], read_first: bool, read_required: bool = False) -> tuple[str, str | None]:
        """Sends an action to a monitor's printer, trying again when it is not taken.

        What to send is asked again before every try, so an edit, a removal or
        the next print stops the rest of them. A printer that did not take the
        command is read again before the next try. One that is already paused,
        or whose print is already over, has nothing left to stop, so the action
        counts as taken. The tries share one deadline, ACT_DEADLINE_S on top of
        what the adapter says a slow action can take, so a printer that never
        answers cannot hold the alert back for as long as its client is willing
        to wait. Monitors on one printer take turns, and once it takes an
        action every other one still to be sent for that print is called off.

        Args:
            monitor: The monitor whose printer is acted on.
            wanted: Gives ``pause``, ``cancel`` or ``none`` as things stand now.
            read_first: Whether to read the printer before the first try, as
                when its last answer may predate a wait.
            read_required: Whether to read it before every try and send nothing
                until it says which print it is on.

        Returns:
            The outcome (pause, cancel, none or failed) and, on failure,
            the last action tried, which a later edit may have changed.
        """
        printer = self._engine.printers.get(monitor["printer_id"])
        adapter = INTEGRATIONS.get(printer.provider) if printer else None
        action = wanted()
        if action == "none" or adapter is None:
            return "none", None
        print_run = printer.print_run
        connection, _ = print_run

        def stopped() -> bool:
            return printer.connection == connection and printer.online and printer.device_state["status"] in _stopped_statuses(action)

        deadline = ACT_DEADLINE_S + adapter.slow_action_s
        last_error: Exception | None = None
        read_first |= printer.commanding.locked()
        try:
            async with printer.commanding, asyncio.timeout(deadline):
                checked = True
                for attempt in range(ACT_ATTEMPTS):
                    if read_required or (read_first and attempt == 0):
                        checked = await self._reread(printer) or not read_required
                        if last_error and stopped():
                            return action, None
                    if (still := wanted()) == "none":
                        break
                    action = still
                    if not checked:
                        await asyncio.sleep(ACT_RETRY_S)
                        continue
                    try:
                        await adapter.send(self._engine.service_http, connection[1], DeviceAction(action))
                    except Exception as exc:
                        last_error = exc
                    else:
                        for watch in self._watches.values():
                            if watch.print_run == print_run:
                                watch.call_off()
                        return action, None
                    await self.refresh(printer)
                    if not stopped():
                        await asyncio.sleep(ACT_RETRY_S)
                    if stopped():
                        return action, None
                else:
                    if not checked:
                        last_error = RuntimeError("I couldn't check which print is running")
        except TimeoutError:
            last_error = last_error or TimeoutError(f"the printer did not answer within {deadline:.0f} s")
        if last_error is None:
            return "none", None
        logger.debug("printer action traceback for '%s'", monitor["name"], exc_info=last_error)
        self._engine.emit({"event": "error", "message": f"{monitor['name']}: automatic {action} failed: {logs.describe(last_error)}"})
        return "failed", action

    async def _notify(self, monitor: dict[str, Any], watch: Watch, alert: dict[str, Any], wanted: str, score: float, image: bytes | None, frame: Frame | None) -> None:
        """Sends an alert's push, or leaves an alert-only one to go once its check allows it.

        Args:
            monitor: The monitor that alerted.
            watch: What it holds about the print the alert is for.
            alert: The alert, holding what was done to the printer.
            wanted: The action that failed or the one the alert called for.
            score: Defect score of the frame that set it off.
            image: That frame as a JPEG, or None if it could not be encoded.
            frame: The frame to check, or None when there is nothing left to ask about it.
        """
        mid, action = monitor["id"], alert["action"]
        now = time.monotonic()
        push = monitor["notify"] and now - self._last_notified.get((mid, action), float("-inf")) >= NOTIFY_COOLDOWN_S
        selection = monitor.get("verification")
        if selection and frame and image:
            wait = push and action == "none" and (defect_action(monitor) == "none" or "unconfirmed" in alert)
            if wait and watch.check and watch.check.pending:
                return
            requested = selection["identify"] or (wait and selection["verify"])
            if requested and not watch.check and now - watch.last_checked >= NOTIFY_COOLDOWN_S:
                watch.last_checked = now
                watch.check = _Check(alert, wait, wanted)
                self._schedule(f"checking an alert for '{monitor['name']}'", self._verify(monitor, selection, watch, watch.check, score, frame, image))
                if wait:
                    return
        if push:
            await self._push(monitor, score, alert, wanted, image)

    async def _check(self, monitor: dict[str, Any], selection: dict[str, Any], watch: Watch, deadline: asyncio.Timeout, frame: Frame, score: float) -> tuple[str, str | None]:
        """Asks a monitor's verifier about an alert, warning when no answer came.

        Args:
            monitor: The monitor that alerted.
            selection: Its verifier and what that is asked to do.
            watch: What it holds about the print the alert is for.
            deadline: The time allowed, which covers any wait for a free slot.
            frame: The frame that set the alert off.
            score: That frame's defect score.

        Returns:
            The verdict, and the suspected failure type when the monitor asks for one.
        """
        mid = monitor["id"]
        failure = None
        try:
            async with deadline, self._check_slots:
                verdict, failure = await verification.check(self._engine, monitor, frame, score, self._watches.get(mid) is watch)
        except TimeoutError:
            verdict = "timeout"
        # Only close() cancels a check, and the alert it holds back still has to go out.
        except (Exception, asyncio.CancelledError):
            verdict = "unavailable"
        current = self._engine.monitors.get(mid)
        same_print = self._watches.get(mid) is watch
        if current is None or (deadline is watch.deadline and not same_print):
            return "unavailable", None
        if not verification.same_choice(current, selection):
            verdict, failure = "unavailable", None
        else:
            if same_print:
                current["last_verification"] = verdict
            if selection["identify"]:
                failure = failure or "unknown"
        if verdict in ("timeout", "unavailable"):
            self._engine.emit({"event": "warning", "monitor_id": mid, "message": f"Check for '{monitor['name']}' failed ({verdict}). The alert is unchecked.", "recovered": False})
        return verdict, failure

    async def _verify(self, monitor: dict[str, Any], selection: dict[str, Any], watch: Watch, check: _Check, score: float, frame: Frame, image: bytes) -> None:
        mid = monitor["id"]
        try:
            verdict, failure = await self._check(monitor, selection, watch, asyncio.timeout(selection["timeout_s"]), frame, score)
            current = self._engine.monitors.get(mid)
            if not current:
                return
            if failure:
                self._diagnose(mid, check.alert, failure)
            if verdict == "dismissed" and selection["verify"]:
                return
            covering = ("none", "pause", "cancel", "failed") if "unconfirmed" in check.alert else ("none",)
            last_push = max(self._last_notified.get((mid, action), float("-inf")) for action in covering)
            if check.pending and current["notify"] and time.monotonic() - last_push >= NOTIFY_COOLDOWN_S:
                await self._push(monitor, score, check.alert, check.wanted, image)
        finally:
            watch.check = None

    def _diagnose(self, mid: str, alert: dict[str, Any], failure: str) -> None:
        diagnosis = {"failure_type": failure, "reason": verification.FAILURES[failure]}
        alert["diagnosis"] = diagnosis
        for snap in reversed(self._engine.reviews.alert_frames(mid)):
            if snap["ts"] == alert["ts"]:
                snap["diagnosis"] = diagnosis
                self._save()
                break
        self._engine.emit({"event": "diagnosis", "monitor_id": mid, "ts": alert["ts"], **diagnosis})

    async def _push(self, monitor: dict[str, Any], score: float, alert: dict[str, Any], wanted: str, image: bytes | None) -> None:
        action = alert["action"]
        self._last_notified[(monitor["id"], action)] = time.monotonic()
        title = f"PrintGuard: {monitor['name']} defect ({score * 100:.0f}%)"
        if action in ("pause", "cancel"):
            body = f"Action taken: {action}"
        elif action == "failed":
            body = f"AUTOMATIC {wanted.upper()} FAILED, check the printer"
        elif wanted == "none":
            body = "Alert only: no printer action configured"
        elif alert.get("unconfirmed"):
            body = f"No {wanted} sent. A second frame didn't confirm the failure. Check the printer"
        else:
            body = f"No {wanted} sent, since the print stopped or the monitor changed first"
        if diagnosis := alert.get("diagnosis"):
            label = diagnosis["failure_type"].replace("_", " ")
            body += f". Suspected failure: {label}. {diagnosis['reason']}"
        await self._engine.send_alerts(title, body, image)

