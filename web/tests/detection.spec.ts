import { expect, test, type Page } from "@playwright/test";
import type { Benchmark } from "../src/types";
import { benchmark, camera, candidate, dashboard, detection, emit, engine, hub, monitor, sent, untested } from "./fixtures";

const inference = { provider: "cpu", threads: 4, workers: 1, profile: "normal" };
const withModel = (model: string, over: Record<string, unknown> = {}, settings = {}) =>
  engine({ settings: { ...engine().settings, model, ...settings }, ...over });
const tested = (over: Partial<Benchmark> = {}) => detection({ benchmark: benchmark(over) });
const heavyCandidate = candidate("hf", "heavy-3.3", [2], 2320, 2300, 11.2, { profile: "fewer" });
const installed = { ...detection().heavy, installed: true, required_bytes: 0 };

const card = (page: Page, name: string) => page.getByRole("group", { name: "Detection model" }).getByRole("button", { name: new RegExp(`^${name}`) });
const answer = (page: Page, state: Record<string, unknown>, req_id?: string) => emit(page, { event: "state", ...state, req_id });

test("a benchmark starts with the registered cameras, and changing the number only changes the test", async ({ page }) => {
  await dashboard(page, { engine: withModel("standard-3.3", { cameras: [camera(), camera({ id: "c2" }), camera({ id: "c3" })] }) }, "/settings/detection");
  await expect(card(page, "Standard")).toContainText("Speed unknown");
  await page.getByRole("button", { name: "Benchmark", exact: true }).click();
  await expect(page).toHaveURL(/#\/settings\/detection\/benchmark$/);
  const cameras = page.getByRole("combobox", { name: /Cameras to test/ });
  await expect(cameras).toHaveValue("3");
  await expect(page.getByRole("checkbox", { name: /Download and test Heavy/ })).not.toBeChecked();
  await cameras.selectOption("5");
  await page.getByRole("button", { name: "Run benchmark" }).click();
  expect(await sent(page, "benchmark.start")).toMatchObject({ camera_count: 5, include_heavy: false });
  expect(await sent(page, "camera.update")).toBeUndefined();
  expect(await sent(page, "settings.update")).toBeUndefined();
});

test("a hub without cameras tests one", async ({ page }) => {
  await dashboard(page, { engine: withModel("standard-3.3", { cameras: [], monitors: [] }) }, "/settings/detection/benchmark");
  await expect(page.getByRole("combobox", { name: /Cameras to test/ })).toHaveValue("1");
});

test("Heavy is only downloaded when it's ticked, and is included without asking once installed", async ({ page }) => {
  await dashboard(page, { engine: withModel("standard-3.3") }, "/settings/detection/benchmark");
  await page.getByRole("checkbox", { name: /Download and test Heavy/ }).check();
  await page.getByRole("button", { name: "Run benchmark" }).click();
  expect(await sent(page, "benchmark.start")).toMatchObject({ include_heavy: true });

  await dashboard(page, { engine: withModel("standard-3.3", { detection: detection({ heavy: installed }) }) }, "/settings/detection/benchmark");
  await expect(page.getByRole("checkbox")).toHaveCount(0);
  await page.getByRole("button", { name: "Run benchmark" }).click();
  expect(await sent(page, "benchmark.start")).toMatchObject({ include_heavy: true });
});

test("Heavy can't be downloaded when the hub says it's blocked", async ({ page }) => {
  const blocked = "Heavy needs 648 MB of free space and there is 200 MB";
  const state = withModel("standard-3.3", { detection: detection({ heavy: { ...detection().heavy, blocked } }) });
  await dashboard(page, { engine: state }, "/settings/detection");
  await expect(card(page, "Heavy")).toContainText("Unavailable");
  await card(page, "Heavy").click();
  await expect(page.getByText(blocked)).toBeVisible();
  await expect(page.getByRole("checkbox")).toBeDisabled();
  await expect(page.getByRole("checkbox")).not.toBeChecked();
  await page.getByRole("button", { name: "Run benchmark" }).click();
  expect(await sent(page, "benchmark.start")).toMatchObject({ include_heavy: false });
});

test("the Heavy card opens the setup with Heavy ticked and downloads nothing until it runs", async ({ page }) => {
  await dashboard(page, { engine: withModel("standard-3.3", { cameras: [camera(), camera({ id: "c2" })] }) }, "/settings/detection");
  await expect(card(page, "Heavy")).toContainText("~0.6");
  await card(page, "Heavy").click();
  await expect(page.getByRole("checkbox", { name: /Download and test Heavy/ })).toBeChecked();
  expect(await sent(page, "benchmark.start")).toBeUndefined();
  await page.getByRole("button", { name: "Run benchmark" }).click();
  expect(await sent(page, "benchmark.start")).toMatchObject({ camera_count: 2, include_heavy: true });

  await page.getByRole("button", { name: "Cancel" }).click();
  await page.getByRole("button", { name: "Benchmark", exact: true }).click();
  await expect(page.getByRole("checkbox", { name: /Download and test Heavy/ })).not.toBeChecked();
});

test("a hub that hasn't run a benchmark or added a camera estimates Heavy for one", async ({ page }) => {
  await dashboard(page, { engine: withModel("standard-3.3", { cameras: [], monitors: [] }) }, "/settings/detection");
  await expect(card(page, "Heavy")).toContainText("~1.1");
  await expect(page.getByText(/^Tested with/)).toHaveCount(0);
});

test("a run shows its progress, can be cancelled, and leaves the current model alone", async ({ page }) => {
  await dashboard(page, { engine: withModel("standard") }, "/settings/detection/benchmark");
  await answer(page, withModel("standard", { detection: detection({ benchmark: untested({ status: "downloading", run_id: "run7", camera_count: 1, progress: 0.25 }) }) }));
  const progress = page.getByRole("progressbar", { name: "Benchmark progress" });
  await expect(progress).toHaveAttribute("aria-valuenow", "25");
  await expect(page.getByRole("listitem").filter({ hasText: "Download Heavy" })).toHaveAttribute("aria-current", "step");
  await answer(page, withModel("standard", { detection: detection({ benchmark: untested({ status: "running", run_id: "run7", camera_count: 1, progress: 0.6 }) }) }));
  await expect(progress).toHaveAttribute("aria-valuenow", "60");
  await expect(page.getByRole("listitem").filter({ hasText: "Time each model" })).toHaveAttribute("aria-current", "step");
  await page.getByRole("button", { name: "Cancel" }).press("Enter");
  expect(await sent(page, "benchmark.cancel")).toMatchObject({ run_id: "run7" });
  await answer(page, withModel("standard", { detection: detection({ benchmark: untested({ status: "cancelled", run_id: "run7", camera_count: 1 }) }) }));
  await expect(page.getByText("Benchmark cancelled.")).toBeVisible();
  await expect(page.getByText("Showing your last completed test.")).toHaveCount(0);
  await expect(page).toHaveURL(/#\/settings\/detection$/);
  await expect(page.getByRole("heading", { name: "Detection model" })).toBeFocused();
  await expect(page.getByRole("radio", { name: "Standard 3.2" })).toBeChecked();
  expect(await sent(page, "settings.update")).toBeUndefined();
});

test("a failed run says why", async ({ page }) => {
  await dashboard(page, { engine: withModel("standard-3.3", { detection: detection({ benchmark: untested({ status: "error", error: "a print is running" }) }) }) }, "/settings/detection");
  await expect(page.getByRole("status").filter({ hasText: "a print is running" })).toBeVisible();
});

for (const [status, message] of [["cancelled", "Benchmark cancelled."], ["error", "The benchmark stopped. a monitor started"]] as const) {
  test(`a run that ends as ${status} keeps the last completed test`, async ({ page }) => {
    await dashboard(page, { engine: withModel("standard-3.3", { detection: tested({ status, error: status === "error" ? "a monitor started" : null }) }, { inference }) }, "/settings/detection");
    await expect(page.getByText(`${message} Showing your last completed test.`)).toBeVisible();
    await expect(page.getByText(/Benchmark complete/)).toHaveCount(0);
    await card(page, "Light").click();
    await page.getByRole("button", { name: "Use Light" }).click();
    expect(await sent(page, "benchmark.apply")).toMatchObject({ run_id: "run1", candidate_id: "l4" });
  });
}

test("changing a camera hides the results it made out of date", async ({ page }) => {
  const settings = { inference };
  await dashboard(page, { engine: withModel("standard-3.3", { detection: tested() }, settings) }, "/settings/detection");
  await page.getByRole("radio", { name: "Faster checks" }).check();
  await expect(card(page, "Light")).toContainText("30.0");
  await answer(page, withModel("standard-3.3", { detection: tested({ stale: true, slowed: true }) }, settings));
  await expect(page.getByText("Your cameras have changed. Run the benchmark again.")).toBeVisible();
  await expect(page.getByText(/Heat or low power/)).toHaveCount(0);
  await expect(card(page, "Light")).toContainText("Speed unknown");
  await expect(card(page, "Standard")).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByText("Compare results")).toHaveCount(0);
  await expect(page.getByRole("region", { name: "On this hub", exact: true })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "In use", exact: true })).toBeDisabled();
});

test("a hub that ran hot warns about it and still offers the results", async ({ page }) => {
  await dashboard(page, { engine: withModel("light-3.3", { detection: tested({ slowed: true }) }) }, "/settings/detection");
  await expect(page.getByText("Heat or low power may have slowed the test. Check the power supply and let the hub cool before trying again.")).toBeVisible();
  expect(await sent(page, "benchmark.apply")).toBeUndefined();
  await page.getByRole("button", { name: "Show Standard" }).click();
  await page.getByRole("button", { name: "Use recommendation" }).click();
  expect(await sent(page, "benchmark.apply")).toMatchObject({ candidate_id: "s4" });
});

test("a model that couldn't run says which device it failed on", async ({ page }) => {
  const skipped = [
    { model: "light-3.3" as const, provider: "accelerator", reason: "no driver" },
    { model: "standard-3.3" as const, provider: "CUDAExecutionProvider:GPU:10de:2684", reason: "wrong answers" },
    { model: "heavy-3.3" as const, reason: "not enough memory" },
  ];
  await dashboard(page, { engine: withModel("standard-3.3", { detection: tested({ skipped }) }) }, "/settings/detection");
  await page.getByText("Compare results").click();
  await expect(page.getByRole("list", { name: "Not tested" }).getByRole("listitem")).toHaveText(["Light · GPU or NPU · no driver", "Standard · CUDA GPU · wrong answers", "Heavy · not enough memory"]);
});

for (const target of ["Light", "Standard"]) {
  test(`switching from Heavy with fewer checks to ${target} works without results`, async ({ page }) => {
    const heavy = withModel("heavy-3.3", { detection: detection({ heavy: installed }) }, { inference: heavyCandidate.config });
    await dashboard(page, { engine: heavy }, "/settings/detection");
    await expect(card(page, "Heavy")).toContainText("78.5%");
    await card(page, target).click();
    await page.getByRole("button", { name: `Use ${target}` }).click();
    await expect(page.getByRole("button", { name: "Switching…" })).toBeDisabled();
    await answer(page, heavy);
    await expect(page.getByRole("region", { name: `${target} sensitivity` })).toBeVisible();
    await expect.poll(() => sent(page, "settings.update")).toMatchObject({ patch: { model: target === "Light" ? "light-3.3" : "standard-3.3" } });
  });
}

test("the model in use is shown with the hardware it's running on, not the one that was saved", async ({ page }) => {
  await dashboard(page, { engine: withModel("standard-3.3", { stats: { inference_device: "ONNX CPU", infer_ms: 1, capacity_fps: 1 } }, { inference: { ...inference, provider: "coreml" } }) }, "/settings/detection");
  await expect(page.getByText("Standard · ONNX CPU", { exact: true })).toBeVisible();
});

test("an alert no second frame confirmed says the printer was left running", async ({ page }) => {
  const alert = { score: 0.9, action: "none", ts: 1, unconfirmed: true };
  await dashboard(page, { engine: withModel("standard-3.3", { monitors: [monitor({ alert })] }) }, "/monitors/m1");
  const left = "No second frame confirmed the fault. PrintGuard didn't pause or cancel the print.";
  await expect(page.getByText(`defect at 90%. ${left}`, { exact: true })).toBeVisible();
  await emit(page, { event: "alert", monitor_id: "m1", ...alert });
  await expect(page.getByRole("alert")).toHaveText(`Defect on Prusa, 90%. ${left}`);
});

test("a finished run suggests a model, and priorities switch without another run", async ({ page }) => {
  await dashboard(page, { engine: withModel("standard", { detection: detection({ benchmark: untested({ status: "running", run_id: "run1", camera_count: 1, progress: 0.9 }) }) }) }, "/settings/detection");
  await answer(page, withModel("standard", { detection: tested() }));
  await expect(page.getByText(/Benchmark complete\. Standard is recommended\. It caught 42\.6% more failures than Light/)).toBeVisible();
  await expect(card(page, "Standard")).toHaveAttribute("aria-pressed", "true");
  await expect(card(page, "Standard")).toContainText("Recommended");
  await expect(card(page, "Standard")).toContainText("12.7");

  await page.getByRole("radio", { name: "Faster checks" }).check();
  await expect(card(page, "Light")).toHaveAttribute("aria-pressed", "true");
  await expect(card(page, "Light")).toContainText("Recommended");
  await page.getByRole("button", { name: "Use recommendation" }).click();
  expect(await sent(page, "benchmark.apply")).toMatchObject({ run_id: "run1", candidate_id: "l4", priority: "speed" });
  expect(await sent(page, "benchmark.start")).toBeUndefined();
  expect(await sent(page, "settings.update")).toBeUndefined();

  const { req_id } = await sent(page, "benchmark.apply");
  await answer(page, withModel("light-3.3", { detection: tested() }, { inference, detection_priority: "speed" }), req_id);
  await expect(page.getByRole("button", { name: "In use" })).toBeDisabled();
});

test("keeping the current model puts the choice back without sending anything", async ({ page }) => {
  await dashboard(page, { engine: withModel("standard-3.3", { detection: tested() }, { inference }) }, "/settings/detection");
  await expect(page.getByRole("button", { name: "In use" })).toBeDisabled();
  await card(page, "Light").click();
  await expect(page.getByRole("button", { name: "Use Light" })).toBeEnabled();
  await page.getByRole("button", { name: "Keep current" }).click();
  await expect(card(page, "Standard")).toHaveAttribute("aria-pressed", "true");
  expect(await page.evaluate(() => (window as any).__sent)).toEqual([]);
});

test("results give each camera's rate, the slowest frame and the share checked twice", async ({ page }) => {
  const { candidates } = benchmark();
  const cameras = [camera(), camera({ id: "c2", name: "Garage" })];
  const results = tested({ camera_count: 3, candidates: candidates.map((c: any) => (c.id === "s4" ? { ...c, rates: [12, 8.5, 9] } : { ...c, rates: [c.rates[0], c.rates[0], c.rates[0]] })) });
  await dashboard(page, { engine: withModel("standard-3.3", { cameras, detection: results }, { inference }) }, "/settings/detection");
  await expect(card(page, "Standard")).toContainText("8.5");
  const onHub = page.getByRole("region", { name: "On this hub", exact: true }).first();
  await expect(onHub).toContainText("194 ms");
  await expect(onHub).toContainText("17.4%");
  await expect(onHub.getByRole("listitem")).toHaveText(["Workshop12.0 checks/s", "Garage8.5 checks/s", "Test camera 39.0 checks/s"]);

  await page.getByText("Compare results").click();
  await page.getByRole("combobox", { name: "Standard hardware" }).selectOption("s1");
  await expect(onHub).toContainText("414 ms");
  await page.getByRole("button", { name: "Use these settings" }).click();
  expect(await sent(page, "benchmark.apply")).toMatchObject({ candidate_id: "s1" });
});

test("Heavy's figures follow the profile the benchmark picked", async ({ page }) => {
  const results = detection({
    heavy: installed,
    benchmark: benchmark({ candidates: [...benchmark().candidates, heavyCandidate], recommendations: { speed: "l4", balanced: "s4", accuracy: "hf" } }),
  });
  await dashboard(page, { engine: withModel("standard-3.3", { detection: results }, { inference }) }, "/settings/detection");
  await page.getByRole("radio", { name: "Catch more failures" }).check();
  await expect(card(page, "Heavy")).toContainText("78.5%");
  await expect(card(page, "Heavy")).toContainText("3.7%");
  await expect(page.getByRole("region", { name: "On this hub", exact: true }).first()).toContainText("2.32 s");
});

test("a priority nothing fits says so", async ({ page }) => {
  await dashboard(page, { engine: withModel("standard-3.3", { detection: tested({ recommendations: { speed: "l4", balanced: null, accuracy: null } }) }, { inference }) }, "/settings/detection");
  await expect(page.getByText(/None of the models fit Balanced/)).toBeVisible();
  await expect(page.getByRole("button", { name: "Use recommendation" })).toHaveCount(0);
});

test("the model picker says the new models are built with DINOv3", async ({ page }) => {
  await dashboard(page, { engine: withModel("standard-3.3") }, "/settings/detection");
  await expect(page.getByText("Built with DINOv3.")).toBeVisible();
});

test("previous models stay available without a benchmark", async ({ page }) => {
  await dashboard(page, { engine: withModel("standard-3.3") }, "/settings/detection");
  await page.locator("summary", { hasText: "Previous models" }).click();
  await expect(page.getByRole("radio", { name: "Legacy" })).toHaveCount(0);
  await expect(page.getByRole("radio", { name: "Standard 3.2" })).toBeVisible();
  await page.getByRole("radio", { name: "Light 3.2" }).check();
  await page.getByRole("button", { name: "Use Light 3.2" }).click();
  await expect.poll(() => sent(page, "settings.update")).toMatchObject({ patch: { model: "light" } });
  await expect(page.getByRole("combobox", { name: "Runtime" })).toBeVisible();
});

test("sensitivity is kept for each monitor and model, with the recommended stop always marked", async ({ page }) => {
  const monitors = [monitor({ sensitivity_by_model: { "light-3.3": 1 } }), monitor({ id: "m2", name: "Ender" })];
  const { commands } = await hub(page, undefined, withModel("standard-3.3", { monitors }), "/settings/detection");
  const sensitivity = page.getByRole("region", { name: "Standard sensitivity" });
  const slider = sensitivity.getByRole("slider", { name: "Sensitivity" });
  await expect(slider).toHaveAttribute("aria-valuetext", "Balanced, recommended");
  await expect(sensitivity.getByRole("group", { name: "Sensitivity" }).getByRole("button")).toHaveText(["Quietest", "Quieter", "BalancedRecommended", "More sensitive", "Most sensitive"]);

  await sensitivity.getByRole("combobox", { name: "Monitor to adjust" }).selectOption({ label: "Ender" });
  await slider.press("ArrowRight");
  await expect(sensitivity.getByText("Compared with Balanced, Standard caught 4.5% more failures and flagged 127.3% more good prints. This setting flagged at least 5% of good prints.")).toBeVisible();
  await expect(sensitivity.getByRole("button", { name: /^Balanced/ })).toContainText("Recommended");
  const updates = () => commands.filter((c) => c.cmd === "monitor.update").map(({ id, patch }) => ({ id, patch }));
  await expect.poll(updates).toEqual([{ id: "m2", patch: { sensitivity_by_model: { "standard-3.3": 3 } } }]);

  await sensitivity.getByRole("combobox", { name: "Monitor to adjust" }).selectOption({ label: "Prusa" });
  await card(page, "Light").click();
  await expect(page.getByRole("region", { name: "Light sensitivity" }).getByRole("slider")).toHaveAttribute("aria-valuetext", "Quieter");
});

test("Tune shows the sensitivity stops for a new model and risk uses the effective threshold", async ({ page }) => {
  const watched = monitor({ threshold: 0.95, effective_threshold: 0.5, standard_vote: true });
  await dashboard(page, { engine: withModel("standard-3.3", { monitors: [watched] }), history: { m1: [{ ts: 1, score: 0.6 }] } }, "/monitors/m1");
  await expect(page.locator("main")).toContainText("50");
  await page.getByRole("tab", { name: "Tune" }).click();
  await expect(page.getByRole("slider", { name: "Alert threshold" })).toHaveCount(0);
  await expect(page.getByRole("switch", { name: "Two out of three" })).toHaveCount(0);
  await page.getByRole("button", { name: "Quietest" }).click();
  await expect.poll(() => sent(page, "monitor.update")).toMatchObject({ patch: { sensitivity_by_model: { "standard-3.3": 0 } } });
});

for (const width of [390, 1280]) {
  test(`setup and What's new share the benchmark flow at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 });
    await dashboard(page, { engine: withModel("standard-3.3", { cameras: [], monitors: [] }), dialog: "intro" });
    const intro = page.getByRole("dialog", { name: "How PrintGuard works" });
    while (!(await intro.getByRole("heading", { name: "Choose a detection model" }).isVisible())) await intro.getByRole("button", { name: "Next", exact: true }).click();
    await expect(intro.getByRole("combobox", { name: "Monitor to adjust" })).toContainText("Preview");
    await intro.getByRole("button", { name: "Benchmark", exact: true }).click();
    await intro.getByRole("button", { name: "Run benchmark" }).click();
    expect(await sent(page, "benchmark.start")).toMatchObject({ camera_count: 1, include_heavy: false });

    await page.evaluate(() => localStorage.setItem("pg.intro.seen", "1"));
    await dashboard(page, { phase: "booting", engine: null });
    await answer(page, withModel("standard", { version: "3.3.0", detection: tested() }, { whats_new_seen: "3.2.0" }));
    const news = page.getByRole("dialog", { name: "What's new" });
    await expect(news.getByRole("heading", { name: "Choose a detection model" })).toBeVisible();
    await expect(news.getByText(/I removed Legacy/)).toContainText("Light 3.2 with the same threshold, consecutive count and runtime");
    await expect(news.getByText("Two out of three")).toHaveCount(0);
    await news.getByRole("button", { name: /Show Standard/ }).click();
    await news.getByRole("button", { name: "Use recommendation" }).click();
    expect(await sent(page, "benchmark.apply")).toMatchObject({ candidate_id: "s4", priority: "balanced" });
    const { scrollWidth, clientWidth } = await news.locator(".page-swap").evaluate(({ scrollWidth, clientWidth }) => ({ scrollWidth, clientWidth }));
    expect(scrollWidth).toBeLessThanOrEqual(clientWidth);
  });
}

test("a phone fits the page and its sensitivity stops are easy to tap", async ({ browser }) => {
  const context = await browser.newContext({ viewport: { width: 360, height: 740 }, hasTouch: true });
  const page = await context.newPage();
  await dashboard(page, { engine: withModel("standard-3.3", { detection: tested() }, { inference }) }, "/settings/detection");
  const detail = page.getByRole("region", { name: "Detection", exact: true });
  const { scrollWidth, clientWidth } = await detail.evaluate((node) => ({ scrollWidth: node.scrollWidth, clientWidth: node.clientWidth }));
  expect(scrollWidth).toBeLessThanOrEqual(clientWidth);
  for (const stop of await page.getByRole("group", { name: "Sensitivity" }).getByRole("button").all()) {
    expect((await stop.boundingBox())!.height).toBeGreaterThanOrEqual(36);
    await stop.tap();
    await expect(stop).toHaveAttribute("aria-pressed", "true");
  }
  await context.close();
});

test("no model comparison counts prints out of a total", async ({ page }) => {
  await dashboard(page, { engine: withModel("standard-3.3", { detection: tested() }, { inference }) }, "/settings/detection");
  await page.getByText("Compare results").click();
  const text = await page.locator("main").innerText();
  expect(text).not.toMatch(/\d+ (?:out )?of \d+/);
  expect(text).not.toMatch(/Obico|[—→←↗]/);
});
