"""Compares the hub's throughput and the time a full check takes."""

from __future__ import annotations

from typing import Any

from .detector import MODELS

PRIORITIES = ("speed", "balanced", "accuracy")
RESERVE = 0.8
"""Share of the measured capacity available for live detection."""

FLAGGED_LIMIT_PCT = 5.0
REQUIREMENTS = {"balanced": (5.0, 500.0), "accuracy": (1.0, 2500.0)}
"""Checks per second after the reserve and the upper limit in milliseconds for a full check."""


def throughput(timing: dict[str, float], workers: int, extra_pct: float) -> float:
    """Estimates total checks per second with every worker busy.

    Args:
        timing: Mean milliseconds for the first check and the extra time for verification.
        workers: Checks timed in parallel.
        extra_pct: Percentage of saved frames that needed verification.

    Returns:
        Checks per second across the hub before the live reserve.
    """
    return workers * 1000 / (timing["first_ms"] + timing["verify_ms"] * extra_pct / 100)


def candidate(model: str, profile: str, config: dict[str, Any], timing: dict[str, Any]) -> dict[str, Any]:
    """Describes a measured setup for the dashboard.

    Args:
        model: The model's ID.
        profile: Which share of second checks to use.
        config: The provider, threads and workers tested.
        timing: Mean stage times, mean full check time and longest check in milliseconds.

    Returns:
        The settings, timings and estimated throughput for this profile.
    """
    extra_pct = MODELS[model]["profiles"][profile]["extra_pct"]
    return {
        "id": f"{model}:{profile}:{config['provider']}:{config['threads']}x{config['workers']}",
        "model": model,
        "profile": profile,
        "config": {**config, "profile": profile},
        "checks_per_second": throughput(timing, config["workers"], extra_pct),
        "longest_ms": timing["longest_ms"],
        "full_ms": timing["full_ms"],
        "extra_pct": extra_pct,
    }


def worthwhile(candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keeps slower setups only if they finish a full check sooner."""
    kept: list[dict[str, Any]] = []
    quickest: dict[tuple[str, str], float] = {}
    for item in sorted(candidates, key=lambda item: (-item["checks_per_second"], item["full_ms"], item["id"])):
        key = item["model"], item["profile"]
        if key not in quickest or item["full_ms"] < quickest[key]:
            kept.append(item)
            quickest[key] = item["full_ms"]
    return kept


def recommend(candidates: list[dict[str, Any]]) -> dict[str, str | None]:
    """Picks the fastest setup or the most accurate one that meets the priority's limits.

    Args:
        candidates: What the test measured.

    Returns:
        The candidate ID for each priority, or None where nothing qualifies.
    """

    def saved_rates(item: dict[str, Any]) -> list[float]:
        spec = MODELS[item["model"]]
        return spec["profiles"][item["profile"]]["rates"][spec["recommended"]]

    def qualifies(item: dict[str, Any], priority: str) -> bool:
        checks, full_ms = REQUIREMENTS[priority]
        return item["full_ms"] < full_ms and item["checks_per_second"] * RESERVE >= checks

    def fastest(item: dict[str, Any]) -> tuple[Any, ...]:
        return -round(item["checks_per_second"], 1), -saved_rates(item)[0], item["full_ms"], item["id"]

    def most_caught(item: dict[str, Any]) -> tuple[Any, ...]:
        return -saved_rates(item)[0], *fastest(item)

    allowed = [item for item in candidates if saved_rates(item)[1] < FLAGGED_LIMIT_PCT]
    picks = {"speed": min(allowed, key=fastest, default=None)}
    for priority in REQUIREMENTS:
        picks[priority] = min((item for item in allowed if qualifies(item, priority)), key=most_caught, default=None)
    return {priority: pick and pick["id"] for priority, pick in picks.items()}
