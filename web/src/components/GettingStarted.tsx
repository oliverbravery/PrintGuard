import { COPY } from "../detectionCopy";
import { savedChannels, useStore } from "../store";
import { type Target, useGo } from "./Page";
import { Progress } from "./Progress";

type Step = Target & {
  n: number;
  title: string;
  why: string;
  done: boolean;
  optional?: boolean;
};

function StepRow({ step, primary }: { step: Step; primary: boolean }) {
  const go = useGo();
  return (
    <li className="flex items-center gap-3 border-b border-line-0 px-4 py-3">
      <span
        className={`mono grid size-7 shrink-0 place-items-center text-xs font-semibold ${
          step.done ? "bg-text-0 text-ink-0" : "border border-line-1 text-text-1"
        }`}
      >
        {step.done ? "✓" : step.n}
      </span>
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-2 text-sm font-semibold">
          {step.title}
          {step.optional && <span className="label">optional</span>}
        </div>
        <div className="text-sm text-text-2">{step.why}</div>
      </div>
      {step.done ? (
        <span className="label shrink-0 text-ok">done</span>
      ) : (
        <button
          className={`btn shrink-0 ${primary ? "btn-primary" : ""}`}
          aria-label={`Open ${step.title}`}
          onClick={() => go(step)}
        >
          Open
        </button>
      )}
    </li>
  );
}

export function GettingStarted() {
  const engine = useStore((s) => s.engine);
  const openDialog = useStore((s) => s.openDialog);
  if (!engine) return null;
  const steps: Step[] = [
    {
      n: 1,
      title: "Register a camera",
      why: "Choose a webcam or enter a stream URL.",
      done: engine.cameras.length > 0,
      dialog: "camera",
    },
    {
      n: 2,
      title: "Frame the print",
      why: "Crop the picture around the build plate.",
      done: engine.cameras.some((c) => c.crop),
      ...(engine.cameras[0] ? { to: `/cameras/${engine.cameras[0].id}` } : { dialog: "camera" as const }),
      optional: true,
    },
    {
      n: 3,
      title: "Connect a printer",
      why: "Start watching automatically and pause or cancel failed prints.",
      done: engine.printers.length > 0,
      dialog: "printer",
      optional: true,
    },
    {
      n: 4,
      title: "Set up alerts",
      why: "Get a snapshot on your phone when a print fails.",
      done: Object.keys(savedChannels(engine)).length > 0,
      to: "/settings/alerts",
      optional: true,
    },
    {
      n: 5,
      title: COPY.setUpModel,
      why: COPY.setUpModelWhy,
      done: engine.detection.loaded !== null,
      to: "/settings/detection",
    },
    {
      n: 6,
      title: "Add a monitor",
      why: "Choose which camera to watch.",
      done: engine.monitors.length > 0,
      dialog: "monitor",
    },
  ];
  const doneCount = steps.filter((s) => s.done).length;
  const primaryStep = steps.find((s) => !s.optional && !s.done) ?? steps.find((s) => !s.done);

  return (
    <div className="mx-auto w-full min-w-0 max-w-2xl px-4 py-10 sm:py-16">
      <div className="border border-rule">
        <div className="border-b border-rule px-4 py-4">
          <h2 className="text-xl font-bold tracking-[-0.02em]">Get PrintGuard watching</h2>
        <p className="mt-1 text-sm text-text-1">
          Add a camera, then create a monitor to watch it. If your printer has a webcam, connect the printer first.
        </p>
        <Progress label="Setup progress" value={doneCount} total={steps.length} className="mt-4" />
        </div>
        <ol>
          {steps.map((step) => (
            <StepRow key={step.n} step={step} primary={step === primaryStep} />
          ))}
        </ol>
        <button className="btn-inline m-4" onClick={() => openDialog("intro")}>
          How PrintGuard works
        </button>
      </div>
    </div>
  );
}
