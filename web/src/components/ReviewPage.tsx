import { useEffect, useState } from "react";
import { Link, Navigate, useNavigate, useParams } from "react-router";
import { useShallow } from "zustand/react/shallow";
import {
  clock,
  day,
  framesLabel,
  FRAMES_PER_DAY,
  isDailyLimit,
  LIMIT_REASON,
  megabytes,
  printedAt,
  printsToReview,
  recordedFrameKey,
  reviewable,
  risk,
  sending,
  waitingMessage,
} from "../review";
import { useLazySnapshot } from "../snapshot";
import { useStore } from "../store";
import type { ContextFrame, FrameLabel, Monitor, ReviewFrame, ReviewSummary } from "../types";
import { BedPhoto, type BedChoice } from "./BedPhoto";
import { Dialog } from "./Dialog";
import { DetailHead, ListHead, Page, Split } from "./Page";
import { RecordingScrubber } from "./RecordingScrubber";
import { ReviewList } from "./ReviewList";
import { SnapshotLightbox } from "./SnapshotLightbox";
import { Status } from "./Status";
import { TabPanel, Tabs } from "./Tabs";

const ANSWERS: { label: FrameLabel; text: string }[] = [
  { label: "good", text: "Good" },
  { label: "failure", text: "Failure" },
];

function choicesFor(frame: ReviewFrame): { question: string; answers: typeof ANSWERS } {
  if (typeof frame.detected !== "boolean") return { question: "What do you see?", answers: ANSWERS };
  const [correct, wrong] = frame.detected ? (["failure", "good"] as const) : (["good", "failure"] as const);
  return {
    question: "Was PrintGuard correct?",
    answers: [
      { label: correct, text: "Yes" },
      { label: wrong, text: "No" },
    ],
  };
}

function pickedAs(frame: ReviewFrame, frames: ReviewFrame[]): string | null {
  if (frame.kind === "streak") {
    if (frame.standard_vote) return "Two out of three";
    const lastBeforeAlert = Math.max(...frames.filter((member) => member.alert === frame.alert).map((member) => member.streak!));
    return `${frame.consecutive! - 1 - lastBeforeAlert + frame.streak!} of ${frame.consecutive}`;
  }
  return frame.kind === "added" || frame.kind === "spike" ? frame.kind : null;
}

function ContextThumbnail({ reviewId, frame, context, nearViewport }: { reviewId: string; frame: ReviewFrame; context: ContextFrame; nearViewport: boolean }) {
  const { url, fetchRecordedFrame, reconnecting } = useStore(
    useShallow((s) => ({ url: s.snapshotCache[recordedFrameKey(reviewId, context.index)], fetchRecordedFrame: s.fetchRecordedFrame, reconnecting: s.reconnecting })),
  );
  useEffect(() => {
    if (nearViewport && !reconnecting) fetchRecordedFrame(reviewId, context.index);
  }, [reviewId, context.index, nearViewport, reconnecting]);
  const before = `${Math.round(frame.ts - context.ts)}s`;
  return (
    <figure className="w-16">
      <div className="aspect-video border border-line-0 bg-ink-1">{url && <img src={url} alt={`${before} before`} className="h-full w-full object-contain" />}</div>
      <figcaption className="mono text-xs text-text-2">-{before}</figcaption>
    </figure>
  );
}

function FrameCard({
  monitorId,
  reviewId,
  frame,
  position,
  pickedAs,
  answer,
  onAnswer,
  onRemove,
  onEnlarge,
}: {
  monitorId: string;
  reviewId: string;
  frame: ReviewFrame;
  position: string;
  pickedAs: string | null;
  answer: FrameLabel | null;
  onAnswer: (label: FrameLabel | null) => void;
  onRemove: () => void;
  onEnlarge: () => void;
}) {
  const { ref, url, nearViewport } = useLazySnapshot<HTMLLIElement>(monitorId, frame.id);
  const at = `${position.toLowerCase()} at ${clock(frame.ts)}`;
  const judged = typeof frame.detected === "boolean";
  const { question, answers } = choicesFor(frame);
  return (
    <li ref={ref} className="relative flex flex-col border-b border-r border-line-0">
      <button type="button" className="block aspect-video w-full cursor-zoom-in bg-ink-1" aria-label={`Enlarge ${at}`} onClick={onEnlarge}>
        {url && <img src={url} alt="" className="h-full w-full object-contain" />}
      </button>
      {frame.context && frame.context.length > 0 && (
        <div className="px-3 pt-2" aria-label={`Earlier pictures for ${at}`} role="group">
          <span aria-hidden className="label mb-1 block">Earlier pictures</span>
          <div className="flex gap-2">
            {frame.context.map((recorded) => (
              <ContextThumbnail key={recorded.index} reviewId={reviewId} frame={frame} context={recorded} nearViewport={nearViewport} />
            ))}
          </div>
        </div>
      )}
      <div className="space-y-1 px-3 pt-2">
        {judged && <Status tone={frame.detected ? "bad" : "ok"}>{frame.detected ? "Failure detected" : "Good print"}</Status>}
        <p className="text-sm font-semibold">{risk(frame.score)}</p>
        <p className="mono text-xs text-text-2">{[pickedAs, clock(frame.ts)].filter(Boolean).join(" · ")}</p>
      </div>
      <div role="group" aria-label={`${question} ${position} at ${clock(frame.ts)}`} className="mt-auto space-y-1.5 px-3 py-2">
        <p className="text-sm">{question}</p>
        <div className="flex flex-wrap gap-2">
          {answers.map(({ label, text }) => (
            <button key={label} type="button" className="btn flex-1" aria-pressed={answer === label} onClick={() => onAnswer(answer === label ? null : label)}>
              {text}
            </button>
          ))}
        </div>
        {judged && <p className="min-h-4 text-xs text-text-1">{answer && `Your label: ${ANSWERS.find(({ label }) => label === answer)!.text}`}</p>}
      </div>
      <button
        type="button"
        className="absolute right-2 top-2 grid size-8 cursor-pointer place-items-center border border-line-1 bg-ink-0 text-lg hover:border-bad hover:bg-bad hover:text-on-bad pointer-coarse:size-11"
        aria-label={`Don't send ${at}`}
        onClick={onRemove}
      >
        ×
      </button>
    </li>
  );
}

function Progress({ review, onDone }: { review: ReviewSummary; onDone: () => void }) {
  const { send, retrying } = useStore(useShallow((s) => ({ send: s.send, retrying: s.isPending("review.retry", review.id) })));
  if (review.status === "sent")
    return (
      <div className="space-y-4 px-4 py-4">
        <p className="text-sm text-text-1">Sent {framesLabel(review.sent)}. Thank you.</p>
        <button className="btn btn-primary" onClick={onDone}>
          Done
        </button>
      </div>
    );
  if (sending(review))
    return (
      <p className="px-4 py-4 text-sm text-text-1" role="status">
        Sending {review.sent} of {framesLabel(review.chosen)}…
      </p>
    );
  return (
    <div className="space-y-3 px-4 py-4">
      {review.sent > 0 && (
        <p className="text-sm text-text-1">
          Sent {review.sent} of {framesLabel(review.chosen)}.
        </p>
      )}
      <p className="text-sm text-text-1" role="status">
        {waitingMessage(review)}
      </p>
      {isDailyLimit(review.code) && <p className="text-sm text-text-2">{LIMIT_REASON}</p>}
      <div className="flex flex-wrap gap-2">
        <button className="btn" onClick={() => send({ cmd: "review.dismiss", id: review.id })}>
          Cancel sending
        </button>
        <button className="btn btn-primary" disabled={retrying} onClick={() => send({ cmd: "review.retry", id: review.id })}>
          Try now
        </button>
      </div>
    </div>
  );
}

type Column = "picked" | "scrubber";

function ReviewDetail({ monitor, review }: { monitor: Monitor; review: ReviewSummary }) {
  const navigate = useNavigate();
  const { switchedOff, send, changing, deleting, fetchReview, detail, reconnecting } = useStore(
    useShallow((s) => ({
      switchedOff: s.engine?.settings.feedback === "off",
      send: s.send,
      changing: s.isPending("review.submit", review.id) || s.isPending("review.bed", review.id) || s.isPending("review.add", review.id),
      deleting: s.isPending("review.delete", review.id),
      fetchReview: s.fetchReview,
      detail: s.reviewData[review.id],
      reconnecting: s.reconnecting,
    })),
  );
  const [choice, chooseBed] = useState<BedChoice>();
  const bed = !switchedOff && choice?.id === detail?.bed?.id ? choice : undefined;
  const [answers, setAnswers] = useState<Record<string, FrameLabel | null>>({});
  const [adding, setAdding] = useState<{ req_id: string; ts: number; label: FrameLabel } | null>(null);
  const [removed, setRemoved] = useState<Set<string>>(new Set());
  const [ignoring, setIgnoring] = useState(false);
  const [enlarged, setEnlarged] = useState<ReviewFrame | null>(null);
  const [column, setColumn] = useState<Column>("picked");

  useEffect(() => {
    if (!reconnecting) fetchReview(review.id);
  }, [reconnecting, review.id, review.frames, review.sent, Boolean(review.recording)]);

  useEffect(() => {
    if (!adding || detail?.req_id !== adding.req_id) return;
    const arrived = detail.frames.find((frame) => frame.kind === "added" && frame.ts === adding.ts);
    if (arrived) setAnswers((current) => ({ [arrived.id]: adding.label, ...current }));
    setAdding(null);
  }, [detail, adding]);

  const loaded = detail?.frames;
  const frames = loaded ?? [];
  const recordingBed = bed && detail?.bed?.capture_stage === "recording" ? detail.bed.ts : undefined;
  const kept = frames.filter((frame) => !removed.has(frame.id) && frame.ts !== recordingBed);
  const answerTo = (frame: ReviewFrame) => answers[frame.id] ?? null;
  const labels = Object.fromEntries(kept.map((frame) => [frame.id, answerTo(frame)]).filter(([, label]) => label));
  const count = Object.keys(labels).length + (bed ? 1 : 0);
  const over = count - FRAMES_PER_DAY;
  const list = `/monitors/${monitor.id}/review`;
  const scrubber = detail && detail.timeline.length > 1 && !switchedOff;

  const clearAll = () => {
    setAnswers({});
    setAdding(null);
    chooseBed(undefined);
  };

  const add = (index: number, label: FrameLabel) => {
    const ts = detail!.timeline[index][0];
    const hidden = frames.find((frame) => removed.has(frame.id) && frame.ts === ts);
    if (!hidden) {
      const req_id = send({ cmd: "review.add", id: review.id, index, label });
      if (req_id !== null) setAdding({ req_id, ts, label });
      return;
    }
    setRemoved((current) => new Set([...current].filter((id) => id !== hidden.id)));
    setAnswers((current) => ({ ...current, [hidden.id]: label }));
  };

  const submit = () => send({ cmd: "review.submit", id: review.id, labels, ...(bed && { bed }) });

  const picked = (
    <section aria-label="Review frames" className="flex min-h-0 flex-1 flex-col">
      <ListHead title="Review frames">
        {loaded && (
          <span className={`mono text-sm font-semibold ${over > 0 ? "text-warn" : ""}`}>
            {count} of {FRAMES_PER_DAY}
          </span>
        )}
        {count > 0 && (
          <button className="btn-inline" onClick={clearAll}>
            Clear all
          </button>
        )}
      </ListHead>
      {loaded && (
        <div aria-hidden className="h-1 bg-line-0">
          <div className={`h-full ${over > 0 ? "bg-warn" : "bg-accent"}`} style={{ width: `${Math.min(100, (count / FRAMES_PER_DAY) * 100)}%` }} />
        </div>
      )}
      {loaded && over > 0 && (
        <p role="status" className="border-b border-line-0 px-4 py-2 text-sm text-warn">
          You can send up to {FRAMES_PER_DAY} frames a day. Clear {over} to continue.
        </p>
      )}
      {!loaded && (
        <p role="status" className="mono px-4 py-3 text-xs text-text-2">
          loading the frames
        </p>
      )}
      <div className="min-h-0 flex-1 overflow-y-auto">
        {detail && !switchedOff && <BedPhoto review={detail} selected={bed} choose={chooseBed} />}
        {loaded && kept.length === 0 && <p className="px-4 py-6 text-sm text-text-2">No pictures left. You can add one from the recording.</p>}
        <ul className="relative grid grid-cols-2 xl:grid-cols-3">
          {kept.map((frame, index) => (
            <FrameCard
              key={frame.id}
              monitorId={monitor.id}
              reviewId={review.id}
              frame={frame}
              position={`Frame ${index + 1} of ${kept.length}`}
              pickedAs={pickedAs(frame, frames)}
              answer={answerTo(frame)}
              onAnswer={(label) => setAnswers((current) => ({ ...current, [frame.id]: label }))}
              onRemove={() => setRemoved((current) => new Set(current).add(frame.id))}
              onEnlarge={() => setEnlarged(frame)}
            />
          ))}
        </ul>
      </div>
    </section>
  );

  const workbench = (
    <section aria-label="Whole print recording" className="flex min-w-0 flex-col">
      <ListHead title="Whole print" />
      {scrubber ? (
        <RecordingScrubber
          review={detail}
          full={over >= 0}
          usedTimes={new Set([...kept.map((frame) => frame.ts), ...(recordingBed === undefined ? [] : [recordingBed])])}
          onAdd={add}
          onBed={(index) => {
            send({ cmd: "review.bed", id: review.id, index });
            setColumn("picked");
          }}
        />
      ) : (
        <p className="px-4 py-4 text-sm text-text-2">{switchedOff ? "The end-of-print review is switched off in Settings." : "This print has no recording to scrub."}</p>
      )}
      <div className="border-t border-line-0 px-4 py-4">
        <details className="text-sm text-text-2">
          <summary className="cursor-pointer py-1 hover:text-text-1 pointer-coarse:py-3">What's sent</summary>
          <ul className="mt-1.5 list-disc space-y-2 pl-5 leading-relaxed">
            <li>Your selected pictures and labels. The smaller pictures stay on your hub.</li>
            <li>The time, score and reason for picking each frame. Where available, this includes the model, runtime,
              crop status, consecutive count, printer status and progress.</li>
            <li>The print's score history, alert settings, any action PrintGuard took, whether you resumed a paused
              print and how the print ended.</li>
            <li>A build plate photo only if you label it. It includes when and how you took it.</li>
            <li>Your printer integration, optional printer model, PrintGuard version and random IDs for this hub,
              print and each picture. Monitor names and camera URLs stay on your hub.</li>
          </ul>
          <p className="mt-2 leading-relaxed">
            I store your pictures privately in the EU and use them to train PrintGuard's detection models.
            The 3.3 models use a DINOv3 encoder under Meta's licence. I offer my part of each classifier
            under AGPL-3.0-only or a separate commercial licence.
          </p>
          <p className="mt-2 leading-relaxed">
            The service sees your IP address and keeps a keyed hash until the next day to enforce the daily limit.
            To have your pictures deleted, open a GitHub issue with your hub ID from Storage in Settings.
          </p>
        </details>
      </div>
    </section>
  );

  return (
    <div className="flex h-full min-h-0 flex-col">
      <DetailHead title={printedAt(review)} />
      {review.status === "running" && <p className="px-4 py-4 text-sm text-text-1">This print is still running. You can review it once it finishes.</p>}
      {(review.status === "queued" || review.status === "sent") && <Progress review={review} onDone={() => navigate(list)} />}
      {reviewable(review) && (
        <>
          <div className="space-y-1 border-b border-line-0 px-4 py-3 text-sm">
            {review.needs_review && (
              <p role="status" className="text-warn">
                Check the remaining pictures before sending. Anything you already sent is left out.
              </p>
            )}
            <p className="text-text-1">Answer for each picture you want to send. Tap your answer again to clear it.</p>
            {review.recording && review.recording.expires !== null && (
              <p className="text-text-2">
                This print's recording uses {megabytes(review.recording.bytes)}. It expires on {day(review.recording.expires)} or when you send or ignore the review.{" "}
                <Link to="/settings/storage" className="text-accent underline">
                  Manage storage
                </Link>
              </p>
            )}
          </div>
          <div className="md:hidden">
            <Tabs
              prefix="review"
              label="Review sections"
              cells
              tabs={[
                { id: "picked", label: `Labelled · ${count}` },
                { id: "scrubber", label: "Recording" },
              ]}
              value={column}
              onChange={setColumn}
            />
          </div>
          <div className="grid min-h-0 flex-1 grid-rows-[minmax(0,1fr)] md:grid-cols-[minmax(0,1fr)_minmax(0,1.2fr)]">
            <TabPanel prefix="review" id="scrubber" className={`relative min-h-0 min-w-0 overflow-y-auto md:border-r md:border-rule ${column === "scrubber" ? "" : "max-md:hidden"}`}>
              {workbench}
            </TabPanel>
            <TabPanel prefix="review" id="picked" className={`flex min-h-0 min-w-0 flex-col ${column === "picked" ? "" : "max-md:hidden"}`}>
              {picked}
            </TabPanel>
          </div>
          {switchedOff && <p className="border-t border-line-0 px-4 py-3 text-sm text-text-2">The end-of-print review is switched off in Settings, so nothing can be sent.</p>}
          <div className="surface grid grid-cols-2 border-t border-rule pb-[env(safe-area-inset-bottom)]">
            {review.status === "ready" ? (
              <button className="cell-action" onClick={() => setIgnoring(true)}>
                Ignore
              </button>
            ) : (
              <span />
            )}
            <button className="cell-action cell-action-primary" disabled={switchedOff || count === 0 || over > 0 || changing} onClick={submit}>
              Send{count > 0 && ` ${framesLabel(count)}`}{bed && <span className="block">Includes bed photo</span>}
            </button>
          </div>
        </>
      )}
      {ignoring && (
        <Dialog title="Ignore this print?" onClose={() => setIgnoring(false)}>
          <div className="space-y-4">
            <p className="text-sm text-text-1">
              Ignoring this print permanently deletes its {framesLabel(review.frames)} and recording, freeing{" "}
              {megabytes(review.bytes + (review.recording?.bytes ?? 0))}.
            </p>
            <div className="flex justify-end gap-2">
              <button className="btn" onClick={() => setIgnoring(false)}>
                Cancel
              </button>
              <button
                className="btn btn-danger"
                disabled={deleting}
                onClick={() => {
                  if (send({ cmd: "review.delete", id: review.id }) !== null) {
                    setIgnoring(false);
                    navigate(list);
                  }
                }}
              >
                Ignore
              </button>
            </div>
          </div>
        </Dialog>
      )}
      {enlarged && (
        <SnapshotLightbox snapshotId={enlarged.id} onClose={() => setEnlarged(null)} caption={`${clock(enlarged.ts)} · ${risk(enlarged.score)}`} />
      )}
    </div>
  );
}

export function ReviewPage() {
  const { monitorId, reviewId } = useParams();
  const engine = useStore((s) => s.engine);
  const monitor = engine?.monitors.find((m) => m.id === monitorId);
  if (!monitor) return <Navigate to="/" replace />;
  const prints = printsToReview(engine?.reviews ?? [], monitor.id);
  const chosen = prints.find((print) => print.id === reviewId);
  if (reviewId && !chosen) return <Navigate to={`/monitors/${monitor.id}/review`} replace />;
  const selected = chosen ?? prints[0];
  return (
    <Page
      title={`${monitor.name} review`}
      back={{ to: `/monitors/${monitor.id}`, label: "Monitors" }}
      phoneBack={reviewId ? { to: `/monitors/${monitor.id}/review`, label: "Back" } : undefined}
      subview
    >
      <Split
        list={
          <>
            <ListHead title={`Prints · ${prints.length}`} />
            <ReviewList monitorId={monitor.id} selectedId={selected?.id} />
          </>
        }
        detail={
          selected ? (
            <ReviewDetail key={selected.id} monitor={monitor} review={selected} />
          ) : (
            <>
              <DetailHead title="Nothing to review" />
              <p className="px-4 py-4 text-sm text-text-2">Frames from finished prints show up here so you can label and send them if you'd like.</p>
            </>
          )
        }
        detailShown={Boolean(reviewId)}
      />
    </Page>
  );
}
