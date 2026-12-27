import { type Page, expect, test } from "@playwright/test";
import { camera, dashboard, emit, engine, monitor } from "./fixtures";

function worker(id: string, name: string, granted: string[]) {
  return {
    id, enabled: true, files: ["worker.js"], granted,
    manifest: { id, name, permissions: granted, surfaces: [], events: [], assets: [] },
  };
}

const plugins = [
  worker("second-opinion", "Second opinion", ["alert:verify", "camera:frames", "print:preview"]),
  worker("layer-supports", "Layer supports", ["print:context", "print:preview"]),
  worker("incomplete", "Missing permission", ["alert:verify"]),
];

const sent = (page: Page, prefix = "monitor.verification") =>
  page.evaluate((start) => (window as any).__sent.filter((cmd: any) => cmd.cmd.startsWith(start)).map(({ req_id: _id, ...cmd }: any) => cmd), prefix);
const bound = { id: "m1", camera_id: "c1", printer_id: "" };
const chosen = async (page: Page) => (await sent(page)).at(-1);

test("pairing a layer plugin requires a chosen verifier and explains forwarding", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const state = (over = {}) => engine({ plugins, monitors: [monitor({ on_defect: "none", ...over })] });
  await dashboard(page, { engine: state() }, "/monitors/m1");
  await page.getByRole("tab", { name: "Configure" }).click();
  const verifier = page.getByRole("combobox", { name: "Verifier" });
  const source = page.getByRole("combobox", { name: "Layer context plugin" });
  await expect(verifier).toHaveValue("");
  await expect(page.getByText(/^Choose a verifier to check for false alarms/)).toBeVisible();
  await expect(verifier.locator("option")).toHaveCount(2);
  await expect(source).toHaveCount(0);
  await verifier.selectOption("second-opinion");
  const verification = { verifier: "second-opinion", context_plugin: "" };
  await expect.poll(() => chosen(page)).toMatchObject({ ...bound, ...verification });
  await emit(page, { event: "state", ...state({ verification }) });
  await expect(page.getByText(/may send it to another service/)).toBeVisible();
  await source.selectOption("layer-supports");
  const pair = { ...verification, context_plugin: "layer-supports" };
  await expect.poll(() => chosen(page)).toEqual({ cmd: "monitor.verification", ...bound, context_plugin: "layer-supports" });
  await emit(page, { event: "state", ...state({ verification: pair, last_verification: "dismissed" }) });
  await expect(page.getByText(/The print continued without a notification/)).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  await emit(page, { event: "state", ...state({ verification: pair, notify: false }) });
  await expect(page.getByText(/Checks are inactive/)).toBeVisible();
  await verifier.selectOption("");
  await expect.poll(() => chosen(page)).toMatchObject({ verifier: "", context_plugin: "" });
});

test("identifying a failure is separate from filtering a push", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const selection = { verifier: "second-opinion", context_plugin: "", verify: false, identify: false };
  await dashboard(page, { engine: engine({ plugins, monitors: [monitor({ verification: selection, on_defect: "pause" })] }) }, "/monitors/m1");
  await page.getByRole("tab", { name: "Configure" }).click();
  await page.getByRole("switch", { name: "Identify failures" }).click();
  await expect.poll(() => chosen(page)).toEqual({ cmd: "monitor.verification", ...bound, identify: true });
  await expect(page.getByRole("switch", { name: "Verify alerts" })).not.toBeChecked();
});

test("a monitor that pauses says it asks first, and its wait is saved once the slider settles", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const verification = { verifier: "second-opinion", context_plugin: "", verify: true, identify: false, timeout_s: 20 };
  await dashboard(page, { engine: engine({ plugins, monitors: [monitor({ verification, on_defect: "pause", printer_id: "p1" })] }) }, "/monitors/m1");
  await page.getByRole("tab", { name: "Configure" }).click();
  await expect(page.getByText(/asks the verifier before it pauses the print/)).toBeVisible();
  const wait = page.getByRole("slider", { name: "Wait up to (seconds)" });
  await expect(wait).toHaveValue("20");
  for (let step = 0; step < 5; step += 1) await wait.press("ArrowRight");
  await expect(wait).toHaveValue("45");
  await expect.poll(() => sent(page)).toEqual([{ cmd: "monitor.verification", ...bound, printer_id: "p1", timeout_s: 45 }]);
  await page.getByRole("switch", { name: "Verify alerts" }).click();
  await expect(wait).toHaveCount(0);
});

test("moving a monitor to another camera leaves its verifier off until it's chosen again", async ({ page }) => {
  const verification = { verifier: "second-opinion", context_plugin: "", verify: true, identify: false, timeout_s: 20 };
  const state = (over = {}) => engine({ plugins, cameras: [camera(), camera({ id: "c2", name: "Office" })], monitors: [monitor({ verification, ...over })] });
  await dashboard(page, { engine: state() }, "/monitors/m1");
  await page.getByRole("tab", { name: "Configure" }).click();
  const wait = page.getByRole("slider", { name: "Wait up to (seconds)" });
  await wait.press("ArrowRight");
  await emit(page, { event: "state", ...state({ camera_id: "c2", verification: undefined }) });
  await expect(wait).toHaveCount(0);
  await expect(page.getByRole("combobox", { name: "Verifier" })).toHaveValue("");
  await expect.poll(() => sent(page)).toEqual([{ cmd: "monitor.verification", ...bound, timeout_s: 25 }]);

  await emit(page, { event: "state", ...state() });
  await page.getByRole("combobox", { name: "Camera", exact: true }).selectOption("c2");
  await expect(wait).toHaveCount(0);
  await expect.poll(() => sent(page, "monitor.update")).toEqual([{ cmd: "monitor.update", id: "m1", patch: { camera_id: "c2" } }]);
});

test("a verifier chosen as another tab moves the monitor is only asked for on the camera it was chosen for", async ({ page }) => {
  const state = (over = {}) => engine({ plugins, cameras: [camera(), camera({ id: "c2", name: "Office" })], monitors: [monitor(over)] });
  await dashboard(page, { engine: state() }, "/monitors/m1");
  await page.getByRole("tab", { name: "Configure" }).click();
  const verifier = page.getByRole("combobox", { name: "Verifier" });
  await verifier.selectOption("second-opinion");
  const verification = { verifier: "second-opinion", context_plugin: "", verify: true, identify: false, timeout_s: 20 };
  await emit(page, { event: "state", ...state({ camera_id: "c2" }) });
  await expect(verifier).toHaveValue("");
  await emit(page, { event: "state", ...state({ camera_id: "c2", verification }) });
  await page.getByRole("switch", { name: "Identify failures" }).click();
  await expect.poll(() => sent(page)).toEqual([
    { cmd: "monitor.verification", ...bound, verifier: "second-opinion", context_plugin: "" },
    { cmd: "monitor.verification", ...bound, camera_id: "c2", identify: true },
  ]);
});

test("a verifier or layer plugin that has gone is not said to be checking anything", async ({ page }) => {
  const choice = { verifier: "second-opinion", context_plugin: "retired", verify: true, identify: false, timeout_s: 20 };
  const state = (verification: object) => engine({ plugins, monitors: [monitor({ verification, on_defect: "pause", printer_id: "p1" })] });
  await dashboard(page, { engine: state(choice) }, "/monitors/m1");
  await page.getByRole("tab", { name: "Configure" }).click();
  await expect(page.getByText("The layer context plugin isn't available, so alerts go ahead without a check.")).toBeVisible();
  await emit(page, { event: "state", ...state({ ...choice, verifier: "retired", context_plugin: "" }) });
  await expect(page.getByText("The verifier isn't available, so alerts go ahead without a check.")).toBeVisible();
});

test("a verifier that can no longer read print previews can have its layer plugin taken away", async ({ page }) => {
  const verification = { verifier: "second-opinion", context_plugin: "layer-supports", verify: true, identify: false, timeout_s: 20 };
  const granted = ["alert:verify", "camera:frames"];
  const state = engine({ plugins: [{ ...plugins[0], granted }, plugins[1]], monitors: [monitor({ verification, on_defect: "cancel", printer_id: "p1" })] });
  await dashboard(page, { engine: state }, "/monitors/m1");
  await page.getByRole("tab", { name: "Configure" }).click();
  await expect(page.getByText("The layer context plugin isn't available, so alerts go ahead without a check.")).toBeVisible();
  await page.getByRole("combobox", { name: "Layer context plugin" }).selectOption("");
  await expect.poll(() => chosen(page)).toMatchObject({ context_plugin: "" });
  await expect(page.getByText(/^PrintGuard asks the verifier before it cancels the print/)).toBeVisible();
});

test("a suspected cause appears with the snapshot and in its lightbox", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await dashboard(page, {}, "/monitors/m1/history");
  const diagnosis = { failure_type: "first_layer", reason: "The first layer may not have stuck to the bed." };
  const snaps = [{ id: "s1", ts: 10, score: 0.94, action: "pause", diagnosis }];
  await emit(page, { event: "history", monitor_id: "m1", now: 12, buckets: [], snaps, alerts: [], stats: {} });
  await page.getByText("Suspected failure: first layer").click();
  await expect(page.getByRole("dialog").getByText(diagnosis.reason)).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
});
