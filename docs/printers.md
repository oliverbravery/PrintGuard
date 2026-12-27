<div align="center">

# Printers

[Docs](README.md) · **Printers** · [Cameras](cameras.md) · [Monitoring](monitoring.md) · [Notifications](notifications.md) · [Training frames](feedback.md) · [Hardware](hardware.md) · [Deployment](deployment.md) · [API & MCP](api.md) · [Plugins](plugins.md) · [Writing plugins](plugin-development.md) · [Architecture](architecture.md) · [Troubleshooting](troubleshooting.md)

</div>

Link a printer if you want PrintGuard to start watching when a print starts or pause a failing print. You can still [get alerts](notifications.md) with just a camera.

- [How the pieces fit](#how-the-pieces-fit)
- [Register a printer](#register-a-printer)
- [Preparing a print](#preparing-a-print)
- [Supported print services](#supported-print-services)
- [Sending prints](#sending-prints)
- [Layer previews for plugins](#layer-previews-for-plugins)
- [Temperatures and preheat](#temperatures-and-preheat)
- [Networking caveats](#networking-caveats)

## How the pieces fit

Add each printer and [camera](cameras.md) once. If you have two cameras pointing at the same printer, create a monitor for each angle and link both to that printer.

```mermaid
flowchart LR
    cam["Camera<br/>a video source"] --> mon
    prn["Printer<br/>a print service connection"] -.-> mon
    mon["Monitor<br/>thresholds + defect response"] --> act["Alert · Pause · Cancel"]
    prn -. "when to watch" .-> mon
```

The dotted lines are optional. Each [monitor](monitoring.md) has its own threshold and action.

## Register a printer

1. Open Printers, click + Add and choose your print service.
2. Enter the connection details for your printer. The optional Printer model field, for example `Prusa MK4`, labels frames you [share for training](feedback.md).
3. Click Test connection. Check the address and credentials if you see a login page, redirect or error.
4. Save the printer and select it in your monitor's Configure tab. Choose Alert only, Pause or Cancel in Tune.

Saved passwords, keys and access codes appear blank. Test connection uses the saved values. Type a replacement or click Clear and save to remove one. If you change the address, enter the full URL and credentials again. PrintGuard hides logins in saved URLs.

Each linked monitor shows the job name, progress, temperatures and status the printer reports. With Auto-detect on, PrintGuard waits while the printer is [preparing](#preparing-a-print), idle, paused or in an error state. If the printer disconnects mid-print, [detection keeps running](monitoring.md#when-a-monitor-watches).

## Preparing a print

While the printer heats up, homes and levels the bed, there's usually nothing to watch. If the printer reports this stage, you'll see `preparing` at 0%. Auto-detect waits for printing to begin. Click Start detection to watch sooner.

| Service | Preparing until |
|---|---|
| Klipper (Moonraker), and Elegoo on Moonraker | The file reaches its first layer, or the first extrusion if the slicer didn't mark one |
| Bambu Lab | The file has downloaded and the start code has finished, or a minute in if the start code doesn't report its steps |
| Ultimaker | The printer leaves `pre_print` |
| Creality | Its self-test or calibration has finished. Prints sent from PrintGuard skip the self-test, so they read as printing from the start |
| FlashForge | Heating reads as unknown, so a monitor stays on standby until printing starts |
| Prusa (PrusaLink), OctoPrint, Elegoo Centauri Carbon | Can't tell, so the start code is watched |

Klipper finds the first layer from the line PrusaSlicer, SuperSlicer, OrcaSlicer, Bambu Studio, Cura, ideaMaker and Simplify3D write before it, reading up to 256 KB of the file once a print.

## Supported print services

| Service | Authentication | [Exposes a camera](cameras.md#printer-cameras) |
|---|---|---|
| [OctoPrint](https://octoprint.org) | Application key from Application Keys in OctoPrint's settings | Yes, its webcam stream |
| [Klipper (Moonraker)](https://moonraker.readthedocs.io) | None on a trusted LAN. Otherwise add your hub's IP to `trusted_clients` under `[authorization]` in `moonraker.conf`, or enter an API key | Yes, its configured webcams |
| [Creality](https://github.com/CrealityOfficial/CrealityPrint/tree/v7.3.0/resources/web/deviceMgr) | None (keep it on a trusted LAN) | MJPEG stream on port 8080 on models that serve one |
| [Elegoo](https://github.com/ELEGOO-3D/elegoo-link) | Access code on Centauri Carbon 2, or optional Moonraker API key | Centauri chamber camera, or Moonraker webcams |
| [FlashForge](https://github.com/Parallel-7/flashforge-api-docs/wiki/HTTP-REST-API) | Serial number and check code, with LAN-only mode on | MJPEG stream on port 8080 when a camera is fitted |
| [Prusa (PrusaLink)](https://help.prusa3d.com/guide/wi-fi-and-prusa-connect-link-setup-core-one-mk4-s-mk3-9-mk3-5-xl-mini_413293) | HTTP Digest (username `maker` by default) | No local stream |
| [Bambu Lab](https://github.com/Doridian/OpenBambuAPI) | LAN access code and serial number | Chamber camera |
| [Ultimaker](https://github.com/Ultimaker/Cura/tree/main/plugins/UM3NetworkPrinting) | None (keep it on a trusted LAN) | Yes, its MJPEG stream on port 8080 |

<details>
<summary><b>Bambu Lab</b>: LAN Only Mode and Developer Mode</summary>

PrintGuard connects to Bambu Lab printers over MQTT with TLS on your local network.

1. On the printer screen, turn on **LAN Only Mode**, then turn on Developer Mode under Network in Settings. Developer Mode is required for PrintGuard to pause, cancel, set heater temperatures or start prints.
2. Copy the access code from that screen and check the serial number under Device in Settings.
3. Add the printer in PrintGuard with its IP address, serial number and access code.

PrintGuard registers the chamber camera automatically: RTSPS on port `322` for X1 and H2 series printers, or Bambu's proprietary port `6000` stream for A1 and P1 series. The setup form also links straight to Bambu's [Enable LAN Mode](https://wiki.bambulab.com/en/knowledge-sharing/enable-lan-mode) guide.

Because Bambu printers use self-signed certificates, PrintGuard skips certificate verification for them. Your access code is only ever sent to the IP you registered, so keep the printer on a trusted LAN.

PrintGuard maintains a single persistent connection and listens to pushed reports. If nothing arrives for a minute, it reconnects and marks the printer offline until reports resume. With Developer Mode disabled, status updates still come through, though pause, cancel, preheat and print start commands are rejected by the printer and reported as failed.

</details>

<details>
<summary><b>Creality</b>: K1, K2, Ender-3 V3, Hi and CR-10 SE on stock firmware</summary>

Stock firmware on the K1, K2, Ender-3 V3, Hi series and CR-10 SE exposes the same local WebSocket that Creality Print uses. Add the printer by IP or hostname. PrintGuard connects on port `9999` for status/control and port `80` for uploading prints. There is no password, so keep the printer on a trusted network. If your printer is rooted and running Moonraker, add it as **Klipper (Moonraker)** instead.

PrintGuard holds one persistent WebSocket connection and reconnects if the printer stays silent for 20 seconds. Because the firmware doesn't send direct command acknowledgements, PrintGuard confirms a pause, resume, cancel or heater change by waiting up to 10 seconds for the printer's pushed state to reflect it. While the printer is pausing, stopping, resuming or starting a print, its state shows as unknown and monitors keep their current watching state.

K1 printers on firmware older than 1.3.5.22, plus K1 SE and Ender-3 V3 printers with Creality's camera fitted, serve an MJPEG stream on port `8080` which PrintGuard registers automatically. The K2, Hi and newer K1 firmware use custom WebRTC signalling instead; put [go2rtc](https://github.com/AlexxIT/go2rtc) in front of the camera and add it as a [stream URL](cameras.md#stream-urls).

</details>

<details>
<summary><b>Elegoo</b>: Centauri Carbon and Neptune / OrangeStorm</summary>

Pick the family that matches your machine:

**Centauri Carbon 1 / 2** covers both the Centauri Carbon and Centauri Carbon 2. PrintGuard automatically detects which local protocol the printer speaks and registers its chamber camera.

- **Carbon 2**: turn on **LAN Only Mode** in network settings and enter the access code shown on the screen.
- **Original Carbon**: the IP address alone is enough.

While a Carbon 2 is booting, loading/unloading filament, levelling or calibrating outside a print, its state reads as unknown and monitors stay as they were.

**Neptune 4 / OrangeStorm Giga** covers the Neptune 4 Pro, Plus and Max, OrangeStorm Giga and other Moonraker-based Elegoo printers. PrintGuard connects to stock Moonraker on port `7125`, supports an optional API key and pulls in any webcams listed in Moonraker.

Everything stays on your local network; Elegoo's cloud is never used.

</details>

<details>
<summary><b>FlashForge</b>: Adventurer 5M, 5M Pro and AD5X on stock firmware</summary>

PrintGuard reads and controls the Adventurer 5M, 5M Pro and AD5X over the local HTTP API their stock firmware serves on port `8898`.

1. On the printer's network screen, turn on **LAN-only mode**. Some firmware only opens the API after a restart.
2. Note the **serial number** and **Check Code** on the same screen. Some firmware calls it the Verify Code.
3. Add the printer in PrintGuard with its IP address, serial number and check code.

The printer answers every command the same way, so PrintGuard confirms a pause, resume, cancel or heater change by waiting up to 10 seconds for the printer's state to show it. While the printer is heating, pausing, cancelling or busy, its state shows as unknown and monitors keep their current watching state.

The 5M Pro has a camera built in, and the 5M and AD5X take one as an accessory. PrintGuard registers its MJPEG stream on port `8080` once the printer reports it.

After a print finishes or is cancelled, the printer waits for you to clear the plate on its screen and refuses a new print until you do. Prints start without levelling first.

If your printer runs Moonraker through Forge-X or ZMod, add it as **Klipper (Moonraker)** instead.

The integration is experimental until it has been tried on these printers.

</details>

<details>
<summary><b>Prusa</b>: PrusaLink (not PrusaConnect)</summary>

Prusa printers connect through **PrusaLink**, the local API built into the MK4, MK4S, MK3.9, MK3.5, MINI, XL and CORE One (or running on a Raspberry Pi wired to an MK3 or MK2.5), using HTTP Digest auth.

1. Open Network in the printer's Settings and turn on PrusaLink.
2. Add the printer with its URL and password. On stock printer firmware the username is `maker`; if you set up PrusaLink on a Raspberry Pi with a custom username, enter that under **Username**.

PrusaLink's `ERROR` maps to error, while `ATTENTION` and `BUSY` map to unknown. Buddy firmware sometimes displays a warning (`ATTENTION` or paused) while a job keeps running, so PrintGuard holds onto its last known state while one is shown. When no job is active, PrintGuard reads the printer's own state (or unknown if none is reported).

PrintGuard talks directly to PrusaLink. Its camera feature sends stills to PrusaConnect, so you'll need to add a separate [camera stream](cameras.md#stream-urls).

</details>

<details>
<summary><b>Ultimaker</b>: local Cura network printing API</summary>

Supports the Ultimaker 3, 3 Extended, S3, S5, S7 and Factor 4 via the same local API Cura uses. There is no authentication on read/print endpoints, so keep the printer on a trusted network.

1. On the printer's touchscreen, open Network in Preferences to find its IP address.
2. Register each printer with its address, e.g. `http://192.168.1.60`.

A finished or aborted job waiting for you to confirm the bed is clear reports as idle. While booting, running maintenance or paused waiting for user input mid-print, its state reads as unknown and monitors stay as they were.

</details>

## Sending prints

Drop a sliced file onto the Prints page or click browse. PrintGuard stores the file on your hub.

![The print library: three sliced files with their slicer, print time and filament, with the printers each is tagged for](assets/prints.png)

Before uploading, you can rename the file, tag it for particular printers and adjust the first layer temperatures. Open a saved file to step through the toolpath one layer at a time.

![A sliced vase in the 3D viewer with a layer slider, its print time, filament and temperatures](assets/print-viewer.png)

### Changing the first layer temperatures

If you raise the first layer nozzle temperature by 5°C, PrintGuard also adds 5°C to later print temperatures for that filament. The same applies to the bed. Probing and wiping temperatures in the start G-code stay as sliced when temperature metadata is available.

- With several filaments, only the first layer filament's temperatures change.
- Without slicer temperature metadata, the adjustment applies to every non-zero setpoint for that heater.
- The limits are 350°C for the nozzle and 150°C for the bed. PrintGuard rejects a change that would turn a heater off on a later layer. For example, if the bed drops from 60°C to 55°C, the first layer must stay at 6°C or above.
- Binary `.bgcode` files and numbered lines with checksums such as `N5 M104 S215*33` keep their original temperatures.

### Choosing a printer

Untagged files can go to any compatible printer. Tag a file to restrict it to the printers you sliced it for. If you remove its last tagged printer, choose another before starting it. PrintGuard checks the tags again after checking the printer is idle. Removing the printer or file, changing the connection or excluding the printer stops a pending upload.

Click Print to check the build plate before you click Start print. PrintGuard uses the monitor's camera or the printer's own webcam if there's no monitor. Prints started through the REST API or MCP skip this camera check.

| Service | Accepted formats | How it starts |
|---|---|---|
| OctoPrint | `.gcode`, `.gco`, `.g` | Uploads to local storage, selects and starts |
| Klipper (Moonraker) | `.gcode`, `.gco`, `.g` | Uploads to the gcodes root and starts |
| Creality | `.gcode` | Uploads over HTTP and starts once the printer lists it at full size |
| Elegoo | `.gcode` | Centauri Carbon: uploads to internal storage and starts. Neptune/OrangeStorm: via Moonraker |
| FlashForge | `.gcode` | Uploads over HTTP and starts straight away, without levelling first |
| Prusa (PrusaLink) | `.gcode`, `.bgcode` | Uploads as `text/x.gcode` to the first writable storage (USB stick or Pi local storage) and prints |
| Bambu Lab | `.3mf` sliced in Bambu Studio or OrcaSlicer | Uploads over FTPS and starts plate 1 via MQTT |

If a service accepts the upload but fails to start the job (or rejects it), PrintGuard reports the start as failed. Older OctoPrint versions (before 1.8.0) don't report whether printing started, so a successful upload counts as started. If Moonraker is configured to queue uploads, PrintGuard reports the file as queued.

If a proxy sends back a login page, PrintGuard reports the action as failed. This also applies to pause, cancel and preheat.

### File names and limits

PrintGuard replaces punctuation in the file name with `_` and limits the name before the extension to 60 characters. Rename the file first if needed. PrusaLink overwrites a file with the same name.

| File | Limit |
|---|---|
| All files | Up to 512 MB, including unpacked `.3mf` contents. Empty files and invalid slicer values such as a print time over a year are rejected |
| Text G-code | Files over 32 MB still print but have no 3D preview. Parsing can use around nine times the file size in memory |
| `.bgcode` | Must contain G-code and at most 16 MB of metadata and previews. The viewer uses the PrusaSlicer thumbnail. Compressed time and filament estimates may be blank |
| `.3mf` | Use a sliced archive with G-code for the plate. Only stored and deflate compression are supported |

PrintGuard keeps thumbnails, time and filament estimates and printer models from the slicer. If the file has no thumbnail, the browser can generate one from the 3D preview. This needs WebGL. Files uploaded through the REST API without a thumbnail show their extension.

### Starting a job

**Bambu Lab** printers need Developer Mode. PrintGuard uses the settings in the sliced `.3mf` with bed levelling on, flow and vibration calibration off and the external spool selected. It doesn't select the AMS. Check the bed after a failed or cancelled print. The printer can keep reporting the failure until the next job and PrintGuard shows it as idle.

**Ultimaker** queues `.gcode` files. If the printer is waiting for you to confirm the bed is clear, the next job starts once you confirm on its screen. Use `.gcode` files instead of `.ufp`.

Library files live under `prints/` inside your hub's data directory so they survive restarts and backups. On startup, PrintGuard cleans up orphaned generated files in `prints/` that aren't referenced by `state.json`, while keeping files for any print record that failed to parse (with a startup warning).

## Layer previews for plugins

A [verification plugin](plugins.md#checking-defect-alerts) can compare the camera picture with a top view of the sliced part. The preview shows the whole current layer in red and earlier layers in grey, even if the printer has only just started that layer. The hub draws it with the dashboard closed.

Start the print from Prints. PrintGuard uses the library file if the printer confirms the matching job within two minutes. Restarting the hub, losing the connection, changing the printer or deleting the file breaks the link. PrintGuard doesn't download the file from the printer.

- Bambu Lab reports the current layer over MQTT. PrintGuard uses the first sliced plate in the uploaded `.3mf`.
- Klipper and Elegoo on Moonraker need the slicer to send [SET_PRINT_STATS_INFO](https://www.klipper3d.org/G-Codes.html#set_print_stats_info). Set `TOTAL_LAYER` at the start of the print and `CURRENT_LAYER` at each layer change, starting at 1.

I use the layer markers in the file and skip the reference if the printer's layer number is missing or its reported total disagrees with the file. If the layer count goes backwards, I stop using the reference for the rest of that print. Print progress alone can't tell you which layer is printing.

Both the uploaded file and the unpacked toolpath must fit in 32 MiB. Binary `.bgcode` is unsupported. The hub indexes up to 20,000 layers in eight seconds. The drawing covers up to a million straight extrusion moves and is unavailable from the first extruding arc onwards. A separate permission lets a plugin read the current layer's G-code if it fits in 128 KiB, including any slicer comments and, on the last layer, the file's end code.

## Temperatures and preheat

Linked printers show their progress in the fleet list, and live nozzle and bed temperatures in the selected monitor's **Control** panel (alongside a progress bar and remaining time during a print). Open the **Preheat** tab to type custom targets (applied on Enter or blur) or tap one of the shared preheat presets. Click **Edit** to customise your presets, or **Heaters off** to cool everything down.

| Service | Reads temperatures | Sets targets |
|---|---|---|
| OctoPrint | Yes | Yes (tool0 and bed endpoints) |
| Klipper (Moonraker) | Yes (the toolhead in use) | Yes (`SET_HEATER_TEMPERATURE`, on the toolhead in use) |
| Creality | Yes | Yes (whole degrees) |
| Elegoo | Yes | Yes (both families) |
| FlashForge | Yes | Yes (whole degrees) |
| Prusa (PrusaLink) | Yes | No (PrusaLink has no heater-target endpoint) |
| Bambu Lab | Yes | Yes (`M104` / `M140` commands, same as Bambu Studio) |
| Ultimaker | Yes (first nozzle) | No (requires screen-approved API credentials) |

Targets above 350°C (nozzle) or 150°C (bed) or non-numeric values are rejected by the engine; the UI clamps inputs and presets to those caps, and your printer's firmware still enforces its own safety limits on top. Temperatures poll every ~5 seconds alongside printer status, independently per printer so one offline machine never slows the others down.

## How a print ended

Each print's [review](feedback.md) keeps how it ended, as far as the printer says, and the API and plugins see it as `outcome` on the printer's state. A printer that reports an error always reads as having ended in error.

| Service | What it can say |
|---|---|
| Klipper (Moonraker), and Elegoo on Moonraker | Finished or cancelled |
| Prusa (PrusaLink) | Finished, or stopped (read as cancelled) |
| Creality | Finished, failed (read as an error) or aborted (read as cancelled) |
| Elegoo Centauri | Complete, or stopped (read as cancelled) |
| FlashForge | Finished or cancelled |
| Bambu Lab | Finished, or cancelled when a failed job carries the cancellation code (HMS 0300-400C) |
| OctoPrint, Ultimaker | Only an error |

## Networking caveats

Use an address the hub can reach. The hub connects to the printer, so the dashboard can use HTTPS even when the printer uses HTTP.

Always include `http://` or `https://` in printer URLs; bare hostnames like `192.168.1.50:5000` are rejected.

Use the printer's final address. PrintGuard won't forward keys or commands through a redirect. If the address redirects, Test connection and live actions show the URL to use.

### Where a printer's webcam is read from

OctoPrint and Moonraker normally report relative webcam paths like `/webcam/?action=stream`, which their web UIs resolve against the address you loaded them from. PrintGuard follows the same convention using the address you registered:

| Registered address | Where PrintGuard looks for the webcam |
|---|---|
| Moonraker port (`7125` to `7199`, e.g. `http://pi.lan:7126`) | Same host on port 80 (`http://pi.lan/webcam2/?action=stream`) |
| OctoPrint default port (`http://octopi.local:5000`) | Same host on port 80 (`http://octopi.local/webcam/?action=stream`) |
| Any other port (e.g. reverse proxy on `http://nas.lan:8080`) | That same port (`http://nas.lan:8080/webcam/?action=stream`) |
| No explicit port | The exact registered address |

If you run OctoPrint in Docker mapped as `5000:80`, PrintGuard can't tell it apart from a bare port-5000 OctoPrint install, so it checks port 80 for the webcam. Either publish it on a different port or configure an absolute webcam URL inside OctoPrint (PrintGuard uses absolute URLs as given). If a webcam URL points to loopback (`127.0.0.1`), PrintGuard substitutes the printer's registered host IP, so the webcam server needs to bind to the network rather than loopback only. Existing working cameras aren't overwritten by refreshes or updates.

For Moonraker webcams configured as MediaMTX or go2rtc WebRTC streams, PrintGuard pulls from their WHEP endpoint. For `camera-streamer` (which doesn't expose WHEP), PrintGuard looks for its MJPEG stream beside the snapshot or WebRTC path. Janus (without an MJPEG/snapshot fallback), iframe and jMuxer webcams aren't auto-registered; add their RTSP or MJPEG feed manually as a [stream URL](cameras.md#stream-urls).

### Running in Docker

Inside Docker, `localhost` refers to the container itself, not your host machine, so `http://localhost:5000` will fail with *all connection attempts failed*. Use `http://host.docker.internal:5000` instead (already mapped in the shipped [`docker-compose.yaml`](../docker-compose.yaml)). On Linux hosts, make sure the print service listens on `0.0.0.0` rather than `127.0.0.1`.

### The desktop app

The desktop app runs directly on your computer rather than inside a container, so `http://localhost:5000` works for services on the same machine, and other printers just use their LAN IP or hostname.

Check [Troubleshooting](troubleshooting.md) if a printer still won't connect.
