"""The hardware test: what its timings mean, what it runs, and how it stops, on simulated timings."""

from __future__ import annotations

import asyncio
import json
import threading
import time
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from printguard.engine import benchmark as rules
from printguard.engine.detector import MODELS
from printguard.server import benchmark
from printguard.server.benchmark import Benchmark, Probe, ProbeProcess, ProbeStopped

LIGHT, STANDARD, HEAVY = "light-3.3", "standard-3.3", "heavy-3.3"
CAMERA = {**rules.SYNTHETIC_CAMERA, "effective_fps": 15.0}
CPU = {"provider": "cpu", "threads": 4, "workers": 1}
PI = {LIGHT: (20.0, 180.0), STANDARD: (60.0, 200.0), HEAVY: (155.0, 2115.0)}
"""Milliseconds for the first model and the second on four threads, roughly a Raspberry Pi 5."""


class FakeStore:
    """A model store that installs Heavy on request."""

    def __init__(self, installed: bool = False, error: Exception | None = None) -> None:
        self.installed = installed
        self.error = error
        self.installs = 0

    def status(self) -> dict[str, Any]:
        return {"installed": self.installed}

    async def install(self, progress: Any) -> None:
        self.installs += 1
        progress({"status": "downloading", "progress": 0.5})
        if self.error:
            raise self.error
        self.installed = True


class FakeProbe:
    """Stands in for the test process on a four core board."""

    def __init__(self) -> None:
        self.calls: list[tuple[Any, ...]] = []
        self.devices = ["cpu"]
        self.faults: dict[tuple[str, str, str], Exception] = {}
        self.blocked = asyncio.Event()
        self.block_on = ""
        self.started = 0
        self.stopped = 0
        self.model = self.provider = ""
        self.threads = 1
        self.device_speed = 0.1

    def __call__(self, model_dir: Path, data_dir: Path) -> FakeProbe:
        self.started += 1
        return self

    async def call(self, name: str, *arguments: Any) -> Any:
        self.calls.append((name, *arguments))
        if name == self.block_on:
            self.blocked.set()
            await asyncio.Event().wait()
        if name == "providers":
            return self.devices
        if name == "open":
            self.model, config = arguments
            self.provider, self.threads = config["provider"], config["threads"]
        if fault := self.faults.get((name, self.model, self.provider)):
            raise fault
        if name == "measure":
            first, verify = (value * (4 / self.threads if self.provider == "cpu" else self.device_speed) for value in PI[self.model])
            return {"first_ms": [first] * len(arguments[1]), "verify_ms": verify, "full_ms": first + verify, "longest_ms": first + verify + 1}

    def stop(self) -> None:
        self.stopped += 1

    def named(self, name: str) -> list[tuple[Any, ...]]:
        return [call[1:] for call in self.calls if call[0] == name]


@pytest.fixture
def probe(monkeypatch: pytest.MonkeyPatch) -> FakeProbe:
    fake = FakeProbe()
    monkeypatch.setattr(benchmark, "ProbeProcess", fake)
    monkeypatch.setattr(benchmark, "cpu_allowance", lambda: 4)
    monkeypatch.setattr(benchmark, "available_memory", lambda: None)
    return fake


def fake_candidate(model: str, first_ms: float, verify_ms: float, cameras: list[dict[str, Any]], profile: str = "normal", **config: Any) -> dict[str, Any]:
    return rules.candidate(model, profile, {**CPU, **config}, {"first_ms": [first_ms] * len(cameras), "verify_ms": verify_ms, "full_ms": first_ms + verify_ms, "longest_ms": first_ms + verify_ms}, cameras)


def test_rates_take_the_reserve_once_and_stop_at_each_cap():
    assert rules.allocate([100.0], [30.0], 1) == pytest.approx([8.0])
    assert rules.allocate([100.0], [30.0], 4) == pytest.approx([8.0])
    assert rules.allocate([100.0], [8.0], 1) == [8.0]
    assert rules.allocate([100.0] * 4, [30.0] * 4, 2) == pytest.approx([4.0] * 4)
    assert rules.allocate([100.0, 100.0], [30.0, 2.0], 1) == pytest.approx([6.0, 2.0])
    assert rules.allocate([100.0, 300.0], [30.0, 30.0], 1) == pytest.approx([2.0, 2.0])


def test_the_second_model_costs_its_share_of_saved_prints():
    extra = MODELS[LIGHT]["profiles"]["normal"]["extra_pct"]
    item = fake_candidate(LIGHT, 20.0, 180.0, [CAMERA])
    assert item["rates"] == pytest.approx([min(15.0, 800 / (20 + 1.8 * extra))])
    assert item["full_ms"] == 200.0
    assert item["config"] == {**CPU, "profile": "normal"}


def test_each_priority_follows_its_rule():
    cameras = [CAMERA]
    items = [fake_candidate(model, *PI[model], cameras, profile) for model in PI for profile in MODELS[model]["profiles"]]
    by_id = {item["id"]: item for item in items}
    picks = {priority: by_id[pick] for priority, pick in rules.recommend(items, cameras).items()}
    assert {priority: pick["model"] for priority, pick in picks.items()} == {"speed": LIGHT, "balanced": STANDARD, "accuracy": HEAVY}
    assert rules.recommend(items[::-1], cameras) == rules.recommend(items, cameras)


def test_nothing_is_recommended_when_nothing_is_quick_enough():
    items = [fake_candidate(LIGHT, 2000.0, 3000.0, [CAMERA])]
    assert rules.recommend(items, [CAMERA]) == {"speed": items[0]["id"], "balanced": None, "accuracy": None}
    assert rules.recommend([], [CAMERA]) == {"speed": None, "balanced": None, "accuracy": None}


def test_a_slow_camera_only_needs_its_own_cap():
    capped = {**CAMERA, "effective_fps": 0.5}
    item = fake_candidate(STANDARD, 100.0, 300.0, [capped])
    assert rules.recommend([item], [capped])["balanced"] == item["id"]
    slower = fake_candidate(STANDARD, 100.0, 300.0, [capped, CAMERA])
    assert rules.recommend([slower], [capped, CAMERA])["balanced"] is None


def test_a_model_that_flags_too_many_good_prints_is_never_picked(monkeypatch):
    rates = [list(rate) for rate in MODELS[STANDARD]["profiles"]["normal"]["rates"]]
    rates[MODELS[STANDARD]["recommended"]][1] = 5.0
    monkeypatch.setitem(MODELS[STANDARD]["profiles"]["normal"], "rates", rates)
    assert set(rules.recommend([fake_candidate(STANDARD, 1.0, 1.0, [CAMERA])], [CAMERA]).values()) == {None}


def test_only_worthwhile_arrangements_are_kept():
    cameras = [CAMERA] * 4
    wide = fake_candidate(STANDARD, 60.0, 200.0, cameras, threads=4, workers=1)
    many = fake_candidate(STANDARD, 150.0, 500.0, cameras, threads=1, workers=4)
    worse = fake_candidate(STANDARD, 160.0, 600.0, cameras, threads=2, workers=2)
    assert {item["id"] for item in rules.worthwhile([worse, wide, many])} == {wide["id"], many["id"]}


def test_the_workload_fills_missing_cameras_and_a_change_makes_it_stale():
    assert rules.workload(3, [CAMERA]) == [CAMERA, rules.SYNTHETIC_CAMERA, rules.SYNTHETIC_CAMERA]
    assert rules.workload(1, [CAMERA, rules.SYNTHETIC_CAMERA]) == [CAMERA]
    with pytest.raises(ValueError):
        rules.workload(0, [])
    result = {"status": "done", "cameras": [CAMERA]}
    assert rules.valid_for(result, [dict(CAMERA)])
    assert not rules.valid_for(result, [{**CAMERA, "sharpness": 0.5}])
    assert not rules.valid_for(result, [CAMERA, CAMERA])
    assert not rules.valid_for({"status": "cancelled"}, [CAMERA])


def test_shapes_stay_within_the_cores_and_cameras():
    assert list(benchmark.cpu_shapes(4, 1)) == [(4, 1), (2, 1), (1, 1)]
    assert list(benchmark.cpu_shapes(4, 3)) == [(4, 1), (2, 2), (1, 3)]
    assert list(benchmark.device_shapes(1)) == [(1, 1)]
    assert list(benchmark.device_shapes(5)) == [(1, 1), (1, 2), (1, 4), (1, 5)]


async def test_a_run_tests_the_bundled_models_and_saves_its_result(tmp_path, probe):
    updates: list[dict[str, Any]] = []
    store = FakeStore()
    result = await Benchmark(tmp_path, tmp_path, store).run(1, False, [CAMERA], updates.append)
    assert result["status"] == "done" and result["progress"] == 1.0 and result["error"] is None
    assert {item["model"] for item in result["candidates"]} == {LIGHT, STANDARD}
    assert [updates[0]["status"], updates[-1]] == ["running", result]
    assert [update["progress"] for update in updates] == sorted(update["progress"] for update in updates)
    assert {update["run_id"] for update in updates} == {result["run_id"]}
    assert store.installs == 0 and probe.stopped == 1
    assert rules.valid_for(result, [CAMERA])
    assert Benchmark(tmp_path, tmp_path, store).snapshot() == result


async def test_threads_stop_being_lowered_once_it_does_not_help(tmp_path, probe):
    await Benchmark(tmp_path, tmp_path, FakeStore()).run(1, False, [CAMERA], lambda _: None)
    tried = [config["threads"] for model, config in probe.named("open") if model == LIGHT]
    assert tried == [4, 2]


async def test_heavy_is_downloaded_only_when_asked_and_both_profiles_share_one_timing(tmp_path, probe):
    updates: list[dict[str, Any]] = []
    store = FakeStore()
    result = await Benchmark(tmp_path, tmp_path, store).run(1, True, [CAMERA], updates.append)
    assert store.installs == 1
    assert "downloading" in [update["status"] for update in updates]
    heavy = [item for item in result["candidates"] if item["model"] == HEAVY]
    assert {item["profile"] for item in heavy} == {"normal", "fewer"}
    assert len({item["full_ms"] for item in heavy}) == 1
    assert len([item for item in result["measurements"] if item["model"] == HEAVY]) == 1
    await Benchmark(tmp_path, tmp_path, store).run(1, True, [CAMERA], lambda _: None)
    assert store.installs == 1


async def test_a_failed_download_still_tests_the_bundled_models(tmp_path, probe):
    result = await Benchmark(tmp_path, tmp_path, FakeStore(error=RuntimeError("no space"))).run(1, True, [CAMERA], lambda _: None)
    assert result["status"] == "done"
    assert result["skipped"] == [{"model": HEAVY, "reason": "no space"}]


async def test_wrong_answers_leave_a_device_out(tmp_path, probe):
    probe.devices = ["cpu", "gpu"]
    probe.faults["validate", STANDARD, "gpu"] = ValueError("took the wrong route")
    result = await Benchmark(tmp_path, tmp_path, FakeStore(installed=True)).run(1, False, [CAMERA], lambda _: None)
    assert {item["config"]["provider"] for item in result["candidates"] if item["model"] == LIGHT} == {"gpu"}
    assert {item["config"]["provider"] for item in result["candidates"] if item["model"] != LIGHT} == {"cpu"}
    assert result["skipped"] == []
    assert {(item["model"], item["provider"]) for item in result["excluded"]} == {(STANDARD, "gpu"), (HEAVY, "gpu")}


async def test_heavy_is_only_compiled_for_an_accelerator_that_beat_the_processor(tmp_path, probe):
    probe.devices = ["cpu", "gpu"]
    probe.device_speed = 2.0
    result = await Benchmark(tmp_path, tmp_path, FakeStore(installed=True)).run(1, False, [CAMERA], lambda _: None)
    assert [config["provider"] for model, config in probe.named("open") if model == HEAVY] == ["cpu"]
    assert [(item["model"], item["provider"]) for item in result["excluded"]] == [(HEAVY, "gpu")]


async def test_a_crash_restarts_the_test_process_for_the_rest(tmp_path, probe):
    probe.faults["measure", LIGHT, "cpu"] = ProbeStopped("it stopped")
    result = await Benchmark(tmp_path, tmp_path, FakeStore()).run(1, False, [CAMERA], lambda _: None)
    assert probe.started == probe.stopped == 2
    assert result["skipped"] == [{"model": LIGHT, "reason": "it stopped"}]
    assert {item["model"] for item in result["candidates"]} == {STANDARD}


async def test_a_crash_on_a_later_arrangement_keeps_the_earlier_timings(tmp_path, probe, monkeypatch):
    call = probe.call

    async def crash_on_two_threads(name: str, *arguments: Any) -> Any:
        if name == "open" and arguments[1]["threads"] == 2:
            raise ProbeStopped("it stopped")
        return await call(name, *arguments)

    monkeypatch.setattr(probe, "call", crash_on_two_threads)
    result = await Benchmark(tmp_path, tmp_path, FakeStore()).run(1, False, [CAMERA], lambda _: None)
    assert {item["config"]["threads"] for item in result["candidates"]} == {4}
    assert result["skipped"] == [] and len(result["excluded"]) == 2


async def test_a_model_that_does_not_fit_in_memory_is_never_loaded(tmp_path, probe, monkeypatch):
    monkeypatch.setattr(benchmark, "available_memory", lambda: 1_000_000_000)
    result = await Benchmark(tmp_path, tmp_path, FakeStore(installed=True)).run(1, False, [CAMERA], lambda _: None)
    assert [item["model"] for item in result["skipped"]] == [HEAVY]
    assert "free memory" in result["skipped"][0]["reason"]
    assert HEAVY not in {model for model, _ in probe.named("open")}


async def test_nothing_working_is_an_error(tmp_path, probe):
    for model in (LIGHT, STANDARD):
        probe.faults["open", model, "cpu"] = ValueError("broken")
    benchmarked = Benchmark(tmp_path, tmp_path, FakeStore())
    result = await benchmarked.run(1, False, [CAMERA], lambda _: None)
    assert result["status"] == "error" and result["error"]
    assert not (tmp_path / "benchmarks.json").exists()


async def test_cancelling_stops_the_process_and_leaves_no_result(tmp_path, probe):
    probe.block_on = "measure"
    updates: list[dict[str, Any]] = []
    benchmarked = Benchmark(tmp_path, tmp_path, FakeStore())
    task = asyncio.create_task(benchmarked.run(1, False, [CAMERA], updates.append))
    await probe.blocked.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert benchmarked.snapshot()["status"] == updates[-1]["status"] == "cancelled"
    assert probe.stopped == 1 and not (tmp_path / "benchmarks.json").exists()


async def test_a_saved_result_is_dropped_when_it_no_longer_applies(tmp_path, probe, monkeypatch):
    await Benchmark(tmp_path, tmp_path, FakeStore(installed=True)).run(1, False, [CAMERA], lambda _: None)
    assert Benchmark(tmp_path, tmp_path, FakeStore(installed=True)).snapshot()["status"] == "done"
    assert Benchmark(tmp_path, tmp_path, FakeStore()).snapshot()["status"] == "idle"
    monkeypatch.setattr(benchmark, "_hardware", lambda: ["another computer"])
    assert Benchmark(tmp_path, tmp_path, FakeStore(installed=True)).snapshot()["status"] == "idle"
    (tmp_path / "benchmarks.json").write_text("[]")
    assert Benchmark(tmp_path, tmp_path, FakeStore()).snapshot()["status"] == "idle"


class FakeSession:
    """A detector whose stages take a set time."""

    def __init__(self, model_dir: Path, data_dir: Path, model: str, config: dict[str, Any]) -> None:
        self.stages = MODELS[model]["stages"]
        self.runs: list[tuple[int, tuple[int, ...]]] = []
        self.together = self.most_together = 0
        self._lock = threading.Lock()

    def run_stage(self, index: int, rgb: np.ndarray) -> np.ndarray:
        with self._lock:
            self.runs.append((index, rgb.shape))
            self.together += 1
            self.most_together = max(self.most_together, self.together)
        time.sleep(0.02 if index else 0.002)
        with self._lock:
            self.together -= 1
        return np.linspace(-5, -4, self.stages[index]["outputs"])

    def close(self) -> None:
        pass


def test_measuring_covers_every_view_at_once_and_times_full_checks(tmp_path, monkeypatch):
    monkeypatch.setattr(benchmark, "DetectorSession", FakeSession)
    monkeypatch.setattr(benchmark, "MEASURE_S", 0.0)
    probe = Probe(tmp_path, tmp_path)
    probe.open(LIGHT, CPU)
    views = [benchmark._view({**CAMERA, "width": 320, "height": height}) for height in range(100, 107)]
    views.append(benchmark._view({**CAMERA, "width": 320, "height": 200, "rotation": 90, "crop": {"x": 0, "y": 0, "w": 0.5, "h": 1}}))
    timing = probe.measure(2, views)
    session = probe._session
    assert len(timing["first_ms"]) == len(views)
    assert min(timing["first_ms"]) >= 2 and timing["verify_ms"] >= 20
    assert timing["longest_ms"] >= timing["full_ms"] >= 22
    assert session.most_together == 2
    assert (0, (320, 100, 3)) in session.runs
    assert sum(index for index, _ in session.runs) == 3


def test_a_failing_worker_does_not_leave_the_others_running(tmp_path, monkeypatch):
    class Failing(FakeSession):
        def run_stage(self, index: int, rgb: np.ndarray) -> np.ndarray:
            output = super().run_stage(index, rgb)
            return output * np.nan if len(self.runs) > 5 else output

    monkeypatch.setattr(benchmark, "DetectorSession", Failing)
    monkeypatch.setattr(benchmark, "MEASURE_S", 0.0)
    probe = Probe(tmp_path, tmp_path)
    probe.open(LIGHT, CPU)
    with pytest.raises(ValueError, match="non-finite"):
        probe.measure(3, [benchmark._view(CAMERA)])


def test_heavy_profiles_share_their_validation_runs(tmp_path, monkeypatch):
    monkeypatch.setattr(benchmark, "DetectorSession", FakeSession)
    monkeypatch.setattr(benchmark, "validate", lambda model, profile, run: [run(stage, np.zeros((4, 4, 3), np.uint8)) for stage in (0, 1)])
    probe = Probe(tmp_path, tmp_path)
    probe.open(HEAVY, CPU)
    probe.validate("normal")
    probe.validate("fewer")
    assert [index for index, _ in probe._session.runs] == [0, 1]


async def test_the_real_process_answers_reports_errors_and_dies_when_stopped(tmp_path):
    process = ProbeProcess(tmp_path, tmp_path)
    try:
        assert "cpu" in await process.call("providers")
        with pytest.raises(ValueError):
            await process.call("open", LIGHT, CPU)
        waiting = asyncio.create_task(process.call("providers"))
        await asyncio.sleep(0)
        process._process.kill()
        try:
            await waiting
        except ProbeStopped:
            pass
        process._process.join()
        with pytest.raises(ProbeStopped):
            await process.call("providers")
    finally:
        process.stop()
    assert not process._process.is_alive()


def linux_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, limit: str) -> None:
    (tmp_path / "meminfo").write_text("MemTotal: 8000 kB\nMemAvailable:    4000 kB\n")
    (tmp_path / "memory.max").write_text(f"{limit}\n")
    (tmp_path / "memory.current").write_text("900000\n")
    (tmp_path / "memory.stat").write_text("anon 1\ninactive_file 400000\n")
    monkeypatch.setattr(benchmark, "MEMORY_INFO", tmp_path / "meminfo")
    monkeypatch.setattr(benchmark, "CGROUP", tmp_path)


def test_free_memory_respects_the_container_limit(tmp_path, monkeypatch):
    linux_files(tmp_path, monkeypatch, "max")
    assert benchmark.available_memory() == 4000 * 1024
    linux_files(tmp_path, monkeypatch, "1000000")
    assert benchmark.available_memory() == 500000


def test_heat_and_throttling_are_read_where_the_board_reports_them(tmp_path, monkeypatch):
    monkeypatch.setattr(benchmark, "THERMAL_ZONES", tmp_path)
    monkeypatch.setattr(benchmark, "FIRMWARE", tmp_path)
    assert benchmark.temperature() is None and benchmark.throttled() is None
    zone = tmp_path / "thermal_zone0"
    firmware = tmp_path / "soc" / "soc:firmware"
    zone.mkdir()
    firmware.mkdir(parents=True)
    (zone / "temp").write_text("61500\n")
    (firmware / "get_throttled").write_text("50000\n")
    assert benchmark.temperature() == 61.5 and benchmark.throttled() is False
    (firmware / "get_throttled").write_text("50008\n")
    assert benchmark.throttled() is True


def test_the_saved_result_holds_plain_json(tmp_path, probe):
    asyncio.run(Benchmark(tmp_path, tmp_path, FakeStore()).run(2, False, [CAMERA], lambda _: None))
    saved = json.loads((tmp_path / "benchmarks.json").read_text())
    assert saved["result"]["camera_count"] == 2 and len(saved["result"]["candidates"][0]["rates"]) == 2
