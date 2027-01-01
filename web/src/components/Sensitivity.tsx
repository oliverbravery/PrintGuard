import { percent, relativeChange } from "../detection";
import { COPY } from "../detectionCopy";
import { MODEL_NAMES, type DetectorId } from "../models";
import type { SavedPrintRates } from "../types";

const HIGH_FLAGGED_PCT = 5;

function changeFrom(value: number, base: number): string {
  if (value === base) return COPY.same;
  if (value === 0) return COPY.none;
  return (value > base ? COPY.more : COPY.fewer)(relativeChange(value, base));
}

function effect(model: DetectorId, rates: SavedPrintRates[], recommended: number, level: number): string {
  if (level === recommended) return COPY.sensitivityHint;
  const [caught, flagged] = rates[level];
  const [usuallyCaught, usuallyFlagged] = rates[recommended];
  return COPY.comparedWith(COPY.levels[recommended], MODEL_NAMES[model], changeFrom(caught, usuallyCaught), changeFrom(flagged, usuallyFlagged));
}

function Rate({ label, value, colour }: { label: string; value: number; colour: string }) {
  return (
    <div className="min-w-0">
      <div className="flex flex-wrap items-baseline justify-between gap-x-2 text-sm text-text-1">
        {label}
        <span className="mono text-text-0">{percent(value)}</span>
      </div>
      <div aria-hidden className="mt-1.5 h-1.5 bg-line-0">
        <div className={`h-full ${colour}`} style={{ width: `${value}%` }} />
      </div>
    </div>
  );
}

export function Sensitivity({
  model,
  rates,
  recommended,
  level,
  onChange,
}: {
  model: DetectorId;
  rates: SavedPrintRates[];
  recommended: number;
  level: number;
  onChange: (level: number) => void;
}) {
  const [caught, flagged] = rates[level];
  const high = flagged >= HIGH_FLAGGED_PCT;
  return (
    <div className="space-y-3">
      <div role="group" aria-label={COPY.sensitivity} className="sensitivity">
        <div aria-hidden className="sensitivity-track" style={{ "--level": `${level * 25}%` } as React.CSSProperties}>
          {COPY.levels.map((name, index) => (
            <span key={name} data-recommended={index === recommended || undefined} data-past={index < level || undefined} />
          ))}
        </div>
        <input
          type="range"
          min={0}
          max={COPY.levels.length - 1}
          step={1}
          value={level}
          aria-label={COPY.sensitivity}
          aria-valuetext={level === recommended ? `${COPY.levels[level]}, ${COPY.recommended.toLowerCase()}` : COPY.levels[level]}
          onChange={(event) => onChange(Number(event.target.value))}
        />
        {COPY.levels.map((name, index) => (
          <button key={name} type="button" aria-pressed={index === level} onClick={() => onChange(index)}>
            {name}
            {index === recommended && <span className="sensitivity-recommended">{COPY.recommended}</span>}
          </button>
        ))}
      </div>
      <div role="group" aria-label={COPY.onPrints} className="space-y-2">
        <span className="label block">{COPY.onPrints}</span>
        <div className="grid grid-cols-2 gap-4">
          <Rate label={COPY.caught} value={caught} colour="bg-ok" />
          <Rate label={COPY.flagged} value={flagged} colour="bg-warn" />
        </div>
      </div>
      <p role="status" className={`text-xs leading-snug ${high ? "text-warn" : "text-text-2"}`}>
        {effect(model, rates, recommended, level)}
        {high && ` ${COPY.highFlagged}`}
      </p>
    </div>
  );
}
