import { expect, type Page, type WebSocketRoute } from "@playwright/test";
import { DETECTORS, PREVIOUS_MODELS, type ModelId } from "../src/models";
import type { Benchmark, BenchmarkCandidate, BenchmarkDownloads, Detection, InferenceConfig, ModelFiles, SavedPrintRates } from "../src/types";

export const camera = (over = {}) => ({
  id: "c1", name: "Workshop", source: { kind: "rtsp", url: "rtsp://camera" }, printer_id: null,
  max_fps: 30, detect_fps: 60, brightness: 1, contrast: 1, sharpness: 0, crop: null, rotation: 0,
  target_fps: 5, achieved_fps: 5, inferring: false, in_use: true, online: true, standby: false, last_result: null, ...over,
});

const profile = (extra_pct: number, counts: [caught: number, flagged: number][]) => ({
  extra_pct, rates: counts.map(([caught, flagged]): SavedPrintRates => [(caught / 93) * 100, (flagged / 429) * 100]),
});

const detectors: Detection["models"] = {
  "light-3.3": { recommended: 2, profiles: { normal: profile(19.1, [[37, 6], [41, 13], [47, 16], [53, 31], [57, 45]]) } },
  "standard-3.3": { recommended: 2, profiles: { normal: profile(17.4, [[38, 2], [56, 6], [67, 11], [70, 25], [70, 37]]) } },
  "heavy-3.3": {
    recommended: 3,
    profiles: {
      normal: profile(22.6, [[38, 0], [48, 1], [60, 4], [74, 13], [76, 26]]),
      fewer: profile(11.2, [[38, 0], [50, 1], [63, 5], [73, 16], [77, 31]]),
    },
  },
};

export const untested = (over: Partial<Benchmark> = {}): Required<Benchmark> => ({
  status: "idle", run_id: "", progress: 0, downloading: null, candidates: [], recommendations: { speed: null, balanced: null, accuracy: null },
  skipped: [], error: null, slowed: false, ...over,
});

export const ALL_MODELS: ModelId[] = [...DETECTORS, ...PREVIOUS_MODELS];
const SPARE = 67_108_864;
const SIZES: Record<ModelId, number> = { "light-3.3": 39_962_564, "standard-3.3": 70_993_110, "heavy-3.3": 354_271_066, light: 20_016_305, standard: 112_449_909 };

const modelFiles = (model: ModelId, installed: boolean): ModelFiles => ({
  installed, download_bytes: installed ? 0 : SIZES[model], resumable: false, required_bytes: installed ? 0 : SIZES[model] + SPARE,
  free_bytes: 24_642_838_528, blocked: null, estimated_fps: model === "heavy-3.3" ? 1.1 : null,
});

export const downloads = (installed: ModelId[], over: Partial<Record<ModelId, Partial<ModelFiles>>> = {}) =>
  Object.fromEntries(ALL_MODELS.map((model) => [model, { ...modelFiles(model, installed.includes(model)), ...over[model] }])) as Detection["downloads"];

const SHARED_WITH_STANDARD = 44_439_496;

const benchmarkDownloads = (files: Detection["downloads"]): BenchmarkDownloads => {
  const missing = DETECTORS.filter((model) => !files[model].installed);
  const added = (model: ModelId) => files[model].download_bytes - (model === "heavy-3.3" && !files["standard-3.3"].installed ? SHARED_WITH_STANDARD : 0);
  const sets = missing.reduce<(typeof DETECTORS)[]>((all, model) => [...all, ...all.map((models) => [...models, model])], [[]]).slice(1);
  return {
    added_bytes: Object.fromEntries(missing.map((model) => [model, added(model)])),
    choices: sets
      .filter((models) => !models.includes("heavy-3.3") || models.includes("standard-3.3") || files["standard-3.3"].installed)
      .map((models) => {
        const download_bytes = models.reduce((total, model) => total + added(model), 0);
        return { models, download_bytes, required_bytes: download_bytes + SPARE, fits: download_bytes + SPARE <= files["standard-3.3"].free_bytes };
      }),
  };
};

export const WITHOUT_HEAVY = ALL_MODELS.filter((model) => model !== "heavy-3.3");

export const detection = (over: Partial<Detection> = {}): Detection => ({
  models: detectors, downloads: downloads(WITHOUT_HEAVY), loaded: "standard-3.3", install: null, benchmark: untested(),
  benchmark_downloads: benchmarkDownloads(over.downloads ?? downloads(WITHOUT_HEAVY)), ...over,
});

export const candidate = (
  id: string, model: BenchmarkCandidate["model"], checks_per_second: number, longest_ms: number, full_ms: number, extra_pct: number, config: Partial<InferenceConfig> = {},
): BenchmarkCandidate => {
  const setup: InferenceConfig = { provider: "cpu", threads: 4, workers: 1, profile: "normal", ...config };
  return { id, model, profile: setup.profile, config: setup, checks_per_second, longest_ms, full_ms, extra_pct };
};

export const benchmark = (over: Partial<Benchmark> = {}) => untested({
  status: "done", run_id: "run1", progress: 1,
  candidates: [
    candidate("l4", "light-3.3", 30, 72.5, 55.5, 19.1),
    candidate("s4", "standard-3.3", 12.7, 194.4, 174, 17.4),
    candidate("s1", "standard-3.3", 5.9, 413.6, 397.6, 17.4, { threads: 1 }),
  ],
  recommendations: { speed: "l4", balanced: "s4", accuracy: "s4" }, ...over,
});

export const monitor = (over: Record<string, unknown> = {}) => ({
  id: "m1", name: "Prusa", camera_id: "c1", printer_id: "", enabled: true, override: null, threshold: 0.6, effective_threshold: over.threshold ?? 0.6, consecutive: 3,
  notify: true, on_defect: "pause", cooldown_s: 90, pause_on_camera_loss: false, detecting: true, wants_detection: over.detecting ?? true, watching: true, alert: null, ...over,
});

export const printer = (over = {}) => ({
  id: "p1", name: "Ender", provider: "octoprint", model: "", config: {}, online: true,
  device_state: { status: "printing", progress: 40, job: "cube.gcode", remaining_s: 600, nozzle: { actual: 210, target: 210 }, bed: { actual: 60, target: 60 } },
  ...over,
});

export const stats = (over = {}) => ({ inference_device: "CPU", infer_ms: 1, capacity_fps: 1, checks_per_second: 1, checks_per_second_minute: 1, ...over });

export const review = (over = {}) => ({
  id: "r1", monitor_id: "m1", status: "ready", started: 1, ended: 2, frames: 3, bytes: 0, alerts: 1, recording: null, timeline: [], chosen: 0, sent: 0, code: null, retry_at: null, ...over,
});

export const engine = (over = {}) => ({
  version: "test", update: null, installs_updates: false, cameras: [camera()], printers: [], prints: [], reviews: [], monitors: [monitor()],
  tokens: [], notifiers: [],
  integrations: [{ id: "octoprint", label: "OctoPrint", docs_url: "", formats: [], heater_control: true, schema: { properties: {} } }],
  settings: { notifiers: {}, update_check: true, auto_update: false, skipped_version: "", whats_new_seen: "test", theme: "dark", themes: [], layout: {}, preheat: [], model: "standard" },
  stats: stats(),
  detection: detection(),
  plugins: [], plugin_permissions: [], plugin_events: {}, plugin_assets: {}, ...over,
});

export async function dashboard(page: Page, state: Record<string, unknown> = {}, route = "/") {
  await page.routeWebSocket(/\/api\/ws$/, () => {});
  await page.goto(`/#${route}`);
  await page.waitForFunction(() => Boolean((window as any).__pg?.getState().link));
  await page.evaluate(
    (state) => {
      const win = window as any;
      win.__sent = [];
      win.__pg.setState({ phase: "ready", link: { send: (cmd: any) => win.__sent.push(cmd), close() {} }, ...state });
    },
    { engine: engine(), ...state },
  );
  if (state.phase !== "booting") await page.locator("main").waitFor({ state: "attached" });
}

export async function hub(page: Page, onCommand: (command: any, socket: WebSocketRoute) => void = () => {}, state = engine(), route = "/") {
  const sockets: WebSocketRoute[] = [];
  const commands: any[] = [];
  await page.addInitScript(() => localStorage.setItem("pg.intro.seen", "1"));
  await page.routeWebSocket(/\/api\/ws$/, (socket) => {
    sockets.push(socket);
    socket.onMessage((message) => {
      const command = JSON.parse(String(message));
      commands.push(command);
      onCommand(command, socket);
    });
    socket.send(JSON.stringify({ event: "state", ...state }));
  });
  await page.goto(`/#${route}`);
  await expect(page.locator("main h1")).toBeAttached();
  return { sockets, commands };
}

export const pastDoublePress = (page: Page) => page.waitForTimeout(400);
export const sent = (page: Page, cmd: string) => page.evaluate((cmd) => (window as any).__sent.find((c: any) => c.cmd === cmd), cmd);
export const emit = (page: Page, event: Record<string, unknown>) => page.evaluate((event) => (window as any).__pgEvent(event), event);
