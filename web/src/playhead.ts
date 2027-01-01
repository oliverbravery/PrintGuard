import { useEffect, useState, type RefObject } from "react";
import { useStore } from "./store";
import { frameDate } from "./stream";
import type { ScorePoint } from "./types";

const NO_SCORES: ScorePoint[] = [];
const DATE_ROUNDING_S = 0.005;
const BEFORE_ANY_SCORE = 0;

function countUpTo(points: ScorePoint[], date: number): number {
  let count = points.length;
  while (count && points[count - 1].frame_ts > date) count--;
  return count;
}

export function useShownScores(monitorId: string, videoRef: RefObject<HTMLVideoElement | null>): ScorePoint[] {
  const points = useStore((s) => s.history[monitorId]) ?? NO_SCORES;
  const [shownTs, setShownTs] = useState<number | null>(null);

  useEffect(() => {
    const video = videoRef.current!;
    if (!("requestVideoFrameCallback" in video)) return;
    let shownDate: number | null = null;
    const follow = () => {
      const scores = useStore.getState().history[monitorId] ?? NO_SCORES;
      setShownTs(shownDate === null ? null : (scores[countUpTo(scores, shownDate + DATE_ROUNDING_S) - 1]?.frame_ts ?? BEFORE_ANY_SCORE));
    };
    const show = (date: number | null) => {
      shownDate = date;
      follow();
    };
    const onFrame: VideoFrameRequestCallback = (_now, { mediaTime }) => {
      if (shownDate !== null || !video.paused) show(frameDate(video, mediaTime));
      request = video.requestVideoFrameCallback(onFrame);
    };
    const onPlaying = () => show(shownDate ?? BEFORE_ANY_SCORE);
    const onEmptied = () => show(null);
    let request = video.requestVideoFrameCallback(onFrame);
    const unsubscribe = useStore.subscribe((now, before) => {
      if (now.history[monitorId] !== before.history[monitorId]) follow();
    });
    video.addEventListener("playing", onPlaying);
    video.addEventListener("emptied", onEmptied);
    return () => {
      unsubscribe();
      video.cancelVideoFrameCallback(request);
      video.removeEventListener("playing", onPlaying);
      video.removeEventListener("emptied", onEmptied);
      setShownTs(null);
    };
  }, [monitorId, videoRef]);

  return shownTs === null ? points : points.slice(0, countUpTo(points, shownTs));
}
