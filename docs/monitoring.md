<div align="center">

# Monitoring and tuning

[Docs](README.md) · [Printers](printers.md) · [Cameras](cameras.md) · **Monitoring** · [Notifications](notifications.md) · [Training frames](feedback.md) · [Hardware](hardware.md) · [Deployment](deployment.md) · [API & MCP](api.md) · [Plugins](plugins.md) · [Writing plugins](plugin-development.md) · [Architecture](architecture.md) · [Troubleshooting](troubleshooting.md)

</div>

A monitor tells PrintGuard which camera to watch and when to raise an alert. If you link a printer, it can also pause or cancel the print.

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
    score --> rule{"Alert rule met and<br/>cooldown over?"}
    rule -- "No" --> frame
    rule -- "Yes" --> model{"Model"}
    model -- "Standard" --> check{"Whole view confirms?"}
    check -- "No" --> frame
    check -- "Yes" --> alert["Raise an alert"]
    model -- "Light or Legacy" --> alert
    alert --> frame
```

On a new install, Standard uses a threshold of 0.85 and the Two out of three rule. The latest score and at least one of the two before it must reach 0.85. PrintGuard needs all three readings before the first alert.

| Oldest | Middle | Latest | Result |
|---|---|---|---|
| 0.90 | 0.20 | 0.88 | Check the whole view |
| 0.90 | 0.88 | 0.20 | Keep watching. The latest score is too low |
| 0.20 | 0.30 | 0.88 | Keep watching. Only one score reached 0.85 |

Standard checks the whole view before raising the alert. That score must reach 0.75, or your threshold if it's lower. If it falls short, you'll still see the original score in History. The cooldown only starts when an alert fires. Standard skips the final check during cooldown.

Standard uses a smaller model to skip quiet frames. A skipped frame counts as zero. After a high score the next two frames go straight to the main detector. These checks run locally. If you also use [Second opinion](../plugins/second-opinion), it can [check the alert](notifications.md#checking-an-alert) before PrintGuard pauses or cancels the print or sends a notification.

Light and Legacy count consecutive detections. To use this rule with Standard, switch off Two out of three in Tune.

### After an upgrade

Upgrading from 3.x keeps your model, threshold and consecutive count. If you use Standard, you get the new weights. An upgrade from 2.x selects Standard and keeps your threshold and count.

In What's new for 3.2, you can compare Standard with the previous version and Light on [the same 268 prints](hardware.md#detection-models). If you're using Light or Legacy, click Switch to the new Standard. Switching models leaves your monitor settings alone.

On the next page, click Apply to all monitors to set every threshold to 0.85 and turn on Two out of three. This replaces custom thresholds. Your saved consecutive counts, cooldowns and printer actions stay the same.

To change just one monitor, open its Tune tab and click Use 0.85 and two out of three. The button only appears on Standard if a setting differs.

Changing the rule, threshold, model, camera view, linked printer or that printer's connection details starts the count again. If a print starts or changes while a frame is being captured or scored, that frame doesn't count against the new print.

## Monitor settings

Select any monitor on the dashboard and open its **Tune** or **Configure** tab. Settings save automatically as you change them.

![The selected monitor: its feed, live risk, temperatures, pause and cancel, with the Tune and Preheat panes beside them](assets/printer-detail.png)

| Setting | Default | Range | What it does |
|---|---|---|---|
| **Camera** | Chosen at creation | Any registered camera, or none | The camera feed this monitor scores. With no camera linked, it won't watch |
| **Printer** | Chosen at creation | Any registered printer, or none | The printer to track and pause/cancel. Without one, the monitor only alerts |
| **Alert threshold** | 0.85 on Standard, 0.75 otherwise | 0.05 to 0.95 | How high a frame's risk score needs to get to count as a defect |
| **Two out of three** | On for new Standard monitors | On or off | Allow one gap. The latest frame has to reach the threshold. Turn it off to set a consecutive count |
| **Consecutive detections to alert** | 3 | 1 to 30 | How many flagged frames in a row it takes to trigger. A camera disconnect or frozen feed resets the streak. Only used when Two out of three is off |
| **On sustained defect** | Alert only | | Choose between alerting only, pausing the print or cancelling the print. Without a linked printer, pause and cancel fall back to alert only |
| **Cooldown (seconds)** | 60 | 0 to 600 | Quiet period after an alert before the monitor can trigger again. At 0, the next flagged frame acts as soon as the previous action finishes. Cooldown resets when the print ends. If the printer refuses a pause or cancel, PrintGuard can try again after 30 seconds whatever the cooldown. It's at least 30 seconds if a [verifier](notifications.md#checking-an-alert) is asked before a pause or cancel, or the printer took one but kept printing |
| **Pause if the camera drops out** | Off | | Pauses the linked printer once the camera has been offline, frozen or unlinked for longer than the [fault grace period](notifications.md#faults-and-the-grace-period). The print stays paused until you resume it |
| **Alert checks** | Off | | Choose a [verification plugin](notifications.md#checking-an-alert) in Configure to check for false alarms or suggest what failed. You can also add a layer context plugin |
| **Push notifications** | Off | | Sends alerts and fault warnings from this monitor to your configured [alert channels](notifications.md) |

> [!IMPORTANT]
> New monitors show alerts on the dashboard. Turn on Push notifications for phone alerts. To stop a failing print, link your printer and set On sustained defect to Pause or Cancel.

From the monitor's **Control** and **Preheat** tabs you can start or stop detection, switch **Auto-detect** on or off when a printer is linked, pause, resume or cancel manually, and set [heater temperatures](printers.md#temperatures-and-preheat). Pause is available while printing or preparing, Resume while paused, and Cancel while printing, preparing or paused.

## When a monitor watches

If a monitor has a camera and no linked printer, it watches until you press **Stop detection** on its **Control** tab and stays stopped until you press **Start detection**. Stopping detection also closes that print's review, and stopped monitors show as **off** in the fleet list.

With a linked printer, Auto-detect is on by default. Detection runs while the printer is printing and until its first status update. It stops when the printer reports it's [preparing](printers.md#preparing-a-print), idle, paused or in an error state. Use Start detection and Stop detection to override it for the current print.

| You press | Auto-detect | Detection |
|---|---|---|
| **Start detection** before a print or while it's preparing | On | Watches straight away, then Auto-detect takes over once the printer starts printing |
| **Stop detection** during a print | On | Stays stopped through a pause until the print ends, then Auto-detect watches the next one |
| **Start detection** | Off | Watches until you press **Stop detection**, print or no print |

A paused print is never scored, so **Start detection** waits for it to resume. A monitor with no camera doesn't watch.

If PrintGuard loses contact with the printer or doesn't recognise its status, it uses the last known state. A printer that drops off the network mid-print stays under watch. A printer you switch off after a job stays on standby. See [Failing safely](architecture.md#failing-safely).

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

Without a crop, PrintGuard checks the centre square of the picture. On a widescreen camera this can leave both ends of the bed out of view. Click Set crop and frame the bed with a small margin. The model trims a sixteenth off each edge.

Start with a square crop. If your bed won't fit, choose Freeform. The editor shows the overlapping squares PrintGuard will check. They overlap by at least 20% and the highest score counts for that frame.

Each extra square takes more processing time. For crops wider than 4:1, PrintGuard only checks the middle section. A square crop generally works best.

PrintGuard rotates the picture before cropping. Rotating it 90° keeps your crop and clips any part outside the frame.

Lower Detection rate to reduce CPU use on a shared server or Raspberry Pi. Both alert rules count frames, so a lower rate can delay an alert.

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

The chart keeps one reading per minute for 24 hours in memory. Restarting the hub clears the chart and the last 50 alert counts. The alerts tile then counts the snapshots on disk.

PrintGuard keeps up to 40 alert snapshots per print with the other [saved frames](feedback.md#whats-kept-on-your-hub). These survive a restart. Deleting a monitor removes its saved prints, including any waiting for review. You can also read the history and snapshots through the [REST API](api.md#rest-api).

## Reviewing a print

Open Review after a print to flag failures or [label a build plate photo](feedback.md#build-plate-photos). You can pick a photo from the recording or take one after removing the print. Click Send to share your selection with me for training. [Training frames](feedback.md) explains what goes with each picture and how to switch reviews off.

![The review page with a failed print's frames labelled good, failure and real failure beside the recording](assets/review.png)

## Choosing values

Start with the defaults. Check History after a normal print and use the scores to decide what to change.

| What you're seeing | What to tweak |
|---|---|
| False alarms on a clean print | Raise the threshold. If brief spikes still trigger alerts, try requiring more consecutive detections |
| A real failure caught too late | Lower the threshold or the consecutive frame count |
| A failure that barely raises the score | Crop the camera much tighter around the print bed, then check lighting with brightness and contrast |
| Score sitting high on an empty bed | Crop out distracting background clutter, cables or shiny hardware |
| Repeat alerts for the same failure | Raise the cooldown |
| High CPU usage on a shared machine | Lower the camera's detection rate |

If alerts aren't showing up at all, see [Troubleshooting](troubleshooting.md#detection-and-alerts).
