import { Activity, Check, CircleCheck, Download, TriangleAlert } from "lucide-react";
import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import {
  activeProfile, candidateFor, configLabel, duration, isBenchmarking, fileSize, percent, PRIORITIES, recommendedCandidate, relativeChange, sameConfig,
  savedPrintRates, sensitivityLevel, slowestRate, testedCandidates,
} from "../detection";
import { COPY } from "../detectionCopy";
import { DETECTORS, isDetector, MODEL_NAMES, PREVIOUS_MODELS, type DetectorId, type ModelId } from "../models";
import { useStore } from "../store";
import type { BenchmarkCandidate, EngineState, Priority } from "../types";
import { BenchmarkRun } from "./BenchmarkRun";
import { BenchmarkSetup, heavyEstimate, HeavySpace } from "./BenchmarkSetup";
import { SaveStatus } from "./SaveStatus";
import { Segmented } from "./Segmented";
import { Sensitivity } from "./Sensitivity";

const HEAVY: DetectorId = "heavy-3.3";
const PANEL = "space-y-3 border border-line-0 bg-ink-1 p-3.5";

function Reading({ label, value }: { label: string; value: string }) {
  return (
    <div className="min-w-0">
      <dt className="text-xs text-text-1">{label}</dt>
      <dd className="mono text-sm">{value}</dd>
    </div>
  );
}

function ModelCard({
  model,
  selected,
  tag,
  recommended = false,
  optional = false,
  disabled = false,
  speed,
  unit,
  caught,
  flagged,
  onSelect,
}: {
  model: DetectorId;
  selected: boolean;
  tag: string;
  recommended?: boolean;
  optional?: boolean;
  disabled?: boolean;
  speed?: string;
  unit: string;
  caught: number;
  flagged: number;
  onSelect: () => void;
}) {
  return (
    <button
      type="button"
      aria-pressed={optional ? undefined : selected}
      disabled={disabled}
      onClick={onSelect}
      className={`grid grid-cols-[minmax(0,1fr)_auto] gap-x-2 gap-y-2 border p-3 text-left transition-colors enabled:cursor-pointer @xl:grid-cols-1 ${
        selected ? "border-accent bg-accent/5 outline outline-accent" : optional ? "border-dashed border-line-1 bg-ink-1" : "border-line-0 enabled:hover:border-line-1"
      }`}
    >
      <span>
        <span className="flex items-center gap-2 text-base font-bold">
          {optional ? (
            <Download size={16} aria-hidden />
          ) : (
            <span aria-hidden className={`grid size-3.5 shrink-0 place-items-center rounded-full border ${selected ? "border-accent" : "border-line-1"}`}>
              {selected && <span className="size-2 rounded-full bg-accent" />}
            </span>
          )}
          {MODEL_NAMES[model]}
        </span>
        <span className={`label mt-1 flex items-center gap-1 ${recommended ? "text-ok" : ""}`}>
          {recommended && <Check size={14} aria-hidden />}
          {tag}
        </span>
      </span>
      <span className="flex min-h-8 items-baseline justify-end gap-1.5 @xl:justify-start">
        {speed && <span className="mono text-2xl font-medium">{speed}</span>}
        <span className="text-xs text-text-1">{unit}</span>
      </span>
      <span className="col-span-full grid grid-cols-2 gap-2 border-t border-line-0 pt-2 text-xs text-text-1 @xl:grid-cols-1 @xl:gap-1">
        {[[COPY.caught, caught] as const, [COPY.flagged, flagged] as const].map(([label, value]) => (
          <span key={label} className="flex flex-col justify-between gap-x-2 @xl:flex-row">
            {label}
            <span className="mono text-text-0">{percent(value)}</span>
          </span>
        ))}
      </span>
    </button>
  );
}

function RecommendationText({ engine, priority, recommended, tested }: { engine: EngineState; priority: Priority; recommended?: BenchmarkCandidate; tested: BenchmarkCandidate[] }) {
  if (!recommended) return <>{COPY.noMatch(COPY.priorities[priority])}</>;
  const rate = slowestRate(recommended).toFixed(1);
  const caught = ({ model, profile }: BenchmarkCandidate) => savedPrintRates(engine.detection.models[model], profile)[engine.detection.models[model].recommended][0];
  const lighter = DETECTORS.slice(0, DETECTORS.indexOf(recommended.model))
    .flatMap((model) => candidateFor(model, tested) ?? [])
    .at(-1);
  const more = lighter && priority !== "speed" && caught(recommended) > caught(lighter);
  return (
    <>
      <strong className="text-text-0">{COPY.isRecommended(MODEL_NAMES[recommended.model])}</strong>{" "}
      {more ? COPY.caughtMore(relativeChange(caught(recommended), caught(lighter)), MODEL_NAMES[lighter.model], rate) : COPY.fastest(rate)}
    </>
  );
}

function HubResults({ engine, candidate }: { engine: EngineState; candidate: BenchmarkCandidate }) {
  const { rates, longest_ms, full_ms, extra_pct, model, config } = candidate;
  return (
    <section aria-label={COPY.onHub} className={PANEL}>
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

function HeavyOffer({ engine, cameras }: { engine: EngineState; cameras: number }) {
  const send = useStore((s) => s.send);
  const starting = useStore((s) => s.isPending("benchmark.start"));
  const { heavy } = engine.detection;
  return (
    <section aria-label={COPY.heavyOffer} className={PANEL}>
      <h4 className="text-sm font-semibold">{COPY.heavyOffer}</h4>
      <p className="text-sm text-text-1">{heavyEstimate(heavy, cameras)}</p>
      <div className="flex flex-wrap items-center justify-between gap-3 border-t border-line-0 pt-3">
        <HeavySpace heavy={heavy} />
        <button
          type="button"
          className="btn grow gap-2 whitespace-normal @xl:grow-0"
          disabled={starting || Boolean(heavy.blocked)}
          onClick={() => send({ cmd: "benchmark.start", camera_count: cameras, include_heavy: true })}
        >
          <Download size={16} aria-hidden />
          {COPY.includeHeavy} · {fileSize(heavy.download_bytes)}
        </button>
      </div>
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

function Comparison({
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
            {skipped.map(({ model, reason }) => (
              <li key={`${model}:${reason}`}>
                <span className="font-semibold">{MODEL_NAMES[model]}</span> · {reason}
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

function Message({ children, warning = false }: { children: ReactNode; warning?: boolean }) {
  const Icon = warning ? TriangleAlert : CircleCheck;
  return (
    <div role="status" className="flex items-start gap-2 text-sm leading-relaxed text-text-1">
      <Icon size={18} aria-hidden className={`mt-0.5 shrink-0 ${warning ? "text-warn" : "text-ok"}`} />
      <div className="min-w-0">{children}</div>
    </div>
  );
}

function Picker({
  engine,
  priority,
  onPriority,
  justTested,
  onBenchmark,
}: {
  engine: EngineState;
  priority: Priority;
  onPriority: (priority: Priority) => void;
  justTested: boolean;
  onBenchmark: () => void;
}) {
  const { settings, detection, monitors, cameras, stats } = engine;
  const { benchmark, heavy, models } = detection;
  const updateSettings = useStore((s) => s.updateSettings);
  const updateMonitor = useStore((s) => s.updateMonitor);
  const send = useStore((s) => s.send);
  const switching = useStore((s) => "settings:model" in s.optimistic || s.isPending("benchmark.apply"));
  const [picked, setPicked] = useState<ModelId | "recommended">(justTested ? "recommended" : settings.model);
  const [hardware, setHardware] = useState<Partial<Record<DetectorId, string>>>({});
  const [monitorId, setMonitorId] = useState(monitors[0]?.id);
  const [previewLevels, setPreviewLevels] = useState<Partial<Record<DetectorId, number>>>({});

  const tested = testedCandidates(benchmark);
  const recommended = recommendedCandidate(benchmark, priority);
  const selected = picked === "recommended" ? (recommended?.model ?? settings.model) : picked;
  const detector = isDetector(selected) ? selected : undefined;
  const monitor = monitors.find(({ id }) => id === monitorId) ?? monitors[0];
  const candidateOf = (model: DetectorId) => candidateFor(model, tested, recommended, hardware[model]);
  const candidate = detector && candidateOf(detector);
  const inUse = selected === settings.model && (!candidate || sameConfig(candidate.config, settings.inference));
  const levelOf = (model: DetectorId) => (monitor ? sensitivityLevel(monitor, model, models[model]) : (previewLevels[model] ?? models[model].recommended));
  const ratesOf = (model: DetectorId) => savedPrintRates(models[model], candidateOf(model)?.profile ?? activeProfile(settings, model));
  const tunedAway = tested.some(({ model }) => levelOf(model) !== models[model].recommended);

  const setLevel = (model: DetectorId, level: number) => {
    if (monitor) updateMonitor(monitor.id, { sensitivity_by_model: { ...monitor.sensitivity_by_model, [model]: level } });
    else setPreviewLevels({ ...previewLevels, [model]: level });
  };
  const apply = () => {
    if (candidate) send({ cmd: "benchmark.apply", run_id: benchmark.run_id, candidate_id: candidate.id, priority });
    else updateSettings({ model: selected }, "model");
  };
  const showRecommendation = () => {
    setHardware({});
    setPicked("recommended");
  };
  const applyLabel = switching
    ? COPY.switching
    : inUse
      ? COPY.inUse
      : candidate && candidate === recommended
        ? COPY.useRecommendation
        : selected === settings.model
          ? COPY.useSettings
          : COPY.use(MODEL_NAMES[selected]);

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0 flex-1 basis-40">
          <h3 tabIndex={-1} data-view-heading className="text-xl font-bold">
            {COPY.title}
          </h3>
          {tested.length > 0 && benchmark.camera_count && <p className="text-sm text-text-1">{COPY.tested(COPY.cameraCount(benchmark.camera_count))}</p>}
        </div>
        <button type="button" className="btn gap-2" onClick={onBenchmark}>
          <Activity size={16} aria-hidden />
          {COPY.benchmark}
        </button>
      </div>

      {benchmark.status === "error" && <Message warning>{COPY.failed(benchmark.error ?? "")}</Message>}
      {benchmark.status === "cancelled" && <Message warning>{COPY.cancelled}</Message>}
      {tested.length > 0 ? (
        <>
          <Segmented
            label={COPY.priority}
            hideLabel
            options={PRIORITIES}
            value={priority}
            onChange={(value) => {
              onPriority(value);
              showRecommendation();
            }}
          />
          <Message warning={!recommended}>
            {justTested && <strong className="text-text-0">{COPY.complete} </strong>}
            <RecommendationText engine={engine} priority={priority} recommended={recommended} tested={tested} />
            {recommended && tunedAway && ` ${COPY.suggestedLevels}`}
            {recommended && candidate !== recommended && (
              <button type="button" className="btn-inline ml-2" onClick={showRecommendation}>
                {COPY.preview(MODEL_NAMES[recommended.model])}
              </button>
            )}
          </Message>
        </>
      ) : (
        <p className="text-sm text-text-1">
          {COPY.intro} {COPY.staysInUse}
        </p>
      )}

      <div className="space-y-2">
        <div role="group" aria-label={COPY.title} className="grid gap-2 @xl:grid-cols-3">
          {DETECTORS.map((model) => {
            const [caught, flagged] = ratesOf(model)[levelOf(model)];
            const result = candidateOf(model);
            const optional = model === HEAVY && !heavy.installed;
            const isRecommended = result !== undefined && result === recommended;
            const estimate = optional && !heavy.blocked && heavy.estimated_fps !== null ? heavy.estimated_fps / (benchmark.camera_count ?? Math.max(1, cameras.length)) : undefined;
            return (
              <ModelCard
                key={model}
                model={model}
                selected={selected === model}
                optional={optional}
                disabled={optional && Boolean(heavy.blocked)}
                recommended={isRecommended}
                tag={
                  isRecommended ? COPY.recommended
                  : model === settings.model ? COPY.inUse
                  : optional ? (heavy.blocked ? COPY.unavailable : COPY.optional)
                  : result ? COPY.testedHere
                  : COPY.untested
                }
                speed={result ? slowestRate(result).toFixed(1) : estimate === undefined ? undefined : `~${estimate.toFixed(1)}`}
                unit={result ? COPY.checks : estimate === undefined ? COPY.unknownSpeed : COPY.estimatedChecks}
                caught={caught}
                flagged={flagged}
                onSelect={optional ? onBenchmark : () => setPicked(model)}
              />
            );
          })}
        </div>
        <p className="text-xs text-text-2">{tested.length ? COPY.perCamera : COPY.cardsUntested}</p>
      </div>

      {candidate && <HubResults engine={engine} candidate={candidate} />}
      {!heavy.installed && <HeavyOffer engine={engine} cameras={benchmark.camera_count ?? Math.max(1, cameras.length)} />}
      {tested.length > 0 && (
        <Comparison
          engine={engine}
          tested={tested}
          shown={DETECTORS.flatMap((model) => candidateOf(model) ?? [])}
          selected={candidate}
          recommended={recommended}
          chosenId={detector && hardware[detector]}
          onHardware={(id) => setHardware({ ...hardware, [detector!]: id })}
        />
      )}

      {detector && (
        <section aria-label={COPY.sensitivityFor(MODEL_NAMES[detector])} className="space-y-2 border-t border-line-0 pt-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h4 className="text-base font-bold">{COPY.sensitivityFor(MODEL_NAMES[detector])}</h4>
            <select className="field max-w-52" aria-label={COPY.monitor} value={monitor?.id ?? ""} onChange={(event) => setMonitorId(event.target.value)}>
              {monitor ? (
                monitors.map(({ id, name }) => (
                  <option key={id} value={id}>
                    {name}
                  </option>
                ))
              ) : (
                <option value="">{COPY.previewMonitor}</option>
              )}
            </select>
          </div>
          <Sensitivity
            model={detector}
            rates={ratesOf(detector)}
            recommended={models[detector].recommended}
            level={levelOf(detector)}
            onChange={(level) => setLevel(detector, level)}
          />
          {monitor && (
            <div className="flex justify-end empty:hidden">
              <SaveStatus scope={`monitor:${monitor.id}`} />
            </div>
          )}
        </section>
      )}

      <details open={!isDetector(settings.model)} className="border-t border-line-0">
        <summary className="cursor-pointer py-3 text-sm font-semibold">{COPY.previousModels}</summary>
        <div className="space-y-2 pb-1">
          <Segmented
            label={COPY.previousModels}
            hideLabel
            options={PREVIOUS_MODELS.map((model) => ({ value: model, label: MODEL_NAMES[model] }))}
            value={isDetector(selected) ? null : selected}
            onChange={setPicked}
          />
          <p className="text-sm text-text-2">{COPY.previousHint}</p>
        </div>
      </details>

      <div className="flex flex-wrap items-center justify-between gap-3 border-t border-line-0 bg-ink-1 p-3.5">
        <div className="min-w-0 flex-1 basis-40">
          <span className="label block">{COPY.inUse}</span>
          <span className="text-sm font-semibold">
            {MODEL_NAMES[settings.model]} · {settings.inference ? configLabel(settings.inference) : stats.inference_device}
          </span>
        </div>
        <div className="flex grow flex-wrap justify-end gap-2 @xl:grow-0">
          {!inUse && !switching && selected !== settings.model && (
            <button type="button" className="btn grow @xl:grow-0" onClick={() => setPicked(settings.model)}>
              {COPY.keepCurrent}
            </button>
          )}
          <button type="button" className="btn btn-primary grow @xl:grow-0" disabled={inUse || switching} onClick={apply}>
            {applyLabel}
          </button>
        </div>
      </div>
    </div>
  );
}

export function DetectionModel({ settingUp, onSettingUp }: { settingUp: boolean; onSettingUp: (settingUp: boolean) => void }) {
  const engine = useStore((s) => s.engine);
  const [chosenPriority, setPriority] = useState<Priority>();
  const priority = chosenPriority ?? engine?.settings.detection_priority ?? "balanced";
  const running = engine ? isBenchmarking(engine.detection.benchmark) : false;
  const [finished, setFinished] = useState(false);
  const [wasRunning, setWasRunning] = useState(running);
  if (wasRunning !== running) {
    setWasRunning(running);
    setFinished(!running);
  }
  const view = running ? "run" : settingUp ? "setup" : "picker";
  const shown = useRef(view);
  const group = useRef<HTMLDivElement>(null);
  const heldFocus = document.activeElement === document.body || (group.current?.contains(document.activeElement) ?? false);

  useEffect(() => {
    if (finished && settingUp) onSettingUp(false);
  }, [finished]);

  useLayoutEffect(() => {
    if (shown.current === view) return;
    shown.current = view;
    if (heldFocus) group.current?.querySelector<HTMLElement>("[data-view-heading]")?.focus();
  }, [view]);

  if (!engine) return null;
  const { benchmark } = engine.detection;
  return (
    <div ref={group} className="@container">
      {view === "run" && <BenchmarkRun benchmark={benchmark} />}
      {view === "setup" && <BenchmarkSetup priority={priority} onPriority={setPriority} onBack={() => onSettingUp(false)} />}
      {view === "picker" && (
        <Picker
          engine={engine}
          priority={priority}
          onPriority={setPriority}
          justTested={finished && benchmark.status === "done"}
          onBenchmark={() => onSettingUp(true)}
        />
      )}
    </div>
  );
}

export function GuidedDetectionModel() {
  const [settingUp, setSettingUp] = useState(false);
  return <DetectionModel settingUp={settingUp} onSettingUp={setSettingUp} />;
}
