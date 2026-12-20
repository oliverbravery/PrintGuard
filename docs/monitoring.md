<div align="center">

# Monitoring and tuning

[Docs](README.md) · [Printers](printers.md) · [Cameras](cameras.md) · **Monitoring** · [Notifications](notifications.md) · [Training frames](feedback.md) · [Hardware](hardware.md) · [Deployment](deployment.md) · [API & MCP](api.md) · [Plugins](plugins.md) · [Writing plugins](plugin-development.md) · [Architecture](architecture.md) · [Troubleshooting](troubleshooting.md)

</div>

A monitor ties a camera and an optional printer together, deciding when a defect is real and what PrintGuard should do about it. This page covers monitor settings, camera adjustments that affect what the model sees, and how to use risk history to dial everything in.

- [How a defect becomes an alert](#how-a-defect-becomes-an-alert)
- [Monitor settings](#monitor-settings)
- [When a monitor watches](#when-a-monitor-watches)
- [Tuning the camera](#tuning-the-camera)
- [Risk history](#risk-history)
- [Reviewing a print](#reviewing-a-print)
- [Choosing values](#choosing-values)

## How a defect becomes an alert

```mermaid
flowchart LR
    frame["Camera frame"] --> score["Score 0 to 1"]
    score --> rule{"Threshold and<br/>alert rule met?"}
    rule -- "No" --> frame
    rule -- "Yes" --> check{"Standard confirms<br/>or another model?"}
    check -- "No" --> frame
    check -- "Yes" --> act["Act and alert unless cooling down"]
    act --> frame
```

On a new install I use **Standard** at 0.85 with **Two out of three** on. The latest frame and at least one of the previous two must reach the threshold. The first two observations can't fire an alert. For example, scores of 0.90, 0.20 and 0.88 qualify. Standard then checks the whole view before it can send an alert, pause or cancel. A failed check leaves the risk score in History and doesn't start a cooldown.

A small model lets Standard skip the main detector on quiet frames. A skipped frame counts as a zero. After a high score, the next two frames go straight to the detector. The final check runs locally and is separate from the optional Second opinion plugin.

You can use consecutive detections instead under **Tune**. This is the rule Light and Legacy use. An upgrade keeps your selected model, threshold and consecutive count. If you used Standard, you get the new weights. To match the [new benchmark](hardware.md#detection-models), choose Standard, turn the 10 second window off and select **Use 0.85 and two out of three** in each monitor’s **Tune** tab. The shortcut only appears when a setting differs. It leaves the cooldown and printer action alone.

### The 10 second alert window (beta)

**Alert on a 10 second window** under **Settings**, **Detection** changes what counts as a sustained defect for every monitor. A flagged frame can trigger an alert once at least 3 frames were scored in the last 10 seconds and at least half met the threshold. The monitor can act before the full 10 seconds have passed. Changing the rule, threshold, model, camera or linked printer starts the count again. It replaces both **Two out of three** and **Consecutive detections to alert**. Standard still checks the whole view.

In an earlier test on score traces from before the new Standard, it alarmed on 5 of 48 good prints where consecutive detections alarmed on 16, but it caught 3 of 5 failed prints where consecutive detections caught 4, and it alerted a few minutes later. It's off by default. To go back, switch it off in the same place.

## Monitor settings

Select any monitor on the dashboard and open its **Tune** or **Configure** tab. Settings save automatically as you change them.

![The selected monitor: its feed, live risk, temperatures, pause and cancel, with the Tune and Preheat panes beside them](assets/printer-detail.png)

| Setting | Default | Range | What it does |
|---|---|---|---|
| **Camera** | Chosen at creation | Any registered camera, or none | The camera feed this monitor scores. With no camera linked, it won't watch |
| **Printer** | Chosen at creation | Any registered printer, or none | The printer to track and pause/cancel. Without one, the monitor only alerts |
| **Alert threshold** | 0.85 on Standard, 0.75 otherwise | 0.05 to 0.95 | How high a frame's risk score needs to get to count as a defect |
| **Two out of three** | On for new Standard monitors | On or off | Allow one gap. The latest frame has to reach the threshold. Turn it off to set a consecutive count |
| **Consecutive detections to alert** | 3 | 1 to 30 | How many flagged frames in a row it takes to trigger. A camera disconnect or frozen feed resets the streak. Not used with Two out of three or while the [10 second alert window](#the-10-second-alert-window-beta) is on |
| **On sustained defect** | Alert only | | Choose between alerting only, pausing the print or cancelling the print. Without a linked printer, pause and cancel fall back to alert only |
| **Cooldown (seconds)** | 60 | 0 to 600 | Quiet period after an alert before the monitor can trigger again. At 0, the next flagged frame acts as soon as the previous action finishes. Cooldown resets when the print ends; if a pause or cancel failed (or couldn't be confirmed as stopped), PrintGuard retries after 30 seconds regardless of cooldown |
| **Pause if the camera drops out** | Off | | Pauses the linked printer once the camera has been offline, frozen or unlinked for longer than the [fault grace period](notifications.md#faults-and-the-grace-period). The print stays paused until you resume it |
| **Notification checks** | Off | | With a [verifier](notifications.md#checking-a-notification) installed, choose it and an optional layer context plugin in **Configure**. You can identify suspected failures independently of filtering alert-only pushes |
| **Push notifications** | Off | | Sends alerts and fault warnings from this monitor to your configured [alert channels](notifications.md) |

> [!IMPORTANT]
> Brand-new monitors only flag defects on the dashboard by default. Switch on **Push notifications** if you want alerts on your phone, and change **On sustained defect** to Pause or Cancel if you want PrintGuard to stop the printer automatically.

From the monitor's **Control** and **Preheat** tabs you can start or stop detection, switch **Auto-detect** on or off when a printer is linked, pause, resume or cancel manually, and set [heater temperatures](printers.md#temperatures-and-preheat). Pause is available while printing or preparing, Resume while paused, and Cancel while printing, preparing or paused.

## When a monitor watches

If a monitor has a camera and no linked printer, it watches until you press **Stop detection** on its **Control** tab and stays stopped until you press **Start detection**. Stopping detection also closes that print's review, and stopped monitors show as **off** in the fleet list.

If a printer is linked, **Auto-detect** (on by default) watches whenever the printer is printing and stands down when it explicitly reports preparing a print, idle, paused or in an error state (it also watches before the printer has first responded). Preparing is the heating, homing and levelling before the first layer, for the printers listed in [printers.md](printers.md#preparing-a-print). **Start detection** and **Stop detection** work alongside it and last until the print moves on:

| You press | Auto-detect | Detection |
|---|---|---|
| **Start detection** before a print or while it's preparing | On | Watches straight away, then Auto-detect takes over once the printer starts printing |
| **Stop detection** during a print | On | Stays stopped through a pause until the print ends, then Auto-detect watches the next one |
| **Start detection** | Off | Watches until you press **Stop detection**, print or no print |

A paused print is never scored, so **Start detection** waits for it to resume. A monitor with no camera doesn't watch.

If the printer drops off the network or returns an unrecognised state, PrintGuard sticks with whatever it last reported. That way a printer disconnecting mid-print keeps getting watched, while a printer you power off after a finished job stays quietly on standby. See [failing safely](architecture.md#failing-safely) for the full design.

## Tuning the camera

Camera adjustments live on the **Cameras** page, so every monitor sharing that camera gets the same setup. They apply everywhere: the live view, the frames fed to the model, alert snapshots and frames fetched via the [API](api.md).

![A camera open on the Cameras page, with its name, brightness, contrast, sharpness, detection rate and rotation](assets/camera-editor.png)

| Setting | Default | Range | What it does |
|---|---|---|---|
| **Rotation** | 0° | 0°, 90°, 180°, 270° | Flips or rotates a sideways or upside-down camera upright |
| **Crop region** | Centre square | Square, or freeform up to 4:1 aspect ratio | The area of the frame the model looks at |
| **Brightness** | 1 | 0.25 to 2 | Brightens a dark enclosure or tones down harsh lighting |
| **Contrast** | 1 | 0.25 to 2 | Helps separate the print from a similarly coloured bed or background |
| **Sharpness** | 0 | 0 to 2 | Brings out fine strands on soft cameras. Note that the preview sharpens at display size, so it looks slightly stronger in the UI than in the frame sent to the model |
| **Detection rate** | 60 fps | 0.5 fps up to the camera's own rate (max 60; down to 0.1 via API) | Caps how many frames per second the model scores from this camera |

The models are trained on square images. Until you set a crop, PrintGuard only scores the centre square of the frame, which on a 16:9 webcam leaves the left and right edges of the bed unwatched. Click **Set crop** on the camera's feed and frame it tightly around the build area (leaving a tiny bit of margin, since the model trims a sixteenth off each edge during preprocessing).

Crops stay square by default unless you switch to **Freeform**. Square crops generally catch defects more reliably, so the editor shows a quick warning if you go freeform. A wide crop is sliced into overlapping squares (each overlapping the next by at least 20%), and the frame takes the highest risk score among them. The crop editor outlines those squares for you. Each extra square multiplies the inference work, so a 2:1 wide crop halves the detection rate your hardware can sustain on that camera. Anything wider than 4:1 only watches the middle section. Rotation happens before cropping, so you always draw the crop upright, and rotating by 90° keeps your existing crop in place. Any part of a crop extending outside the frame is clipped back inside.

By default, detection runs as fast as your hardware and camera allow. Lowering **Detection rate** is an easy way to cut CPU usage on a shared server or Pi. Just remember that because **Consecutive detections** counts frames, a lower detection rate means defects take slightly longer to confirm.

## Risk history

The selected monitor shows its live risk bar under the feed, above a sparkline of the last 240 readings (about 48 seconds at full speed, since the dashboard receives at most 5 updates per second). Click **History** next to it for the full history page.

![A monitor's history page: stat tiles, the risk chart with a gap where it wasn't watching, two prints kept and three risky moments](assets/history.png)

| Section | Shows |
|---|---|
| Stat tiles | Average and peak score, percentage of frames above threshold, total frames scored, alerts fired and watch time |
| Risk per period | Risk score over the last 1 hour, 6 hours, 24 hours or all stored buckets |
| Prints | Finished prints kept from this monitor, with frame counts and review status (prints still running aren't shown yet) |
| Risky moments | Every alert snapshot captured by this monitor |

Watch time counts whole minutes of active monitoring; any gap longer than 30 seconds (such as standby or a camera outage) is excluded.

The chart itself is stored in memory as one-minute buckets covering the last 24 hours (along with the last 50 alert counts), so restarting the hub clears the chart and the alerts tile falls back to counting the alert snapshots saved on disk. Alert snapshots are stored on disk alongside the other [kept print frames](feedback.md#whats-kept-on-your-hub) (up to 40 per print) and survive restarts. Deleting a monitor removes all saved prints from it, including any waiting for review. The [REST API](api.md#rest-api) exposes the same history and snapshots.

## Reviewing a print

PrintGuard saves a small set of frames locally from each print. Once a print finishes, you can open the monitor's **Review** tab to flag any frames where something went wrong and send them to me to help train future detection models. Nothing is ever sent unless you click **Send**. See [Training frames](feedback.md) for everything about what's stored, what's sent and how to switch the review flow off.

![The review page with a failed print's frames labelled good, failure and real failure beside the recording](assets/review.png)

## Choosing values

Start with the defaults on one normal print, then look at the risk history and adjust from real numbers rather than guessing:

| What you're seeing | What to tweak |
|---|---|
| False alarms on a clean print | Raise the threshold, bump consecutive detections so brief blips don't trigger, or try the [10 second alert window](#the-10-second-alert-window-beta) |
| A real failure caught too late | Lower the threshold or the consecutive frame count |
| A failure that barely raises the score | Crop the camera much tighter around the print bed, then check lighting with brightness and contrast |
| Score sitting high on an empty bed | Crop out distracting background clutter, cables or shiny hardware |
| Repeat alerts for the same failure | Raise the cooldown |
| High CPU usage on a shared machine | Lower the camera's detection rate |

If alerts aren't showing up at all, see [Troubleshooting](troubleshooting.md#detection-and-alerts).
