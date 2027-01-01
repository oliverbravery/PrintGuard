"""Writes the detectors' runtime data and test reference from the frozen research files.

Needs the research folder and its own libraries, which PrintGuard doesn't use. Name any
other folders that hold a stage's files after it:

    uv run --locked --with scipy --with scikit-learn scripts/build_detector_data.py <research>/bench [exports ...]
"""

from __future__ import annotations

import hashlib
import json
import math
import sys
from pathlib import Path
from pprint import pformat
from typing import Any

import numpy as np
import onnxruntime as ort

from printguard.engine.detector import synthetic

ROOT = Path(__file__).resolve().parent.parent
FRAMES = 6
SEQUENCE = [0, 2, 1, 3, 5, 0, 4, 2, 1, 5, 5, 3]
FORCED = {
    "normal": [None] * len(SEQUENCE),
    "forced": [True] * len(SEQUENCE),
    "mixed": [None, False, True, None, None, True, False, None, True, None, False, None],
}
STAGES = {
    "light-3.3": ["fast-deep", "mini"],
    "standard-3.3": ["first-middle", "check"],
    "heavy-3.3": ["check", "d2dense8"],
}
FILES = {
    "fast-deep": ["light-3.3/fast-deep.onnx"],
    "mini": ["light-3.3/mini-features.onnx", "light-3.3/mini-standalone.onnx"],
    "first-middle": ["standard-3.3/first-middle-features.onnx", "standard-3.3/first-middle-standalone.onnx"],
    "check": ["standard-3.3/check-features.onnx", "standard-3.3/check-standalone.onnx"],
    "d2dense8": ["heavy-3.3/d2dense8.onnx"],
}
PROFILES = {
    "light-3.3": {"normal": ("light", "light33")},
    "standard-3.3": {"normal": ("extra", "standard33")},
    "heavy-3.3": {"normal": ("quick", "quick"), "fewer": ("narrow", "narrow")},
}
# A Raspberry Pi 5 scored Heavy up to 0.395 away from the Mac the references come from.
TOLERANCE = {"light-3.3": 0.4, "standard-3.3": 0.4, "heavy-3.3": 0.6}
GOLDEN_FRAMES = {
    "light-3.3": [(0, True), (0, None), (3, None), (5, None)],
    "standard-3.3": [(0, True), (0, None), (3, None), (5, None)],
    "heavy-3.3": [(0, None), (2, None)],
}


def _stage(exports: list[Path], name: str) -> dict[str, Any]:
    paths = [next(folder / Path(file).name for folder in exports if (folder / Path(file).name).is_file()) for file in FILES[name]]
    first, last = (ort.InferenceSession(str(path), providers=["CPUExecutionProvider"]) for path in (paths[0], paths[-1]))
    shape = first.get_inputs()[0].shape
    return {
        "name": name,
        "files": [
            {"file": file, "sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "bytes": path.stat().st_size}
            for file, path in zip(FILES[name], paths, strict=True)
        ],
        "size": shape[2],
        "nhwc": shape[3] == 3,
        "outputs": last.get_outputs()[0].shape[1],
    }


def _replay(route: dict[str, Any], first: list, second: list, steps: list[tuple[int, bool | None]]) -> list[list[float | None]]:
    """Runs the research detector and returns each step's gate signal and evidence, None when skipped."""
    from p19_stream import Detector, History

    signals = History()
    detector = Detector([lambda i: np.array(first[i], np.float32), lambda i: np.array(second[i], np.float32)], route["gate"], route["model"])
    readings = []
    for index, force in steps:
        detector.gate = route["gate"] if force is None else -math.inf if force else math.inf
        evidence, used = detector.step(index)
        signal = signals.update(np.array(first[index], np.float32))[2]
        readings.append([float(signal), float(evidence) if used else None])
    return readings


def main() -> None:
    """Writes ``engine/detector_data.py`` and ``tests/detector_reference.json``."""
    exports = [Path(folder).resolve() for folder in sys.argv[1:]]
    bench = exports[0]
    sys.path.insert(0, str(bench))
    routes = json.loads((bench / "routes.json").read_text())
    accuracy = json.loads((bench / "../results/accuracy.json").read_text())
    outputs = json.loads((bench / "../results/mac127.json").read_text())
    hashes = [hashlib.sha256(synthetic(index).tobytes()).hexdigest() for index in range(FRAMES)]
    assert hashes == outputs["inputs"], "synthetic() no longer draws the research frames"

    models, golden, reference = {}, {}, []
    vectors = {name: np.round(outputs[name], 3).tolist() for names in STAGES.values() for name in names}
    for model, names in STAGES.items():
        profiles, readings = {}, {}
        recommended = set()
        for profile, (route_name, method) in PROFILES[model].items():
            route, counts = routes[route_name], accuracy["methods"][method]
            recommended.add(counts["levels"].index(counts["all"]))
            profiles[profile] = {
                "gate": route["gate"],
                "weight": route["model"]["weight"],
                "bias": route["model"]["bias"],
                "cuts": route["cuts"],
                "rates": [[100 * caught / accuracy["failures"], 100 * flagged / accuracy["good"]] for caught, flagged in counts["levels"]],
                "extra_pct": 100 * counts["routes"] / accuracy["frames"],
            }
            readings[profile] = _replay(route, *(outputs[name] for name in names), GOLDEN_FRAMES[model])
            for step, ((_, force), (signal, evidence)) in enumerate(zip(GOLDEN_FRAMES[model], readings[profile], strict=True), 1):
                settled = force or step == len(GOLDEN_FRAMES[model])
                boundaries = [] if force else [signal - route["gate"]]
                boundaries += [evidence - cut for cut in route["cuts"]] if settled else []
                margin = min(map(abs, boundaries), default=math.inf)
                assert margin > TOLERANCE[model], (model, profile, readings[profile], margin)
            for kind, forced in FORCED.items():
                steps = list(zip(SEQUENCE, forced, strict=True))
                replayed = _replay(route, *(vectors[name] for name in names), steps)
                reference.append({"model": model, "profile": profile, "kind": kind, "force": forced, "readings": replayed})
        (level,) = recommended
        models[model] = {"stages": [_stage(exports, name) for name in names], "recommended": level, "profiles": profiles}
        golden[model] = {"tolerance": TOLERANCE[model], "frames": GOLDEN_FRAMES[model], "profiles": readings}

    body = "\n\n".join(
        f"{name}: dict[str, dict[str, Any]] = {pformat(value, width=140, compact=True, sort_dicts=False)}"
        for name, value in (("MODELS", models), ("GOLDEN", golden))
    )
    (ROOT / "printguard/engine/detector_data.py").write_text(
        '"""The detectors\' files, readouts and reference readings, written by ``scripts/build_detector_data.py``."""\n\n'
        f"from __future__ import annotations\n\nfrom typing import Any\n\n{body}\n"
    )
    (ROOT / "tests/detector_reference.json").write_text(
        json.dumps({"frames": hashes, "vectors": vectors, "sequence": SEQUENCE, "cases": reference}, separators=(",", ":")) + "\n"
    )


if __name__ == "__main__":
    main()
