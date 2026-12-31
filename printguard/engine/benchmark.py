"""What a hardware test's timings mean: check rates, recommendations and whether they still apply."""

from __future__ import annotations

import math
from typing import Any

from .detector import MODELS

PRIORITIES = ("speed", "balanced", "accuracy")
RESERVE = 0.8
"""Share of the measured speed that rates are worked out from, leaving the rest for the hub and a hot processor."""

FLAGGED_LIMIT_PCT = 5.0
REQUIREMENTS = {"balanced": (5.0, 500.0), "accuracy": (1.0, 2500.0)}
"""Checks a second every camera needs, unless its own cap is lower, and the milliseconds an average full check must stay under."""

FPS_DRIFT = 0.1
"""Share a camera's measured frame rate can move by without changing what the test means."""

SYNTHETIC_CAMERA = {
    "width": 848,
    "height": 480,
    "effective_fps": 30.0,
    "brightness": 1.0,
    "contrast": 1.0,
    "sharpness": 0.0,
    "rotation": 0,
    "crop": None,
}


def workload(camera_count: int, cameras: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Picks the cameras a test stands in for.

    Args:
        camera_count: How many cameras to test for.
        cameras: The registered cameras, in registry order.

    Returns:
        The first registered cameras, made up to the count with synthetic ones.

    Raises:
        ValueError: The count is below one.
    """
    if camera_count < 1:
        raise ValueError("test at least one camera")
    return cameras[:camera_count] + [SYNTHETIC_CAMERA] * (camera_count - len(cameras))


def check_costs(first_ms: list[float], verify_ms: float, extra_pct: float) -> list[float]:
    """Works out the average check on each camera, with the second model run as often as it was on saved prints.

    Args:
        first_ms: Mean time to prepare and screen a frame from each camera.
        verify_ms: Mean time the second model adds.
        extra_pct: Percentage of frames that need the second model.

    Returns:
        Milliseconds per check for each camera.
    """
    return [first + verify_ms * extra_pct / 100 for first in first_ms]


def allocate(costs_ms: list[float], caps: list[float], workers: int) -> list[float]:
    """Shares the workers between cameras as the scheduler does, evenly up to each camera's cap.

    A camera has one check in flight at a time, so extra workers never speed up
    a single camera. The reserve comes off the hardware, not off the caps.

    Args:
        costs_ms: Mean milliseconds per check for each camera.
        caps: Most checks a second each camera can use.
        workers: Checks that run at once.

    Returns:
        Checks a second for each camera.
    """
    limits = [min(cap, RESERVE * 1000 / cost) for cost, cap in zip(costs_ms, caps, strict=True)]
    order = sorted(range(len(limits)), key=limits.__getitem__)
    budget = RESERVE * 1000 * workers
    rates = [0.0] * len(limits)
    for position, index in enumerate(order):
        rates[index] = min(limits[index], budget / sum(costs_ms[other] for other in order[position:]))
        budget -= rates[index] * costs_ms[index]
    return rates


def candidate(
    model: str, profile: str, config: dict[str, Any], timing: dict[str, Any], cameras: list[dict[str, Any]]
) -> dict[str, Any]:
    """Describes one model and configuration by the speed each camera would get.

    Args:
        model: The model's ID.
        profile: The profile whose share of second checks applies.
        config: The provider, threads and workers that were timed.
        timing: The mean ``first_ms`` to prepare and screen a frame from each
            camera, the mean ``verify_ms`` the second model adds, the mean
            ``full_ms`` of the checks that ran both and the ``longest_ms`` seen.
        cameras: The cameras tested, as ``workload`` gives them.

    Returns:
        The candidate as the dashboard receives it.
    """
    extra_pct = MODELS[model]["profiles"][profile]["extra_pct"]
    return {
        "id": f"{model}:{profile}:{config['provider']}:{config['threads']}x{config['workers']}",
        "model": model,
        "profile": profile,
        "config": {**config, "profile": profile},
        "rates": allocate(check_costs(timing["first_ms"], timing["verify_ms"], extra_pct), [camera["effective_fps"] for camera in cameras], config["workers"]),
        "longest_ms": timing["longest_ms"],
        "full_ms": timing["full_ms"],
        "extra_pct": extra_pct,
    }


def _slowest_first(item: dict[str, Any]) -> list[float]:
    """Ranks a candidate by its slowest camera, then the next, so a camera at its cap doesn't hide how quick the others are."""
    return [-rate for rate in sorted(item["rates"])]


def worthwhile(candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Drops each configuration that another one of the same model and profile matches or beats on every camera's rate and on full check time."""
    kept: list[dict[str, Any]] = []
    for item in sorted(candidates, key=lambda item: (_slowest_first(item), item["full_ms"], item["id"])):
        if not any(
            (other["model"], other["profile"]) == (item["model"], item["profile"])
            and other["full_ms"] <= item["full_ms"]
            and all(rate >= beaten for rate, beaten in zip(other["rates"], item["rates"], strict=True))
            for other in kept
        ):
            kept.append(item)
    return kept


def recommend(candidates: list[dict[str, Any]], cameras: list[dict[str, Any]]) -> dict[str, str | None]:
    """Picks a candidate for each priority.

    Faster checks takes the highest rate on the slowest camera, then on the next
    slowest. The other two take the model that caught the most failures out of
    those quick enough on every camera. A model that flagged 5% of good prints
    or more is never picked.

    Args:
        candidates: What the test measured.
        cameras: The cameras tested, as ``workload`` gives them.

    Returns:
        The candidate ID for each priority, or None where nothing qualifies.
    """

    def saved_rates(item: dict[str, Any]) -> list[float]:
        spec = MODELS[item["model"]]
        return spec["profiles"][item["profile"]]["rates"][spec["recommended"]]

    def qualifies(item: dict[str, Any], priority: str) -> bool:
        checks, full_ms = REQUIREMENTS[priority]
        return item["full_ms"] < full_ms and all(
            rate >= min(checks, camera["effective_fps"]) for rate, camera in zip(item["rates"], cameras, strict=True)
        )

    def fastest(item: dict[str, Any]) -> tuple[Any, ...]:
        return _slowest_first(item), -saved_rates(item)[0], item["full_ms"], item["id"]

    def most_caught(item: dict[str, Any]) -> tuple[Any, ...]:
        return -saved_rates(item)[0], *fastest(item)

    allowed = [item for item in candidates if saved_rates(item)[1] < FLAGGED_LIMIT_PCT]
    picks = {"speed": min(allowed, key=fastest, default=None)}
    for priority in REQUIREMENTS:
        picks[priority] = min((item for item in allowed if qualifies(item, priority)), key=most_caught, default=None)
    return {priority: pick and pick["id"] for priority, pick in picks.items()}


def _same_load(tested: dict[str, Any], camera: dict[str, Any]) -> bool:
    return {**tested, "effective_fps": None} == {**camera, "effective_fps": None} and math.isclose(
        tested["effective_fps"], camera["effective_fps"], rel_tol=FPS_DRIFT
    )


def valid_for(result: dict[str, Any], cameras: list[dict[str, Any]]) -> bool:
    """Says whether a test's candidates still describe the registered cameras.

    Args:
        result: The benchmark state, whose candidates are from the last test
            that finished even if a later one was cancelled or failed.
        cameras: The registered cameras now, in registry order.

    Returns:
        False if there are no candidates, or a camera was added, removed or
        changed by more than its frame rate drifts.
    """
    return (
        bool(result.get("candidates"))
        and len(result["cameras"]) == len(cameras)
        and all(map(_same_load, result["cameras"], cameras))
    )
