"""The hub's implementation of the platform contract."""

from __future__ import annotations

import asyncio
import base64
import io
import logging
import os
import re
import stat
import struct
import subprocess
import sys
import threading
import time
import zlib
from contextlib import AbstractAsyncContextManager, AbstractContextManager, nullcontext
from fractions import Fraction
from functools import partial
from importlib import metadata
from pathlib import Path
from typing import Any, AsyncIterable, Callable, Iterator
from urllib.parse import urlsplit

import av
import httpx
import numpy as np
import websockets
from av.codec.context import Flags
from av.video.reformatter import VideoReformatter
from ..engine import detector, logs
from ..engine.adapters import redirect_message
from ..engine.platform import CAMERA_OPEN_WAIT_S as OPEN_WAIT_S
from ..engine.platform import PLUGIN_HEADER, Frame, Notice, Redirects, Updater
from ..engine.reports import scrub_url, url_secrets
from .bambu_camera import open_bambu_jpeg_stream
from .benchmark import Benchmark
from .events import parse_json, require_finite
from .inference import DetectorInference, Inference, default_config
from .mediamtx import MediaMTX, pull_source
from .model_store import ModelStore
from .plugins import WasmPluginRuntime
from .public_network import PublicOnlyTransport, connect_to_public
from .publish import H264Push
from .state_file import StateFile, prepare_data_directory

FPS_SAMPLE_FRAMES = 25
FPS_SAMPLE_S = 5.0
READER_STOP_WAIT_S = 6.0
"""How long a closed source's reader is given to end before its camera is
opened again: a read that times out and the pause before a reconnect."""

MEASURE_WARMUP_S = 1.0
CAMERA_CONSENT_WAIT_S = 60.0
RECONNECT_DELAY_S = 3.0
DEMAND_IDLE_S = 10.0
MJPEG_LIVE_OPTIONS = {"analyzeduration": "0", "probesize": "32"}
DEVICE_OPEN_OPTIONS = ({"framerate": "30"}, {"framerate": "15"}, {})
"""Frame rates tried, most common first, when a device's own capture formats
cannot be read ahead of time (Windows/Linux); macOS pins a real size and rate
from AVFoundation in _device_open_options."""

V4L2_OPEN_OPTIONS = ({"input_format": "mjpeg", "framerate": "30"}, {"input_format": "mjpeg"}, *DEVICE_OPEN_OPTIONS)
"""Capture options tried on Linux, MJPEG first. ffmpeg otherwise settles on a
webcam's first listed format, routinely uncompressed YUYV, which saturates the
USB bus and drops a 720p camera to a few frames a second, and several cameras
on one controller to none at all."""

V4L2_MAJOR = 81
VIDIOC_QUERYCAP = 0x80685600
V4L2_CAP_VIDEO_CAPTURE = 0x00000001
V4L2_CAP_DEVICE_CAPS = 0x80000000
V4L2_CAPABILITY = "16x32s32xIII12x"
"""struct v4l2_capability in full, since the kernel writes all of it, unpacking
only card, version, capabilities and device_caps."""

CLASSIFY_MAX_PIXELS = 50_000_000
"""Most pixels a supplied image may have: a few kilobytes of JPEG can describe a
frame that decodes to gigabytes, and an 8K frame is 33 million."""

SOCKET_TIMEOUT_S = 10.0
SOCKET_MAX_BYTES = 256 * 1024
SOCKET_FLOOD_FRAMES = 300
SOCKET_FLOOD_WINDOW_S = 10.0
"""Frames one plugin socket may receive in a window before it is closed. Each
frame becomes an event for every dashboard and the plugin's worker, so a server
sending them at wire speed would otherwise set the hub's pace."""
DEVICE_SIZE_CAP = 1280 * 720
DEVICE_PIXEL_FORMATS = {"420v": "nv12", "420f": "nv12", "yuvs": "yuyv422", "2vuy": "uyvy422"}
"""AVFoundation format subtypes mapped to ffmpeg pixel formats. avfoundation
defaults to yuv420p, which it silently downgrades to the packed uyvy422 formats
(often capped to a few fps) so the biplanar nv12 formats that carry a device's
full frame rate are requested by name instead."""

logger = logging.getLogger(__name__)


def deployment(packaged: bool) -> str:
    """Names the deployment a plugin's declared platforms are matched against.

    Args:
        packaged: Whether this is the desktop app, which is the only build
            carrying its own installer to update with.

    Returns:
        A ``PLATFORMS`` id. The image build arg carries the variant, so the
        Intel and NVIDIA images name themselves and the plain one does not.
    """
    if packaged:
        return "macos" if sys.platform == "darwin" else "windows"
    return f"docker{os.environ.get('PRINTGUARD_VARIANT', '')}"


def _v4l2_card(node: Path) -> str | None:
    """The card name of a V4L2 node that captures video, or None if it does not.

    A USB camera registers a metadata node beside its video one, and only
    ``device_caps`` tells the two apart: the device-wide ``capabilities`` field
    advertises capture on both. Asking opens the node read-only and starts no
    stream, so a camera already in use answers too.
    """
    import fcntl

    try:
        descriptor = os.open(node, os.O_RDONLY | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        buffer = bytearray(struct.calcsize(V4L2_CAPABILITY))
        fcntl.ioctl(descriptor, VIDIOC_QUERYCAP, buffer)
    except OSError:
        return None
    finally:
        os.close(descriptor)
    card, _version, capabilities, device_caps = struct.unpack(V4L2_CAPABILITY, buffer)
    node_caps = device_caps if capabilities & V4L2_CAP_DEVICE_CAPS else capabilities
    if not node_caps & V4L2_CAP_VIDEO_CAPTURE:
        return None
    return card.split(b"\0")[0].decode(errors="replace").strip()


def _v4l2_devices() -> list[tuple[str, str]]:
    """Names the V4L2 capture nodes this process can see as (device_id, label).

    Nodes are found by their character device major rather than by a ``video*``
    glob, so a camera passed into a container under a name of its own, such as
    ``/dev/nozzle-cam``, is found as readily. A node reached under both a
    ``by-id`` name and a ``videoN`` one is listed under the ``by-id`` name,
    which still points at the same camera after a reboot renumbers the devices.
    """
    found: dict[int, tuple[str, str]] = {}
    for directory in (Path("/dev/v4l/by-id"), Path("/dev")):
        for node in sorted(directory.glob("*")):
            try:
                described = node.stat()
            except OSError:
                continue
            if not stat.S_ISCHR(described.st_mode) or os.major(described.st_rdev) != V4L2_MAJOR:
                continue
            if described.st_rdev in found:
                continue
            card = _v4l2_card(node)
            if card:
                found[described.st_rdev] = (str(node), card)
    return list(found.values())


def _video_devices() -> list[tuple[str, str]]:
    """Names the host's attachable video capture devices as (device_id, label).

    Screens are excluded - a capture of the host's own display is never a
    printer camera. Listing needs no camera permission; only opening a device
    does. DirectShow gives every device a path of its own beside the name it
    shows, and opens it by either, so on Windows the path is the id and two
    cameras of one model stay two cameras. AVFoundation's only other name is a
    position in the list, which moves whenever a camera is plugged in, so on
    macOS a device is still opened by the name it shows.
    """
    if sys.platform.startswith("linux"):
        return _v4l2_devices()
    backend = "avfoundation" if sys.platform == "darwin" else "dshow"
    try:
        devices = av.device.enumerate_input_devices(backend)
    except av.error.FFmpegError as exc:
        logger.debug("%s could not list its devices: %s", backend, exc)
        return []
    logger.debug("%s lists %s", backend, [(device.name, device.description, device.media_types) for device in devices])
    cameras = [
        device
        for device in devices
        if "video" in device.media_types and not device.description.startswith("Capture screen")
    ]
    shown = [device.description for device in cameras]
    return [
        (
            device.description if backend == "avfoundation" else device.name,
            f"{device.description} ({shown[:position].count(device.description) + 1})"
            if shown.count(device.description) > 1
            else device.description,
        )
        for position, device in enumerate(cameras)
    ]


def _device_input(device_id: str) -> tuple[str, str]:
    """Maps a video device to the host's libavdevice demuxer and input string."""
    if sys.platform == "darwin":
        return "avfoundation", device_id
    if sys.platform == "win32":
        return "dshow", f"video={device_id}"
    return "v4l2", device_id


def _device_open_options(device_id: str) -> tuple[dict[str, str], ...]:
    """Capture options to try when opening a device, most specific first.

    ffmpeg's avfoundation ignores the requested frame rate when no size is given
    and settles on the device's last-listed format - routinely its top
    resolution pinned to a handful of fps - so 30/15fps requests come back as
    EAGAIN. On macOS the real formats are read from AVFoundation and the largest
    size within a sane cap that offers a usable rate is pinned explicitly; Linux
    asks for MJPEG and other platforms negotiate over common frame rates.
    """
    if sys.platform.startswith("linux"):
        return V4L2_OPEN_OPTIONS
    if sys.platform != "darwin":
        return DEVICE_OPEN_OPTIONS
    import objc
    from Foundation import NSBundle

    NSBundle.bundleWithPath_("/System/Library/Frameworks/AVFoundation.framework").load()
    capture_device = objc.lookUpClass("AVCaptureDevice")
    device = next((d for d in capture_device.devicesWithMediaType_("vide") if d.localizedName() == device_id), None)
    if device is None:
        return DEVICE_OPEN_OPTIONS
    modes: list[tuple[int, int, int, str]] = []
    for fmt in device.formats():
        description = str(fmt.description())
        size = re.search(r"(\d+)x(\d+),\s*\{", description)
        subtype = re.search(r"'vide'/'(\w{4})'", description)
        rate = max((float(r.maxFrameRate()) for r in fmt.videoSupportedFrameRateRanges()), default=0.0)
        pixel_format = DEVICE_PIXEL_FORMATS.get(subtype[1]) if subtype else None
        if size and rate > 0 and pixel_format:
            modes.append((int(size[1]), int(size[2]), min(int(rate), 30), pixel_format))
    if not modes:
        return DEVICE_OPEN_OPTIONS
    within_cap = [mode for mode in modes if mode[0] * mode[1] <= DEVICE_SIZE_CAP] or modes
    width, height, framerate, pixel_format = max(within_cap, key=lambda mode: (mode[2], mode[0] * mode[1]))
    pinned = {"video_size": f"{width}x{height}", "framerate": str(framerate), "pixel_format": pixel_format}
    return (pinned, {"framerate": str(framerate)}, {})


def _macos_capture_input_usable(objc_module: Any, capture_device: Any) -> bool:
    """Whether an authorised-looking consent state actually permits capture.

    Creating a capture input is the very call libavdevice fails on when a
    recorded grant no longer matches this build's code signature. It starts
    no session, so probing never lights the camera-active indicator.
    """
    device = capture_device.defaultDeviceWithMediaType_("vide")
    if device is None:
        return True
    objc_module.registerMetaDataForSelector(
        b"AVCaptureDeviceInput", b"deviceInputWithDevice:error:", {"arguments": {3: {"type_modifier": b"o"}}}
    )
    created, _error = objc_module.lookUpClass("AVCaptureDeviceInput").deviceInputWithDevice_error_(device, None)
    return created is not None


def _authorize_macos_camera() -> None:
    """Settles the macOS camera-consent state, raising when capture is refused.

    libavdevice never raises the consent prompt: opening a device while consent
    is undetermined starts a session that delivers no frames, and once refused
    the capture input fails instantly with EAGAIN. So consent is settled through
    AVFoundation first, blocking until the user answers. A grant recorded for a
    build signed by another identity - an ad hoc local build, or a release before
    2.5.0 - still reads as authorised while capture is refused, so an authorised state
    is probed with a real capture input, and a refusal resets this app's own
    consent entry to let the prompt be asked afresh. Other platforms gate
    camera capture without a per-process consent step.
    """
    if sys.platform != "darwin":
        return
    import objc
    from Foundation import NSBundle

    NSBundle.bundleWithPath_("/System/Library/Frameworks/AVFoundation.framework").load()
    capture_device = objc.lookUpClass("AVCaptureDevice")
    status = capture_device.authorizationStatusForMediaType_("vide")
    if status == 3:
        if _macos_capture_input_usable(objc, capture_device):
            return
        bundle_id = NSBundle.mainBundle().bundleIdentifier()
        if bundle_id:
            subprocess.run(["tccutil", "reset", "Camera", str(bundle_id)], check=False, capture_output=True)
        status = capture_device.authorizationStatusForMediaType_("vide")
    if status == 0:
        objc.registerMetaDataForSelector(
            b"AVCaptureDevice",
            b"requestAccessForMediaType:completionHandler:",
            {"arguments": {3: {"callable": {"retval": {"type": b"v"}, "arguments": {0: {"type": b"^v"}, 1: {"type": b"Z"}}}}}},
        )
        answered = threading.Event()
        granted: list[bool] = [False]

        def record(allowed: bool) -> None:
            granted[0] = bool(allowed)
            answered.set()

        capture_device.requestAccessForMediaType_completionHandler_("vide", record)
        if answered.wait(CAMERA_CONSENT_WAIT_S) and granted[0]:
            return
    raise RuntimeError(
        "macOS camera access is not granted. Allow PrintGuard under Privacy & Security, then Camera, in System Settings"
    )


def _decodable_video_stream(container: Any) -> Any:
    """Picks a container's first video stream, refusing one nothing can decode.

    Args:
        container: An opened PyAV input container.

    Returns:
        The stream.

    Raises:
        RuntimeError: If FFmpeg can demux the stream but has no decoder for it,
            as for an SVG. PyAV then has no codec context, and decoding through
            that ends the process.
    """
    stream = container.streams.video[0]
    if stream.codec_context is None:
        raise RuntimeError("no decoder for this stream")
    return stream


def _dated_frames(container: Any, stream: Any) -> Iterator[av.VideoFrame]:
    """Carries MediaMTX's producer reference time through the decoder.

    H.264 can return pictures in a different order from the packets that
    carried them. FFmpeg copies the packet's date to the right picture.

    Args:
        container: The open camera feed.
        stream: The video track to decode.

    Yields:
        Pictures with the stream time in seconds in ``opaque``, or None there
        if the packet had no date.
    """
    for packet in container.demux(stream):
        if packet.has_sidedata("prft"):
            packet.opaque = struct.unpack_from("=q", packet.get_sidedata("prft"))[0] / 1e6
        yield from packet.decode()


class AVSource:
    """Continuously decodes a stream, keeping only the freshest frame.

    The source is either a URL string MediaMTX or ffmpeg can open, or a factory
    returning a fresh readable MJPEG byte stream (used for sources that speak a
    bespoke protocol, e.g. Bambu's chamber camera). When publish_url is set,
    each decoded frame is also transcoded to H.264 and pushed there, so sources
    MediaMTX cannot pull itself reach viewers as HLS. A push that fails costs
    the live view alone: it runs on a thread of its own, so capture carries on
    feeding detection, the failure is reported once through ``report``, and the
    push is tried again every RECONNECT_DELAY_S. ``finished`` is called from the reader's thread as it ends,
    and ``shown_as`` is the address errors name when the source is one the hub
    made up, such as the MediaMTX path a pulled camera is read from.

    A container's declared rate is taken for a network stream or a device and
    measured for a byte stream, whose raw MJPEG demuxer answers 25 whatever the
    camera sends. Measuring ends after FPS_SAMPLE_FRAMES frames or FPS_SAMPLE_S
    seconds, whichever comes first, so a camera sending one frame a second is
    not waited on for half a minute.

    Frames are converted to RGB through one reused single-threaded scaler,
    for the reason H264Push documents, and one conversion at a time: a scaler
    is a single FFmpeg context, and the scheduler and a snapshot request can
    both ask for the freshest frame at once. The conversion's own thread holds
    that turn, since a cancelled ``grab`` leaves its thread still converting.
    """

    def __init__(
        self,
        source: str | Callable[[], Any],
        publish_url: str | None = None,
        container_format: str | None = None,
        open_options: tuple[dict[str, str], ...] | None = None,
        report: Callable[[str, bool], None] = lambda message, recovered: None,
        finished: Callable[[], None] = lambda: None,
        shown_as: str | None = None,
    ) -> None:
        self._source = source
        self._shown_as = shown_as if shown_as is not None else scrub_url(source) if isinstance(source, str) else None
        self._report = report
        self._finished = finished
        self._publish_url = publish_url
        self._container_format = container_format
        self._open_options = open_options or DEVICE_OPEN_OPTIONS
        self.fps = 0.0
        self.online = False
        self.last_error: str | None = None
        self._latest: tuple[av.VideoFrame, float, float] | None = None
        self._latest_rgb: Frame | None = None
        self._reformatter = VideoReformatter()
        self._converting = threading.Lock()
        self._seq = 0
        self._stop = False
        self._monitoring = True
        self._demand_until = 0.0
        self._publish_failed = False
        self._wake = threading.Event()
        self._wake.set()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    @property
    def standby(self) -> bool:
        """Whether capture is sleeping until inference or a viewer needs it."""
        return not self._demanded()

    def _demanded(self) -> bool:
        return self._monitoring or time.monotonic() < self._demand_until

    def set_monitoring(self, active: bool) -> None:
        """Keeps capture running while inference needs frames."""
        if self._monitoring and not active:
            self._demand_until = max(self._demand_until, time.monotonic() + DEMAND_IDLE_S)
        self._monitoring = active
        self._wake.set()

    def view(self) -> bool:
        """Keeps direct-source publishing alive for a recent HLS viewer."""
        if self._publish_url is None:
            return False
        self._demand_until = time.monotonic() + DEMAND_IDLE_S
        self._wake.set()
        return True

    def _open(self) -> tuple[Any, Any]:
        """Opens the container, returning it and any pipe to close afterwards.

        Callable sources are live MJPEG pipes; MJPEG_LIVE_OPTIONS caps the probe
        so av.open identifies the stream from its first frame instead of draining
        the pipe to fill PyAV's multi-megabyte default and never returning.
        """
        if not isinstance(self._source, str):
            pipe = self._source()
            return av.open(pipe, format="mjpeg", options=MJPEG_LIVE_OPTIONS), pipe
        if self._container_format is not None:
            last: Exception | None = None
            for options in self._open_options:
                try:
                    return av.open(self._source, format=self._container_format, options=options, timeout=5.0), None
                except av.error.FFmpegError as exc:
                    last = exc
            raise last if last else RuntimeError(f"could not open {self._source!r}")
        options = {}
        if self._source.startswith("rtsp://"):
            options["rtsp_transport"] = "tcp"
        elif self._source.startswith(("http://", "https://")):
            options["timeout"] = "5000000"
        return av.open(self._source, options=options, timeout=5.0), None

    def _run(self) -> None:
        while not self._stop:
            if not self._demanded():
                self.online = False
                self._wake.wait()
                self._wake.clear()
                continue
            container: Any = None
            push: H264Push | None = None
            pipe: Any = None
            try:
                container, pipe = self._open()
                stream = _decodable_video_stream(container)
                declared = float(stream.average_rate or 0)
                if isinstance(self._source, str) and not self.fps and 0 < declared <= 240:
                    self.fps = min(60.0, declared)
                if self._publish_url:
                    rate = stream.guessed_rate or stream.average_rate
                    push = H264Push(
                        self._publish_url, int(rate) if rate and 0 < rate <= 60 else 15, RECONNECT_DELAY_S, self._published
                    )
                self._decode(container, stream, push)
            except Exception as exc:
                self.last_error = self._without_credentials(str(exc))
                logger.debug("camera source read failed: %s", self.last_error)
            finally:
                self.online = False
                if container is not None:
                    container.close()
                if push is not None:
                    push.close()
                if pipe is not None:
                    pipe.close()
                self._latest = self._latest_rgb = None
            if not self._stop and self._demanded():
                time.sleep(RECONNECT_DELAY_S)
        self._finished()

    def _without_credentials(self, message: str) -> str:
        """Scrubs the source address out of an error PyAV raised, which quotes it in full."""
        if not isinstance(self._source, str):
            return message
        return message.replace(self._source, self._shown_as)

    def _decode(self, container: Any, stream: Any, push: H264Push | None) -> None:
        """Keeps the freshest frame until the source ends, transcoding if asked.

        A capture device announces its stream before a frame is buffered, so the
        first reads - and any gap between frames - surface as EAGAIN. That is not
        a disconnect: the open session is kept and the read retried, rather than
        torn down and reconnected as a network drop would be.
        """
        stream.codec_context.flags |= Flags.copy_opaque
        warmup_until = time.monotonic() + MEASURE_WARMUP_S
        samples: list[float] = []
        while not self._stop:
            try:
                for frame in _dated_frames(container, stream):
                    if self._stop or not self._demanded():
                        return
                    if self._container_format is not None:
                        # a device's raw frames point into buffers the close unmaps
                        frame.make_writable()
                    self._seq += 1
                    self._latest = (frame, float(self._seq), time.time())
                    self.online = True
                    if push is not None:
                        push.send(frame)
                    if not self.fps and time.monotonic() >= warmup_until:
                        samples.append(time.monotonic())
                        measured_for = samples[-1] - samples[0]
                        if measured_for > 0 and (len(samples) == FPS_SAMPLE_FRAMES or measured_for >= FPS_SAMPLE_S):
                            self.fps = max(1.0, min(60.0, (len(samples) - 1) / (samples[-1] - samples[0])))
                return
            except av.error.BlockingIOError:
                if not self._demanded():
                    return
                time.sleep(0.02)

    def _published(self, error: Exception | None) -> None:
        """Takes what became of a frame sent to the live view, from the push's thread."""
        if error is not None and not self._publish_failed:
            self._publish_failed = True
            self.last_error = f"live view unavailable: {error}"
            self._report(f"{self.last_error}. Detection carries on without it", False)
        elif error is None and self._publish_failed:
            self._publish_failed = False
            self._report("live view restored", True)

    async def grab(self) -> Frame | None:
        """Converts and returns the freshest decoded frame.

        Returns:
            The frame, or None while capture is on standby or reconnecting: the
            last frame it decoded before then is no longer what the camera sees.
        """
        latest = self._latest
        if latest is None or not self.online:
            return None
        return await asyncio.to_thread(self._converted, latest)

    def _converted(self, latest: tuple[av.VideoFrame, float, float]) -> Frame:
        """Converts a decoded frame to RGB on the calling thread, or hands back the one already converted."""
        frame, seq, ts = latest
        with self._converting:
            if self._latest_rgb is not None and self._latest_rgb.seq == seq:
                return self._latest_rgb
            rgb = self._reformatter.reformat(frame, format="rgb24", threads=1).to_ndarray()
            result = Frame(rgb=rgb, seq=seq, ts=ts, stream_ts=frame.opaque)
            if self._latest is latest:
                self._latest_rgb = result
            return result

    def close(self) -> None:
        """Asks the reader thread to stop."""
        self._stop = True
        self.online = False
        self._wake.set()

    def stopped(self, timeout: float) -> bool:
        """Waits for the reader thread to end, reporting whether it has.

        A read inside libavdevice cannot be interrupted, so a device that
        opens and never delivers a frame holds its thread and its capture
        session for good.
        """
        self._thread.join(timeout)
        return not self._thread.is_alive()


class ConnectWithoutRedirects(websockets.connect):
    """A WebSocket handshake that ends at the address it was given."""

    def process_redirect(self, exc: Exception) -> Exception:
        """Hands a redirect back as the refusal it arrived as, never the address to try next."""
        return exc


async def _read_within(resp: httpx.Response, max_bytes: int) -> bytes:
    """Reads a response body, giving up once it passes a size.

    Args:
        resp: A response whose body has not been read.
        max_bytes: The most the body may come to once inflated.

    Returns:
        The body, inflated if it came as gzip.

    Raises:
        RuntimeError: If the body is larger, raised while it is still arriving,
            or came in an encoding the request did not ask for.
    """
    encoding = resp.headers.get("Content-Encoding", "identity").lower()
    if encoding not in ("gzip", "identity"):
        raise RuntimeError("the answer is in an encoding that was not asked for")
    inflate = zlib.decompressobj(zlib.MAX_WBITS | 16) if encoding == "gzip" else None
    body = bytearray()
    async for chunk in resp.aiter_raw():
        body += inflate.decompress(chunk, max_bytes + 1 - len(body)) if inflate else chunk
        if len(body) > max_bytes:
            raise RuntimeError(f"the answer is larger than {max_bytes // 1024} KB")
    return bytes(body)


def _parsed(content: bytes, encoding: str | None, binary: bool) -> Any:
    """Turns a response body into what ``Platform.http`` hands back.

    Args:
        content: The body as bytes.
        encoding: The charset the response declared.
        binary: Whether the caller asked for the bytes themselves.

    Returns:
        Base64 for a binary reply, parsed JSON where the body is JSON, and the
        text otherwise, a body holding NaN or Infinity included.
    """
    if binary:
        return base64.b64encode(content).decode()
    try:
        return require_finite(parse_json(content))
    except ValueError:
        return content.decode(encoding or "utf-8", "replace")


class WebSocket:
    """One connection the hub holds open for a plugin."""

    def __init__(self, connection: websockets.ClientConnection) -> None:
        self._connection = connection
        self._reader: asyncio.Task[None] | None = None

    def read(self, arrived: Callable[[str, str], None]) -> None:
        """Starts reporting frames, and reports the close whatever ends it.

        A socket sent more than ``SOCKET_FLOOD_FRAMES`` frames inside
        ``SOCKET_FLOOD_WINDOW_S`` is closed, and its ``closed`` carries the reason.
        """

        async def pump() -> None:
            arrived("open", "")
            flooded = ""
            window_ends, frames = 0.0, 0
            try:
                async for frame in self._connection:
                    now = time.monotonic()
                    if now >= window_ends:
                        window_ends, frames = now + SOCKET_FLOOD_WINDOW_S, 0
                    frames += 1
                    if frames > SOCKET_FLOOD_FRAMES:
                        flooded = f"it was sent more than {SOCKET_FLOOD_FRAMES} frames in {SOCKET_FLOOD_WINDOW_S:.0f} seconds"
                        break
                    arrived("message", frame if isinstance(frame, str) else frame.decode("utf-8", "replace"))
            except Exception as exc:
                logger.info("plugin socket ended: %s", exc)
            finally:
                arrived("closed", flooded)
            if flooded:
                self._connection.transport.abort()

        self._reader = asyncio.ensure_future(pump())

    async def send(self, text: str) -> None:
        """Writes one text frame."""
        await self._connection.send(text)

    async def close(self) -> None:
        """Closes the connection and stops its reader."""
        if self._reader is not None:
            self._reader.cancel()
        await self._connection.close()


class DiskFileStore:
    """Print files, their previews, kept frames and print recordings on disk, under the data directory.

    A file is written beside its final name and renamed into place once it is
    complete, so a read never sees a partial upload and an upload that fails
    part way leaves nothing behind.
    """

    def __init__(self, root: Path) -> None:
        self.root = root
        root.mkdir(parents=True, exist_ok=True)

    def path(self, key: str) -> Path:
        """Where a key's bytes live, for serving straight from disk."""
        return self.root / key

    @staticmethod
    def _create_private(path: Path) -> Any:
        """Opens a file for writing that nobody but the hub's user may read.

        Held to the mode before anything is written too, since one left behind
        by a hub that was killed keeps the mode it had.
        """
        path.touch(mode=0o600)
        path.chmod(0o600)
        return path.open("wb")

    async def store(self, key: str, chunks: AsyncIterable[bytes]) -> int:
        """Writes a file from its chunks, replacing any under that key.

        Each write runs on a worker thread: an upload can be hundreds of
        megabytes onto an SD card, and the event loop also carries detection.
        """
        partial = self.path(f"{key}.part")
        size = 0
        try:
            with await asyncio.to_thread(self._create_private, partial) as handle:
                async for chunk in chunks:
                    await asyncio.to_thread(handle.write, chunk)
                    size += len(chunk)
            partial.replace(self.path(key))
        except BaseException:
            partial.unlink(missing_ok=True)
            raise
        return size

    async def read(self, key: str) -> bytes:
        """Returns a stored file's bytes."""
        return await asyncio.to_thread(self.path(key).read_bytes)

    async def append(self, key: str, data: bytes) -> int:
        """Adds bytes to the end of a file nobody but the hub's user may read, returning where they begin."""

        def write() -> int:
            with os.fdopen(os.open(self.path(key), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600), "ab") as handle:
                offset = handle.seek(0, os.SEEK_END)
                handle.write(data)
                return offset

        return await asyncio.to_thread(write)

    async def read_range(self, key: str, offset: int, size: int) -> bytes:
        """Returns part of a stored file's bytes."""

        def read() -> bytes:
            with self.path(key).open("rb") as handle:
                handle.seek(offset)
                return handle.read(size)

        return await asyncio.to_thread(read)

    async def remove(self, key: str) -> None:
        """Deletes a stored file, if there is one."""
        await asyncio.to_thread(self.path(key).unlink, True)


class ServerPlatform:
    """The hub's platform, with hardware inference and frames via MediaMTX."""

    update_repo = "oliverbravery/PrintGuard"

    def __init__(
        self,
        data_dir: Path,
        mediamtx_api: str,
        mediamtx_rtsp: str,
        update_asset: str | None = None,
        mediamtx_login: tuple[str, str] | None = None,
        mediamtx_hls: str = "",
        updater: Updater | None = None,
    ) -> None:
        self.version = metadata.version("printguard")
        self.update_asset = update_asset
        self.updater = updater
        self.host = deployment(update_asset is not None)
        prepare_data_directory(data_dir)
        prepare_data_directory(data_dir / "prints")
        self.files = DiskFileStore(data_dir / "prints")
        self._data_dir = data_dir
        self._model_store = ModelStore(data_dir)
        self._benchmark = Benchmark(data_dir, self._model_store)
        self._inference: Inference | DetectorInference | None = None
        self.workers = 1
        self.inference_device = ""
        self.inference_runtime = ""
        self._client = httpx.AsyncClient(follow_redirects=True)
        self._public_client = httpx.AsyncClient(transport=PublicOnlyTransport())
        self._mediamtx_client = httpx.AsyncClient(trust_env=False)
        self.mediamtx = MediaMTX(mediamtx_api, mediamtx_rtsp, self._mediamtx_client, mediamtx_login)
        self.secrets = frozenset(url_secrets(mediamtx_api) | url_secrets(mediamtx_rtsp) | url_secrets(mediamtx_hls) | set((mediamtx_login or ())[1:]))
        self._sources: dict[str, AVSource] = {}
        self._closing: dict[str, AVSource] = {}
        self._notices = [Notice(damage)] if (damage := self._model_store.damage_at_start) else []
        self._state_file = StateFile(
            data_dir / "state.json", lambda message, recovered: self._notices.append(Notice(message, recovered))
        )
        self._declares_devices = os.environ.get("PRINTGUARD_CAMERAS") == "auto"
        self.plugin_runtime = None if os.environ.get("PRINTGUARD_PLUGINS") == "off" else WasmPluginRuntime()
        if self.plugin_runtime is None:
            logger.warning("plugins are disabled by PRINTGUARD_PLUGINS=off")

    async def configure(self, settings: dict[str, Any], *, swapping: AbstractAsyncContextManager[None] = nullcontext()) -> None:
        """Loads the detection model the settings name, then swaps it in.

        Whatever is running stays in use until the new model has loaded, and
        for good if it fails to. The one it replaces is closed once every frame
        already sent to it has come back, including one a ``classify`` call
        made outside the scheduler.

        Args:
            settings: The engine's settings. ``inference`` is the configuration
                a detector runs on, or None for the default one, and
                ``inference_runtime`` chooses the runtime of the other models.
            swapping: Held around the swap alone, once the model has loaded. If
                it refuses by raising, nothing is switched.
        """
        try:
            inference = await asyncio.to_thread(self._load, settings)
        except Exception:
            await asyncio.to_thread(self._model_store.refresh)
            raise
        try:
            async with swapping:
                previous, self._inference = self._inference, inference
                self.workers = inference.workers
                self.inference_device = inference.device
                self.inference_runtime = inference.runtime
        except BaseException:
            await asyncio.to_thread(inference.close)
            raise
        self._notices += [Notice(message) for message in inference.skipped]
        if previous is not None:
            await previous.drained()
            await asyncio.to_thread(previous.close)
        logger.info(
            "inference ready: the %s model on %s via %s (%d workers%s)",
            inference.name,
            inference.device,
            inference.runtime,
            inference.workers,
            f", {inference.capacity_fps:.0f} fps" if inference.capacity_fps else "",
        )

    def default_inference(self, profile: str) -> dict[str, Any]:
        """Gives the CPU configuration this computer runs a detector on by default, with the profile asked for."""
        return {**default_config(), "profile": profile}

    def _load(self, settings: dict[str, Any]) -> Inference | DetectorInference:
        """Loads the model the settings name, on exactly the configuration they give if there is one."""
        model = settings["model"]
        if model not in detector.MODELS:
            return Inference(self._data_dir, model, settings["inference_runtime"])
        return DetectorInference(self._data_dir, model, settings.get("inference") or default_config())

    async def close(self) -> None:
        """Writes any state still queued, then releases the HTTP clients and the inference workers once a runtime is up."""
        await asyncio.to_thread(self._state_file.flush)
        await self._client.aclose()
        await self._public_client.aclose()
        await self._mediamtx_client.aclose()
        if self._inference is not None:
            await asyncio.to_thread(self._inference.close)

    def take_notices(self) -> list[Notice]:
        """Hands over what the hub has had to work around since the last call."""
        notices, self._notices = self._notices, []
        return notices

    async def screen(self, rgb: np.ndarray) -> bool:
        """Checks whether the frame needs Standard’s main detector."""
        return await self._inference.screen(rgb)

    async def confirm(self, rgb: np.ndarray) -> float:
        """Finds the highest alert threshold the whole view supports for a possible Standard alert."""
        return await self._inference.confirm(rgb)

    async def infer(self, rgb: np.ndarray) -> dict[str, Any]:
        """Scores a frame on its own with the loaded model.

        A detector's two stages both run on the model loaded when the call was
        made, whatever is switched in between them.
        """
        return await self._inference.infer(rgb)

    def pinned(self) -> AbstractContextManager[Inference | DetectorInference]:
        """Holds the loaded model for a request of several frames, open until the last is scored."""
        return self._inference.in_flight()

    async def run_stage(self, index: int, rgb: np.ndarray) -> np.ndarray:
        """Runs one stage of the loaded detector and returns its raw output as a flat vector."""
        return await self._inference.run_stage(index, rgb)

    def detection_info(self) -> dict[str, Any]:
        """Returns model availability, remaining download sizes and the last benchmark."""
        return {
            "downloads": self._model_store.status(),
            "benchmark_downloads": self._model_store.benchmark_downloads(),
            "benchmark": self._benchmark.snapshot(),
        }

    async def install_model(self, model: str, progress: Callable[[float], None]) -> None:
        """Downloads and verifies missing files. A cancelled download can resume.

        Args:
            model: The model to install.
            progress: Called with the fraction downloaded so far.
        """
        await self._model_store.install(model, progress)

    async def benchmark(
        self, install: list[str], progress: Callable[[dict[str, Any]], None]
    ) -> dict[str, Any]:
        """Measures the detectors on this hardware, ending cleanly if it is cancelled.

        Args:
            install: The models to download first if they are missing.
            progress: Called with each partial result.

        Returns:
            The finished benchmark.
        """
        return await self._benchmark.run(install, progress)

    def rescan_models(self) -> None:
        """Checks the files again and drops results for models removed from disk."""
        try:
            self._model_store.rescan()
        finally:
            self._benchmark.drop_missing()

    async def discover_cameras(self) -> list[dict[str, Any]]:
        """Lists the host's video devices and active MediaMTX paths as attachable sources.

        A device is declared when the deployment chose it rather than merely
        having it attached, which ``PRINTGUARD_CAMERAS=auto`` says of this one.
        The image sets it, since a container sees only the cameras its compose
        file passes in and passing one in is already the decision to use it.
        """
        devices = await asyncio.to_thread(_video_devices)
        sources: list[dict[str, Any]] = [
            {"kind": "device", "device_id": device_id, "label": label, "declared": self._declares_devices}
            for device_id, label in devices
        ]
        try:
            paths = await self.mediamtx.list_paths()
        except Exception:
            return sources
        return sources + [{"kind": "path", "path": name, "label": name} for name in paths]

    async def open_camera(self, camera_id: str, source: dict[str, Any]) -> AVSource:
        """Attaches to a stream, getting URL sources into MediaMTX for viewers.

        RTSP/RTMP URLs and WebRTC WHEP endpoints are pulled by MediaMTX, with
        its own login when the address is a stream pushed to its own listener;
        HTTP/MJPEG ones are read directly and transcoded back into MediaMTX so
        both inference and viewers see them. Device sources are the host's own
        cameras, captured through libavdevice in this process - not a browser
        page - so on the desktop app they keep watching with every window closed;
        they are republished the same way.

        The wait must outlast a freshly published path's cold start: the remux
        announcing the track, a not-found retry, the demuxer probe, a mid-GOP
        join and - when the container declares no rate - measuring the fps.
        Together those approach twenty seconds; sources that are truly dead
        just take this long to report.

        Raises:
            RuntimeError: If no frame arrives in time, or if the reader this
                source was last opened with is still inside a read it cannot
                be called back from. Opening another beside it would add a
                thread and a capture session on every retry.
        """
        publish_url: str | None = None
        container_format: str | None = None
        open_options: tuple[dict[str, str], ...] | None = None
        target: str | Callable[[], Any]
        shown_as: str | None = None
        if source["kind"] == "device":
            await asyncio.to_thread(_authorize_macos_camera)
            container_format, target = _device_input(source["device_id"])
            open_options = await asyncio.to_thread(_device_open_options, source["device_id"])
            publish_url = self.mediamtx.rtsp_url(camera_id)
        elif source["kind"] == "url":
            pulled = pull_source(source["url"])
            if pulled is None:
                target = source["url"]
                publish_url = self.mediamtx.rtsp_url(camera_id)
            else:
                pushed = await self.mediamtx.own_path(source["url"])
                if pushed is not None:
                    pulled = self.mediamtx.rtsp_url(pushed)
                await self.mediamtx.ensure_path(camera_id, pulled, source.get("fingerprint"))
                target = self.mediamtx.rtsp_url(camera_id)
                shown_as = scrub_url(source["url"])
        elif source["kind"] == "path":
            target = self.mediamtx.rtsp_url(source["path"])
            shown_as = source["path"]
        elif source["kind"] == "bambu":
            target = partial(open_bambu_jpeg_stream, source["host"], source["access_code"])
            publish_url = self.mediamtx.rtsp_url(camera_id)
        else:
            raise ValueError(f"cannot open source kind {source['kind']!r}")
        reader = source.get("device_id", camera_id)
        closing = self._closing.get(reader)
        if closing is not None:
            if not await asyncio.to_thread(closing.stopped, READER_STOP_WAIT_S):
                raise RuntimeError(
                    "this camera's last capture stopped answering and cannot be closed, so it is not opened again. "
                    "Restart PrintGuard to free it"
                )
            self._closing.pop(reader, None)
        av_source = AVSource(
            target,
            publish_url,
            container_format,
            open_options,
            lambda message, recovered: self._notices.append(Notice(message, recovered, camera_id)),
            lambda: self._forget_closed(reader, av_source),
            shown_as,
        )
        self._sources[camera_id] = av_source
        try:
            deadline = time.monotonic() + OPEN_WAIT_S
            while time.monotonic() < deadline and not (av_source.online and av_source.fps > 0):
                await asyncio.sleep(0.2)
        except asyncio.CancelledError:
            if self._sources.get(camera_id) is av_source:
                await self.release_camera(camera_id, source)
            else:
                av_source.close()
            raise
        if not av_source.online:
            await self.release_camera(camera_id, source)
            detail = f": {av_source.last_error}" if av_source.last_error else ""
            raise RuntimeError(f"no frames from camera {camera_id}{detail}")
        return av_source

    async def view_camera(self, camera_id: str) -> None:
        """Wakes a direct camera source for an HLS request."""
        source = self._sources.get(camera_id)
        if not source or not source.view():
            return
        deadline = time.monotonic() + OPEN_WAIT_S
        while time.monotonic() < deadline and not source.online:
            await asyncio.sleep(0.1)
        source.view()

    def _forget_closed(self, reader: str, source: AVSource) -> None:
        """Drops a released source once its reader has ended, along with its last frames."""
        if self._closing.get(reader) is source:
            del self._closing[reader]

    async def release_camera(self, camera_id: str, source: dict[str, Any]) -> None:
        """Closes the source and removes any MediaMTX pull path.

        The path is removed for every URL camera without asking how its address
        would be opened today: a printer can change its webcam to one that can
        no longer be pulled, and the path was added for the address before.
        ``remove_path`` knows whether it ever added one.
        """
        av_source = self._sources.pop(camera_id, None)
        if av_source:
            self._closing[source.get("device_id", camera_id)] = av_source
            av_source.close()
        if source["kind"] == "url":
            try:
                await self.mediamtx.remove_path(camera_id)
            except Exception:
                pass

    async def http(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        json: dict[str, Any] | None = None,
        data: bytes | AsyncIterable[bytes] | None = None,
        binary: bool = False,
        timeout: float = 10.0,
        redirects: Redirects = "follow",
        max_bytes: int | None = None,
        public_only: bool = False,
    ) -> tuple[int, Any]:
        """Performs an HTTP request with httpx, base64 encoding a binary reply.

        A capped request asks for gzip or nothing and is inflated here as it
        arrives, since httpx inflates a whole chunk before anyone can count it.
        A ``public_only`` request goes through a client that resolves and checks
        the name when it connects, and ignores any proxy in the environment.

        Raises:
            PermissionError: If ``public_only`` is set and the host is on this
                network.
            RuntimeError: If ``redirects`` is ``"refuse"`` and the server
                redirects, or a followed redirect made httpx replay the request
                under another method, as it does a POST answered with 301 or
                302, so the request itself was never delivered, or if the body
                passes ``max_bytes`` or is neither gzip nor plain.
        """
        if max_bytes is not None:
            headers = httpx.Headers(headers)
            headers["Accept-Encoding"] = "gzip"
        client = self._public_client if public_only else self._client
        async with client.stream(
            method, url, headers=headers, json=json, content=data, timeout=timeout, follow_redirects=redirects == "follow"
        ) as resp:
            if redirects == "refuse" and resp.is_redirect:
                raise RuntimeError(redirect_message(resp))
            hops = [*resp.history, resp]
            for hop, landed in zip(hops, hops[1:]):
                if hop.status_code != 303 and landed.request.method != hop.request.method:
                    source, target = (f"{at.url.scheme}://{at.url.netloc.decode()}" for at in (hop, landed))
                    raise RuntimeError(f"{source} redirects to {target}, which drops the {method}. Use the address it redirects to")
            content = await resp.aread() if max_bytes is None else await _read_within(resp, max_bytes)
        return resp.status_code, _parsed(content, resp.encoding, binary)

    async def open_socket(self, url: str, arrived: Callable[[str, str], None], public_only: bool = False) -> WebSocket:
        """Connects a plugin's WebSocket and reads it on a task of its own.

        A ``public_only`` connection is made to an address checked as
        ``http`` checks it, and not through a proxy named in the environment.
        The handshake carries ``PLUGIN_HEADER``, so the hub refuses one that
        comes back to itself.

        Raises:
            PermissionError: If ``public_only`` is set and the host is on this
                network.
            websockets.InvalidStatus: If the server answers with anything but
                the upgrade, a redirect included.
        """
        options: dict[str, Any] = {"open_timeout": SOCKET_TIMEOUT_S, "max_size": SOCKET_MAX_BYTES, "additional_headers": {PLUGIN_HEADER: "1"}}
        if public_only:
            target = urlsplit(url)
            port = target.port or (443 if target.scheme == "wss" else 80)
            connection = await connect_to_public(
                target.hostname or "", port, lambda address: ConnectWithoutRedirects(url, host=address, port=port, proxy=None, **options)
            )
        else:
            connection = await ConnectWithoutRedirects(url, **options)
        socket = WebSocket(connection)
        socket.read(arrived)
        return socket

    async def encode_jpeg(self, rgb: np.ndarray) -> bytes | None:
        """Encodes a frame as JPEG using PyAV's mjpeg encoder."""
        def encode() -> bytes:
            even = rgb[: rgb.shape[0] // 2 * 2, : rgb.shape[1] // 2 * 2]
            frame = av.VideoFrame.from_ndarray(np.ascontiguousarray(even), format="rgb24")
            codec = av.CodecContext.create("mjpeg", "w")
            codec.width, codec.height = frame.width, frame.height
            codec.pix_fmt = "yuvj420p"
            codec.time_base = Fraction(1, 30)
            codec.thread_count = 1
            packets = codec.encode(frame.reformat(format="yuvj420p", threads=1)) + codec.encode(None)
            return b"".join(bytes(p) for p in packets)

        try:
            return await asyncio.to_thread(encode)
        except Exception as exc:
            logger.warning("a frame could not be encoded as JPEG: %s", logs.describe(exc))
            return None

    async def decode_jpeg(self, data: bytes) -> np.ndarray | None:
        """Decodes a supplied JPEG or PNG to an RGB frame with PyAV.

        FFmpeg is held to its two still-image demuxers, since left to probe the
        bytes it will take an SDP description and listen on the network for its stream.

        Args:
            data: The image file's bytes.

        Returns:
            The frame, or None for anything but a JPEG or PNG it can decode within
            ``CLASSIFY_MAX_PIXELS``.
        """
        def decode() -> np.ndarray:
            with av.open(io.BytesIO(data), options={"format_whitelist": "jpeg_pipe,png_pipe"}) as container:
                stream = _decodable_video_stream(container)
                if stream.width * stream.height > CLASSIFY_MAX_PIXELS:
                    raise ValueError(f"{stream.width}x{stream.height} is more than {CLASSIFY_MAX_PIXELS} pixels")
                return next(container.decode(stream)).reformat(format="rgb24", threads=1).to_ndarray()

        try:
            return await asyncio.to_thread(decode)
        except Exception:
            return None

    def load_state(self) -> dict[str, Any]:
        """Reads persisted engine state from the data directory.

        Raises:
            RuntimeError: If the data directory is one the hub's user may not use.
        """
        return self._state_file.load()

    def save_state(self, state: dict[str, Any]) -> None:
        """Queues engine state to be written to the data directory, off the event loop."""
        self._state_file.save(state)
