"""Monitor configuration, covering defaults, validation, watch-state and serialisation.

A monitor binds a camera and, optionally, a registered printer, and carries the
inference thresholds and defect-response policy for that pairing.
"""

from __future__ import annotations

import contextlib
from typing import TYPE_CHECKING, Any

from . import detector
from .bounds import clamp

if TYPE_CHECKING:
    from .registry import PrinterRegistry

MONITOR_DEFAULTS: dict[str, Any] = {
    "name": "Monitor",
    "camera_id": "",
    "printer_id": "",
    "enabled": True,
    "override": None,
    "threshold": 0.75,
    "consecutive": 3,
    "standard_vote": True,
    "sensitivity_by_model": {},
    "notify": False,
    "on_defect": "none",
    "cooldown_s": 60,
    "pause_on_camera_loss": False,
}

ENDED_STATUSES = ("idle", "error")
STANDBY_STATUSES = (*ENDED_STATUSES, "paused", "preparing")
ON_DEFECT = ("none", "pause", "cancel")
ALERT_RULE = ("threshold", "consecutive", "cooldown_s", "on_defect")
"""The fields of a monitor that decide when it alerts and what it does then."""

# A score only approaches 1, and on failing frames from hubs it was never
# trained on, Light passes 0.95 on one in twelve and never reaches 0.99, so a
# threshold above this would switch a monitor off without saying so.
THRESHOLD_MAX = 0.95
SENSITIVITY_LEVELS = 5

_CLAMPS = {"threshold": (0.05, THRESHOLD_MAX), "consecutive": (1, 30), "cooldown_s": (0, 600), "timeout_s": (10, 60)}
VERIFICATION_DEFAULTS = {"context_plugin": "", "verify": True, "identify": False, "timeout_s": 20}


def alert_threshold(monitor: dict[str, Any], model: str, profile: str) -> float:
    """The defect score a monitor alerts at with a model.

    Args:
        monitor: The stored monitor.
        model: The detection model, as ``settings.model`` names it.
        profile: The detector profile in use, which the earlier models have none of.

    Returns:
        The score its sensitivity for that model stands for, or its own threshold with an earlier model.
    """
    if model not in detector.MODELS:
        return monitor["threshold"]
    return detector.threshold(model, profile, monitor["sensitivity_by_model"].get(model, detector.MODELS[model]["recommended"]))


def _is_sensitivity(model: Any, level: Any) -> bool:
    return model in detector.MODELS and type(level) is int and 0 <= level < SENSITIVITY_LEVELS


def defect_action(monitor: dict[str, Any]) -> str:
    """What a monitor does to its printer on a defect.

    Args:
        monitor: The stored monitor.

    Returns:
        ``pause``, ``cancel`` or ``none``, which it always is with no printer linked.
    """
    return monitor["on_defect"] if monitor["printer_id"] else "none"


def monitor_on(monitor: dict[str, Any]) -> bool:
    """Whether a monitor's detection is switched on, by hand or by Auto-detect.

    ``enabled`` is Auto-detect, the lasting choice, and ``override`` a start or
    stop by hand that holds until ``settle_override`` hands back to it.

    Args:
        monitor: The stored monitor.
    """
    return monitor["enabled"] if monitor["override"] is None else monitor["override"]


def monitor_watching(monitor: dict[str, Any], printers: "PrinterRegistry") -> bool:
    """Whether monitoring should run for a monitor right now.

    A monitor is watched unless it is switched off or its linked printer last
    positively reported a non-printing state, preparing a print included. An unreachable printer or a state
    the adapter cannot read keeps that last answer, so contact lost mid-print
    keeps watching while a printer switched off after a print stays in standby.
    With no printer linked or nothing read yet the monitor is watched - failing
    towards watching is the safe direction. One started by hand is watched
    before its printer prints, preparing included, though never while the
    print is paused.
    """
    if not monitor_on(monitor):
        return False
    printer = printers.get(monitor["printer_id"])
    return printer is None or printer.reported_status not in (("paused",) if monitor["override"] else STANDBY_STATUSES)


def settle_override(monitor: dict[str, Any], printers: "PrinterRegistry") -> bool:
    """Hands a monitor started or stopped by hand back to Auto-detect once the two agree.

    Auto-detect wants a print watched from the moment it starts until it ends,
    pause and all. A start by hand before the print holds until the part starts
    printing, or for as long as Auto-detect is off, and a stop by hand holds until the print
    ends. Only a monitor with a printer keeps an override, so one without
    folds it into ``enabled``. Whether the monitor is watched never changes.

    Args:
        monitor: The stored monitor, changed in place.
        printers: The registered printers, read for the one it is linked to.

    Returns:
        Whether the monitor changed.
    """
    override = monitor["override"]
    if override is None:
        return False
    printer = printers.get(monitor["printer_id"])
    waiting = (*ENDED_STATUSES, "preparing") if override else ENDED_STATUSES
    if printer is None:
        monitor["enabled"] = override
    elif override != (monitor["enabled"] and printer.reported_status not in waiting):
        return False
    monitor["override"] = None
    return True


def sanitise_monitor(monitor_id: str, patch: dict[str, Any], base: dict[str, Any] | None = None) -> dict[str, Any]:
    """Merges a monitor patch over defaults or an existing record.

    Args:
        monitor_id: Stable identifier for the monitor.
        patch: Partial monitor fields supplied by the UI. A sensitivity for
            one model leaves those set for the others.
        base: Existing record when updating, else None.

    Returns:
        A complete, validated monitor record.

    Raises:
        ValueError: If the patch names a setting a monitor does not have, a
            sensitivity names no detector or level there is, the threshold,
            streak or cooldown is not a finite number, or another value is not
            of the kind its setting takes.
    """
    unknown = sorted(set(patch) - set(MONITOR_DEFAULTS))
    if unknown:
        raise ValueError(f"a monitor has no {unknown[0]} setting")
    record = {**(base or MONITOR_DEFAULTS), **patch, "id": monitor_id}
    if "consecutive" in patch and "standard_vote" not in patch:
        record["standard_vote"] = False
    for key in ("name", "camera_id", "printer_id"):
        if not isinstance(record[key], str):
            raise ValueError(f"a monitor's {key} is text")
    for key in ("enabled", "notify", "pause_on_camera_loss", "standard_vote"):
        if not isinstance(record[key], bool):
            raise ValueError(f"a monitor's {key} is true or false")
    if record["override"] is not None and not isinstance(record["override"], bool):
        raise ValueError("a monitor's override is true, false or null")
    if record["on_defect"] not in ON_DEFECT:
        raise ValueError(f"on_defect is one of {', '.join(ON_DEFECT)}")
    chosen = patch.get("sensitivity_by_model", {})
    if not isinstance(chosen, dict) or not all(_is_sensitivity(model, level) for model, level in chosen.items()):
        raise ValueError(f"sensitivity_by_model gives a detector a level from 0 to {SENSITIVITY_LEVELS - 1}")
    record["sensitivity_by_model"] = {**(base or MONITOR_DEFAULTS)["sensitivity_by_model"], **chosen}
    record["name"] = record["name"].strip() or "Monitor"
    record["threshold"] = clamp("threshold", record["threshold"], *_CLAMPS["threshold"])
    record["consecutive"] = int(clamp("consecutive", record["consecutive"], *_CLAMPS["consecutive"]))
    record["cooldown_s"] = int(clamp("cooldown_s", record["cooldown_s"], *_CLAMPS["cooldown_s"]))
    return record


def sanitise_verification(selection: dict[str, Any]) -> dict[str, Any]:
    """Reads the verifier chosen for a monitor and what it is asked to do.

    Args:
        selection: The plugin ids, switches and time allowed, with defaults for what it leaves out.

    Returns:
        The complete, validated selection.

    Raises:
        KeyError: If it names no verifier.
        ValueError: If a value is not of the kind its setting takes.
    """
    chosen = {"verifier": selection["verifier"], **{key: selection.get(key, default) for key, default in VERIFICATION_DEFAULTS.items()}}
    if not isinstance(chosen["verifier"], str) or not isinstance(chosen["context_plugin"], str):
        raise ValueError("Choose workers by plugin id")
    if not isinstance(chosen["identify"], bool) or not isinstance(chosen["verify"], bool):
        raise ValueError("Choose whether to identify failures and verify alerts")
    chosen["timeout_s"] = int(clamp("timeout_s", chosen["timeout_s"], *_CLAMPS["timeout_s"]))
    return chosen


def stored_monitor(record: dict[str, Any]) -> dict[str, Any]:
    """Reads a monitor back from the state store, leaving out a setting a later version retired.

    A monitor with no printer, which an earlier version stored as null, has an
    empty printer id. A sensitivity this version cannot read goes back to the
    recommended one, and the monitor is kept.

    Raises:
        KeyError: If the record has no id.
        ValueError: If a value is not of the kind its setting takes.
    """
    patch = {key: record[key] for key in MONITOR_DEFAULTS if key in record}
    if "printer_id" in patch and patch["printer_id"] is None:
        patch["printer_id"] = ""
    chosen = patch.get("sensitivity_by_model")
    patch["sensitivity_by_model"] = {model: level for model, level in chosen.items() if _is_sensitivity(model, level)} if isinstance(chosen, dict) else {}
    monitor = sanitise_monitor(record["id"], patch)
    if isinstance(record.get("verification"), dict):
        with contextlib.suppress(KeyError, ValueError):
            monitor["verification"] = sanitise_verification(record["verification"])
    return monitor


def persisted_monitor(record: dict[str, Any]) -> dict[str, Any]:
    """Keeps only a monitor's configuration, dropping runtime and retired fields."""
    return {k: record[k] for k in ("id", *MONITOR_DEFAULTS, "verification") if k in record}
