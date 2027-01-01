import type { Camera, EngineState, Monitor, PrintFile, Verification } from "./types";

export type OptimisticKind = "camera" | "monitor" | "verification" | "print" | "settings";

export interface OptimisticEntry {
  kind: OptimisticKind;
  id?: string;
  patch: Record<string, unknown>;
  unsent: Record<string, unknown>;
  sent: Record<string, string>;
}

const SENSITIVITY = "sensitivity_by_model";
const LEVEL = `${SENSITIVITY}:`;

export function patchFields(patch: Record<string, unknown>): Record<string, unknown> {
  const { [SENSITIVITY]: levels = {}, ...fields } = patch;
  return { ...fields, ...Object.fromEntries(Object.entries(levels as object).map(([model, level]) => [`${LEVEL}${model}`, level])) };
}

function withFields<T extends object>(record: T, fields: Record<string, unknown>): T {
  const merged = { ...record } as Record<string, unknown>;
  for (const [field, value] of Object.entries(fields)) {
    if (field.startsWith(LEVEL)) merged[SENSITIVITY] = { ...(merged[SENSITIVITY] as object), [field.slice(LEVEL.length)]: value };
    else merged[field] = value;
  }
  return merged as T;
}

export function withoutKeys<T>(record: Record<string, T>, keys: string[]): Record<string, T> {
  return Object.fromEntries(Object.entries(record).filter(([key]) => !keys.includes(key)));
}

export function settle(overlay: Record<string, OptimisticEntry>, reqId: string): Record<string, OptimisticEntry> {
  const settled: Record<string, OptimisticEntry> = {};
  for (const [key, entry] of Object.entries(overlay)) {
    const answered = Object.keys(entry.sent).filter((field) => entry.sent[field] === reqId);
    if (!answered.length) settled[key] = entry;
    else if (Object.keys(entry.patch).some((field) => !answered.includes(field)))
      settled[key] = { ...entry, patch: withoutKeys(entry.patch, answered), sent: withoutKeys(entry.sent, answered) };
  }
  return settled;
}

function withMonitorPatch(monitor: Monitor, patch: Partial<Monitor>): Monitor {
  const rebound = (["camera_id", "printer_id"] as const).some((key) => key in patch && patch[key] !== monitor[key]);
  return withFields({ ...monitor, ...(rebound && { verification: undefined, last_verification: undefined }) }, patch);
}

function withVerificationPatch(monitor: Monitor, { camera_id, printer_id, ...choice }: Partial<Monitor & Verification>): Monitor {
  if (camera_id !== monitor.camera_id || printer_id !== monitor.printer_id) return monitor;
  if (!monitor.verification && !("verifier" in choice)) return monitor;
  return { ...monitor, verification: { ...monitor.verification, ...choice } as Verification };
}

function withSettingsPatch(settings: EngineState["settings"], patch: Partial<EngineState["settings"]>): EngineState["settings"] {
  const switched = patch.model !== undefined && patch.model !== settings.model;
  return { ...settings, ...(switched && { inference: null }), ...patch };
}

export function applyOptimistic(engine: EngineState, overlay: Record<string, OptimisticEntry>): EngineState {
  let cameras = engine.cameras;
  let monitors = engine.monitors;
  let prints = engine.prints;
  let settings = engine.settings;
  for (const entry of Object.values(overlay)) {
    if (entry.kind === "camera") cameras = cameras.map((c) => (c.id === entry.id ? ({ ...c, ...entry.patch } as Camera) : c));
    else if (entry.kind === "monitor") monitors = monitors.map((m) => (m.id === entry.id ? withMonitorPatch(m, entry.patch) : m));
    else if (entry.kind === "verification") monitors = monitors.map((m) => (m.id === entry.id ? withVerificationPatch(m, entry.patch) : m));
    else if (entry.kind === "print") prints = prints.map((p) => (p.id === entry.id ? ({ ...p, ...entry.patch } as PrintFile) : p));
    else settings = withSettingsPatch(settings, entry.patch);
  }
  return { ...engine, cameras, monitors, prints, settings };
}

export function commandFor(entry: OptimisticEntry): Record<string, unknown> {
  if (entry.kind === "settings") return { cmd: "settings.update", patch: entry.patch };
  if (entry.kind === "verification") return { cmd: "monitor.verification", id: entry.id, ...entry.patch };
  return { cmd: `${entry.kind}.update`, id: entry.id, patch: withFields({}, entry.patch) };
}
