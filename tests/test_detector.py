"""Holds the detectors to the research code's readings, kept in ``detector_reference.json``."""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

import numpy as np
import onnxruntime as ort
import pytest
from tiny_models import REPO_MODELS, needs_weights

from printguard.engine.detector import MODELS, Detector, preprocess, synthetic, threshold, validate

REFERENCE = json.loads((Path(__file__).parent / "detector_reference.json").read_text())
PROFILES = [(model, profile) for model, spec in MODELS.items() for profile in spec["profiles"]]


def vectors(model: str, stage: int) -> np.ndarray:
    return np.array(REFERENCE["vectors"][MODELS[model]["stages"][stage]["name"]], dtype=np.float32)


@pytest.mark.parametrize("case", REFERENCE["cases"], ids=lambda case: f"{case['model']}-{case['profile']}-{case['kind']}")
def test_matches_the_research_detector(case):
    model, profile = case["model"], case["profile"]
    first, second = vectors(model, 0), vectors(model, 1)
    detector = Detector(model, profile)
    cuts = MODELS[model]["profiles"][profile]["cuts"]
    levels = [threshold(model, profile, level) for level in range(5)]
    routes = set()
    for frame, force, (signal, evidence) in zip(REFERENCE["sequence"], case["force"], case["readings"], strict=True):
        checked = detector.check(first[frame], force)
        result = detector.finish(second[frame] if checked else None)
        routes.add(checked)
        assert result["checked"] is checked is (evidence is not None)
        assert detector.signal == pytest.approx(signal, abs=1e-9)
        if evidence is None:
            assert result == {"prediction": "success", "defect_score": 0.0, "checked": False}
            continue
        assert detector.evidence == pytest.approx(evidence, abs=1e-9)
        assert [result["defect_score"] >= level for level in levels] == [evidence >= cut for cut in cuts]
        assert (result["prediction"] == "failure") is (evidence >= cuts[MODELS[model]["recommended"]])
    assert routes == ({True} if case["kind"] == "forced" else {True, False})


@pytest.mark.parametrize(("model", "profile"), PROFILES)
def test_thresholds_fall_as_sensitivity_rises(model, profile):
    levels = [threshold(model, profile, level) for level in range(5)]
    assert levels == sorted(levels, reverse=True) and len(set(levels)) == 5
    assert levels[MODELS[model]["recommended"]] == 0.5
    assert all(0 < level < 1 for level in levels)


def test_detectors_share_no_history():
    model, first, second = "standard-3.3", vectors("standard-3.3", 0), vectors("standard-3.3", 1)

    def score(detector: Detector, frame: int) -> float:
        detector.check(first[frame], True)
        return detector.finish(second[frame])["defect_score"]

    used = Detector(model)
    before = score(used, 3)
    assert score(used, 3) > before
    assert score(Detector(model), 3) == before


@pytest.mark.parametrize("stage", [0, 1])
@pytest.mark.parametrize("fault", ["shape", "nan", "infinity"])
def test_unusable_outputs_are_refused_without_touching_history(stage, fault):
    good = [vectors("light-3.3", index)[3] for index in (0, 1)]
    bad = good[stage][:-1] if fault == "shape" else good[stage].copy()
    if fault != "shape":
        bad[5] = math.nan if fault == "nan" else math.inf
    detector, untouched = Detector("light-3.3"), Detector("light-3.3")
    if stage:
        detector.check(good[0])
    with pytest.raises(ValueError):
        detector.finish(bad) if stage else detector.check(bad)
    if not stage:
        detector.check(good[0])
    untouched.check(good[0])
    assert detector.finish(good[1]) == untouched.finish(good[1])


def test_synthetic_frames_are_the_ones_the_references_were_read_from():
    assert [hashlib.sha256(synthetic(index).tobytes()).hexdigest() for index in range(6)] == REFERENCE["frames"]


@pytest.mark.parametrize("model", MODELS)
def test_preprocess_squashes_the_whole_frame(model):
    frame = np.zeros((480, 848, 3), np.uint8)
    frame[:, -200:] = (255, 0, 0)
    for stage in MODELS[model]["stages"]:
        side, tensor = stage["size"], preprocess(frame, stage)
        assert tensor.flags.c_contiguous
        if stage["nhwc"]:
            assert (tensor.dtype, tensor.shape) == (np.uint8, (1, side, side, 3))
            assert tensor[0, 0, -1].tolist() == [255, 0, 0] and not tensor[0, 0, 0].any()
        else:
            assert (tensor.dtype, tensor.shape) == (np.float32, (1, 3, side, side))
            assert tensor[0, :, 0, -1].tolist() == [1, 0, 0] and not tensor[0, :, 0, 0].any()


def replayed(model: str, drift: float = 0.0):
    """A runtime that returns the reference outputs, moved by ``drift``."""
    frames = {synthetic(index).tobytes(): index for index in range(6)}
    return lambda stage, rgb: vectors(model, stage)[frames[rgb.tobytes()]] + np.float32(drift)


@pytest.mark.parametrize(("model", "profile"), PROFILES)
def test_validate_accepts_rounding_and_refuses_drift(model, profile):
    validate(model, profile, replayed(model))
    validate(model, profile, replayed(model, 0.02))
    for broken in (replayed(model, 3.0), replayed(model, -3.0), lambda stage, rgb: np.zeros(MODELS[model]["stages"][stage]["outputs"])):
        with pytest.raises(ValueError):
            validate(model, profile, broken)


@pytest.mark.parametrize(("model", "most"), [("light-3.3", 6), ("standard-3.3", 6), ("heavy-3.3", 3)])
def test_validate_stays_short(model, most):
    calls, run = [], replayed(model)

    def counted(stage, rgb):
        calls.append(stage)
        return run(stage, rgb)

    validate(model, "normal", counted)
    assert len(calls) == most
    assert calls.count(1) == (1 if model == "heavy-3.3" else 3)


@pytest.mark.parametrize("model", [needs_weights("light-3.3"), needs_weights("standard-3.3")])
def test_staged_weights_reach_the_reference_decisions(model):
    stages = MODELS[model]["stages"]
    chains = []
    for stage in stages:
        for pinned in stage["files"]:
            path = REPO_MODELS / pinned["file"]
            assert (path.stat().st_size, hashlib.sha256(path.read_bytes()).hexdigest()) == (pinned["bytes"], pinned["sha256"])
        chains.append([ort.InferenceSession(str(REPO_MODELS / pinned["file"]), providers=["CPUExecutionProvider"]) for pinned in stage["files"]])

    def run(stage: int, rgb: np.ndarray) -> np.ndarray:
        values = [preprocess(rgb, stages[stage])]
        for session in chains[stage]:
            values = session.run(None, {given.name: value for given, value in zip(session.get_inputs(), values, strict=True)})
        return values[0].ravel()

    validate(model, "normal", run)
