import { Check } from "lucide-react";
import { useShallow } from "zustand/react/shallow";
import { useStore } from "../store";
import { NewTab } from "./NewTab";
import { SaveStatus } from "./SaveStatus";
import { Toggle } from "./Toggle";

const FEEDBACK_DOCS = "https://github.com/oliverbravery/PrintGuard/blob/main/docs/feedback.md";

export function ReviewOptIn() {
  const { reviewing, updateSettings } = useStore(
    useShallow((s) => ({
      reviewing: s.engine?.settings.feedback !== "off",
      updateSettings: s.updateSettings,
    })),
  );

  return (
    <div className="space-y-3">
      <ul className="divide-y divide-line-0 border border-line-0">
        <li className="flex gap-3 px-3.5 py-2.5">
          <span aria-hidden className="mt-0.5 grid size-7 shrink-0 place-items-center border border-line-1 bg-ink-0 text-ok">
            <Check size={16} />
          </span>
          <div className="min-w-0">
            <div className="text-sm text-text-0">Check what PrintGuard saw</div>
            <div className="text-xs leading-relaxed text-text-2">
              Choose Yes if PrintGuard got it right or No to correct it. Leave a picture unanswered to skip it.
            </div>
          </div>
        </li>
        <li className="flex gap-3 px-3.5 py-2.5">
          <span aria-hidden className="mt-0.5 grid size-7 shrink-0 place-items-center border border-line-1 bg-ink-0 text-base leading-none text-text-0">
            ×
          </span>
          <div className="min-w-0">
            <div className="text-sm text-text-0">Choose what to share</div>
            <div className="text-xs leading-relaxed text-text-2">
              Press × to remove a picture. If PrintGuard missed a failure, you can add it from the recording.
            </div>
          </div>
        </li>
      </ul>
      <div className="space-y-2 border border-line-0 px-3.5 py-3">
        <Toggle
          label="Ask me to review frames after a print"
          on={reviewing}
          onChange={(on) => updateSettings({ feedback: on ? "ask" : "off" }, "review")}
        />
        <p className="text-xs leading-relaxed text-text-2">
          {reviewing
            ? "PrintGuard saves pictures on your hub. Change how long to keep recordings under Storage in Settings."
            : "PrintGuard keeps alert snapshots for History. You can turn reviews back on under Storage in Settings."}{" "}
          <a className="text-accent underline hover:opacity-80" href={FEEDBACK_DOCS} target="_blank" rel="noreferrer">
            What's sent <NewTab />
          </a>
        </p>
        <div className="flex justify-end empty:hidden">
          <SaveStatus scope="settings:review" />
        </div>
      </div>
    </div>
  );
}
