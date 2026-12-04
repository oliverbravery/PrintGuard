import { Link } from "react-router";
import { useShallow } from "zustand/react/shallow";
import { useStore } from "../store";
import type { Monitor } from "../types";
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

export function MonitorSettings({ monitor }: { monitor: Monitor }) {
  const { engine, updateMonitor } = useStore(useShallow((s) => ({ engine: s.engine, updateMonitor: s.updateMonitor })));
  const settingsPanels = usePluginSurface("settings", monitor.id);
  return (
    <>
      <Section title="Monitor">
        <NameField name={monitor.name} onRename={(name) => updateMonitor(monitor.id, { name })} />
        <Toggle label="Push notifications" on={monitor.notify} onChange={(v) => updateMonitor(monitor.id, { notify: v })} />
      </Section>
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
