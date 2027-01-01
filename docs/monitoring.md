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

I'd start with Standard on Balanced. If the toolhead sets off an alert every time it passes the same spot, try Quieter in Tune.

The 3.3 models check the whole picture after your [camera adjustments](#tuning-the-camera). If something looks wrong, a second model checks the same frame. PrintGuard also takes the previous two scores into account. One high score can trigger an alert.

To pause or cancel a print, PrintGuard needs to see the fault in another frame 2 to 20 seconds later. If checks are further apart, you can still get an alert but PrintGuard can't confirm the fault.

If the camera drops out before the second frame, PrintGuard needs two fresh frames. The same applies if you restart detection, resume a print or change the sensitivity.

Unconfirmed alerts appear in History. Their cooldown only silences other unconfirmed alerts.

[Second opinion](../plugins/second-opinion) can [check an alert](notifications.md#checking-an-alert) before PrintGuard sends a notification or acts on the printer. A [pause on camera loss](notifications.md#faults-and-the-grace-period) works separately.

After waiting for a frame or a verifier, PrintGuard checks the same print is still running. If the printer stops reporting the job name, PrintGuard tries again. If it still can't tell, it reports the failed action without sending the command. Printers that never report a job name still work.

### After an upgrade

If you're coming from 3.2 or earlier, your model came with the app or Docker image. PrintGuard remembers your choice and loads it at startup if you [copied the 3.2 files across](deployment.md#installing-models-offline). Otherwise, download and select a model under Detection in Settings before your next print.

I removed Legacy in 3.3. If you had it selected, your hub keeps your threshold, consecutive count and runtime for Light 3.2.

Open Detection in Settings to [benchmark your hub](hardware.md#benchmarking-your-hub) or choose Light or Standard 3.2 under Previous models. Each monitor saves its sensitivity for each 3.3 model and its threshold and alert rule for 3.2. Switching models clears the recent scores used for detection.

### Previous models

Standard 3.2 uses Two out of three by default. Once it has three scores, the latest and at least one other must reach your threshold. At 0.85, scores of 0.90, 0.20 and 0.88 pass. The same scores in the order 0.90, 0.88 and 0.20 don't.

Light 3.2 counts flagged frames in a row. To use this rule on Standard 3.2, switch off Two out of three in Tune.

With either rule, Standard 3.2 checks the whole view before raising an alert. That score must reach 0.75 or your threshold if it's lower. If it falls short, the original score stays in History and the cooldown doesn't start.

## Monitor settings

Select any monitor on the dashboard and open its **Tune** or **Configure** tab. Settings save automatically as you change them.

![The selected monitor: its feed, live risk, temperatures, pause and cancel, with the Tune and Preheat panes beside them](assets/printer-detail.png)

| Setting | Default | Range | What it does |
|---|---|---|---|
| **Camera** | Chosen at creation | Any registered camera, or none | The camera feed this monitor scores. With no camera linked, it won't watch |
| **Printer** | Chosen at creation | Any registered printer, or none | The printer to track and pause/cancel. Without one, the monitor only alerts |
| Sensitivity | Balanced on Light and Standard 3.3, More sensitive on Heavy | Quietest to Most sensitive | Lower it for fewer false alarms. Select Recommended to go back |
| Alert threshold | 0.85 on Standard 3.2, 0.75 on Light 3.2 | 0.05 to 0.95 | The lowest score that flags a frame |
| Two out of three | On for Standard 3.2 | On or off | Allow one gap. Turn it off to set a consecutive count |
| Consecutive detections to alert | 3 on the 3.2 models | 1 to 30 | Flagged frames in a row when Two out of three is off. A disconnect or frozen feed resets the count |
| **On sustained defect** | Alert only | | Choose between alerting only, pausing the print or cancelling the print. Without a linked printer, pause and cancel fall back to alert only |
| **Cooldown (seconds)** | 60 | 0 to 600 | Quiet period after an alert before the monitor can trigger again. At 0, the next flagged frame acts as soon as the previous action finishes. Cooldown resets when the print ends. If the printer refuses a pause or cancel, PrintGuard can try again after 30 seconds whatever the cooldown. It's at least 30 seconds if a [verifier](notifications.md#checking-an-alert) is asked before a pause or cancel, or the printer took one but kept printing |
| **Pause if the camera drops out** | Off | | Pauses the linked printer once the camera has been offline, frozen or unlinked for longer than the [fault grace period](notifications.md#faults-and-the-grace-period). The print stays paused until you resume it |
| **Alert checks** | Off | | Choose a [verification plugin](notifications.md#checking-an-alert) in Configure to check for false alarms or suggest what failed. You can also add a layer context plugin |
| **Push notifications** | Off | | Sends alerts and fault warnings from this monitor to your configured [alert channels](notifications.md) |

> [!IMPORTANT]
> New monitors show alerts on the dashboard. Turn on Push notifications for phone alerts. To stop a failing print, link your printer and set On sustained defect to Pause or Cancel.

From the monitor's **Control** and **Preheat** tabs you can start or stop detection, switch **Auto-detect** on or off when a printer is linked, pause, resume or cancel manually, and set [heater temperatures](printers.md#temperatures-and-preheat). Pause is available while printing or preparing, Resume while paused, and Cancel while printing, preparing or paused.

## When a monitor watches

Check a model is running under Detection in Settings. Without one you can still see the camera, but PrintGuard can't check the print.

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
| **Crop region** | Whole picture on 3.3, centre square on 3.2 | Freeform on 3.3, square or freeform on 3.2 | The area of the frame the model checks |
| **Brightness** | 1 | 0.25 to 2 | Brightens a dark enclosure or tones down harsh lighting |
| **Contrast** | 1 | 0.25 to 2 | Helps separate the print from a similarly coloured bed or background |
| **Sharpness** | 0 | 0 to 2 | Brings out fine strands on soft cameras. Note that the preview sharpens at display size, so it looks slightly stronger in the UI than in the frame sent to the model |
| **Detection rate** | 60 fps | 0.5 fps up to the camera's own rate (max 60; down to 0.1 via API) | Caps how many frames per second the model scores from this camera |

I crop around the bed with a little room on each side. The 3.3 models check the whole crop in one go.

The 3.2 models split wide crops into overlapping squares and keep the highest score. Each square takes extra time. Beyond 4:1 they only check the middle 4:1 strip.

PrintGuard rotates the picture before cropping. Rotating it 90° keeps your crop and clips any part outside the frame.

Lower Detection rate to reduce CPU use on a shared server or Raspberry Pi. Checking fewer frames can delay an alert.

## Risk history

The risk bar and graph follow the picture. If the video is a few seconds behind, you might get an alert before you see the fault.

If you see Tap to play or your browser can't report frame times, you see the latest score. In Safari the score can lag by up to a second if PrintGuard can't read the segment dates.

The graph shows the last 240 readings, about 48 seconds at five updates a second. Click **History** for the full record.

![A monitor's history page: stat tiles, the risk chart with a gap where it wasn't watching, two prints kept and three risky moments](assets/history.png)

| Section | Shows |
|---|---|
| Stat tiles | Average and peak score, percentage of frames above threshold, total frames scored, alerts fired and watch time |
| Risk per period | Risk score over the last 1 hour, 6 hours, 24 hours or all stored buckets |
| Prints | Finished prints kept from this monitor, with frame counts and review status (prints still running aren't shown yet) |
| Risky moments | Alert snapshots, including any where a second frame didn't confirm the fault |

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
| False alarms on a clean print | Lower Sensitivity one step. On a 3.2 model, raise the threshold |
| A real failure caught too late | Raise Sensitivity one step. On a 3.2 model, lower the threshold or consecutive count |
| A failure that barely raises the score | Crop the camera much tighter around the print bed, then check lighting with brightness and contrast |
| Score sitting high on an empty bed | Crop out distracting background clutter, cables or shiny hardware |
| Repeat alerts for the same failure | Raise the cooldown |
| High CPU usage on a shared machine | Lower the camera's detection rate |

If alerts aren't showing up at all, see [Troubleshooting](troubleshooting.md#detection-and-alerts).
