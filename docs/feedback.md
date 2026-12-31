<div align="center">

# Training frames

[Docs](README.md) · [Printers](printers.md) · [Cameras](cameras.md) · [Monitoring](monitoring.md) · [Notifications](notifications.md) · **Training frames** · [Hardware](hardware.md) · [Deployment](deployment.md) · [API & MCP](api.md) · [Plugins](plugins.md) · [Writing plugins](plugin-development.md) · [Architecture](architecture.md) · [Troubleshooting](troubleshooting.md)

</div>

After a print you can flag failures, correct false alarms and send me examples to train the next model. I used community frames to [train the 3.0 models](https://oliverbravery.uk/blog/rebuilding-printguards-brain). Sharing is optional. PrintGuard only uploads a review when you click Send.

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
| The flagged frames that built up to an alert, including a hit before a one-frame gap with Standard 3.2 | All of them for the first alert of each streak, up to 60, dropping the oldest alert's first |
| Spikes, the highest-scoring frames at or over the alert threshold that didn't trigger an alert (at least a minute apart) | Up to 5 |
| Near misses, the highest-scoring frames that stayed below the alert threshold (at least a minute apart) | Up to 5 |
| Regular frames spread evenly across the print | Up to 19, starting at one per minute |

For regular frames and near misses, PrintGuard waits for a linked printer to report it's printing and past 0%. If there's no linked printer or it hasn't replied yet, collection starts straight away.

You see the same crop, rotation and colour adjustments as the detector. PrintGuard scales larger pictures down to 512 pixels on the shorter side. Alert frames also appear under Risky moments in History.

| Saved on the hub | How long it stays |
|---|---|
| Review frames | Up to 20 prints or 200 MB across all monitors. PrintGuard removes the oldest finished prints first. Queued prints don't count towards the 20 and stay until you send or cancel them |
| Recording | One frame every 5 seconds, about 100 MB for 8 hours. The default is 7 days. You can choose 3 or 14 days or switch recording off. At 2 GB the oldest recordings go first |
| Score history for training | About 200 KB for 8 hours, even with recording off. PrintGuard deletes it when you send or ignore the review or the hub removes it to make space |

Every 5 seconds the score history records the highest score, how many frames PrintGuard checked and how many reached the threshold. It also records the printer's status and progress.

Sending or ignoring a review deletes its recording. Before sending, PrintGuard copies the [earlier frames](#whats-sent) that go with your selection. Deleting a monitor removes all its saved prints, including queued reviews.

### When a review starts and ends

A review starts when detection starts, even if you start it by hand before the print. Pausing the printer or losing the connection keeps the review open. It ends when the printer reports it's idle or in an error state, or when you stop detection. Without a linked printer, PrintGuard starts a new review every 24 hours.

## Reviewing a print

Open Review on your monitor and select a finished print. The newest print with saved frames appears first.

![The review page with a failed print's frames labelled good, failure and real failure beside the recording](assets/review.png)

1. Flag the pictures that show a failure. Flagging an alert also flags the frames that led up to it. You can change each one separately.
2. Click × to leave a picture out. Clear all lets you start again with just the frames you pick from the recording.
3. Move through the recording and click Add as good or Add as failure. The marks on the slider show alerts and frames you've already picked.
4. Check your selection and click Send. You can share up to 60 frames a day.

| Picture | Flagged | Unflagged |
|---|---|---|
| Alert or a frame leading up to it | Real failure | False alarm |
| Other frame | Failure | Good |

Check the smaller pictures under each frame too. They show what happened about 15 and 60 seconds earlier and go with your selection. Removing a frame also excludes earlier pictures within 15 seconds of it.

Ignore shows how much space you'll free, then deletes the saved frames and recording. This also removes the alert pictures from History.

## Build plate photos

I'd like to train a model to spot what's left on the build plate. You can skip this section and send your usual print feedback.

After you remove the print and put the plate back, click Take photo in Review. You can also find a frame in the recording and click Use as bed photo. Both work without a linked printer.

Open the photo to check the whole bed. Choose Yes, include as clear only if the plate is fitted and you can see the entire printable area is empty. For anything else, open Other label.

| Label | When to use it |
|---|---|
| Occupied | There's a part, brim or other object on the bed |
| Debris | You can see loose scraps |
| Purge only | A single purge line is all that's left |
| Plate missing | You can see the base where the plate should be |
| Can't tell | You're unsure, for example because part of the bed is out of shot |

Use Change label to correct a label or Leave out to skip the photo. Click × to delete it. Replacing the photo clears its label. To send just a bed photo, clear the print frames first, then label the photo.

### Automatic suggestions

Turn on Suggest a build plate photo for review under Storage in Settings. It's off by default. PrintGuard keeps one photo for you to check, using the first available option.

1. A recent frame from before a confirmed library print.
2. A frame when the printer moves from idle to [preparing](printers.md#preparing-a-print).
3. A frame when the printer reports a successful finish.

Joining a print halfway through, resuming or reconnecting doesn't count as a start. This setting doesn't control the printer.

PrintGuard waits up to 25 seconds for a sleeping camera. If the printer moves on to another job while the camera wakes up, PrintGuard skips the photo. The camera keeps its crop, rotation and adjustments. Check the background before sharing.

### How long the photo stays on your hub

PrintGuard keeps the photo for up to seven days from the end of the print or the time you took the photo, whichever is later. The usual review storage limits apply. If the photo is all that's left, deleting it or letting it expire takes the print off your review list.

Sending or ignoring the review removes the photo. A queued photo stays until the upload finishes or you cancel it. Switching off reviews deletes the photos too.

## What's sent

A build plate photo counts as one frame. It goes with your label, capture time and source, random hub, print and frame IDs, printer integration, model if set and PrintGuard version. It has no defect score, earlier pictures or score history. If the same frame is in the grid, PrintGuard sends it once with the bed label.

For a regular review, you can check what's included before you click Send.

| Item | What's included |
|---|---|
| Your selection | Pictures and labels, including any frames you add from the recording |
| Earlier pictures | Up to two unlabelled pictures per frame, about 15 and 60 seconds earlier, with their time offsets. They're 320 pixels on the shorter side. Frames leading up to an alert don't get extra pictures |
| Score history | Sent once with the first frame, together with the model, alert settings and IDs of the alerts you share. Longer prints use wider intervals to fit 32 KB |
| Each frame | Time, score, frame type, model (including which Heavy setting you used), runtime, consecutive count, whether the picture was split into squares, printer status and progress |
| Monitor settings | The threshold in use when the frame was scored, consecutive count, cooldown, printer action and whether Standard 3.2 used Two out of three |
| Alerts | What PrintGuard did, whether you resumed a paused print and the alert ID linking the frames that led up to it |
| Print details | [How the print ended](printers.md#how-a-print-ended) if known, printer integration, optional printer model and PrintGuard version |
| Identifiers | A random ID for each print and frame, plus a random hub ID created the first time you send |

Earlier pictures never come from before a pause or within 15 seconds of a frame you removed. A frame you add from the recording only has its time and score, so PrintGuard uses the monitor settings from when you send it.

PrintGuard leaves out unknown values, monitor names, camera URLs and credentials. Check the pictures themselves for anything private.

### Where your pictures go

The [Cloudflare Worker](../feedback-worker) stores uploads in a private R2 bucket in the EU. I download the pictures, re-encode them to remove metadata and delete them from the bucket. I discard images over 4096 × 4096 pixels and keep the labels and upload times. Anything I haven't downloaded after 30 days expires.

I use these pictures to train PrintGuard's detection models. Light, Standard and Heavy 3.3 use a DINOv3 encoder under [Meta's licence](../models/DINOv3-LICENSE.md). It turns a picture into features that my classifier checks for signs of a failed print. I plan to offer my classifiers under [AGPL-3.0-only or a commercial licence](../models/LICENSE.md#the-33-models).

The review screen has described this differently over time.

| Version | What the review screen said |
|---|---|
| 2.6.0 to 3.0.1 | Pictures are only used to train PrintGuard's detection models |
| 3.1.0 and 3.1.1 | The same, and the models stay free and open source under AGPL-3.0, with paid commercial licences for closed source use |
| 3.2.0 | The models are open source under AGPL-3.0 and commercial licences help pay for hosting and development |
| 3.3.0 (local build) | Meta's licence covers the DINOv3 encoder. I plan to offer my classifiers under AGPL-3.0 and a separate commercial licence |

I used pictures sent from 2.6.0 to 3.2.0 to train the 3.3 models. Before I publish the weights I need to check whether using an encoder under Meta's licence fits what I told people who sent pictures from 3.1.0 to 3.2.0.

The Worker sees your public IP address when it receives an upload. It uses a keyed hash of the address to limit requests from the same network, then discards the address. The Worker keeps no logs or traces.

| What the Worker stores | Retention | Purpose |
|---|---|---|
| A keyed hash of your IPv4 address (or `/48` prefix for IPv6), with counts of today's frames and new hubs | Until 03:00 UTC the next day | Per-network daily limit |
| Your hub ID with today's frame count, plus IDs and sizes of frames sent today | Until 03:00 UTC the next day | Per-hub daily limit and deduplicating retries |
| Your hub ID or IP hash with this minute's request count | 1 minute | Basic burst rate-limiting |

## Limits

I limit how much the training inbox can store and how many requests it makes to keep it within Cloudflare's free tier. If you reach a limit, the remaining pictures stay on your hub until it resets.

If the inbox is full, closed or unreachable, PrintGuard tries again in six hours, or sooner if the Worker gives it a reset time.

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

The daily limit resets at midnight UTC. Review shows the time in your time zone. Click Try now to retry an upload or Cancel sending to stop it. If no frames get through, the print goes back to waiting for review.

A selected frame counts once towards the daily limit. The 5 GB limit includes the earlier pictures and score history too. Skipped frames don't count. If the hub retries a frame, the Worker keeps the original labels and stores one copy. A retry on a later day counts towards that day's limit.

The hub removes control characters from printer model names. The Worker rejects control characters and RFC 2047 encoded words in labels, incomplete JPEGs and pictures larger than 4096 × 4096 pixels.

The Worker counts every R2 request it attempts, including failed writes and each page it reads when counting files. A retry on the same day still needs a duplicate check.

I keep totals for today and the previous 31 UTC dates. That covers a full billing month even if it starts partway through a day. At midnight UTC the oldest day drops out. Downloads through my pull script and other Cloudflare account activity fall outside these limits.

## Having your frames deleted

After your first upload, copy your hub ID from Storage in Settings and [open a GitHub issue](https://github.com/oliverbravery/PrintGuard/issues/new) with that ID. I'll delete the frames I have under it.

If I change the key used to generate hub IDs, your next upload gets a new ID. I can't use the new ID to find older frames.

## Storage settings

Turn off Ask me to review frames after a print during setup or under Storage in Settings. Storage also shows the size and expiry date of each recording. You can change how long to keep them or delete one or all of them.

![Storage in Settings, with the review switch, how long recordings are kept and the recording of each print](assets/settings-storage.png)

Turning reviews off dismisses pending reviews and queued uploads. A transfer already in progress stops after the current frame. PrintGuard keeps alert snapshots for History and deletes the other pictures. It logs any deletion errors and disables Send. Pictures already uploaded stay in the inbox.
