"""Printer service integration registry.

To add a service: create a module in this package with an
IntegrationAdapter subclass and register an instance below. The
configuration form, device polling and defect actions follow from the
adapter alone - no other code changes are required.
"""

from __future__ import annotations

from typing import Any

from .bambu import BambuAdapter
from .base import HEATERS, DeviceAction, DeviceState, DeviceStatus, Heater, IntegrationAdapter, PrintOutcome
from .creality import CrealityAdapter
from .elegoo import ElegooAdapter
from .flashforge import FlashForgeAdapter
from .klipper import KlipperAdapter
from .octoprint import OctoPrintAdapter
from .prusa import PrusaAdapter
from .ultimaker import UltimakerAdapter

INTEGRATIONS: dict[str, IntegrationAdapter] = {
    adapter.id: adapter
    for adapter in (OctoPrintAdapter(), KlipperAdapter(), PrusaAdapter(), BambuAdapter(), ElegooAdapter(), UltimakerAdapter(), CrealityAdapter(), FlashForgeAdapter())
}


def integrations_meta() -> list[dict[str, Any]]:
    """Serialises every adapter's metadata for configuration UIs."""
    return [adapter.meta() for adapter in INTEGRATIONS.values()]


__all__ = [
    "DeviceAction",
    "DeviceState",
    "DeviceStatus",
    "HEATERS",
    "Heater",
    "IntegrationAdapter",
    "INTEGRATIONS",
    "PrintOutcome",
    "integrations_meta",
]
