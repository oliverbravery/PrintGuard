import { Link } from "react-router";
import { useShallow } from "zustand/react/shallow";
import { useStore } from "../store";
import type { Monitor, PluginRecord } from "../types";
import { NameField } from "./NameField";
import { PluginNodeView, usePluginSurface } from "./PluginNode";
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
  dismissed: "The verifier dismissed the alert. No push notification went out.",
  unsure: "The verifier was unsure, so the alert went ahead.",
  timeout: "The check timed out, so the alert went ahead.",
  unavailable: "The check failed, so the alert went ahead.",
};

function Verification({ monitor, plugins }: { monitor: Monitor; plugins: PluginRecord[] }) {
  const send = useStore((s) => s.send);
  const workers = plugins.filter((p) => p.enabled && p.files.includes("worker.js"));
  const verifiers = workers.filter((p) => p.granted.includes("alert:verify") && p.granted.includes("camera:frames"));
  const { verifier = "", context_plugin = "" } = monitor.verification ?? {};
  if (!verifiers.length && !verifier) return null;
  const selected = verifiers.find((p) => p.id === verifier);
  const sources = workers.filter((p) => p.id !== verifier && p.granted.includes("print:context") && p.granted.includes("print:preview"));
  const choose = (id: string, context = "") => send({ cmd: "monitor.verification", id: monitor.id, verifier: id, context_plugin: context });
  return (
    <Section title="Notification checks">
      <p className="text-sm text-text-2">
        {!monitor.notify || monitor.on_defect !== "none"
          ? "Checks are inactive. Turn on push notifications and choose Alert in Tune to use them."
          : "A verifier can dismiss a push notification and may miss a real failure. The alert stays in your history."}
      </p>
      <label className="block">
        <span className="label mb-1 block">Verifier</span>
        <select className="field" value={verifier} onChange={(e) => choose(e.target.value)}>
          <option value="">Off</option>
          {verifier && !selected && <option disabled value={verifier}>{verifier} (unavailable)</option>}
          {verifiers.map((p) => <option key={p.id} value={p.id}>{p.manifest.name}</option>)}
        </select>
      </label>
      {selected?.granted.includes("print:preview") && (sources.length > 0 || context_plugin) && (
        <>
          <p className="text-sm text-text-2">The context plugin can share a note or image from your sliced file with {selected.manifest.name}, which may send it to another service.</p>
          <label className="block">
            <span className="label mb-1 block">Layer context plugin</span>
            <select className="field" value={context_plugin} onChange={(e) => choose(verifier, e.target.value)}>
              <option value="">None</option>
              {context_plugin && !sources.some((p) => p.id === context_plugin) && <option disabled value={context_plugin}>{context_plugin} (unavailable)</option>}
              {sources.map((p) => <option key={p.id} value={p.id}>{p.manifest.name}</option>)}
            </select>
          </label>
        </>
      )}
      {monitor.last_verification && <p className="text-sm text-text-1"><span className="label block">Last check</span>{outcomes[monitor.last_verification]}</p>}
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
