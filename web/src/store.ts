import { create } from "zustand";
import { releasePages, unseenReleases, type Release } from "./guide";
import { alertSummary } from "./history";
import { section } from "./layout";
import type { Finding } from "./lint";
import { log } from "./log";
import { applyOptimistic, commandFor, patchFields, settle, withoutKeys, type OptimisticEntry, type OptimisticKind } from "./optimistic";
import { createPluginRuntime } from "./pluginRuntime";
import { extOf, FORMATS, sendPrint, type PrintDraft } from "./prints";
import { recordedFrameKey } from "./review";
import { readStored, writeStored } from "./storage";
import { published, resumePublishers, stopPublishing } from "./stream";
import { applyTheme } from "./theme";
import { withPreview, type ParsedToolpath } from "./toolpath";
import type { AdapterConfig, Camera, CameraSource, CatalogueEntry, EngineLink, EngineState, LayoutSection, Monitor, MonitorHistory, PluginNode, Review, ScorePoint, UpdateRelease, Verification } from "./types";
import { openIn } from "./urls";
import { connectHub } from "./ws";

const HISTORY_LIMIT = 240;
const DOWNLOAD_URL_LIFETIME_MS = 60_000;
const UPDATE_DEBOUNCE_MS = 250;
const REMOVAL = /^(camera|monitor|print)\.remove$/;
const BOOT_DROPS_BEFORE_HINT = 3;
const HUB_NOT_ANSWERING = "The hub is not answering. Check the address, and that a proxy forwards WebSockets and the Origin header";
const INTRO_SEEN_KEY = "pg.intro.seen";
const UPDATE_OFFERED_KEY = "pg.update.offered";
const RECONNECTING = "The hub is reconnecting, so that wasn't sent. Try again in a moment.";
const updateTimers: Record<string, ReturnType<typeof setTimeout>> = {};

export function savedChannels(engine: EngineState | null): Record<string, AdapterConfig> {
  const withSecretsOnly = Object.fromEntries(Object.keys(engine?.secrets_set?.notifiers ?? {}).map((provider) => [provider, {}]));
  return { ...withSecretsOnly, ...engine?.settings.notifiers };
}

function appendScore(history: Record<string, ScorePoint[]>, monitorId: string, point: ScorePoint): Record<string, ScorePoint[]> {
  const points = history[monitorId] ?? [];
  if ((points.at(-1)?.ts ?? 0) >= point.ts) return history;
  return { ...history, [monitorId]: [...points, point].slice(-HISTORY_LIMIT) };
}

function scoringChanged(before: EngineState | null, now: EngineState, monitor: Monitor): boolean {
  const previous = before?.monitors.find(({ id }) => id === monitor.id);
  if (!before || !previous) return false;
  const profileOf = ({ settings }: EngineState) => settings.inference?.profile ?? "normal";
  return (
    before.settings.model !== now.settings.model ||
    profileOf(before) !== profileOf(now) ||
    previous.camera_id !== monitor.camera_id ||
    Boolean(previous.result && !monitor.result)
  );
}

function saveBase64(filename: string, base64: string, type: string) {
  const url = URL.createObjectURL(new Blob([Uint8Array.from(atob(base64), (char) => char.charCodeAt(0))], { type }));
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  anchor.click();
  setTimeout(() => URL.revokeObjectURL(url), DOWNLOAD_URL_LIFETIME_MS);
}

export interface Toast {
  id: number;
  kind: "info" | "alert" | "error";
  text: string;
}

export type DialogKind = "monitor" | "camera" | "printer" | "update" | "guide" | "intro" | "whats_new" | "report" | null;

export interface Upload {
  id: number;
  name: string;
  progress: number;
}

export interface StagedPrint {
  id: number;
  file: File;
}

interface PgStore {
  phase: "booting" | "ready";
  bootMsg: string;
  reconnecting: boolean;
  link: EngineLink | null;
  engine: EngineState | null;
  history: Record<string, ScorePoint[]>;
  discovered: CameraSource[] | null;
  discovering: boolean;
  printerTest: { target: string; ok: boolean; status?: string; error?: string } | null;
  testing: string | null;
  notifyTest: { target: string; ok: boolean; error?: string } | null;
  outcome: { req_id: string; error: string | null } | null;
  testingNotifier: string | null;
  reportResult: { ok: boolean; error?: string } | null;
  releases: UpdateRelease[];
  pending: Record<string, { req_id: string; cmd: string }>;
  toasts: Toast[];
  reviewData: Record<string, Review>;
  uploads: Upload[];
  staged: StagedPrint[];
  historyData: Record<string, MonitorHistory | null>;
  snapshotCache: Record<string, string>;
  dialog: DialogKind;
  whatsNew: Release[];
  createdToken: { name: string; secret: string } | null;
  customising: boolean;
  optimistic: Record<string, OptimisticEntry>;
  savedAt: Record<string, number>;
  pluginTrees: Record<string, PluginNode | null>;
  pluginFindings: Record<string, Finding[]>;
  background: { id: string; image: string } | null;
  pluginPanels: Record<string, { html: string; assets: Record<string, Blob> }>;
  pluginViews: Record<string, Record<string, PluginNode | null>>;
  pluginAssets: Record<string, Record<string, string>>;
  pluginFailures: Record<string, string>;
  catalogue: CatalogueEntry[] | null;
  pluginPages: Record<string, Record<string, string>>;
  pluginAct(id: string, action: string, arg: unknown, toPanel?: boolean): void;
  checkPlugin(id: string): void;
  mountPanel(id: string, container: HTMLElement | null): void;
  fetchCatalogue(): void;
  fetchPluginPage(id: string): void;
  installPlugin(source: Record<string, unknown>, zip?: string): boolean;
  setCustomising(on: boolean): void;
  mutateLayout(fn: (section: LayoutSection) => LayoutSection): void;
  resetLayout(): void;
  send(cmd: Record<string, unknown>): string | null;
  isPending(cmd: string, id?: string): boolean;
  updateCamera(id: string, patch: Record<string, unknown>): void;
  updateMonitor(id: string, patch: Record<string, unknown>): void;
  updateVerification(monitor: Monitor, patch: Partial<Verification>): void;
  updatePrint(id: string, patch: Record<string, unknown>): void;
  updateSettings(patch: Record<string, unknown>, scope?: string): void;
  flushUpdates(): void;
  discover(): void;
  openDialog(dialog: DialogKind): void;
  openWhatsNew(releases: Release[]): void;
  leavePage(sectionChanged: boolean): void;
  fetchHistory(monitorId: string): void;
  fetchReview(id: string): void;
  stagePrints(files: File[]): void;
  unstage(id: number): void;
  uploadPrint(draft: PrintDraft, thumbnailFrom: ParsedToolpath | null, signal: AbortSignal): Promise<void>;
  fetchSnapshot(monitorId: string, id: string): void;
  fetchRecordedFrame(reviewId: string, index: number): void;
  clearCreatedToken(): void;
  testPrinter(target: string, provider: string, config: AdapterConfig, id?: string): void;
  addPublishedCamera(name: string, path: string): void;
  testNotifier(target: string, provider: string, config: AdapterConfig): void;
  signIn(pluginId: string): void;
  toast(kind: Toast["kind"], text: string): void;
}

let toastSeq = 0;
let reqSeq = 0;
const TAB_ID = crypto.getRandomValues(new Uint32Array(1))[0].toString(36);
const nextReqId = () => `${TAB_ID}-${++reqSeq}`;
const issuedHere = (reqId: unknown) => typeof reqId === "string" && reqId.startsWith(`${TAB_ID}-`);
let uploadSeq = 0;
let resumed = false;
const toastedStartupWarnings = new Set<string>();

export const useStore = create<PgStore>((set, get) => {
  let droppedWhileBooting = 0;
  let lastSnapshot: EngineState | null = null;
  const publishRequests = new Map<string, string>();
  const signInTabs = new Map<string, Window | null>();
  const registeredPublishers = new Set<string>();

  const clearPending = (reqId?: string) => {
    if (reqId == null) return;
    set((s) => {
      const next = { ...s.pending };
      for (const [key, entry] of Object.entries(next)) {
        if (entry.req_id === reqId) delete next[key];
      }
      return { pending: next };
    });
  };

  const sendSilent = (cmd: Record<string, unknown>): string => {
    const req_id = nextReqId();
    get().link?.send({ ...cmd, req_id });
    return req_id;
  };

  const plugins = createPluginRuntime(get, set, sendSilent, RECONNECTING);

  const withDeviceState = (engine: EngineState, printerId: string, deviceState: EngineState["printers"][number]["device_state"]): EngineState => ({
    ...engine,
    printers: engine.printers.map((p) => (p.id === printerId ? { ...p, device_state: deviceState } : p)),
  });

  const flushKey = (key: string) => {
    delete updateTimers[key];
    const entry = get().optimistic[key];
    if (!entry) return;
    const reqId = sendSilent(commandFor({ ...entry, patch: entry.unsent }));
    const carried = Object.fromEntries(Object.keys(entry.unsent).map((field) => [field, reqId]));
    set((s) =>
      s.optimistic[key]
        ? { optimistic: { ...s.optimistic, [key]: { ...s.optimistic[key], unsent: {}, sent: { ...s.optimistic[key].sent, ...carried } } } }
        : s,
    );
  };

  const dropUpdate = (key: string) => {
    clearTimeout(updateTimers[key]);
    delete updateTimers[key];
    set((s) => ({ optimistic: withoutKeys(s.optimistic, [key]) }));
  };

  const queueUpdate = (key: string, kind: OptimisticKind, id: string | undefined, patch: Record<string, unknown>) => {
    const fields = patchFields(patch);
    set((s) => {
      const prev = s.optimistic[key];
      const entry: OptimisticEntry = {
        kind,
        id,
        patch: { ...(prev?.patch ?? {}), ...fields },
        unsent: { ...(prev?.unsent ?? {}), ...fields },
        sent: withoutKeys(prev?.sent ?? {}, Object.keys(fields)),
      };
      const optimistic = { ...s.optimistic, [key]: entry };
      const { [key]: _resaving, ...savedAt } = s.savedAt;
      return { optimistic, savedAt, engine: s.engine ? applyOptimistic(s.engine, optimistic) : s.engine };
    });
    clearTimeout(updateTimers[key]);
    updateTimers[key] = setTimeout(() => flushKey(key), UPDATE_DEBOUNCE_MS);
  };

  const stopUnregisteredPublishers = (cameras: Camera[]) => {
    for (const path of [...published.keys()]) {
      if (cameras.some((camera) => camera.source.path === path)) registeredPublishers.add(path);
      else if (registeredPublishers.delete(path)) stopPublishing(path);
    }
  };

  const dropInFlight = () => {
    plugins.dropInFlight();
    for (const path of publishRequests.values()) registeredPublishers.add(path);
    publishRequests.clear();
    for (const tab of signInTabs.values()) tab?.close();
    signInTabs.clear();
    set((s) => ({
      pending: {},
      discovering: false,
      testing: null,
      testingNotifier: null,
      reportResult: "report.send" in s.pending ? { ok: false, error: "the connection to the hub dropped" } : s.reportResult,
      optimistic: Object.fromEntries(Object.entries(s.optimistic).map(([key, entry]) => [key, { ...entry, unsent: entry.patch, sent: {} }])),
    }));
  };

  const resendUnsaved = () => {
    for (const key of Object.keys(get().optimistic)) {
      clearTimeout(updateTimers[key]);
      flushKey(key);
    }
    plugins.resendUnsaved();
  };

  const onEvent = (event: any) => {
    for (const plugin of get().engine?.plugins ?? []) {
      if (event.id !== undefined && event.id !== plugin.id) continue;
      if (plugin.enabled && plugin.manifest.events.includes(event.event)) plugins.forward(plugin.id, event);
    }
    switch (event.event) {
      case "state": {
        clearPending(event.req_id);
        publishRequests.delete(event.req_id);
        plugins.onStateAck(event.req_id);
        const server = event as EngineState;
        if (get().engine && get().engine!.version !== server.version) {
          location.reload();
          return;
        }
        const previousSnapshot = lastSnapshot;
        lastSnapshot = server;
        const optimistic = event.req_id == null ? get().optimistic : settle(get().optimistic, event.req_id);
        const acknowledged = Object.keys(get().optimistic).filter((key) => !(key in optimistic));
        const firstSnapshot = get().phase !== "ready";
        const firstRun = firstSnapshot && !readStored(INTRO_SEEN_KEY);
        const unseen = firstSnapshot && !firstRun ? unseenReleases(server) : [];
        const showWhatsNew = releasePages(server, unseen).length > 0;
        const ready = server.installs_updates ? server.update?.ready : null;
        const offerUpdate = Boolean(ready) && !firstRun && !showWhatsNew && !get().dialog && readStored(UPDATE_OFFERED_KEY) !== ready;
        if (offerUpdate) writeStored(UPDATE_OFFERED_KEY, ready!);
        const engine = Object.keys(optimistic).length ? applyOptimistic(server, optimistic) : server;
        let history = get().history;
        for (const monitor of server.monitors) {
          if (scoringChanged(previousSnapshot, server, monitor)) history = withoutKeys(history, [monitor.id]);
          if (monitor.result) history = appendScore(history, monitor.id, monitor.result);
        }
        applyTheme(engine.settings?.theme ?? "system", engine.settings?.themes ?? [], engine.settings?.glass);
        set((s) => ({
          engine,
          history,
          optimistic,
          outcome: issuedHere(event.req_id) ? { req_id: event.req_id, error: null } : s.outcome,
          phase: "ready",
          savedAt: { ...s.savedAt, ...Object.fromEntries(acknowledged.map((key) => [key, Date.now()])) },
          ...(firstRun
            ? { dialog: "intro" as const }
            : showWhatsNew
              ? { dialog: "whats_new" as const, whatsNew: unseen }
              : offerUpdate
                ? { dialog: "update" as const }
                : {}),
        }));
        if (showWhatsNew) sendSilent({ cmd: "settings.update", patch: { whats_new_seen: server.version } });
        for (const warning of server.startup_warnings ?? []) {
          if (toastedStartupWarnings.has(warning)) continue;
          toastedStartupWarnings.add(warning);
          get().toast("alert", warning);
        }
        stopUnregisteredPublishers(server.cameras);
        if (!resumed) {
          resumed = true;
          void resumePublishers(server.cameras, (reason) => get().toast("error", `publishing stopped: ${reason}`));
        }
        plugins.sync(engine);
        break;
      }
      case "plugin_page": {
        clearPending(event.req_id);
        set((s) => ({ pluginPages: { ...s.pluginPages, [event.id]: event.page ?? {} } }));
        break;
      }
      case "plugin_code":
        plugins.onCode(event.req_id, event.id, event.sources, event.assets ?? {});
        break;
      case "plugin_oauth": {
        clearPending(event.req_id);
        if (signInTabs.has(event.req_id)) openIn(signInTabs.get(event.req_id)!, event.url);
        signInTabs.delete(event.req_id);
        break;
      }
      case "plugin_effect":
        plugins.perform(event.id, [event.effect]);
        break;
      case "catalogue":
        clearPending(event.req_id);
        set({ catalogue: event.plugins });
        break;
      case "result":
        set((s) => ({ history: appendScore(s.history, event.monitor_id, { ts: event.ts, frame_ts: event.frame_ts, score: event.score }) }));
        break;
      case "alert": {
        const name = get().engine?.monitors.find((m) => m.id === event.monitor_id)?.name ?? "monitor";
        get().toast("alert", alertSummary(`Defect on ${name}, ${(event.score * 100).toFixed(0)}%`, event));
        break;
      }
      case "diagnosis":
        if (get().historyData[event.monitor_id]) get().fetchHistory(event.monitor_id);
        break;
      case "history":
        clearPending(event.req_id);
        set((s) => ({
          historyData: {
            ...s.historyData,
            [event.monitor_id]: { now: event.now, buckets: event.buckets, snaps: event.snaps, alerts: event.alerts, stats: event.stats },
          },
        }));
        break;
      case "review":
        clearPending(event.req_id);
        set((s) => ({ reviewData: { ...s.reviewData, [event.id]: event } }));
        break;
      case "review_sent":
        clearPending(event.req_id);
        break;
      case "snapshot":
        clearPending(event.req_id);
        set((s) => ({ snapshotCache: { ...s.snapshotCache, [event.id]: `data:image/jpeg;base64,${event.jpeg}` } }));
        break;
      case "recording_frame":
        clearPending(event.req_id);
        set((s) => ({ snapshotCache: { ...s.snapshotCache, [recordedFrameKey(event.id, event.index)]: `data:image/jpeg;base64,${event.jpeg}` } }));
        break;
      case "print_started": {
        clearPending(event.req_id);
        const engine = get().engine;
        const name = engine?.prints.find((p) => p.id === event.id)?.name ?? "print";
        const printer = engine?.printers.find((p) => p.id === event.printer_id)?.name ?? "printer";
        get().toast("info", `${name} sent to ${printer}`);
        break;
      }
      case "device": {
        clearPending(event.req_id);
        const { event: _kind, printer_id, req_id: _req, ...device_state } = event;
        if (lastSnapshot) lastSnapshot = withDeviceState(lastSnapshot, printer_id, device_state);
        set((s) => (s.engine ? { engine: withDeviceState(s.engine, printer_id, device_state) } : s));
        break;
      }
      case "discovered":
        if (issuedHere(event.req_id)) set({ discovered: event.sources, discovering: false });
        break;
      case "printer_test":
        if (issuedHere(event.req_id)) set((s) => ({ printerTest: { ...event, target: s.testing ?? "" }, testing: null }));
        break;
      case "notify_test":
        if (issuedHere(event.req_id)) set((s) => ({ notifyTest: { ...event, target: s.testingNotifier ?? "" }, testingNotifier: null }));
        break;
      case "report_sent":
        if (issuedHere(event.req_id)) set({ reportResult: event });
        break;
      case "releases":
        clearPending(event.req_id);
        set({ releases: event.releases });
        break;
      case "report_bundle":
        clearPending(event.req_id);
        if (!issuedHere(event.req_id)) break;
        saveBase64(event.filename, event.zip, "application/zip");
        get().toast("info", `Diagnostics saved as ${event.filename}`);
        break;
      case "token_created":
        set({ createdToken: { name: event.name, secret: event.token } });
        break;
      case "warning":
        get().toast(event.recovered ? "info" : "alert", event.message);
        break;
      case "error": {
        if (event.req_id != null && !issuedHere(event.req_id)) break;
        get().toast("error", event.message);
        const failed = Object.values(get().pending).find((entry) => entry.req_id === event.req_id)?.cmd;
        clearPending(event.req_id);
        if (publishRequests.has(event.req_id)) {
          stopPublishing(publishRequests.get(event.req_id)!);
          publishRequests.delete(event.req_id);
        }
        signInTabs.get(event.req_id)?.close();
        signInTabs.delete(event.req_id);
        plugins.onError(event.req_id);
        const optimistic = event.req_id != null ? settle(get().optimistic, event.req_id) : get().optimistic;
        const engine = lastSnapshot ? applyOptimistic(lastSnapshot, optimistic) : get().engine;
        if (engine) applyTheme(engine.settings?.theme ?? "system", engine.settings?.themes ?? [], engine.settings?.glass);
        set((s) => ({
          discovering: failed === "discover" ? false : s.discovering,
          testing: failed === "printer.test" ? null : s.testing,
          testingNotifier: failed === "notify.test" ? null : s.testingNotifier,
          outcome: event.req_id != null ? { req_id: event.req_id, error: event.message } : s.outcome,
          optimistic,
          engine,
        }));
        break;
      }
    }
  };

  window.addEventListener("pagehide", () => get().flushUpdates());

  (window as any).__pgEvent = onEvent;

  return {
    phase: "booting",
    bootMsg: "Connecting to hub",
    reconnecting: false,
    link: connectHub(
      onEvent,
      () => {
        dropInFlight();
        set({ reconnecting: false });
        resendUnsaved();
      },
      (wasUp) => {
        if (wasUp) {
          dropInFlight();
          set({ reconnecting: true });
        }
        if (get().phase === "booting" && ++droppedWhileBooting >= BOOT_DROPS_BEFORE_HINT) set({ bootMsg: HUB_NOT_ANSWERING });
      },
    ),
    engine: null,
    history: {},
    discovered: null,
    discovering: false,
    printerTest: null,
    testing: null,
    notifyTest: null,
    outcome: null,
    testingNotifier: null,
    reportResult: null,
    releases: [],
    pending: {},
    toasts: [],
    reviewData: {},
    uploads: [],
    staged: [],
    historyData: {},
    snapshotCache: {},
    dialog: null,
    whatsNew: [],
    createdToken: null,
    customising: false,
    optimistic: {},
    savedAt: {},
    pluginTrees: {},
    pluginViews: {},
    pluginFindings: {},
    background: null,
    pluginPanels: {},
    pluginAssets: {},
    pluginFailures: {},
    catalogue: null,
    pluginPages: {},

    pluginAct: plugins.act,

    fetchCatalogue() {
      get().send({ cmd: "plugin.catalogue" });
    },

    fetchPluginPage(id) {
      if (get().pluginPages[id] === undefined) get().send({ cmd: "plugin.page", id });
    },

    installPlugin(source, zip) {
      return get().send({ cmd: "plugin.install", source, ...(zip ? { zip } : {}) }) !== null;
    },

    mountPanel: plugins.mountPanel,
    checkPlugin: plugins.check,

    setCustomising(on) {
      set({ customising: on });
    },

    mutateLayout(fn) {
      const engine = get().engine;
      if (!engine) return;
      get().updateSettings({ layout: { monitors: fn(section(engine.settings.layout)) } });
    },

    resetLayout() {
      get().updateSettings({ layout: {} });
    },

    send(cmd) {
      const req_id = nextReqId();
      const cmdType = cmd.cmd as string;
      if (get().link?.send({ ...cmd, req_id })) {
        const key = typeof cmd.id === "string" ? `${cmdType}:${cmd.id}` : cmdType;
        set((s) => ({ pending: { ...s.pending, [key]: { req_id, cmd: cmdType } } }));
        const removed = REMOVAL.exec(cmdType)?.[1];
        if (removed && typeof cmd.id === "string") dropUpdate(`${removed}:${cmd.id}`);
        return req_id;
      }
      get().toast("error", RECONNECTING);
      return null;
    },

    isPending(cmd, id) {
      const pending = get().pending;
      return id === undefined ? Object.values(pending).some((entry) => entry.cmd === cmd) : `${cmd}:${id}` in pending;
    },

    updateCamera(id, patch) {
      queueUpdate(`camera:${id}`, "camera", id, patch);
    },

    updateMonitor(id, patch) {
      queueUpdate(`monitor:${id}`, "monitor", id, patch);
    },

    updateVerification({ id, camera_id, printer_id }, patch) {
      queueUpdate(`verification:${id}:${camera_id}:${printer_id}`, "verification", id, { camera_id, printer_id, ...patch });
    },

    updatePrint(id, patch) {
      queueUpdate(`print:${id}`, "print", id, patch);
    },

    updateSettings(patch, scope) {
      queueUpdate(scope ? `settings:${scope}` : "settings", "settings", undefined, patch);
    },

    flushUpdates() {
      for (const key of Object.keys(updateTimers)) {
        clearTimeout(updateTimers[key]);
        flushKey(key);
      }
    },

    discover() {
      set({ discovered: null, discovering: get().send({ cmd: "discover" }) !== null });
    },

    openDialog(dialog) {
      get().flushUpdates();
      if (get().dialog === "intro") writeStored(INTRO_SEEN_KEY, "1");
      set({ dialog, reportResult: null });
    },

    openWhatsNew(releases) {
      set({ whatsNew: releases });
      get().openDialog("whats_new");
    },

    leavePage(sectionChanged) {
      get().flushUpdates();
      set(sectionChanged ? { discovered: null, printerTest: null, notifyTest: null, createdToken: null, savedAt: {}, snapshotCache: {} } : { snapshotCache: {} });
    },

    fetchHistory(monitorId) {
      sendSilent({ cmd: "history.get", monitor_id: monitorId });
    },

    fetchReview(id) {
      sendSilent({ cmd: "review.get", id });
    },

    stagePrints(files) {
      const staged: StagedPrint[] = [];
      for (const file of files) {
        if (FORMATS.includes(extOf(file.name))) staged.push({ id: ++uploadSeq, file });
        else get().toast("error", `${file.name} is not a sliced file`);
      }
      set((s) => ({ staged: [...s.staged, ...staged] }));
    },

    unstage(id) {
      set((s) => ({ staged: s.staged.filter((p) => p.id !== id) }));
    },

    uploadPrint(draft, thumbnailFrom, signal) {
      const id = ++uploadSeq;
      set((s) => ({ uploads: [...s.uploads, { id, name: draft.name || draft.file.name, progress: 0 }] }));
      return (thumbnailFrom ? withPreview(draft.file, thumbnailFrom).catch(() => draft.file) : Promise.resolve(draft.file))
        .then((body) =>
          sendPrint(draft, body, (progress) => set((s) => ({ uploads: s.uploads.map((u) => (u.id === id ? { ...u, progress } : u)) })), signal),
        )
        .finally(() => set((s) => ({ uploads: s.uploads.filter((u) => u.id !== id) })));
    },

    fetchSnapshot(monitorId, id) {
      if (get().snapshotCache[id]) return;
      sendSilent({ cmd: "snapshot.get", monitor_id: monitorId, id });
    },

    fetchRecordedFrame(reviewId, index) {
      if (get().snapshotCache[recordedFrameKey(reviewId, index)]) return;
      sendSilent({ cmd: "recording.frame", id: reviewId, index });
    },

    clearCreatedToken() {
      set({ createdToken: null });
    },

    testPrinter(target, provider, config, id) {
      const asked = get().send({ cmd: "printer.test", provider, config, id }) !== null;
      set({ printerTest: null, testing: asked ? target : null });
    },

    addPublishedCamera(name, path) {
      const reqId = get().send({ cmd: "camera.add", name, source: { kind: "path", path } });
      if (reqId) publishRequests.set(reqId, path);
      else stopPublishing(path);
    },

    testNotifier(target, provider, config) {
      const asked = get().send({ cmd: "notify.test", provider, config }) !== null;
      set({ notifyTest: null, testingNotifier: asked ? target : null });
    },

    signIn(pluginId) {
      const req_id = get().send({ cmd: "plugin.oauth", id: pluginId, action: "start", origin: window.location.origin });
      if (req_id) signInTabs.set(req_id, "pywebview" in window ? null : window.open("about:blank"));
    },

    toast(kind, text) {
      log(kind === "error" ? "error" : kind === "alert" ? "warn" : "info", "toast:", text);
      const id = ++toastSeq;
      set((s) => ({ toasts: [...s.toasts, { id, kind, text }] }));
      setTimeout(() => set((s) => ({ toasts: s.toasts.filter((t) => t.id !== id) })), 6000);
    },
  };
});

(window as any).__pg = useStore;
