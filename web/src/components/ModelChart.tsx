import { useState, type ReactNode } from "react";
import { benchmark, BENCHMARKS, COLOUR, FAILURE_TYPES, GOLD_TEST, HISTORY, type Benchmark, type ModelId } from "../models";
import { NewTab } from "./NewTab";
import { Segmented } from "./Segmented";

interface Metric {
  label: string;
  value: (model: Benchmark) => number;
  format: (value: number) => string;
  total?: number;
  context: string;
}

const percent = (value: number) => `${(value * 100).toFixed(1)}%`;
const score = (value: number) => value.toFixed(3);
const PRINT_METRICS: Metric[] = [
  { label: "Failed prints caught", value: (m) => m.caught, format: String, total: GOLD_TEST.failedPrints, context: `Out of ${GOLD_TEST.failedPrints} failed prints. Higher is better.` },
  { label: "False alarms", value: (m) => m.alarmed, format: String, total: GOLD_TEST.goodPrints, context: `Out of ${GOLD_TEST.goodPrints} good prints. Lower is better.` },
  ...FAILURE_TYPES.map((type) => ({
    label: `${type.label} caught`,
    value: (m: Benchmark) => m.caughtByType[type.id],
    format: String,
    total: type.prints,
    context: `Out of ${type.prints} prints showing this fault. Counts alerts while the fault was visible.`,
  })),
];
const FRAME_METRICS: Metric[] = [
  ...FAILURE_TYPES.map((type) => ({
    label: `${type.label} flagged`,
    value: (m: Benchmark) => m.flagged[type.id],
    format: percent,
    context: `Share of ${type.frames} frames flagged as a failure of any kind.`,
  })),
  { label: "PR-AUC", value: (m) => m.pr, format: score, context: "Average precision across frame score thresholds. Higher is better." },
  { label: "ROC-AUC", value: (m) => m.roc, format: score, context: "How well the model separates failure frames from good ones. Higher is better." },
  { label: "Recall at 80% precision", value: (m) => m.r80, format: percent, context: "Share of failure frames caught when at least 4 in 5 flags are right." },
  { label: "Recall at 90% precision", value: (m) => m.r90, format: percent, context: "Share of failure frames caught when at least 9 in 10 flags are right." },
];
const METRICS = [...PRINT_METRICS, ...FRAME_METRICS];
const SERIES = ["standard", "light"] as const;
const OBICO = BENCHMARKS.filter((model) => model.family === "obico");
const linePattern = (model: Benchmark) => model.id === "obico-2025" ? "10 4" : "2 4";
const VIEWS = [
  { value: "progress", label: "Progress" },
  { value: "bars", label: "Bars" },
  { value: "latency", label: "Latency" },
];

function reading(metric: Metric, model: Benchmark) {
  const value = metric.format(metric.value(model));
  return metric.total ? `${value} of ${metric.total}` : value;
}

function colour(model: Benchmark) {
  return model.id === "obico-2023" ? "color-mix(in srgb, var(--color-series-blue) 48%, var(--color-text-0))" : COLOUR[model.family];
}

function Marker({ model }: { model: Benchmark }) {
  return (
    <span
      className={`inline-block size-2.5 shrink-0 border-2 ${model.family === "standard" ? "rounded-full" : ""} ${model.family === "legacy" ? "rotate-45" : ""}`}
      style={{ borderColor: colour(model), background: model.id === model.family || model.id === "obico-2025" ? colour(model) : "var(--color-ink-1)" }}
    />
  );
}

const PRINT_TICKS = [0, 10, 20, 30];
const FRAME_TICKS = [0, 0.25, 0.5, 0.75, 1];
const LATENCY_TICKS = [4, 16, 64, 256, 1024];
function ticks({ total }: Metric) {
  if (!total) return FRAME_TICKS;
  return total < 30 ? FRAME_TICKS.map((t) => t * total) : PRINT_TICKS;
}
const position = (metric: Metric, model: Benchmark) => (metric.value(model) / ticks(metric).at(-1)!) * 100;
const tickLabel = (metric: Metric, value: number) => metric.format === percent ? `${value * 100}%` : value;

function Plot({ metric, children }: { metric: Metric; children: ReactNode }) {
  return (
    <div aria-hidden className="relative mt-5 mb-3 ml-18 h-40">
      {ticks(metric).map((tick, index, values) => (
        <div key={tick} className="absolute w-full border-t border-line-0" style={{ bottom: `${(index / (values.length - 1)) * 100}%` }}>
          <span className="mono absolute right-full -translate-y-1/2 pr-3 text-[11px] text-text-2">
            {tickLabel(metric, tick)}
          </span>
        </div>
      ))}
      {children}
    </div>
  );
}

function Progress({ metric }: { metric: Metric }) {
  const x = (i: number) => ((i + 0.5) * 100) / HISTORY.length;
  return (
    <>
      <Plot metric={metric}>
        <svg viewBox="0 0 100 100" preserveAspectRatio="none" className="absolute size-full overflow-visible">
          {OBICO.map((model) => (
            <line
              key={model.id}
              x1="0" x2="100"
              y1={100 - position(metric, model)} y2={100 - position(metric, model)}
              stroke={colour(model)}
              strokeWidth={1.75}
              strokeDasharray={linePattern(model)}
              vectorEffect="non-scaling-stroke"
            />
          ))}
          {SERIES.map((series) => (
            <polyline
              key={series}
              points={HISTORY.map((release, i) => `${x(i)},${100 - position(metric, release[series])}`).join(" ")}
              stroke={COLOUR[series]}
              strokeWidth={2.5}
              strokeDasharray={series === "light" ? "6 3" : undefined}
              vectorEffect="non-scaling-stroke"
              fill="none"
            />
          ))}
        </svg>
        {HISTORY.map((release, i) => (
          <div key={release.version} className="absolute h-full" style={{ left: `${x(i)}%` }}>
            {SERIES.map((series) => (
              <span
                key={series}
                className="absolute flex -translate-x-1/2 translate-y-1/2"
                style={{ bottom: `${position(metric, release[series])}%` }}
              >
                <Marker model={release[series]} />
              </span>
            ))}
          </div>
        ))}
      </Plot>
      <table aria-label={`${metric.label} by release`} className="w-full table-fixed text-center text-xs">
        <thead>
          <tr className="text-text-2">
            <th className="w-18"><span className="sr-only">Model</span></th>
            {HISTORY.map(({ version }) => <th key={version} scope="col" className="pb-2 font-medium">{version}</th>)}
          </tr>
        </thead>
        <tbody>
          {SERIES.map((series) => (
            <tr key={series} className="border-t border-line-0">
              <th scope="row" className="py-1.5 text-left font-medium">
                <span className="inline-flex items-center gap-1.5"><Marker model={benchmark(series)} />{benchmark(series).name}</span>
              </th>
              {HISTORY.map((release) => (
                <td key={release.version} className="mono text-text-1 last:font-semibold last:text-text-0">{metric.format(metric.value(release[series]))}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
      <div role="group" aria-label="Obico reference scores" className="flex flex-wrap gap-x-6 gap-y-2 border-t border-line-0 pt-3 text-xs">
        {OBICO.map((model) => (
          <span key={model.id} className="inline-flex items-center gap-2">
            <svg aria-hidden width="28" height="8">
              <line y1="4" y2="4" x2="28" stroke={colour(model)} strokeWidth={2} strokeDasharray={linePattern(model)} />
            </svg>
            {model.name}{" "}
            <span className="mono text-text-1">{reading(metric, model)}</span>
          </span>
        ))}
      </div>
      <p className="text-xs text-text-2">Standard and Light start at Legacy. The horizontal lines show Obico on the same prints.</p>
    </>
  );
}

function Bars({ metric, selected, comparison }: { metric: Metric; selected: ModelId; comparison?: Benchmark[] }) {
  return (
    <table aria-label={`${metric.label} by model`} className="w-full text-xs">
      <thead aria-hidden>
        <tr>
          <th />
          <th className="px-3">
            <span className="mono flex justify-between text-[11px] font-normal text-text-2">
              {ticks(metric).map((tick) => <span key={tick}>{tickLabel(metric, tick)}</span>)}
            </span>
          </th>
          <th />
        </tr>
      </thead>
      <tbody>
        {(comparison ?? BENCHMARKS).map((model) => (
          <tr key={model.id} className={model.id === selected ? "font-semibold text-text-0" : "text-text-1"}>
            <th scope="row" className={`text-left font-medium whitespace-nowrap ${comparison ? "py-1" : "py-2"}`}>{model.name}</th>
            <td className="w-full px-3">
              <div className="h-2.5 bg-line-0">
                <div className="h-full" style={{
                  width: `${position(metric, model)}%`,
                  background: comparison && model.id !== model.family ? "var(--color-text-2)" : colour(model),
                }} />
              </div>
            </td>
            <td className="mono min-w-16 text-right whitespace-nowrap">{reading(metric, model)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

const standard31 = HISTORY.find((release) => release.version === "v3.1")!.standard;
const release32 = HISTORY.find((release) => release.version === "v3.2")!;
const STANDARD_COMPARISON = [
  { ...standard31, name: "Standard 3.1" },
  release32.light,
  { ...release32.standard, name: "Standard 3.2" },
];

export function StandardComparison() {
  const results = [
    { metric: PRINT_METRICS[0], change: `${release32.standard.caught - standard31.caught} more` },
    { metric: PRINT_METRICS[1], change: `${standard31.alarmed - release32.standard.alarmed} fewer` },
  ];
  return (
    <figure className="space-y-3">
      <figcaption className="text-sm text-text-1">
        I replayed the same {GOLD_TEST.failedPrints + GOLD_TEST.goodPrints} prints. Light and Standard 3.1 used three in a row at 0.75.
        Standard 3.2 used two out of three at 0.85.
      </figcaption>
      {results.map(({ metric, change }) => (
        <div key={metric.label}>
          <div className="flex items-baseline justify-between gap-2">
            <h4 className="text-sm font-semibold">{metric.label}</h4>
            <span className="text-xs font-medium text-ok">{change} than 3.1</span>
          </div>
          <Bars metric={metric} selected="standard" comparison={STANDARD_COMPARISON} />
        </div>
      ))}
    </figure>
  );
}

function Latency({ metric, selected }: { metric: Metric; selected: ModelId }) {
  const [pinned, setPinned] = useState<Benchmark["id"]>(selected);
  const [preview, setPreview] = useState<Benchmark["id"]>();
  const active = preview ?? pinned;
  const [min] = LATENCY_TICKS;
  const x = (ms: number) => `${(Math.log(ms / min) / Math.log(LATENCY_TICKS.at(-1)! / min)) * 100}%`;
  return (
    <div role="group" aria-label={`${metric.label} against latency`}>
      <Plot metric={metric}>
        <div className="mono absolute top-full mt-2 flex w-full justify-between text-[11px] text-text-2">
          {LATENCY_TICKS.map((ms) => <span key={ms}>{ms}</span>)}
        </div>
        {BENCHMARKS.map((model) => (
          <span
            key={model.id}
            className={`absolute flex -translate-x-1/2 translate-y-1/2 rounded-full p-1 ${model.id === active ? "z-10 ring-1 ring-text-0" : ""}`}
            style={{ left: x(model.ms), bottom: `${position(metric, model)}%` }}
          >
            <Marker model={model} />
          </span>
        ))}
      </Plot>
      <p className="mt-7 ml-18 text-center text-xs text-text-2">Mean ms per frame on one M1 Max CPU thread · log scale</p>
      <div className="mt-3 flex flex-wrap justify-center gap-1.5">
        {BENCHMARKS.map((model) => (
          <button
            key={model.id}
            type="button"
            aria-pressed={model.id === pinned}
            onClick={() => setPinned(model.id)}
            onPointerEnter={() => setPreview(model.id)}
            onPointerLeave={() => setPreview(undefined)}
            onFocus={() => setPreview(model.id)}
            onBlur={() => setPreview(undefined)}
            className={`cursor-pointer border px-2 py-1 text-xs ${model.id === active ? "border-line-1 bg-text-0/5" : "border-line-0"}`}
          >
            <span className="flex items-center gap-1.5"><Marker model={model} />{model.name}</span>
            <span className="mono text-text-1">{model.ms} ms · {metric.format(metric.value(model))}</span>
          </button>
        ))}
      </div>
    </div>
  );
}

function Benchmarks({ selected }: { selected: ModelId }) {
  return (
    <details className="text-xs">
      <summary className="cursor-pointer py-2 font-medium">All benchmarks</summary>
      <div tabIndex={0} role="region" aria-label="Benchmark results" className="overflow-x-auto border border-line-0">
        <table aria-label="All benchmarks" className="w-full text-right whitespace-nowrap">
          <thead>
            <tr className="text-text-2">
              {["Model", "Size", "Mean latency", ...METRICS.map((m) => m.label)].map((heading) => (
                <th key={heading} scope="col" className="px-2 py-1.5 font-medium first:text-left">{heading}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {BENCHMARKS.map((model) => (
              <tr key={model.id} className={`mono border-t border-line-0 ${model.id === selected ? "font-semibold" : "text-text-1"}`}>
                <th scope="row" className="sticky left-0 bg-ink-1 px-2 py-1.5 text-left font-body font-medium">{model.name}</th>
                <td className="px-2">{model.mib} MiB</td>
                <td className="px-2">{model.ms} ms</td>
                {METRICS.map((m) => <td key={m.label} className="px-2">{reading(m, model)}</td>)}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="mt-2 leading-relaxed text-text-2">
        I replayed the same frames in order. Standard 3.2 needs the latest frame and one of the previous two to
        score at least 0.85. It then checks the whole picture at 0.75. The frame scores here are from before
        that check. Skipped frames count as zero. Earlier models and Light need three in a row at 0.75.
      </p>
      <p className="mt-2 leading-relaxed text-text-2">
        A print can have several faults. The names come from the test labels. I chose Obico's thresholds on
        separate validation frames.
      </p>
      <p className="mt-2 leading-relaxed text-text-2">
        I measured processing time after decoding on one M1 Max CPU thread. I timed all 4,691 frames for PrintGuard
        and the middle frame of each of the 268 prints for Obico, including image preparation and box filtering.{" "}
        <a className="text-accent underline hover:opacity-80" href="https://oliverbravery.uk/blog/rebuilding-printguards-brain" target="_blank" rel="noreferrer">
          How I trained the original v3 models <NewTab />
        </a>
      </p>
    </details>
  );
}

export function ModelChart({ selected }: { selected: ModelId }) {
  const [view, setView] = useState("progress");
  const [metric, setMetric] = useState(METRICS[0]);
  return (
    <div className="space-y-3 border-y border-line-0 pt-4 pb-1">
      <div className="flex flex-wrap items-center justify-between gap-x-2 gap-y-1">
        <span className="label">Compare models</span>
        <span className="text-xs text-text-2">{GOLD_TEST.frames.toLocaleString("en-GB")} frames from {GOLD_TEST.hubs} hubs</span>
      </div>
      <div className="grid gap-2 sm:grid-cols-2">
        <Segmented label="Chart view" hideLabel options={VIEWS} value={view} onChange={setView} />
        <select className="field" aria-label="Comparison metric" value={metric.label} onChange={(e) => setMetric(METRICS[e.target.selectedIndex])}>
          <optgroup label="Whole prints">
            {PRINT_METRICS.map((m) => <option key={m.label}>{m.label}</option>)}
          </optgroup>
          <optgroup label="Individual frames">
            {FRAME_METRICS.map((m) => <option key={m.label}>{m.label}</option>)}
          </optgroup>
        </select>
      </div>
      <p className="text-xs text-text-1">{metric.context}</p>
      {view === "progress" && <Progress metric={metric} />}
      {view === "bars" && <Bars metric={metric} selected={selected} />}
      {view === "latency" && <Latency key={selected} metric={metric} selected={selected} />}
      <Benchmarks selected={selected} />
    </div>
  );
}
