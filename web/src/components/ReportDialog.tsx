import { useRef, useState } from "react";
import { useShallow } from "zustand/react/shallow";
import { useFocusKept } from "../a11y";
import { recentLogs } from "../log";
import { useStore } from "../store";
import { Dialog } from "./Dialog";

const MAX_TOTAL_BYTES = 10 * 1024 * 1024;

interface Attachment {
  name: string;
  type: string;
  data: string;
  size: number;
}

function readAttachment(file: File): Promise<Attachment> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () =>
      resolve({
        name: file.name,
        type: file.type || "application/octet-stream",
        data: (reader.result as string).split(",", 2)[1],
        size: file.size,
      });
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(file);
  });
}

export function ReportDialog() {
  const { send, sending, bundling, openDialog, reportResult, toast } = useStore(
    useShallow((s) => ({
      send: s.send,
      sending: s.isPending("report.send"),
      bundling: s.isPending("report.bundle"),
      openDialog: s.openDialog,
      reportResult: s.reportResult,
      toast: s.toast,
    })),
  );
  const [message, setMessage] = useState("");
  const [email, setEmail] = useState("");
  const [attachments, setAttachments] = useState<Attachment[]>([]);
  const filePicker = useRef<HTMLInputElement>(null);
  const attached = useFocusKept<HTMLDivElement>();
  const close = () => openDialog(null);
  const downloadBundle = () => send({ cmd: "report.bundle", logs: recentLogs() });

  const addFiles = async (files: FileList | null) => {
    if (!files) return;
    let total = attachments.reduce((sum, a) => sum + a.size, 0);
    const added: Attachment[] = [];
    for (const file of Array.from(files)) {
      if (total + file.size > MAX_TOTAL_BYTES) {
        toast("error", `Attachments are capped at ${MAX_TOTAL_BYTES / 1024 / 1024} MB per report, so ${file.name} was skipped`);
        continue;
      }
      try {
        added.push(await readAttachment(file));
        total += file.size;
      } catch {
        toast("error", `Could not read ${file.name}`);
      }
    }
    setAttachments((current) => [...current, ...added]);
  };

  const submit = () =>
    send({
      cmd: "report.send",
      message: message.trim(),
      email: email.trim(),
      client: {
        url: location.href,
        user_agent: navigator.userAgent,
        viewport: `${window.innerWidth}x${window.innerHeight}`,
      },
      logs: recentLogs(),
      attachments: attachments.map(({ name, type, data }) => ({ name, type, data })),
    });

  if (reportResult?.ok) {
    return (
      <Dialog title="Report a bug" onClose={close}>
        <div className="space-y-4">
          <p className="text-sm text-text-1">
            Report sent, thank you.{" "}
            {email.trim()
              ? "If I need any more details, I'll reply to the email you left."
              : "Sent anonymously."}
          </p>
          <button className="btn btn-primary w-full" onClick={close}>
            Done
          </button>
        </div>
      </Dialog>
    );
  }

  return (
    <Dialog title="Report a bug" onClose={close}>
      <div className="space-y-3">
        <p className="text-sm text-text-1">
          Tell me what went wrong. You can send a report without an account. Leave an email address if you'd like a reply.
        </p>
        <textarea
          className="field min-h-28"
          aria-label="What happened"
          placeholder="What happened, and what did you expect instead?"
          value={message}
          onChange={(e) => setMessage(e.target.value)}
        />
        <input
          className="field"
          type="email"
          aria-label="Email for follow-up (optional)"
          placeholder="Email for follow-up (optional)"
          value={email}
          onChange={(e) => setEmail(e.target.value)}
        />
        <div ref={attached} className="flex flex-wrap items-center gap-2">
          <button type="button" className="btn" onClick={() => filePicker.current?.click()}>
            Attach screenshots
          </button>
          <input
            ref={filePicker}
            type="file"
            hidden
            multiple
            accept="image/*,video/*"
            onChange={(e) => {
              void addFiles(e.target.files);
              e.target.value = "";
            }}
          />
          {attachments.map((attachment, index) => (
            <span key={`${attachment.name}-${index}`} className="chip inline-flex items-center gap-1.5">
              {attachment.name}
              <button
                type="button"
                className="tap-target cursor-pointer hover:text-bad"
                aria-label={`Remove ${attachment.name}`}
                onClick={() => setAttachments((current) => current.filter((_, i) => i !== index))}
              >
                ×
              </button>
            </span>
          ))}
        </div>
        <details className="text-xs text-text-2">
          <summary className="cursor-pointer pointer-coarse:min-h-11 pointer-coarse:py-3.5 hover:text-text-1">What's sent with your report</summary>
          <p className="mt-1.5 leading-relaxed">
            I get your description, any attachments and the dashboard URL, browser details and window size.
            Camera pictures are only included if you attach them.
          </p>
          <p className="mt-1.5 leading-relaxed">
            The diagnostics zip includes the PrintGuard version, platform, monitor settings, camera and printer names
            and addresses, alert channel names, performance figures, recent alerts, warnings, errors and logs.
            PrintGuard removes passwords, keys and tokens. Download the zip below to check it before sending.
          </p>
        </details>
        {reportResult && !reportResult.ok && (
          <p className="text-xs text-bad">Sending failed: {reportResult.error || "unknown error"}</p>
        )}
        <div className="flex gap-2">
          <button className="btn flex-1" disabled={bundling} onClick={downloadBundle}>
            {bundling ? "Preparing…" : "Download logs"}
          </button>
          <button className="btn btn-primary flex-1" disabled={!message.trim() || sending} onClick={submit}>
            {sending ? "Sending…" : "Send report"}
          </button>
        </div>
      </div>
    </Dialog>
  );
}
