import { existsSync, readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { expect, test, type Browser, type Locator, type Page } from "@playwright/test";
import { deflateSync } from "node:zlib";
import { SHOT_SIZES } from "../src/guideShots";
import type { Camera, DeviceState, EngineState, Monitor, PrintFile, Printer, ScorePoint } from "../src/types";

const here = dirname(fileURLToPath(import.meta.url));
const asset = (name: string) => resolve(here, "../../docs/assets", name);
const guideShot = (name: string) => resolve(here, "../public/guide", name);
const dataUrl = (name: string) => `data:image/jpeg;base64,${readFileSync(resolve(here, "frames", name)).toString("base64")}`;
const FRAMES = { healthy: dataUrl("healthy.jpg"), defect: dataUrl("defect.jpg") };
const VERSION = readFileSync(resolve(here, "../../pyproject.toml"), "utf8").match(/^version = "(.+)"$/m)![1];

const NOW = 1_700_000_000_000;
const series = (fn: (i: number) => number, n = 48): ScorePoint[] =>
  Array.from({ length: n }, (_, i) => ({ ts: NOW - (n - i) * 1500, score: Math.min(1, Math.max(0, fn(i))) }));

const camera = (id: string, name: string, source: Camera["source"], inferring = false): Camera => ({
  id, name, source, printer_id: null, max_fps: 30, detect_fps: 60, brightness: 1, contrast: 1, sharpness: 0,
  crop: null, rotation: 0, target_fps: 30, achieved_fps: 29.8, inferring, in_use: true, standby: false, online: true, last_result: null,
});

const idle: DeviceState = { status: "idle", progress: 0, job: null, remaining_s: null, nozzle: { actual: 24.3, target: 0 }, bed: { actual: 23.1, target: 0 }, outcome: null };
const printer = (id: string, name: string, provider: string, status: string, progress: number, job: string, remaining_s: number, nozzle: number, bed: number): Printer => ({
  id, name, provider, model: "", config: {}, online: true,
  device_state: { status, progress, job, remaining_s, nozzle: { actual: nozzle - 0.4, target: nozzle }, bed: { actual: bed + 0.2, target: bed }, outcome: null },
});

const print = (id: string, name: string, ext: string, size: number, printer_ids: string[], meta: PrintFile["meta"]): PrintFile => ({
  id, name, filename: `${name}.${ext}`, ext, size, printer_ids, uploaded: Date.now() / 1000 - 3600 * (1 + printer_ids.length), meta,
  thumbnail: "image/png",
});

const INTEGRATIONS = [
  { id: "octoprint", label: "OctoPrint", docs_url: "", formats: ["gcode", "gco", "g"], heater_control: true, schema: { properties: {} } },
  { id: "klipper", label: "Klipper (Moonraker)", docs_url: "", formats: ["gcode", "gco", "g"], heater_control: true, schema: { properties: {} } },
  { id: "bambu", label: "Bambu Lab", docs_url: "", formats: ["3mf"], heater_control: true, schema: { properties: {} } },
];

const PREHEAT = [
  { name: "PLA", nozzle: 210, bed: 60 },
  { name: "PETG", nozzle: 240, bed: 85 },
  { name: "ABS", nozzle: 250, bed: 100 },
];

const monitor = (id: string, name: string, camera_id: string, printer_id: string, alerting = false): Monitor => ({
  id, name, camera_id, printer_id, enabled: true, override: null, threshold: 0.6, consecutive: 3,
  notify: true, on_defect: "pause", cooldown_s: 90, pause_on_camera_loss: false, detecting: !alerting, watching: true,
  alert: alerting ? { score: 0.86, action: "pause", ts: NOW } : null,
});

const history: Record<string, ScorePoint[]> = {
  m1: series((i) => 0.1 + 0.05 * Math.sin(i / 3)),
  m2: series((i) => (i < 30 ? 0.12 + 0.03 * Math.sin(i / 3) : 0.12 + (i - 29) * 0.045)),
  m3: series((i) => 0.08 + 0.04 * Math.sin(i / 4 + 1)),
};

function engine(): EngineState {
  return {
    host: "docker", version: VERSION, update: null, installs_updates: false,
    cameras: [
      camera("c1", "Workshop · Prusa", { kind: "rtsp", url: "rtsp://10.0.0.21:8554/prusa" }, true),
      camera("c2", "Garage · Ender", { kind: "rtsp", url: "rtsp://10.0.0.22:8554/ender" }),
      camera("c3", "Bambu X1C", { kind: "bambu", host: "10.0.0.30" }),
    ],
    printers: [
      printer("p1", "Prusa MK4", "octoprint", "printing", 47, "calibration_cubes.gcode", 4380, 215, 60),
      printer("p2", "Ender 3 V3", "klipper", "paused", 62, "wall_bracket.gcode", 1500, 240, 85),
    ],
    prints: [
      print("f1", "spiral_vase", "gcode", 4_812_339, ["p1"], { slicer: "PrusaSlicer 2.8.1", time_s: 6127, filament_g: 15.3, printer_model: "MK4S", nozzle: 215, bed: 60 }),
      print("f2", "wall_bracket", "gcode", 2_104_880, ["p2"], { slicer: "OrcaSlicer 2.2.0", time_s: 3540, filament_g: 8.1, printer_model: "Creality Ender-3 V3", nozzle: 220, bed: 55 }),
      print("f3", "cable_clip", "gcode", 611_002, [], { slicer: "Cura 5.7.0", time_s: 1260, filament_mm: 2100, printer_model: null, nozzle: 200, bed: 60 }),
    ],
    reviews: [], feedback_hub: null,
    monitors: [
      monitor("m1", "Prusa MK4", "c1", "p1"),
      monitor("m2", "Ender 3 V3", "c2", "p2", true),
      monitor("m3", "Bambu X1C", "c3", ""),
    ],
    settings: { notifiers: {}, update_check: true, auto_update: false, skipped_version: "", whats_new_seen: VERSION, theme: "dark", themes: [], glass: { opacity: 0, tone: 0 }, model: "light", inference_runtime: "auto", catalogue_url: "", fault_grace_s: 120, preheat: PREHEAT, feedback: "ask", recording_days: 7, alert_window: false },
    tokens: [], stats: { inference_device: "CPU", infer_ms: 18, capacity_fps: 1783 }, integrations: INTEGRATIONS, notifiers: [],
    plugins: [], plugin_permissions: PERMISSIONS, plugin_events: {}, plugin_platforms: PLATFORMS,
    plugin_event_permissions: { state: "state:read", frame: "camera:frames", history: "history:read" },
    plugin_oauth_callback: "", plugin_assets: {},
  };
}

const PLATFORMS = {
  docker: "Docker", "docker-nvidia": "NVIDIA image", "docker-intel": "Intel image",
  macos: "macOS", windows: "Windows",
};

const PERMISSIONS = [
  {
    id: "state:read", label: "Read the dashboard",
    description: "Monitor names, scores and alerts, camera and printer status.",
    fields: {
      monitors: ["id", "name", "camera_id", "printer_id", "enabled", "override", "detecting", "watching", "threshold", "result", "alert"],
      cameras: ["id", "name", "online", "standby", "in_use", "max_fps", "achieved_fps"],
      printers: ["id", "name", "provider", "online", "device_state"],
    },
  },
  { id: "camera:view", label: "Show live camera feeds", description: "Show a live feed in its panel." },
  { id: "notify", label: "Show notifications", description: "Show a message in the dashboard." },
  { id: "sound", label: "Play a sound", description: "Play a sound on this device." },
  { id: "alert:send", label: "Use your alert channels", description: "Send through your ntfy, Pushover, Telegram or Discord." },
  { id: "net", label: "Reach the internet", description: "Reach the addresses it lists.", urls: true },
  { id: "oauth", label: "Connect an account", description: "Sign you in to a service. PrintGuard holds the tokens.", risky: true },
  { id: "background", label: "Paint the dashboard's background", description: "Put a picture behind the dashboard." },
];

const CATALOGUE = [
  {
    id: "picture-in-picture", name: "Picture in picture", version: "1.0.0", author: "oliverbravery",
    description: "Puts a pop-out button on every monitor that floats its camera above your other windows.",
    icon: "icon.png", media: ["shots/monitor.png"],
    repo: "oliverbravery/PrintGuard", path: "plugins/picture-in-picture", ref: "a".repeat(40),
    permissions: ["state:read", "camera:view"], platforms: [], surfaces: ["monitor", "float"], digests: {},
  },
  {
    id: "alert-sounds", name: "Alert sounds", version: "1.0.0", author: "oliverbravery",
    description: "Sounds a horn, a bell or an alarm the moment a defect is caught, on the monitors you switch it on for.",
    icon: "icon.png", media: ["shots/settings.png"],
    repo: "oliverbravery/PrintGuard", path: "plugins/alert-sounds", ref: "c".repeat(40),
    permissions: ["state:read", "sound"], platforms: [], surfaces: ["settings"], digests: {},
  },
  {
    id: "progress-reports", name: "Progress reports", version: "1.0.1", author: "oliverbravery",
    description: "Sends how far a print has got and how many defects it has seen, as often as you ask, on the monitors you switch it on for.",
    icon: "icon.png", media: ["shots/settings.png"],
    repo: "oliverbravery/PrintGuard", path: "plugins/progress-reports", ref: "d".repeat(40),
    permissions: ["state:read", "alert:send"], platforms: [], surfaces: ["settings"], digests: {},
  },
  {
    id: "spotify", name: "Spotify", version: "1.0.1", author: "oliverbravery",
    description: "Puts the current cover behind the dashboard, with the track and the transport in a panel.",
    icon: "icon.png", media: ["shots/dashboard.jpg"],
    repo: "oliverbravery/PrintGuard", path: "plugins/spotify", ref: "e".repeat(40),
    permissions: ["net", "oauth", "background"], platforms: [], surfaces: ["panel"], digests: {},
  },
];

const NOW_PLAYING = {
  item: {
    name: "Test Pattern",
    artists: [{ name: "Bench Radio" }],
    album: { images: [{ url: "https://i.scdn.co/image/cover" }] },
  },
  is_playing: true,
};

function installed(id: string, name: string, permissions: string[], surfaces: string[], files: string[]) {
  return {
    id,
    manifest: {
      id, name, version: CATALOGUE.find((listed) => listed.id === id)!.version, description: "", author: "oliverbravery", homepage: "",
      icon: "icon.png", media: [],
      permissions, reasons: {}, surfaces, platforms: [], assets: [], urls: [],
      secrets: {}, provides: {}, consumes: [], oauth: {}, events: files.includes("panel.html") ? ["http"] : [], tick_s: 0,
    },
    files,
    digests: {},
    source: { kind: "github", repo: "oliverbravery/PrintGuard", path: `plugins/${id}`, ref: "a".repeat(40) },
    granted: permissions,
    config: {},
    secrets_set: ["oauth", "oauth_client_id"],
    verified: true,
    enabled: true,
    installed: NOW / 1000,
    failure: null,
  };
}

const INSTALLED = {
  id: "picture-in-picture",
  manifest: {
    id: "picture-in-picture", name: "Picture in picture", version: "1.0.0", author: "oliverbravery", homepage: "",
    icon: "icon.png", media: ["shots/monitor.png"],
    description: "Puts a pop-out button on every monitor that floats its camera above your other windows.",
    permissions: ["state:read", "camera:view"], reasons: {}, surfaces: ["monitor"], platforms: [], assets: [],
    urls: [], secrets: {}, provides: {}, consumes: [], oauth: {}, events: [], tick_s: 0,
  },
  files: ["plugin.js"], digests: {},
  source: { kind: "github", repo: "oliverbravery/PrintGuard", path: "plugins/picture-in-picture", ref: "a".repeat(40) },
  granted: ["state:read", "camera:view"], config: {}, secrets_set: [], verified: true, enabled: true, installed: NOW / 1000, failure: null,
}

interface Crop extends Omit<Scene, "name" | "theme"> {
  id: keyof typeof SHOT_SIZES;
  target: (page: Page) => Locator;
  pad?: number;
  tallest?: number;
}

interface Scene {
  name: string;
  plugins?: string[];
  width: number;
  height: number;
  theme: "dark" | "light";
  route?: string;
  customising?: boolean;
  dialog?: string;
  history?: Record<string, ScorePoint[]>;
  catalogue?: unknown[];
  prepare?: (page: Page) => Promise<void>;
  tuner?: boolean;
  mutate?: (engine: EngineState) => void;
}

const live = (e: EngineState) => {
  e.plugin_events = { http: ["tag", "status", "body"] };
  e.settings.theme = "glass";
  e.monitors = e.monitors.slice(0, 2);
  e.plugins = [
    installed("spotify", "Spotify", ["net", "oauth", "background"], ["panel"], ["panel.html"]),
    installed("picture-in-picture", "Picture in picture", ["state:read", "camera:view"], ["monitor"], ["plugin.js"]),
  ] as never;
};

const idlePrinters = (e: EngineState) => {
  e.printers[1] = { ...e.printers[1], device_state: idle };
};

const RECORDED = 1020;
const contextOf = (ts: number) =>
  [15, 60].filter((before) => ts - before >= NOW / 1000 - 5400).map((before) => ({ index: (ts - before - (NOW / 1000 - 5400)) / 5, ts: ts - before }));
const REVIEW_FRAMES = [
  ...[0.04, 0.06, 0.05, 0.07, 0.08, 0.11].map((score, index) => ({ id: `s${index}`, kind: "spaced" as const, score, ts: NOW / 1000 - 5400 + index * 600, action: "none", size: 41_000 })),
  ...[0.58, 0.66].map((score, index) => ({ id: `n${index}`, kind: "near" as const, score, ts: NOW / 1000 - 1500 + index * 300, action: "none", size: 43_000 })),
  { id: "a0", kind: "alert" as const, score: 0.91, ts: NOW / 1000 - 600, action: "pause", size: 44_000 },
].map((frame) => ({ ...frame, context: contextOf(frame.ts) }));
const REVIEW_TIMELINE = Array.from({ length: RECORDED }, (_, index) => [NOW / 1000 - 5400 + index * 5, index > RECORDED - 140 ? 0.62 + (index % 7) / 30 : 0.05 + (index % 11) / 100]);
const REVIEW = {
  id: "r1", monitor_id: "m2", started: NOW / 1000 - 5400, ended: NOW / 1000 - 300, status: "ready" as const,
  frames: REVIEW_FRAMES.length, bytes: 373_000, alerts: 1, chosen: 0, sent: 0, code: null, retry_at: null,
  recording: { frames: RECORDED, bytes: 17_400 * RECORDED, expires: NOW / 1000 - 300 + 7 * 86_400 },
};

async function openReview(page: Page): Promise<void> {
  await page.evaluate(
    ({ review, frames, timeline, pictures }) => {
      (window as unknown as { __pg: { setState: (s: unknown) => void } }).__pg.setState({
        reviewData: { [review.id]: { ...review, frames, timeline } },
        snapshotCache: {
          ...Object.fromEntries(frames.map((frame) => [frame.id, frame.score > 0.5 ? pictures.defect : pictures.healthy])),
          ...Object.fromEntries(frames.flatMap((frame) => frame.context.map((context) => [`${review.id}:${context.index}`, frame.score > 0.5 ? pictures.defect : pictures.healthy]))),
          [`${review.id}:${timeline.length - 1}`]: pictures.defect,
        },
      });
    },
    { review: REVIEW, frames: REVIEW_FRAMES, timeline: REVIEW_TIMELINE, pictures: FRAMES },
  );
  await page.getByRole("button", { name: /^Something went wrong in/ }).last().click();
  await page.getByRole("button", { name: /^Something went wrong in/ }).nth(-2).click();
}

const HISTORY_SNAPS = [0.86, 0.91, 0.78].map((score, index) => ({ id: `h${index}`, ts: NOW / 1000 - 120 - index * 1500, score, action: index === 2 ? "none" : "pause" }));
const HISTORY = {
  now: NOW / 1000,
  buckets: Array.from({ length: 60 }, (_, minute) => minute)
    .filter((minute) => minute < 22 || minute > 27)
    .map((minute) => {
      const avg = minute < 50 ? 0.14 + 0.05 * Math.sin(minute / 4) : 0.2 + (minute - 50) * 0.07;
      return { t: Math.floor(NOW / 60_000) * 60 - (59 - minute) * 60, n: 300, sum: avg * 300, min: avg - 0.05, max: avg + 0.1, defects: avg > 0.5 ? Math.round((avg - 0.4) * 300) : 0, watched: 60 };
    }),
  snaps: HISTORY_SNAPS,
  alerts: HISTORY_SNAPS.map(({ ts, score, action }) => ({ ts, score, action })),
  stats: { current: 0.86, avg: 0.21, max: 0.91, defect_pct: 6, inferences: 16_200, alerts: 3, watch_min: 54 },
};
const PRINTS_KEPT = [{ ...REVIEW, id: "r0", started: REVIEW.started - 172_800, ended: REVIEW.ended - 172_800, status: "sent" as const, frames: 12, sent: 12, recording: null }, REVIEW];

async function openHistory(page: Page): Promise<void> {
  await page.evaluate(
    ({ history, picture }) => {
      (window as unknown as { __pg: { setState: (s: unknown) => void } }).__pg.setState({
        historyData: { m2: history },
        snapshotCache: Object.fromEntries(history.snaps.map((snap) => [snap.id, picture])),
      });
    },
    { history: HISTORY, picture: FRAMES.defect },
  );
  await page.getByRole("button", { name: /^Snapshot at/ }).first().waitFor();
}

const SCENES: Scene[] = [
  { name: "review", width: 1360, height: 860, theme: "dark", route: "/monitors/m2/review/r1", mutate: (e) => void (e.reviews = [REVIEW]), prepare: openReview },
  { name: "history", width: 1360, height: 860, theme: "dark", route: "/monitors/m2/history", mutate: (e) => void (e.reviews = PRINTS_KEPT), prepare: openHistory },
  { name: "camera-editor", width: 1360, height: 760, theme: "dark", route: "/cameras/c1" },
  { name: "settings-storage", width: 1360, height: 860, theme: "dark", route: "/settings/storage", mutate: (e) => void (e.reviews = PRINTS_KEPT) },
  { name: "settings-detection", width: 1360, height: 1240, theme: "dark", route: "/settings/detection" },

  { name: "dashboard", width: 1360, height: 900, theme: "dark", route: "/monitors/m2" },
  { name: "dashboard-light", width: 1360, height: 900, theme: "light", route: "/monitors/m2" },
  { name: "printer-detail", width: 1360, height: 880, theme: "dark", route: "/monitors/m1" },
  { name: "prints", width: 390, height: 844, theme: "dark", route: "/prints", mutate: idlePrinters },
  { name: "print-viewer", width: 1360, height: 860, theme: "dark", route: "/prints/f1", mutate: idlePrinters },
  {
    name: "customise", width: 1360, height: 900, theme: "dark", customising: true,
    mutate: (e) => {
      e.settings.layout = {
        monitors: { order: [], pinned: ["m1"], hidden: ["m3"] },
      };
    },
  },
  {
    name: "plugins", width: 1360, height: 860, theme: "dark", route: "/settings/plugins", catalogue: CATALOGUE,
    mutate: (e) => {
      e.plugins = [INSTALLED as never];
    },
  },
  {
    name: "plugin-page", width: 1360, height: 900, theme: "dark", route: "/settings/plugins/spotify", catalogue: CATALOGUE,
    prepare: async (page) => {
      await page.waitForTimeout(700);
      await page.waitForFunction(() => Array.from(document.images).every((i) => i.complete));
    },
  },
  { name: "plugins-live", width: 1360, height: 900, theme: "dark", plugins: ["spotify", "picture-in-picture"], mutate: live },
  { name: "glass", width: 1360, height: 900, theme: "dark", plugins: ["spotify", "picture-in-picture"], tuner: true, mutate: live },
];

const surfaces = (e: EngineState) => {
  e.plugins = [
    installed("alert-sounds", "Alert sounds", ["state:read", "sound"], ["settings"], ["plugin.js"]),
    installed("progress-reports", "Progress reports", ["state:read", "alert:send"], ["settings"], ["plugin.js", "worker.js"]),
  ] as never;
};

const stoodDown = (e: EngineState) => {
  e.monitors = [
    { ...e.monitors[1], alert: null, watching: true },
    { ...e.monitors[2], name: "Ender 3 V3", printer_id: "p2", detecting: false, watching: false },
  ];
  e.printers[1] = { ...e.printers[1], device_state: idle };
  e.cameras[2] = { ...e.cameras[2], name: "Garage - Ender", inferring: false, target_fps: 0, achieved_fps: 0, in_use: false };
};

const NOTIFIERS = [
  {
    id: "ntfy", label: "ntfy", docs_url: "https://docs.ntfy.sh/publish/", setup_url: "https://docs.ntfy.sh/subscribe/phone/",
    setup_hint: "Subscribe to your topic in the ntfy app to receive alerts. Use a hard-to-guess name, anyone with it can read; protected topics need an access token.",
    schema: {
      properties: {
        url: { type: "string", title: "Topic URL", secret: true, placeholder: "https://ntfy.sh/my-printers" },
        token: { type: "string", title: "Access token (optional)", secret: true, placeholder: "Leave blank for open topics" },
      },
      required: ["url"],
    },
  },
  {
    id: "pushover", label: "Pushover", docs_url: "https://pushover.net/api", setup_url: "https://pushover.net/apps/build",
    setup_hint: "Create an application at pushover.net/apps/build for its API token. Your user key is on the Pushover dashboard, and the app is a one-off purchase per platform.",
    schema: {
      properties: {
        api_token: { type: "string", title: "Application API token", secret: true, placeholder: "From pushover.net/apps/build" },
        user_key: { type: "string", title: "User key", secret: true, placeholder: "From your Pushover dashboard" },
        priority: {
          type: "string", title: "Priority (applies to every notice)", default: "1", enum: ["-2", "-1", "0", "1"],
          enum_labels: ["Lowest - no notification, badge only", "Low - notifies without a sound", "Normal - respects your quiet hours", "High - bypasses your quiet hours"],
        },
      },
      required: ["api_token", "user_key"],
    },
  },
  {
    id: "telegram", label: "Telegram", docs_url: "https://core.telegram.org/bots/api", setup_url: "https://core.telegram.org/bots/tutorial",
    setup_hint: "Create a bot with @BotFather to get its token, then message the bot and read your chat ID from @userinfobot.",
    schema: {
      properties: {
        bot_token: { type: "string", title: "Bot token", secret: true, placeholder: "From @BotFather" },
        chat_id: { type: "string", title: "Chat ID", placeholder: "From @userinfobot, e.g. 123456789" },
      },
      required: ["bot_token", "chat_id"],
    },
  },
  {
    id: "discord", label: "Discord", docs_url: "https://discord.com/developers/docs/resources/webhook#execute-webhook",
    setup_url: "https://support.discord.com/hc/en-us/articles/228383668-Intro-to-Webhooks",
    setup_hint: "Create a webhook under Server Settings > Integrations > Webhooks and copy its URL.",
    schema: { properties: { webhook_url: { type: "string", title: "Webhook URL", secret: true, placeholder: "https://discord.com/api/webhooks/…" } }, required: ["webhook_url"] },
  },
];

const DESK = { width: 1000, height: 820 } as const;

const CROPS: Crop[] = [
  {
    id: "alert", ...DESK, width: 1360, height: 900, pad: 0,
    mutate: (e) => {
      e.monitors = e.monitors.slice(0, 2);
    },
    route: "/monitors/m2",
    target: (page) => page.getByRole("region", { name: /selected monitor$/ }),
  },
  {
    id: "standby", ...DESK, pad: 0, mutate: stoodDown, history: { m3: series(() => 0) },
    target: (page) => page.locator("main li").nth(1),
  },
  {
    id: "checklist", ...DESK, height: 1000,
    mutate: (e) => {
      e.cameras = [];
      e.printers = [];
      e.monitors = [];
    },
    target: (page) => page.getByRole("heading", { name: "Get PrintGuard watching" }).locator("xpath=../.."),
  },
  {
    id: "cameras", ...DESK, route: "/cameras", pad: 0, tallest: 210,
    target: (page) => page.getByRole("tablist", { name: "Camera groups" }).locator("xpath=../.."),
  },
  {
    id: "tuning", ...DESK, route: "/monitors/m1", pad: 0,
    prepare: (page) => page.getByRole("tab", { name: "Tune" }).click(),
    target: (page) => page.getByRole("tabpanel", { name: "Tune" }),
  },
  {
    id: "printers", ...DESK, height: 1000, route: "/printers/p1", pad: 0, tallest: 440,
    target: (page) => page.locator("main"),
  },
  {
    id: "prints", ...DESK, height: 1000, route: "/prints/f1", pad: 0, mutate: idlePrinters,
    target: (page) => page.locator("main"),
  },
  {
    id: "alerts", ...DESK, height: 1200, route: "/settings/alerts",
    target: (page) => page.getByRole("region", { name: "Alerts" }),
    mutate: (e) => {
      e.notifiers = NOTIFIERS as never;
      e.settings.notifiers = { ntfy: {} };
      e.secrets_set = { notifiers: { ntfy: ["url"] }, mqtt: [] };
    },
  },
  {
    id: "customise", ...DESK, height: 1000, customising: true, pad: 0,
    target: (page) => page.locator("main section").filter({ has: page.getByRole("heading", { name: /^Fleet/ }) }),
  },
  {
    id: "plugins", ...DESK, height: 1600, route: "/settings/plugins", catalogue: CATALOGUE,
    target: (page) => page.getByRole("region", { name: "Plugins" }),
    mutate: (e) => {
      e.plugins = [INSTALLED as never];
    },
  },
];

function png(width: number, height: number, inside: (x: number, y: number) => boolean): Buffer {
  const rows: Buffer[] = [];
  for (let y = 0; y < height; y++) {
    const row = Buffer.alloc(1 + width * 4);
    for (let x = 0; x < width; x++) {
      if (inside(x, y)) row.set([255, 77, 0, 255], 1 + x * 4);
    }
    rows.push(row);
  }
  const chunk = (kind: string, data: Buffer) => {
    const head = Buffer.concat([Buffer.from(kind), data]);
    const crc = Buffer.alloc(4);
    crc.writeUInt32BE(crc32(head));
    const length = Buffer.alloc(4);
    length.writeUInt32BE(data.length);
    return Buffer.concat([length, head, crc]);
  };
  const header = Buffer.alloc(13);
  header.writeUInt32BE(width, 0);
  header.writeUInt32BE(height, 4);
  header.set([8, 6, 0, 0, 0], 8);
  return Buffer.concat([
    Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]),
    chunk("IHDR", header),
    chunk("IDAT", deflateSync(Buffer.concat(rows))),
    chunk("IEND", Buffer.alloc(0)),
  ]);
}

function crc32(data: Buffer): number {
  let crc = 0xffffffff;
  for (const byte of data) {
    crc ^= byte;
    for (let bit = 0; bit < 8; bit++) crc = crc & 1 ? (crc >>> 1) ^ 0xedb88320 : crc >>> 1;
  }
  return (crc ^ 0xffffffff) >>> 0;
}

const THUMBNAILS: Record<string, Buffer> = {
  f1: png(220, 124, (x, y) => Math.abs(x - 110) < 34 + 16 * Math.sin(y / 18) && y > 10 && y < 114),
  f2: png(220, 124, (x, y) => (y > 30 && y < 50 && x > 40 && x < 180) || (x > 40 && x < 62 && y > 30 && y < 100)),
  f3: png(220, 124, (x, y) => Math.abs(Math.hypot(x - 110, y - 62) - 40) < 9 && !(x > 130 && Math.abs(y - 62) < 14)),
};

function spiralVase(): string {
  const lines = ["; generated by PrusaSlicer 2.8.1", "G28", "M83"];
  let z = 0.2;
  let e = 0;
  for (let layer = 0; layer < 140; layer++) {
    const r = 24 + 9 * Math.sin(layer / 14);
    lines.push(";LAYER_CHANGE", `G1 Z${z.toFixed(2)} F600`);
    for (let step = 0; step <= 360; step += 8) {
      const a = (step * Math.PI) / 180;
      const x = (110 + r * Math.cos(a)).toFixed(2);
      const y = (110 + r * Math.sin(a)).toFixed(2);
      if (step === 0) lines.push(`G0 X${x} Y${y} F6000`);
      else {
        e += 0.04;
        lines.push(`G1 X${x} Y${y} E${e.toFixed(4)} F1200`);
      }
    }
    z += 0.2;
  }
  return lines.join("\n");
}

const SPIRAL_VASE = spiralVase();

function pluginSources(id: string): Record<string, string> {
  const dir = resolve(here, "../../plugins", id);
  return Object.fromEntries(
    ["plugin.js", "worker.js", "panel.html"]
      .filter((file) => existsSync(resolve(dir, file)))
      .map((file) => [file, readFileSync(resolve(dir, file), "utf8")]),
  );
}

async function stage(browser: Browser, scene: Scene): Promise<{ page: Page; close: () => Promise<void> }> {
  const built = engine();
  scene.mutate?.(built);
  const context = await browser.newContext({
    viewport: { width: scene.width, height: scene.height },
    deviceScaleFactor: 2,
    colorScheme: scene.theme,
  });
  const page = await context.newPage();
  await page.addInitScript(() => {
    class UnconnectedSocket extends EventTarget {
      readyState = 0;
      send(): void {}
      close(): void {}
    }
    (window as unknown as { WebSocket: unknown }).WebSocket = UnconnectedSocket;
    Object.defineProperty(Document.prototype, "pictureInPictureEnabled", { get: () => true, configurable: true });
  });
  await page.route("**/api/prints/*/thumbnail", async (route) => {
    const id = new URL(route.request().url()).pathname.split("/").at(-2)!;
    if (THUMBNAILS[id]) await route.fulfill({ contentType: "image/png", body: THUMBNAILS[id] });
    else await route.fulfill({ status: 404, body: "" });
  });
  await page.route("**/api/prints/*/gcode", async (route) => {
    await route.fulfill({ contentType: "text/plain", body: SPIRAL_VASE });
  });
  await page.route("https://raw.githubusercontent.com/**", async (route) => {
    const wanted = new URL(route.request().url()).pathname.split("/").slice(4).join("/");
    const local = resolve(here, "../..", wanted);
    if (wanted.startsWith("plugins/") && existsSync(local)) await route.fulfill({ path: local });
    else await route.fulfill({ status: 404, body: "" });
  });
  await page.goto(`/#${scene.route ?? "/"}`);
  await page.evaluate(
    ({ state, theme }) => {
      document.documentElement.dataset.theme = theme;
      document.documentElement.style.colorScheme = theme;
      (window as unknown as { __pg: { setState: (s: unknown) => void } }).__pg.setState(state);
    },
    {
      theme: scene.theme,
      state: {
        phase: "ready", engine: built, history: { ...history, ...scene.history },
        customising: scene.customising ?? false, dialog: scene.dialog ?? null, catalogue: scene.catalogue ?? null,
        ...(scene.plugins ? { link: null } : {}),
      },
    },
  );
  if (scene.plugins) await runPlugins(page, scene.plugins);
  await page.waitForSelector(scene.dialog ? "dialog" : "main h1");
  if (scene.route?.startsWith("/prints/")) await page.waitForSelector("main input[type=range]");
  await page.addStyleTag({ content: "*,*::before,*::after{animation:none!important;transition:none!important;scroll-behavior:auto!important}" });
  await page.evaluate((frames) => {
    for (const el of document.querySelectorAll<HTMLElement>(".feed")) {
      const img = document.createElement("img");
      img.src = el.dataset.camera === "c2" ? frames.defect : frames.healthy;
      img.style.cssText = "position:absolute;inset:0;width:100%;height:100%;object-fit:cover;z-index:3";
      el.appendChild(img);
    }
  }, FRAMES);
  if (scene.tuner) await page.evaluate(() => document.getElementById("glass-tuner")?.showPopover());
  await page.evaluate(async () => {
    await document.fonts.ready;
  });
  await page.waitForFunction(() => Array.from(document.images).every((i) => i.complete));
  await page.waitForTimeout(200);
  return { page, close: () => context.close() };
}

async function capture(browser: Browser, scene: Scene): Promise<void> {
  const { page, close } = await stage(browser, scene);
  if (scene.prepare) await scene.prepare(page);
  await page.screenshot({ path: asset(`${scene.name}.png`) });
  await close();
}

async function captureCrop(browser: Browser, crop: Crop, theme: "dark" | "light"): Promise<void> {
  const { page, close } = await stage(browser, { ...crop, name: crop.id, theme });
  if (crop.prepare) await crop.prepare(page);
  await page.addStyleTag({ content: "*{outline:none!important}" });
  await crop.target(page).scrollIntoViewIfNeeded();
  const box = (await crop.target(page).boundingBox())!;
  const pad = crop.pad ?? 10;
  const shot = await page.screenshot({
    path: guideShot(`${crop.id}-${theme}.jpg`),
    quality: 90,
    clip: {
      x: Math.max(0, box.x - pad),
      y: Math.max(0, box.y - pad),
      width: Math.min(crop.width - Math.max(0, box.x - pad), box.width + pad * 2),
      height: Math.min(crop.height - Math.max(0, box.y - pad), crop.tallest ?? box.height + pad * 2),
    },
  });
  expect(jpegSize(shot), `SHOT_SIZES.${crop.id} in src/guideShots.ts`).toEqual(SHOT_SIZES[crop.id]);
  await close();
}

function jpegSize(jpeg: Buffer): number[] {
  for (let at = 2; at < jpeg.length; at += 2 + jpeg.readUInt16BE(at + 2)) {
    if (jpeg[at + 1] >= 0xc0 && jpeg[at + 1] <= 0xc2) return [jpeg.readUInt16BE(at + 7), jpeg.readUInt16BE(at + 5)];
  }
  throw new Error("no JPEG frame header");
}

async function runPlugins(page: import("@playwright/test").Page, ids: string[]): Promise<void> {
  const sources = Object.fromEntries(ids.map((id) => [id, pluginSources(id)]));
  await page.evaluate((files) => {
    const win = window as any;
    const sent: any[] = [];
    win.__pg.setState({ link: { send: (cmd: any) => sent.push(cmd), close() {} } });
    win.__pgEvent({ event: "state", ...win.__pg.getState().engine });
    for (const [id, code] of Object.entries(files)) {
      const asked = sent.find((cmd) => cmd.cmd === "plugin.code" && cmd.id === id);
      win.__pgEvent({ event: "plugin_code", id, sources: code, assets: {}, req_id: asked?.req_id });
    }
  }, sources);
  await page.waitForTimeout(600);
  const cover = await page.evaluate(() => {
    const canvas = document.createElement("canvas");
    canvas.width = canvas.height = 300;
    const paint = canvas.getContext("2d")!;
    const wash = paint.createLinearGradient(0, 0, 300, 300);
    wash.addColorStop(0, "#ff5a1f");
    wash.addColorStop(0.55, "#7b1fa2");
    wash.addColorStop(1, "#0b3b8f");
    paint.fillStyle = wash;
    paint.fillRect(0, 0, 300, 300);
    paint.fillStyle = "rgba(255,255,255,0.16)";
    for (let ring = 0; ring < 5; ring++) {
      paint.beginPath();
      paint.arc(150, 150, 30 + ring * 26, 0, Math.PI * 2);
      paint.lineWidth = 10;
      paint.strokeStyle = "rgba(255,255,255,0.16)";
      paint.stroke();
    }
    return canvas.toDataURL("image/jpeg", 0.9).split(",")[1];
  });
  await page.evaluate(
    ({ playing, art }) => {
      const win = window as any;
      win.__pgEvent({ event: "http", id: "spotify", tag: "player", status: 200, body: playing });
      win.__pgEvent({ event: "http", id: "spotify", tag: "cover", status: 200, body: art });
    },
    { playing: NOW_PLAYING, art: cover },
  );
  await page.waitForTimeout(900);
}

for (const scene of SCENES) {
  test(scene.name, async ({ browser }) => {
    await capture(browser, scene);
  });
}

const pluginShot = (id: string, name: string) => resolve(here, "../../plugins", id, "shots", name);

interface PluginShot {
  id: string;
  file: string;
  scene: Omit<Scene, "name" | "theme">;
  target?: (page: Page) => Locator;
  prepare?: (page: Page) => Promise<void>;
  jpeg?: boolean;
}

const PLUGIN_SHOTS: PluginShot[] = [
  {
    id: "spotify",
    file: "dashboard.jpg",
    jpeg: true,
    scene: { width: 1200, height: 900, plugins: ["spotify", "picture-in-picture"], mutate: live },
  },
  {
    id: "picture-in-picture",
    file: "monitor.png",
    scene: { width: 1200, height: 700, plugins: ["spotify", "picture-in-picture"], mutate: live },
    target: (page) => page.getByRole("region", { name: /selected monitor$/ }),
  },
  {
    id: "alert-sounds",
    file: "settings.png",
    scene: { width: 1000, height: 1400, route: "/monitors/m1", plugins: ["alert-sounds", "progress-reports"], mutate: surfaces },
    prepare: async (page) => {
      await page.getByRole("tab", { name: "Configure" }).click();
      await page.getByRole("switch", { name: "Sound an alert" }).click();
      await page.waitForTimeout(500);
    },
    target: (page) => page.getByRole("heading", { name: "Alert sounds", level: 3 }).locator(".."),
  },
  {
    id: "progress-reports",
    file: "settings.png",
    scene: { width: 1000, height: 1400, route: "/monitors/m1", plugins: ["alert-sounds", "progress-reports"], mutate: surfaces },
    prepare: async (page) => {
      await page.getByRole("tab", { name: "Configure" }).click();
      await page.getByRole("switch", { name: "Send progress reports" }).click();
      await page.waitForTimeout(500);
    },
    target: (page) => page.getByRole("heading", { name: "Progress reports", level: 3 }).locator(".."),
  },
];

async function capturePluginShot(browser: Browser, shot: PluginShot): Promise<void> {
  const { page, close } = await stage(browser, { ...shot.scene, name: `plugin-${shot.id}`, theme: "dark" });
  if (shot.prepare) await shot.prepare(page);
  const kind = shot.jpeg ? ({ type: "jpeg", quality: 88 } as const) : {};
  if (shot.target) await shot.target(page).screenshot({ path: pluginShot(shot.id, shot.file), ...kind });
  else await page.screenshot({ path: pluginShot(shot.id, shot.file), ...kind });
  await close();
}

for (const shot of PLUGIN_SHOTS) {
  test(`plugin shot ${shot.id}`, async ({ browser }) => {
    await capturePluginShot(browser, shot);
  });
}

for (const crop of CROPS) {
  for (const theme of ["dark", "light"] as const) {
    test(`guide ${crop.id} ${theme}`, async ({ browser }) => {
      await captureCrop(browser, crop, theme);
    });
  }
}
