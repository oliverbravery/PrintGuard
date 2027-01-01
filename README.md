<div align="center">

# PrintGuard

Spot failed 3D prints on your own hardware and get a snapshot when something goes wrong.

[![Latest release](https://img.shields.io/github/v/release/oliverbravery/PrintGuard?style=flat&color=ff4d00&label=release)](https://github.com/oliverbravery/PrintGuard/releases/latest)
[![GitHub stars](https://img.shields.io/github/stars/oliverbravery/PrintGuard?style=flat&color=ff4d00)](https://github.com/oliverbravery/PrintGuard)
[![Licence](https://img.shields.io/badge/licence-GPL--2.0-2ea44f)](LICENSE.md)
[![Container](https://img.shields.io/badge/ghcr.io-oliverbravery%2Fprintguard-2496ed?logo=docker&logoColor=white)](https://github.com/oliverbravery/PrintGuard/pkgs/container/printguard)
[![Sponsor](https://img.shields.io/github/sponsors/oliverbravery?style=flat&color=ff4d00&label=sponsors)](https://github.com/sponsors/oliverbravery)

[Quick start](#quick-start) · [Features](#what-it-does) · [Documentation](#documentation) · [Troubleshooting](docs/troubleshooting.md) · [Contributing](CONTRIBUTING.md) · [Sponsor](#sponsor)

</div>

I built **PrintGuard** because my prints kept coming loose from the bed and I wanted something that could watch them for me on a Raspberry Pi. It started as my [university dissertation](https://github.com/oliverbravery/Edge-FDM-Fault-Detection/blob/main/dissertation.pdf).

All you need is a camera and a computer running PrintGuard. If you link your printer, PrintGuard can also pause or cancel a failing print. Detection runs locally without a subscription.

On the same [saved prints](docs/hardware.md#how-i-tested-them), Standard 3.3 caught 39.6% more failures than Standard 3.2 and flagged 42.1% fewer good prints.

| | Light | Standard | Heavy |
|---|---:|---:|---:|
| Failures caught | 50.5% | 72.0% | 79.6% |
| Good prints flagged | 3.7% | 2.6% | 3.0% |
| Checks per second on my Raspberry Pi 5 | 36.6 | 14.4 | 1.6 |

I'd start with Standard. Heavy caught more failures, but one frame took 2.3 seconds on my Pi. I measured speed separately with test images. [Benchmark your hub](docs/hardware.md#benchmarking-your-hub) to see how many frames a second it can check with each model.

Built with DINOv3. The hub downloads [the models you choose](docs/hardware.md#detection-models) from GitHub Releases. Once installed, they work offline.

![PrintGuard dashboard: three cameras at a glance, one print mid-failure and auto-paused](docs/assets/dashboard.png)

## What it does

- Watches as many cameras as your hardware can keep up with.
- Sends a snapshot when it spots a failure such as spaghetti or a part coming loose.
- Warns you if a camera freezes or a printer stops responding.
- Lets you choose how sensitive each monitor is and what to do if a print fails.
- Shows print progress and temperatures on your phone or computer.
- Lets you preview sliced files and start prints from the dashboard.
- Works with [Home Assistant](#home-assistant) and [JavaScript plugins](#plugins).

Pictures can leave your network through alert channels, MQTT or plugins you give camera and network access to. You can also [share frames after a print](docs/feedback.md) to help me train the models.

## Quick start

The desktop app and Docker container both run the PrintGuard server, which I call the hub. You can close the dashboard and leave the hub watching your prints.

### Desktop app for macOS and Windows

Install the desktop app on the computer you want to leave running. It stays in the menu bar on macOS (Apple silicon) or the system tray on Windows. To open the dashboard on your phone, go to `http://<computer>:8000` on the same network.

<div align="center">

[![Download for macOS](https://img.shields.io/badge/Download-macOS-000000?style=for-the-badge&logo=apple&logoColor=white)](https://github.com/oliverbravery/PrintGuard/releases/latest/download/PrintGuard-macos-arm64.dmg)
&nbsp;
[![Download for Windows](https://img.shields.io/badge/Download-Windows-0078D6?style=for-the-badge&logo=windows&logoColor=white)](https://github.com/oliverbravery/PrintGuard/releases/latest/download/PrintGuard-windows-x64-Setup.exe)

</div>

Turn on Start at login in the tray menu to start PrintGuard automatically. The app asks before restarting to [install an update](docs/deployment.md#desktop-updates). If you don't answer within an hour, it waits for monitoring, benchmarks and model downloads to finish.

> [!NOTE]
> The macOS app is signed and notarised. Windows SmartScreen may warn you about an unsigned build. There's also a portable `PrintGuard-windows-x64.zip` on the [releases page](https://github.com/oliverbravery/PrintGuard/releases/latest). On Linux, use [Docker](#docker-for-an-always-on-server-or-nas).

### Docker for an always-on server or NAS

Run this on the machine that will watch your printers. The image includes MediaMTX for video streaming.

```bash
docker run -d --name printguard --restart unless-stopped \
  -p 8000:8000 -p 8554:8554 \
  --add-host host.docker.internal:host-gateway \
  -v printguard:/data \
  ghcr.io/oliverbravery/printguard
```

Open `http://<host>:8000` in your browser. Replace `<host>` with the name or IP address of that machine.

| Platform | How |
|---|---|
| Unraid | Search for **PrintGuard** in Community Applications (or import the [template](templates/printguard.xml)) and install straight from the UI |
| Docker Compose | `curl -fsSLO https://raw.githubusercontent.com/oliverbravery/PrintGuard/main/docker-compose.yaml && docker compose up -d` |
| Anything else | Use the `docker run` command above. Multi-arch images are built for `amd64` and `arm64`, including Raspberry Pi 4 and 5 |

For GPU image tags, extra ports for push streams or passing through a USB webcam, see [hardware](docs/hardware.md), [deployment](docs/deployment.md) and [cameras](docs/cameras.md).

> [!WARNING]
> PrintGuard does not have built-in user logins, so never port-forward it directly to the internet. If you want remote access, see [exposing a hub safely](#exposing-a-hub-safely).

### First five minutes

1. Download Standard and click Use Standard, or [benchmark your hub](docs/hardware.md#benchmarking-your-hub) and click Use recommendation. If you skipped setup, open Detection in Settings.
2. Open Cameras and add a camera. If your printer provides a webcam, add the printer first and check Printer cams.
3. Crop the feed around the build plate. Leave a little space around the edges.
4. Add a monitor and choose the camera. You can start watching with just the camera.
5. To pause or cancel a failed print, link the printer in Configure and choose the action in Tune.
6. To get notifications, set up a channel under Alerts in Settings. Turn on Push notifications in the monitor's Configure tab.

## Printers and cameras

PrintGuard connects to your printer over your local network. If the printer exposes a webcam, PrintGuard adds it for you.

| | Supported |
|---|---|
| Print services | OctoPrint, Klipper (Moonraker), Creality, Elegoo, FlashForge, Prusa (PrusaLink), Bambu Lab, Ultimaker |
| Cameras | Printer webcams, USB webcams plugged into the hub, RTSP, RTMP, HTTP/MJPEG, WHEP and your phone or laptop camera |
| Alerts | ntfy, Pushover, Telegram, Discord and native desktop notifications (in the desktop app) |

See how to [connect your printer](docs/printers.md), [add a camera](docs/cameras.md) or [set up alerts](docs/notifications.md).

## Tune every monitor

Open Tune on your monitor to choose what happens if a print fails. With the 3.3 models, one frame can trigger an alert. PrintGuard needs a second frame to confirm the failure before it pauses or cancels the print.

If you get a false alarm, check the snapshot and risk score in History. You can [lower the sensitivity](docs/monitoring.md#choosing-values) or [ask a second model to check](plugins/second-opinion).

![The selected monitor: its feed, live risk, temperatures, pause and cancel, with the Tune and Preheat panes beside them](docs/assets/printer-detail.png)

On the Cameras page you can [adjust the image](docs/monitoring.md#tuning-the-camera) or lower the detection rate to use less CPU time.

## Print library

Drop a sliced file onto the Prints page to preview it in your browser. You can step through the layers and check the time and filament estimates from your slicer. Before uploading, you can rename the file and adjust the first layer temperatures.

![A sliced vase in the 3D viewer with a layer slider, its print time, filament and temperatures](docs/assets/print-viewer.png)

Tag a file with the printers you sliced it for. You can then start it on any of those printers while it's idle. The dashboard shows the bed camera first if there's one available, so you can check the plate is clear. See [supported file types and printers](docs/printers.md#sending-prints).

## Home Assistant

Open Home Assistant in Settings and enter your MQTT broker details. Each monitor appears as a device with a risk score, defect sensor, snapshot and detection switch. If you link a printer, you can also follow its progress and control it from [Home Assistant](docs/api.md#home-assistant).

## MCP and the REST API

Use the [REST API](docs/api.md#rest-api) at `/api/v1` from your own scripts or connect an [MCP client](docs/api.md) to `https://<host>/mcp/`. Both can check a print, fetch a camera frame or start a job from the library.

Create a token in Settings. Use `read` to check status and view frames, `control` for printer actions or `manage` to change the configuration. The public `GET /api/health` endpoint reports readiness and version.

## Plugins

Open Plugins in Settings to install a plugin from the catalogue, a GitHub repository or a zip file. Check the [permissions](docs/plugins.md#permissions) before you enable it.

- [Picture in picture](plugins/picture-in-picture) keeps a camera feed above your other windows.
- [Alert sounds](plugins/alert-sounds) plays a sound in your browser when a monitor raises an alert.
- [Second opinion](plugins/second-opinion) uses a vision model to check for false alarms or suggest why a print failed.
- [Progress reports](plugins/progress-reports) sends regular updates through your alert channels.
- [Spotify](plugins/spotify) shows what's playing and lets you control playback.

![Picture in picture and Spotify running on the dashboard](docs/assets/plugins-live.png)

You can [write a plugin](docs/plugin-development.md) in JavaScript without a build step.

## Themes and layout

Choose System, Light, Dark or Glass in Settings or make your own colour scheme. PrintGuard saves your theme and layout on the hub so you'll see them on every device.

<table>
<tr>
<td width="50%"><img src="docs/assets/dashboard-light.png" alt="Light theme"></td>
<td width="50%"><img src="docs/assets/glass.png" alt="Glass theme over a plugin's cover art"></td>
</tr>
<tr>
<td align="center"><b>Light</b></td>
<td align="center"><b>Glass</b></td>
</tr>
</table>

Use the six dots above the monitor list to rearrange, pin or hide monitors. You can drag them or use the arrow buttons. On a phone, tap a monitor to open it.

![Layout mode: reorder, pin and hide monitors](docs/assets/customise.png)

Open the guide with the ? button in the top bar.

## Hardware acceleration

You can run PrintGuard on a Raspberry Pi without a separate GPU.

For Docker with an Intel or NVIDIA GPU, use the matching image.

```bash
ghcr.io/oliverbravery/printguard:latest-intel    # with --device /dev/dri
ghcr.io/oliverbravery/printguard:latest-nvidia   # with --gpus all
```

See [Hardware](docs/hardware.md) for driver requirements and how to choose a runtime.

## Exposing a hub safely

Anyone who can reach the dashboard can see your cameras and control your printers. I use Tailscale for remote access. The [deployment guide](docs/deployment.md) also covers Cloudflare Tunnel with Access and `oauth2-proxy`.

## Updates and support

If you're [updating from 3.2 or earlier](docs/monitoring.md#after-an-upgrade), check a model is running before your next print. You can still see your cameras without one, but PrintGuard won't spot failures.

PrintGuard checks GitHub for updates once a day. Click the version in the top bar to read the release notes. On a phone, open Updates in Settings.

If something goes wrong, check [Troubleshooting](docs/troubleshooting.md). Use the bug icon in the top bar to send me a report with redacted logs. You can download the same zip to read it first or attach it to a GitHub issue.

## Documentation

| Page | Covers |
|---|---|
| [Printers](docs/printers.md) | Connecting each printer service, sending prints, temperatures and preheating |
| [Cameras](docs/cameras.md) | Printer webcams, stream URLs, USB cameras and streaming from a browser |
| [Monitoring](docs/monitoring.md) | Thresholds, defect actions, cropping cameras and reading risk history |
| [Notifications](docs/notifications.md) | Alert channels, what gets sent and the fault grace period |
| [Training frames](docs/feedback.md) | Sharing labelled frames after a print, what gets sent and the daily limits |
| [Hardware](docs/hardware.md) | Detection models, Docker image variants, runtimes and GPU/NPU acceleration |
| [Deployment](docs/deployment.md) | Safe remote access, hardening, environment variables and backups |
| [API & MCP](docs/api.md) | REST API, MCP server, Home Assistant MQTT and scoped tokens |
| [Plugins](docs/plugins.md) | Installing plugins, permissions and the sandbox |
| [Writing plugins](docs/plugin-development.md) | The plugin API, both sandboxes and publishing to the catalogue |
| [Architecture](docs/architecture.md) | How the engine, protocol, platform contract, scheduler and watchdog fit together |
| [Troubleshooting](docs/troubleshooting.md) | Common symptoms, fixes and how to grab logs |
| [Changelog](CHANGELOG.md) | Release notes for every version |

## Contributing

[Contributing](CONTRIBUTING.md) covers running PrintGuard from source, testing changes and adding support for a printer or alert channel.

## Code signing policy

Free code signing provided by [SignPath.io](https://about.signpath.io), certificate by [SignPath Foundation](https://signpath.org). The Windows installer and app are built from this repository by the [release workflow](.github/workflows/release.yml), and I approve every signing request by hand.

- Committers and reviewers: [Oliver Bravery](https://github.com/oliverbravery)
- Approvers: [Oliver Bravery](https://github.com/oliverbravery)

You can turn off update checks and automatic downloads under Updates in Settings. PrintGuard also contacts services you configure for alerts, MQTT and plugins. You choose whether to send a bug report or share training frames.

## Sponsor

[GitHub Sponsors](https://github.com/sponsors/oliverbravery) helps me cover hosting and buy hardware to test printer integrations. PrintGuard is free to use and I won't put features behind a paywall.

## Licence

PrintGuard is [GPL-2.0-only](LICENSE.md). The same licence still applies to the Legacy weights in earlier releases.

Light and Standard from 3.0 to 3.2 keep their [AGPL-3.0-only licence and self-hosting exception](models/LICENSE.md#dual-licence). You can run them with PrintGuard on your own printers, including in a print farm. You can also [contact me about a commercial licence](models/LICENSE.md#commercial-licensing).

[Meta's licence](models/DINOv3-LICENSE.md) covers the DINOv3 encoders in all three 3.3 models. I offer the same choice of licences for [my own contributions](models/LICENSE.md#what-the-dual-licence-covers).
