import { Bug } from "lucide-react";
import type { ReactNode } from "react";
import { AutoUpdateToggle } from "./components/AutoUpdateToggle";
import { StandardComparison } from "./components/ModelChart";
import { ModelPicker } from "./components/ModelPicker";
import { NewTab } from "./components/NewTab";
import type { Target } from "./components/Page";
import { ReviewOptIn } from "./components/ReviewOptIn";
import { SaveStatus } from "./components/SaveStatus";
import type { SHOT_SIZES } from "./guideShots";
import { needsStandardAlerts, STANDARD_ALERTS } from "./models";
import { useStore } from "./store";
import type { EngineState } from "./types";

const REPO = "https://github.com/oliverbravery/PrintGuard";
const docs = (page: string) => `${REPO}/blob/main/docs/${page}`;
const link = "text-accent underline hover:opacity-80";

export interface GuideSection {
  id: string;
  led: string;
  title: string;
  body: ReactNode;
  shot?: keyof typeof SHOT_SIZES;
  visual?: ReactNode;
  action?: Target & { label: string };
  shownWhen?: (engine: EngineState) => boolean;
}

const WATCH_STATES: { led: string; when: string; then: string }[] = [
  { led: "led-on", when: "Printing, or no printer linked", then: "Checking the camera for failures" },
  { led: "led-off", when: "Preparing, idle, paused or reporting an error", then: "On standby" },
];

function setting(scope: string, toggle: ReactNode) {
  return (
    <div className="space-y-2 border border-line-0 px-3.5 py-3">
      {toggle}
      <div className="flex justify-end empty:hidden">
        <SaveStatus scope={scope} />
      </div>
    </div>
  );
}

function StandardSwitch() {
  const active = useStore((s) => s.engine?.settings.model === "standard");
  const canApply = useStore((s) => s.engine?.monitors.some(needsStandardAlerts));
  const switching = useStore((s) => "settings:model" in s.optimistic);
  const updateSettings = useStore((s) => s.updateSettings);
  return (
    <div className="space-y-4">
      <StandardComparison />
      <div className="space-y-2">
        {!active && <p className="text-sm text-text-1">Switching models keeps your monitor settings.</p>}
        <button className="btn btn-primary w-full" disabled={active || switching} onClick={() => updateSettings({ model: "standard" }, "model")}>
          {switching ? "Switching to Standard…" : active ? "Using the new Standard" : "Switch to the new Standard"}
        </button>
      </div>
      <p className="text-sm leading-relaxed text-text-1">
        I recommend Standard with a threshold of <span className="mono text-text-0">{STANDARD_ALERTS.threshold}</span> and Two out of three enabled.{" "}
        {canApply ? "You can apply both settings to all monitors on the next page." : "The next page shows how it works."}
      </p>
    </div>
  );
}

function ApplyStandardAlerts() {
  const { monitors, settings } = useStore((s) => s.engine!);
  const optimistic = useStore((s) => s.optimistic);
  const updateMonitor = useStore((s) => s.updateMonitor);
  if ("settings:model" in optimistic) return <p role="status">Switching to Standard…</p>;
  if (settings.model !== "standard") return <p>Go back and switch to Standard to use Two out of three.</p>;
  if (!monitors.length) return <p>New monitors use these settings automatically.</p>;
  const changes = monitors.filter(needsStandardAlerts);
  if (monitors.some((monitor) => `monitor:${monitor.id}` in optimistic)) return <p role="status">Saving…</p>;
  if (!changes.length) return <p role="status" className="text-ok">All monitors use 0.85 and Two out of three.</p>;
  function applyToAll() {
    for (const monitor of changes) updateMonitor(monitor.id, STANDARD_ALERTS);
  }
  return (
    <>
      <p>New monitors use these settings automatically. Existing monitors keep their settings unless you apply them here.</p>
      <p className="text-xs text-text-2">This replaces custom thresholds. Printer actions and cooldowns stay the same.</p>
      <button className="btn btn-primary w-full" onClick={applyToAll}>Apply to all monitors</button>
    </>
  );
}

function StandardAlerts() {
  return (
    <div className="space-y-4 text-sm leading-relaxed text-text-1">
      <p>
        I recommend a threshold of <span className="mono text-text-0">{STANDARD_ALERTS.threshold}</span> with Two out of three enabled.
        The latest frame and one of the previous two must reach the threshold.
      </p>
      <figure className="space-y-2">
        <div className="grid grid-cols-3 gap-2 text-center">
          {[0.90, 0.20, 0.88].map((score, i) => (
            <div key={i} className="border border-line-0 py-2">
              <div className="label">{["Oldest", "Middle", "Latest"][i]}</div>
              <div className="mono text-lg font-semibold">{score.toFixed(2)}</div>
              {score >= STANDARD_ALERTS.threshold ? <span className="text-ok">Detected</span> : "Missed"}
            </div>
          ))}
        </div>
        <figcaption>Standard then checks the whole picture before raising an alert.</figcaption>
      </figure>
      <div className="space-y-3 border-t border-line-0 pt-4">
        <ApplyStandardAlerts />
      </div>
    </div>
  );
}

const AUTO_UPDATE = setting("settings:updates", <AutoUpdateToggle />);

const OVERVIEW = (
  <>
    PrintGuard watches your camera for problems such as spaghetti or a print coming loose from the bed.
    It runs on your own hardware. You can get a snapshot on your phone or have PrintGuard pause or cancel a failing print.
  </>
);

export const INTRO: GuideSection[] = [
  {
    id: "what",
    led: "led-infer",
    title: "What PrintGuard does",
    shot: "alert",
    body: OVERVIEW,
  },
  {
    id: "sources",
    led: "led-on",
    title: "Cameras and printers",
    shot: "cameras",
    body: (
      <>
        Start with a USB webcam, a camera stream or your printer's own camera. You can use a camera on its own.
        Link a printer if you want PrintGuard to start watching automatically when a print starts.
      </>
    ),
  },
  {
    id: "monitors",
    led: "led-infer",
    title: "What a monitor does",
    shot: "tuning",
    body: (
      <>
        A monitor tells PrintGuard which camera to watch and what to do if a print fails.
        Choose the camera and optional printer in Configure. Set the alert threshold and printer action in Tune.
      </>
    ),
  },
  {
    id: "watching",
    led: "led-warn",
    title: "When detection runs",
    shot: "standby",
    body: (
      <>
        With Auto-detect on, PrintGuard uses the printer's status to decide when to watch.
        If the printer loses its network connection mid-print, detection keeps running.
      </>
    ),
    visual: (
      <ul className="space-y-2">
        {WATCH_STATES.map((state) => (
          <li key={state.led} className="flex gap-3 border border-line-0 px-3.5 py-2.5">
            <span className={`led ${state.led} mt-[0.4rem]`} />
            <div className="min-w-0">
              <div className="text-sm text-text-0">{state.when}</div>
              <div className="text-sm text-text-2">{state.then}</div>
            </div>
          </li>
        ))}
      </ul>
    ),
  },
  {
    id: "model",
    led: "led-infer",
    title: "Pick a detection model",
    body: (
      <>
        I recommend Standard. It caught the most failed prints in my tests. Try Light if your computer struggles
        to keep up with your cameras. You can change models under Detection in Settings.
      </>
    ),
    visual: <ModelPicker />,
  },
  {
    id: "review",
    led: "led-on",
    title: "Review finished prints",
    body: (
      <>
        I use pictures shared by PrintGuard users to train the detection models. After a print you can flag
        failures and correct false alarms in Review. Click Send to share the selected pictures
        and the earlier frames shown with them. Training uploads are optional.
      </>
    ),
    visual: <ReviewOptIn />,
  },
  {
    id: "updates",
    led: "led-on",
    title: "Stay up to date",
    shownWhen: (engine) => engine.installs_updates,
    body: (
      <>
        You can change how the desktop app handles updates under Updates in Settings.
      </>
    ),
    visual: AUTO_UPDATE,
  },
  {
    id: "start",
    led: "led-on",
    title: "Ready to start",
    shot: "checklist",
    body: (
      <>
        Add a camera and create a monitor to start watching. If your printer has a webcam, add the printer first.
        Open the guide with the ? button in the top bar.
      </>
    ),
    action: { label: "Register a camera", dialog: "camera" },
  },
];

export interface Release {
  version: string;
  pages: GuideSection[];
}

export interface GuidePage {
  section: GuideSection;
  version?: string;
}

export const WHATS_NEW: Release[] = [
  {
    version: "3.2.0",
    pages: [
      {
        id: "standard",
        led: "led-infer",
        title: "New Standard model!",
        body: (
          <>
            Standard is now the default on new installs. If you already use Standard, you have the new model.
          </>
        ),
        visual: <StandardSwitch />,
      },
      {
        id: "two-out-of-three",
        led: "led-infer",
        title: "Two out of three",
        body: (
          <>
            Previously, PrintGuard's default was to wait for three consecutive detections before raising an alert.
            Standard can now tolerate one missed detection, which helps catch failures that briefly disappear behind the print head.
          </>
        ),
        visual: <StandardAlerts />,
      },
      {
        id: "second-opinion",
        led: "led-infer",
        title: "Get a second opinion",
        body: (
          <>
            Second opinion sends pictures to a vision model you choose. It can suggest what went wrong or check
            for a false alarm. If it dismisses an alert, PrintGuard skips the pause, cancellation and notification.
            A model can miss a real failure. Choose which checks to use in your monitor's Configure tab.
          </>
        ),
        action: { to: "/settings/plugins", label: "Browse plugins" },
      },
    ],
  },
  {
    version: "3.1.0",
    pages: [
      {
        id: "control",
        led: "led-on",
        title: "Start and stop detection",
        body: (
          <>
            Start or stop detection in the monitor's Control tab. With a printer linked, Auto-detect follows
            the printer's status. To pause a print if the camera disconnects or freezes, open Tune.
          </>
        ),
        action: { label: "Open monitors", to: "/" },
      },
      {
        id: "updates",
        led: "led-on",
        title: "Automatic desktop updates",
        shownWhen: (engine) => engine.installs_updates,
        body: (
          <>
            If you set up PrintGuard before 3.1, automatic installs are off by default. You can turn them on here.
          </>
        ),
        visual: AUTO_UPDATE,
      },
    ],
  },
];

const RELEASE_VERSION = /^\d+\.\d+\.\d+$/;

function isNewer(version: string, than: string): boolean {
  const thanParts = than.split(".").map(Number);
  const difference = version
    .split(".")
    .map((part, i) => Number(part) - thanParts[i])
    .find((part) => part !== 0);
  return (difference ?? 0) > 0;
}

export function shownPages(engine: EngineState, sections: GuideSection[], version?: string): GuidePage[] {
  return sections.filter((section) => !section.shownWhen || section.shownWhen(engine)).map((section) => ({ section, version }));
}

export function releasePages(engine: EngineState, releases: Release[]): GuidePage[] {
  return releases.flatMap((release) => shownPages(engine, release.pages, release.version));
}

export function unseenReleases(engine: EngineState): Release[] {
  const seen = engine.settings.whats_new_seen;
  if (seen === engine.version || !RELEASE_VERSION.test(engine.version)) return [];
  return WHATS_NEW.filter((release) => isNewer(release.version, seen) && !isNewer(release.version, engine.version));
}

export const GUIDE: GuideSection[] = [
  {
    id: "what",
    led: "led-infer",
    title: "What PrintGuard does",
    body: OVERVIEW,
  },
  {
    id: "cameras",
    led: "led-on",
    title: "Cameras",
    shot: "cameras",
    body: (
      <>
        PrintGuard adds webcams it finds on your printers. You can also use a USB webcam, your phone or laptop
        camera or an RTSP, RTMP, MJPEG or WebRTC (WHEP) stream. Set a crop around your build plate so the model
        can see the whole print.
      </>
    ),
    action: { label: "Open cameras", to: "/cameras" },
  },
  {
    id: "printers",
    led: "led-on",
    title: "Printers",
    shot: "printers",
    body: (
      <>
        Connect <strong>OctoPrint</strong>, <strong>Klipper (Moonraker)</strong>, <strong>Creality</strong>,{" "}
        <strong>Elegoo</strong>, <strong>FlashForge</strong>, <strong>Prusa (PrusaLink)</strong>, <strong>Bambu Lab</strong> or{" "}
        <strong>Ultimaker</strong> to follow a print and pause or cancel it if it fails. Available controls
        depend on your printer.{" "}
        <a className={link} href={docs("printers.md")} target="_blank" rel="noreferrer">
          Setup guides <NewTab />
        </a>
      </>
    ),
    action: { label: "Open printers", to: "/printers" },
  },
  {
    id: "prints",
    led: "led-on",
    title: "Print library",
    shot: "prints",
    body: (
      <>
        Drop a sliced file here to preview the layers and adjust first layer temperatures before uploading.
        Tag it with the printers you sliced it for. When you click Print, check the bed camera if available
        to make sure the plate is clear.
      </>
    ),
    action: { label: "Open the library", to: "/prints" },
  },
  {
    id: "monitors",
    led: "led-infer",
    title: "Monitors",
    shot: "alert",
    body: (
      <>
        Give each camera a monitor and choose what should happen if a print fails. For two views of the same
        printer, link both monitors to it. Each can have its own alert threshold.
      </>
    ),
    action: { label: "Add a monitor", dialog: "monitor" },
  },
  {
    id: "detection",
    led: "led-warn",
    title: "How detection works",
    shot: "tuning",
    body: (
      <>
        Each picture gets a risk score. With Two out of three on, the latest score and at least one of
        the previous two must reach your threshold. Standard then checks the whole view before raising an alert.
        To require consecutive detections instead, open Tune.
      </>
    ),
  },
  {
    id: "models",
    led: "led-infer",
    title: "Detection models",
    body: (
      <>
        I recommend Standard for most printers. Try Light if you need a higher frame rate. Legacy is my
        original model. Open Detection to compare my test results with Obico and see how fast your computer runs the model.{" "}
        <a
          className={link}
          href="https://oliverbravery.uk/blog/rebuilding-printguards-brain"
          target="_blank"
          rel="noreferrer"
        >
          How I trained the original 3.0 models <NewTab />
        </a>
      </>
    ),
    action: { label: "Choose a model", to: "/settings/detection" },
  },
  {
    id: "alerts",
    led: "led-bad",
    title: "Alerts",
    shot: "alerts",
    body: (
      <>
        Set up <strong>ntfy</strong>, <strong>Pushover</strong>, <strong>Telegram</strong>, <strong>Discord</strong> or{" "}
        the desktop app's own notifications. Turn on Push notifications in your monitor's Configure tab.
        If you use Verify alerts, the notification waits for the result.
      </>
    ),
    action: { label: "Set up alerts", to: "/settings/alerts" },
  },
  {
    id: "failsafe",
    led: "led-warn",
    title: "Camera and printer faults",
    shot: "standby",
    body: (
      <>
        PrintGuard warns you if a feed freezes or a camera or printer disconnects. The default grace period
        is two minutes. If your Wi-Fi camera often drops out briefly, adjust the delay under Alerts in Settings.
      </>
    ),
  },
  {
    id: "customise",
    led: "led-on",
    title: "Layout and colours",
    shot: "customise",
    body: (
      <>
        Use the six dots above the monitor list to rearrange, pin or hide monitors.
        Choose a theme or make your own in Settings. Your layout and colours apply on all your devices.
      </>
    ),
    action: { label: "Open settings", to: "/settings/appearance" },
  },
  {
    id: "integrate",
    led: "led-infer",
    title: "Home Assistant, API and MCP",
    body: (
      <>
        Connect your MQTT broker to add each monitor to <strong>Home Assistant</strong>. For scripts or AI agents,
        create a token with the access you need for the REST API or MCP server.{" "}
        <a className={link} href={docs("api.md")} target="_blank" rel="noreferrer">
          API reference <NewTab />
        </a>
      </>
    ),
    action: { label: "Manage access", to: "/settings/api" },
  },
  {
    id: "plugins",
    led: "led-infer",
    title: "Plugins",
    shot: "plugins",
    body: (
      <>
        Try Picture in picture to keep a print in view while you work, or Progress reports to get updates on your
        phone. You can install plugins from the catalogue, GitHub or a zip file. Check the permissions before you
        enable one.{" "}
        <a className={link} href={docs("plugin-development.md")} target="_blank" rel="noreferrer">
          Writing a plugin <NewTab />
        </a>
      </>
    ),
    action: { label: "Browse plugins", to: "/settings/plugins" },
  },
  {
    id: "privacy",
    led: "led-on",
    title: "Where your pictures go",
    body: (
      <>
        Detection runs on your hub. Alerts, MQTT and plugins with camera and network access can send pictures
        to other services. For example, Second opinion sends frames to the model you choose.
        I only receive training pictures when you click Send in Review. You can turn reviews off under Storage in Settings.
      </>
    ),
  },
  {
    id: "report",
    led: "led-warn",
    title: "Report a bug",
    body: (
      <>
        Click the <Bug className="inline h-[1.15em] w-[1.15em] align-[-0.2em]" aria-hidden /> icon to send me
        a report without a GitHub account. It includes redacted logs and device addresses. You can download
        the diagnostics first to check them. Camera pictures are only included if you attach them.
      </>
    ),
    action: { label: "Report a bug", dialog: "report" },
  },
];
