import { Activity, Check, CircleCheck, Download, TriangleAlert } from "lucide-react";
import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import {
  activeProfile, candidateFor, isBenchmarking, percent, PRIORITIES, recommendedCandidate, relativeChange, sameConfig,
  savedPrintRates, sensitivityLevel, sensitivityPatch, slowestRate, testedCandidates,
} from "../detection";
import { COPY } from "../detectionCopy";
import { DETECTORS, isDetector, MODEL_NAMES, PREVIOUS_MODELS, type DetectorId, type ModelId } from "../models";
import { useStore } from "../store";
import type { BenchmarkCandidate, EngineState, Priority } from "../types";
import { Comparison, HubResults } from "./BenchmarkResults";
import { BenchmarkRun } from "./BenchmarkRun";
import { BenchmarkSetup } from "./BenchmarkSetup";
import { SaveStatus } from "./SaveStatus";
import { Segmented } from "./Segmented";
import { Sensitivity } from "./Sensitivity";

const HEAVY: DetectorId = "heavy-3.3";
function ModelCard({
  model,
  selected,
  tag,
  recommended = false,
  optional = false,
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
      onClick={onSelect}
      className={`grid grid-cols-[minmax(0,1fr)_auto] gap-x-2 gap-y-2 border p-3 text-left transition-colors cursor-pointer @xl:grid-cols-1 ${
        selected ? "border-accent bg-accent/5 outline outline-accent" : optional ? "border-dashed border-line-1 bg-ink-1" : "border-line-0 hover:border-line-1"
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
      {more && <>{COPY.caughtMore(relativeChange(caught(recommended), caught(lighter)), MODEL_NAMES[lighter.model])} </>}
      {COPY.estimatedRate(rate, recommended.rates.length)}
    </>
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
  onBenchmark: (downloadHeavy: boolean) => void;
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
  const cameraCount = tested.length ? benchmark.camera_count! : Math.max(1, cameras.length);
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
    if (monitor) updateMonitor(monitor.id, sensitivityPatch(monitor, model, level));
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
          {tested.length > 0 && <p className="text-sm text-text-1">{COPY.tested(COPY.cameraCount(cameraCount))}</p>}
        </div>
        <button type="button" className="btn gap-2" onClick={() => onBenchmark(false)}>
          <Activity size={16} aria-hidden />
          {COPY.benchmark}
        </button>
      </div>

      {(benchmark.status === "error" || benchmark.status === "cancelled") && (
        <Message warning>
          {benchmark.status === "error" ? COPY.failed(benchmark.error ?? "") : COPY.cancelled}
          {tested.length > 0 && ` ${COPY.lastTest}`}
        </Message>
      )}
      {benchmark.stale ? <Message warning>{COPY.stale}</Message> : benchmark.slowed && <Message warning>{COPY.slowed}</Message>}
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
            const estimate = optional && !heavy.blocked && heavy.estimated_fps !== null ? heavy.estimated_fps / cameraCount : undefined;
            return (
              <ModelCard
                key={model}
                model={model}
                selected={selected === model}
                optional={optional}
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
                onSelect={() => (optional ? onBenchmark(true) : setPicked(model))}
              />
            );
          })}
        </div>
        <p className="text-xs text-text-2">{tested.length ? COPY.perCamera : COPY.cardsUntested}</p>
        <p className="text-xs text-text-2">{COPY.builtWith}</p>
      </div>

      {candidate && <HubResults engine={engine} candidate={candidate} />}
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
            {MODEL_NAMES[settings.model]} · {stats.inference_device}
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
  const [downloadHeavy, setDownloadHeavy] = useState(false);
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
      {view === "setup" && <BenchmarkSetup priority={priority} onPriority={setPriority} downloadHeavy={downloadHeavy} onBack={() => onSettingUp(false)} />}
      {view === "picker" && (
        <Picker
          engine={engine}
          priority={priority}
          onPriority={setPriority}
          justTested={finished && benchmark.status === "done"}
          onBenchmark={(withHeavy) => {
            setDownloadHeavy(withHeavy);
            onSettingUp(true);
          }}
        />
      )}
    </div>
  );
}

export function GuidedDetectionModel() {
  const [settingUp, setSettingUp] = useState(false);
  return <DetectionModel settingUp={settingUp} onSettingUp={setSettingUp} />;
}
