"""The two-stage failure detectors, from a frame to a decision.

A small first model reads every frame and a larger second one only the frames
the first finds suspicious. A stage is one file, or an image encoder followed by
the classifier that scores its features, and ``MODELS`` pins each file. Each
camera keeps its own ``Detector``, which holds the history of one print.
Running the models is the platform's responsibility.
"""

from __future__ import annotations

import math
from collections import deque
from functools import lru_cache
from typing import Any, Callable

import numpy as np
from PIL import Image, ImageDraw

from .detector_data import GOLDEN, MODELS

__all__ = ["HEAVY", "MODELS", "STANDARD", "Detector", "preprocess", "synthetic", "threshold", "validate"]

STANDARD = "standard-3.3"
HEAVY = "heavy-3.3"
"""Starts with Standard's second stage, so the two share its files."""

BORDER_PENALTY = 0.4
POOL_SHARPNESS = 2.5
SPREAD_SHARPNESS = 2.0
SETTLED_PATCH = -3.0
SETTLED_RANGE = 3.0
SINGLE_READING_MARGIN = 1.2


def preprocess(rgb: np.ndarray, stage: dict[str, Any]) -> np.ndarray:
    """Squashes a whole frame into the input tensor one stage takes.

    Args:
        rgb: HxWx3 uint8 frame in RGB channel order.
        stage: The stage's entry in ``MODELS``.

    Returns:
        A batch of one, as uint8 NHWC or as float32 NCHW between 0 and 1.
    """
    side = stage["size"]
    pixels = np.asarray(Image.fromarray(rgb).resize((side, side), Image.Resampling.BILINEAR))[np.newaxis]
    if stage["nhwc"]:
        return pixels
    return np.ascontiguousarray(pixels.transpose(0, 3, 1, 2), dtype=np.float32) / 255


def _log_sum_exp(values: np.ndarray) -> float:
    """Sums values held as logarithms without overflowing."""
    peak = values.max()
    return float(peak + np.log(np.exp(values - peak).sum()))


@lru_cache(maxsize=None)
def _border(patches: int) -> np.ndarray:
    """Marks the patches along the edges of a square map with this many patches."""
    width = math.isqrt(patches)
    column = np.arange(width)
    edge = np.minimum(column, width - 1 - column) < max(1, round(width / 8))
    return (edge[:, None] | edge).ravel()


def _pooled(patches: np.ndarray) -> float:
    """Reads how far a patch map's hottest area stands above its background."""
    peak = _log_sum_exp(POOL_SHARPNESS * (patches - BORDER_PENALTY * _border(len(patches)))) - math.log(len(patches))
    return peak / POOL_SHARPNESS - 0.5 * float(np.median(patches))


class _History:
    """The earlier readings of one stage that its next one is compared with."""

    def __init__(self) -> None:
        self._recent: deque[np.ndarray] = deque(maxlen=2)
        self._minimum: np.ndarray | None = None

    def update(self, vector: np.ndarray) -> np.ndarray:
        """Adds a reading and describes it against the ones before it.

        Args:
            vector: The stage's score followed by its patch map.

        Returns:
            The 13 features the readout weighs. The third is the first stage's gate signal.
        """
        vector = vector.astype(np.float64)
        score, patches = vector[0], vector[1:]
        previous = self._recent[-1] if self._recent else vector
        prior = self._recent[0] if self._recent else vector
        settled, before = patches, 0.0
        if self._minimum is not None:
            settled = patches - 0.5 * np.clip(self._minimum[1:] - SETTLED_PATCH, 0, SETTLED_RANGE)
            before = score - self._minimum[0]
        median, region = np.median(patches), patches.argmax()
        peak = patches[region]
        contrast = _pooled(patches)
        spread = math.log(len(patches)) - _log_sum_exp(SPREAD_SHARPNESS * (patches - peak))
        score_support = max(previous[0], prior[0])
        contrast_support = max(_pooled(previous[1:]), _pooled(prior[1:]))
        local = max(previous[1:][region], prior[1:][region])
        self._recent.append(vector)
        self._minimum = vector if self._minimum is None else np.minimum(self._minimum, vector)
        return np.array(
            [
                score,
                contrast,
                _pooled(settled),
                peak - median,
                spread,
                patches.std(),
                min(score, score_support),
                score - score_support,
                min(contrast, contrast_support),
                contrast - contrast_support,
                peak - local,
                min(peak, local) - median,
                before,
            ]
        )


def _sigmoid(value: float) -> float:
    return 0.5 * (1.0 + math.tanh(value / 2))


def _checked_vector(vector: np.ndarray, stage: dict[str, Any]) -> np.ndarray:
    """Returns a stage's output, or raises ValueError if the runtime produced something unusable."""
    file = stage["files"][-1]["file"]
    if vector.shape != (stage["outputs"],):
        raise ValueError(f"{file} returned shape {vector.shape} instead of ({stage['outputs']},)")
    if not np.isfinite(vector).all():
        raise ValueError(f"{file} returned a non-finite output")
    return vector


def threshold(model: str, profile: str, level: int) -> float:
    """Gives the defect score one sensitivity level alerts at.

    Args:
        model: A key of ``MODELS``.
        profile: One of the model's profiles.
        level: Sensitivity from 0, the least sensitive, to 4.

    Returns:
        The lowest defect score that alerts, which is 0.5 at the recommended level.
    """
    cuts = MODELS[model]["profiles"][profile]["cuts"]
    return _sigmoid(cuts[level] - cuts[MODELS[model]["recommended"]])


class Detector:
    """Decides on one camera's frames through one print.

    Call ``check`` with the first stage's output for each frame, then
    ``finish`` with the second stage's output if ``check`` asked for it or
    None if it didn't. Start a new instance for a new print, view or model.

    Attributes:
        signal: The latest first stage reading, compared with the profile's gate.
        evidence: The latest frame's evidence before it is centred, or minus
            infinity if its second check was skipped.
    """

    def __init__(self, model: str, profile: str = "normal") -> None:
        """Starts with no history.

        Args:
            model: A key of ``MODELS``.
            profile: One of the model's profiles.
        """
        spec = MODELS[model]
        self._stages = spec["stages"]
        self._profile = spec["profiles"][profile]
        self._centre = self._profile["cuts"][spec["recommended"]]
        self._weight = np.array(self._profile["weight"])
        self._histories = [_History() for _ in self._stages]
        self._scores: deque[float] = deque([-math.inf] * 2, maxlen=2)
        self.signal = self.evidence = -math.inf

    def check(self, first_vector: np.ndarray, force: bool | None = None) -> bool:
        """Records the first stage's output and decides whether the second is needed.

        Args:
            first_vector: The first stage's flat output.
            force: Whether to run the second stage whatever the first found,
                or None to let the first decide.

        Returns:
            Whether to run the second stage on this frame.

        Raises:
            ValueError: If the output has the wrong shape or isn't finite.
        """
        self._first = self._histories[0].update(_checked_vector(first_vector, self._stages[0]))
        self.signal = float(self._first[2])
        return self.signal >= self._profile["gate"] if force is None else force

    def finish(self, second_vector: np.ndarray | None) -> dict[str, Any]:
        """Decides on the frame last given to ``check``.

        A skipped frame counts as a clear one, but stays out of the second
        stage's history.

        Args:
            second_vector: The second stage's flat output, or None if it was skipped.

        Returns:
            The prediction at the recommended level, the defect score from 0
            to 1 and whether the second stage ran.

        Raises:
            ValueError: If the output has the wrong shape or isn't finite.
        """
        score = -math.inf
        if second_vector is not None:
            second = self._histories[1].update(_checked_vector(second_vector, self._stages[1]))
            score = float(np.concatenate([self._first, second]) @ self._weight + self._profile["bias"])
        supported = min(score, 0.65 * score + 0.35 * max(self._scores))
        self.evidence = max(supported, score - SINGLE_READING_MARGIN)
        self._scores.append(score)
        defect_score = _sigmoid(self.evidence - self._centre)
        return {
            "prediction": "failure" if defect_score >= 0.5 else "success",
            "defect_score": defect_score,
            "checked": second_vector is not None,
        }


def synthetic(index: int) -> np.ndarray:
    """Draws a repeatable frame of a printer bed for tests and benchmarks.

    Args:
        index: Which frame to draw. 0 and 1 show a tidy print and later ones
            carry more loose filament.

    Returns:
        A 480x848x3 uint8 RGB frame.
    """
    y, x = np.ogrid[:480, :848]
    grey = (((y * 3 + x) // 8) % 114 + 25).astype(np.uint8)
    image = Image.fromarray(np.stack([grey] * 3, axis=-1))
    draw = ImageDraw.Draw(image)
    draw.polygon([(8, 446), (208, 100), (668, 100), (830, 446)], (66, 61, 63), (225, 215, 209), 5)
    for layer in range(8 + index * 3):
        draw.line((320 + layer, 318 - 2 * layer, 507 - layer, 318 - 2 * layer), (14, 124, 166), 3)
    rng = np.random.default_rng(340)
    for strand in range(max(0, index - 1) * 4):
        points = [
            (int(423 + 155 * np.cos(angle) + rng.integers(-60, 61)), int(265 + 84 * np.sin(angle) + rng.integers(-30, 31)))
            for angle in np.arange(0, 6.4, 0.19)
        ]
        draw.line(points, (8, 129 + strand % 6 * 5, 175), 2)
    return np.asarray(image)


def validate(model: str, profile: str, run: Callable[[int, np.ndarray], np.ndarray]) -> None:
    """Checks a runtime reaches the reference decisions on a few synthetic frames.

    Every gate reading, forced check and final reading in the references sits
    further than the tolerance from its cut-offs, so a runtime that passes
    agrees on those decisions at all five levels. A first suspicious frame can
    sit closer, so it's only held to the tolerance.

    Args:
        model: A key of ``MODELS``.
        profile: One of the model's profiles.
        run: Runs the stage with the given index on an RGB frame and returns its flat output.

    Raises:
        ValueError: If an output is unusable, a frame takes the wrong route or
            a reading is outside the tolerance.
    """
    golden = GOLDEN[model]
    detector = Detector(model, profile)
    first: dict[int, np.ndarray] = {}
    for (index, force), (signal, evidence) in zip(golden["frames"], golden["profiles"][profile], strict=True):
        rgb = synthetic(index)
        if index not in first:
            first[index] = run(0, rgb)
        checked = detector.check(first[index], force)
        if checked != (evidence is not None):
            raise ValueError(f"{model} took the wrong route on synthetic frame {index}")
        detector.finish(run(1, rgb) if checked else None)
        readings = [(detector.signal, signal)] + ([(detector.evidence, evidence)] if checked else [])
        for actual, expected in readings:
            if abs(actual - expected) > golden["tolerance"]:
                raise ValueError(f"{model} read {actual:.3f} instead of {expected:.3f} on synthetic frame {index}")
