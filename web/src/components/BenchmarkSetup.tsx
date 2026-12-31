import { Activity, ChevronLeft, Download } from "lucide-react";
import { useId, useState } from "react";
import { fileSize, PRIORITIES } from "../detection";
import { COPY } from "../detectionCopy";
import { useStore } from "../store";
import type { HeavyModel, Priority } from "../types";
import { BenchmarkSteps } from "./BenchmarkRun";
import { Segmented } from "./Segmented";

const CAMERA_CHOICES = 8;

function HeavySpace({ heavy }: { heavy: HeavyModel }) {
  return heavy.blocked ? (
    <p className="text-sm text-bad">{heavy.blocked}</p>
  ) : (
    <p className="text-sm text-text-2">{COPY.heavySpace(fileSize(heavy.required_bytes), fileSize(heavy.free_bytes))}</p>
  );
}

function heavyEstimate({ estimated_fps }: HeavyModel, cameras: number): string {
  return estimated_fps === null ? COPY.heavyUnknown : COPY.heavyEstimate(estimated_fps / cameras);
}

export function BenchmarkSetup({
  priority,
  onPriority,
  downloadHeavy,
  onBack,
}: {
  priority: Priority;
  onPriority: (priority: Priority) => void;
  downloadHeavy: boolean;
  onBack: () => void;
}) {
  const registered = useStore((s) => s.engine!.cameras.length);
  const heavy = useStore((s) => s.engine!.detection.heavy);
  const send = useStore((s) => s.send);
  const starting = useStore((s) => s.isPending("benchmark.start"));
  const hintId = useId();
  const [cameras, setCameras] = useState(Math.max(1, registered));
  const [download, setDownload] = useState(downloadHeavy);
  const downloading = download && !heavy.installed && !heavy.blocked;
  const choices = Array.from({ length: Math.max(CAMERA_CHOICES, registered) }, (_, index) => index + 1);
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
      <section aria-label={COPY.whatHappens} className="space-y-3 border-y border-line-0 py-4">
        <div className="flex flex-wrap items-baseline justify-between gap-x-3">
          <h4 className="text-sm font-semibold">{heavy.installed ? COPY.allModels : COPY.lightAndStandard}</h4>
          <span className="text-sm text-text-2">{heavy.installed ? COPY.heavyInstalled : COPY.included}</span>
        </div>
        {!heavy.installed && (
          <div className={`space-y-1.5 border px-3.5 py-3 ${downloading ? "border-accent bg-accent/5" : "border-line-0 bg-ink-1"}`}>
            <label className="flex min-h-9 flex-wrap items-center gap-x-3 pointer-coarse:min-h-11">
              <input
                type="checkbox"
                className="size-4 accent-accent"
                checked={downloading}
                disabled={Boolean(heavy.blocked)}
                onChange={(event) => setDownload(event.target.checked)}
              />
              <span className="flex-1 text-sm font-semibold">{COPY.includeHeavy}</span>
              <span className="mono text-xs text-text-1">{fileSize(heavy.download_bytes)}</span>
            </label>
            <p className="text-sm text-text-1">{heavyEstimate(heavy, cameras)}</p>
            <HeavySpace heavy={heavy} />
          </div>
        )}
      </section>
      <details>
        <summary className="cursor-pointer py-2 text-sm font-semibold">{COPY.whatHappens}</summary>
        <BenchmarkSteps download={downloading} />
      </details>
      <div className="flex flex-wrap justify-end gap-2">
        <button type="button" className="btn" onClick={onBack}>
          {COPY.cancel}
        </button>
        <button
          type="button"
          className="btn btn-primary grow gap-2 whitespace-normal @xl:grow-0"
          disabled={starting}
          onClick={() => send({ cmd: "benchmark.start", camera_count: cameras, include_heavy: heavy.installed || downloading })}
        >
          {downloading ? <Download size={16} aria-hidden /> : <Activity size={16} aria-hidden />}
          {starting ? COPY.starting : COPY.run}
        </button>
      </div>
      <p className="text-sm text-text-2">{COPY.staysInUse}</p>
    </div>
  );
}
