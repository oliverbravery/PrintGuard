import { candidateFor, configLabel, duration, percent, providerLabel, slowestRate } from "../detection";
import { COPY } from "../detectionCopy";
import { MODEL_NAMES } from "../models";
import type { BenchmarkCandidate, EngineState } from "../types";

function Reading({ label, value }: { label: string; value: string }) {
  return (
    <div className="min-w-0">
      <dt className="text-xs text-text-1">{label}</dt>
      <dd className="mono text-sm">{value}</dd>
    </div>
  );
}

export function HubResults({ engine, candidate }: { engine: EngineState; candidate: BenchmarkCandidate }) {
  const { rates, longest_ms, full_ms, extra_pct, model, config } = candidate;
  return (
    <section aria-label={COPY.onHub} className="space-y-3 border border-line-0 bg-ink-1 p-3.5">
      <h4 className="flex flex-wrap items-baseline justify-between gap-x-3 text-sm font-semibold">
        {MODEL_NAMES[model]} · {COPY.onHub.toLowerCase()}
        <span className="mono text-xs font-normal text-text-1">{configLabel(config)}</span>
      </h4>
      <dl className="grid grid-cols-2 gap-3 @xl:grid-cols-3">
        <Reading label={rates.length > 1 ? COPY.slowestCamera : COPY.eachCamera} value={`${slowestRate(candidate).toFixed(1)} ${COPY.checks}`} />
        <Reading label={COPY.slowest} value={duration(longest_ms)} />
        <Reading label={COPY.twice} value={percent(extra_pct)} />
      </dl>
      {rates.length > 1 && (
        <ul aria-label={COPY.eachCamera} className="border-t border-line-0 pt-2 text-sm">
          {rates.map((rate, index) => (
            <li key={index} className="flex justify-between gap-3 py-0.5">
              <span className="min-w-0 truncate text-text-1">{engine.cameras[index]?.name ?? COPY.unregisteredCamera(index + 1)}</span>
              <span className="mono whitespace-nowrap">
                {rate.toFixed(1)} {COPY.checks}
              </span>
            </li>
          ))}
        </ul>
      )}
      <p className="text-sm text-text-2">{COPY.fullCheck(duration(full_ms))}</p>
    </section>
  );
}

function ResultsTable({ label, rows }: { label: string; rows: { id: string; name: string; candidate: BenchmarkCandidate; selected: boolean }[] }) {
  return (
    <div tabIndex={0} role="region" aria-label={label} className="overflow-x-auto">
      <table aria-label={label} className="w-full text-right text-xs">
        <thead className="text-text-2">
          <tr>
            {[label === COPY.hardware ? COPY.hardware : COPY.model, COPY.checks, COPY.slowest, COPY.twice].map((heading) => (
              <th key={heading} scope="col" className="px-1.5 py-2 font-medium first:pl-0 first:text-left last:pr-0">
                {heading}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map(({ id, name, candidate, selected }) => (
            <tr key={id} className={`border-t border-line-0 ${selected ? "font-semibold text-accent" : ""}`}>
              <th scope="row" className="py-2 pr-1.5 text-left font-medium">
                {name}
              </th>
              <td className="mono px-1.5">{slowestRate(candidate).toFixed(1)}</td>
              <td className="mono px-1.5 whitespace-nowrap">{duration(candidate.longest_ms)}</td>
              <td className="mono pl-1.5">{percent(candidate.extra_pct)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function Comparison({
  engine,
  tested,
  shown,
  selected,
  recommended,
  chosenId,
  onHardware,
}: {
  engine: EngineState;
  tested: BenchmarkCandidate[];
  shown: BenchmarkCandidate[];
  selected?: BenchmarkCandidate;
  recommended?: BenchmarkCandidate;
  chosenId?: string;
  onHardware: (id?: string) => void;
}) {
  const skipped = engine.detection.benchmark.skipped ?? [];
  const settings = selected ? tested.filter(({ model }) => model === selected.model) : [];
  return (
    <details className="border-t border-line-0">
      <summary className="cursor-pointer py-3 text-sm font-semibold">{COPY.compare}</summary>
      <div className="space-y-4 pb-4">
        <ResultsTable
          label={COPY.onHub}
          rows={shown.map((candidate) => ({ id: candidate.id, name: MODEL_NAMES[candidate.model], candidate, selected: candidate === selected }))}
        />
        {skipped.length > 0 && (
          <ul aria-label={COPY.skipped} className="space-y-1 text-sm text-text-1">
            {skipped.map(({ model, provider, reason }) => (
              <li key={`${model}:${provider}:${reason}`}>
                <span className="font-semibold">{MODEL_NAMES[model]}</span>
                {provider && ` · ${providerLabel(provider)}`} · {reason}
              </li>
            ))}
          </ul>
        )}
        {selected && settings.length > 1 && (
          <>
            <label className="block">
              <span className="label mb-1.5 block">{COPY.hardwareFor(MODEL_NAMES[selected.model])}</span>
              <select className="field" value={chosenId ?? ""} onChange={(event) => onHardware(event.target.value || undefined)}>
                <option value="">{COPY.hardwareAuto(configLabel(candidateFor(selected.model, tested, recommended)!.config))}</option>
                {settings.map(({ id, config }) => (
                  <option key={id} value={id}>
                    {configLabel(config)}
                  </option>
                ))}
              </select>
            </label>
            <ResultsTable
              label={COPY.hardware}
              rows={settings.map((candidate) => ({ id: candidate.id, name: configLabel(candidate.config), candidate, selected: candidate === selected }))}
            />
          </>
        )}
      </div>
    </details>
  );
}
