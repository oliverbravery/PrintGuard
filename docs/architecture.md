<div align="center">

# Architecture

[Docs](README.md) · [Printers](printers.md) · [Cameras](cameras.md) · [Monitoring](monitoring.md) · [Notifications](notifications.md) · [Training frames](feedback.md) · [Hardware](hardware.md) · [Deployment](deployment.md) · [API & MCP](api.md) · [Plugins](plugins.md) · [Writing plugins](plugin-development.md) · **Architecture** · [Troubleshooting](troubleshooting.md)

</div>

The Python engine decides when a print is failing and what to do about it. The hub runs the engine and connects it to cameras, printers and storage. The dashboard displays the state and sends commands. Tests use an in-memory implementation of [`Platform`](#the-platform-contract) to run the engine without a printer.

- [How the hub works](#how-the-hub-works)
- [The platform contract](#the-platform-contract)
- [The protocol](#the-protocol)
- [Resources and monitors](#resources-and-monitors)
- [Scheduling inference](#scheduling-inference)
- [The defect pipeline](#the-defect-pipeline)
- [Failing safely](#failing-safely)
- [REST, MCP and MQTT](#rest-mcp-and-mqtt)
- [Plugins](#plugins)
- [Updates and bug reports](#updates-and-bug-reports)
- [Logging](#logging)
- [Configuration](#configuration)
- [Repository layout](#repository-layout)

## How the hub works

```mermaid
flowchart LR
    subgraph transports["Transports (no logic of their own)"]
        ui["React UI<br/>WebSocket"]
        surface["REST API · MCP · MQTT bridge"]
    end

    subgraph engine["printguard/engine"]
        registry["registries<br/>cameras · printers · prints · tokens · plugins"]
        monitors["monitors (camera + printer)"]
        scheduler["fair scheduler"]
        vision["vision (transform / preprocess / classify)"]
        history["risk history"]
        watchdog["watchdog (defect response)"]
        integrations["integration adapters"]
        notifiers["notifier adapters"]
        plugins["plugins (sourcing + permissions)"]
    end

    transports <-- "JSON commands / events" --> engine
    engine -- "Platform protocol" --> server["server/platform.py<br/>LiteRT / ONNX Runtime · PyAV · httpx · QuickJS"]

    server --- mediamtx["MediaMTX<br/>RTSP / RTMP / WHEP / HLS"]
    integrations --- printersvc["OctoPrint / Moonraker / Creality / Elegoo / FlashForge / PrusaLink / Bambu Lab / Ultimaker"]
    notifiers --- push["ntfy / Pushover / Telegram / Discord / native"]
```

### What the hub serves

[`server/app.py`](../printguard/server/app.py) serves everything from one FastAPI app on a single port:

| Route | Purpose |
|---|---|
| `/api/ws` | Engine WebSocket used by the dashboard |
| `/api/publish/{path}` | WebSocket receiving browser camera streams, remuxed into MediaMTX over RTSP by [`server/publish.py`](../printguard/server/publish.py) |
| `/hls/{path}` | Authenticated proxy to MediaMTX's HLS muxer (`hlsVariant: fmp4`, standard HLS rather than LL-HLS), waking idle cameras when a viewer connects. Enforces same-origin and strips MediaMTX CORS headers so external sites and plugin pages can't pull feeds |
| `/api/health` | Uncached `{ok, version}` readiness check for Docker healthchecks |
| `/api/prints`, `/api/prints/inspect`, `/api/prints/{id}/gcode`, `/api/prints/{id}/thumbnail` | Print library uploads, pre-upload inspection, G-code viewer and thumbnails |
| `/plugins/{id}/{path}` | Custom routes handled by plugin workers |
| `/oauth/callback` | OAuth redirect target for plugins |
| `/api/v1`, `/mcp` | Scoped REST API and MCP server (also at `/mcp/`) |
| `/` | Built React dashboard from `STATIC_DIR` |

All routes enforce [host and origin checking](deployment.md#host-and-origin-checking): unlisted external hosts get `403`, and WebSockets, print `POST`s and `/hls` validate `Origin`.

## The platform contract

[`engine/platform.py`](../printguard/engine/platform.py) declares every runtime service the engine depends on; [`server/platform.py`](../printguard/server/platform.py) implements it on the hub:

| Member | Hub implementation |
|---|---|
| `host` | Platform string (`macos`, `windows`, or `docker` + image variant) |
| `workers` | Concurrent inference worker count measured at model load |
| `inference_device` | Human-readable compute label displayed in the UI |
| `inference_runtime` | The runtime the model actually runs on (`onnx` or `litert`), which `auto` leaves to `configure`. Kept beside every review frame |
| `version` | Installed package version from `pyproject.toml` |
| `update_repo`, `update_asset` | GitHub repo and platform desktop installer asset name |
| `updater` | The desktop app's Velopack `Updater` (`download()`, `install()`), or `None` in the container and in a copy run from source, a disk image or PyInstaller's `dist/` before vpk packs it |
| `plugin_runtime` | `PluginRuntime` instance, or `None` when `PRINTGUARD_PLUGINS=off` |
| `secrets` | Deployment-level secrets outside `state.json` (like `MEDIAMTX_API` credentials) to scrub from logs and reports |
| `files` | `FileStore` implementation |
| `configure(settings, *, swapping)` | Loads the next runtime while the current one keeps checking frames |
| `default_inference(profile)` | Returns the CPU settings for a detector profile |
| `pinned()` | Keeps one runtime for the whole `/classify` request |
| `run_stage(index, rgb)` | Runs one stage of a 3.3 detector and returns its score and patch map |
| `detection_info()` | Returns the installed models, download sizes and last benchmark |
| `install_model(model, progress)` | Downloads and checks the files the model still needs |
| `benchmark(install, progress)` | Installs the requested models and measures throughput on test images |
| `rescan_models()` | Checks files copied into the hub's model folder |
| `take_notices()` | Drains `Notice` events raised by background hub threads (e.g. skipped GPU accelerator, unavailable/recovered live view). Polled by the engine ticker as `warning` events and read at boot into `startup_warnings` |
| `screen(rgb)` | Decides whether to run Standard 3.2's main detector on this view |
| `confirm(rgb)` | Checks the whole view for Standard 3.2 and returns the highest alert threshold it supports |
| `infer(rgb)` | Scores one image. The 3.3 models start with an empty history on each call |
| `discover_cameras()` | Enumerates V4L2/AVFoundation/DirectShow devices plus pushed MediaMTX paths |
| `open_camera(id, source)` | Returns a `FrameSource` once a first frame arrives (up to `OPEN_WAIT_S` = 25 s). RTSP/RTMP/WHEP pull through MediaMTX; HTTP MJPEG and local devices open via PyAV; `path` reads MediaMTX directly; `bambu` reads A1/P1 port-6000 streams. Unplayable non-video returns `no decoder for this stream`, MediaMTX rejections return `PrintGuard can't use that address`, and errors scrub credentials |
| `release_camera(id, source)` | Closes the reader and deletes its MediaMTX pull path (if a capture thread is blocked inside a device syscall, `open_camera` refuses to double-open until it exits) |
| `http(...)` | `httpx` wrapper. Printer/notifier calls reject redirects (naming the target); plugin calls return 3xx as-is; other calls follow redirects unless they would change method (e.g. POST -> 301/302). Enforces decompressed `max_bytes` and gzip-only encoding for plugin/catalogue/update requests. `public_only` resolves DNS once, blocks private/local IPs and connects directly via [`server/public_network.py`](../printguard/server/public_network.py) |
| `open_socket(url, arrived, public_only)` | Opens a managed `websockets` client for plugins (no redirects, enforces `public_only`, sends `X-PrintGuard-Plugin` header blocked by `PluginGuard` middleware in `server/app.py`) |
| `encode_jpeg(rgb)` / `decode_jpeg(data)` | PyAV JPEG/PNG codec (`encode_jpeg` logs and returns `None` on failure; `decode_jpeg` accepts only JPEG/PNG up to `CLASSIFY_MAX_PIXELS` = 50 MP) |
| `load_state()` / `save_state(state)` | Atomic owner-only writes to `data/state.json`. `save_state` serialises on the caller thread and coalesces disk flushes on a background writer thread (raising one `Notice` per outage; `close()` flushes the final snapshot). Unparseable or structurally broken files rotate to `state.json.corrupt` (`.1`..`.4`) and start empty; unreadable/unmovable files abort startup with owner diagnostics |

Four supporting protocols sit alongside `Platform`:

| Protocol | Members | Hub implementation |
|---|---|---|
| `FrameSource` | `fps`, `online`, `standby`, `grab()`, `set_monitoring(active)`, `close()` | Per-camera PyAV reader thread |
| `FileStore` | `store(key, chunks)`, `read(key)`, `append(key, data)`, `read_range(key, offset, size)`, `remove(key)` | Owner-only files under `data/prints/` (print library, previews, review frames, recordings, score traces and any earlier pictures saved by older versions) |
| `PluginRuntime` | `attach()`, `on_event()`, `reload()`, `serve()`, `authorise()`, `gate_paths()`, `close()` | QuickJS WASI inside wasmtime |
| `Socket` ([`engine/sockets.py`](../printguard/engine/sockets.py)) | `send(text)`, `close()` | `websockets` connection + reader task |

`Notice` holds a message, `recovered` flag and optional camera ID; `Frame` holds the RGB numpy array, monotonic `seq` and capture timestamp.

[`tests/fakes.py`](../tests/fakes.py) implements the full contract in memory with synthetic cameras, canned inference scores and recorded HTTP, letting the test suite simulate outages, streaks and printer pauses in milliseconds.

> [!IMPORTANT]
> Never import from `server/` inside `printguard/engine/`, and keep engine logic free of direct I/O.
> When a new feature needs runtime access, extend `Platform` and implement it in both
> `server/platform.py` and `tests/fakes.py`.

HTTP adapters call `platform.http` so `tests/test_adapters.py` can pin exact requests. Vendor-library adapters manage their own sockets/clients:

| Module | External I/O |
|---|---|
| [`integrations/bambu.py`](../printguard/engine/integrations/bambu.py) | `paho-mqtt` persistent connection, TLS `ftplib` and raw sockets |
| [`integrations/elegoo.py`](../printguard/engine/integrations/elegoo.py) | `pycentauri` connection, DNS lookup and temp upload file |
| [`integrations/creality.py`](../printguard/engine/integrations/creality.py) | Persistent `websockets` connection per printer |
| [`integrations/prusa.py`](../printguard/engine/integrations/prusa.py) | `pyprusalink` with its own `httpx` client |
| [`notifiers/native.py`](../printguard/engine/notifiers/native.py) | `desktop-notifier` and temporary alert JPEG |
| [`logs.py`](../printguard/engine/logs.py) | Rotating log file |

Tests cover these by monkeypatching their private connection hooks (e.g. Bambu's `_pull_report` and `_publish`).

## The protocol

Every command accepted by `Engine._handlers`:

| Group | Commands |
|---|---|
| Cameras | `discover`, `camera.add`, `camera.update`, `camera.remove`, `camera.snapshot` |
| Printers | `printer.add`, `printer.update`, `printer.remove`, `printer.action`, `printer.heat`, `printer.test`, `printer.cameras.refresh` |
| Prints | `print.add`, `print.update`, `print.remove`, `print.start` |
| Monitors | `monitor.add`, `monitor.update`, `monitor.verification`, `monitor.remove` |
| Detection | `benchmark.start`, `benchmark.cancel`, `benchmark.apply`, `models.install`, `models.cancel`, `models.rescan` |
| History | `history.get`, `snapshot.get`, `review.get`, `review.add`, `review.bed`, `review.submit`, `review.retry`, `review.dismiss`, `review.delete`, `recording.frame`, `recording.delete` |
| Plugins | `plugin.install`, `plugin.remove`, `plugin.update`, `plugin.code`, `plugin.catalogue`, `plugin.page`, `plugin.http`, `plugin.socket`, `plugin.call`, `plugin.answer`, `plugin.publish`, `plugin.secrets`, `plugin.oauth`, `plugin.effect` |
| System | `settings.update`, `notify.test`, `notify.send`, `token.create`, `token.remove`, `update.check`, `update.releases`, `update.install`, `report.send`, `report.bundle` |

Commands may pass a `req_id` echoed on the reply. Successful commands broadcast a `state` event (or their dedicated response event for read-only queries); failures return `error`. `FINISHING_COMMANDS` (`camera.remove`, `printer.update`, `printer.remove`, `printer.cameras.refresh`, `monitor.remove`, `print.remove`, `settings.update`, `plugin.install`, `plugin.remove`, `plugin.update`, `plugin.secrets`) run under `Engine._background` so they complete cleanly even if the calling WebSocket closes or times out.

Unknown IDs fail on both update and remove, unknown keys/bad values fail (with numeric monitor/camera bounds clamped, except `printer.heat` which rejects out-of-range targets), `camera.add` requires string device/path/url values, and `settings.update` accepts only `notifiers`, `update_check`, `auto_update`, `skipped_version`, `whats_new_seen`, `mqtt`, `theme`, `themes`, `glass`, `layout`, `model`, `inference_runtime`, `catalogue_url`, `fault_grace_s`, `preheat`, `feedback`, `bed_photos` and `recording_days` (`0`, `3`, `7` or `14`). Adapter configs and `mqtt` validate declared field types (and `mqtt` rejects unknown fields). Empty-message exceptions report their class name.

`printer.test`, `notify.test` and `report.send` succeed as commands and carry `ok` inside their own events. `review.submit` and `review.retry` start background uploads when reviews are on. The `review_sent` event follows the closing `state` with the same `req_id`.

Events sent from the engine:

| Event | Contents |
|---|---|
| `state` | Full hub snapshot on connect, after state-mutating commands, after update checks/OAuth sign-in, and on the 1 s ticker. Pure reads (`history.get`, `snapshot.get`, `review.get`, `recording.frame`, `camera.snapshot`) skip saving and emit only their own event. `UNSAVED_COMMANDS` (`discover`, tests, `update.check`, `report.bundle`, plugin requests) skip saving and send their closing `state` only to the caller |
| `result` | Score, verdict, frame time `frame_ts`, result time `ts` and smoothed latency `ms`, up to five times a second per monitor |
| `alert` | Defect score and outcome (`none`, `pause`, `cancel` or `failed`). `unconfirmed: true` means no second frame confirmed the fault |
| `warning` | Watchdog faults/recoveries, MQTT outages/recoveries, `take_notices()`, printer webcam errors, alert JPEG encoding failures and dropped transport sinks (`recovered` indicates direction) |
| `device` | Printer status, progress, job, remaining time and heaters when changed or after a printer command |
| `print_started` | Print library file uploaded and started on a printer |
| `discovered` | Response to `discover` |
| `printer_test`, `notify_test`, `history`, `snapshot`, `review`, `recording_frame` | Caller-scoped responses for tests, history, snapshots, review details and recorded scrubber frames |
| `review_sent` | Review upload progress, refusal code and `retry_at` |
| `frame` | Response to `camera.snapshot` (fails if camera is offline/standby) |
| `releases` | Full release notes list for the update dialog |
| `token_created` | Newly minted API token secret (caller-only, never logged) |
| `report_sent`, `report_bundle` | Bug report status and downloadable diagnostics zip |
| `plugin_code`, `plugin_page`, `catalogue`, `plugin_effect` | Plugin source for browser sandboxes, zip page assets, catalogue (with `supported` checked against `min_printguard`) and worker-to-UI effects |
| `plugin_oauth` | OAuth authorisation URL to open in the dashboard |
| `http`, `socket` | Plugin HTTP responses and WebSocket frames |
| `call`, `answer`, `message` | Inter-plugin RPC and pub/sub events |
| `error` | Failures, including failed printer actions and rejected Home Assistant commands |

Fields inside `state_event()` ([`engine/engine.py`](../printguard/engine/engine.py)):

| Field | Contents |
|---|---|
| `host`, `version`, `update`, `installs_updates` | Deployment target, package version, release check status (`null` until checked, with `ready` naming a downloaded release) and whether the hub installs its own updates |
| `cameras`, `printers`, `prints`, `tokens`, `plugins` | Public registry views (no token hashes, no plugin code/secret values, no adapter secrets, no Bambu access codes, URLs redacted) |
| `monitors` | Monitor settings, `effective_threshold`, `wants_detection` (the monitor needs to check a print), `detecting` (a model is also running), `watching` (detecting with a registered camera), latest `result` and active `alert` |
| `detection` | Model settings and saved print results, the running model, downloads and [benchmark results](#running-a-benchmark) |
| `reviews`, `feedback_hub` | Per-print frame/recording summaries and review statuses, plus the public half of the hub's training token |
| `startup_warnings` | Boot-time warnings (skipped GPU, reset setting, dropped record) retained until restart and toasted once per page load |
| `settings` | Public settings (notifier configs without secrets, MQTT without password, theme/custom themes/glass/layout, model, runtime, catalogue URL, grace period, preheat presets, update check and automatic installs, skipped release, the last release whose highlights were shown, feedback/recording settings) |
| `secrets_set` | Map of stored secret field names for notifiers and MQTT (`{"notifiers": {...}, "mqtt": [...]}`) |
| `stats` | `inference_device`, `infer_ms`, `capacity_fps`, `checks_per_second` and `checks_per_second_minute` |
| `integrations`, `notifiers` | Adapter schemas driving UI forms |
| `plugin_permissions`, `plugin_events`, `plugin_event_permissions`, `plugin_oauth_callback`, `plugin_platforms`, `plugin_assets` | Shared plugin sandbox policy |

[`server/events.py`](../printguard/server/events.py) gives each WebSocket its own queue. Alerts and command replies go first. If a client falls behind, the queue keeps the latest `state` snapshot and drops any pending `result` it supersedes.

Each WebSocket command runs in its own task, up to 16 per tab. You can still pause a print while a camera stream opens. Updates that don't yield finish in order.

The socket requires `Origin` and rejects `NaN` and `Infinity` in both directions. A frame can be up to 24 MiB (`WEBSOCKET_MAX_BYTES`) so a 12 MB plugin zip fits after encoding. The browser camera socket closes if it receives text or the remux backlog reaches 32 MB.

Every `warning`, `error`, `printer_test` and `notify_test` message runs through credential scrubbing before logging or broadcasting (values under 8 chars only match whole tokens so short usernames don't mangle normal words; deployment credentials come from `Platform.secrets`).

[`engine/credentials.py`](../printguard/engine/credentials.py) strips secrets from snapshots. It restores saved values for `printer.update`, `settings.update`, `notify.test` and `printer.test` with a printer `id`.

- Omit a secret or leave it blank to keep the saved value. Send `null` to clear it.
- An unchanged redacted URL keeps its saved login. If you change the host, URL or port, send the credentials again. PrintGuard rejects a new URL that contains `[redacted]`.
- Changing the printer's `provider` resets its configuration.

## Resources and monitors

Cameras and printers are independent registries; monitors bind one camera and an optional printer alongside their thresholds and defect policy:

| Monitor field | Default | Clamped range |
|---|---|---|
| `enabled` | `true` | Auto-detect with a printer, or whether it watches without one |
| `override` | `null` | `true` or `false` while started or stopped by hand, with a printer only |
| `sensitivity_by_model` | Empty map (recommended sensitivity) | 3.3 model ID to an integer from 0 to 4 |
| `threshold` | `0.85` for Standard 3.2, otherwise `0.75` | `0.05` to `0.95` |
| `standard_vote` | `true` for new monitors unless given a consecutive count | Boolean, only used by Standard 3.2 |
| `consecutive` | `3` | `1` to `30` |
| `cooldown_s` | `60` | `0` to `600` |
| `on_defect` | `"none"` | `"none"`, `"pause"`, `"cancel"` |
| `notify` | `false` | |
| `pause_on_camera_loss` | `false` | |
| `verification` | absent | Dashboard selection of verifier and optional context worker, with what to ask and how long to wait |

Camera `detect_fps` defaults to `60` and clamps to `0.1` to `60`.

Printer adapters list webcams through `cameras()`. The hub checks the list after adding or updating a printer, on `printer.cameras.refresh` and after the first successful poll on startup.

It runs one refresh at a time per printer and waits `CAMERA_SETTLE_S` for cameras that are still opening. It leaves working and unwatched cameras alone and skips streams you've already added by hand. Updating a printer camera's connection keeps its name and tuning. Changing the printer connection clears its cached status. Deleting a printer also removes its cameras (`Camera.printer_id`).

### From file preview to printing

1. The browser sends the start and end of the file to `/api/prints/inspect`. If the slicer didn't include a thumbnail, the browser renders one and adds it to the file.
2. The full file streams over HTTP to `platform.files`. Then `print.add` reads the slicer metadata through [`engine/gcode.py`](../printguard/engine/gcode.py) and applies any first-layer temperature offsets.
3. `print.start` allows one upload per printer at a time. It reads the file, polls the printer and checks the file, connection and tags again. It only calls `adapter.print_file()` if the printer is idle.

### USB camera discovery

Docker sets `PRINTGUARD_CAMERAS=auto`, causing `discover_cameras()` to tag passed-in USB devices as `declared` with deterministic IDs reconciled at boot:

| Device state at boot | Result |
|---|---|
| Present and declared | Registered (or re-marked `declared` keeping name/tuning) |
| Present, no longer declared | Dropped |
| Missing | Kept offline with `declared` cleared so it can be removed |

Monitors keep their `camera_id` if a declared or printer-owned camera temporarily disappears, resuming automatically if it returns; only explicit `camera.remove` or `printer.remove` clears monitor bindings.

## Scheduling inference

New cameras start with a 15 fps placeholder until attached, updating native FPS on each 1 s tick and re-attach. Allocation is dynamic:

1. The scheduler divides the worker count by the smoothed time per frame, including camera adjustments. It reserves 20% of that capacity when using settings from a benchmark.
2. Capacity is water-filled across active cameras using max-min fairness, capped by each camera's native FPS and user `detect_fps`.
3. A free worker takes the latest frame from the most overdue camera. Sequence numbers prevent duplicate checks. Otherwise the dispatcher waits for a camera or worker.
4. After a long check, a hub using benchmark settings can catch up by four intervals at most, within each camera's rate and detection cap. It never queues old frames.

The scheduler counts each camera frame once after scoring, even when a second model checks it or several monitors share it. `checks_per_second` and `checks_per_second_minute` use the last 3 and 60 complete seconds respectively, including idle seconds. Both use the time available since startup. Only `capacity_fps` affects scheduling.

The current model keeps running while the next one loads. The scheduler then waits up to `RUNTIME_DRAIN_TIMEOUT_S` (10 s) for checks to finish. If they time out or a monitored print starts, the hub keeps the current model.

```mermaid
flowchart LR
    lat["observed latency<br/>smoothed"] --> cap["checks per second<br/>after the reserve"]
    cap --> fill["water-fill across cameras<br/>max-min fairness"]
    native["each camera's native fps<br/>held to its detection rate cap"] --> fill
    fill --> target["per-camera target fps"]
    target --> pick["free worker takes the<br/>most overdue camera"]
    pick --> fresh["grab its freshest frame<br/>never the same frame twice"]
```

Because MediaMTX bursts its buffered GOP on RTSP connect, stream FPS comes from SDP `average_rate` when available (otherwise measured after warm-up; Bambu A1/P1 MJPEG streams are always measured because the raw demuxer reports a dummy 25 fps).

The dashboard uses the HLS `EXT-X-PROGRAM-DATE-TIME` tag to find the last score at or before the picture on screen. The hub uses the video packet's timestamp when available, otherwise the capture time. WebKit rounds the native player's start time to the nearest second. The dashboard reads the segment date from the playlist to recover the fraction. If you run MediaMTX separately, keep its clock in sync with the hub's.

Capture is demand-driven: cameras stay awake only while an enabled monitor is watching or an HLS viewer is connected. If MediaMTX crashes and the supervisor restarts it, the hub re-registers all pull paths automatically once it answers.

## The defect pipeline

```mermaid
sequenceDiagram
    participant S as Scheduler
    participant V as Vision
    participant P as Platform
    participant E as Engine
    participant W as Watchdog
    participant I as Integration adapter
    participant N as Notifier adapters

    S->>P: grab the camera's freshest frame
    S->>V: transform (rotate, crop, adjust)
    S->>E: _infer_camera(camera, rgb)
    E->>P: Score the prepared view with the active detector
    P-->>E: model output
    E-->>E: combine the readings for this camera
    E-->>S: result, supports
    S->>E: _on_result(camera, frame, result, supports)
    E-->>E: defect_score, record in history, emit result (up to 5 Hz)
    E->>W: on_score(monitor, frame, score, ts, confirmed), answering the streak and whether it fired
    alt the monitor's alert rule fires
        opt automatic pause or cancel with a 3.3 model
            W-->>W: wait for another frame to confirm the defect
        end
        opt a plugin checks the alert before acting
            W-->>W: wait for its verdict
        end
        opt the checks allow a printer action on the same print
            W->>I: pause or cancel the linked printer
            I-->>W: outcome
        end
        W-->>W: emit alert event (action included)
        opt Push notifications enabled
            W->>N: send snapshot + outcome or schedule an alert-only check
        end
        W->>E: note_alert (alert into history, frame kept for the review)
        opt the printer accepted the action
            W->>I: re-read its status
        end
    else score below threshold
        W-->>W: streak and alert reset
    end
    E-->>E: consider the frame for the print's review, with its Scoring
```

[`engine/vision.py`](../printguard/engine/vision.py) prepares the camera picture for the model.

`transform` rotates the picture, crops it in the rotated coordinates and adjusts brightness, contrast and sharpness. The 3.3 models use the whole result. Light and Standard 3.2 have three more steps.

1. `squares` splits wide crops into overlapping squares (`SQUARE_OVERLAP = 0.2`, `LONGEST_RATIO = 4`). An uncropped camera uses one centre square. `/classify` tiles the supplied image.
2. `preprocess` matches torchvision's evaluation steps. It resizes the short edge with bilinear interpolation, takes a centre crop and normalises with `metadata.json`. Standard resizes to 256 pixels and crops to 224. Light resizes to 293 and crops to 256.
3. `scheduler.infer_squares` keeps the highest risk score. A non-finite output raises an inference error.

`adjust` processes frames in cache-friendly blocks (`ADJUST_BLOCK_PIXELS = 32,768`, with a 1-row border for sharpening) so float32 temporaries (~400 KB) stay inside a Raspberry Pi 5 core's 512 KB L2 cache. Brightness and contrast fuse into one multiply-add and box blur separates into row/column passes (within 1 pixel level of unfused math). Median Pi 5 timings at brightness 1.1, contrast 1.05, sharpness 0.5:

| Resolution | Whole frame (ms) | Blocked (ms) |
|---|---:|---:|
| 1280×720 | 57 | 14 |
| 1920×1080 | 137 | 32 |
| 2304×1296 | 225 | 45 |
| 3840×2160 | 642 | 146 |

Light and Standard 3.2 use a temperature-scaled sigmoid for `defect_score`. The camera's prediction changes to `failure` at `0.5`. Each monitor applies its own `effective_threshold`.

Before asking for a frame, the scheduler records which print each monitor is watching and how many times it's reset its evidence. `_on_result` checks both before counting the frame. If one monitor stops and starts again, the others on that camera can still use the result.

[`engine/history.py`](../printguard/engine/history.py) keeps 24 hours of one-minute readings and the latest 50 alerts in memory. The hub saves alert snapshots to disk with the [print reviews](#print-reviews).

### How the 3.3 models check a frame

In [`engine/detector.py`](../printguard/engine/detector.py), the first stage checks every frame. If its reading reaches the model's cut-off, the second stage checks the same frame. Otherwise the frame scores zero and stays out of the second stage's history.

Light's second stage and both stages of Standard each use a DINOv3 encoder and a separate classifier. Heavy reuses Standard's second stage as its first. [`server/inference.py`](../printguard/server/inference.py) checks each file's size and SHA-256 before loading it. The encoder runs on the hardware you choose and the classifier stays on the CPU.

Each stage keeps its previous two readings and the lowest value so far for each patch. The detector gives the latest raw score 65% of the weight and the higher of the last two 35%. It caps the result at the latest score. A single score 1.2 above the selected cut-off can trigger an alert on its own.

The dashboard gets a score from 0 to 1. At the recommended sensitivity the threshold is 0.5. Before an automatic pause or cancellation, [another frame must confirm the fault](monitoring.md#how-a-defect-becomes-an-alert) 2 to 20 seconds later. [Second opinion](notifications.md#checking-an-alert) can still dismiss the alert.

### Installing a model

`settings.model` defaults to Standard 3.3 on a new hub. Detection stays off across restarts until `settings.update` or `benchmark.apply` starts a model. The engine records this in `state.json` as `model_chosen`. Older hubs without that field load their saved model if it's installed.

`detection.loaded` is the model checking prints, or `null` if none is running. A hub can still show the camera and follow a print without a model. If a monitor needs to watch the print, the watchdog reports the gap. A missing model doesn't count as camera loss.

`models.install` asks the hub to fetch the files from GitHub Releases or a [local folder](deployment.md#installing-models-offline). The hub can resume interrupted downloads. It checks each file's size and SHA-256 before moving it into place under `DATA_DIR/models/`. Heavy and Standard share two files.

Use `models.cancel` to stop a download and `models.rescan` to check files copied into place. Files the hub can't read or verify appear in `startup_warnings` at boot. A rescan returns the updated state and sends a `warning` for those files. You can start detection during a print if no model is running.

### Running a benchmark

`benchmark.start` tests the installed 3.3 models. Pass an optional `install` list of model IDs to download first. To cancel the test, send `benchmark.cancel` with the current `run_id`.

The hub won't start a benchmark while it's checking frames, starting a print or waiting for a monitored printer to finish. If any of these happen during the test, the hub stops it. A monitor without a linked printer only blocks the test once a model is running.

The hub times the same synthetic frames on each setup with all workers busy. Timing includes rotation, cropping, brightness, contrast and sharpening. Each worker runs at least three full checks unless the round times out. The [throughput estimate](hardware.md#benchmarking-your-hub) divides the worker count by the mean seconds per check, weighted by how often the second stage ran on saved prints.

Live detection and the benchmark use the same `DetectorSession`. The hub checks each model profile on each CPU setup before timing it. When a worker starts a stage and the others are free, it can use up to four threads. The hub only does this if the stage gave identical outputs on the reference frames at both thread counts. If the extra session fails, the worker retries the frame with its usual settings.

`detection.benchmark` lists setups in order of throughput. A slower setup stays in the list if it finishes a full check sooner. The dashboard can switch between `speed`, `balanced` and `accuracy` without another run. `benchmark.apply` takes `run_id`, `candidate_id` and `priority`. Changing cameras leaves the results valid.

If you cancel or the test fails, the last completed results keep their `run_id`. On failure, `skipped` lists the reasons from the failed test. A change to the hardware, runtime, models or timing calculation invalidates saved results.

### How Standard 3.2 checks a frame

1. MobileNetV4 checks each view unless a monitor on that camera had a hit in the last two readings. Skipped views score zero.
2. TinyViT scores the remaining views. The highest score counts. Monitors on the same camera share this work.
3. For Two out of three, the watchdog keeps two flags per monitor. It needs three readings, including a hit on the latest and at least one of the previous two.
4. Before an alert, a second TinyViT checks the entire adjusted frame at 224 × 224. This check is shared too. It must reach 0.75 or the monitor's threshold if lower.

A low final score leaves earlier readings intact and doesn't start a cooldown. If the check itself errors, PrintGuard reports the error and lets the alert through. The startup benchmark times the main detector. Live latency covers all stages.

Light 3.2 and monitors with a saved consecutive count use the streak rule. Standard 3.2 checks the whole view under either rule, only when an alert is due. It skips that check during a cooldown. Changing the rule, threshold, model, camera view, linked printer or printer connection clears the history used for alerts. Single-image classification runs only the main detector.

### Selecting a verifier

The dashboard sends `monitor.verification` with the monitor `id`, the `camera_id` and `printer_id` on screen and the fields being changed.

| Field | Meaning |
|---|---|
| `verifier`, `context_plugin` | Plugin IDs. An empty string clears the selection |
| `verify`, `identify` | Whether to check for false alarms or suggest a failure type |
| `timeout_s` | Time allowed for a check, 10 to 60 seconds. The default is 20 |

The engine rejects the command if the monitor's camera or printer has changed. This stops an old tab from sharing pictures from a newly linked camera. Ordinary monitor updates and plugin commands can't select workers.

Removing a plugin or replacing it from another source clears the selection. Changing the camera, its address, the printer or its connection details also clears the selection and raises a warning naming the monitor.

The last verdict lives in memory. The suspected failure type and its description stay with the saved alert frame.

### Keeping a response with its print

Each monitor has a `Watch` that holds the cooldown, check and response for one print. The watchdog replaces it when `Printer.print_run` changes or the monitor switches to a different camera or printer. A frame only counts towards the `Watch` it was captured for.

`Printer.print_run` changes when the printer connection changes or a print starts, ends, goes back to preparing or gives way to another job. An earlier layer also counts as a restart if progress drops or reads zero. Some slicers restart the layer count for each object on the plate while progress keeps going.

With `verify` on and a printer action pending, `_respond` asks the [verifier](notifications.md#checking-an-alert) before acting or emitting the alert. The monitor stays in `responding` so its review stays open and it can't raise another alert. The cooldown lasts at least `NOTIFY_COOLDOWN_S` from the start of the check.

The wait ends with the `Watch`. PrintGuard checks the printer again before acting. If the monitor stopped watching in the meantime, the action is dropped even if detection has restarted. A camera loss pause can still take its place.

For alert-only notifications and identification without verification, the engine starts a separate task before saving the picture. This frees the response slot. An alert-only notification waits for the result. A printer action never waits for identification alone. A diagnosis can arrive before or after the picture is saved, so the engine matches it by monitor and alert timestamp.

The hub runs up to two checks at once. `timeout_s` includes queuing, preparation and the HTTP request. If the print has already ended when the check starts, the verifier only gets the original picture. On shutdown, `Watchdog.close` gives a pending alert `CLOSE_PUSH_S` to go ahead unchecked.

The context worker gets [layer data](printers.md#layer-previews-for-plugins) from a confirmed library job. The verifier receives a bounded note or picture alongside the data its own permissions allow. `PluginRuntime.check` returns a private result without store writes or effects. HTTP requests follow the `plugin.http` network policy. Only the verifier gets the response. See the [worker contract](plugin-development.md#checking-defect-alerts).

### Cooldowns and retries

An alert starts `cooldown_s`. After an unconfirmed alert, the cooldown only silences further unconfirmed alerts. Their saved snapshots still carry `unconfirmed: true` in `history.snaps` after a restart. Pausing keeps the cooldown and ending the print clears it. Notifications with the same outcome are at least 30 seconds apart per monitor. All channels run in parallel with a 30 second timeout each.

- Printer actions get up to three attempts a second apart. They share a deadline of `ACT_DEADLINE_S` plus the adapter's `slow_action_s`. Each attempt checks the original `print_run` and current monitor settings.
- After waiting for confirmation or a verifier, the watchdog reads the printer before each attempt. If the printer stops reporting a job name it gave earlier, the read fails. Each failed read uses up an attempt without sending a command. A different print ends the wait.
- `Printer.commanding` serialises commands to one printer. When the printer accepts a pause or cancellation, the watchdog increments `Watch.called_off` for every monitor on that print. Other pending actions stop.
- After a failed stop, the monitor can try again after `ACT_FAILED_COOLDOWN_S`. If the printer accepted the command but kept printing, the longer of that delay and the monitor cooldown applies.
- Standby, switching cameras, disconnects and stalls clear the detection streak. A camera outage ends an unfinished wait for a second frame.

PrintGuard attempts the printer action and sends the alert before writing to disk. Storage failures emit `error` events.

### Print reviews

[`engine/reviews.py`](../printguard/engine/reviews.py) saves selected frames in `platform.files` so they survive a restart. It scales larger pictures to 512 pixels on the shorter side. Switching `settings.feedback` to `"off"` dismisses `ready` and `queued` reviews and keeps only alert snapshots.

A review starts with the first watched frame. A pause keeps it open. It ends when the printer reports idle or error, or when you stop detection. An alert still in progress has time to save its frame first. With no printer, the monitor starts a new review every 24 hours.

| Kind | Limit | Selection rule |
|---|---|---|
| `alert` | Last 40 | Alert trigger frames (also shown in risk history). Dropping one drops its streak |
| `streak` | 60 | The flagged frames supporting an alert, including the earlier hit in a Standard vote over a gap, naming it in `alert`. Over the cap the oldest alert's whole streak goes |
| `spike` | Top 5 | Frames at or over the threshold that fired nothing, at least 1 minute apart |
| `near` | Top 5 | Highest sub-threshold scores at least 1 minute apart |
| `spaced` | Up to 19 | Reservoir-style thinning (halves and doubles interval at 20) |
| `added` | Up to 60 | Manually added from the print recording |
| `bed` | One | Optional, unscored photo from the camera or recording |

[`engine/bed_photos.py`](../printguard/engine/bed_photos.py) can wake the camera without starting detection. It waits up to `CAMERA_OPEN_WAIT_S` (25 seconds) for a fresh frame and drops it if the printer has moved on.

With reviews and `bed_photos` on, a JPEG taken before printing stays in memory for up to 30 minutes waiting for the matching print. If there's no start photo, the engine can take one when the printer reports a successful finish. See [Build plate photos](feedback.md#build-plate-photos).

`review.bed` takes a finished review ID. It captures a fresh photo, uses a recording `index` or discards the photo with `remove: true`. The `review` reply includes it under `bed`, outside the normal frame list. If removing the photo or letting it expire leaves no frames, the review changes from `ready` to `dismissed`.

To queue the photo, `review.submit` needs a `bed` object with the current photo's `id` and `state`. The usual upload limits and retries apply. The Worker accepts a single JPEG with `kind: bed`, `capture_stage` and `bed_state`. The pull script writes these rows to `bed.jsonl` separately from the defect dataset.

`sample` holds JPEGs that reached the threshold in memory. It keeps up to two for Standard's vote or `consecutive - 1` for a streak.

- When `on_score` triggers an alert, the held frames become `streak` frames. The response task can call `keep_alert` as soon as the engine yields, so it reserves the alert frame's ID first.
- A frame that drops out of the window or belongs to a broken streak can still qualify as a `spike`.
- After the first alert in a streak, repeated alerts keep only their own frames.
- An existing `spaced` frame keeps its type and gains the `alert` link. The triggering frame never counts as `spaced` too.

`spaced` and `near` wait until `Review.underway`, set once the printer reports printing past 0%, so heating and levelling (an empty bed) aren't kept. A monitor with no printer, or one whose printer hasn't answered, can't tell and starts at once.

Frames kept by `sample` or `keep_alert` include the `Scoring` values from the time of capture.

| Source | Fields |
|---|---|
| Detector | `model`, `standard_vote`, `runtime`, `tiled` (camera crop), `streak` |
| Printer | `status`, `progress` |
| Monitor | `threshold`, `consecutive`, `cooldown_s`, `on_defect` |

Each frame in `review.get` has a `detected` value. An alert, streak or spike reached the threshold. A near miss didn't. On regularly spaced frames, the saved streak records the decision before the score was rounded. A missing verdict is `null`, including on pictures added from the recording.

After a pause command, `settle` waits until the printer reports a pause before changing `pause` from `sent` to `held`. Only then can a printing or preparing status mark it `resumed`. This prevents a poll just before the printer pauses from counting as a resume. The final read supplies `device_state.outcome` for `Review.outcome`.

Storage caps at 20 prints or 200 MB across monitors (pruning oldest finished prints first, excluding `queued` prints; empty prints end `dismissed` and prune first).

When `settings.recording_days > 0`, prints also record one frame every 5 seconds into two files: appended JPEGs plus a 24-byte-per-frame binary index (time, score, offset, size) read via `read_range`, so abrupt shutdowns at worst drop the trailing entry. Recordings prune on send/ignore, after `recording_days`, on `recording.delete` or over the 2 GB total cap.

### Score history and earlier frames

Even with recording off, `sample` collects five seconds of scores at a time. It keeps the highest score, the number of frames scored and over threshold, and the latest printer status and progress. When the next interval starts it appends the previous one to `review-<id>.trace` as a line of JSON.

`settle` records the start of each pause in `Review.pauses`. For each saved frame except `streak`, `ReviewLibrary.context` looks for the nearest recording frame 15 seconds earlier (±7.5 seconds) and 60 seconds earlier (±15 seconds). It never crosses a pause. `review.get` includes their times and indices so the dashboard can show them alongside the saved frame. They stay on the hub.

### Training uploads

`review.submit` takes a review `id`, a `labels` map from frame ID to `good` or `failure`, and an optional `bed` choice. The hub sends only the selected pictures. Older dashboards used `review.send` and treated every unflagged frame as good. Changing the command prevents a mismatched dashboard and hub from silently sending the wrong labels.

The hub marks new submissions with `explicit: true`. On upgrade it holds older queued reviews for a fresh selection. Reopening a review leaves every picture unanswered, including ones added from the recording.

`submission.labels` covers the current selection. `submission.sent` keeps every frame ID the inbox has accepted for this print, even if you cancel and pick different pictures.

REST, MCP and plugins can't submit reviews. [`engine/feedback.py`](../printguard/engine/feedback.py) sends one picture per HTTP request to the [Worker](../feedback-worker).

- The first regular print frame the inbox accepts carries the gzipped score trace in a multipart request. The hub doubles the interval until the trace fits in 32 KB. It deletes the trace once the print has been sent.
- The Worker still accepts up to two `context` parts from older hubs.
- `X-Frame` uses the saved `Scoring` values or the current monitor rule when those values are missing. It includes `outcome`, `alert`, `action` and `resumed` when known. Fields after the original ten are optional so older hubs can still upload. The Worker saves them as R2 custom metadata and `pull.py` copies them into `frames.jsonl`.

| `status` | Meaning |
|---|---|
| `running` | Print currently in progress |
| `ready` | Finished and waiting for review |
| `dismissed` | Empty or dismissed when feedback was switched off |
| `skipped` | Upload cancelled by user |
| `queued` | Uploading, waiting to retry or awaiting a fresh selection after an update |
| `sent` | Upload finished and the inbox accepted at least one picture from this selection |

The Worker uses one Durable Object to enforce the limits. The hub retries failed uploads at `retry_at`, after six hours if there's no retry time or after a minute if it's already passed.

The hub tries pictures over 150 KB once more at 384 pixels. It skips any that are still too large, missing or rejected. If it skips the whole selection, the print returns to `ready` with an error and keeps its score history.

The first upload registers a hub token. Other uploads wait for registration. The public half of the token appears in `feedback_hub`.

## Failing safely

[`monitors.monitor_watching`](../printguard/engine/monitors.py) decides whether a monitor should check a print. A missing model stops inference, but the print still holds up automatic updates.

| Linked printer state | Watched? | Reasoning |
|---|---|---|
| Monitor switched off | No | Auto-detect off, or stopped by hand |
| Started by hand | Yes, unless `paused` | Watches before the print and while it's preparing, never during a pause |
| No printer linked | Yes | Nothing to gate on |
| No poll received yet | Yes | Fail safe until confirmed idle |
| `printing` | Yes | Print in progress |
| `preparing` | No (standby) | Heating, homing and levelling before the part starts |
| `idle`, `paused`, `error` | No (standby) | Positively not printing |
| `offline`, `unknown`, unreachable | Last known state | Mid-print dropout keeps watching; powered-off idle printer stays on standby |

Only a positive "not printing" puts a monitor on standby, and only positive "printing" wakes it (`Printer.observe` persists the last known state across restarts). A start or stop by hand is `override`, which `monitors.settle_override` hands back to Auto-detect once the two agree: a start once the part starts printing or the print pauses, a stop once it ends. It runs after every command, on boot and after every printer read, and never changes whether the monitor is watched. A monitor without a printer folds `override` into `enabled`, so the dashboard, REST and Home Assistant all start and stop detection the same way. Manual commands refresh printer state immediately via `Watchdog.refresh` (serialised against polls so stale polls can't overwrite fresh state).

```mermaid
stateDiagram-v2
    direction LR
    [*] --> Watching
    Standby --> Watching: positively printing
    Watching --> Standby: positively not printing
    Watching --> Faulting: fault
    Faulting --> Watching: recovered
    Faulting --> Warned: held for the grace period
    Warned --> Watching: healthy for the recovery hold
    note right of Warned
        Still watching. A warning
        never stands inference down.
        Faulting again while warned
        stays one warning.
    end note
```

The watchdog warns if a model isn't running, a camera is missing or offline, or a printer stops reporting. While a model is running it also checks for stalls (no completed inference for 30 seconds) and low coverage (under 90% frame delivery over 10 minutes).

Standby monitors forget prior camera faults so the next print gets a fresh grace period, and so does a print swapped in while the camera is down. A monitor with `pause_on_camera_loss` pauses its printer when an offline, stalled or missing camera is first announced, through the same retries as a defect pause. It never resumes the print, and after an outage it keeps the camera capturing, though nothing is inferred on it, and sends a recovery once the camera has held online for `RECOVER_HOLD_S`.

Fault warnings (both dashboard toasts and push notifications) wait for `settings.fault_grace_s` (default 120 s, clamped 30 to 900 s), repeat every 30 minutes while unresolved, and suppress flapping by doubling recovery hold times from 1 minute up to 15 minutes. Camera re-attach runs on its own timer so longer grace periods never slow down recovery. A stall that transitions into a disconnect consolidates into one fault. Nothing in the alert path uses silent `except: pass`.

All background loops run under `Engine._repeat`, catching exceptions, emitting throttled `error` events (every 30 s) and retrying 1 second later.

Watchdog constants ([`engine/watchdog.py`](../printguard/engine/watchdog.py)):

| Constant | Value | Purpose |
|---|---|---|
| `DEVICE_POLL_S` | 5 s | Printer poll interval (parallel, non-overlapping per printer) |
| `WATCH_TICK_S` | 2 s | Health evaluation cadence |
| `GRACE_DEFAULT_S`, `GRACE_MIN_S`, `GRACE_MAX_S` | 120 s, 30 s, 900 s | Fault grace period default and bounds |
| `REPEAT_EVERY_S` | 1800 s | Reminder interval for standing faults |
| `RECOVER_HOLD_S`, `FLAP_HOLD_MAX_S` | 60 s, 900 s | Recovery hold duration and flap backoff cap |
| `STALL_GRACE_S` | 30 s | Time without inference before counting as stalled |
| `COVERAGE_WINDOW_S`, `COVERAGE_MIN` | 600 s, 0.9 | Unstable-feed coverage window and floor |
| `RESTART_AFTER_S`, `RESTART_COOLDOWN_S` | 15 s, 60 s | Camera re-attach trigger and cooldown |
| `ACT_ATTEMPTS`, `ACT_RETRY_S` | 3, 1 s | Printer action retries and spacing |
| `ACT_DEADLINE_S` | 45 s | Total retry budget (plus adapter `slow_action_s`) |
| `CLOSE_PUSH_S` | 5 s | How long a stopping hub gives an alert that was waiting on a check |
| `ACT_FAILED_COOLDOWN_S` | 30 s | Retry floor after a failed/unconfirmed stop |
| `NOTIFY_COOLDOWN_S` | 30 s | Minimum gap between same-outcome defect pushes, and between a monitor's checks |

Engine and scheduler constants ([`engine/engine.py`](../printguard/engine/engine.py), [`engine/scheduler.py`](../printguard/engine/scheduler.py)):

| Constant | Value | Purpose |
|---|---|---|
| `STATE_TICK_S` | 1 s | State broadcast, print settlement, review uploads, notice collection |
| `REATTACH_EVERY_TICKS` | 10 | Retry cadence for unattached cameras |
| `RESULT_EVENT_INTERVAL_S` | 0.2 s | Per-monitor `result` throttle (5 Hz) |
| `REQUEST_TIMEOUT_S` | 15 s | Default `engine.request()` timeout (extended per command by `_time_allowed`: +`slow_action_s` and `READ_BACK_S` for printer commands, `CAMERA_OPEN_WAIT_S` for `camera.add`, 4× for `printer.cameras.refresh`, and drain + load allowance for model/runtime switches) |
| `READ_BACK_S` | 5 s | Post-command printer state read-back timeout |
| `CAMERA_OPEN_WAIT_S`, `CAMERAS_OPENED_IN_TURN` | 25 s, 4 | First-frame wait and refresh multiplier |
| `CAMERA_SETTLE_S` | 10 s | Wait before replacing an opening printer camera |
| `RUNTIME_LOAD_ALLOWANCE_S` | 60 s | Model load/benchmark budget after drain |
| `RECENT_EVENTS_MAX` | 100 | Ring buffer size for `recent_events()` |
| `UPDATE_CHECK_INTERVAL_S`, `UPDATE_RETRY_S` | 86400 s, 900 s | Daily update poll and retry after failure |
| `RUNTIME_DRAIN_TIMEOUT_S` | 10 s | Max wait for in-flight inferences on runtime switch |
| `NOTIFY_TIMEOUT_S` | 30 s | Per-channel notification timeout |
| `LOOP_RETRY_S`, `FAILURE_REPORT_EVERY_S` | 1 s, 30 s | Background loop retry wait and error throttle |
| `FEEDBACK_RETRY_S`, `FEEDBACK_RECHECK_S` | 21600 s, 60 s | Review upload retry intervals |
| `LATENCY_SMOOTHING` | 0.25 | EMA weight for latency tracking |
| `IDLE_POLL_S` | 0.25 s | Max dispatcher idle sleep |
| `STALE_RETRY_S` | 0.1 s | Retry delay after no new frame or inference error |
| `ERROR_THROTTLE_S` | 30 s | Per-camera inference error throttle |

## REST, MCP and MQTT

REST, MCP and the MQTT bridge all stay thin so they can't diverge from the dashboard:

- [`engine.request()`](../printguard/engine/engine.py) correlates `req_id` responses into async request/reply; `engine.snapshot()` encodes a camera's latest frame.
- [`server/api.py`](../printguard/server/api.py) mounts `/api/v1`, verifying bearer tokens and scopes *before* reading request bodies. Writes and history go through `engine.request()`; reads pull directly from `public_state()` (stripping plugin stores and token lists), `monitor_snapshot()`, `snapshot()`, `classify()` and `recent_events()` (last 100 alerts/warnings/errors, excluding noisy `device` events and command errors). Print uploads/downloads stream via [`server/prints.py`](../printguard/server/prints.py).
- [`server/mcp.py`](../printguard/server/mcp.py) builds tools from the REST app via `FastMCP.from_fastapi` (calling REST in-process using a per-boot internal token), swaps binary endpoints for native image tools (`get_camera_frame`, `get_monitor_snapshot`, `classify_frame`), and filters visible tools by token scope.
- [`server/mqtt.py`](../printguard/server/mqtt.py) subscribes via `add_sink`, publishes Home Assistant MQTT discovery payloads per monitor and routes inbound switches/buttons through `engine.request()`. All payload generation is pure, wrapped in an auto-reconnecting `aiomqtt` session.

See [API & MCP](api.md) for routes, scopes and MQTT topics.

## Plugins

The engine itself never executes third-party code. [`engine/plugins.py`](../printguard/engine/plugins.py) handles fetching (GitHub commits or zips), manifest validation, SHA-256 hashing and catalogue verification. `PERMISSIONS` is the single source of truth enforced identically on both hub and browser sides.

```mermaid
flowchart LR
    engine["engine (state, commands)"] -- "permitted state" --> panel & page & worker
    panel["plugin.js<br/>plugin-sandbox.html<br/>opaque-origin iframe"] -- "node tree + effects" --> ui["UI draws it"]
    page["panel.html<br/>plugin-panel.html<br/>opaque-origin iframe"] -- "its own markup, or a node tree + effects" --> ui
    worker["worker.js<br/>QuickJS in wasm<br/>no fs, no sockets, fuel-capped"] -- "effects" --> runtime["hub runtime checks them"]
    runtime -- "checked effects" --> engine
    ui -- "checked effects" --> engine
```

Browser sandboxes (`web/public/plugin-sandbox.html` and `plugin-panel.html`) are mounted via [`sandboxFrame`](../web/src/plugins.ts) with `default-src 'none'` and four layers of containment:

| Layer | What it prevents |
|---|---|
| `frame-src 'self'` in `web/index.html` | Navigating an iframe to external origins or `data:`/`blob:` pages |
| Destroying the iframe on a second `load` event | Staying alive after navigating to another hub URL |
| One-time `MessagePort` transfer at boot | A replaced document receiving state updates |
| SHA-256 CSP script hash (no `'unsafe-inline'`/`'strict-dynamic'`) + `blob:` execution for panel scripts | Remote script loading, and nested iframes recovering deleted WebRTC constructors |

Editing the inline bootstrap script in either sandbox HTML file requires updating its CSP hash (logged by the browser console).

Plugin effects are checked at the sandbox edge before hitting `engine.handle()`, so by the time a command enters the engine it looks identical to one from the dashboard. Plugin source code isn't broadcast on the 1 s `state` tick; tabs fetch it on demand via `plugin.code` (ignoring replies whose `req_id` doesn't match).

Hub routes mount at `/plugins/<id>/` (invalid status/headers return `502` and disable the plugin). `gate` plugins intercept all other HTTP requests and WebSocket handshakes except `/api/health` and their own routes, caching `true` for 10 s per request signature and failing closed if crashed, permission-paused or corrupt at boot.

Plugin store writes use key-level diffs (`{"written": {...}, "removed": [...]}`) so UI and worker halves never overwrite each other's keys; unchanged writes are no-ops, and rapid writes coalesce within 1 s. Booting with `PRINTGUARD_PLUGINS=off` disables all plugins on both hub and UI.

## Updates and bug reports

[`engine/updates.py`](../printguard/engine/updates.py) checks GitHub releases on boot and every 24 hours (retrying after 15 minutes on failure) while `settings.update_check` is on. Only the lightweight `update` summary (`current`, `latest`, `available`, `download`, `checked_at`, `releases_url`, `ready`) rides in `state`; full release notes fetch on demand via `update.releases` (with `files_url` to resolve relative links).

The desktop app uses [Velopack](https://velopack.io) through `platform.updater` in [server/desktop.py](../printguard/server/desktop.py). It reads `releases.osx.json` or `releases.win.json` from GitHub. CI sets `PRINTGUARD_UPDATE_FEED` to a local feed to test upgrades.

1. With `settings.auto_update` on (the default on new installs), the app downloads a newer release unless it matches `settings.skipped_version`. It downloads a delta when the previous version is installed.
2. The dashboard offers `update.ready` once per version. `update.install` starts installation immediately and downloads the update first if necessary.
3. If automatic installation stays on, the engine waits one hour (`UPDATE_INSTALL_GRACE_S`). It waits longer for benchmarks, model downloads and monitored prints, including paused prints and jobs still preparing.
4. The app hands the release to Velopack and follows its normal shutdown path. Velopack swaps the bundle and restarts the app. It doesn't apply a pending update at launch, so skipped releases stay skipped.

`settings.whats_new_seen` is the last version whose highlights the dashboard has shown. A hub with no saved state starts at its own version, so only a hub that was updated sees them. On its first snapshot, after the introduction, the dashboard opens a What's new dialog with every release in `WHATS_NEW` ([`web/src/guide.tsx`](../web/src/guide.tsx)) newer than that and not newer than the running version, then sets it to the running version. It takes priority over the update offer.

[`engine/reports.py`](../printguard/engine/reports.py) only sends a bug report when you submit one. It uses `platform.http` to send one Sentry feedback envelope. There's no Sentry SDK or automatic telemetry.

The report includes your description, optional email and attachments, the dashboard URL, user agent and viewport, recent engine and dashboard logs, and a redacted copy of the configuration and diagnostics. It omits the MQTT address and login, theme, layout and active filename. `report.bundle` gives you the same redacted files in a zip to check or attach to a GitHub issue.

## Logging

[`engine/logs.py`](../printguard/engine/logs.py) configures one shared logger for Docker and desktop apps (writing to stdout, a 2 MB × 3 rotating `LOG_FILE` on desktop, and a 400-line in-memory ring buffer; desktop webview logs forward over a queue). Every formatted line and traceback runs through the credential scrubber. Alerts, warnings, errors and lifecycle milestones log at `INFO`; `device` updates, manual actions and camera disconnects log at `DEBUG`. Uvicorn shares the same handlers. The frontend keeps a matching ring buffer in [`web/src/log.ts`](../web/src/log.ts).

## Configuration

User settings live in `state.json`, and deployment variables are in [Deployment](deployment.md#environment-variables). These remaining environment variables are for development, packaging and testing:

| Variable | Purpose | Default |
|---|---|---|
| `STATIC_DIR` | Built frontend directory | `web/dist` |
| `MEDIAMTX_BINARY` | MediaMTX binary (`>= 1.19.0`) supervised by the hub with random per-boot API/read credentials (unset = use external MediaMTX) | Unset |
| `MEDIAMTX_CONFIG` | MediaMTX config file (hub appends its login as the 2nd `authInternalUsers` entry, so custom configs must define exactly 1 entry there) | `mediamtx.yml` |
| `MEDIAMTX_API`, `MEDIAMTX_RTSP`, `MEDIAMTX_HLS` | MediaMTX endpoints (external MediaMTX using `mediamtx.yml` needs a user with `api` + `read` credentials embedded in all three URLs; logins are scrubbed from logs/reports) | `http://localhost:9997`, `rtsp://localhost:8554`, `http://localhost:8888` |
| `UPDATE_ASSET` | Release installer asset name (marks hub as desktop app) | Unset (set in desktop builds) |
| `PRINTGUARD_VARIANT` | Image variant suffix appended to `host` | Empty |
| `APP_ICON` | Native notification icon path (Windows desktop app) | Unset |
| `PRINTGUARD_DEBUG_PORT` | Exposes WebView2 DevTools port for Windows launch tests | Unset |
| `PRINTGUARD_UPDATE_FEED` | Folder holding a Velopack feed the desktop app updates from instead of GitHub releases, for CI's upgrade test | Unset |
| `MEDIAMTX_BUNDLE`, `PRINTGUARD_ICON` | Exported by `packaging/build.sh` for PyInstaller | Set by build |
| `APPLE_SIGNING_IDENTITY`, `APPLE_API_KEY`, `APPLE_API_KEY_ID`, `APPLE_API_ISSUER` | macOS signing (`build.sh`) and notarisation (`notarise.sh`) | Unset |
| `PRINTGUARD_URL`, `PW_PORT`, `PRINTGUARD_CAMERA_HOST`, `PRINTGUARD_CDP`, `PRINTGUARD_LOG`, `PRINTGUARD_SEEDED` | Launch and upgrade test harness settings (`PRINTGUARD_SEEDED` is the file the upgrade seed writes and its check reads) | `PW_PORT=4180`, `PRINTGUARD_CAMERA_HOST=127.0.0.1` |
| `R2_ACCOUNT_ID`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY` | R2 credentials for `feedback-worker/pull.py` | Unset |

## Repository layout

```
printguard/
  engine/            core engine (all decisions, no direct I/O outside Platform)
    engine.py        command handlers, events, state snapshot and background loops
    platform.py      Platform, FrameSource, FileStore and PluginRuntime protocols
    registry.py      cameras, printers, prints, tokens and plugins registries
    bounds.py        numeric clamping (rejects NaN, Infinity, strings and booleans)
    settings.py      settings validation on updates and startup
    appearance.py    theme, custom themes, glass and layout state
    cameras.py       camera defaults, clamping and WebRTC URL helpers
    monitors.py      monitor config and watching/standby gating
    printers.py      printer validation, heater limits and preheat presets
    prints.py        print library metadata, format checks and tagging
    gcode.py         G-code / bgcode / 3mf metadata, thumbnails and temperature shifting
    layers.py        current layer text and top-down toolpath previews
    verification.py  private checks for alerts and suspected failure types
    benchmark.py     hub throughput and model recommendations
    detector.py      two-stage scoring and sensitivity
    scheduler.py     max-min fair inference scheduler
    vision.py        image transforms, preprocessing, square tiling and scoring
    history.py       in-memory risk buckets and alert log
    reviews.py       per-print frame selection and recording index
    bed_photos.py    optional build plate photos for review
    feedback.py      background uploader for reviewed training frames
    watchdog.py      streaks, printer pause/cancel retries, notifications and health checks
    tokens.py        scoped bearer token hashing and verification
    credentials.py   secret redaction and merge-back on config edits
    updates.py       GitHub release checks and changelog fetching
    reports.py       anonymous bug reports and diagnostics zip builder
    logs.py          unified scrubbed logging and in-memory ring buffer
    plugins.py       plugin fetching, manifest validation, hash pinning and permissions
    oauth.py         PKCE OAuth flow for plugins
    sockets.py       managed WebSockets for plugins
    urls.py          browser-extension-style URL match patterns
    integrations/    printer adapters (OctoPrint, Klipper, Creality, Elegoo, FlashForge, PrusaLink, Bambu Lab, Ultimaker)
    notifiers/       alert adapters (ntfy, Pushover, Telegram, Discord, native desktop)
    adapters.py      shared adapter base contract
  server/            hub runtime (FastAPI, MediaMTX, LiteRT/ONNX Runtime, PyAV, QuickJS)
    app.py           FastAPI routes, WebSockets, HLS proxy, host/origin and plugin middleware
    platform.py      hub Platform implementation
    public_network.py DNS-pinning public-only client for plugins without net:local
    benchmark.py     isolated hardware tests and saved results
    model_store.py   model downloads and verification
    inference.py     model loading, runtime selection and worker benchmarking
    events.py        per-WebSocket event queue with state/result conflation
    publish.py       RTSP publisher for browser, MJPEG, USB and Bambu feeds
    state_file.py    atomic background state persistence and corruption recovery
    api.py           scoped REST API (/api/v1)
    mcp.py           MCP server derived from REST routes + image tools
    prints.py        streaming print library uploads and downloads
    mqtt.py          Home Assistant MQTT discovery bridge
    plugins.py       QuickJS WASI worker sandbox via wasmtime
    runtime/         vendored quickjs-ng WASI binary
    mediamtx.py      MediaMTX client and child-process supervisor
    bambu_camera.py  Bambu A1/P1 port-6000 chamber camera reader
    desktop.py       macOS and Windows system-tray desktop wrapper
web/                 React + Tailwind dashboard (presentation only)
  src/               store, WebSocket client, router and UI components
  public/            plugin-sandbox.html, plugin-panel.html, guide screenshots and icons
  launch/            end-to-end Playwright launch and upgrade tests
  tests/             Playwright tests for sandbox, dashboard, a11y and Markdown rendering
  screenshots/       Playwright screenshot generator for docs/assets
  scripts/           static plugin permission linter
feedback-worker/     Cloudflare Worker + R2 training inbox and pull script
plugins/             official plugins, catalogue.json, plugin.d.ts, schema.py and pin.py
models/              model licences and notices
scripts/             check detector files and prepare the model release
tests/               pytest suite (engine simulation, adapters, hub, plugin sandbox) and saved_states/ from earlier releases
packaging/           PyInstaller spec, build.sh (PyInstaller, then Velopack's vpk), notarise.sh, macOS entitlements, Windows config and the SignPath artifact configuration
templates/           Unraid Community Applications template
ca_profile.xml       Unraid Community Applications maintainer profile
docs/                documentation pages and generated screenshots
.github/workflows/   CI, release automation and issue lifecycle workflows
.github/actions/     SignPath signing, shared by CI and the release
Dockerfile           multi-stage production image with MediaMTX and built UI
docker-compose.yaml  default Docker Compose setup
mediamtx.yml         bundled MediaMTX config
pyproject.toml       package metadata, dependencies and single version source
LICENSE.md           GPL-2.0 licence
THIRD_PARTY_NOTICES.md bundled third-party notices
```
