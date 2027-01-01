import { useRef, useState, type RefObject } from "react";
import { Link } from "react-router";
import { useShallow } from "zustand/react/shallow";
import { sourceLabel } from "../cameras";
import { alertSummary } from "../history";
import { activeProfile, savedPrintRates, sensitivityLevel, sensitivityPatch } from "../detection";
import { COPY } from "../detectionCopy";
import { isDetector, MODEL_NAMES, needsStandardAlerts, STANDARD_ALERTS, type DetectorId } from "../models";
import { useShownScores } from "../playhead";
import { useStore } from "../store";
import type { Monitor, Printer } from "../types";
import { Feed, useCovered } from "./Feed";
import { DetailHead } from "./Page";
import { MonitorSettings } from "./MonitorSettings";
import { PluginNodeView, usePluginSurface } from "./PluginNode";
import { activeJob, HeaterReadouts, jobText, PreheatPane, PrintActions, ProgressBar } from "./PrinterControls";
import { ReviewList } from "./ReviewList";
import { RiskMeter } from "./RiskMeter";
import { SaveStatus } from "./SaveStatus";
import { Segmented } from "./Segmented";
import { Sensitivity } from "./Sensitivity";
import { Slider } from "./Slider";
import { Sparkline } from "./Sparkline";
import { DeviceStatus, monitorState, Status } from "./Status";
import { TabPanel, Tabs } from "./Tabs";
import { Toggle } from "./Toggle";

type Pane = "control" | "tune" | "preheat" | "configure" | "review";

const PANES: { id: Pane; label: string }[] = [
  { id: "control", label: "Control" },
  { id: "tune", label: "Tune" },
  { id: "preheat", label: "Preheat" },
  { id: "configure", label: "Configure" },
  { id: "review", label: "Review" },
];

const RESPONSES: { value: Monitor["on_defect"]; label: string }[] = [
  { value: "none", label: "Alert" },
  { value: "pause", label: "Pause" },
  { value: "cancel", label: "Cancel" },
];

function Block({ children, className = "" }: { children: React.ReactNode; className?: string }) {
  return <div className={`border-b border-line-0 px-4 py-3 ${className}`}>{children}</div>;
}

function RiskBlock({ monitor, video }: { monitor: Monitor; video: RefObject<HTMLVideoElement | null> }) {
  const online = useStore((s) => Boolean(s.engine?.cameras.find((c) => c.id === monitor.camera_id)?.online));
  const points = useShownScores(monitor.id, video);
  const score = online && monitor.watching ? (points.at(-1)?.score ?? null) : null;
  return (
    <Block className="border-t border-t-rule">
      <div className="mb-2 flex items-center justify-between gap-2">
        <span className="label">Defect risk</span>
        <Link to={`/monitors/${monitor.id}/history`} className="btn-inline">
          History
        </Link>
      </div>
      <RiskMeter score={score} threshold={monitor.effective_threshold} size="hero" />
      <div className="mt-2">
        <Sparkline points={points} threshold={monitor.effective_threshold} />
      </div>
      {monitor.alert && (
        <p className="mono mt-2 text-xs text-bad">
          {alertSummary(`defect at ${(monitor.alert.score * 100).toFixed(0)}%`, monitor.alert)}
        </p>
      )}
    </Block>
  );
}

function detectionNote(monitor: Monitor, hasCamera: boolean, modelRunning: boolean, printer: Printer | undefined): string {
  if (!hasCamera) return "No camera linked, so nothing is being watched.";
  if (!modelRunning) return COPY.noModelNote;
  if (!printer)
    return monitor.detecting
      ? "No printer linked. Stop detection when your print finishes, or link a printer to watch and pause automatically."
      : "No printer linked. Start detection when you start a print, or link a printer to watch and pause automatically.";
  if (monitor.override === false) return "Stopped by hand for this print. Auto-detect watches the next one.";
  if (!monitor.enabled && !monitor.override) return "Auto-detect is off, so start detection when you start a print.";
  if (printer.device_state?.status === "paused") return `Paused with the print. Detection carries on when ${printer.name} resumes.`;
  if (!monitor.enabled) return "Auto-detect is off, so stop detection when the print ends.";
  if (monitor.override) return `Started by hand. Auto-detect takes over once ${printer.name} starts printing.`;
  if (!monitor.detecting) return `Auto-detect starts when ${printer.name} starts printing. Start detection to watch early.`;
  if (!printer.online) return `Still watching until ${printer.name} confirms it isn't printing.`;
  return "Auto-detect is watching this print. Stopping only affects this print.";
}

function ControlPane({ monitor }: { monitor: Monitor }) {
  const { camera, printer, modelRunning, updateMonitor, send, switching } = useStore(
    useShallow((s) => ({
      camera: s.engine?.cameras.find((c) => c.id === monitor.camera_id),
      printer: s.engine?.printers.find((p) => p.id === monitor.printer_id),
      modelRunning: s.engine?.detection.loaded !== null,
      updateMonitor: s.updateMonitor,
      send: s.send,
      switching: s.isPending("monitor.update", monitor.id),
    })),
  );
  const device = printer?.device_state;
  const state = monitorState(monitor, Boolean(camera?.online), modelRunning);
  const detecting = Boolean(monitor.wants_detection);
  return (
    <>
      <Block>
        <span className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <Status tone={state.tone}>{state.text}</Status>
          <DeviceStatus state={device} />
        </span>
        <p className="mono mt-1 truncate text-xs text-text-1">
          {activeJob(device) ? jobText(device) : printer ? `${printer.name}, ${printer.device_state?.status ?? "no status yet"}` : "No printer, alerts only"}
        </p>
      </Block>
      {printer && (
        <>
          <div className="border-b border-line-0">
            <HeaterReadouts state={device} />
          </div>
          <Block>
            <Toggle
              label="Auto-detect"
              on={monitor.enabled}
              hint={`Starts detection when ${printer.name} starts printing and stops it when the print ends.`}
              onChange={(v) => updateMonitor(monitor.id, { enabled: v })}
            />
          </Block>
        </>
      )}
      <p className="border-b border-line-0 px-4 py-3 text-sm text-text-2">{detectionNote(monitor, Boolean(camera), modelRunning, printer)}</p>
      <div className="border-b border-rule">
        <button
          type="button"
          className={`cell-action w-full ${!detecting && (!printer || !monitor.enabled) ? "cell-action-primary" : ""}`}
          disabled={switching || (!detecting && (!camera || !modelRunning || device?.status === "paused"))}
          onClick={() => send({ cmd: "monitor.update", id: monitor.id, patch: { override: !detecting } })}
        >
          {detecting ? "Stop detection" : "Start detection"}
        </button>
      </div>
      {printer && (
        <div className="surface z-[1] @3xl:sticky @3xl:bottom-0">
          <PrintActions key={printer.id} printer={printer} />
        </div>
      )}
    </>
  );
}

function SensitivityBlock({ monitor, model }: { monitor: Monitor; model: DetectorId }) {
  const settings = useStore((s) => s.engine!.settings);
  const info = useStore((s) => s.engine!.detection.models[model]);
  const updateMonitor = useStore((s) => s.updateMonitor);
  return (
    <Block>
      <h3 className="label mb-1">{COPY.sensitivityFor(MODEL_NAMES[model])}</h3>
      <Sensitivity
        model={model}
        rates={savedPrintRates(info, activeProfile(settings, model))}
        recommended={info.recommended}
        level={sensitivityLevel(monitor, model, info)}
        onChange={(level) => updateMonitor(monitor.id, sensitivityPatch(model, level))}
      />
    </Block>
  );
}

function ThresholdBlocks({ monitor }: { monitor: Monitor }) {
  const updateMonitor = useStore((s) => s.updateMonitor);
  const standard = useStore((s) => s.engine?.settings.model === "standard");
  const vote = standard && Boolean(monitor.standard_vote);
  return (
    <>
      <Block>
        <Slider
          label="Alert threshold"
          value={monitor.threshold}
          min={0.05}
          max={0.95}
          step={0.01}
          hint="Raise the threshold if you get false alarms. Lower it if PrintGuard misses failures."
          onChange={(v) => updateMonitor(monitor.id, { threshold: v })}
        />
      </Block>
      {standard && (
        <Block>
          <Toggle
            label="Two out of three"
            on={vote}
            hint="I'd use 0.85 for Standard 3.2. If the latest frame and one of the previous two reach your threshold, Standard checks the whole view."
            onChange={(v) => updateMonitor(monitor.id, { standard_vote: v })}
          />
          {needsStandardAlerts(monitor) && (
            <button type="button" className="btn-inline mt-2" onClick={() => updateMonitor(monitor.id, STANDARD_ALERTS)}>
              Use 0.85 and two out of three
            </button>
          )}
        </Block>
      )}
      {!vote && (
        <Block>
          <Slider
            label="Consecutive detections to alert"
            value={monitor.consecutive}
            min={1}
            max={30}
            step={1}
            format={String}
            hint="How many frames in a row must reach the threshold. A higher count ignores short spikes but takes longer to react."
            onChange={(v) => updateMonitor(monitor.id, { consecutive: v })}
          />
        </Block>
      )}
    </>
  );
}

function TunePane({ monitor }: { monitor: Monitor }) {
  const updateMonitor = useStore((s) => s.updateMonitor);
  const model = useStore((s) => s.engine!.settings.model);
  return (
    <>
      {isDetector(model) ? <SensitivityBlock monitor={monitor} model={model} /> : <ThresholdBlocks monitor={monitor} />}
      <Block>
        <Segmented label="On sustained defect" options={RESPONSES} value={monitor.on_defect} onChange={(v) => updateMonitor(monitor.id, { on_defect: v })} />
      </Block>
      <Block>
        <Slider
          label="Cooldown (seconds)"
          value={monitor.cooldown_s}
          min={0}
          max={600}
          step={10}
          format={String}
          hint="How long to wait before raising another alert for the same print."
          onChange={(v) => updateMonitor(monitor.id, { cooldown_s: v })}
        />
      </Block>
      <Block>
        <Toggle
          label="Pause if the camera drops out"
          on={monitor.pause_on_camera_loss}
          hint="Pause if the camera stays offline or frozen past the fault grace period set under Alerts."
          onChange={(v) => updateMonitor(monitor.id, { pause_on_camera_loss: v })}
        />
      </Block>
    </>
  );
}

function PreheatPaneFor({ monitor }: { monitor: Monitor }) {
  const engine = useStore((s) => s.engine);
  const printer = engine?.printers.find((p) => p.id === monitor.printer_id);
  const control = engine?.integrations.find((i) => i.id === printer?.provider)?.heater_control ?? false;
  if (!printer) return <p className="px-4 py-3 text-sm text-text-1">Link a printer to this monitor to preheat it.</p>;
  if (!control) return <p className="px-4 py-3 text-sm text-text-1">{printer.name} doesn't support setting temperatures from PrintGuard.</p>;
  if (!printer.device_state) return <p className="px-4 py-3 text-sm text-text-1">Waiting for {printer.name} to report its temperatures.</p>;
  return <PreheatPane key={printer.id} printer={printer} />;
}

export function MonitorHero({ monitor }: { monitor: Monitor }) {
  const engine = useStore((s) => s.engine);
  const [pane, setPane] = useState<Pane>("control");
  const video = useRef<HTMLVideoElement>(null);
  const camera = engine?.cameras.find((c) => c.id === monitor.camera_id);
  const device = engine?.printers.find((p) => p.id === monitor.printer_id)?.device_state;
  const tools = usePluginSurface("monitor", monitor.id);
  const covered = useCovered();
  const waiting = (engine?.reviews ?? []).filter((review) => review.monitor_id === monitor.id && review.status === "ready").length;
  const tabs = PANES.map((tab) => (tab.id === "review" && waiting ? { ...tab, badge: `${waiting} to review` } : tab));
  const prefix = "hero";
  return (
    <section aria-label={`${monitor.name}, selected monitor`} className="@container flex h-full flex-col">
      <DetailHead title={monitor.name} remove={{ kind: "monitor", id: monitor.id }}>
        <SaveStatus scope={`monitor:${monitor.id}`} />
      </DetailHead>
      <div className="grid @3xl:min-h-0 @3xl:flex-1 @3xl:grid-cols-[minmax(0,1.32fr)_minmax(23rem,1fr)] @3xl:grid-rows-[minmax(0,1fr)]">
        <div className="flex min-w-0 flex-col border-rule @max-3xl:border-b @3xl:min-h-0 @3xl:overflow-y-auto @3xl:border-r">
          <Feed
            ref={video}
            camera={camera}
            active={!covered}
            banner={monitor.alert && <span className="mono relative z-[4] bg-bad px-4 py-1.5 text-xs font-bold tracking-[0.2em] text-on-bad">DEFECT DETECTED</span>}
          >
            {activeJob(device) && <ProgressBar state={device} className="absolute inset-x-0 bottom-0 z-[3] h-1" />}
          </Feed>
          <div className="mono flex min-h-11 items-stretch border-t border-rule text-xs">
            <p className="flex min-w-0 flex-1 items-center justify-between gap-3 px-4 py-2">
              <span className="truncate">{camera ? `${camera.name} · ${sourceLabel(camera.source)}` : "No camera"}</span>
              {camera?.online && (
                <span className="whitespace-nowrap text-text-2">
                  {monitor.watching ? `${camera.achieved_fps.toFixed(1)}/${camera.target_fps.toFixed(1)} fps · ` : ""}max {camera.max_fps.toFixed(0)}
                </span>
              )}
            </p>
            {tools.map(({ plugin, node }) => (
              <div key={plugin.id} className="flex items-center border-l border-rule px-2">
                <PluginNodeView plugin={plugin} node={node} />
              </div>
            ))}
          </div>
          <RiskBlock monitor={monitor} video={video} />
        </div>
        <div className="flex min-w-0 flex-col">
          <Tabs prefix={prefix} label="Monitor panes" tabs={tabs} value={pane} onChange={setPane} cells />
          <div className="relative flex-1 @3xl:min-h-0 @3xl:scroll-pb-14 @3xl:overflow-y-auto">
            {PANES.map(({ id }) => (
              <TabPanel
                key={id}
                prefix={prefix}
                id={id}
                className={pane === id ? "" : "hidden"}
              >
                {pane === id && id === "control" && <ControlPane monitor={monitor} />}
                {pane === id && id === "tune" && <TunePane monitor={monitor} />}
                {pane === id && id === "preheat" && <PreheatPaneFor monitor={monitor} />}
                {pane === id && id === "configure" && <MonitorSettings key={monitor.id} monitor={monitor} />}
                {pane === id && id === "review" && <ReviewList monitorId={monitor.id} />}
              </TabPanel>
            ))}
          </div>
        </div>
      </div>
    </section>
  );
}
