import type { Monitor } from "./types";

export type ModelId = "legacy" | "light" | "standard";

export const STANDARD_ALERTS = { threshold: 0.85, standard_vote: true };

export function needsStandardAlerts(monitor: Monitor) {
  return !monitor.standard_vote || monitor.threshold !== STANDARD_ALERTS.threshold;
}

type FailureType = "spaghetti" | "first_layer" | "detachment";

export interface Benchmark {
  id: ModelId | "light-3.0" | "standard-3.0" | "obico-2025" | "obico-2023";
  name: string;
  family: ModelId | "obico";
  mib: number;
  ms: number;
  pr: number;
  roc: number;
  r80: number;
  r90: number;
  caught: number;
  alarmed: number;
  caughtByType: Record<FailureType, number>;
  flagged: Record<FailureType, number>;
}

export const GOLD_TEST = { frames: 4691, hubs: 52, failedPrints: 47, goodPrints: 221 };

export const FAILURE_TYPES: { id: FailureType; label: string; prints: number; frames: number }[] = [
  { id: "spaghetti", label: "Spaghetti", prints: 35, frames: 287 },
  { id: "first_layer", label: "First layer", prints: 12, frames: 68 },
  { id: "detachment", label: "Detachment", prints: 8, frames: 21 },
];

export const COLOUR = {
  standard: "color-mix(in srgb, var(--color-series-orange) 80%, var(--color-text-0))",
  light: "color-mix(in srgb, var(--color-series-aqua) 80%, var(--color-text-0))",
  obico: "var(--color-series-blue)",
  legacy: "var(--color-text-1)",
};

export const BENCHMARKS: Benchmark[] = [
  { id: "standard", name: "Standard", family: "standard", mib: 49.1, ms: 26.1, pr: 0.607, roc: 0.821, r80: 0.448, r90: 0.306, caught: 26, alarmed: 7, caughtByType: { spaghetti: 23, first_layer: 3, detachment: 4 }, flagged: { spaghetti: 0.676, first_layer: 0.191, detachment: 0.571 } },
  { id: "standard-3.0", name: "Standard 3.0", family: "standard", mib: 12.9, ms: 30.3, pr: 0.509, roc: 0.822, r80: 0.282, r90: 0.231, caught: 18, alarmed: 25, caughtByType: { spaghetti: 16, first_layer: 2, detachment: 0 }, flagged: { spaghetti: 0.624, first_layer: 0.309, detachment: 0.286 } },
  { id: "light", name: "Light", family: "light", mib: 9.5, ms: 13.7, pr: 0.431, roc: 0.785, r80: 0.205, r90: 0.176, caught: 17, alarmed: 13, caughtByType: { spaghetti: 16, first_layer: 1, detachment: 0 }, flagged: { spaghetti: 0.491, first_layer: 0.103, detachment: 0.381 } },
  { id: "light-3.0", name: "Light 3.0", family: "light", mib: 9.5, ms: 14.4, pr: 0.427, roc: 0.773, r80: 0.217, r90: 0.024, caught: 13, alarmed: 17, caughtByType: { spaghetti: 12, first_layer: 1, detachment: 0 }, flagged: { spaghetti: 0.526, first_layer: 0.118, detachment: 0.286 } },
  { id: "legacy", name: "Legacy", family: "legacy", mib: 4.8, ms: 8.4, pr: 0.159, roc: 0.666, r80: 0, r90: 0, caught: 0, alarmed: 4, caughtByType: { spaghetti: 0, first_layer: 0, detachment: 0 }, flagged: { spaghetti: 0.038, first_layer: 0, detachment: 0 } },
  { id: "obico-2025", name: "Obico 2025", family: "obico", mib: 193, ms: 377.4, pr: 0.536, roc: 0.789, r80: 0.328, r90: 0.284, caught: 7, alarmed: 0, caughtByType: { spaghetti: 7, first_layer: 0, detachment: 0 }, flagged: { spaghetti: 0.293, first_layer: 0, detachment: 0 } },
  { id: "obico-2023", name: "Obico 2023", family: "obico", mib: 193, ms: 375.9, pr: 0.498, roc: 0.789, r80: 0.308, r90: 0.159, caught: 13, alarmed: 2, caughtByType: { spaghetti: 13, first_layer: 0, detachment: 0 }, flagged: { spaghetti: 0.404, first_layer: 0.015, detachment: 0.048 } },
];

export function benchmark(id: Benchmark["id"]): Benchmark {
  return BENCHMARKS.find((entry) => entry.id === id)!;
}

export const HISTORY = [
  { version: "Legacy", standard: benchmark("legacy"), light: benchmark("legacy") },
  { version: "v3.0", standard: benchmark("standard-3.0"), light: benchmark("light-3.0") },
  { version: "v3.1", standard: benchmark("standard-3.0"), light: benchmark("light") },
  { version: "v3.2", standard: benchmark("standard"), light: benchmark("light") },
];

export const MODELS: { id: ModelId; about: string }[] = [
  { id: "standard", about: "The new default. Caught more failures than Light with fewer false alarms." },
  { id: "light", about: "About twice as fast as Standard on my M1 Max. Handy for more cameras." },
  { id: "legacy", about: "My original dissertation model. The fastest, but it missed every failed print in this test." },
];
