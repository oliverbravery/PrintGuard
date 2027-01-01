import type { DetectorId, ModelId } from "./models";

export interface Crop {
  x: number;
  y: number;
  w: number;
  h: number;
}

export interface CameraSource {
  kind: string;
  device_id?: string;
  path?: string;
  url?: string;
  host?: string;
  label?: string;
}

export interface InferenceResult {
  prediction: "success" | "failure";
  defect_score: number;
}

export interface Camera {
  id: string;
  name: string;
  source: CameraSource;
  printer_id?: string | null;
  declared?: boolean;
  max_fps: number;
  detect_fps: number;
  brightness: number;
  contrast: number;
  sharpness: number;
  crop: Crop | null;
  rotation: number;
  target_fps: number;
  achieved_fps: number;
  inferring: boolean;
  in_use: boolean;
  online: boolean;
  standby: boolean;
  reason?: string | null;
  last_result: InferenceResult | null;
}

export interface Heater {
  actual: number;
  target: number;
}

export interface DeviceState {
  layer?: number;
  layers?: number;
  status: string;
  progress: number;
  job: string | null;
  remaining_s: number | null;
  nozzle: Heater | null;
  bed: Heater | null;
  outcome: "finished" | "cancelled" | "error" | null;
}

export interface PreheatPreset {
  name: string;
  nozzle: number;
  bed: number;
}

export interface Printer {
  id: string;
  name: string;
  provider: string;
  model: string;
  config: Record<string, string>;
  secrets_set?: string[];
  device_state?: DeviceState | null;
  online: boolean;
}

export interface PrintMeta {
  slicer?: string | null;
  time_s?: number | null;
  filament_g?: number | null;
  filament_mm?: number | null;
  printer_model?: string | null;
  nozzle?: number | null;
  bed?: number | null;
}

export interface PrintFile {
  id: string;
  name: string;
  filename: string;
  ext: string;
  size: number;
  printer_ids: string[];
  uploaded: number;
  meta: PrintMeta;
  thumbnail: string | null;
}

export interface Alert {
  score: number;
  action: string;
  unconfirmed?: boolean;
  ts: number;
}

export interface Verification {
  verifier: string;
  context_plugin?: string;
  verify?: boolean;
  identify?: boolean;
  timeout_s?: number;
}

export interface Monitor {
  id: string;
  name: string;
  camera_id: string;
  printer_id: string;
  enabled: boolean;
  override: boolean | null;
  threshold: number;
  effective_threshold: number;
  sensitivity_by_model?: Partial<Record<DetectorId, number>>;
  consecutive: number;
  standard_vote?: boolean;
  notify: boolean;
  on_defect: "none" | "pause" | "cancel";
  cooldown_s: number;
  pause_on_camera_loss: boolean;
  verification?: Verification;
  last_verification?: "confirmed" | "dismissed" | "unsure" | "timeout" | "unavailable";
  alert?: Alert | null;
  detecting?: boolean;
  wants_detection?: boolean;
  watching?: boolean;
  result?: ScorePoint | null;
}

export interface HistoryBucket {
  t: number;
  n: number;
  sum: number;
  min: number;
  max: number;
  defects: number;
  watched: number;
}

export interface Snapshot {
  diagnosis?: { failure_type: string; reason: string };
  id: string;
  ts: number;
  score: number;
  action: string;
  unconfirmed?: boolean;
}

export interface ContextFrame {
  index: number;
  ts: number;
}

export type FrameLabel = "good" | "failure";

export interface ReviewFrame extends Omit<Snapshot, "action"> {
  action?: string;
  context?: ContextFrame[];
  kind: "alert" | "streak" | "spike" | "near" | "spaced" | "added";
  label?: FrameLabel;
  detected?: boolean | null;
  alert?: string;
  standard_vote?: boolean;
  streak?: number;
  consecutive?: number;
  size: number;
}

export interface RecordingSummary {
  frames: number;
  bytes: number;
  expires: number | null;
}

export interface ReviewSummary {
  id: string;
  monitor_id: string;
  started: number;
  ended: number | null;
  status: "running" | "ready" | "dismissed" | "skipped" | "queued" | "sent";
  frames: number;
  bytes: number;
  alerts: number;
  recording: RecordingSummary | null;
  chosen: number;
  sent: number;
  code: string | null;
  retry_at: number | null;
  needs_review?: boolean;
}

export interface Review extends Omit<ReviewSummary, "frames"> {
  bed?: { id: string; ts: number; capture_stage: "before" | "preparing" | "finished" | "recording" | "manual" } | null;
  frames: ReviewFrame[];
  timeline: [number, number][];
}

export interface HistoryAlert {
  ts: number;
  score: number;
  action: string;
}

export interface HistoryStats {
  current: number;
  avg: number;
  min: number;
  max: number;
  inferences: number;
  defect_frames: number;
  defect_pct: number;
  alerts: number;
  watch_min: number;
  snaps: number;
}

export interface MonitorHistory {
  now: number;
  buckets: HistoryBucket[];
  snaps: Snapshot[];
  alerts: HistoryAlert[];
  stats: Partial<HistoryStats>;
}

export interface SchemaProperty {
  type: string;
  title: string;
  format?: string;
  secret?: boolean;
  placeholder?: string;
  enum?: string[];
  enum_labels?: string[];
  default?: string;
}

export type AdapterConfig = Record<string, string | null>;

export interface AdapterMeta {
  id: string;
  label: string;
  docs_url: string;
  desktop_only?: boolean;
  experimental?: boolean;
  setup_url?: string | null;
  setup_hint?: string | null;
  formats?: string[];
  heater_control?: boolean;
  schema: {
    properties: Record<string, SchemaProperty>;
    required?: string[];
  };
}

export interface MqttConfig {
  enabled?: boolean;
  host?: string;
  port?: number;
  username?: string;
  password?: string | null;
  tls?: boolean;
  base_topic?: string;
  discovery_prefix?: string;
}

export interface ApiToken {
  id: string;
  name: string;
  scope: "read" | "control" | "manage";
  hint: string;
  created: number;
}

export type ThemeBase = "dark" | "light";

export type ThemeTokenKey =
  | "ink0" | "ink1" | "ink2" | "ink3"
  | "line0" | "line1"
  | "text0" | "text1" | "text2"
  | "accent" | "ok" | "warn" | "bad";

export interface CustomTheme {
  id: string;
  name: string;
  base: ThemeBase;
  colors: Record<ThemeTokenKey, string>;
}

export interface Glass {
  opacity: number;
  tone: number;
}

export interface LayoutSection {
  order: string[];
  pinned: string[];
  hidden: string[];
}

export interface Layout {
  monitors: LayoutSection;
}

export interface Permission {
  id: string;
  label: string;
  description: string;
  risky?: boolean;
  urls?: boolean;
  channels?: boolean;
  commands?: string[];
  fields?: Record<string, string[]>;
}

export interface PluginManifest {
  id: string;
  name: string;
  version: string;
  description: string;
  author: string;
  homepage: string;
  icon?: string;
  media?: string[];
  permissions: string[];
  reasons: Record<string, string>;
  surfaces: ("panel" | "monitor" | "settings")[];
  platforms: string[];
  urls: string[];
  secrets: Record<string, string>;
  provides: Record<string, string>;
  consumes: string[];
  oauth: { authorize_url: string; token_url: string; register_url: string; scopes: string[]; label: string } | Record<string, never>;
  events: string[];
  tick_s: number;
}

export interface PluginRecord {
  id: string;
  manifest: PluginManifest;
  files: string[];
  digests: Record<string, string>;
  source: { kind: string; repo?: string; path?: string; ref?: string; branch?: string; filename?: string };
  granted: string[];
  config: Record<string, unknown>;
  secrets_set: string[];
  verified: boolean;
  enabled: boolean;
  installed: number;
  failure: string | null;
}

export interface CatalogueEntry {
  id: string;
  name: string;
  description?: string;
  author?: string;
  icon?: string;
  media?: string[];
  repo: string;
  path?: string;
  ref: string;
  version?: string;
  min_printguard?: string;
  supported?: boolean;
  permissions?: string[];
  surfaces?: string[];
  platforms?: string[];
  digests: Record<string, string>;
}

export interface PluginNode {
  type: string;
  value?: string;
  label?: string;
  tone?: string;
  muted?: boolean;
  camera_id?: string;
  asset?: string;
  secret?: boolean;
  kind?: string;
  placeholder?: string;
  on?: boolean;
  action?: string;
  arg?: unknown;
  options?: { value: string; label: string }[];
  children?: PluginNode[];
  title?: string;
  description?: string;
  image?: string;
  icon?: string;
  disabled?: boolean;
  actions?: PluginNode[];
}

export interface PluginTone {
  hz: number;
  ms: number;
  shape?: string;
  together?: boolean;
}

export interface PluginEffect {
  image?: string;
  tree?: unknown;
  action?: string;
  kind: string;
  cmd?: Record<string, unknown>;
  request?: Record<string, unknown>;
  text?: string;
  tones?: PluginTone[];
  asset?: string;
}

export interface EngineStats {
  inference_device: string;
  infer_ms: number;
  capacity_fps: number;
  checks_per_second: number;
  checks_per_second_minute: number;
}

export type Priority = "speed" | "balanced" | "accuracy";
export type DetectionProfile = "normal" | "fewer";

export interface InferenceConfig {
  provider: string;
  threads: number;
  workers: number;
  profile: DetectionProfile;
}

export interface BenchmarkCandidate {
  id: string;
  model: DetectorId;
  profile: DetectionProfile;
  config: InferenceConfig;
  checks_per_second: number;
  longest_ms: number;
  full_ms: number;
  extra_pct: number;
}

export interface Benchmark {
  status: "idle" | "running" | "downloading" | "done" | "cancelled" | "error";
  run_id?: string;
  progress?: number;
  downloading?: DetectorId | null;
  candidates?: BenchmarkCandidate[];
  recommendations?: Record<Priority, string | null>;
  skipped?: { model: DetectorId; provider?: string; reason: string }[];
  slowed?: boolean;
  error?: string | null;
}

export interface ModelFiles {
  installed: boolean;
  download_bytes: number;
  resumable: boolean;
  required_bytes: number;
  free_bytes: number;
  blocked: string | null;
  estimated_fps: number | null;
}

export interface BenchmarkDownloads {
  added_bytes: Partial<Record<DetectorId, number>>;
  choices: { models: DetectorId[]; download_bytes: number; required_bytes: number; fits: boolean }[];
}

export interface ModelInstall {
  model: ModelId;
  run_id: string;
  status: "downloading" | "done" | "cancelled" | "error";
  progress: number;
  error: string | null;
}

export type SavedPrintRates = [caught: number, flagged: number];

export interface DetectorInfo {
  recommended: number;
  profiles: Partial<Record<DetectionProfile, { extra_pct: number; rates: SavedPrintRates[] }>> & { normal: { extra_pct: number; rates: SavedPrintRates[] } };
}

export interface Detection {
  models: Record<DetectorId, DetectorInfo>;
  downloads: Record<ModelId, ModelFiles>;
  benchmark_downloads: BenchmarkDownloads;
  loaded: ModelId | null;
  install: ModelInstall | null;
  benchmark: Benchmark;
}

export interface UpdateRelease {
  version: string;
  name: string;
  notes: string;
  url: string;
  files_url: string;
  published_at: string | null;
}

export interface UpdateInfo {
  current: string;
  latest: string;
  available: boolean;
  download: string | null;
  checked_at: number;
  releases_url: string;
  ready: string | null;
}

export interface EngineState {
  host: string;
  version: string;
  update: UpdateInfo | null;
  installs_updates: boolean;
  cameras: Camera[];
  printers: Printer[];
  prints: PrintFile[];
  reviews: ReviewSummary[];
  feedback_hub: string | null;
  startup_warnings?: string[];
  monitors: Monitor[];
  settings: {
    notifiers: Record<string, Record<string, string>>;
    update_check: boolean;
    auto_update: boolean;
    skipped_version: string;
    whats_new_seen: string;
    mqtt?: MqttConfig;
    theme: string;
    themes: CustomTheme[];
    glass: Glass;
    layout?: Layout;
    model: ModelId;
    detection_priority?: Priority;
    inference?: InferenceConfig | null;
    inference_runtime: "auto" | "litert" | "onnx";
    catalogue_url: string;
    fault_grace_s: number;
    preheat: PreheatPreset[];
    feedback: "ask" | "off";
    bed_photos?: boolean;
    recording_days: 0 | 3 | 7 | 14;
  };
  secrets_set?: { notifiers: Record<string, string[]>; mqtt: string[] };
  tokens: ApiToken[];
  stats: EngineStats;
  detection: Detection;
  integrations: AdapterMeta[];
  notifiers: AdapterMeta[];
  plugins: PluginRecord[];
  plugin_permissions: Permission[];
  plugin_events: Record<string, string[]>;
  plugin_event_permissions: Record<string, string>;
  plugin_oauth_callback: string;
  plugin_platforms: Record<string, string>;
  plugin_assets: Record<string, string>;
}

export interface ScorePoint {
  ts: number;
  frame_ts: number;
  score: number;
}

export interface EngineLink {
  send(cmd: Record<string, unknown>): boolean;
}
