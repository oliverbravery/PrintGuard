import { Gauge, SlidersHorizontal, Target } from "lucide-react";
import { COPY } from "./detectionCopy";
import type { DetectorId } from "./models";
import type { Benchmark, BenchmarkCandidate, DetectorInfo, DetectionProfile, EngineState, EngineStats, InferenceConfig, Monitor, Priority, SavedPrintRates } from "./types";

export const PRIORITIES: { value: Priority; label: string; icon: typeof Gauge }[] = [
  { value: "speed", label: COPY.priorities.speed, icon: Gauge },
  { value: "balanced", label: COPY.priorities.balanced, icon: SlidersHorizontal },
  { value: "accuracy", label: COPY.priorities.accuracy, icon: Target },
];

export const percent = (value: number) => `${value.toFixed(1)}%`;
export const fileSize = (bytes: number) => (bytes >= 1e9 ? `${(bytes / 1e9).toFixed(1)} GB` : `${Math.round(bytes / 1e6)} MB`);
export const duration = (ms: number) => (ms >= 1000 ? `${(ms / 1000).toFixed(2)} s` : `${Math.round(ms)} ms`);
export const checksPerSecond = (rate: number) => `${rate.toFixed(1)} ${COPY.checks}`;
export const relativeChange = (value: number, base: number) => percent((Math.abs(value - base) / base) * 100);

const speed = (rate?: number) => (rate === undefined ? "-" : checksPerSecond(rate));

export const speedReadouts = (stats?: EngineStats) => [
  { label: "Live", value: speed(stats?.checks_per_second) },
  { label: "Last minute", value: speed(stats?.checks_per_second_minute) },
  { label: "Latency", value: stats ? `${stats.infer_ms.toFixed(0)} ms` : "-" },
];

export const isBenchmarking = ({ status }: Benchmark) => status === "running" || status === "downloading";

export function recommendedCandidate(benchmark: Benchmark, priority: Priority): BenchmarkCandidate | undefined {
  return benchmark.candidates?.find(({ id }) => id === benchmark.recommendations?.[priority]);
}

export function candidateFor(model: DetectorId, tested: BenchmarkCandidate[], recommended?: BenchmarkCandidate, chosenId?: string): BenchmarkCandidate | undefined {
  const candidates = tested.filter((candidate) => candidate.model === model);
  const automatic = recommended?.model === model ? recommended : candidates[0];
  return candidates.find(({ id }) => id === chosenId) ?? automatic;
}

export function sameConfig(a: InferenceConfig, b?: InferenceConfig | null): boolean {
  return a.provider === b?.provider && a.threads === b.threads && a.workers === b.workers && a.profile === b.profile;
}

const PROVIDERS: Record<string, string> = { cpu: "CPU", coreml: "Core ML", accelerator: "GPU or NPU" };

export function providerLabel(provider: string): string {
  const [name, hardware] = provider.split(":");
  return PROVIDERS[name] ?? `${name.replace("ExecutionProvider", "")} ${hardware}`;
}

export function configLabel({ provider, threads, workers, profile }: InferenceConfig): string {
  const plural = (count: number, noun: string) => `${count} ${noun}${count === 1 ? "" : "s"}`;
  return [providerLabel(provider), plural(threads, "thread"), workers > 1 && plural(workers, "worker"), profile === "fewer" && COPY.fewerChecks].filter(Boolean).join(" · ");
}

export function activeProfile({ model, inference }: EngineState["settings"], id: DetectorId): DetectionProfile {
  return model === id && inference ? inference.profile : "normal";
}

export function savedPrintRates(info: DetectorInfo, profile: DetectionProfile): SavedPrintRates[] {
  return info.profiles[profile]!.rates;
}

export function sensitivityLevel(monitor: Monitor | undefined, model: DetectorId, info: DetectorInfo): number {
  return monitor?.sensitivity_by_model?.[model] ?? info.recommended;
}

export function sensitivityPatch(model: DetectorId, level: number): Pick<Monitor, "sensitivity_by_model"> {
  return { sensitivity_by_model: { [model]: level } };
}
