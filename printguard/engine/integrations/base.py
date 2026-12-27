"""Contract for printer service integrations.

An integration adapter talks to the printer service through the platform's
HTTP function, or through the service's own client library where it has no
HTTP API. Contributors add a service by subclassing IntegrationAdapter in a
new module and registering an instance in
printguard.engine.integrations.INTEGRATIONS.
"""

from __future__ import annotations

import ipaddress
import math
from abc import abstractmethod
from dataclasses import dataclass
from enum import Enum
from typing import Any, Container
from urllib.parse import urljoin, urlsplit, urlunsplit

from ..adapters import Adapter, HttpFn, require_reply
from ..bounds import clamp

HEATERS = ("nozzle", "bed")
"""The heaters every service is read and controlled through, by PrintGuard's names."""


class DeviceStatus(str, Enum):
    """Canonical printer states every adapter normalises to.

    ``PREPARING`` is a job the printer says is running whose part it has not
    started printing, such as heating, homing and levelling in the start code.
    An adapter reports it only from a signal that says so, and that implies
    nothing of the part is on the bed yet, and never again once the part has
    started within the same job. A service that cannot tell reports
    ``PRINTING``, since failing towards watching is the safe direction.
    """

    PRINTING = "printing"
    PREPARING = "preparing"
    PAUSED = "paused"
    IDLE = "idle"
    ERROR = "error"
    OFFLINE = "offline"
    UNKNOWN = "unknown"


class PrintOutcome(str, Enum):
    """How a print ended, as far as its service says."""

    FINISHED = "finished"
    CANCELLED = "cancelled"
    ERROR = "error"


class DeviceAction(str, Enum):
    """Commands a printer service must support."""

    PAUSE = "pause"
    RESUME = "resume"
    CANCEL = "cancel"


@dataclass
class Heater:
    """A heater's reading and the target it is holding, in degrees Celsius.

    Attributes:
        actual: The temperature the service last reported.
        target: The temperature it is heading for, 0 when the heater is off.
    """

    actual: float
    target: float

    def __post_init__(self) -> None:
        if not (math.isfinite(self.actual) and math.isfinite(self.target)):
            raise ValueError("a heater's temperatures must be finite numbers")

    @classmethod
    def reported(cls, actual: Any, target: Any) -> Heater | None:
        """Builds a heater from a service's reading and target.

        Args:
            actual: The reported temperature, or None where the service has
                no such heater or is not reporting it.
            target: The reported target, taken as off when missing.

        Returns:
            The heater, or None when there is no reading.

        Raises:
            ValueError: If a temperature is NaN or infinite.
        """
        if actual is None:
            return None
        return cls(float(actual), float(target or 0.0))

    def public(self) -> dict[str, float]:
        """Serialises the heater for the event protocol."""
        return {"actual": round(self.actual, 1), "target": round(self.target, 1)}


@dataclass
class DeviceState:
    """Normalised snapshot of a printer.

    Attributes:
        status: Canonical printer state.
        progress: Job completion percentage in [0, 100], and 0 while the
            printer prepares, since a service may still report the last job's.
        job: Name of the active job file, if any.
        remaining_s: Seconds the service expects the job to take from now,
            or None where it does not say.
        nozzle: The hotend, or None where the service reports none.
        bed: The heated bed, or None where the service reports none.
        outcome: How the last print ended while the service still says so,
            which a service in error always has, or None where it does not say.
        layer: One-based layer being printed, where reported.
        layers: Number of layers in this job, where reported.
    """

    status: DeviceStatus
    progress: float = 0.0
    job: str | None = None
    remaining_s: int | None = None
    nozzle: Heater | None = None
    bed: Heater | None = None
    outcome: PrintOutcome | None = None
    layer: int | None = None
    layers: int | None = None

    def __post_init__(self) -> None:
        self.progress = 0.0 if self.status is DeviceStatus.PREPARING else clamp("progress", self.progress, 0.0, 100.0)
        if self.status is DeviceStatus.ERROR:
            self.outcome = PrintOutcome.ERROR
        active = self.status in (DeviceStatus.PRINTING, DeviceStatus.PAUSED)
        if not active or type(self.layers) is not int or self.layers < 1:
            self.layers = None
        if not active or type(self.layer) is not int or self.layer < 1 or (self.layers and self.layer > self.layers):
            self.layer = None

    def public(self) -> dict[str, Any]:
        """Serialises the state for the event protocol."""
        return {
            "status": self.status.value,
            "progress": round(self.progress, 1),
            "job": self.job,
            "remaining_s": self.remaining_s,
            "nozzle": self.nozzle.public() if self.nozzle else None,
            "bed": self.bed.public() if self.bed else None,
            "outcome": self.outcome.value if self.outcome else None,
            **({"layer": self.layer} if self.layer else {}),
            **({"layers": self.layers} if self.layers else {}),
        }


class IntegrationAdapter(Adapter):
    """Base class for printer service integrations.

    Attributes:
        formats: File extensions, without the dot, the service prints from an
            upload. Empty means it takes no files, which is the default.
        heater_control: Whether the service takes heater targets through
            ``heat()``. Every service reports the temperatures it has; this is
            about setting them, which is off by default.
        slow_action_s: Seconds the service can hold an action or a heater
            target before answering, on top of an ordinary request. A caller
            waiting on a command gives it that much longer.
    """

    formats: tuple[str, ...] = ()
    heater_control: bool = False
    slow_action_s: float = 0.0

    def meta(self) -> dict[str, Any]:
        """Serialises adapter metadata, with the formats it prints and whether it heats."""
        return {**super().meta(), "formats": list(self.formats), "heater_control": self.heater_control}

    @abstractmethod
    async def fetch_state(self, http: HttpFn, config: dict[str, Any]) -> DeviceState:
        """Queries the service and returns its normalised state.

        Args:
            http: Platform HTTP function.
            config: User-supplied values matching the adapter schema.

        Returns:
            The printer's current DeviceState.
        """

    @abstractmethod
    async def send(self, http: HttpFn, config: dict[str, Any], action: DeviceAction) -> None:
        """Sends a control action to the service.

        Args:
            http: Platform HTTP function.
            config: User-supplied values matching the adapter schema.
            action: Action to perform.

        Raises:
            RuntimeError: If the service rejects the command.
        """

    async def heat(self, http: HttpFn, config: dict[str, Any], heater: str, target: float) -> None:
        """Sets one heater's target temperature.

        Args:
            http: Platform HTTP function.
            config: User-supplied values matching the adapter schema.
            heater: One of ``HEATERS``.
            target: Degrees Celsius, 0 to turn the heater off.

        Raises:
            RuntimeError: If the service rejects the target, or takes none.
        """
        raise RuntimeError(f"{self.label} cannot set heater targets")

    async def cameras(self, http: HttpFn, config: dict[str, Any]) -> list[dict[str, Any]]:
        """Lists the cameras the printer service currently exposes.

        Args:
            http: Platform HTTP function.
            config: User-supplied values matching the adapter schema.

        Returns:
            One descriptor per camera, each a dict of ``key`` (a stable
            identifier for the camera within this printer), ``name`` and
            ``source`` (an engine camera source dict). The default is empty,
            for services without a camera. The engine re-queries this, so a
            camera attached to the service after the printer was registered is
            picked up automatically.
        """
        return []

    def job_name(self, filename: str) -> str:
        """The job name the printer reports for a file sent from the library."""
        return filename

    async def print_file(self, http: HttpFn, config: dict[str, Any], filename: str, data: bytes) -> None:
        """Uploads a sliced file to the service and starts printing it.

        Args:
            http: Platform HTTP function.
            config: User-supplied values matching the adapter schema.
            filename: Name the file is given on the service, carrying one of
                the adapter's ``formats`` as its extension.
            data: The file's bytes.

        Raises:
            RuntimeError: If the service rejects the file or the print.
        """
        raise RuntimeError(f"{self.label} cannot receive print files")

    def connection_key(self, config: dict[str, Any]) -> Any:
        """Identifies the persistent connection a configuration is served by.

        Args:
            config: User-supplied values matching the adapter schema.

        Returns:
            A value equal for two configurations that share one connection,
            so closing either closes it for both. The default is the whole
            configuration.
        """
        return config

    async def close(self, config: dict[str, Any] | None = None) -> None:
        """Releases persistent connections for one configuration or all configurations."""


def webcam_url(base_url: str, stream: str, api_ports: Container[int]) -> str:
    """Resolves the webcam URL a service reports against the address its web interface is served on.

    Moonraker and OctoPrint report a relative path (``/webcam/?action=stream``)
    for their web interface to resolve against its own origin. A base URL on
    one of the service's own API ports routes no webcam path, so it is joined
    on the scheme's default port, where that web interface is. Any other port
    is the web server or a proxy in front of it and is kept. A URL on loopback
    (``http://127.0.0.1:8080/?action=stream``) is the printer's own, which the
    hub would read as itself, so it takes the base URL's host and keeps its port.

    Args:
        base_url: The service's configured API address.
        stream: The stream URL the service reports.
        api_ports: The ports the service's own API listens on.

    Returns:
        The stream URL, an absolute one that is not on loopback unchanged.
    """
    host, reported = urlsplit(base_url), urlsplit(stream)
    if reported.scheme:
        if not _is_loopback(reported.hostname or ""):
            return stream
        name = host.netloc.rpartition("@")[2].removesuffix(f":{host.port}")
        return urlunsplit(reported._replace(netloc=f"{name}:{reported.port}" if reported.port else name))
    netloc = host.netloc.rpartition(":")[0] if host.port in api_ports else host.netloc
    return urljoin(urlunsplit((host.scheme, netloc, "", "", "")), stream)


def _is_loopback(hostname: str) -> bool:
    """Whether a URL's host is the machine it is read on."""
    try:
        return ipaddress.ip_address(hostname).is_loopback
    except ValueError:
        return hostname == "localhost"
