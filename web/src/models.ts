import type { Monitor } from "./types";

export type DetectorId = "light-3.3" | "standard-3.3" | "heavy-3.3";
export type PreviousModelId = "standard" | "light" | "legacy";
export type ModelId = DetectorId | PreviousModelId;

export const DETECTORS: DetectorId[] = ["light-3.3", "standard-3.3", "heavy-3.3"];
export const PREVIOUS_MODELS: PreviousModelId[] = ["standard", "light", "legacy"];

export const MODEL_NAMES: Record<ModelId, string> = {
  "light-3.3": "Light",
  "standard-3.3": "Standard",
  "heavy-3.3": "Heavy",
  standard: "Standard 3.2",
  light: "Light 3.2",
  legacy: "Legacy",
};

export function isDetector(model: ModelId): model is DetectorId {
  return DETECTORS.includes(model as DetectorId);
}

export const STANDARD_ALERTS = { threshold: 0.85, standard_vote: true };

export function needsStandardAlerts(monitor: Monitor) {
  return !monitor.standard_vote || monitor.threshold !== STANDARD_ALERTS.threshold;
}
