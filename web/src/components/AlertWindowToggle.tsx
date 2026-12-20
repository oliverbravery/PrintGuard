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
        Replaces the frame count on every monitor. The latest frame must be flagged, with at least 3 frames scored
        in the last 10 seconds and half or more flagged. In an earlier test it cut false alarms but missed a failure
        that three consecutive detections caught. I’d leave it off with Standard.
      </span>
    </div>
  );
}
