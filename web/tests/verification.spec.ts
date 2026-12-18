import { expect, test } from "@playwright/test";
import { dashboard, emit, engine, monitor, sent } from "./fixtures";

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

test("pairing a layer plugin requires a chosen verifier and explains forwarding", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const state = (over = {}) => engine({ plugins, monitors: [monitor({ on_defect: "none", ...over })] });
  await dashboard(page, { engine: state() }, "/monitors/m1");
  await page.getByRole("tab", { name: "Configure" }).click();
  const verifier = page.getByRole("combobox", { name: "Verifier" });
  const source = page.getByRole("combobox", { name: "Layer context plugin" });
  await expect(verifier).toHaveValue("");
  await expect(verifier.locator("option")).toHaveCount(2);
  await expect(source).toHaveCount(0);
  await verifier.selectOption("second-opinion");
  const verification = { verifier: "second-opinion", context_plugin: "" };
  expect(await sent(page, "monitor.verification")).toMatchObject({ id: "m1", ...verification });
  await emit(page, { event: "state", ...state({ verification }) });
  await expect(page.getByText(/may send it to another service/)).toBeVisible();
  await source.selectOption("layer-supports");
  const pair = { ...verification, context_plugin: "layer-supports" };
  expect(await page.evaluate(() => (window as any).__sent.at(-1))).toMatchObject({ cmd: "monitor.verification", ...pair });
  await emit(page, { event: "state", ...state({ verification: pair, last_verification: "dismissed" }) });
  await expect(page.getByText(/No push notification went out/)).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  await emit(page, { event: "state", ...state({ verification: pair, on_defect: "pause" }) });
  await expect(page.getByText(/Checks are inactive/)).toBeVisible();
  await verifier.selectOption("");
  expect(await page.evaluate(() => (window as any).__sent.at(-1))).toMatchObject({ cmd: "monitor.verification", verifier: "", context_plugin: "" });
});
