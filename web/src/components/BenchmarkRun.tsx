import { ChartColumn, CircleCheck, Clock, Download, Timer } from "lucide-react";
import { useState } from "react";
import { COPY } from "../detectionCopy";
import { MODEL_NAMES } from "../models";
import { useStore } from "../store";
import type { Benchmark } from "../types";
import { Progress } from "./Progress";

const DOWNLOAD_STEP = { ...COPY.steps.download, icon: Download };
const TEST_STEPS = [
  { ...COPY.steps.test, icon: Timer },
  { ...COPY.steps.recommend, icon: ChartColumn },
];

export function BenchmarkSteps({ download, current }: { download: boolean; current?: string }) {
  const steps = download ? [DOWNLOAD_STEP, ...TEST_STEPS] : TEST_STEPS;
  const now = steps.findIndex(({ title }) => title === current);
  return (
    <ol className="divide-y divide-line-0">
      {steps.map(({ title, detail, icon }, index) => {
        const Icon = index < now ? CircleCheck : index === now ? Clock : icon;
        return (
          <li key={title} aria-current={index === now ? "step" : undefined} className="flex gap-3 py-3">
            <Icon size={18} aria-hidden className={`mt-0.5 shrink-0 ${index < now ? "text-ok" : index === now ? "text-accent" : "text-text-2"}`} />
            <div>
              <div className={`text-sm font-semibold ${index > now ? "text-text-1" : ""}`}>{title}</div>
              <div className="text-sm text-text-2">{detail}</div>
            </div>
          </li>
        );
      })}
    </ol>
  );
}

export function BenchmarkRun({ benchmark }: { benchmark: Benchmark }) {
  const send = useStore((s) => s.send);
  const cancelling = useStore((s) => s.isPending("benchmark.cancel"));
  const { downloading } = benchmark;
  const [downloaded, setDownloaded] = useState(Boolean(downloading));
  if (downloading && !downloaded) setDownloaded(true);
  const done = Math.round((benchmark.progress ?? 0) * 100);
  return (
    <div className="space-y-5">
      <div>
        <h3 tabIndex={-1} data-view-heading className="text-xl font-bold">
          {downloading ? COPY.downloadingModel(MODEL_NAMES[downloading]) : COPY.running}
        </h3>
        {benchmark.camera_count && <p className="mt-1 text-sm text-text-1">{COPY.cameraCount(benchmark.camera_count)}</p>}
      </div>
      <Progress key={downloading} label={downloading ? COPY.downloadOf(MODEL_NAMES[downloading]) : COPY.progress} value={done} total={100} text={`${done}%`} />
      <BenchmarkSteps download={downloaded} current={(downloading ? COPY.steps.download : COPY.steps.test).title} />
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="min-w-0 flex-1 basis-56 text-sm text-text-2">{COPY.staysInUse}</p>
        <button type="button" className="btn" disabled={cancelling} onClick={() => send({ cmd: "benchmark.cancel", run_id: benchmark.run_id })}>
          {cancelling ? COPY.cancelling : COPY.cancel}
        </button>
      </div>
    </div>
  );
}
