import { Link } from "react-router";
import { useShallow } from "zustand/react/shallow";
import { useStore } from "../store";
import type { Monitor, PluginRecord, Verification as VerificationChoice } from "../types";
import { NameField } from "./NameField";
import { PluginNodeView, usePluginSurface } from "./PluginNode";
import { Slider } from "./Slider";
import { Toggle } from "./Toggle";

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="space-y-3 border-b border-line-0 px-4 py-3">
      <h3 className="label">{title}</h3>
      {children}
    </section>
  );
}

const outcomes = {
  confirmed: "The verifier agreed with the alert.",
  dismissed: "The verifier dismissed the alert, so nothing was paused, cancelled or pushed.",
  unsure: "The verifier was unsure.",
  timeout: "The check timed out.",
  unavailable: "The check failed.",
};

function Verification({ monitor, plugins }: { monitor: Monitor; plugins: PluginRecord[] }) {
  const updateVerification = useStore((s) => s.updateVerification);
  const workers = plugins.filter((p) => p.enabled && p.files.includes("worker.js"));
  const verifiers = workers.filter((p) => p.granted.includes("alert:verify") && p.granted.includes("camera:frames"));
  const { verifier = "", context_plugin = "", verify = true, identify = false, timeout_s = 20 } = monitor.verification ?? {};
  if (!verifiers.length && !verifier) return null;
  const selected = verifiers.find((p) => p.id === verifier);
  const sources = selected?.granted.includes("print:preview")
    ? workers.filter((p) => p.id !== verifier && p.granted.includes("print:context") && p.granted.includes("print:preview"))
    : [];
  const available = selected && (!context_plugin || sources.some((p) => p.id === context_plugin));
  const choose = (patch: Partial<VerificationChoice>) => updateVerification(monitor, patch);
  const acts = monitor.on_defect !== "none" && Boolean(monitor.printer_id);
  const canVerify = acts || monitor.notify;
  const filtering = canVerify && verify;
  const last = monitor.last_verification;
  const healthy = last === "dismissed" && !filtering;
  return (
    <Section title="Alert checks">
      <p className="text-sm text-text-2">
        {!verifier
          ? "A verifier can look at an alert before this monitor pauses, cancels or sends a push."
          : !available ? `The ${selected ? "layer context plugin" : "verifier"} isn't available, so alerts go ahead without a check.`
          : !canVerify && !identify ? "Checks are inactive. Turn on push notifications, or link a printer and choose Pause or Cancel in Tune."
          : filtering && acts ? `PrintGuard asks the verifier before it ${monitor.on_defect === "pause" ? "pauses" : "cancels"} the print. It may miss a real failure, and a dismissed alert stays in your history.`
          : filtering ? "A verifier can dismiss a push notification and may miss a real failure. The alert stays in your history."
          : "The model can suggest a failure type without silencing notifications."}
      </p>
      <label className="block">
        <span className="label mb-1 block">Verifier</span>
        <select className="field" value={verifier} onChange={(e) => choose({ verifier: e.target.value, context_plugin: "" })}>
          <option value="">Off</option>
          {verifier && !selected && <option disabled value={verifier}>{verifier} (unavailable)</option>}
          {verifiers.map((p) => <option key={p.id} value={p.id}>{p.manifest.name}</option>)}
        </select>
      </label>
      {selected && (
        <>
          <Toggle label="Verify alerts" on={verify} onChange={(value) => choose({ verify: value })}
            hint={canVerify ? "Only a dismissal can stop a pause, cancellation or push." : "Only applies with push notifications on, or Pause or Cancel in Tune."} />
          <Toggle label="Identify failures" on={identify} onChange={(value) => choose({ identify: value })}
            hint="Show the suspected cause in History and MQTT. This sends pictures even with push off or after a pause or cancellation." />
          {verify || identify ? (
            <Slider label="Wait up to (seconds)" value={timeout_s} min={10} max={60} step={5} format={String}
              hint="The alert goes ahead if there's no answer in time. Raise it if your model is slow to load or answer."
              onChange={(value) => choose({ timeout_s: value })} />
          ) : (
            <p className="text-sm text-text-2">Both checks are off.</p>
          )}
        </>
      )}
      {selected && (sources.length > 0 || context_plugin) && (
        <>
          <p className="text-sm text-text-2">The context plugin can share a note or image from your sliced file with {selected.manifest.name}, which may send it to another service.</p>
          <label className="block">
            <span className="label mb-1 block">Layer context plugin</span>
            <select className="field" value={context_plugin} onChange={(e) => choose({ context_plugin: e.target.value })}>
              <option value="">None</option>
              {context_plugin && !sources.some((p) => p.id === context_plugin) && <option disabled value={context_plugin}>{context_plugin} (unavailable)</option>}
              {sources.map((p) => <option key={p.id} value={p.id}>{p.manifest.name}</option>)}
            </select>
          </label>
        </>
      )}
      {last && (
        <p className="text-sm text-text-1">
          <span className="label block">Last check</span>
          {healthy ? "The model judged the print healthy." : outcomes[last]}
        </p>
      )}
    </Section>
  );
}

export function MonitorSettings({ monitor }: { monitor: Monitor }) {
  const { engine, updateMonitor } = useStore(useShallow((s) => ({ engine: s.engine, updateMonitor: s.updateMonitor })));
  const settingsPanels = usePluginSurface("settings", monitor.id);
  return (
    <>
      <Section title="Monitor">
        <NameField name={monitor.name} onRename={(name) => updateMonitor(monitor.id, { name })} />
        <Toggle label="Push notifications" on={monitor.notify} onChange={(v) => updateMonitor(monitor.id, { notify: v })} />
      </Section>
      <Verification monitor={monitor} plugins={engine?.plugins ?? []} />
      <Section title="Camera">
        <select className="field" aria-label="Camera" value={monitor.camera_id} onChange={(e) => updateMonitor(monitor.id, { camera_id: e.target.value })}>
          <option value="">No camera</option>
          {(engine?.cameras ?? []).map((c) => (
            <option key={c.id} value={c.id}>
              {c.name}
            </option>
          ))}
        </select>
        <Link to={monitor.camera_id ? `/cameras/${monitor.camera_id}` : "/cameras"} className="btn-inline">
          Manage cameras
        </Link>
      </Section>
      <Section title="Printer">
        <select className="field" aria-label="Printer" value={monitor.printer_id} onChange={(e) => updateMonitor(monitor.id, { printer_id: e.target.value })}>
          <option value="">No printer (alerts only)</option>
          {(engine?.printers ?? []).map((p) => (
            <option key={p.id} value={p.id}>
              {p.name}
            </option>
          ))}
        </select>
        <Link to={monitor.printer_id ? `/printers/${monitor.printer_id}` : "/printers"} className="btn-inline">
          Manage printers
        </Link>
      </Section>
      {settingsPanels.map(({ plugin, node }) => (
        <Section key={plugin.id} title={plugin.manifest.name}>
          <PluginNodeView plugin={plugin} node={node} />
        </Section>
      ))}
    </>
  );
}
