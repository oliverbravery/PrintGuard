import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { benchmark, camera, dashboard, detection, downloads, emit, engine, monitor, printer, review, untested } from "./fixtures";

const WCAG_22_AA = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"];

const base = engine();
const state = engine({
  settings: { ...base.settings, theme: "system" },
  cameras: [camera(), camera({ id: "c2", name: "Garage", online: false, reason: "no frames for 30s" })],
  printers: [printer(), printer({ id: "p2", name: "MK4", device_state: { status: "paused", progress: 62, job: "bracket.gcode", remaining_s: 900, nozzle: { actual: 215, target: 215 }, bed: { actual: 60, target: 60 } } })],
  monitors: [
    monitor({ printer_id: "p1" }),
    monitor({ id: "m2", name: "MK4", camera_id: "c2", printer_id: "p2", alert: { score: 0.86, action: "pause", ts: 1 } }),
  ],
  reviews: [review()],
  prints: [{ id: "f1", name: "benchy", filename: "benchy.gcode", ext: "gcode", size: 2_000_000, printer_ids: ["p1"], uploaded: 1, meta: {}, thumbnail: null }],
});

const downloaded = {
  ...state,
  settings: { ...state.settings, auto_update: true },
  installs_updates: true,
  update: { current: "1.0.0", latest: "2.0.0", available: true, download: null, checked_at: 0, releases_url: "https://github.com/o/r/releases", ready: "2.0.0" },
};

const DETECTION = {
  "benchmark results": detection({ benchmark: benchmark({ slowed: true, skipped: [{ model: "heavy-3.3", provider: "coreml", reason: "not enough memory" }] }) }),
  "nothing downloaded": detection({ loaded: null, downloads: downloads([]) }),
  "a model downloading": detection({ loaded: null, downloads: downloads([]), install: { model: "light-3.3", run_id: "get1", status: "downloading", progress: 0.4, error: null } }),
  "a benchmark running": detection({ benchmark: untested({ status: "downloading", downloading: "standard-3.3", run_id: "run1", progress: 0.4 }) }),
};

const ROUTES = [
  "/",
  "/monitors/m2",
  "/monitors/m1/history",
  "/monitors/m1/review/r1",
  "/prints",
  "/prints/f1",
  "/cameras",
  "/cameras/c1",
  "/printers",
  "/printers/p1",
  "/settings",
  "/settings/appearance",
  "/settings/alerts",
  "/settings/detection",
  "/settings/detection/benchmark",
  "/settings/plugins",
  "/settings/home-assistant",
  "/settings/updates",
  "/settings/api",
  "/settings/storage",
];

const DIALOGS = ["monitor", "camera", "printer", "guide", "intro", "whats_new", "report", "update"];
const PAGED = ["intro", "whats_new"];

const VIEWPORTS = [
  { name: "phone", width: 390, height: 844 },
  { name: "desktop", width: 1440, height: 900 },
];

for (const theme of ["dark", "light"] as const) {
  for (const viewport of VIEWPORTS) {
    test.describe(`${theme} on a ${viewport.name}`, () => {
      test.use({ viewport, colorScheme: theme, contextOptions: { reducedMotion: "reduce" } });

      for (const route of ROUTES) {
        test(`${route} meets WCAG 2.2 AA`, async ({ page }) => {
          await dashboard(page, { engine: route === "/settings/updates" ? downloaded : state }, route);
          await expect(page.locator("main h1")).toBeAttached();
          const { violations } = await new AxeBuilder({ page }).withTags(WCAG_22_AA).exclude("video").analyze();
          expect(violations.map(({ id, nodes }) => `${id}: ${nodes.map((node) => node.target.join(" ")).join(", ")}`)).toEqual([]);
        });
      }

      test("a review with answers and earlier pictures meets WCAG 2.2 AA", async ({ page }) => {
        const answered = review({ needs_review: true, recording: { frames: 40, bytes: 1, expires: 86_400 } });
        await dashboard(page, { engine: { ...state, reviews: [answered] } }, "/monitors/m1/review/r1");
        await emit(page, {
          event: "review", ...answered, timeline: Array.from({ length: 40 }, (_, index) => [index * 5, 0.1]),
          frames: [
            { id: "a1", ts: 90, score: 0.9989, kind: "alert", detected: true, size: 1, context: [{ index: 15, ts: 75 }] },
            { id: "s1", ts: 120, score: 0.1, kind: "spaced", detected: false, size: 1 },
            { id: "d1", ts: 150, score: 0.4, kind: "added", label: "failure", size: 1 },
          ],
        });
        await page.getByRole("button", { name: "Yes", exact: true }).first().click();
        const { violations } = await new AxeBuilder({ page }).withTags(WCAG_22_AA).analyze();
        expect(violations.map(({ id, nodes }) => `${id}: ${nodes.map((node) => node.target.join(" ")).join(", ")}`)).toEqual([]);
      });

      for (const [name, over] of Object.entries(DETECTION)) {
        test(`the detection page meets WCAG 2.2 AA with ${name}`, async ({ page }) => {
          await dashboard(page, { engine: { ...state, settings: { ...state.settings, model: "standard-3.3" }, detection: over } }, "/settings/detection");
          for (const summary of await page.locator("main summary").all()) await summary.click();
          const { violations } = await new AxeBuilder({ page }).withTags(WCAG_22_AA).analyze();
          expect(violations.map(({ id, nodes }) => `${id}: ${nodes.map((node) => node.target.join(" ")).join(", ")}`)).toEqual([]);
        });
      }

      for (const dialog of DIALOGS) {
        test(`the ${dialog} dialog meets WCAG 2.2 AA`, async ({ page }) => {
          if (dialog === "whats_new") {
            await dashboard(page, { engine: downloaded });
            await page.evaluate(async () => (window as any).__pg.getState().openWhatsNew((await import("/src/guide.tsx" as string)).WHATS_NEW));
          } else {
            await dashboard(page, { engine: dialog === "update" ? downloaded : state, dialog });
          }
          await expect(page.getByRole("dialog")).toBeVisible();
          const { violations } = await new AxeBuilder({ page }).withTags(WCAG_22_AA).include("dialog").analyze();
          expect(violations.map(({ id, nodes }) => `${id}: ${nodes.map((node) => node.target.join(" ")).join(", ")}`)).toEqual([]);
          if (PAGED.includes(dialog)) {
            const next = page.getByRole("button", { name: "Next", exact: true });
            while (await next.isVisible()) {
              await next.click();
              const step = await new AxeBuilder({ page }).withTags(WCAG_22_AA).include("dialog").analyze();
              expect(step.violations.map(({ id, nodes }) => `${id}: ${nodes.map((node) => node.target.join(" ")).join(", ")}`)).toEqual([]);
            }
          }
        });
      }
    });
  }
}

test.describe("glass", () => {
  test.use({ contextOptions: { reducedMotion: "reduce" } });

  for (const tone of [0, 1]) {
    test(`an armed confirm button on ${tone ? "light" : "dark"} glass meets WCAG 2.2 AA`, async ({ page }) => {
      await dashboard(page, { engine: state }, "/monitors/m1");
      await emit(page, { event: "state", ...state, settings: { ...state.settings, theme: "glass", glass: { opacity: 0, tone } } });
      await page.getByRole("button", { name: "Remove", exact: true }).click();
      await expect(page.getByRole("button", { name: "Confirm" })).toBeVisible();
      await expect
        .poll(async () => {
          const { violations, incomplete } = await new AxeBuilder({ page }).withRules(["color-contrast"]).include(".btn-armed").analyze();
          return [...violations, ...incomplete].map(({ id }) => id);
        })
        .toEqual([]);
    });
  }
});
