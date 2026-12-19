import { useShallow } from "zustand/react/shallow";
import { useStore } from "../store";
import { Toggle } from "./Toggle";

export function AlertWindowToggle() {
  const { on, updateSettings } = useStore(
    useShallow((s) => ({ on: Boolean(s.engine?.settings.alert_window), updateSettings: s.updateSettings })),
  );
  return (
    <div className="space-y-3">
      <Toggle label="Alert on a 10 second window (beta)" on={on} onChange={(next) => updateSettings({ alert_window: next }, "detection")} />
      <span className="block text-sm text-text-2">
        Alerts once half the frames from the last 10 seconds are flagged, rather than after a run of consecutive
        detections, so it takes the same time at any frame rate. On the prints you've sent it cut false alarms by about
        two thirds, but caught a few failures later or not at all. Switch it off to go back to consecutive detections.
      </span>
    </div>
  );
}
