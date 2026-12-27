<div align="center">

# Training frames

[Docs](README.md) · [Printers](printers.md) · [Cameras](cameras.md) · [Monitoring](monitoring.md) · [Notifications](notifications.md) · **Training frames** · [Hardware](hardware.md) · [Deployment](deployment.md) · [API & MCP](api.md) · [Plugins](plugins.md) · [Writing plugins](plugin-development.md) · [Architecture](architecture.md) · [Troubleshooting](troubleshooting.md)

</div>

PrintGuard keeps a handful of frames locally on your hub from each print. Once a print finishes, you can look through them, flag any frames where something went wrong and send them to me so I can keep improving the detection models across real printers, cameras and lighting. The 3.0 models were trained entirely on community frames like these (you can read how they were trained in [this blog post](https://oliverbravery.uk/blog/rebuilding-printguards-brain)). It's completely opt-in: nothing ever leaves your hub unless you review a print and click **Send**.

- [What's kept on your hub](#whats-kept-on-your-hub)
- [Reviewing a print](#reviewing-a-print)
- [Build plate photos](#build-plate-photos)
- [What's sent](#whats-sent)
- [Limits](#limits)
- [Having your frames deleted](#having-your-frames-deleted)
- [Storage settings](#storage-settings)

## What's kept on your hub

| Frame type | Kept per print |
|---|---|
| Optional build plate photo | One, kept separately from the failure labels |
| Frames that triggered a defect alert | Up to the last 40 |
| The flagged frames that built up to an alert, including a hit before a one-frame gap with Standard | All of them for the first alert of each streak, up to 60, dropping the oldest alert's first |
| Spikes, the highest-scoring frames at or over the alert threshold that didn't trigger an alert (at least a minute apart) | Up to 5 |
| Near misses, the highest-scoring frames that stayed below the alert threshold (at least a minute apart) | Up to 5 |
| Regular frames spread evenly across the print | Up to 19, starting at one per minute |

Regular frames and near misses start once a linked printer reports it's printing and past 0%, so these picks skip heating and levelling. Monitors without a printer, or whose printer hasn't answered yet, start straight away. Each kept frame also notes what was true when it was scored, which is listed under [What's sent](#whats-sent).

Frames use the same camera settings as the model (after rotation, crop and brightness/contrast/sharpness adjustments), and anything larger than 512px on its shorter side is scaled down to 512px. Everything is stored inside the hub's data directory, so it survives restarts. Across all monitors, the hub keeps the last 20 prints or 200 MB (whichever hits first), pruning the oldest finished prints first. Any print currently queued to send is kept until it finishes uploading or you cancel it, and doesn't count against the 20-print cap. Alert frames are the same snapshots shown under **Risky moments** on the history page. Deleting a monitor removes all saved prints belonging to it, including any waiting to be reviewed or sent.

PrintGuard also records one frame every 5 seconds during a print so you can scrub through the whole job during review and pull in moments PrintGuard didn't pick automatically. An 8-hour print takes around 100 MB. Recordings are deleted automatically once you send or ignore the print, or after 7 days (you can change that to 3 or 14 days, or turn recordings off entirely). Total recording storage is capped at 2 GB, dropping the oldest first. When you press **Send**, the recorded frames that go with your chosen frames are copied at 320px first, since the recording is deleted then.

Each print also keeps a score trace whether recordings are on or off. For every 5 seconds it notes the highest risk score, how many frames were scored and how many were at or over the alert threshold, with the printer's status and progress. An 8-hour print's trace is around 200 KB, and it's deleted once the print is sent, ignored or pruned.

A print opens as soon as its monitor starts watching, even before the linked printer has answered, and losing contact with the printer doesn't close it. It closes when the printer reports idle or an error, or when you stop detection (a paused print stays open in case you rescue and resume it). Detection started by hand before a print counts as part of that print. Monitors without a linked printer have no way of knowing when a print ends, so they roll over once every 24 hours.

## Reviewing a print

Open a monitor's **Review** tab to see its finished prints, newest first, with unreviewed ones marked. Click a print to see its kept frames next to the recording scrubber (prints with zero saved frames aren't listed).

![The review page with a failed print's frames labelled good, failure and real failure beside the recording](assets/review.png)

1. Click the flag icon on any frame where something went wrong. On an alert frame or one that built up to it (shown as "2 of 3" and so on), flagging marks it as a **Real failure** and leaving it unflagged marks it as a **False alarm**. Flagging an alert flags the frames that built up to it too, and you can unflag any of them on their own. On any other frame, flagging marks it as a **Failure**.
2. Click `×` on any frame you'd rather not share, or hit **Clear all** if you only want to pick a few specific frames from the recording.
3. Scrub through the recording on the left and click **Add as good** or **Add as failure** to include frames PrintGuard didn't automatically pick. Tick marks on the slider show where alerts and picked frames sit.
4. Click **Send**. You can send up to 60 frames a day, and the counter above the grid keeps track of how many you've selected.

Under each frame are the recorded frames that go with it, from about 15 and 60 seconds earlier. Leaving a frame out also drops any of these from within 15 seconds of it.

Clicking **Ignore** deletes the print's saved frames and recording from your hub (showing you how much disk space it'll free first) and removes its alert snapshots from risk history.

## Build plate photos

I'd like to train a model to spot what's left on the build plate. You can skip this section and send your usual print feedback.

1. In **Review**, use **Take photo** when you've removed the print and put the plate back. You can also scrub through a recording and choose **Use as bed photo**. Both work without printer status.
2. Tap the photo to see the whole picture. If the plate is fitted and you can see the entire printable area is clear, choose **Yes, include as clear**. Under **Other label**, choose **Occupied** for a part, brim or object, **Debris** for loose scraps, **Purge only** for a single purge line on an otherwise visibly clear bed, **Plate missing** for an exposed base or **Can't tell** if you're unsure. A partial view can show an object but can't establish that the bed is clear.
3. **Change label** corrects your choice. **Leave out** keeps the photo out of the upload. The × deletes the bed photo from the review. Replacing it clears your label. Check the count before pressing **Send**. To send just the bed photo, clear the print frames first, then label the photo.

If you turn on **Suggest a build plate photo for review** under **Settings** -> **Storage**, PrintGuard can keep one photo automatically. This is off by default. It uses a recent camera frame from before a confirmed library print, or takes one when a linked printer goes from idle to [preparing](printers.md#preparing-a-print). If neither is available, it can take one when the printer reports a successful finish. Joining midway, resuming or reconnecting won't count as a start. If the printer moves on to another job while the camera wakes, PrintGuard skips the photo. None of this controls the printer.

PrintGuard waits up to 25 seconds for a sleeping camera to wake. The camera keeps its crop, rotation and adjustments. Check the background before sharing. A photo waits on the hub for up to seven days after the print ends or you take it, whichever is later, within the usual review storage limits. If the photo is all that's left, deleting it or letting it expire takes the print off the list waiting for review. Sending or ignoring the review removes the photo. A queued photo stays until the upload completes or you cancel it. Switching off reviews deletes the photos too.

## What's sent

A build plate photo only goes when you label it and press **Send**. It counts as one frame and carries your bed label, capture time and source, random hub, print and frame IDs, printer integration and model if set, and PrintGuard version. It goes without a defect score, recording context or score trace. If you pick a recording frame already in the grid, it goes once with the bed label. The original recording follows its usual retention rules.

For ordinary print frames, pressing **Send** uploads the following.

- The frames you chose to keep, along with your labels.
- Up to two frames from the recording with each frame, except those that built up to an alert, the nearest to 15 and 60 seconds before it and how many seconds earlier each was. They're 320px on their shorter side, carry no label and never come from before a pause or from within 15 seconds of a frame you left out.
- With the first frame, the print's score trace described under [What's kept on your hub](#whats-kept-on-your-hub), plus the alert settings and model and the IDs of the alert frames you sent. A long print's trace uses wider buckets to stay under 32 KB.
- Each frame's risk score, timestamp and kind (alert, built up to an alert, spike, near miss, regular, or added from the recording).
- The detection model and runtime that scored each frame, how many frames in a row had scored at or over the threshold, the printer's status and progress at the time, and whether the camera has a crop (so the frame was scored square by square).
- The monitor's alert threshold, frames in a row, cooldown and defect action when each frame was scored, and whether Standard used Two out of three. Frames added from the recording only have a score and timestamp, so they go with the monitor's settings at the time of sending and without the rest of the line above.
- For an alert, what PrintGuard did to the printer and, after a pause, whether the print was resumed. Frames that built up to an alert carry that alert's ID.
- How the print ended (finished, cancelled or an error), where the printer says. [Printers](printers.md#how-a-print-ended) lists what each one can tell.
- A random ID for the print and for each frame.
- The printer integration type (e.g. `klipper` or `none`), plus the printer model if you filled it in on the **Printers** page.
- Your PrintGuard version.
- A random hub ID generated the first time you send.

Anything PrintGuard doesn't know, such as the printer's status on a monitor without one, is left out. No monitor names, camera URLs or credentials are ever sent. Uploads go to a private Cloudflare R2 bucket in the EU through a small [Cloudflare Worker](../feedback-worker) whose code is right here in the repo for anyone to inspect. I download the frames, re-encode them so nothing but the raw pixels remains (discarding anything over 4096×4096 pixels) and delete them from the bucket. I keep the frame labels and upload timestamps, and anything I haven't pulled down is automatically deleted after 30 days. Everything sent is used purely to train PrintGuard's detection models. Those models stay free and open source under `AGPL-3.0-only` (see [models/LICENSE.md](../models/LICENSE.md)); paid commercial licences for closed-source use help fund hosting and development.

Your hub doesn't include your IP in the payload, though the Worker sees your public IP on the incoming HTTP request like any web server does. It only uses it to enforce the per-network daily limit below:

| What the Worker stores | Retention | Purpose |
|---|---|---|
| A keyed hash of your IPv4 address (or `/48` prefix for IPv6), with counts of today's frames and new hubs | Until 03:00 UTC the next day | Per-network daily limit |
| Your hub ID with today's frame count, plus IDs and sizes of frames sent today | Until 03:00 UTC the next day | Per-hub daily limit and deduplicating retries |
| Your hub ID or IP hash with this minute's request count | 1 minute | Basic burst rate-limiting |

Your raw IP address is never written to storage, the hash can't be reversed without the Worker's secret key, and the Worker keeps no logs or traces.

## Limits

Because I run the inbox on Cloudflare's free tier out of pocket, there are a few hard caps to keep storage and requests within budget. If a print hits a limit, the remaining frames stay queued on your hub and automatically retry once the limit resets (or after 6 hours if the inbox is full, closed or unreachable, or sooner if the Worker reports a reset time).

| Limit | Cap | Message in the UI |
|---|---|---|
| Per hub | 60 frames a day | "You've sent as many frames as one PrintGuard can in a day." |
| Per network | 120 frames a day, 3 new hubs | "Your network has sent as many frames as it can today." |
| Global (everyone) | 1,000 frames a day | "PrintGuard has had all the frames it can take today." |
| Inbox operations over 32 UTC days | 800,000 writes and listing pages combined, 8 million duplicate checks | Same global message. The hub tries again after midnight UTC |
| Total bucket size | 5 GB | "The inbox for training frames is full." The Worker re-measures the bucket at most once an hour, so it reopens within an hour after I pull frames down |
| Single frame size | 150 KB | Silent. The hub shrinks the frame once and skips it if it's still over the cap |
| Context frames | 2 per frame, 60 KB each | Silent. One over the cap is left out |
| Score trace | 32 KB compressed | Silent. The hub widens its buckets until it fits |
| Request rate | 100 frames/min per hub, 10 new hubs/min per network | Silent. The hub retries a minute later |

A frame goes in one upload with its context frames and the trace, so it counts once towards the daily limits and at its full size towards the 5 GB cap. Daily counters reset at midnight UTC, and the review page shows that time converted to your local time zone. Queued prints have **Try now** and **Cancel sending** buttons on their review page. Skipped frames don't count as sent. If a frame gets uploaded twice, the Worker acknowledges it without storing a duplicate (keeping the labels from the first upload). A resend on the same day isn't counted again, but one on a later day counts towards that day's limit. If zero frames from a print could be sent, the print returns to waiting for review. The hub strips control characters from printer models, and the Worker rejects frames with control characters or RFC 2047 encoded words (like `=?utf-8?q?x?=`) in labels, incomplete JPEGs, or images larger than 4096×4096.

I count each R2 request the Worker attempts, including failed writes and each page of a bucket recount. A same-day retry uses a duplicate check even though it takes no extra upload slot. I keep only the totals for today and the previous 31 UTC dates so the window covers a full billing month even when it starts partway through a day. At midnight the oldest day drops out. Downloads through my pull script and any other use of the Cloudflare account sit outside these limits.

## Having your frames deleted

Once you've sent at least one print, you'll find your hub ID under **Settings** -> **Storage**. If you ever want your frames removed, [open a GitHub issue](https://github.com/oliverbravery/PrintGuard/issues/new) with that ID and I'll delete everything sent under it. The ID is completely random and doesn't identify you.

One caveat: if I ever rotate the signing key the inbox uses for hub IDs, your hub will get a fresh ID on its next upload, and older frames from before the rotation can no longer be linked back to your hub to be deleted.

## Storage settings

If you don't want to participate, switch off **Ask me to review frames after a print** during the first-run walkthrough or any time under **Settings** -> **Storage**. PrintGuard will then only keep alert snapshots for risk history and won't prompt you to review prints. That same tab shows every saved recording with its size and expiry date, lets you delete individual recordings or wipe them all, and lets you set how long recordings are kept.

![Storage in Settings, with the review switch, how long recordings are kept and the recording of each print](assets/settings-storage.png)

Turning the review switch off also cleans up what's currently waiting on your hub: prints waiting for review or queued to send are dismissed, all non-alert frames are deleted, and an in-progress upload stops after the current frame. Frames that have already arrived in the inbox stay there. While it's off, nothing can be sent and **Send** stays disabled. If a file can't be deleted for some reason, PrintGuard logs a warning and still applies the setting.
