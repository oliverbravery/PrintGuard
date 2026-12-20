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
        Replaces the two-out-of-three or consecutive rule on every monitor. A flagged frame can trigger an alert once at least 3 frames have been scored
        in the last 10 seconds and half or more were flagged. In my tests it cut false alarms but missed a failure
        the usual rule caught.
      </span>
    </div>
  );
}
