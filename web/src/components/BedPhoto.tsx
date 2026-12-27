import { Camera, X } from "lucide-react";
import { useState } from "react";
import { clock } from "../review";
import { useLazySnapshot } from "../snapshot";
import { useStore } from "../store";
import type { Review } from "../types";
import { Dialog } from "./Dialog";

const labels = {
  clear: "Clear",
  occupied: "Occupied",
  debris: "Debris",
  purge_only: "Purge only",
  plate_missing: "Plate missing",
  unclear: "Can't tell",
};

const stages = { before: "Before printing", preparing: "Preparing", finished: "Print finished", recording: "From recording", manual: "Camera" };

export type BedChoice = { id: string; state: keyof typeof labels };

type Props = { review: Review; selected?: BedChoice; choose: (choice?: BedChoice) => void };

function Candidate({ review, selected, choose }: Props) {
  const photo = review.bed!;
  const { ref, url } = useLazySnapshot<HTMLDivElement>(review.monitor_id, photo.id);
  const [editing, setEditing] = useState(false);
  const send = useStore((s) => s.send);
  const include = (state: BedChoice["state"]) => {
    choose({ id: photo.id, state });
    setEditing(false);
  };

  return (
    <div ref={ref} className="flex flex-wrap items-center gap-3 px-4 pb-3">
      <button className="aspect-video w-32 border border-line-0 bg-ink-1" disabled={!url} onClick={() => setEditing(true)} aria-label="Enlarge and label bed photo">
        {url && <img className="size-full object-contain" src={url} alt="Build plate" />}
      </button>
      <div className="min-w-32 flex-1 text-sm">
        <div className="flex items-center justify-between">
          <span>{stages[photo.capture_stage]} · {clock(photo.ts)}</span>
          <button className="tap-target grid size-8 place-items-center text-text-2 hover:text-text-0" aria-label="Discard bed photo" onClick={() => send({ cmd: "review.bed", id: review.id, remove: true })}>
            <X size={16} />
          </button>
        </div>
        {selected ? <span className="text-ok">{labels[selected.state]} · Included</span> : <span className="text-text-2">Is the whole plate visible and clear?</span>}
      </div>
      <div className="flex w-full flex-wrap gap-2">
        {selected ? (
          <button className="btn" onClick={() => choose()}>Leave out</button>
        ) : (
          <button className="btn text-accent" disabled={!url} onClick={() => include("clear")}>Yes, include as clear</button>
        )}
        <button className="btn" disabled={!url} onClick={() => setEditing(true)}>{selected ? "Change label" : "Other label"}</button>
      </div>
      {editing && (
        <Dialog title="What can you see on the plate?" onClose={() => setEditing(false)}>
          <img src={url} alt="Build plate" className="max-h-[40dvh] w-full object-contain" />
          <p className="my-3 text-sm text-text-1">Choose a label to include this photo. Only choose Clear or Purge only if you can see the entire printable area.</p>
          <div className="grid grid-cols-2 gap-2">
            {(Object.keys(labels) as BedChoice["state"][]).map((state) => (
              <button key={state} className="btn" onClick={() => include(state)}>{labels[state]}</button>
            ))}
          </div>
        </Dialog>
      )}
    </div>
  );
}

export function BedPhoto({ review, selected, choose }: Props) {
  const send = useStore((s) => s.send);
  const busy = useStore((s) => s.isPending("review.bed", review.id));
  return (
    <section aria-label="Build plate" className="border-b border-rule">
      <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-3">
        <span className="label">Build plate · Optional</span>
        <button className="btn-inline tap-target" disabled={busy} onClick={() => send({ cmd: "review.bed", id: review.id })}>
          <Camera size={14} aria-hidden /> {busy ? "Loading" : "Take photo"}
        </button>
      </div>
      {review.bed && <Candidate key={review.bed.id} review={review} selected={selected} choose={choose} />}
    </section>
  );
}
