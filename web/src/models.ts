export type ModelId = "legacy" | "light" | "standard";

export type ModelFamily = "printguard" | "obico" | "legacy";

export type FailureType = "spaghetti" | "first_layer" | "detachment";

export interface Benchmark {
  id: ModelId | "light-2026-11-23" | "obico-2025" | "obico-2023";
  short: string;
  name: string;
  family: ModelFamily;
  mb: number;
  ms: number;
  pr: number;
  roc: number;
  r80: number;
  r90: number;
  caught: number;
  alarmed: number;
  flagged: Record<FailureType, number>;
}

export const GOLD_TEST = { frames: 1534, hubs: 30, failedPrints: 20, goodPrints: 70 };

export const FAILURE_TYPES: { id: FailureType; label: string; frames: number; onCards: boolean }[] = [
  { id: "spaghetti", label: "Spaghetti", frames: 84, onCards: true },
  { id: "first_layer", label: "First layer", frames: 18, onCards: true },
  { id: "detachment", label: "Detachment", frames: 8, onCards: false },
];

export const FAMILIES: Record<ModelFamily, { name: string; colour: string; shape: "circle" | "square" | "diamond" }> = {
  printguard: { name: "PrintGuard", colour: "var(--color-series-orange)", shape: "circle" },
  obico: { name: "Obico", colour: "var(--color-series-blue)", shape: "square" },
  legacy: { name: "PrintGuard Legacy", colour: "var(--color-series-aqua)", shape: "diamond" },
};

export const BENCHMARKS: Benchmark[] = [
  { id: "standard", short: "Standard", name: "Standard (ConvNeXt-Atto)", family: "printguard", mb: 12.9, ms: 28.7, pr: 0.722, roc: 0.92, r80: 0.606, r90: 0.462, caught: 10, alarmed: 1, flagged: { spaghetti: 0.726, first_layer: 0.5, detachment: 0.375 } },
  { id: "light", short: "Light, 2 Dec 2026", name: "Light (MobileNetV4-S), 2 Dec 2026", family: "printguard", mb: 9.5, ms: 10.8, pr: 0.666, roc: 0.88, r80: 0.523, r90: 0.455, caught: 10, alarmed: 0, flagged: { spaghetti: 0.738, first_layer: 0.167, detachment: 0.625 } },
  { id: "light-2026-11-23", short: "Light, 23 Nov 2026", name: "Light (MobileNetV4-S), 23 Nov 2026", family: "printguard", mb: 9.5, ms: 11.2, pr: 0.613, roc: 0.858, r80: 0.47, r90: 0.402, caught: 5, alarmed: 1, flagged: { spaghetti: 0.726, first_layer: 0.056, detachment: 0.375 } },
  { id: "obico-2025", short: "Obico 2025", name: "Obico darknet, Dec 2025", family: "obico", mb: 193, ms: 360, pr: 0.628, roc: 0.82, r80: 0.538, r90: 0.455, caught: 3, alarmed: 0, flagged: { spaghetti: 0.226, first_layer: 0, detachment: 0 } },
  { id: "obico-2023", short: "Obico 2023", name: "Obico ONNX, May 2023", family: "obico", mb: 193, ms: 359, pr: 0.603, roc: 0.816, r80: 0.5, r90: 0.341, caught: 6, alarmed: 0, flagged: { spaghetti: 0.464, first_layer: 0, detachment: 0 } },
  { id: "legacy", short: "Legacy", name: "Legacy (ShuffleNetV2)", family: "legacy", mb: 4.8, ms: 5.3, pr: 0.183, roc: 0.746, r80: 0, r90: 0, caught: 1, alarmed: 1, flagged: { spaghetti: 0.119, first_layer: 0, detachment: 0 } },
];

export const MODELS: { id: ModelId; name: string; about: string }[] = [
  { id: "light", name: "Light, 2 Dec 2026", about: "The default. Catches as many failed prints as Standard at roughly 2.5x the speed." },
  { id: "standard", name: "Standard", about: "The most accurate frame by frame, and the best at spotting first-layer failures." },
  { id: "legacy", name: "Legacy", about: "The original dissertation model. Fastest of the three, though it misses most failures." },
];

export function benchmark(id: Benchmark["id"]): Benchmark {
  return BENCHMARKS.find((entry) => entry.id === id)!;
}
