import { Activity, ChevronLeft, Download } from "lucide-react";
import { useId, useState } from "react";
import { useFocusKept } from "../a11y";
import { fileSize, PRIORITIES } from "../detection";
import { COPY } from "../detectionCopy";
import { DETECTORS, MODEL_NAMES, type DetectorId } from "../models";
import { useStore } from "../store";
import type { Priority } from "../types";
import { BenchmarkSteps } from "./BenchmarkRun";
import { DownloadSpace, LicenceLink, RecheckSpace } from "./ModelDownload";
import { Segmented } from "./Segmented";

const CAMERA_CHOICES = 8;

const HEAVY: DetectorId = "heavy-3.3";
const STANDARD: DetectorId = "standard-3.3";

function heavyEstimate(estimatedFps: number | null, cameras: number): string {
  return estimatedFps === null ? COPY.heavyUnknown : COPY.heavyEstimate(estimatedFps / cameras);
}

export function BenchmarkSetup({
  priority,
  onPriority,
  onBack,
}: {
  priority: Priority;
  onPriority: (priority: Priority) => void;
  onBack: () => void;
}) {
  const registered = useStore((s) => s.engine!.cameras.length);
  const { downloads, benchmark_downloads, benchmark_cameras_max, install } = useStore((s) => s.engine!.detection);
  const send = useStore((s) => s.send);
  const starting = useStore((s) => s.isPending("benchmark.start"));
  const hintId = useId();
  const files = useFocusKept<HTMLElement>();
  const [cameras, setCameras] = useState(Math.min(Math.max(1, registered), benchmark_cameras_max));
  const [ticked, setTicked] = useState<DetectorId[]>([]);
  const downloadable = (model: DetectorId) => ticked.includes(model) && !downloads[model].installed && !downloads[model].blocked;
  const standardIncluded = downloads[STANDARD].installed || downloadable(STANDARD);
  const testable = (model: DetectorId) => model !== HEAVY || standardIncluded;
  const chosen = DETECTORS.filter((model) => downloadable(model) && testable(model));
  const total = benchmark_downloads.choices.find(({ models }) => models.join() === chosen.join());
  const installed = DETECTORS.filter((model) => downloads[model].installed);
  const missing = DETECTORS.filter((model) => !downloads[model].installed);
  const short = missing.some((model) => downloads[model].blocked) || total?.fits === false;
  const busy = install?.status === "downloading";
  const choices = Array.from({ length: Math.min(Math.max(CAMERA_CHOICES, registered), benchmark_cameras_max) }, (_, index) => index + 1);
  return (
    <div className="space-y-5">
      <button type="button" className="page-back" onClick={onBack}>
        <ChevronLeft size={16} aria-hidden />
        {COPY.back}
      </button>
      <div>
        <h3 tabIndex={-1} data-view-heading className="text-xl font-bold">
          {COPY.benchmarkTitle}
        </h3>
        <p className="mt-1 text-sm text-text-1">{COPY.intro}</p>
      </div>
      <label className="block">
        <span className="mb-1.5 block text-sm font-semibold">{COPY.cameras}</span>
        <select className="field" value={cameras} aria-describedby={hintId} onChange={(event) => setCameras(Number(event.target.value))}>
          {choices.map((count) => (
            <option key={count} value={count}>
              {COPY.cameraCount(count)}
            </option>
          ))}
        </select>
        <span id={hintId} className="mt-1.5 block text-sm text-text-2">
          {COPY.registered(registered)} {COPY.camerasHint}
        </span>
      </label>
      <div className="space-y-1.5">
        <Segmented label={COPY.priority} options={PRIORITIES} value={priority} onChange={onPriority} />
        <p className="text-sm text-text-2">{COPY.priorityHints[priority]}</p>
      </div>
      <section ref={files} aria-label={COPY.whatHappens} className="space-y-3 border-y border-line-0 py-4">
        {installed.length > 0 ? (
          <div className="flex flex-wrap items-baseline justify-between gap-x-3">
            <h4 className="text-sm font-semibold">{COPY.alreadyInstalled}</h4>
            <span className="text-sm text-text-2">{installed.map((model) => MODEL_NAMES[model]).join(", ")}</span>
          </div>
        ) : (
          <p className="text-sm text-text-1">{COPY.noneInstalled}</p>
        )}
        {missing.map((model) => (
          <div key={model} className={`space-y-1.5 border px-3.5 py-3 ${chosen.includes(model) ? "border-accent bg-accent/5" : "border-line-0 bg-ink-1"}`}>
            <label className="flex min-h-9 flex-wrap items-center gap-x-3 pointer-coarse:min-h-11">
              <input
                type="checkbox"
                className="size-4 accent-accent"
                checked={chosen.includes(model)}
                disabled={Boolean(downloads[model].blocked) || !testable(model)}
                onChange={(event) => setTicked(event.target.checked ? [...ticked, model] : ticked.filter((other) => other !== model))}
              />
              <span className="flex-1 text-sm font-semibold">{COPY.includeModel(MODEL_NAMES[model])}</span>
              <span className="mono text-xs text-text-1">{fileSize(benchmark_downloads.added_bytes[model]!)}</span>
            </label>
            {model === HEAVY && <p className="text-sm text-text-1">{heavyEstimate(downloads[model].estimated_fps, cameras)}</p>}
            {downloads[model].blocked && <DownloadSpace {...downloads[model]} />}
          </div>
        ))}
        <div role="status" className="text-sm empty:hidden">
          {total && (
            <>
              <p className="font-semibold">{COPY.downloadTotal(fileSize(total.download_bytes))}</p>
              <p className="text-text-2">{COPY.space(fileSize(total.required_bytes), fileSize(downloads[STANDARD].free_bytes))}</p>
              {!total.fits && <p className="text-bad">{COPY.notEnoughSpace}</p>}
            </>
          )}
        </div>
        {short && <RecheckSpace />}
        {!standardIncluded && <p className="text-sm text-text-2">{COPY.needsStandard}</p>}
        {missing.length > 0 && (
          <p className="text-sm">
            <LicenceLink />
          </p>
        )}
      </section>
      <details>
        <summary className="cursor-pointer py-2 text-sm font-semibold">{COPY.whatHappens}</summary>
        <BenchmarkSteps download={chosen.length > 0} />
      </details>
      <div className="flex flex-wrap justify-end gap-2">
        <button type="button" className="btn" onClick={onBack}>
          {COPY.cancel}
        </button>
        <button
          type="button"
          className="btn btn-primary grow gap-2 whitespace-normal @xl:grow-0"
          disabled={starting || busy || (chosen.length ? !total?.fits : !installed.some(testable))}
          onClick={() => send({ cmd: "benchmark.start", camera_count: cameras, install: chosen })}
        >
          {chosen.length ? <Download size={16} aria-hidden /> : <Activity size={16} aria-hidden />}
          {starting ? COPY.starting : COPY.run}
        </button>
      </div>
      <p className="text-sm text-text-2">{busy ? COPY.installFirst : COPY.staysInUse}</p>
    </div>
  );
}
