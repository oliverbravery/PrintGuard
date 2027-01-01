import { useNavigate, useParams } from "react-router";
import { useShallow } from "zustand/react/shallow";
import { speedReadouts } from "../detection";
import { isDetector } from "../models";
import { useStore } from "../store";
import { DetectionModel } from "./DetectionModel";
import { SaveStatus } from "./SaveStatus";

const BENCHMARK = "benchmark";

export function DetectionTab() {
  const { pluginId: view } = useParams();
  const navigate = useNavigate();
  const { detector, runtime, stats, reconnecting, updateSettings } = useStore(
    useShallow((s) => ({
      detector: s.engine !== null && isDetector(s.engine.settings.model),
      runtime: s.engine?.settings.inference_runtime ?? "auto",
      stats: s.engine?.stats,
      reconnecting: s.reconnecting,
      updateSettings: s.updateSettings,
    })),
  );
  const settingUp = view === BENCHMARK;
  return (
    <div className="space-y-3">
      <DetectionModel settingUp={settingUp} onSettingUp={(on) => navigate(on ? `/settings/detection/${BENCHMARK}` : "/settings/detection")} />
      {!settingUp && (
        <>
          {!detector && (
            <>
              <label className="label block pt-2" htmlFor="inference-runtime">
                Runtime
              </label>
              <select
                id="inference-runtime"
                className="field w-full"
                value={runtime}
                onChange={(event) => updateSettings({ inference_runtime: event.target.value }, "detection")}
              >
                <option value="auto">Automatic</option>
                <option value="litert">LiteRT</option>
                <option value="onnx">ONNX Runtime</option>
              </select>
              <span className="block text-sm text-text-2">
                Automatic tests both runtimes at startup and uses the faster one. LiteRT runs on the CPU.
                ONNX Runtime can also use a GPU or NPU.
              </span>
            </>
          )}
          <dl className="grid grid-cols-2 border-l border-t border-line-0 sm:grid-cols-4">
            {[{ label: "Active compute", value: stats?.inference_device || "-" }, ...speedReadouts(reconnecting ? undefined : stats)].map(({ label, value }) => (
              <div key={label} className="min-w-0 border-b border-r border-line-0 px-3 py-2">
                <dt className="label">{label}</dt>
                <dd className="mono truncate text-sm">{value}</dd>
              </div>
            ))}
          </dl>
          <div className="flex justify-end">
            <SaveStatus scope="settings:detection" />
          </div>
        </>
      )}
    </div>
  );
}
