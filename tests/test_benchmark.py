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
from test_engine import running_engine, until
from test_engine_detectors import on_model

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
    """A model store that installs what it's asked to and only sees its disk change when refreshed."""

    def __init__(self, *on_disk: str, error: Exception | None = None) -> None:
        self.on_disk = set(on_disk or (LIGHT, STANDARD))
        self.error = error
        self.installs: list[str] = []
        self.space = True
        self.stalled = asyncio.Event()
        self.stall = False
        self.refresh()

    def refresh(self) -> None:
        self._seen = set(self.on_disk)

    def installed(self, model: str) -> bool:
        return model in self._seen

    def fits(self, models: list[str]) -> bool:
        return self.space

    async def install(self, model: str, progress: Any) -> None:
        self.installs.append(model)
        progress(0.5)
        if self.stall:
            self.stalled.set()
            await asyncio.Event().wait()
        if self.error:
            raise self.error
        self.on_disk.add(model)
        self.refresh()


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

    def __call__(self, data_dir: Path) -> FakeProbe:
        self.started += 1
        return self

    async def call(self, name: str, *arguments: Any) -> Any:
        self.calls.append((name, *arguments))
        if name == self.block_on:
            self.blocked.set()
            await asyncio.Event().wait()
        if name == "open":
            self.model, config = arguments
            self.provider, self.threads = config["provider"], config["threads"]
        if fault := self.faults.get((name, self.model, self.provider)):
            raise fault
        if name == "providers":
            return self.devices
        if name == "measure":
            first, verify = (value * (4 / self.threads if self.provider == "cpu" else self.device_speed) for value in PI[self.model])
            return {"first_ms": [first] * len(arguments[1]), "verify_ms": verify, "full_ms": first + verify, "longest_ms": first + verify + 1}

    async def stop(self) -> None:
        self.stopped += 1

    def named(self, name: str) -> list[tuple[Any, ...]]:
        return [call[1:] for call in self.calls if call[0] == name]


@pytest.fixture
def probe(monkeypatch: pytest.MonkeyPatch) -> FakeProbe:
    fake = FakeProbe()
    monkeypatch.setattr(benchmark, "ProbeProcess", fake)
    monkeypatch.setattr(benchmark, "cpu_allowance", lambda: 4)
    monkeypatch.setattr(benchmark, "available_memory", lambda: None)
    monkeypatch.setattr(benchmark, "condition", lambda: {"temperature_c": None, "throttled": None})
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
    overrun = (200 - 1000 / 15) * extra / 100
    assert item["rates"] == item["limits"] == pytest.approx([1000 / (1000 / 15 + overrun)])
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


def test_a_capped_camera_is_not_promised_the_time_a_slow_check_costs():
    def rate(model: str, cap: float) -> float:
        return fake_candidate(model, *PI[model], [{**CAMERA, "effective_fps": cap}])["rates"][0]

    assert rate(LIGHT, 5.0) == 5.0 and rate(HEAVY, 0.4) == 0.4
    assert 0.7 < rate(HEAVY, 1.0) < 0.8
    assert 25.0 < fake_candidate(LIGHT, 19.0, 34.0, [{**CAMERA, "effective_fps": 30.0}])["rates"][0] < 28.0


def test_a_capped_camera_is_not_promised_the_time_it_waits_for_a_worker():
    cameras = [{**CAMERA, "effective_fps": 5.0}, {**CAMERA, "effective_fps": 30.0}]
    shared = fake_candidate(STANDARD, 40.0, 145.0, cameras)
    assert 4.3 < shared["rates"][0] < 4.6
    assert fake_candidate(STANDARD, 40.0, 145.0, cameras, workers=2)["rates"][0] == 5.0


def test_a_cap_at_the_rate_needed_does_not_rule_a_model_out():
    def balanced(cap: float) -> str | None:
        cameras = [{**CAMERA, "effective_fps": cap}]
        item = fake_candidate(STANDARD, 60.0, 300.0, cameras)
        assert item["rates"][0] < 5.0
        return rules.recommend([item], cameras)["balanced"]

    assert balanced(5.0) and not balanced(5.2)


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
    result = {"status": "done", "candidates": [fake_candidate(LIGHT, 1.0, 1.0, [CAMERA])], "cameras": [CAMERA]}
    assert rules.valid_for(result, [dict(CAMERA)])
    assert not rules.valid_for(result, [{**CAMERA, "sharpness": 0.5}])
    assert not rules.valid_for(result, [CAMERA, CAMERA])
    assert rules.valid_for({**result, "status": "cancelled"}, [{**CAMERA, "effective_fps": 14.2}])
    assert not rules.valid_for(result, [{**CAMERA, "effective_fps": 10.0}])
    assert not rules.valid_for(result, [{**CAMERA, "width": 1920, "height": 1080}])
    assert not rules.valid_for({"status": "cancelled"}, [CAMERA])


def test_a_capped_camera_does_not_hide_how_quick_the_others_are():
    cameras = [{**CAMERA, "effective_fps": 1.0}, CAMERA]
    timed = {"model": STANDARD, "profile": "normal"}
    quick = {**timed, "id": "quick", "rates": [1.0, 3.72], "limits": [1.0, 15.0], "full_ms": 310.0}
    steady = {**timed, "id": "steady", "rates": [0.98, 5.05], "limits": [0.98, 15.0], "full_ms": 340.0}
    beaten = {**timed, "id": "beaten", "rates": [0.98, 5.0], "limits": [0.98, 15.0], "full_ms": 340.0}
    kept = rules.worthwhile([quick, beaten, steady])
    assert [item["id"] for item in kept] == ["steady", "quick"]
    assert rules.recommend(kept, cameras)["balanced"] == "steady"


def test_faster_checks_compares_every_camera_from_the_slowest_up():
    cameras = [{**CAMERA, "width": 1920, "height": 1080, "effective_fps": 1.0}, {**CAMERA, "width": 1280, "height": 720}]

    def pick(light: list[float], standard: list[float]) -> str | None:
        items = [
            {"id": model, "model": model, "profile": "normal", "rates": rates, "limits": [1.0, 15.0], "full_ms": 100.0}
            for model, rates in ((LIGHT, light), (STANDARD, standard))
        ]
        return rules.recommend(items, cameras)["speed"]

    assert pick([1.0, 15.0], [1.0, 9.17]) == LIGHT
    assert pick([0.9, 15.0], [1.0, 9.17]) == STANDARD
    assert pick([1.0, 15.0], [1.0, 15.0]) == STANDARD


def test_shapes_stay_within_the_cores_and_cameras():
    assert list(benchmark.cpu_shapes(4, 1)) == [(4, 1), (2, 1), (1, 1)]
    assert list(benchmark.cpu_shapes(4, 3)) == [(4, 1), (2, 2), (1, 3)]
    assert list(benchmark.device_shapes(1)) == [(1, 1)]
    assert list(benchmark.device_shapes(5)) == [(1, 1), (1, 2), (1, 4), (1, 5)]


async def test_a_run_tests_the_installed_models_and_saves_its_result(tmp_path, probe):
    updates: list[dict[str, Any]] = []
    store = FakeStore()
    result = await Benchmark(tmp_path, store).run(1, [], [CAMERA], updates.append)
    assert result["status"] == "done" and result["progress"] == 1.0 and result["error"] is None
    assert {item["model"] for item in result["candidates"]} == {LIGHT, STANDARD}
    assert [updates[0]["status"], updates[-1]] == ["running", result]
    assert [update["progress"] for update in updates] == sorted(update["progress"] for update in updates)
    assert {update["run_id"] for update in updates} == {result["run_id"]}
    assert store.installs == [] and probe.stopped == 1
    assert rules.valid_for(result, [CAMERA])
    assert Benchmark(tmp_path, store).snapshot() == result


async def test_threads_stop_being_lowered_once_it_does_not_help(tmp_path, probe):
    await Benchmark(tmp_path, FakeStore()).run(1, [], [CAMERA], lambda _: None)
    tried = [config["threads"] for model, config in probe.named("open") if model == LIGHT]
    assert tried == [4, 2]


async def test_heavy_is_downloaded_only_when_asked_and_both_profiles_share_one_timing(tmp_path, probe):
    updates: list[dict[str, Any]] = []
    store = FakeStore()
    result = await Benchmark(tmp_path, store).run(1, [HEAVY], [CAMERA], updates.append)
    assert store.installs == [HEAVY]
    assert "downloading" in [update["status"] for update in updates]
    heavy = [item for item in result["candidates"] if item["model"] == HEAVY]
    assert {item["profile"] for item in heavy} == {"normal", "fewer"}
    assert len({item["full_ms"] for item in heavy}) == 1
    assert [model for model, _ in probe.named("open")].count(HEAVY) == 1
    await Benchmark(tmp_path, store).run(1, [HEAVY], [CAMERA], lambda _: None)
    assert store.installs == [HEAVY]


async def test_a_missing_model_is_never_downloaded_unless_asked_for(tmp_path, probe):
    store = FakeStore(LIGHT)
    result = await Benchmark(tmp_path, store).run(1, [], [CAMERA], lambda _: None)
    assert store.installs == [] and result["skipped"] == []
    assert {item["model"] for item in result["candidates"]} == {LIGHT}


async def test_a_new_hub_can_download_and_test_every_model(tmp_path, probe):
    updates: list[dict[str, Any]] = []
    store = FakeStore("nothing")
    result = await Benchmark(tmp_path, store).run(1, list(MODELS), [CAMERA], updates.append)
    assert store.installs == list(MODELS)
    assert [(item["downloading"], item["progress"]) for item in updates if item["status"] == "downloading"] == [
        (model, progress) for model in MODELS for progress in (0.0, 0.5)
    ]
    assert result["downloading"] is None
    assert {item["model"] for item in result["candidates"]} == set(MODELS)


async def test_heavy_without_standard_is_left_out_and_says_why(tmp_path, probe):
    store = FakeStore(LIGHT, HEAVY)
    result = await Benchmark(tmp_path, store).run(1, [], [CAMERA], lambda _: None)
    assert store.installs == [] and HEAVY not in {model for model, _ in probe.named("open")}
    assert [item["model"] for item in result["skipped"]] == [HEAVY]
    assert "Standard" in result["skipped"][0]["reason"]


async def test_a_deleted_model_is_noticed_before_testing(tmp_path, probe):
    store = FakeStore(*MODELS)
    store.on_disk.remove(HEAVY)
    result = await Benchmark(tmp_path, store).run(1, [], [CAMERA], lambda _: None)
    assert {item["model"] for item in result["candidates"]} == {LIGHT, STANDARD}


async def test_a_result_goes_once_a_model_it_timed_has_gone(tmp_path, probe):
    store = FakeStore(*MODELS)
    benchmarked = Benchmark(tmp_path, store)
    result = await benchmarked.run(1, [], [CAMERA], lambda _: None)
    benchmarked.drop_missing()
    assert benchmarked.snapshot() == result
    store.on_disk.remove(LIGHT)
    store.refresh()
    benchmarked.drop_missing()
    assert benchmarked.snapshot()["status"] == "idle" and benchmarked.snapshot()["candidates"] == []
    assert Benchmark(tmp_path, store).snapshot()["status"] == "idle"


async def test_a_failed_download_still_tests_the_installed_models(tmp_path, probe):
    result = await Benchmark(tmp_path, FakeStore(error=RuntimeError("no space"))).run(1, [HEAVY], [CAMERA], lambda _: None)
    assert result["status"] == "done"
    assert result["skipped"] == [{"model": HEAVY, "reason": "no space"}]


async def test_failed_downloads_are_the_error_when_they_leave_nothing_to_test(tmp_path, probe):
    store = FakeStore("nothing", error=RuntimeError("connection reset. Try again"))
    result = await Benchmark(tmp_path, store).run(1, list(MODELS), [CAMERA], lambda _: None)
    assert (result["status"], result["error"], result["downloading"]) == ("error", "connection reset. Try again", None)
    assert store.installs == [LIGHT, STANDARD], "Heavy can't be tested without Standard, so it isn't worth downloading"
    assert probe.started == 0


async def test_nothing_is_downloaded_when_the_models_do_not_fit_together(tmp_path, probe):
    store = FakeStore()
    store.space = False
    result = await Benchmark(tmp_path, store).run(1, [HEAVY], [CAMERA], lambda _: None)
    assert result["status"] == "error" and "Free up space" in result["error"]
    assert store.installs == [] and probe.started == 0


async def test_cancelling_a_download_starts_no_other(tmp_path, probe):
    store = FakeStore("nothing")
    store.stall = True
    benchmarked = Benchmark(tmp_path, store)
    task = asyncio.create_task(benchmarked.run(1, list(MODELS), [CAMERA], lambda _: None))
    await store.stalled.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert (benchmarked.snapshot()["status"], benchmarked.snapshot()["downloading"]) == ("cancelled", None)
    assert store.installs == [LIGHT] and probe.started == 0


async def test_wrong_answers_leave_a_device_out(tmp_path, probe):
    probe.devices = ["cpu", "gpu"]
    probe.faults["validate", STANDARD, "gpu"] = ValueError("took the wrong route")
    result = await Benchmark(tmp_path, FakeStore(*MODELS)).run(1, [], [CAMERA], lambda _: None)
    assert {item["config"]["provider"] for item in result["candidates"] if item["model"] == LIGHT} == {"gpu"}
    assert {item["config"]["provider"] for item in result["candidates"] if item["model"] != LIGHT} == {"cpu"}
    assert {(item["model"], item["provider"]) for item in result["skipped"]} == {(STANDARD, "gpu"), (HEAVY, "gpu")}


async def test_heavy_is_only_compiled_for_an_accelerator_that_beat_the_processor(tmp_path, probe):
    probe.devices = ["cpu", "gpu"]
    probe.device_speed = 2.0
    result = await Benchmark(tmp_path, FakeStore(*MODELS)).run(1, [], [CAMERA], lambda _: None)
    assert [config["provider"] for model, config in probe.named("open") if model == HEAVY] == ["cpu"]
    assert [(item["model"], item["provider"]) for item in result["skipped"]] == [(HEAVY, "gpu")]


async def test_a_crash_restarts_the_test_process_for_the_rest(tmp_path, probe):
    probe.faults["measure", LIGHT, "cpu"] = ProbeStopped("it stopped")
    result = await Benchmark(tmp_path, FakeStore()).run(1, [], [CAMERA], lambda _: None)
    assert probe.started == probe.stopped == 2
    assert result["skipped"] == [{"model": LIGHT, "provider": "cpu", "reason": "it stopped"}]
    assert {item["model"] for item in result["candidates"]} == {STANDARD}


async def test_a_crash_on_a_later_arrangement_keeps_the_earlier_timings(tmp_path, probe, monkeypatch):
    call = probe.call

    async def crash_on_two_threads(name: str, *arguments: Any) -> Any:
        if name == "open" and arguments[1]["threads"] == 2:
            raise ProbeStopped("it stopped")
        return await call(name, *arguments)

    monkeypatch.setattr(probe, "call", crash_on_two_threads)
    result = await Benchmark(tmp_path, FakeStore()).run(1, [], [CAMERA], lambda _: None)
    assert {item["config"]["threads"] for item in result["candidates"]} == {4}
    assert result["skipped"] == []


async def test_a_model_that_does_not_fit_in_memory_is_never_loaded(tmp_path, probe, monkeypatch):
    monkeypatch.setattr(benchmark, "available_memory", lambda: 1_000_000_000)
    result = await Benchmark(tmp_path, FakeStore(*MODELS)).run(1, [], [CAMERA], lambda _: None)
    assert [item["model"] for item in result["skipped"]] == [HEAVY]
    assert "free memory" in result["skipped"][0]["reason"]
    assert HEAVY not in {model for model, _ in probe.named("open")}


async def test_nothing_working_is_an_error(tmp_path, probe):
    for model in (LIGHT, STANDARD):
        probe.faults["open", model, "cpu"] = ValueError("broken")
    benchmarked = Benchmark(tmp_path, FakeStore())
    result = await benchmarked.run(1, [], [CAMERA], lambda _: None)
    assert result["status"] == "error" and result["error"]
    assert not (tmp_path / "benchmarks.json").exists()


async def test_cancelling_stops_the_process_and_leaves_no_result(tmp_path, probe):
    probe.block_on = "measure"
    updates: list[dict[str, Any]] = []
    benchmarked = Benchmark(tmp_path, FakeStore())
    task = asyncio.create_task(benchmarked.run(1, [], [CAMERA], updates.append))
    await probe.blocked.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert benchmarked.snapshot()["status"] == updates[-1]["status"] == "cancelled"
    assert probe.stopped == 1 and not (tmp_path / "benchmarks.json").exists()


async def test_a_cancelled_or_failed_test_keeps_the_last_finished_result(tmp_path, probe):
    benchmarked = Benchmark(tmp_path, FakeStore())
    finished = await benchmarked.run(1, [], [CAMERA], lambda _: None)
    saved = (tmp_path / "benchmarks.json").read_bytes()
    updates: list[dict[str, Any]] = []
    probe.block_on = "measure"
    task = asyncio.create_task(benchmarked.run(2, [], [CAMERA], updates.append))
    await probe.blocked.wait()
    assert benchmarked.snapshot()["run_id"] != finished["run_id"] and not benchmarked.snapshot()["candidates"]
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert benchmarked.snapshot() == updates[-1] == {**finished, "status": "cancelled"}
    assert rules.valid_for(benchmarked.snapshot(), [CAMERA])
    probe.block_on = ""
    for model in (LIGHT, STANDARD):
        probe.faults["open", model, "cpu"] = ValueError("broken")
    failed = await benchmarked.run(2, [], [CAMERA], lambda _: None)
    reasons = [{"model": model, "provider": "cpu", "reason": "broken"} for model in (LIGHT, STANDARD)]
    assert failed["error"] and failed == {**finished, "status": "error", "error": failed["error"], "skipped": reasons}
    assert (tmp_path / "benchmarks.json").read_bytes() == saved


async def test_a_failed_test_gives_its_own_reasons_and_a_cancelled_one_keeps_the_last(tmp_path, probe):
    store = FakeStore()
    benchmarked = Benchmark(tmp_path, store)
    probe.faults["open", LIGHT, "cpu"] = ValueError("broken")
    finished = await benchmarked.run(1, [], [CAMERA], lambda _: None)
    assert finished["status"] == "done" and [item["reason"] for item in finished["skipped"]] == ["broken"]
    probe.block_on = "measure"
    task = asyncio.create_task(benchmarked.run(1, [], [CAMERA], lambda _: None))
    await probe.blocked.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert benchmarked.snapshot() == {**finished, "status": "cancelled"}
    store.on_disk, store.error = set(), RuntimeError("no space")
    failed = await benchmarked.run(1, [LIGHT], [CAMERA], lambda _: None)
    assert failed == {**finished, "status": "error", "error": "no space", "skipped": [{"model": LIGHT, "reason": "no space"}]}
    store.space = False
    assert (await benchmarked.run(1, [LIGHT], [CAMERA], lambda _: None))["skipped"] == []


@pytest.mark.parametrize("outcome", ["done", "error", "cancelled"])
async def test_the_outcome_waits_until_another_test_can_start(tmp_path, probe, monkeypatch, outcome):
    """Applying a recommendation is refused while the test's task is running, so nothing may show an outcome before it ends."""
    stopping, stopped = asyncio.Event(), asyncio.Event()

    async def slow_stop() -> None:
        stopping.set()
        await stopped.wait()

    monkeypatch.setattr(probe, "stop", slow_stop)
    benchmarked = Benchmark(tmp_path, FakeStore())
    updates: list[dict[str, Any]] = []
    task = asyncio.create_task(benchmarked.run(1, [], [CAMERA], updates.append))
    if outcome == "error":
        probe.faults.update({("open", model, "cpu"): ValueError("broken") for model in (LIGHT, STANDARD)})
    if outcome == "cancelled":
        probe.block_on = "measure"
        await probe.blocked.wait()
        task.cancel()
    await stopping.wait()
    assert {item["status"] for item in (*updates, benchmarked.snapshot())} == {"running"}
    stopped.set()
    while benchmarked.snapshot()["status"] == "running":
        await asyncio.sleep(0)
    assert task.done() and updates[-1] == benchmarked.snapshot() and updates[-1]["status"] == outcome
    assert Benchmark(tmp_path, FakeStore()).snapshot()["status"] == ("done" if outcome == "done" else "idle")
    await asyncio.gather(task, return_exceptions=True)


@pytest.mark.parametrize("following", ["benchmark.apply", "benchmark.start"])
async def test_a_command_sent_as_soon_as_a_test_is_done_is_accepted(tmp_path, probe, monkeypatch, following):
    async def slow_stop() -> None:
        await asyncio.sleep(0.05)

    monkeypatch.setattr(probe, "stop", slow_stop)
    benchmarked, platform = Benchmark(tmp_path, FakeStore()), on_model()
    described = platform.detection_info
    monkeypatch.setattr(platform, "benchmark", benchmarked.run)
    monkeypatch.setattr(platform, "detection_info", lambda: {**described(), "benchmark": benchmarked.snapshot()})
    sent: list[asyncio.Task[Any]] = []
    async with running_engine(platform, []) as (engine, _):

        def dashboard(event: dict[str, Any]) -> None:
            result = event["detection"]["benchmark"] if event["event"] == "state" else {}
            if result.get("status") == "done" and not sent:
                chosen = {"run_id": result["run_id"], "candidate_id": result["recommendations"]["speed"], "priority": "speed"}
                sent.append(asyncio.create_task(engine.request({"cmd": following, **(chosen if following == "benchmark.apply" else {"camera_count": 1})})))

        engine.add_sink(dashboard)
        await engine.request({"cmd": "benchmark.start", "camera_count": 1})
        await until(lambda: sent)
        await sent[0]
        if following == "benchmark.apply":
            assert engine.settings["model"] == LIGHT and engine.settings["inference"]


async def test_cancelling_while_the_result_is_saved_keeps_the_last_one(tmp_path, probe, monkeypatch):
    benchmarked = Benchmark(tmp_path, FakeStore())
    finished = await benchmarked.run(1, [], [CAMERA], lambda _: None)
    saved = (tmp_path / "benchmarks.json").read_bytes()
    writing, written, write = threading.Event(), threading.Event(), Path.write_text

    def slow_write(path: Path, text: str) -> int:
        writing.set()
        written.wait(10)
        return write(path, text)

    monkeypatch.setattr(Path, "write_text", slow_write)
    task = asyncio.create_task(benchmarked.run(2, [], [CAMERA], lambda _: None))
    await asyncio.to_thread(writing.wait, 10)
    assert benchmarked.snapshot()["status"] == "running"
    task.cancel()
    await asyncio.sleep(0.02)
    assert not task.done()
    written.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert benchmarked.snapshot() == {**finished, "status": "cancelled"}
    assert (tmp_path / "benchmarks.json").read_bytes() == saved


async def test_a_result_that_cannot_be_saved_is_still_reported(tmp_path, probe):
    (tmp_path / "benchmarks.tmp").mkdir()
    result = await Benchmark(tmp_path, FakeStore()).run(1, [], [CAMERA], lambda _: None)
    assert result["status"] == "done" and not (tmp_path / "benchmarks.json").exists()


async def test_cancelling_twice_still_kills_the_test_process(tmp_path, monkeypatch):
    started: list[ProbeProcess] = []
    joining = threading.Event()

    class Slow(ProbeProcess):
        def __init__(self, data_dir: Path) -> None:
            super().__init__(data_dir)
            started.append(self)
            join = self._process.join
            self._process.join = lambda timeout=None: (joining.set(), time.sleep(0.1), join(timeout))

    monkeypatch.setattr(benchmark, "ProbeProcess", Slow)
    benchmarked = Benchmark(tmp_path, FakeStore())
    task = asyncio.create_task(benchmarked.run(1, [], [CAMERA], lambda _: None))
    while not started:
        await asyncio.sleep(0.01)
    task.cancel()
    await asyncio.to_thread(joining.wait, 10)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    started[0]._process.join()
    assert not started[0]._process.is_alive() and benchmarked.snapshot()["status"] == "cancelled"


@pytest.mark.parametrize("fault", [ValueError("the driver is broken"), ProbeStopped("the driver is broken")])
async def test_the_processor_is_tested_when_looking_for_accelerators_fails(tmp_path, probe, fault):
    probe.faults["providers", "", ""] = fault
    result = await Benchmark(tmp_path, FakeStore()).run(1, [], [CAMERA], lambda _: None)
    assert result["status"] == "done"
    assert {item["config"]["provider"] for item in result["candidates"]} == {"cpu"}
    assert result["skipped"] == [{"model": model, "provider": "accelerator", "reason": "the driver is broken"} for model in (LIGHT, STANDARD)]


@pytest.mark.parametrize(
    ("board", "temperature", "flag", "expected"),
    [
        ("Raspberry Pi 5 Model B Rev 1.0", 83.2, None, True),
        ("Raspberry Pi 5 Model B Rev 1.0", 79.3, None, False),
        ("Raspberry Pi 5 Model B Rev 1.0", 60.0, True, True),
        ("", 90.0, None, False),
        ("", None, None, False),
    ],
)
async def test_a_hot_or_throttled_board_is_flagged_and_still_recommended(tmp_path, probe, monkeypatch, board, temperature, flag, expected):
    monkeypatch.setattr(benchmark, "_board", lambda: board)
    monkeypatch.setattr(benchmark, "condition", lambda: {"temperature_c": temperature, "throttled": flag})
    result = await Benchmark(tmp_path, FakeStore()).run(1, [], [CAMERA], lambda _: None)
    assert result["slowed"] is expected
    assert result["candidates"] and result["recommendations"]["speed"]


async def test_heat_is_watched_during_the_test(tmp_path, probe, monkeypatch):
    peak = iter([70.0, 85.0])
    seen = threading.Event()

    def condition() -> dict[str, Any]:
        reading = next(peak, 70.0)
        if reading == 85.0:
            seen.set()
        return {"temperature_c": reading, "throttled": None}

    call = probe.call

    async def slow(name: str, *arguments: Any) -> Any:
        while name == "measure" and not seen.is_set():
            await asyncio.sleep(0.001)
        return await call(name, *arguments)

    monkeypatch.setattr(benchmark, "_board", lambda: "Raspberry Pi 5")
    monkeypatch.setattr(benchmark, "CONDITION_INTERVAL_S", 0.001)
    monkeypatch.setattr(benchmark, "condition", condition)
    monkeypatch.setattr(probe, "call", slow)
    assert (await Benchmark(tmp_path, FakeStore()).run(1, [], [CAMERA], lambda _: None))["slowed"]


async def test_a_saved_result_is_dropped_when_it_no_longer_applies(tmp_path, probe, monkeypatch):
    await Benchmark(tmp_path, FakeStore(*MODELS)).run(1, [], [CAMERA], lambda _: None)
    assert Benchmark(tmp_path, FakeStore(*MODELS)).snapshot()["status"] == "done"
    assert Benchmark(tmp_path, FakeStore()).snapshot()["status"] == "idle"
    with monkeypatch.context() as patched:
        patched.setattr(benchmark, "TIMING_REVISION", benchmark.TIMING_REVISION + 1)
        assert Benchmark(tmp_path, FakeStore(*MODELS)).snapshot()["status"] == "idle"
    monkeypatch.setattr(benchmark, "_hardware", lambda: ["another computer"])
    assert Benchmark(tmp_path, FakeStore(*MODELS)).snapshot()["status"] == "idle"
    (tmp_path / "benchmarks.json").write_text("[]")
    assert Benchmark(tmp_path, FakeStore()).snapshot()["status"] == "idle"


class FakeSession:
    """A detector whose stages take a set time."""

    def __init__(self, data_dir: Path, model: str, config: dict[str, Any]) -> None:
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
    probe = Probe(tmp_path)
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
    assert sum(index for index, _ in session.runs) == 1 + 2 * benchmark.FULL_CHECKS


def test_a_very_slow_device_stops_after_one_full_check(tmp_path, monkeypatch):
    monkeypatch.setattr(benchmark, "DetectorSession", FakeSession)
    monkeypatch.setattr(benchmark, "MEASURE_LIMIT_S", 0.0)
    probe = Probe(tmp_path)
    probe.open(LIGHT, CPU)
    probe.measure(1, [benchmark._view(CAMERA)])
    assert [index for index, _ in probe._session.runs] == [0, 1, 0, 1] + [0] * benchmark.QUIET_CHECKS


def test_a_failing_worker_does_not_leave_the_others_running(tmp_path, monkeypatch):
    class Failing(FakeSession):
        def run_stage(self, index: int, rgb: np.ndarray) -> np.ndarray:
            output = super().run_stage(index, rgb)
            return output * np.nan if len(self.runs) > 5 else output

    monkeypatch.setattr(benchmark, "DetectorSession", Failing)
    monkeypatch.setattr(benchmark, "MEASURE_S", 0.0)
    probe = Probe(tmp_path)
    probe.open(LIGHT, CPU)
    with pytest.raises(ValueError, match="non-finite"):
        probe.measure(3, [benchmark._view(CAMERA)])


def test_heavy_profiles_share_their_validation_runs(tmp_path, monkeypatch):
    monkeypatch.setattr(benchmark, "DetectorSession", FakeSession)
    monkeypatch.setattr(benchmark, "validate", lambda model, profile, run: [run(stage, np.zeros((4, 4, 3), np.uint8)) for stage in (0, 1)])
    probe = Probe(tmp_path)
    probe.open(HEAVY, CPU)
    probe.validate("normal")
    probe.validate("fewer")
    assert [index for index, _ in probe._session.runs] == [0, 1]


async def test_the_real_process_answers_reports_errors_and_dies_when_stopped(tmp_path):
    process = ProbeProcess(tmp_path)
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
        await process.stop()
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
    (firmware / "get_throttled").unlink()
    (firmware / "get_throttled").mkdir()
    assert benchmark.throttled() is None


def test_the_saved_result_holds_plain_json(tmp_path, probe):
    asyncio.run(Benchmark(tmp_path, FakeStore()).run(2, [], [CAMERA], lambda _: None))
    saved = json.loads((tmp_path / "benchmarks.json").read_text())
    assert saved["result"]["camera_count"] == 2 and len(saved["result"]["candidates"][0]["rates"]) == 2
    assert saved["diagnostics"]["measurements"] and not {"measurements", "conditions"} & saved["result"].keys()
