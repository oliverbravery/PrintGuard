import { useFocusKept } from "../a11y";
import { fileSize } from "../detection";
import { COPY } from "../detectionCopy";
import { MODEL_NAMES, type ModelId } from "../models";
import { useStore } from "../store";
import type { Detection } from "../types";
import { Progress } from "./Progress";

const LICENCES = "https://github.com/oliverbravery/PrintGuard/blob/main/models/LICENSE.md";

export function DownloadSpace({ required_bytes, free_bytes, blocked }: Detection["downloads"][ModelId]) {
  return blocked ? (
    <p className="text-sm text-bad">{blocked}</p>
  ) : (
    <p className="text-sm text-text-2">{COPY.space(fileSize(required_bytes), fileSize(free_bytes))}</p>
  );
}

export function RecheckSpace() {
  const send = useStore((s) => s.send);
  const checking = useStore((s) => s.isPending("models.rescan"));
  const busy = useStore((s) => s.engine!.detection.install?.status === "downloading" || s.isPending("benchmark.start"));
  return (
    <button type="button" className="btn" disabled={busy} aria-disabled={checking} onClick={() => !checking && send({ cmd: "models.rescan" })}>
      {COPY.recheckSpace}
    </button>
  );
}

export function LicenceLink() {
  return (
    <a className="text-accent underline hover:opacity-80" href={LICENCES} target="_blank" rel="noreferrer">
      {COPY.licences}
    </a>
  );
}

export function ModelDownload({ model, detection }: { model: ModelId; detection: Detection }) {
  const { install, downloads } = detection;
  const send = useStore((s) => s.send);
  const cancelling = useStore((s) => s.isPending("models.cancel"));
  const group = useFocusKept<HTMLElement>();
  const downloading = install?.status === "downloading";
  const shown = downloading ? install.model : model;
  const starting = useStore((s) => s.isPending("models.install"));
  const done = Math.round((install?.progress ?? 0) * 100);
  const ended = install?.model === shown && !starting && (install.status === "error" ? COPY.downloadFailed(install.error!) : install.status === "cancelled" && COPY.downloadCancelled);
  const blocked = downloads[shown].blocked !== null;
  return (
    <section ref={group} aria-label={COPY.downloadOf(MODEL_NAMES[shown])} className="space-y-3 border border-line-1 bg-ink-1 p-3.5">
      <div>
        <h4 className="text-sm font-semibold">{downloading ? COPY.downloadingModel(MODEL_NAMES[shown]) : COPY.needsDownload(MODEL_NAMES[shown])}</h4>
        {!downloading && <DownloadSpace {...downloads[shown]} />}
      </div>
      {ended && (
        <p role="status" className="text-sm text-warn">
          {ended}
        </p>
      )}
      {downloading && <Progress label={COPY.downloadOf(MODEL_NAMES[shown])} value={done} total={100} text={`${done}%`} />}
      <div className="flex flex-wrap items-center justify-between gap-3 text-sm">
        <LicenceLink />
        {!downloading && blocked && <RecheckSpace />}
        {downloading ? (
          <button key="cancel" type="button" className="btn" aria-disabled={cancelling} onClick={() => !cancelling && send({ cmd: "models.cancel", run_id: install.run_id })}>
            {cancelling ? COPY.cancelling : COPY.cancel}
          </button>
        ) : (
          <button key="download" type="button" className="btn btn-primary" disabled={blocked} aria-disabled={starting} onClick={() => !starting && send({ cmd: "models.install", model: shown })}>
            {starting ? COPY.starting : (downloads[shown].resumable ? COPY.resume : COPY.download)(fileSize(downloads[shown].download_bytes))}
          </button>
        )}
      </div>
    </section>
  );
}
