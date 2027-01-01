<div align="center">

# API and MCP

[Docs](README.md) · [Printers](printers.md) · [Cameras](cameras.md) · [Monitoring](monitoring.md) · [Notifications](notifications.md) · [Training frames](feedback.md) · [Hardware](hardware.md) · [Deployment](deployment.md) · **API & MCP** · [Plugins](plugins.md) · [Writing plugins](plugin-development.md) · [Architecture](architecture.md) · [Troubleshooting](troubleshooting.md)

</div>

Use the REST API for scripts, MCP for an AI client or MQTT to connect Home Assistant. They use the same PrintGuard engine as the dashboard.

- [Connection details](#connection-details)
- [Health and version](#health-and-version)
- [Authentication and scopes](#authentication-and-scopes)
- [REST API](#rest-api)
- [MCP server](#mcp-server)
- [Home Assistant](#home-assistant)
- [The resource model](#the-resource-model)
- [Reading detection state](#reading-detection-state)

## Connection details

```mermaid
flowchart LR
    agent["Agent<br/>Claude, IDE"] --> mcp["/mcp<br/>Streamable HTTP"]
    script["Script, curl"] --> rest["/api/v1<br/>REST"]
    ha["Home Assistant"] --> mqtt["MQTT bridge"]
    ui["Dashboard"] --> ws["/api/ws<br/>WebSocket"]
    probe["Uptime monitor"] --> health["/api/health"]

    mcp --> rest
    rest --> req["engine.request()"]
    mqtt --> req
    req --> handle["engine.handle()"]
    ws --> handle
    handle --> engine["Engine<br/>one command protocol"]
```

| Surface | Endpoint | Auth |
|---|---|---|
| MCP server | `/mcp` (Streamable HTTP) | Bearer token |
| REST API | `/api/v1` | Bearer token |
| Health probe | `/api/health` | None |
| Home Assistant | Your MQTT broker | Broker credentials |

MCP tools are generated automatically from the REST routes and call them in-process (the three image tools read the engine directly so they can return native image content).

## Health and version

`GET /api/health` is an unauthenticated readiness endpoint for Docker healthchecks and uptime monitors. Responses are never cached and include the running version:

```json
{"ok": true, "version": "X.Y.Z"}
```

It returns `200 OK` as soon as the engine has started. Camera, printer and alert health live behind the authenticated API and intentionally don't affect this check.

## Authentication and scopes

Create a token for each script or MCP client so you can limit its access or revoke it later. The dashboard doesn't require a token. [Protect the hub](deployment.md) before allowing remote access.

Each scope includes the one above it.

| Scope | What it allows |
|---|---|
| `read` | Read monitor, printer and camera status, grab live frames, view risk history and alert snapshots, read recent events, inspect the print library and classify an uploaded image |
| `control` | Pause, resume or cancel a print, start or stop detection, set temperatures and start prints from the library |
| `manage` | Add, edit or delete cameras, printers, monitors and files. Change settings, test connections and discover cameras |

Open API and MCP in Settings. Name the token, choose a scope and click Generate. Copy the token before closing the dialog. PrintGuard only shows it once. Send it in the `Authorization` header.

```http
Authorization: Bearer pg_Zr8...agent
```

| Token state | Behaviour |
|---|---|
| No tokens created (default) | Read endpoints stay open to whoever can reach the hub; `control` and `manage` stay locked |
| At least one token exists | Every API and MCP request requires a valid bearer token matching the endpoint's scope. MCP returns `401` before opening a session and hides tools outside the token's scope. `/api/v1/openapi.json` stays public since it contains only the API schema and none of your hub data |

> [!IMPORTANT]
> PrintGuard only stores a hash of each token alongside its first 10 characters as a hint, so lost
> tokens can't be recovered. Revoke the old one (takes effect immediately) and generate a new one.
> No REST route or MCP tool can mint or revoke tokens, so even a `manage` agent can't escalate its
> own privileges (note that a plugin granted [`tokens`](plugins.md#permissions) can). Always use
> HTTPS so bearer tokens never cross the wire in plain text.

## REST API

Use `/api/v1` as the base path. You can download the OpenAPI schema from `/api/v1/openapi.json`. Requests and replies use JSON except for camera frames and snapshots (`image/jpeg`), print downloads and binary uploads to `/classify` or `/prints`.

What you get back depends on the operation.

| Operation | Response |
|---|---|
| Create or delete a camera, printer or monitor, delete a print or refresh printer cameras | Updated list |
| Start a print | Printer |
| Test a printer or alert channel | `printer_test` or `notify_test` event, including `event` and `req_id` |
| Other changes | Updated resource |

| Status | Meaning |
|---|---|
| `400` | The engine rejected the command: unknown ID on update/delete/start, linking a monitor to a non-existent camera or printer, an invalid enum/value like `rotation: 45`, an unsupported print file, an unreadable image, or a printer command timing out (`did not answer within 15 s, so check whether it took the command`) |
| `401` | Missing or invalid bearer token (once at least one token exists; when no tokens exist, read routes succeed and control/manage routes return `403`) |
| `403` | Token scope is too narrow for this endpoint, or host/origin check failed |
| `404` | Read of an unknown ID, or printer action/heat targeting an unknown printer |
| `413` | Image over 32 MB or print file over 512 MB |
| `422` | Malformed request body, including `NaN`/`Infinity` anywhere in JSON (including inside printer/notifier configs, `mqtt` or preheat presets). For `/prints` query parameters `nozzle`/`bed`, invalid values return `400` |
| `503` | `/classify` queue is full (2 scoring + 8 waiting); includes `Retry-After: 1` |
| `504` | Engine didn't finish within the command timeout |

For most settings, PrintGuard ignores unknown fields, leaves existing values alone for `null` and limits numbers to the supported range. If a numeric field in the request schema gets a string or a boolean, the API returns `422`.

A few settings have stricter checks.

- Heater targets must be between 0 and 350°C for the nozzle or 0 and 150°C for the bed.
- To enable MQTT, provide a `host`. If you set a `port`, use a whole number from 1 to 65535. Unknown keys in `mqtt` return `400`.
- Printer, notifier and MQTT settings must match their declared types or you'll get `400`. Apart from the MQTT port and the two booleans `mqtt.enabled` and `mqtt.tls`, these values are strings.

The engine uses the same timeouts for REST, MCP and plugins.

| Operation | Timeout |
|---|---|
| Printer action or heater target | 15 s (25 s for Creality and FlashForge; 105 s for Elegoo since a Centauri Carbon 2 waits until reheated to confirm resume) |
| Adding a camera | 40 s (waiting for first frame) |
| `/cameras/refresh-printers` | 115 s (printers' cameras open sequentially) |
| Changing `model` or `inference_runtime` via `PATCH /settings` | 85 s (draining in-flight frames and loading/benchmarking) |
| Uploading a print file | 120 s (after body finishes streaming) |
| `/prints/{id}/start` | 600 s (uploading to the printer) |
| Everything else, including risk history | 15 s |

The dashboard's WebSocket has no timeout and waits as long as a command takes.

Like the dashboard, `/api/v1` and `/mcp` enforce [host and origin checking](deployment.md#host-and-origin-checking): external domains must be listed in `PRINTGUARD_ORIGINS`, and browser requests carrying an `Origin` header from another site receive `403`. Scripts, `curl` and AI agents send no `Origin` header and work normally.

<details open>
<summary><b>Read</b></summary>

| Method | Path | Description |
|---|---|---|
| `GET` | `/state` | Full hub snapshot: cameras, printers, monitors, prints, print reviews, plugins, settings, stats, update info, form metadata and `startup_warnings` (problems spotted at boot like a skipped GPU, reset setting or dropped record, kept until restart). See [Architecture](architecture.md#the-protocol) and [The resource model](#the-resource-model) |
| `GET` | `/monitors` | List monitors with their linked camera, printer and latest alert |
| `GET` | `/monitors/{id}` | Single monitor |
| `GET` | `/monitors/{id}/history` | [Risk history](monitoring.md#risk-history): one-minute buckets (each with `watched` seconds), alert log, snapshot index and summary stats (`watch_min` excludes gaps over 30 s) |
| `GET` | `/monitors/{id}/snapshots/{snap_id}` | Alert snapshot JPEG (`404` if missing or deleted, without leaking paths) |
| `GET` | `/printers` | List printers with status, progress and active job |
| `GET` | `/printers/{id}` | Single printer |
| `GET` | `/cameras` | List cameras with FPS stats, health and latest classification |
| `GET` | `/cameras/{id}` | Single camera |
| `GET` | `/cameras/{id}/frame` | Latest camera frame as `image/jpeg` (`404` if camera is on standby or offline) |
| `POST` | `/classify` | Score a JPEG or PNG without registering a camera. The 3.3 models check the whole image with no previous frames. The 3.2 models return the highest score from overlapping squares. Standard 3.2 runs only its main detector. Files over 32 MB return `413`. Images over 50 MP or in other formats return `400`. REST and MCP share two slots and eight queue places. Further requests return `503` |
| `GET` | `/prints` | List print library files with format, size, printer tags and slicer metadata |
| `GET` | `/prints/{id}` | Single print file |
| `GET` | `/prints/{id}/file` | Download the raw stored print file |
| `GET` | `/events` | Last 100 alerts, warnings and errors (rejected commands go only to their caller; printer status lives in `/printers`) |

</details>

<details>
<summary><b>Control</b></summary>

| Method | Path | Description |
|---|---|---|
| `POST` | `/printers/{id}/action` | `{"action": "pause" \| "resume" \| "cancel"}` |
| `POST` | `/printers/{id}/heat` | `{"nozzle", "bed"}` in °C (at least one required; `0` turns heater off). Values over 350/150 or unsupported printers return `400`; non-numbers return `422` |
| `POST` | `/monitors/{id}/detection` | `{"detecting": true \| false}`: starts or stops detection by hand until the printer next starts or finishes a print, see [Monitoring](monitoring.md#when-a-monitor-watches) |
| `POST` | `/prints/{id}/start` | `{"printer_id"}`: uploads and starts the print. Rejected if printer isn't idle, doesn't support the format, or isn't in the file's `printer_ids` tags |

</details>

<details>
<summary><b>Manage</b></summary>

| Method | Path | Description |
|---|---|---|
| `POST` | `/monitors` | Create a monitor linking a camera and optional printer |
| `PATCH` | `/monitors/{id}` | Update a monitor |
| `DELETE` | `/monitors/{id}` | Delete a monitor |
| `POST` | `/printers` | Add a printer (fails naming any blank required field) |
| `PATCH` | `/printers/{id}` | Update a printer (`config` replaces stored config while [preserving omitted secrets](#the-resource-model)) |
| `DELETE` | `/printers/{id}` | Delete a printer |
| `POST` | `/printers/test` | `{"provider", "config"}` connection test. Sent as-is without filling saved secrets |
| `POST` | `/cameras` | Add a camera (rejects duplicates or streams that produce no frames; see [Cameras](cameras.md#stream-urls)) |
| `PATCH` | `/cameras/{id}` | Update a camera |
| `DELETE` | `/cameras/{id}` | Delete a camera (refused for printer-owned or deployment-declared cameras) |
| `POST` | `/cameras/discover` | Scan for unregistered local devices and pushed MediaMTX streams |
| `POST` | `/cameras/refresh-printers` | Re-scan registered printers for newly exposed webcams |
| `POST` | `/prints?filename=` | Upload a sliced file (up to 512 MB raw body). Optional query params: `name`, comma-separated `printer_ids`, first-layer `nozzle` and `bed`. Rejects empty files or `.3mf` files with unsupported compression |
| `PATCH` | `/prints/{id}` | Rename a print or update its `printer_ids` tags |
| `DELETE` | `/prints/{id}` | Delete a print file |
| `POST` | `/models/install` | `{"model":"standard-3.3"}` downloads and checks the files without switching models |
| `POST` | `/models/cancel` | `{"run_id":"..."}` stops that download. Asking for the same model again resumes it |
| `PATCH` | `/settings` | Update `notifiers`, `mqtt`, `model`, `inference_runtime`, `preheat`, `fault_grace_s`, `update_check` or `feedback`. Each field replaces its stored value while [keeping omitted secrets](#the-resource-model). Wrong types return `422`. Dashboard-only settings (theme, layout, plugin catalogue) aren't exposed here |
| `POST` | `/notifiers/test` | `{"provider", "config"}` sends a test alert (fills blank secrets from the saved channel [for the same address](#the-resource-model)) |

</details>

Payload shapes for manage routes (every field is optional on `PATCH`):

| Resource | Fields |
|---|---|
| Monitor | `name`, `camera_id`, `printer_id` (send `""` to unlink), `enabled` (Auto-detect), `sensitivity_by_model`, `threshold`, `consecutive`, `standard_vote` (boolean, used by Standard 3.2), `cooldown_s`, `on_defect`, `notify`, `pause_on_camera_loss`. Defaults and ranges in [Monitoring](monitoring.md#monitor-settings) |
| New camera | `name` and `source` (`{"kind": "url", "url"}` for streams, or an object returned by `/cameras/discover`) |
| Camera update | `name`, `brightness`, `contrast`, `sharpness`, `rotation` (`0`, `90`, `180` or `270`), `detect_fps`, `crop` (`{"x", "y", "w", "h"}` as fractions 0 to 1; full frame clears it) |
| Printer | `name`, `provider`, `model`, `config` |
| Print file update | `name`, `printer_ids` |
| Settings | `notifiers` (keyed by channel ID), [`mqtt`](#home-assistant), `model` (an installed `standard-3.3`, `light-3.3` or `heavy-3.3`, or `standard` or `light` for 3.2), `inference_runtime` (`auto`, `litert`, `onnx`), `preheat` (list of `{"name", "nozzle", "bed"}`), `fault_grace_s` (30 to 900, clamped), `update_check` (boolean), `feedback` (`ask` or `off`) |

Monitor thresholds/streaks/cooldown and camera brightness/contrast/sharpness/detect_fps/crop clamp out-of-range numbers and still return `200`; invalid `rotation` and out-of-range heater targets are rejected.

Both model routes return the `detection` section of [the hub state](#reading-detection-state). Wait for `downloads["standard-3.3"].installed` before sending `{"model":"standard-3.3"}` to `PATCH /settings`. You can start the first model during a print. To switch a running model, wait until the print finishes or stop the monitor.

For 3.3 models, `sensitivity_by_model` maps each model ID to a level from 0 (Quietest) to 4 (Most sensitive). For example, `{"sensitivity_by_model":{"standard-3.3":2,"heavy-3.3":3}}` selects Balanced for Standard and More sensitive for Heavy. A `PATCH` leaves other models alone. Models without a saved level use the recommended one. Read `effective_threshold` for the current cut-off.

The 3.2 models use `threshold` and `consecutive`. New monitors start at 0.85 on Standard 3.2 and 0.75 otherwise. Sending `consecutive` selects the streak rule unless you send `standard_vote: true` in the same request. Standard 3.2 checks the whole view under either rule.

Check `integrations` and `notifiers` inside `GET /state` for the exact schema of every printer service and alert channel.

```bash
# List all printers
curl -H "Authorization: Bearer $TOKEN" https://host/api/v1/printers

# Grab the latest camera frame
curl -H "Authorization: Bearer $TOKEN" https://host/api/v1/cameras/$CAM/frame -o frame.jpg

# Pause a print
curl -X POST -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"action":"pause"}' https://host/api/v1/printers/$PRINTER/action

# Preheat for PLA
curl -X POST -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"nozzle":210,"bed":60}' https://host/api/v1/printers/$PRINTER/heat

# Classify an image on demand (no camera needed)
curl -X POST -H "Authorization: Bearer $TOKEN" -H "Content-Type: image/jpeg" \
  --data-binary @frame.jpg https://host/api/v1/classify
# -> {"prediction":"success","defect_score":0.08}

# Upload a sliced file tagged for one printer and start it
curl -X POST -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/octet-stream" \
  --data-binary @benchy.gcode "https://host/api/v1/prints?filename=benchy.gcode&printer_ids=$PRINTER"
curl -X POST -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d "{\"printer_id\":\"$PRINTER\"}" https://host/api/v1/prints/$PRINT/start
```

## MCP server

Connect to `https://<host>/mcp/` using Streamable HTTP and the same bearer token as the REST API. The trailing slash is optional. Each tool uses the corresponding REST `operation_id` and shares its inputs, outputs and errors.

Your token determines which tools you see. Before you create a token, only `read` tools are available. Once a token exists, a missing or invalid token returns `401` before a session opens.

The body limit is 42 MB, enough for a 32 MB image encoded as base64. Larger requests return `413`. The hub reads two bodies over 64 KB at once and queues up to eight more. Further requests return `503`.

Arguments containing `NaN` or `Infinity` return a tool error, as do any REST errors (forwarding the status code and reason).

| Scope | Tools |
|---|---|
| `read` | `get_state`, `list_monitors`, `get_monitor`, `get_monitor_history`, `list_printers`, `get_printer`, `list_cameras`, `get_camera`, `list_prints`, `get_print`, `recent_events` |
| `read` | `get_camera_frame`, `get_monitor_snapshot` (return native image content an AI agent can view directly; fail wherever their REST route returns `404`) |
| `read` | `classify_frame` (scores a base64 JPEG/PNG up to 32 MB / 50 MP with no registered camera needed) |
| `control` | `control_printer`, `heat_printer`, `set_detection`, `start_print` |
| `manage` | `install_model`, `cancel_model_install`. Use `get_state` to check progress and `update_settings` to select the model |
| `manage` | `add_monitor`, `update_monitor`, `remove_monitor`, `add_printer`, `update_printer`, `remove_printer`, `test_printer`, `add_camera`, `update_camera`, `remove_camera`, `discover_cameras`, `refresh_printer_cameras`, `update_print`, `remove_print`, `update_settings`, `test_notifier` |

Uploading and downloading print files stay REST-only because of their raw binary bodies.

Example MCP client config:

```json
{
  "mcpServers": {
    "printguard": {
      "url": "https://host/mcp/",
      "headers": { "Authorization": "Bearer YOUR_TOKEN" }
    }
  }
}
```

Or test it interactively with [MCP Inspector](https://github.com/modelcontextprotocol/inspector):

```bash
npx @modelcontextprotocol/inspector
# Transport: Streamable HTTP · URL: https://host/mcp/
# Header: Authorization: Bearer YOUR_TOKEN
```

## Home Assistant

Use Home Assistant's built-in MQTT integration. Each monitor appears as a device through [MQTT discovery](https://www.home-assistant.io/integrations/mqtt/#device-discovery).

1. Open Home Assistant in Settings.
2. Switch on **Publish to an MQTT broker** and enter your broker's host.
3. Add username, password and **Use TLS** if your broker requires them.
4. Click Save broker settings. If you change the host or port, enter the password again.

The default port is `1883` or `8883` with TLS. Enter a host and leave the port blank to use the default. A custom port must be a whole number from 1 to 65535. With TLS the hub must trust the broker's certificate.

| Entity | Type | When it appears |
|---|---|---|
| Defect | Binary sensor (`problem`) | Always |
| Defect score | Sensor (0 to 100%) | Always |
| State | Sensor (`watching`, `idle`, `triggered`, `disabled`) | Always |
| Detection | Switch (starts and stops detection by hand) | Always |
| Auto-detect | Switch | When a printer is linked |
| Snapshot | Camera (updated on each defect alert; skipped if camera has no frame) | Always |
| Printer | Sensor (printer status) | When a printer is linked |
| Progress | Sensor (%) | When a printer is linked |
| Pause, Resume, Cancel | Buttons | When a printer is linked |
| Nozzle, Bed | Temperature sensors (°C) | Once reported by the printer |

You can use Home Assistant automations to switch detection on or off or pause a print. PrintGuard handles up to eight commands at once and preserves the order for each monitor.

Alerts and printer status changes publish immediately. Scores, progress and temperatures update in steps of five to limit writes to Home Assistant's recorder. Devices become unavailable when PrintGuard stops or disconnects from the broker.

If two hubs share a broker, give each a different base topic. Otherwise stopping one can mark the other's devices unavailable. The defaults are `printguard` for the base topic and `homeassistant` for discovery. You can change both in Settings. Leave out `+` and `#`.

Deleting a monitor removes its Home Assistant device and clears its retained topics (if the broker was offline at the time, cleanup runs on reconnect as long as PrintGuard hasn't restarted in between). Unlinking a printer removes its printer entities the same way.

Retained topics published by PrintGuard at QoS 1 (`<base>` = base topic, `<prefix>` = discovery prefix):

| Topic | Payload |
|---|---|
| `<base>/status` | `online` or `offline` (also configured as the bridge's LWT) |
| `<prefix>/device/printguard_<monitor id>/config` | Home Assistant MQTT discovery config |
| `<base>/monitor/<monitor id>/state` | JSON read by entities: `enabled`, `detection`, `watching`, `defect` (`on`/`off`), `state`, `score`, plus `printer_status`, `progress`, `job`, `nozzle_temp`, `bed_temp` when a printer is linked |
| `<base>/monitor/<monitor id>/snapshot` | Latest defect alert JPEG |

With Identify failures on, PrintGuard publishes a separate message to `<base>/monitor/<monitor id>/diagnosis` at QoS 1 without retaining it. Use `ts` to match it to the original alert. The message can arrive after a pause or cancellation. History includes the same `failure_type` and `reason` under `diagnosis`.

Command topics subscribed at QoS 1 (never published to by PrintGuard):

| Topic | Accepted values |
|---|---|
| `<base>/monitor/<monitor id>/detection/set` | `on`, `true`, `1` to start detection; `off`, `false`, `0` to stop it |
| `<base>/monitor/<monitor id>/enabled/set` | `on`, `true`, `1` to switch Auto-detect on; `off`, `false`, `0` to switch it off |
| `<base>/monitor/<monitor id>/printer_action/set` | `pause`, `resume`, `cancel` |

Unrecognised payloads, unknown monitor IDs and retained messages on command topics are ignored (so the broker doesn't replay an old cancel on reconnect; always publish commands unretained). Any command rejected by the engine surfaces as a dashboard error.

Via REST, MQTT lives under `mqtt` in `PATCH /settings` (`enabled`, `host`, `port`, `username`, `password`, `tls`, `base_topic`, `discovery_prefix`); reads omit `password`.

> [!WARNING]
> Anyone who can publish to your MQTT broker can pause or cancel your prints, so lock down broker
> credentials just as carefully as the dashboard.

## The resource model

A monitor refers to one camera (`camera_id`) and an optional printer (`printer_id`). Deleting either clears that reference. Deleting a printer also removes its webcams. For a USB camera declared in Docker, remove the `devices:` entry before deleting the camera.

Each print has `printer_ids` tags, a `thumbnail` MIME type or `null` and nullable `meta` fields (`slicer`, `time_s`, `filament_g`, `filament_mm`, `printer_model`, `nozzle` and `bed`). Removing a printer leaves its ID on tagged files so the files stay restricted.

Select [alert checks](notifications.md#checking-an-alert) in the dashboard. The monitor's `verification` object contains `verifier` and `context_plugin` IDs, the `verify` and `identify` switches and `timeout_s` in seconds.

The optional `last_verification` value is `confirmed`, `dismissed`, `unsure`, `timeout` or `unavailable`. Dismissed alerts still appear on MQTT and the WebSocket with `action` set to `none`.

Stored secrets are omitted from dashboard, REST and MCP snapshots.

| Field in responses | What's returned |
|---|---|
| Secret adapter fields (API keys, passwords, access codes, bot tokens, ntfy topic URLs, Discord webhooks) | Omitted |
| MQTT password | Omitted |
| `secrets_set` on a printer | List of secret field names currently stored, e.g. `["api_key"]` |
| `secrets_set` in `/state` | Same map for alert channels and MQTT, e.g. `{"notifiers": {"pushover": ["api_token", "user_key"]}, "mqtt": ["password"]}` |
| URLs in configs or camera sources | Stripped of `user:pass@` (up to the last `@`), query values and fragments replaced with `[redacted]`, and path segments that look like UUIDs or 16+ char alphanumeric tokens (like UniFi Protect stream keys) replaced with `[redacted]` |
| Custom `catalogue_url` | Credentials stripped, query values and path replaced with `[redacted]` (default catalogue URL is shown verbatim) |
| Bambu camera access code | Omitted |
| Unknown notifier provider | Omitted |
| Plugin store data and API token list | Omitted from `/state` regardless of token scope |

Sending a config back via `PATCH /printers/{id}` or `PATCH /settings` follows the same secret rules as the dashboard forms:

| What you send | Hub behaviour |
|---|---|
| Secret omitted or blank | Keeps the saved secret |
| Unchanged redacted URL | Keeps the saved URL including hidden credentials |
| Secret set to `null` | Clears the saved secret (e.g. removing an MQTT password) |
| Changed `base_url`, `host`, `port` or `url` without resending secrets (note: blank MQTT port equals `8883` with TLS or `1883` without) | Returns `400` (`send <field> again, since a stored secret is only kept for the address it was saved with`). Since ntfy URLs and Discord webhooks are themselves secrets, a new URL replaces the old one |
| Changed printer `provider` | Drops all old config fields; send the full new config (undeclared fields are dropped) |
| URL still containing `[redacted]` | Returns `400` (`the address has a hidden part, type it in full`) |
| Invalid URL | Returns `400` |

Every printer integration normalises to the same schema:

| Field | Values |
|---|---|
| **Status** | `printing`, `preparing`, `paused`, `idle`, `error`, `offline`, `unknown`. `preparing` is a print heating, homing and levelling before its first layer |
| **State** | `{"status", "progress" (0-100), "job", "remaining_s", "nozzle", "bed", "outcome"}` under `device_state` (`null` until first read). Optional `layer` and `layers` are the one-based current layer and total when reported. Heaters are `{"actual", "target"}` in °C or `null`; `remaining_s` is `null` if unavailable. `outcome` is how the last print ended (`finished`, `cancelled` or `error`) while the printer still says so, and `null` where it doesn't. `online` indicates whether the last poll succeeded |
| **Actions** | `pause`, `resume`, `cancel`, plus heater targets via `/heat` |

## Reading detection state

In `GET /state`, `settings.model` is the saved choice. It defaults to `standard-3.3` on a new hub. Check `detection.loaded` to see which model is running. It stays `null` until you start a model. While it's `null`, the hub can't spot failures and `POST /classify` returns `400`.

| Field | What it tells you |
|---|---|
| `stats.checks_per_second` | Frames checked per second across all cameras over the last three complete seconds |
| `stats.checks_per_second_minute` | The same rate over the last 60 complete seconds. Both rates include idle time and use the available seconds after startup |
| `stats.capacity_fps` | The [scheduler's estimate](architecture.md#scheduling-inference) based on recent latency |
| `detection.downloads` | For each model ID, `installed`, `download_bytes` remaining, whether the download is `resumable`, `required_bytes` and `free_bytes`. A reason in `blocked` means you need more space |
| `detection.install` | The last download you requested outside the benchmark, or `null`. Includes `model`, `run_id`, `progress` from 0 to 1, `status` (`downloading`, `done`, `cancelled` or `error`) and any `error` message |
| `detection.benchmark_downloads` | `added_bytes` shows what each missing model adds to the test. Each entry in `choices` lists the `models`, their combined `download_bytes` and `required_bytes`, and whether the selection `fits` |
| `detection.benchmark.candidates` | Tested setups in descending order of `checks_per_second` across the hub, before the live reserve. `full_ms` is the mean time for both checks and `longest_ms` the slowest frame |
| `detection.benchmark.downloading` | Model ID while the benchmark downloads a model, otherwise `null` |
| `detection.benchmark.skipped` | Each skipped `model`, its `reason` and, where relevant, the `provider`. When `status` is `error`, these reasons are from the failed test even if the results are from an earlier one |

Read `last_result` on the camera for the model's prediction. Read the monitor for alerts at your chosen sensitivity.

Camera object (`GET /cameras` and `GET /cameras/{id}`):

```jsonc
{
  "id": "1a2b3c4d",
  "name": "Left printer",
  "source": { /* redacted of any access_code / credentials */ },
  "printer_id": "9c41d7e0" | null,
  "declared": false,                                        // passed in by deployment
  "max_fps": 5.0, "target_fps": 2.0, "achieved_fps": 1.9,   // target/achieved are 0 while offline
  "detect_fps": 60.0,                                       // user cap on target_fps
  "inferring": true, "in_use": true, "online": true,        // health flags
  "standby": false,                                         // true when unwatched and unviewed
  "reason": null,                                           // failure reason if offline
  "last_result": {                                          // latest per-frame model output
    "prediction": "success",                                //   "success" | "failure" at 0.5
    "defect_score": 0.08                                    //   risk score from 0 to 1
  },
  "brightness": 1.0, "contrast": 1.0, "sharpness": 0.0, "crop": null, "rotation": 0
}
```

`last_result` is `null` before the first scored frame, and `prediction` uses the model's fixed 0.5 boundary (no monitor threshold). If scoring a frame fails, the previous `last_result` stays put. Because `last_result` isn't cleared on standby, check `in_use: true` to be sure it's fresh.

Monitor object (`GET /monitors` and `GET /monitors/{id}`):

```jsonc
{
  "id": "5b20a6f3",
  "camera_id": "1a2b3c4d",
  "printer_id": "9c41d7e0" | "",
  "name": "Left printer",
  "enabled": true,             // Auto-detect, or whether a monitor without a printer watches
  "override": null,            // true or false while started or stopped by hand
  "sensitivity_by_model": {"standard-3.3": 2},
  "effective_threshold": 0.5,  // current cut-off
  "threshold": 0.6,            // saved cut-off for 3.2 models
  "standard_vote": false,      // Two out of three on Standard 3.2
  "consecutive": 3, "cooldown_s": 60,
  "on_defect": "pause",        // "none" | "pause" | "cancel"
  "notify": true,
  "pause_on_camera_loss": false, // pause the printer once a camera fault is announced
  "wants_detection": true,     // the monitor should check this print, even if no model is running
  "detecting": true,           // wants_detection with a model running
  "watching": true,            // detecting with a registered camera
  "result": {                  // latest live score, or null while waiting for a new one
    "score": 0.42, "ts": 1720000000.0, "frame_ts": 1719999999.92
  },
  "alert": {                   // populated during an active defect, resets to null below threshold
    "score": 0.82, "action": "pause", "ts": 1720000000.0   // action: "none" | "pause" | "cancel" | "failed"
  }
}
```

`alert.action` is `"failed"` if a pause or cancellation failed, including when PrintGuard couldn't check which print was running. In `/state`, `alert` is omitted until the monitor's first alert.

If no second frame confirmed the fault, the alert has `"unconfirmed": true` and `"action": "none"`. In `GET /monitors/{id}/history`, only these snapshots have `snaps[].unconfirmed`.

### Prediction against defect score

The [model](hardware.md#detection-models) scores each picture from 0 to 1. A higher score means the picture looks more like a failure. You can read the score in these places.

- WebSocket `result` events, up to five a second per monitor. Each includes `monitor_id`, `camera_id`, `score`, `prediction`, `ms`, `frame_ts` and `ts`. The prediction uses the monitor's `effective_threshold`.
- `monitor.result` in `/monitors` and full `state` snapshots
- `monitor.alert.score` once an alert triggers
- The MQTT **Defect score** sensor (scaled 0 to 100)

In both the event and `monitor.result`, `frame_ts` is the time of the picture and `ts` is when the hub scored it. Both are Unix timestamps in seconds. If the stream has no timestamp, the hub uses the capture time for `frame_ts`.

`monitor.result` resets to `null` when the monitor stops watching, starts a new print or changes camera, printer, model or profile. History keeps the earlier scores.

For a quick raw per-camera read, check `last_result.prediction` on `GET /cameras/{id}`. For a monitor's thresholded state, read the monitor object or subscribe to `result` events.
