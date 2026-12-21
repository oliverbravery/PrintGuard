import { Fragment } from "react";
import { benchmark, COLOUR, FAILURE_TYPES, GOLD_TEST, MODELS } from "../models";
import { useStore } from "../store";
import { ModelChart } from "./ModelChart";
import { SaveStatus } from "./SaveStatus";

export function ModelPicker() {
  const model = useStore((s) => s.engine?.settings.model ?? "standard");
  const updateSettings = useStore((s) => s.updateSettings);
  return (
    <div className="space-y-4">
      <div className="space-y-2">
        <div className="grid gap-2 sm:grid-cols-3" role="group" aria-label="Detection model">
          {MODELS.map((option) => {
            const stats = benchmark(option.id);
            const chosen = model === option.id;
            return (
              <button
                key={option.id}
                type="button"
                aria-pressed={chosen}
                onClick={() => updateSettings({ model: option.id }, "model")}
                className={`grid cursor-pointer gap-1.5 border px-3 py-2.5 text-left transition-colors sm:row-span-4 sm:grid-rows-subgrid ${
                  chosen ? "border-accent bg-accent/5" : "border-line-0 hover:border-line-1"
                }`}
              >
                <span className="flex items-center justify-between gap-2">
                  <span className="text-sm font-bold">{stats.name}</span>
                  {chosen && <span className="label text-accent">in use</span>}
                </span>
                <span className="text-xs leading-snug text-text-1">{option.about}</span>
                <span className="space-y-0.5 text-xs text-text-1">
                  <span className="flex justify-between">Caught <span className="mono">{stats.caught} of {GOLD_TEST.failedPrints}</span></span>
                  <span className="flex justify-between">False alarms <span className="mono">{stats.alarmed} of {GOLD_TEST.goodPrints}</span></span>
                  <span className="flex justify-between">Mean per frame <span className="mono">{stats.ms} ms</span></span>
                </span>
                <span className="grid grid-cols-[auto_1fr_auto] items-center gap-x-2 gap-y-1 border-t border-line-0 pt-2 text-xs text-text-1">
                  <span className="label col-span-3">Frames flagged</span>
                  {FAILURE_TYPES.map((type) => (
                    <Fragment key={type.id}>
                      <span>{type.label}</span>
                      <span className="h-1.5 bg-line-0">
                        <span className="block h-full" style={{ width: `${stats.flagged[type.id] * 100}%`, background: COLOUR[stats.family] }} />
                      </span>
                      <span className="mono text-right">{Math.round(stats.flagged[type.id] * 100)}%</span>
                    </Fragment>
                  ))}
                </span>
              </button>
            );
          })}
        </div>
        <div className="flex justify-end">
          <SaveStatus scope="settings:model" />
        </div>
      </div>
      <ModelChart selected={model} />
    </div>
  );
}
