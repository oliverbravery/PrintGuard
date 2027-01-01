"""The frames kept from each watched print, for the risk history and for review.

A review is one print as a monitor saw it: every frame that fired an alert with
the streak behind it, the highest scoring frames over the threshold that fired
nothing and under it, and a spread of ordinary ones. Consecutive frames are
near-duplicates, so the spread is thinned as a print runs on and a long print
keeps no more than a short one. Each frame keeps what was true when it was
scored, so it can be judged later as it was seen then. The JPEGs live in the
platform's file store and the records ride in the persisted state, so both
survive a restart.

A print is also recorded, one frame every few seconds, so its reviewer can
scrub through it and add frames of their own. A recording is one file of
JPEGs written end to end beside an index of fixed-size entries, and lasts only
until the print is reviewed or a set number of days has passed.

Every scored frame also counts towards the print's score trace, five second
buckets of the highest score, how many frames were scored and how many were
over the threshold, with the printer's status and progress, appended one line
of JSON per bucket. A kept frame other than a streak frame is sent with up to
two recorded frames from about 15 and 60 seconds before it, never from across
a pause, and the first frame sent carries the trace. Pressing Send snapshots
those recorded frames small, since the recording is deleted then.
"""

from __future__ import annotations

import asyncio
import bisect
import contextlib
import gzip
import json
import struct
import sys
import time
import uuid
from collections import deque
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field, fields
from typing import TYPE_CHECKING, Any

from . import vision
from .bounds import clamp
from .feedback import CONTEXT_BYTES_MAX, FRAMES_PER_DAY, TRACE_BYTES_MAX
from .integrations import PrintOutcome
from .monitors import ALERT_RULE, ENDED_STATUSES, monitor_on
from .platform import Frame, Platform, as_chunks

if TYPE_CHECKING:
    from .registry import Printer, PrinterRegistry

SHORTEST_PX = 512
SPACED_START_S = 60.0
SPACED_MAX = 20
HIGHEST_MAX = 5
HIGHEST_APART_S = 60.0
ALERT_MAX = 40
STREAK_MAX = 60
REVIEW_MAX = 20
BYTES_MAX = 200 * 1024 * 1024
UNLINKED_PRINT_S = 24 * 3600.0
RECORD_EVERY_S = 5.0
RECORDINGS_BYTES_MAX = 2 * 1024**3
DAY_S = 24 * 3600.0
INDEX_ENTRY = struct.Struct("<dfQI")
CONTEXT_TARGETS = ((15.0, 7.5), (60.0, 15.0))
"""How many seconds before a kept frame each of its context frames is wanted, and how far either side of that it may be."""
CONTEXT_EXCLUSION_S = 15.0
"""How close to a frame the reviewer removed a context frame may not be."""
CONTEXT_SHORTEST_PX = 320
TRACE_BUCKET_S = 5
TRACE_SETTINGS = (*ALERT_RULE, "model", "standard_vote")
STATUSES = ("running", "ready", "dismissed", "skipped", "queued", "sent")
RECORDED_STATUSES = ("running", "ready")
FRAME_KINDS = ("alert", "streak", "spike", "near", "spaced", "added", "bed")
LABELS = ("failure", "good")
BED_STATES = ("clear", "occupied", "debris", "purge_only", "plate_missing", "unclear")
BED_STAGES = ("before", "preparing", "finished", "recording", "manual")
PAUSE_STEPS = {("sent", "paused"): "held", ("held", "printing"): "resumed", ("held", "preparing"): "resumed"}
PAUSES = ("sent", "held", "resumed")
OUTCOMES = tuple(outcome.value for outcome in PrintOutcome)


@dataclass
class Scoring:
    """What was true when a frame was scored, kept beside it for training.

    Attributes:
        model: The detection model that scored it, as ``settings.model`` names
            it, followed by its profile when that is not ``normal``.
        runtime: The runtime the model ran on.
        tiled: Whether its camera has a crop, so it was scored square by square
            and took the worst, rather than by its middle square.
        streak: How many frames in a row, this one counted, scored at or over the
            threshold, which is 0 for one under it.
        status: What the monitor's printer reported, or None with no printer or
            before it has answered.
        progress: How far through the print the printer said it was, or None
            when the printer could not be read.
        threshold: The score the monitor alerted at with that model.
        consecutive: The configured streak length, or 1 for a detector, which
            has already weighed the frames before.
        standard_vote: Whether Standard used its two-out-of-three rule.
        cooldown_s: How long it waits before alerting again.
        on_defect: What it does to the printer when it alerts.
    """

    model: str
    runtime: str
    tiled: bool
    streak: int
    status: str | None
    progress: float | None
    threshold: float
    consecutive: int
    cooldown_s: int
    on_defect: str
    standard_vote: bool = False


SCORED_KEYS = tuple(scored.name for scored in fields(Scoring))


@dataclass
class _Run:
    """The frames over the threshold of a monitor's current streak.

    Attributes:
        held: The last of them, each with its JPEG, or with None for one already
            kept as spaced, waiting to learn whether they build an alert.
        fired: Whether the streak has fired an alert.
        gap: Whether the last hit could still support a vote across one clean frame.
    """

    held: deque[tuple[dict[str, Any], bytes | None]] = field(default_factory=deque)
    fired: bool = False
    gap: bool = False


@dataclass
class Review:
    """One watched print and the frames kept from it.

    Attributes:
        monitor_id: The monitor that watched it.
        started: Wall-clock time of its first frame.
        spacing_s: The gap between spaced frames, doubled each time they are thinned.
        ended: When the print finished, or None while it runs.
        status: ``running`` while the print runs, ``ready`` once it waits to be
            reviewed, ``dismissed`` when no review is wanted, ``skipped`` when
            the reviewer chose not to send it, ``queued`` while
            frames wait on the inbox and ``sent`` when all of them are in.
        submission: What the reviewer chose once they pressed Send: the label
            of every frame they kept, the model set on the printer, the frames
            already sent, the refusal code and retry time when queued, and the
            recording index and time of each frame's snapshotted context frames.
        frames: The kept frames in capture order. A bed photo has its capture
            stage instead of a score. Print frames have their id, time, score,
            kind (alert, streak, spike, near, spaced or added from the
            recording), stored size and ``Scoring``. Alert frames record the
            action, the status of any pause and ``unconfirmed`` if no second
            frame confirmed the fault. Earlier frames that triggered the alert
            carry its ID. Manually added frames keep their original label.
        underway: Whether the printer has reported the print past 0%, which
            spaced frames and near misses wait for.
        outcome: How the print ended, as far as its printer said.
        pauses: When the printer was seen to pause, each time it did.
    """

    id: str
    monitor_id: str
    started: float
    spacing_s: float
    ended: float | None = None
    status: str = "running"
    submission: dict[str, Any] | None = None
    frames: list[dict[str, Any]] = field(default_factory=list)
    underway: bool = False
    outcome: str | None = None
    pauses: list[float] = field(default_factory=list)

    def of_kind(self, kind: str) -> list[dict[str, Any]]:
        """The kept frames of one kind, in capture order."""
        return [frame for frame in self.frames if frame["kind"] == kind]

    @property
    def bed(self) -> dict[str, Any] | None:
        """Returns the unlabelled bed photo available to the reviewer."""
        return next((frame for frame in self.frames if frame["kind"] == "bed"), None)

    def unsent(self) -> list[dict[str, Any]]:
        """The frames the reviewer kept that the inbox has not taken yet."""
        submission = self.submission or {"labels": {}, "sent": []}
        return [frame for frame in self.frames if frame["id"] in submission["labels"] and frame["id"] not in submission["sent"]]

    def public(self) -> dict[str, Any]:
        """Summarises the review for the state event, without its frame list."""
        submission = self.submission or {}
        return {
            "id": self.id,
            "monitor_id": self.monitor_id,
            "started": self.started,
            "ended": self.ended,
            "status": self.status,
            "frames": len(self.frames),
            "bytes": sum(frame["size"] for frame in self.frames),
            "alerts": len(self.of_kind("alert")),
            "chosen": len(submission.get("sent", [])) if self.status == "sent" else len(submission.get("labels", {})),
            "sent": len(submission.get("sent", [])),
            "code": submission.get("code"),
            "retry_at": submission.get("retry_at"),
        }


def stored_review(record: dict[str, Any]) -> dict[str, Any]:
    """Checks a review read back from the state store.

    Args:
        record: One review as ``ReviewLibrary.persisted`` wrote it.

    Returns:
        The same record, with every kept frame and choice checked to be of the
        kind the rest of the engine reads it as.

    Raises:
        KeyError: If the record has no status.
        ValueError: If a value is not of the kind its field takes.
    """
    if not isinstance(record.get("monitor_id"), str):
        raise ValueError("its monitor is an id")
    if record["status"] not in STATUSES:
        raise ValueError("it has a status it cannot have")
    frames, submission, pauses = record.get("frames", []), record.get("submission"), record.get("pauses", [])
    for paused in pauses if isinstance(pauses, list) else [None]:
        clamp("when a pause began", paused, 0.0, sys.float_info.max)
    for frame in frames if isinstance(frames, list) else [None]:
        if not (isinstance(frame, dict) and isinstance(frame.get("id"), str) and frame.get("kind") in FRAME_KINDS):
            raise ValueError("its kept frames are not a list of frames")
        if frame["kind"] == "alert" and not isinstance(frame.get("action"), str):
            raise ValueError("a kept alert frame has no action")
        if frame["kind"] == "added" and frame.get("label") not in LABELS:
            raise ValueError("a frame added from the recording has no label")
        if frame["kind"] == "streak" and not isinstance(frame.get("alert"), str):
            raise ValueError("a kept streak frame names no alert")
        if frame.get("pause") not in (None, *PAUSES):
            raise ValueError("a kept alert frame's pause is in no state a pause can be in")
        if frame["kind"] == "bed":
            if frame.get("capture_stage") not in BED_STAGES:
                raise ValueError("a bed photo needs a capture stage")
        else:
            clamp("a kept frame's score", frame.get("score"), 0.0, sys.float_info.max)
        for key in ("ts", "size"):
            clamp(f"a kept frame's {key}", frame.get(key), 0.0, sys.float_info.max)
    bed_ids = {frame["id"] for frame in frames if frame["kind"] == "bed"}
    if submission is None:
        if record["status"] == "queued":
            raise ValueError("it is queued with nothing chosen to send")
    else:
        if not (
            isinstance(submission, dict)
            and {"labels", "printer", "sent", "code", "retry_at"} <= submission.keys()
            and isinstance(submission["labels"], dict)
            and all(isinstance(frame_id, str) and label in (BED_STATES if frame_id in bed_ids else LABELS) for frame_id, label in submission["labels"].items())
            and isinstance(submission["sent"], list)
            and all(isinstance(frame_id, str) for frame_id in submission["sent"])
            and isinstance(submission["printer"], str)
            and (submission["code"] is None or isinstance(submission["code"], str))
        ):
            raise ValueError("what was chosen to send is not a set of labels")
        if submission["retry_at"] is not None:
            clamp("the time to try sending again", submission["retry_at"], 0.0, sys.float_info.max)
        context = submission.setdefault("context", {})
        if not (
            isinstance(context, dict)
            and all(isinstance(picks, list) and all(isinstance(pick, dict) and type(pick.get("index")) is int and pick["index"] >= 0 for pick in picks) for picks in context.values())
        ):
            raise ValueError("the context frames chosen to send are not recorded frames")
        for picks in context.values():
            for pick in picks:
                clamp("a context frame's time", pick.get("ts"), 0.0, sys.float_info.max)
    if record.get("outcome") not in (None, *OUTCOMES):
        raise ValueError("it ended in a way no print can")
    if not isinstance(record.get("underway", False), bool):
        raise ValueError("whether it is underway is not a yes or no")
    clamp("started", record.get("started"), 0.0, sys.float_info.max)
    clamp("spacing_s", record.get("spacing_s"), 0.0, sys.float_info.max)
    if record.get("ended") is not None:
        clamp("ended", record["ended"], 0.0, sys.float_info.max)
    return record


def _raise_first(outcomes: list[Any]) -> None:
    """Raises the first failure among gathered results, so one that failed does not hide the others having run."""
    for outcome in outcomes:
        if isinstance(outcome, Exception):
            raise outcome


def frame_key(review_id: str, frame_id: str) -> str:
    """The file store key a kept frame's JPEG lives under."""
    return f"review-{review_id}-{frame_id}.jpg"


def recording_key(review_id: str) -> str:
    """The file store key a print's recorded JPEGs are written end to end under."""
    return f"recording-{review_id}.frames"


def index_key(review_id: str) -> str:
    """The file store key of a recording's index, one ``INDEX_ENTRY`` per frame."""
    return f"recording-{review_id}.index"


def context_key(review_id: str, index: int) -> str:
    """The file store key a recorded frame snapshotted to send as context lives under."""
    return f"review-{review_id}-ctx{index}.jpg"


def trace_key(review_id: str) -> str:
    """The file store key of a print's score trace, one JSON line per bucket."""
    return f"review-{review_id}.trace"


def _context_keys(review: Review) -> list[str]:
    """The keys of every context frame snapshotted to send with a review's chosen frames."""
    context = (review.submission or {}).get("context", {})
    return [context_key(review.id, index) for index in {pick["index"] for picks in context.values() for pick in picks}]


def _widened(buckets: list[list[Any]], bucket_s: int) -> list[list[Any]]:
    """Merges score trace buckets into ones ``bucket_s`` wide, keeping the highest score, the summed counts and the latest status and progress."""
    merged: dict[int, list[Any]] = {}
    for start, top, scored, over, status, progress in buckets:
        start -= start % bucket_s
        was = merged.get(start, [start, 0.0, 0, 0])
        merged[start] = [start, max(was[1], top), was[2] + scored, was[3] + over, status, progress]
    return sorted(merged.values(), key=lambda bucket: bucket[0])


@dataclass
class Recording:
    """The frames recorded through one print.

    Attributes:
        entries: Each frame's time, score, and where its JPEG begins and how
            long it runs in the recording file, in capture order.
        bytes: The size of every recorded JPEG together.
    """

    entries: list[tuple[float, float, int, int]] = field(default_factory=list)
    bytes: int = 0

    def add(self, ts: float, score: float, offset: int, size: int) -> None:
        """Notes one more recorded frame."""
        self.entries.append((ts, score, offset, size))
        self.bytes += size


class ReviewLibrary:
    """Chooses which frames of a print to keep and stores them, within a cap."""

    def __init__(self, platform: Platform) -> None:
        self._platform = platform
        self._reviews: dict[str, Review] = {}
        self._recordings: dict[str, Recording] = {}
        self._unrecorded: set[str] = set()
        self._unanswered: set[str] = set()
        self._not_prints: list[Review] = []
        self._runs: dict[str, _Run] = {}
        self._ended_runs: list[tuple[Review, _Run, int]] = []
        self._firing: dict[tuple[str, float], tuple[str, Scoring]] = {}
        self._buckets: dict[str, list[Any]] = {}
        self._paused: set[str] = set()
        self._submitting: set[str] = set()
        self._stops = 0

    def restore(self, records: list[dict[str, Any]]) -> None:
        """Loads reviews a previous run persisted."""
        self._reviews.update({record["id"]: Review(**record) for record in records})

    def persisted(self) -> list[dict[str, Any]]:
        """Serialises every review for the state store."""
        return [asdict(review) for review in self._reviews.values()]

    async def load_recordings(self) -> None:
        """Reads back the index of every review's recording a previous run left.

        A frame whose entry was cut short when the hub stopped is left out.
        """
        for review_id in self._reviews:
            try:
                index = await self._platform.files.read(index_key(review_id))
            except FileNotFoundError:
                continue
            recording = self._recordings[review_id] = Recording()
            for entry in INDEX_ENTRY.iter_unpack(index[: len(index) - len(index) % INDEX_ENTRY.size]):
                recording.add(*entry)

    def stored_keys(self) -> set[str]:
        """Every file store key a review names, its kept frames, its recording, its score trace and its snapshotted context frames."""
        return {
            key
            for review_id, review in self._reviews.items()
            for key in (recording_key(review_id), index_key(review_id), trace_key(review_id), *_context_keys(review), *(frame_key(review_id, frame["id"]) for frame in review.frames))
        }

    def public(self, recording_days: int) -> list[dict[str, Any]]:
        """Summarises every review for the state event.

        Args:
            recording_days: How many days a finished print's recording is kept.

        Returns:
            Each review's summary, with its recording's frame count, size and
            the time it will be deleted, or None for a print not recorded.
        """
        return [{**review.public(), "recording": self._recording_summary(review, recording_days)} for review in self._reviews.values()]

    def _recording_summary(self, review: Review, recording_days: int) -> dict[str, Any] | None:
        recording = self._recordings.get(review.id)
        if recording is None:
            return None
        expires = review.ended + recording_days * DAY_S if review.ended is not None else None
        return {"frames": len(recording.entries), "bytes": recording.bytes, "expires": expires}

    def timeline(self, review_id: str) -> list[list[float]]:
        """Each recorded frame's time and score, in capture order, or none for a print not recorded."""
        recording = self._recordings.get(review_id)
        return [[round(ts, 1), round(score, 4)] for ts, score, _, _ in recording.entries] if recording else []

    def context(self, review: Review, frame: dict[str, Any]) -> list[dict[str, Any]]:
        """The recorded frames to send beside a kept one, the nearest to each of ``CONTEXT_TARGETS`` before it.

        A streak frame has none, being one of the frames just before its alert,
        and none is taken from before a pause the frame came after.

        Returns:
            Each one's index in the recording and its time, or none for a print not recorded.
        """
        recording = self._recordings.get(review.id)
        if recording is None or frame["kind"] == "streak":
            return []
        picks = []
        for target_s, slack_s in CONTEXT_TARGETS:
            wanted = frame["ts"] - target_s
            start = bisect.bisect_left(recording.entries, wanted - slack_s, key=lambda entry: entry[0])
            end = bisect.bisect_right(recording.entries, wanted + slack_s, key=lambda entry: entry[0])
            near = [
                (abs(ts - wanted), index, ts)
                for index, (ts, *_) in enumerate(recording.entries[start:end], start)
                if not any(ts <= paused <= frame["ts"] for paused in review.pauses)
            ]
            if near:
                _, index, ts = min(near)
                picks.append({"index": index, "ts": ts})
        return picks

    async def read_context(self, review_id: str, picks: list[dict[str, Any]]) -> list[tuple[float, bytes]]:
        """Reads the context frames snapshotted for a kept frame, passing over any deleted by the print being submitted afresh.

        Returns:
            Each one's time and JPEG.
        """
        found = []
        for pick in picks:
            with contextlib.suppress(FileNotFoundError):
                found.append((pick["ts"], await self._platform.files.read(context_key(review_id, pick["index"]))))
        return found

    async def trace(self, review: Review) -> bytes | None:
        """The print's score trace, gzipped within ``TRACE_BYTES_MAX`` by widening its buckets.

        It holds when the print started and ended, the alert rule and model of
        its latest scored frame, the ids of the alert frames chosen to send and
        each bucket's start from when it began. A bucket line cut short when the
        hub stopped is passed over.

        Returns:
            The trace, or None for a print with no score counted.
        """
        try:
            logged = await self._platform.files.read(trace_key(review.id))
        except FileNotFoundError:
            logged = b""
        buckets = []
        for line in logged.splitlines():
            with contextlib.suppress(ValueError):
                buckets.append(json.loads(line))
        buckets += [self._buckets[review.id]] if review.id in self._buckets else []
        if not buckets:
            return None
        scored = next((frame for frame in reversed(review.frames) if "threshold" in frame), None)
        chosen = (review.submission or {}).get("labels", {})
        summary = {
            "v": 1,
            "started": round(review.started, 1),
            "ended": round(review.ended, 1),
            "settings": {key: scored.get(key) for key in TRACE_SETTINGS} if scored else None,
            "alerts": [frame["id"] for frame in review.of_kind("alert") if frame["id"] in chosen],
        }
        bucket_s = TRACE_BUCKET_S
        while len(gzipped := gzip.compress(json.dumps({**summary, "bucket_s": bucket_s, "buckets": _widened(buckets, bucket_s)}, separators=(",", ":")).encode(), mtime=0)) > TRACE_BYTES_MAX:
            bucket_s *= 2
        return gzipped

    async def recorded_frame(self, review_id: str, index: int) -> tuple[float, float, bytes]:
        """Reads one frame of a print's recording.

        Args:
            review_id: The review the print belongs to.
            index: The frame's place in the recording, from 0.

        Returns:
            The frame's time, its score and its JPEG.

        Raises:
            LookupError: If the print has no recording or none that long.
        """
        recording = self._recordings.get(review_id)
        if recording is None or not 0 <= index < len(recording.entries):
            raise LookupError(f"no recorded frame {index} of review {review_id}")
        ts, score, offset, size = recording.entries[index]
        return ts, score, await self._platform.files.read_range(recording_key(review_id), offset, size)

    async def add(self, review_id: str, index: int, label: str) -> None:
        """Keeps a frame from a finished print's recording, so it can be sent with the rest.

        Args:
            review_id: The review the print belongs to.
            index: The frame's place in the recording, from 0.
            label: Whether the reviewer added it as ``good`` or as a ``failure``.

        Raises:
            LookupError: If there is no such review, or no such recorded frame.
            ValueError: If the print is running or was already sent, the frame
                was added before, the label is neither, or the print already
                holds as many added frames as can be sent in a day.
        """
        review = self._reviews.get(review_id)
        if review is None:
            raise LookupError(f"no review {review_id}")
        if review.status in ("running", "queued", "sent"):
            raise ValueError("frames are added to a print once it has finished, before it is sent")
        if label not in LABELS:
            raise ValueError("a frame is added as good or as a failure")
        ts, score, jpeg = await self.recorded_frame(review_id, index)
        added = review.of_kind("added")
        if any(frame["ts"] == ts for frame in added):
            raise ValueError("that frame was already added")
        if len(added) >= FRAMES_PER_DAY:
            raise ValueError(f"a print can have at most {FRAMES_PER_DAY} frames added")
        await self._keep(review, {"ts": ts, "score": round(score, 4), "kind": "added", "label": label}, jpeg, self._stops)

    async def set_bed(self, review: Review, stage: str, ts: float, image: Frame | bytes | None) -> None:
        """Replaces the local candidate without choosing it for upload.

        Args:
            review: Print to keep the photo with.
            stage: When or how the photo was captured.
            ts: Capture time.
            image: Camera frame, recorded JPEG or None to discard the photo.

        Raises:
            ValueError: If the print changed or the frame could not be saved.
        """
        previous = review.bed
        if review.status in ("queued", "sent") or review.id in self._submitting:
            raise ValueError("this review is already being sent")
        if image is not None:
            record = {"kind": "bed", "capture_stage": stage, "ts": ts}
            if not await self._keep(review, record, image, self._stops):
                raise ValueError("could not keep the bed photo")
        if previous:
            await self._drop(review, [previous])

    def stop_recording(self, review_ids: list[str]) -> None:
        """Has the next tidy delete these prints' recordings, and records no more of a print still running."""
        self._unrecorded.update(review_ids)

    async def expire_beds(self, now: float) -> bool:
        """Deletes unsubmitted bed photos seven days after capture or print end, whichever is later."""
        expired = [
            (review, photo)
            for review in self._reviews.values()
            if review.ended and review.status != "queued" and review.id not in self._submitting
            and (photo := review.bed) and max(review.ended, photo["ts"]) + 7 * DAY_S <= now
        ]
        for review, photo in expired:
            await self._drop(review, [photo])
        return bool(expired)

    async def tidy_recordings(self, now: float, recording_days: int) -> bool:
        """Deletes every recording that is no longer wanted.

        A recording lasts while its print runs or waits to be reviewed, and
        until ``recording_days`` after the print ended. Pressing Send or Not
        this print, the review being switched off, the print being dropped and
        recording being switched off all end it, as does the reviewer deleting it.

        Args:
            now: Wall-clock time.
            recording_days: How many days a finished print's recording is kept, 0 when recording is off.

        Returns:
            Whether any recording was deleted.

        Raises:
            OSError: If a file could not be deleted, once all the rest were tried.
        """
        unwanted = [
            review_id
            for review_id in self._recordings
            if (review := self._reviews.get(review_id)) is None
            or review.status not in RECORDED_STATUSES
            or not recording_days
            or review_id in self._unrecorded
            or (review.ended is not None and review.ended + recording_days * DAY_S <= now)
        ]
        self._unrecorded &= {review.id for review in self._reviews.values() if review.ended is None}
        for review_id in unwanted:
            del self._recordings[review_id]
        outcomes = await asyncio.gather(*(self._remove_recording(review_id) for review_id in unwanted), return_exceptions=True)
        _raise_first(outcomes)
        return bool(unwanted)

    async def finish_settled(self) -> bool:
        """Finishes the file work queued by ``settle``.

        Deletes watches that turned out to be no print, and keeps spikes from
        any over-threshold streak that was still open when its print ended.

        Returns:
            Whether any settled print gained spike frames and should be saved.

        Raises:
            OSError: If a file could not be stored or deleted, once the rest were tried.
        """
        not_prints, self._not_prints = self._not_prints, []
        ended_runs, self._ended_runs = self._ended_runs, []
        saved = False
        outcomes: list[Any] = list(await asyncio.gather(*(self._discard(review) for review in not_prints), return_exceptions=True))
        for review, run, stops in ended_runs:
            if self._reviews.get(review.id) is not review or self._stops != stops or review.status not in ("ready", "dismissed"):
                continue
            try:
                if await self._flush_run(review, run, stops):
                    if review.status == "dismissed":
                        review.status = "ready"
                    saved = True
            except Exception as exc:
                outcomes.append(exc)
        _raise_first(outcomes)
        return saved

    async def _remove_recording(self, review_id: str) -> None:
        await asyncio.gather(self._platform.files.remove(recording_key(review_id)), self._platform.files.remove(index_key(review_id)))

    async def _record(self, review: Review, frame: Frame, score: float, ts: float) -> None:
        """Adds a frame to a running print's recording once the gap since the last has passed.

        The oldest other recordings are deleted to make room under
        ``RECORDINGS_BYTES_MAX``, and the frame is passed over when that is not enough.
        """
        if review.id in self._unrecorded:
            return
        recording = self._recordings.setdefault(review.id, Recording())
        if recording.entries and ts - recording.entries[-1][0] < RECORD_EVERY_S:
            return
        jpeg = await self.jpeg(frame)
        if not jpeg or not await self._make_room(len(jpeg), review.id):
            return
        offset = await self._platform.files.append(recording_key(review.id), jpeg)
        if self._recordings.get(review.id) is not recording or self._reviews.get(review.id) is not review:
            await self._remove_recording(review.id)
            return
        await self._platform.files.append(index_key(review.id), INDEX_ENTRY.pack(ts, score, offset, len(jpeg)))
        recording.add(ts, score, offset, len(jpeg))

    async def _make_room(self, size: int, keeping: str) -> bool:
        """Deletes the recordings of the prints that began first until ``size`` more bytes fit, returning whether they do."""
        others = sorted((review_id for review_id in self._recordings if review_id != keeping), key=lambda review_id: self._reviews[review_id].started if review_id in self._reviews else 0.0)
        while others and sum(recording.bytes for recording in self._recordings.values()) + size > RECORDINGS_BYTES_MAX:
            review_id = others.pop(0)
            del self._recordings[review_id]
            await self._remove_recording(review_id)
        return sum(recording.bytes for recording in self._recordings.values()) + size <= RECORDINGS_BYTES_MAX

    def get(self, review_id: str) -> Review | None:
        """Returns a review by id, or None."""
        return self._reviews.get(review_id)

    def alert_frames(self, monitor_id: str) -> list[dict[str, Any]]:
        """Every kept alert frame of a monitor, oldest first."""
        return [frame for review in self._reviews.values() if review.monitor_id == monitor_id for frame in review.of_kind("alert")]

    async def read(self, monitor_id: str, frame_id: str) -> bytes | None:
        """Returns a kept frame's JPEG bytes, or None if the monitor has no such frame."""
        for review in self._reviews.values():
            if review.monitor_id == monitor_id and any(frame["id"] == frame_id for frame in review.frames):
                return await self._platform.files.read(frame_key(review.id, frame_id))
        return None

    async def sample(self, monitor: dict[str, Any], frame: Frame, score: float, ts: float, scoring: Scoring, fired: bool, recording: bool, answered: bool) -> bool:
        """Considers one scored frame for a monitor's running print.

        Every frame the monitor watches counts, so a print is kept and recorded
        from the moment its monitor starts watching. Spaced frames and near
        misses wait until the print is underway, meaning its printer reports
        printing past 0%, since a printer heating and levelling shows an empty
        bed. A monitor with no printer, or whose printer has not answered yet,
        cannot tell, so they start at once there, as watching does. A frame is kept as
        spaced when the print's current gap has passed since the last one, and
        otherwise as a near miss when it scored under the threshold but above
        the near misses already held.

        A frame at or over the threshold is held until it is known whether it
        builds an alert. Keep the preceding ``consecutive - 1`` hits, or the
        hits in the last two observations for Standard. One that drops out of that
        window, or whose streak breaks first, is a spike, kept as near misses
        are. One whose streak already fired is neither, since an alert-only
        monitor re-alerts on a lasting defect every cooldown. The frame that
        fires is kept by ``keep_alert``, under an id reserved here before
        anything is awaited, since its response is already scheduled.

        Args:
            monitor: The monitor record the score belongs to.
            frame: The frame that produced the score.
            score: Defect score in [0, 1].
            ts: Wall-clock time of the score.
            scoring: What was true when it was scored.
            fired: Whether it fired an alert.
            recording: Whether prints are recorded for scrubbing in their review.
            answered: Whether the monitor has no printer, or its printer has
                answered since it was linked or its connection was edited.

        Returns:
            Whether the kept frames changed.
        """
        monitor_id = monitor["id"]
        if fired:
            alert_id = uuid.uuid4().hex[:12]
            self._firing[monitor_id, ts] = (alert_id, scoring)
        record = {"ts": ts, "score": round(score, 4), **asdict(scoring)}
        stops = self._stops
        review = self.running(monitor_id)
        if review is None:
            review = await self._begin(monitor_id, ts)
            if not answered:
                self._unanswered.add(review.id)
        elif answered:
            self._unanswered.discard(review.id)
        await self._trace(review, ts, score, scoring, stops)
        if recording:
            await self._record(review, frame, record["score"], ts)
        changed = not review.underway and scoring.status == "printing" and (scoring.progress or 0.0) > 0.0
        review.underway = review.underway or changed
        printing = review.underway or not monitor.get("printer_id") or not answered
        over = score >= scoring.threshold
        run = self._runs.get(monitor_id)
        if run and (not over or scoring.streak == 1):
            if scoring.standard_vote and not over and run.held and not run.gap:
                run.gap = True
                changed = await self._trim_run(review, run, 1, stops) or changed
            elif not (scoring.standard_vote and fired and run.gap):
                changed = await self._end_run(review, monitor_id, stops) or changed
        if fired:
            await self._promote(review, monitor_id, alert_id, stops)
            return True
        spaced = review.of_kind("spaced")
        spacing = printing and (not spaced or ts - spaced[-1]["ts"] >= review.spacing_s)
        kept_spaced = None
        if spacing:
            kept_spaced = await self._keep(review, {**record, "kind": "spaced"}, frame, stops)
            if len(spaced) + 1 >= SPACED_MAX:
                await self._drop(review, review.of_kind("spaced")[1::2])
                review.spacing_s *= 2
            changed = True
        if over:
            return await self._hold(review, monitor, record, kept_spaced if kept_spaced in review.frames else None, frame, stops) or changed
        if spacing or not printing:
            return changed
        return await self._contend(review, "near", record, frame, stops) or changed

    async def _trace(self, review: Review, ts: float, score: float, scoring: Scoring, stops: int) -> None:
        """Counts a scored frame into its print's score trace, appending the bucket before once a new one begins."""
        start = max(0, int(ts - review.started)) // TRACE_BUCKET_S * TRACE_BUCKET_S
        closed = self._buckets.get(review.id)
        bucket = closed if closed and closed[0] == start else [start, 0.0, 0, 0]
        progress = None if scoring.progress is None else round(scoring.progress, 1)
        self._buckets[review.id] = [start, max(bucket[1], round(score, 3)), bucket[2] + 1, bucket[3] + (score >= scoring.threshold), scoring.status, progress]
        if closed is None or closed is bucket:
            return
        await self._platform.files.append(trace_key(review.id), json.dumps(closed, separators=(",", ":")).encode() + b"\n")
        if self._reviews.get(review.id) is not review or self._stops != stops:
            await self._platform.files.remove(trace_key(review.id))

    async def _hold(self, review: Review, monitor: dict[str, Any], record: dict[str, Any], spaced: dict[str, Any] | None, frame: Frame, stops: int) -> bool:
        """Holds a frame over the threshold in its monitor's streak, letting the oldest go as a spike once it is too old to build the alert.

        Returns:
            Whether the kept frames changed.
        """
        run = self._runs.setdefault(monitor["id"], _Run())
        if run.fired:
            return False
        run.held.append((spaced, None) if spaced else (record, await self.jpeg(frame)))
        limit = 2 if record["standard_vote"] else record["consecutive"] - 1
        return await self._trim_run(review, run, limit, stops)

    async def _trim_run(self, review: Review, run: _Run, limit: int, stops: int) -> bool:
        changed = False
        while len(run.held) > limit:
            earliest, jpeg = run.held.popleft()
            if jpeg:
                changed = await self._contend(review, "spike", earliest, jpeg, stops) or changed
        return changed

    async def _end_run(self, review: Review, monitor_id: str, stops: int) -> bool:
        """Ends a monitor's streak, keeping the highest of what it held as spikes unless it fired.

        Returns:
            Whether the kept frames changed.
        """
        return await self._flush_run(review, self._runs.pop(monitor_id), stops)

    async def _flush_run(self, review: Review, run: _Run, stops: int) -> bool:
        """Keeps the highest of a finished streak's held frames as spikes unless it fired.

        Returns:
            Whether the kept frames changed.
        """
        if run.fired:
            return False
        changed = False
        for record, jpeg in sorted(((record, jpeg) for record, jpeg in run.held if jpeg), key=lambda held: held[0]["score"], reverse=True):
            changed = await self._contend(review, "spike", record, jpeg, stops) or changed
        return changed

    async def _promote(self, review: Review, monitor_id: str, alert_id: str, stops: int) -> None:
        """Keeps the frames a monitor held as the streak behind the alert it just fired.

        A frame already kept as spaced stays spaced and names the alert too. The
        print keeps at most STREAK_MAX streak frames, dropping the oldest alert's
        whole streak first.
        """
        run = self._runs.setdefault(monitor_id, _Run())
        held, run.held, run.fired = list(run.held), deque(), True
        for record, jpeg in held:
            if jpeg is None:
                if record in review.frames:
                    record["alert"] = alert_id
            else:
                await self._keep(review, {**record, "kind": "streak", "alert": alert_id}, jpeg, stops)
        streaks = review.of_kind("streak")
        oldest = list(dict.fromkeys(kept["alert"] for kept in streaks))
        dropping: list[dict[str, Any]] = []
        while len(streaks) - len(dropping) > STREAK_MAX:
            first = oldest.pop(0)
            dropping += [kept for kept in streaks if kept["alert"] == first]
        await self._drop(review, dropping)

    async def _contend(self, review: Review, kind: str, record: dict[str, Any], image: Frame | bytes, stops: int) -> bool:
        """Keeps a frame among the highest scoring of its kind, HIGHEST_MAX a print and HIGHEST_APART_S apart.

        Returns:
            Whether it outscored the frames of its kind it competes with.
        """
        rivals = review.of_kind(kind)
        neighbour = next((kept for kept in rivals if abs(record["ts"] - kept["ts"]) < HIGHEST_APART_S), None)
        outscored = neighbour or (min(rivals, key=lambda kept: kept["score"]) if len(rivals) >= HIGHEST_MAX else None)
        if outscored and record["score"] <= outscored["score"]:
            return False
        await self._keep(review, {**record, "kind": kind}, image, stops)
        if outscored:
            await self._drop(review, [outscored])
        return True

    async def keep_alert(self, monitor_id: str, alert: dict[str, Any], frame: Frame) -> None:
        """Keeps the frame that fired an alert in the monitor's running print.

        It is kept under the id ``sample`` reserved for it, with what was true
        when it was scored, so the streak behind it names it. An alert dropped
        for being older than the last ALERT_MAX takes its streak with it. A
        pause the printer took starts out ``sent`` and is followed by ``settle``.
        """
        alert_id, scoring = self._firing.pop((monitor_id, alert["ts"]), (None, None))
        review = self.running(monitor_id) or await self._begin(monitor_id, alert["ts"])
        record = {"ts": alert["ts"], "score": alert["score"], **(asdict(scoring) if scoring else {}), "kind": "alert", "action": alert["action"]}
        if alert["action"] == "pause":
            record["pause"] = "sent"
        if alert.get("unconfirmed"):
            record["unconfirmed"] = True
        kept = await self._keep(review, record, frame, self._stops, alert_id)
        if kept and "diagnosis" in alert:
            kept["diagnosis"] = alert["diagnosis"]
        dropped = {kept["id"] for kept in review.of_kind("alert")[:-ALERT_MAX]}
        await self._drop(review, [kept for kept in review.frames if kept["id"] in dropped or (kept["kind"] == "streak" and kept["alert"] in dropped)])

    def settle(self, monitors: dict[str, dict[str, Any]], printers: "PrinterRegistry", responding: set[str], wanted: bool) -> bool:
        """Follows every running print's printer, and ends the review of each print that is over.

        A print is over once its printer positively reports it is idle or has
        failed, or the monitor is switched off. A monitor with no printer, or
        one started by hand before its print, has no print end, so its print is
        over after a day. A pause is part of the
        same print, and a printer that cannot be read keeps the review running. So
        does a defect response still in flight, since the command that stops a
        print is sent before the frame that fired it is kept. A print with no
        frames kept has nothing to review, so it never waits for one.

        A monitor watches a printer it has not heard from yet, as after its
        connection is edited. When that printer's first answer is that it is
        idle or has failed and nothing alerted, what was watched was no print,
        so it is dropped and ``finish_settled`` deletes its files.

        A print that ends keeps how, as its printer said on the read that ended
        it, and none when the printer does not say or the print ended by the
        monitor being switched off or a day passing. A pause an alert took
        counts as resumed only once the printer was seen paused and then
        printing or preparing again, since a read landing before the pause took effect
        still shows the print running.

        Args:
            monitors: Every monitor record by id.
            printers: The printer registry.
            responding: Ids of the monitors with a printer action in flight.
            wanted: Whether finished prints should wait to be reviewed.

        Returns:
            Whether any review ended or a pause it follows moved on.
        """
        changed = False
        now = time.time()
        for review in [review for review in self._reviews.values() if review.ended is None]:
            monitor = monitors.get(review.monitor_id)
            printer = printers.get(monitor.get("printer_id") or "") if monitor else None
            changed = self._follow_pause(review, printer) or changed
            changed = self._note_pause(review, printer, now) or changed
            no_print_end = monitor and (not monitor["printer_id"] or monitor["override"])
            day_long = no_print_end and now - review.started >= UNLINKED_PRINT_S
            over = printer and not no_print_end and printer.reported_status in ENDED_STATUSES
            if review.monitor_id in responding or (monitor and monitor_on(monitor) and not over and not day_long):
                continue
            review.ended = now
            review.outcome = printer.device_state["outcome"] if over and printer.device_state else None
            run = self._runs.pop(review.monitor_id, None)
            if review.id in self._unanswered and over and not review.of_kind("alert"):
                self._reviews.pop(review.id)
                self._not_prints.append(review)
            else:
                if wanted and run and not run.fired and any(jpeg for _, jpeg in run.held):
                    self._ended_runs.append((review, run, self._stops))
                review.status = "ready" if wanted and review.frames else "dismissed"
            self._unanswered.discard(review.id)
            self._paused.discard(review.id)
            changed = True
        return changed

    def _note_pause(self, review: Review, printer: "Printer | None", now: float) -> bool:
        """Notes when the print's printer is first seen paused, since no context frame is sent from across a pause.

        Returns:
            Whether a pause began.
        """
        if printer is None or printer.reported_status != "paused":
            self._paused.discard(review.id)
            return False
        if review.id in self._paused:
            return False
        self._paused.add(review.id)
        review.pauses.append(now)
        return True

    def _follow_pause(self, review: Review, printer: "Printer | None") -> bool:
        """Moves the latest pause an alert took that is not yet resumed on by what its printer reports.

        Returns:
            Whether it moved on.
        """
        pausing = next((kept for kept in reversed(review.of_kind("alert")) if kept.get("pause") in ("sent", "held")), None)
        step = PAUSE_STEPS.get((pausing["pause"], printer.reported_status)) if pausing and printer else None
        if step:
            pausing["pause"] = step
        return step is not None

    async def submit(self, review_id: str, failures: set[str], removed: set[str], printer: str, bed: dict[str, str] | None = None) -> Review:
        """Records the reviewer's choices for a finished print, ready to send.

        Frames an earlier send already got into the inbox, and that are still
        chosen, stay sent. Each chosen frame's context frames are snapshotted
        at ``CONTEXT_SHORTEST_PX``, since the recording is deleted once the
        print is queued, and one that would not fit the inbox is left out. A
        print submitted afresh once its recording has gone keeps the ones
        snapshotted before. None is sent from within ``CONTEXT_EXCLUSION_S``
        of a removed frame, and a snapshot no longer sent is deleted.

        Args:
            review_id: The review being sent.
            failures: Ids of the frames that show a failure. Every other kept frame is good.
            removed: Ids of the frames the reviewer chose not to send.
            printer: The model set on the monitor's printer, or an empty string.
            bed: The exact photo id and bed state explicitly chosen for upload.

        Raises:
            LookupError: If there is no such review.
            ValueError: If the print is still running, was already sent, is
                being submitted already or changed while it was, or no frame or
                more than a day's frames are left to send.
            OSError: If a snapshot could not be stored, or one no longer sent deleted.
        """
        review = self._reviews.get(review_id)
        if review is None:
            raise LookupError(f"no review {review_id}")
        if review.status in ("running", "sent"):
            raise ValueError("a print is reviewed once, after it has finished")
        if review_id in self._submitting:
            raise ValueError("that print is already being readied to send")
        photo = review.bed
        recording_ts = photo["ts"] if bed and photo and photo["capture_stage"] == "recording" else None
        labels = {
            frame["id"]: "failure" if frame["id"] in failures else "good"
            for frame in review.frames
            if frame["kind"] != "bed" and frame["id"] not in removed and frame["ts"] != recording_ts
        }
        if bed is not None:
            if not photo or not isinstance(bed, dict) or bed.get("id") != photo["id"] or bed.get("state") not in BED_STATES or photo["id"] in removed:
                raise ValueError("choose a label for the current bed photo")
            labels[photo["id"]] = bed["state"]
        if not labels:
            raise ValueError("there are no frames left to send")
        if len(labels) > FRAMES_PER_DAY:
            raise ValueError(f"a print sends at most {FRAMES_PER_DAY} frames, as many as the inbox takes from a hub in a day")
        prior, stops = review.submission, self._stops
        removed_at = [frame["ts"] for frame in review.frames if frame["id"] in removed or frame["kind"] == "bed"]
        before = (prior or {}).get("context", {})
        context = {
            frame["id"]: [pick for pick in self.context(review, frame) or before.get(frame["id"], []) if all(abs(pick["ts"] - ts) > CONTEXT_EXCLUSION_S for ts in removed_at)]
            for frame in review.frames
            if frame["kind"] != "bed" and frame["id"] in labels and frame["id"] not in (prior or {}).get("sent", [])
        }
        had = set(_context_keys(review))
        written: list[str] = []
        self._submitting.add(review_id)
        try:
            for index in {pick["index"] for picks in context.values() for pick in picks}:
                if context_key(review_id, index) not in had and (jpeg := await self._context_jpeg(review_id, index)):
                    await self._platform.files.store(context_key(review_id, index), as_chunks(jpeg))
                    written.append(context_key(review_id, index))
            if self._reviews.get(review_id) is not review or self._stops != stops or review.submission is not prior or review.status in ("running", "sent"):
                raise ValueError("that print changed while it was being readied to send, so try again")
        except BaseException:
            await asyncio.gather(*(self._platform.files.remove(key) for key in written), return_exceptions=True)
            raise
        finally:
            self._submitting.discard(review_id)
        stored = had | set(written)
        sent = [frame_id for frame_id in (prior or {}).get("sent", []) if frame_id in labels]
        context = {frame_id: kept for frame_id, picks in context.items() if (kept := [pick for pick in picks if context_key(review_id, pick["index"]) in stored])}
        review.submission = {"labels": labels, "printer": printer, "sent": sent, "code": None, "retry_at": None, "context": context}
        review.status = "queued"
        if photo and bed is None:
            await self._drop(review, [photo])
        await self.remove_files(had - set(_context_keys(review)))
        return review

    async def _context_jpeg(self, review_id: str, index: int) -> bytes | None:
        """Encodes a recorded frame at the size sent as context, or None if it is gone, cannot be decoded or would not fit the inbox."""
        try:
            _, _, jpeg = await self.recorded_frame(review_id, index)
        except (LookupError, FileNotFoundError):
            return None
        rgb = await self._platform.decode_jpeg(jpeg)
        small = await self._platform.encode_jpeg(await asyncio.to_thread(vision.shrink, rgb, CONTEXT_SHORTEST_PX)) if rgb is not None else None
        return small if small and len(small) <= CONTEXT_BYTES_MAX else None

    async def finish_sending(self, review: Review) -> None:
        """Ends a print's send once every chosen frame was tried, deleting its context frames, and its score trace if any frame went.

        A print the inbox took a frame of is sent, and one it took none of
        goes back to waiting for a review.

        Raises:
            OSError: If a file could not be deleted, once the rest were tried.
        """
        keys = _context_keys(review)
        if review.submission["sent"]:
            review.status = "sent"
            if photo := review.bed:
                review.submission["labels"].pop(photo["id"], None)
                await self._drop(review, [photo])
            keys.append(trace_key(review.id))
            self._buckets.pop(review.id, None)
        else:
            review.submission, review.status = None, "ready"
        await self.remove_files(keys)

    async def remove_files(self, keys: Iterable[str]) -> None:
        """Deletes files from the store, trying every one.

        Raises:
            OSError: If a file could not be deleted, once the rest were tried.
        """
        _raise_first(await asyncio.gather(*(self._platform.files.remove(key) for key in keys), return_exceptions=True))

    async def dismiss(self, review_id: str) -> None:
        """Marks a finished print as one the reviewer chose not to send, keeping its frames and deleting any context frames snapshotted to send.

        Raises:
            LookupError: If there is no such review.
            ValueError: If the print is still running or was already sent.
            OSError: If a snapshot could not be deleted, once the rest were tried.
        """
        review = self._reviews.get(review_id)
        if review is None:
            raise LookupError(f"no review {review_id}")
        if review.status in ("running", "sent"):
            raise ValueError("only a finished, unsent print can be dismissed")
        keys = _context_keys(review)
        review.submission, review.status = None, "skipped"
        await self.remove_files(keys)

    async def delete(self, review_id: str) -> None:
        """Deletes a finished print the reviewer chose to ignore, with its frames and recording.

        Raises:
            LookupError: If there is no such review.
            ValueError: If the print is still running or its frames are being sent.
            OSError: If a file could not be deleted, once the rest were tried.
        """
        review = self._reviews.get(review_id)
        if review is None:
            raise LookupError(f"no review {review_id}")
        if review.status in ("running", "queued"):
            raise ValueError("a print can only be ignored once it has finished and is not being sent")
        await self._discard(review)

    async def stop_asking(self) -> None:
        """Dismisses every print waiting to be reviewed or sent, keeps only alert frames and deletes every recording, score trace and snapshot.

        The alert frames stay because the risk history shows them. A print
        still running loses the frames kept so far and is dismissed when it
        ends, and so does a frame that was still being stored. Every print is
        settled and every file is tried even when one cannot be deleted.

        Raises:
            OSError: If a frame's file could not be deleted, once all the rest were.
        """
        self._stops += 1
        self._runs.clear()
        self._ended_runs.clear()
        self._firing.clear()
        self._buckets.clear()
        reviews = list(self._reviews.values())
        traces = [key for review in reviews for key in (trace_key(review.id), *_context_keys(review))]
        for review in reviews:
            if review.status in ("ready", "queued"):
                review.submission, review.status = None, "dismissed"
        recorded = list(self._recordings)
        self._recordings.clear()
        outcomes = await asyncio.gather(
            *(self._drop(review, [frame for frame in review.frames if frame["kind"] != "alert"]) for review in reviews),
            *(self._remove_recording(review_id) for review_id in recorded),
            self.remove_files(traces),
            return_exceptions=True,
        )
        _raise_first(outcomes)

    def due(self, now: float) -> list[Review]:
        """The queued reviews whose retry time has passed, or whose send was cut short before it set one."""
        return [review for review in self._reviews.values() if review.status == "queued" and (review.submission["retry_at"] or 0.0) <= now]

    async def forget(self, monitor_id: str) -> None:
        """Deletes every review of a monitor, with their frames and recordings.

        Every review is forgotten and every file is tried even when one cannot be deleted.

        Raises:
            OSError: If a frame's file could not be deleted, once all the rest were.
        """
        reviews = [review for review in self._reviews.values() if review.monitor_id == monitor_id]
        self._runs.pop(monitor_id, None)
        self._firing = {alert: reserved for alert, reserved in self._firing.items() if alert[0] != monitor_id}
        for review in reviews:
            self._reviews.pop(review.id)
        outcomes = await asyncio.gather(*(self._discard(review) for review in reviews), return_exceptions=True)
        _raise_first(outcomes)

    def running(self, monitor_id: str) -> Review | None:
        """Returns the open review for a monitor, if any."""
        return next((review for review in self._reviews.values() if review.monitor_id == monitor_id and review.ended is None), None)

    async def _begin(self, monitor_id: str, ts: float) -> Review:
        """Opens a review, dropping the oldest finished ones to stay within the caps.

        Prints still running are not counted, so a hub with many monitors keeps finished ones too.
        A print queued to send is never dropped, since it leaves when it is sent or dismissed, and
        is not counted either, or enough of them would have each new print drop the one before it.
        A print left with no frames goes before any that has some.
        """
        droppable = sorted(
            (review for review in self._reviews.values() if review.ended is not None and review.status != "queued"),
            key=lambda review: (bool(review.frames), review.started),
        )
        review = Review(id=uuid.uuid4().hex[:12], monitor_id=monitor_id, started=ts, spacing_s=SPACED_START_S)
        self._reviews[review.id] = review
        while droppable and (len(droppable) >= REVIEW_MAX or self._stored_bytes() > BYTES_MAX):
            await self._discard(droppable.pop(0))
        return review

    def _stored_bytes(self) -> int:
        return sum(frame["size"] for review in self._reviews.values() for frame in review.frames)

    async def jpeg(self, frame: Frame) -> bytes | None:
        """Encodes a frame at the size kept for review and sent for training, or None if it could not be."""
        return await self._platform.encode_jpeg(await asyncio.to_thread(vision.shrink, frame.rgb, SHORTEST_PX))

    async def _keep(self, review: Review, record: dict[str, Any], image: Frame | bytes, stops: int, frame_id: str | None = None) -> dict[str, Any] | None:
        """Stores a frame in capture order, unless its review was deleted or the review was switched off since ``stops`` was read.

        Args:
            review: The print it belongs to.
            record: Its time, score, kind and whatever else is kept of it.
            image: The frame, or its JPEG when that is already encoded.
            stops: How many times the review had been switched off when the frame was considered.
            frame_id: The id reserved for it, if one was.

        Returns:
            Its kept record, or None if it was not kept.
        """
        previous = review.bed if record["kind"] == "bed" else None
        jpeg = image if isinstance(image, bytes) else await self.jpeg(image)
        if not jpeg:
            return None
        frame_id = frame_id or uuid.uuid4().hex[:12]
        size = await self._platform.files.store(frame_key(review.id, frame_id), as_chunks(jpeg))
        changed = record["kind"] == "bed" and (review.bed is not previous or review.status in ("queued", "sent") or review.id in self._submitting)
        if changed or self._reviews.get(review.id) is not review or (record["kind"] != "alert" and self._stops != stops):
            await self._platform.files.remove(frame_key(review.id, frame_id))
            return None
        kept = {"id": frame_id, **record, "size": size}
        bisect.insort(review.frames, kept, key=lambda frame: frame["ts"])
        return kept

    async def _drop(self, review: Review, frames: list[dict[str, Any]]) -> None:
        """Forgets frames before deleting their files, so two drops that overlap cannot trip over each other.

        Raises:
            OSError: If a file could not be deleted, once the rest were tried.
        """
        review.frames = [kept for kept in review.frames if kept not in frames]
        if review.status == "ready" and not review.frames:
            review.status = "dismissed"
        outcomes = await asyncio.gather(*(self._platform.files.remove(frame_key(review.id, frame["id"])) for frame in frames), return_exceptions=True)
        _raise_first(outcomes)

    async def _discard(self, review: Review) -> None:
        """Forgets a review and its recording before deleting their files and its score trace, so two prints that begin together cannot both evict it.

        Raises:
            OSError: If a file could not be deleted, once the rest were tried.
        """
        self._reviews.pop(review.id, None)
        self._recordings.pop(review.id, None)
        self._buckets.pop(review.id, None)
        outcomes = await asyncio.gather(
            self._drop(review, list(review.frames)),
            self._remove_recording(review.id),
            self.remove_files([trace_key(review.id), *_context_keys(review)]),
            return_exceptions=True,
        )
        _raise_first(outcomes)
