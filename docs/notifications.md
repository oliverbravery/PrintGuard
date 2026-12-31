<div align="center">

# Notifications

[Docs](README.md) · [Printers](printers.md) · [Cameras](cameras.md) · [Monitoring](monitoring.md) · **Notifications** · [Training frames](feedback.md) · [Hardware](hardware.md) · [Deployment](deployment.md) · [API & MCP](api.md) · [Plugins](plugins.md) · [Writing plugins](plugin-development.md) · [Architecture](architecture.md) · [Troubleshooting](troubleshooting.md)

</div>

PrintGuard can send a snapshot when it spots a failure and warn you if it loses the camera or printer. Choose where to send notifications once, then switch them on for the monitors you want to hear from.

- [Set up a channel](#set-up-a-channel)
- [Checking an alert](#checking-an-alert)
- [Channels](#channels)
- [What gets sent](#what-gets-sent)
- [Faults and the grace period](#faults-and-the-grace-period)

## Set up a channel

1. Open Alerts in Settings.
2. Switch on a channel and fill in its details. Each form links to the service's setup guide.
3. Click Send test alert. PrintGuard uses the values in the form and sends a blank image in place of a snapshot.
4. Click Save channels.
5. Open your monitor's Configure tab and turn on Push notifications.

Each monitor sends to all enabled channels. With notifications off you'll still see alerts on the dashboard.

Saved keys, tokens, topic URLs and webhooks appear blank. Leave a field blank to keep its value, type a replacement or click Clear and save to remove it. A test uses the saved value unless you enter a new one. If you change the server address, enter the key again.

## Checking an alert

If your build plate keeps setting off false alarms, you can ask a second model to check the picture. Install a [verification plugin](plugins.md#checking-defect-alerts) and select it under Alert checks in the monitor's Configure tab. You can see the last result there too.

| Option | What happens |
|---|---|
| Verify alerts | PrintGuard waits before pausing or cancelling your print or sending a notification. If the model dismisses the alert, your print carries on and PrintGuard skips the notification |
| Identify failures | Adds a suspected cause to the snapshot in History and publishes it over [MQTT](api.md#home-assistant). This can send pictures even with notifications off |
| Both | One request checks the alert and asks what went wrong |

A second model can miss a real failure. If you use Identify failures on its own, PrintGuard doesn't wait for a diagnosis before acting. An alert-only notification waits for the result so it can include the suspected cause, even if the model thinks the print looks fine.

Dismissed alerts still appear on the dashboard and in History. MQTT and other plugins also receive them, so a plugin can still send its own notification. On monitors set to pause or cancel, these updates come after the check. Fault warnings and [pauses for a lost camera](#faults-and-the-grace-period) never wait.

### How long a check takes

If you use a 3.3 model and ask PrintGuard to pause or cancel, it first waits for [a second frame](monitoring.md#how-a-defect-becomes-an-alert). A plugin can't turn an unconfirmed alert into a pause or cancellation.

Your print keeps running while the plugin checks the picture. The default wait for the plugin is 20 seconds. Adjust Wait up to between 10 and 60 seconds if your model needs more or less time. The change applies to the next check. The hub runs two checks at once and counts time spent waiting for a slot.

If the model's unsure, the picture is missing or the check fails or times out, PrintGuard goes ahead as usual. Changing verifier during a check also lets the alert through. On shutdown the hub allows five seconds for a pending alert to go ahead unchecked.

### If the print changes

PrintGuard drops a pending pause or cancellation if the print stops, another one starts or you switch off detection. The notification tells you the printer was left alone.

After waiting for another frame or a plugin, PrintGuard reads the printer's status again. If it still can't reach the printer after retrying, you get a failed action alert. PrintGuard won't send the command.

Some slicers start counting layers from one for each object on the plate. If the layer number goes backwards, PrintGuard treats it as a new print only if progress also drops or reads zero. This works even if you're printing the same file again.

- Changing the monitor's camera or printer also stops a pending pause or cancellation.
- Changing Pause to Cancel during a check still only allows a pause for that alert.
- Turning off notifications or removing the monitor drops a pending notification.

If you change the camera, its address, the printer or its connection details (even just the API key), PrintGuard switches off the verifier and warns you. Select it again in Configure. Until then, PrintGuard can pause or cancel a print without a second opinion.

### Repeat alerts

Each monitor checks one alert at a time. Repeat detections on the same print share the result. A new print gets its own check.

Checks on the same print start at least 30 seconds apart. A monitor set to pause or cancel waits out those 30 seconds. On an alert-only monitor, a dismissal leaves the next notification available. If the monitor triggers again within 30 seconds, that notification can go out unchecked.

## Channels

| Channel | What you need | Notes |
|---|---|---|
| [ntfy](https://ntfy.sh) | A topic URL on ntfy.sh or your own server | No account required. Pick a hard-to-guess topic name, or protect it with an access token. Anyone who knows an open topic URL can read it, so PrintGuard treats the URL like a password and hides it from the UI, bug reports and API. Defect alerts and fault warnings go at urgent priority; recoveries and plugin notices go at normal priority. Self-hosted ntfy servers need [attachments](https://docs.ntfy.sh/config/#attachments) enabled (`attachment-cache-dir` and `base-url`) to receive snapshots |
| [Pushover](https://pushover.net) | An app token from [pushover.net/apps/build](https://pushover.net/apps/build) and your user key | One-off app purchase per platform. Defaults to High priority so alerts cut through device quiet hours; recoveries and plugin notices cap at Normal |
| [Telegram](https://telegram.org) | A bot token from `@BotFather` and your chat ID | You can also set a topic ID (the last number in a link to the topic) to post into a specific topic in a forum group. Recoveries and plugin notices are sent silently |
| [Discord](https://discord.com) | A webhook URL from Webhooks under Integrations in Server Settings | Recoveries and plugin notices are sent silently. Mentions are disabled on all alerts, so naming a monitor `@everyone` won't ping your server |
| Desktop notification | Nothing to configure | Desktop app only. Shows a native OS notification on the machine running the app, even when the window is closed. macOS prompts for notification permission the first time; if notifications are disabled for PrintGuard in system settings, sending fails with an error. Recoveries look the same as other notifications |

[Home Assistant](api.md#home-assistant) can receive alerts and snapshots over MQTT. For regular updates during a print, install [Progress reports](../plugins/progress-reports).

## What gets sent

| Notice | Trigger | What's inside |
|---|---|---|
| Defect alert | The monitor's [alert rule](monitoring.md#how-a-defect-becomes-an-alert) is met | Snapshot, risk score and whether PrintGuard paused, cancelled or left the print running. You'll see if the printer action failed |
| Fault warning | A camera disconnects or freezes, a watching monitor has no camera, or a printer stops responding while being watched | Which component failed and whether monitoring stopped or auto-pause is unavailable |
| Recovery | A faulted camera or printer stays healthy again | Sent quietly on channels that support quiet notices (see [Channels](#channels)) |
| Plugin notice | Sent by a [plugin](plugins.md) with `alert:send` permission | The plugin's title and message, no snapshot, sent quietly like a recovery |

If the monitor is set to Alert only, the notification says the print is still running. For a pause or cancellation, PrintGuard makes up to three attempts over 45 seconds. Elegoo printers get up to 135 seconds because a Centauri Carbon 2 finishes its current move before replying.

If the print has finished or the printer is already paused when asked to pause, PrintGuard counts the action as done. Stopping detection or choosing a less disruptive action also applies to pending retries. If the command fails, the notification names the last command PrintGuard tried, even if you've since switched to Alert only.

A monitor's [cooldown](monitoring.md#monitor-settings) delays repeat alerts and printer actions. Notifications with the same outcome are at least 30 seconds apart. A successful pause can still trigger a notification straight after a failed one.

PrintGuard shortens long messages to fit each service.

| Service | Limit |
|---|---|
| Pushover | 250 characters for the title and 1,024 for the message |
| Telegram | 1,024 characters with a photo or 4,096 without |
| Discord | 2,000 characters |
| ntfy | 250 characters for the title and 4,096 bytes for the message |

PrintGuard contacts all channels at once and gives each 30 seconds to reply. If delivery fails, you'll see an error on the dashboard. PrintGuard doesn't retry unless ntfy rejects the picture. In that case it sends a text alert and reports the missing image.

Use the full topic or webhook URL, including `http://` or `https://`. If it redirects, PrintGuard shows you the address to use. A login page in place of the expected reply also counts as a failed delivery.

## Faults and the grace period

If your Wi-Fi camera drops out for a few seconds, you probably don't need a notification. Set the fault grace period in Alerts to choose how long PrintGuard waits before warning you.

| Rule | Value |
|---|---|
| Delay before the first warning | 2 minutes by default. Choose between 30 seconds and 15 minutes |
| When a feed counts as frozen | After 30 seconds with no newly scored frame (the grace period starts from that point) |
| Reminders | Every 30 minutes while the fault continues |
| How long a feed must stay healthy before sending a recovery | 1 minute initially, doubling after each relapse up to 15 minutes, then resetting to 1 minute after 15 clean minutes |

The grace period also applies to dashboard warnings. Until it expires, the camera's status shows it's offline. You can't turn the grace period off.

A monitor with **Pause if the camera drops out** switched on also pauses its printer when the warning goes out, and you get a second notice saying it was paused. If the camera went offline you get a recovery once it's been back for a minute, telling you the print can be resumed. A frozen feed can't be checked while the print is paused, so there's no notice for that one.

If a camera is offline for more than 10% of the last 10 minutes, PrintGuard sends one warning even if each dropout was shorter than the grace period. It shows how much time you lost and sends a recovery notice when the feed settles. Check the camera's Wi-Fi signal and power supply.

If alerts aren't turning up or are firing too often, check [Troubleshooting](troubleshooting.md#detection-and-alerts).
