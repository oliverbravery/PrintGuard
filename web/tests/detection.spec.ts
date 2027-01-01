import { expect, test, type Page } from "@playwright/test";
import type { ModelId } from "../src/models";
import type { Benchmark, Detection, ModelInstall } from "../src/types";
import { ALL_MODELS, benchmark, camera, candidate, dashboard, detection, downloads, emit, engine, hub, monitor, printer, sent, untested, WITHOUT_HEAVY } from "./fixtures";

const inference = { provider: "cpu", threads: 4, workers: 1, profile: "normal" };
const withModel = (model: ModelId, { detection: described = detection(), ...over }: { detection?: Detection; [key: string]: unknown } = {}, settings = {}) =>
  engine({ settings: { ...engine().settings, model, ...settings }, detection: { ...described, loaded: described.loaded && model }, ...over });
const tested = (over: Partial<Benchmark> = {}) => detection({ benchmark: benchmark(over) });
const heavyCandidate = candidate("hf", "heavy-3.3", [2], 2320, 2300, 11.2, { profile: "fewer" });
const everyModel = downloads(ALL_MODELS);
const install = (over: Partial<ModelInstall> = {}): ModelInstall => ({ model: "light-3.3", run_id: "get1", status: "downloading", progress: 0.4, error: null, ...over });
const empty = (over: Partial<Detection> = {}, model: ModelId = "standard-3.3") =>
  withModel(model, { detection: detection({ downloads: downloads([]), loaded: null, ...over }), stats: { inference_device: "", infer_ms: 0, capacity_fps: 0 } });
const missingBanner = (page: Page) => page.getByRole("status").filter({ hasText: "No detection model is running" });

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
  expect(await sent(page, "benchmark.start")).toMatchObject({ camera_count: 5, install: [] });
  expect(await sent(page, "camera.update")).toBeUndefined();
  expect(await sent(page, "settings.update")).toBeUndefined();
});

test("a benchmark never offers more cameras than the hub accepts", async ({ page }) => {
  const cameras = Array.from({ length: 65 }, (_, index) => camera({ id: `c${index}` }));
  await dashboard(page, { engine: withModel("standard-3.3", { cameras }) }, "/settings/detection/benchmark");
  const choice = page.getByRole("combobox", { name: /Cameras to test/ });
  await expect(choice).toHaveValue("64");
  await expect(choice.getByRole("option")).toHaveCount(64);
  await page.getByRole("button", { name: "Run benchmark" }).click();
  expect(await sent(page, "benchmark.start")).toMatchObject({ camera_count: 64 });
  await dashboard(page, { engine: withModel("standard-3.3", { detection: detection({ benchmark_cameras_max: 4 }) }) }, "/settings/detection/benchmark");
  await expect(choice.getByRole("option")).toHaveCount(4);
});

test("a hub without cameras tests one", async ({ page }) => {
  await dashboard(page, { engine: withModel("standard-3.3", { cameras: [], monitors: [] }) }, "/settings/detection/benchmark");
  await expect(page.getByRole("combobox", { name: /Cameras to test/ })).toHaveValue("1");
});

test("missing models are only downloaded for a benchmark when they're ticked, and installed ones are tested without asking", async ({ page }) => {
  await dashboard(page, { engine: empty() }, "/settings/detection/benchmark");
  for (const model of ["Light", "Standard", "Heavy"]) await expect(page.getByRole("checkbox", { name: new RegExp(`Download and test ${model}`) })).not.toBeChecked();
  await expect(page.getByText("40 MB", { exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Run benchmark" })).toBeDisabled();
  await page.getByRole("checkbox", { name: /Download and test Light/ }).check();
  await page.getByRole("button", { name: "Run benchmark" }).click();
  expect(await sent(page, "benchmark.start")).toMatchObject({ install: ["light-3.3"] });
  expect(await sent(page, "models.install")).toBeUndefined();

  await dashboard(page, { engine: withModel("standard-3.3", { detection: detection({ downloads: everyModel }) }) }, "/settings/detection/benchmark");
  await expect(page.getByRole("checkbox")).toHaveCount(0);
  await expect(page.getByText("Light, Standard, Heavy")).toBeVisible();
  await page.getByRole("button", { name: "Run benchmark" }).click();
  expect(await sent(page, "benchmark.start")).toMatchObject({ install: [] });
});

test("Heavy can only be ticked for a benchmark that includes Standard", async ({ page }) => {
  await dashboard(page, { engine: empty() }, "/settings/detection/benchmark");
  const heavy = page.getByRole("checkbox", { name: /Download and test Heavy/ });
  const standard = page.getByRole("checkbox", { name: /Download and test Standard/ });
  await expect(heavy).toBeDisabled();
  await expect(page.getByText(/Heavy's test needs Standard's timings/)).toBeVisible();
  await standard.check();
  await heavy.check();
  await standard.uncheck();
  await expect(heavy).not.toBeChecked();
  await expect(page.getByRole("button", { name: "Run benchmark" })).toBeDisabled();
  await standard.check();
  await page.getByRole("button", { name: "Run benchmark" }).click();
  expect(await sent(page, "benchmark.start")).toMatchObject({ install: ["standard-3.3", "heavy-3.3"] });
});

test("a benchmark shows what the ticked models download together and won't start without the space", async ({ page }) => {
  await dashboard(page, { engine: empty() }, "/settings/detection/benchmark");
  await expect(page.getByText("71 MB", { exact: true })).toBeVisible();
  await expect(page.getByText("310 MB", { exact: true })).toBeVisible();
  await expect(page.getByText(/^Total download/)).toHaveCount(0);
  await page.getByRole("checkbox", { name: /Download and test Standard/ }).check();
  await expect(page.getByText("Total download: 71 MB")).toBeVisible();
  await page.getByRole("checkbox", { name: /Download and test Heavy/ }).check();
  await expect(page.getByText("Total download: 381 MB")).toBeVisible();
  await expect(page.getByRole("button", { name: "Run benchmark" })).toBeEnabled();

  const free = { free_bytes: 430_000_000 };
  await answer(page, empty({ downloads: downloads([], { "light-3.3": free, "standard-3.3": free, "heavy-3.3": free }) }));
  await expect(page.getByText("Free up space on the hub or choose fewer models.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Run benchmark" })).toBeDisabled();
  await page.getByRole("checkbox", { name: /Download and test Heavy/ }).uncheck();
  await expect(page.getByRole("button", { name: "Run benchmark" })).toBeEnabled();
});

test("a hub with only Heavy lists it and asks for Standard before testing", async ({ page }) => {
  await dashboard(page, { engine: empty({ downloads: downloads(["heavy-3.3"]) }) }, "/settings/detection/benchmark");
  await expect(page.getByText("Installed models")).toBeVisible();
  await expect(page.getByText(/You haven't downloaded/)).toHaveCount(0);
  await expect(page.getByText(/Heavy's test needs Standard's timings/)).toBeVisible();
  await expect(page.getByRole("button", { name: "Run benchmark" })).toBeDisabled();
  await page.getByRole("checkbox", { name: /Download and test Standard/ }).check();
  await expect(page.getByRole("button", { name: "Run benchmark" })).toBeEnabled();
});

test("a model can't be downloaded when the hub says it's blocked", async ({ page }) => {
  const blocked = "This model needs 421 MB of free space. You have 200 MB";
  const state = withModel("standard-3.3", { detection: detection({ downloads: downloads(WITHOUT_HEAVY, { "heavy-3.3": { blocked } }) }) });
  await dashboard(page, { engine: state }, "/settings/detection");
  await expect(card(page, "Heavy")).toContainText("Unavailable");
  await card(page, "Heavy").click();
  await expect(page.getByText(blocked)).toBeVisible();
  await expect(page.getByRole("button", { name: /^Download/ })).toBeDisabled();
  await page.getByRole("button", { name: "Benchmark", exact: true }).click();
  await expect(page.getByRole("checkbox")).toBeDisabled();
  await page.getByRole("button", { name: "Run benchmark" }).click();
  expect(await sent(page, "benchmark.start")).toMatchObject({ install: [] });
});

const recheck = (page: Page) => page.getByRole("button", { name: "Check free space again" });

test("checking free space again unblocks a download without starting it", async ({ page }) => {
  const blocked = "This model needs 107 MB of free space. You have 50 MB";
  await dashboard(page, { engine: empty({ downloads: downloads([], { "light-3.3": { blocked } }) }, "light-3.3") }, "/settings/detection");
  await recheck(page).click();
  await expect(recheck(page)).toBeDisabled();
  const { req_id, ...command } = await sent(page, "models.rescan");
  expect(command).toEqual({ cmd: "models.rescan" });
  await answer(page, empty({}, "light-3.3"), req_id);
  await expect(recheck(page)).toHaveCount(0);
  await expect(page.getByRole("button", { name: /^Download/ })).toBeEnabled();
  expect(await sent(page, "models.install")).toBeUndefined();
});

test("checking free space again unblocks a benchmark, for one model or the total", async ({ page }) => {
  const short = (over: Partial<Detection["downloads"][ModelId]>) => empty({ downloads: downloads([], { "light-3.3": over, "standard-3.3": over, "heavy-3.3": over }) });
  await dashboard(page, { engine: short({ blocked: "This model needs more space" }) }, "/settings/detection/benchmark");
  await expect(recheck(page)).toHaveCount(1);
  await recheck(page).click();
  await expect(recheck(page)).toBeDisabled();
  await answer(page, empty(), (await sent(page, "models.rescan")).req_id);
  await expect(recheck(page)).toHaveCount(0);

  await page.getByRole("checkbox", { name: /Download and test Standard/ }).check();
  await page.getByRole("checkbox", { name: /Download and test Heavy/ }).check();
  await answer(page, short({ free_bytes: 430_000_000 }));
  await expect(page.getByRole("button", { name: "Run benchmark" })).toBeDisabled();
  await expect(recheck(page)).toBeEnabled();
  await answer(page, empty({ install: install() }));
  await expect(recheck(page)).toHaveCount(0);
  await answer(page, empty({ install: install(), downloads: short({ free_bytes: 430_000_000 }).detection.downloads }));
  await expect(recheck(page)).toBeDisabled();
  await answer(page, empty());
  await expect(recheck(page)).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Run benchmark" })).toBeEnabled();
  expect(await sent(page, "benchmark.start")).toBeUndefined();
});

test("nothing is downloaded or used until the user downloads a model and then uses it", async ({ page }) => {
  await dashboard(page, { engine: empty() }, "/settings/detection");
  await expect(page.getByText("No model is running")).toBeVisible();
  await card(page, "Light").click();
  await expect(card(page, "Light")).toContainText("Not downloaded");
  const use = page.getByRole("button", { name: "Use Light" });
  await expect(use).toBeDisabled();
  await expect(page.getByRole("link", { name: "Model licences" })).toHaveAttribute("href", /models\/LICENSE\.md$/);
  expect(await page.evaluate(() => (window as any).__sent)).toEqual([]);
  await page.getByRole("button", { name: "Download (40 MB)" }).click();
  const { req_id, ...command } = await sent(page, "models.install");
  expect(command).toEqual({ cmd: "models.install", model: "light-3.3" });

  await answer(page, empty({ install: install() }), req_id);
  await expect(page.getByRole("progressbar", { name: "Light download" })).toHaveAttribute("aria-valuenow", "40");
  await expect(use).toBeDisabled();
  await answer(page, empty({ install: install({ status: "done", progress: 1 }), downloads: downloads(["light-3.3"]) }));
  expect(await sent(page, "settings.update")).toBeUndefined();
  await use.click();
  await expect.poll(() => sent(page, "settings.update")).toMatchObject({ patch: { model: "light-3.3" } });
});

test("focus moves to Use when a download started from the keyboard finishes", async ({ page }) => {
  await dashboard(page, { engine: empty({}, "light-3.3") }, "/settings/detection");
  await page.getByRole("button", { name: "Download (40 MB)" }).press("Enter");
  await answer(page, empty({ install: install() }, "light-3.3"), (await sent(page, "models.install")).req_id);
  await expect(page.getByRole("button", { name: "Cancel" })).toBeFocused();
  await answer(page, empty({ install: install({ status: "done", progress: 1 }), downloads: downloads(["light-3.3"]) }, "light-3.3"));
  await expect(page.getByRole("button", { name: "Use Light" })).toBeFocused();
});

test("a finished download keeps focus nearby when there's nothing to press, and leaves it alone elsewhere", async ({ page }) => {
  const light = (status: ModelInstall["status"]) => withModel("standard-3.3", { detection: detection({ install: install({ status }) }) });
  await dashboard(page, { engine: light("downloading") }, "/settings/detection");
  await page.getByRole("button", { name: "Cancel" }).focus();
  await answer(page, light("done"));
  await expect(page.getByRole("group", { name: "Model", exact: true })).toBeFocused();

  await answer(page, light("downloading"));
  await card(page, "Standard").focus();
  await answer(page, light("done"));
  await expect(page.getByRole("progressbar")).toHaveCount(0);
  await expect(card(page, "Standard")).toBeFocused();
});

test("a model that's already selected can be put to use once it's downloaded", async ({ page }) => {
  await dashboard(page, { engine: empty({ downloads: downloads(["standard-3.3"]) }) }, "/settings/detection");
  await expect(card(page, "Standard")).toHaveAttribute("aria-pressed", "true");
  await page.getByRole("button", { name: "Use Standard" }).click();
  await expect.poll(() => sent(page, "settings.update")).toMatchObject({ patch: { model: "standard-3.3" } });
});

test("a download can be cancelled and carried on, and says why it failed", async ({ page }) => {
  await dashboard(page, { engine: empty({ install: install() }, "light-3.3") }, "/settings/detection");
  await page.getByRole("button", { name: "Cancel" }).press("Enter");
  const { req_id, ...command } = await sent(page, "models.cancel");
  expect(command).toEqual({ cmd: "models.cancel", run_id: "get1" });
  const partly = downloads([], { "light-3.3": { resumable: true, download_bytes: 24_000_000 } });
  await answer(page, empty({ install: install({ status: "cancelled" }), downloads: partly }, "light-3.3"), req_id);
  await expect(page.getByText(/^Download cancelled/)).toBeVisible();
  await expect(page.getByRole("button", { name: "Resume download (24 MB left)" })).toBeFocused();
  await answer(page, empty({ install: install({ status: "error", error: "PrintGuard couldn't verify the file. Download it again." }) }, "light-3.3"));
  await expect(page.getByText("Download failed. PrintGuard couldn't verify the file. Download it again.")).toBeVisible();
  await page.getByRole("button", { name: "Download (40 MB)" }).click();
  expect(await sent(page, "models.install")).toMatchObject({ model: "light-3.3" });
});

test("a benchmark waits for a model download to finish", async ({ page }) => {
  await dashboard(page, { engine: withModel("standard-3.3", { detection: detection({ install: install({ model: "heavy-3.3" }) }) }) }, "/settings/detection/benchmark");
  await expect(page.getByRole("button", { name: "Run benchmark" })).toBeDisabled();
  await expect(page.getByText(/A model is downloading/)).toBeVisible();
});

test("a previous model can be downloaded and used", async ({ page }) => {
  await dashboard(page, { engine: empty({}, "light") }, "/settings/detection");
  await expect(page.getByRole("radio", { name: "Light 3.2" })).toBeChecked();
  await page.getByRole("button", { name: "Download (20 MB)" }).click();
  expect(await sent(page, "models.install")).toMatchObject({ model: "light" });
  await answer(page, empty({ downloads: downloads(["light"]) }, "light"));
  await page.getByRole("button", { name: "Use Light 3.2" }).click();
  await expect.poll(() => sent(page, "settings.update")).toMatchObject({ patch: { model: "light" } });
});

for (const width of [390, 1280]) {
  test(`every page warns while no model is running, and links to the picker, at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 });
    const idle = { ...empty(), monitors: [monitor({ detecting: false, wants_detection: true, watching: false })] };
    await dashboard(page, { engine: idle }, "/monitors/m1");
    await expect(missingBanner(page)).toBeVisible();
    await expect(page.getByText("no model", { exact: true }).last()).toBeVisible();
    await expect(page.getByText("To start checking this print, choose a model under Detection in Settings.")).toBeVisible();
    await page.getByRole("link", { name: "Choose a model" }).click();
    await expect(page).toHaveURL(/#\/settings\/detection$/);
    await expect(missingBanner(page)).toBeVisible();
    await answer(page, withModel("standard-3.3"));
    await expect(missingBanner(page)).toHaveCount(0);
  });
}

test("a monitor can be stopped but not started while no model is running", async ({ page }) => {
  const watched = (over = {}) => ({ ...empty(), monitors: [monitor({ detecting: false, wants_detection: true, watching: false, ...over })] });
  await dashboard(page, { engine: watched() }, "/monitors/m1");
  await page.getByRole("button", { name: "Stop detection" }).click();
  expect(await sent(page, "monitor.update")).toMatchObject({ patch: { override: false } });
  await answer(page, watched({ override: false, wants_detection: false }), (await sent(page, "monitor.update")).req_id);
  await expect(page.getByRole("button", { name: "Start detection" })).toBeDisabled();
});

test("an idle printer isn't offered Stop while no model is running", async ({ page }) => {
  const idle = printer({ device_state: { ...printer().device_state, status: "idle" } });
  await dashboard(page, { engine: { ...empty(), printers: [idle], monitors: [monitor({ printer_id: "p1", detecting: false, wants_detection: false, watching: false })] } }, "/monitors/m1");
  await expect(page.getByRole("button", { name: "Start detection" })).toBeDisabled();
  await expect(page.getByRole("button", { name: "Stop detection" })).toHaveCount(0);
});

test("the setup checklist asks for a model until one is running", async ({ page }) => {
  await dashboard(page, { engine: { ...empty(), monitors: [] } });
  await page.getByRole("button", { name: "Open Choose a detection model" }).click();
  await expect(page).toHaveURL(/#\/settings\/detection$/);
});

test("a hub that hasn't run a benchmark or added a camera estimates Heavy for one", async ({ page }) => {
  await dashboard(page, { engine: withModel("standard-3.3", { cameras: [], monitors: [] }) }, "/settings/detection");
  await expect(card(page, "Heavy")).toContainText("~1.1");
  await expect(page.getByText(/^Tested with/)).toHaveCount(0);
});

test("a run shows its progress, can be cancelled, and leaves the current model alone", async ({ page }) => {
  await dashboard(page, { engine: withModel("standard") }, "/settings/detection/benchmark");
  for (const [downloading, name, progress] of [["standard-3.3", "Standard", 0.9], ["heavy-3.3", "Heavy", 0.25]] as const) {
    await answer(page, withModel("standard", { detection: detection({ benchmark: untested({ status: "downloading", downloading, run_id: "run7", camera_count: 1, progress }) }) }));
    await expect(page.getByRole("heading", { name: `Downloading ${name}` })).toBeVisible();
    await expect(page.getByRole("progressbar", { name: `${name} download` })).toHaveAttribute("aria-valuenow", String(progress * 100));
  }
  const progress = page.getByRole("progressbar", { name: "Benchmark progress" });
  await expect(page.getByRole("listitem").filter({ hasText: "Download models" })).toHaveAttribute("aria-current", "step");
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
  await dashboard(page, { engine: withModel("standard-3.3", { detection: detection({ benchmark: untested({ status: "error", error: "The disk filled up." }) }) }) }, "/settings/detection");
  await expect(page.getByRole("status").filter({ hasText: "The disk filled up" })).toHaveText("The benchmark stopped. The disk filled up.");
});

for (const [name, over] of [["no earlier results", { candidates: [], recommendations: untested().recommendations }], ["earlier results", {}], ["out of date results", { stale: true }]] satisfies [string, Partial<Benchmark>][]) {
  test(`a run that couldn't test any model says why with ${name}`, async ({ page }) => {
    const failed = tested({ status: "error", error: "None of the models ran", skipped: [{ model: "light-3.3", provider: "cpu", reason: "needs 150 MB" }], ...over });
    await dashboard(page, { engine: withModel("standard-3.3", { detection: failed }, { inference }) }, "/settings/detection");
    await expect(page.getByText(/The benchmark stopped\. None of the models ran/)).toBeVisible();
    await expect(page.getByRole("list", { name: "Not tested" }).getByRole("listitem")).toHaveText(["Light · CPU · needs 150 MB"]);
  });
}

for (const [status, message] of [["cancelled", "Benchmark cancelled."], ["error", "The benchmark stopped. Free up space on the hub or choose fewer models."]] as const) {
  test(`a run that ends as ${status} keeps the last completed test`, async ({ page }) => {
    await dashboard(page, { engine: withModel("standard-3.3", { detection: tested({ status, error: status === "error" ? "Free up space on the hub or choose fewer models" : null }) }, { inference }) }, "/settings/detection");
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
  await expect(page.getByRole("list", { name: "Not tested" }).getByRole("listitem")).toHaveText(["Light · GPU or NPU · no driver", "Standard · CUDA GPU · wrong answers", "Heavy · not enough memory"]);
});

for (const target of ["Light", "Standard"]) {
  test(`switching from Heavy with fewer checks to ${target} works without results`, async ({ page }) => {
    const heavy = withModel("heavy-3.3", { detection: detection({ downloads: everyModel }) }, { inference: heavyCandidate.config });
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

test("History says when no second frame confirmed an alert and keeps its thumbnails aligned", async ({ page }) => {
  await dashboard(page, {}, "/monitors/m1/history");
  const snap = { id: "s1", ts: 1_700_000_000, score: 0.9, action: "none", unconfirmed: true };
  await emit(page, { event: "history", monitor_id: "m1", now: 1_700_000_040, buckets: [], snaps: [snap, { ...snap, id: "s2", action: "pause", unconfirmed: undefined }], alerts: [], stats: {} });
  const left = "40s ago. No second frame confirmed the fault. PrintGuard didn't pause or cancel the print.";
  const unconfirmed = page.getByRole("button", { name: `Snapshot at 90% risk, ${left}`, exact: true });
  await expect(unconfirmed).toContainText(left);
  const paused = page.getByRole("button", { name: "Snapshot at 90% risk, 40s ago, print paused", exact: true });
  const expectAligned = async () => {
    const [long, short] = await Promise.all([unconfirmed, paused].map(async (thumb) => ({
      picture: (await thumb.locator("div").first().boundingBox())!,
      text: (await thumb.locator("div + span").boundingBox())!,
    })));
    for (const { picture } of [long, short]) expect(picture.width / picture.height).toBeCloseTo(16 / 9, 1);
    expect(long.picture.y).toBe(short.picture.y);
    expect(long.text.y).toBe(short.text.y);
  };
  await expectAligned();

  const picture = (width: number, height: number) => `data:image/svg+xml,${encodeURIComponent(`<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}"/>`)}`;
  await page.evaluate((snapshotCache) => (window as any).__pg.setState({ snapshotCache }), { s1: picture(512, 512), s2: picture(1920, 1080) });
  const pictures = page.getByRole("button", { name: /^Snapshot at/ }).locator("img");
  await expect(pictures).toHaveCount(2);
  expect(await pictures.evaluateAll((images) => Promise.all(images.map(async (image) => {
    await (image as HTMLImageElement).decode();
    return (image as HTMLImageElement).naturalWidth;
  })))).toEqual([512, 1920]);
  await expectAligned();

  await unconfirmed.click();
  const enlarged = page.getByRole("dialog");
  await expect(enlarged).toContainText(`90% · ${left}`);
  const full = (await enlarged.locator("img").boundingBox())!;
  expect(full.width / full.height).toBeCloseTo(1, 1);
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
    downloads: everyModel,
    benchmark: benchmark({ candidates: [...benchmark().candidates, heavyCandidate], recommendations: { speed: "l4", balanced: "s4", accuracy: "hf" } }),
  });
  await dashboard(page, { engine: withModel("standard-3.3", { detection: results }, { inference }) }, "/settings/detection");
  await page.getByRole("radio", { name: "Catch more failures" }).check();
  await expect(card(page, "Heavy")).toContainText("78.5%");
  await expect(card(page, "Heavy")).toContainText("3.7%");
  await expect(page.getByRole("region", { name: "On this hub", exact: true }).first()).toContainText("2.32 s");
});

const heavyNormal = candidate("hn", "heavy-3.3", [1.3], 2500, 2400, 22.6);
const heavyProfiles = (recommendations = { speed: "l4", balanced: "s4", accuracy: "hf" }) =>
  detection({ downloads: everyModel, benchmark: benchmark({ candidates: [...benchmark().candidates, heavyCandidate, heavyNormal], recommendations }) });
const onHub = (page: Page) => page.getByRole("region", { name: "On this hub", exact: true }).first();

test("the profile in use is the one shown, until another is previewed", async ({ page }) => {
  await dashboard(page, { engine: withModel("heavy-3.3", { detection: heavyProfiles() }, { inference: heavyNormal.config, detection_priority: "accuracy" }) }, "/settings/detection");
  const heavy = card(page, "Heavy");
  const keep = page.getByRole("button", { name: "Keep current" });
  const showsNormal = async () => {
    for (const text of ["In use", "1.3", "79.6%"]) await expect(heavy).toContainText(text);
    await expect(onHub(page)).not.toContainText("Fewer checks");
    await expect(page.getByRole("button", { name: "In use", exact: true })).toBeDisabled();
    await expect(keep).toHaveCount(0);
  };
  await showsNormal();

  await page.getByRole("button", { name: "Show Heavy" }).click();
  for (const text of ["Recommended", "2.0", "78.5%"]) await expect(heavy).toContainText(text);
  await expect(page.getByRole("button", { name: "Use recommendation" })).toBeEnabled();
  await keep.click();
  await showsNormal();

  await page.getByText("Compare results").click();
  const hardware = page.getByRole("combobox", { name: "Heavy hardware" });
  await expect(hardware).toHaveValue("hn");
  await hardware.selectOption("");
  await expect(heavy).toContainText("2.0");
  await keep.click();
  await hardware.selectOption("hf");
  await expect(heavy).not.toContainText("In use");
  await page.getByRole("button", { name: "Use recommendation" }).click();
  expect(await sent(page, "benchmark.apply")).toMatchObject({ candidate_id: "hf" });
});

test("another profile of the model in use isn't marked as in use", async ({ page }) => {
  await dashboard(page, { engine: withModel("heavy-3.3", { detection: heavyProfiles({ speed: "l4", balanced: "s4", accuracy: "s4" }) }, { inference: heavyNormal.config }) }, "/settings/detection");
  await page.getByText("Compare results").click();
  await page.getByRole("combobox", { name: "Heavy hardware" }).selectOption("");
  await expect(card(page, "Heavy")).toContainText("Tested on this hub");
  await expect(page.getByRole("button", { name: "Use these settings" })).toBeEnabled();
  await page.getByRole("button", { name: "Keep current" }).click();
  await expect(card(page, "Heavy")).toContainText("In use");
  expect(await page.evaluate(() => (window as any).__sent)).toEqual([]);
});

test("a model running on automatic hardware isn't shown with a tested setup's figures", async ({ page }) => {
  await dashboard(page, { engine: withModel("heavy-3.3", { detection: heavyProfiles() }, { inference: null }) }, "/settings/detection");
  const heavy = card(page, "Heavy");
  await expect(heavy).toContainText("In use");
  await expect(heavy).toContainText("79.6%");
  await expect(heavy).not.toContainText("2.0");
  await expect(page.getByRole("button", { name: "In use", exact: true })).toBeDisabled();
  await page.getByText("Compare results").click();
  const hardware = page.getByRole("combobox", { name: "Heavy hardware" });
  await hardware.selectOption("");
  await expect(heavy).toContainText("2.0");
  await expect(page.getByRole("button", { name: "Use these settings" })).toBeEnabled();
  await hardware.selectOption({ label: "In use" });
  await expect(page.getByRole("button", { name: "Keep current" })).toHaveCount(0);
  await hardware.selectOption("hn");
  await page.getByRole("button", { name: "Use these settings" }).click();
  expect(await sent(page, "benchmark.apply")).toMatchObject({ candidate_id: "hn" });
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
    await card(page, "Heavy").click();
    await intro.getByRole("button", { name: "Download (354 MB)" }).click();
    expect(await sent(page, "models.install")).toMatchObject({ model: "heavy-3.3" });
    await intro.getByRole("button", { name: "Benchmark", exact: true }).click();
    await intro.getByRole("button", { name: "Run benchmark" }).click();
    expect(await sent(page, "benchmark.start")).toMatchObject({ camera_count: 1, install: [] });

    await page.evaluate(() => localStorage.setItem("pg.intro.seen", "1"));
    await dashboard(page, { phase: "booting", engine: null });
    await answer(page, withModel("standard", { version: "3.3.0", detection: tested() }, { whats_new_seen: "3.2.0" }));
    const news = page.getByRole("dialog", { name: "What's new" });
    await expect(news.getByRole("heading", { name: "Choose a detection model" })).toBeVisible();
    await expect(news.getByText(/I removed Legacy/)).toContainText("kept its settings for Light 3.2");
    await expect(news.getByText("Two out of three")).toHaveCount(0);
    await news.getByRole("button", { name: /Show Standard/ }).click();
    await news.getByRole("button", { name: "Use recommendation" }).click();
    expect(await sent(page, "benchmark.apply")).toMatchObject({ candidate_id: "s4", priority: "balanced" });
    const { scrollWidth, clientWidth, gap } = await news.locator(".page-swap").evaluate((pane) => ({
      scrollWidth: pane.scrollWidth,
      clientWidth: pane.clientWidth,
      gap: pane.clientWidth - pane.firstElementChild!.getBoundingClientRect().width,
    }));
    expect(gap).toBeGreaterThanOrEqual(15);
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
