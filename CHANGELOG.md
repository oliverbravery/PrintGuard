# Changelog

I use each version's entry here as its GitHub release notes. I follow [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [3.3.0] - 2027-01-01

The models are separate downloads. You can [copy your 3.2 model across](docs/deployment.md#installing-models-offline) before updating or download and select a model under Detection in Settings. Check it's running before your next print.

### Added

- [Benchmark your hub](docs/hardware.md#benchmarking-your-hub) to see how many frames a second it can check with each model. You can run it before adding a camera.
- Heavy caught 79.6% of failures on my saved prints.
- Set the sensitivity for each 3.3 model in your monitor's Tune tab. You can see what percentage of good prints each setting flagged.

### Changed

- Standard 3.3 caught 39.6% more failures than Standard 3.2 and flagged 42.1% fewer good prints on my saved prints.
- Light 3.3 caught 50.5% of failures on the same prints. Light and Standard 3.2 are still under Previous models.
- One frame can trigger an alert on the 3.3 models. PrintGuard needs [a second frame](docs/monitoring.md#how-a-defect-becomes-an-alert) to confirm a failure before pausing or cancelling. If the camera drops out before then, it needs two fresh frames. History shows which alerts went unconfirmed.
- After waiting for a frame or plugin, PrintGuard checks the same print is still running. If the job name disappears, it retries and sends no command unless the same name comes back.
- The hub downloads the models you choose from GitHub Releases and keeps them in your data folder. All three 3.3 models are [built with DINOv3](models/LICENSE.md).
- The hub still starts if a model file is damaged or unreadable. You can download that model again under Detection in Settings.
- [Live and Last minute](docs/hardware.md#live-speed) show how many frames a second your hub checked across all cameras.
- [Review](docs/feedback.md#reviewing-a-print) shows what PrintGuard detected. Only pictures you label and send go to training. After updating, you may need to check queued prints again.
- The risk bar and graph follow the video, even when playback falls behind.
- When one camera has a frame ready, PrintGuard can use spare CPU cores to check it sooner.
- Automatic desktop updates wait for benchmarks and model downloads to finish.

### Removed

- I removed Legacy. If you used it, I've kept your threshold, consecutive count and runtime for Light 3.2.

## [3.2.0] - 2026-12-27

### Added

- Second opinion lets you use a vision model to check for false alarms. If it dismisses an alert, your print carries on and you won't get a notification. You can still see the alert in History.
- You can ask Second opinion to suggest what went wrong without letting it dismiss alerts. You'll see the suspected cause in History, MQTT and notifications that waited for the check.
- Each monitor can wait 10 to 60 seconds for a check. If the model's unsure or the check fails or times out, PrintGuard goes ahead as usual. Fault warnings never wait.
- For supported prints started from the library, a plugin can compare the camera picture with the current layer. Choose a layer plugin and a verifier in Configure.
- You can include a labelled build plate photo in a review. Take one after removing the print, pick one from the recording or turn on automatic suggestions under Storage in Settings.
- Under Detection in Settings you can compare Standard, Light and Legacy with Obico 2023 and 2025 on the same prints. Switch between lines and bars or look at one defect type at a time.

### Changed

- I made Standard the default on new installs. I replayed 268 prints and it caught 26 of 47 failures, up from 18 with the previous version. It flagged 7 of 221 good prints, down from 25.
- Standard can now alert when the latest frame and one of the previous two reach your threshold. It checks the whole view before acting.
- Upgrades keep your threshold and consecutive count. If you're on 3.x, you keep your model too. Upgrading from 2.x switches you to Standard.
- In What's new you can compare the new Standard with Standard 3.1 and Light, then switch models. On the next page you can apply my recommended threshold of 0.85 and Two out of three to all monitors. To change just one, open Tune.
- I rewrote the setup guide and plugin instructions. Review now lists the pictures and print details you'll share when you click Send.
- I limited the number of storage requests the training inbox can make over 32 days. If it reaches the limit, your hub keeps the frames and tries again after midnight UTC.

### Fixed

- If you change the detection model and runtime in quick succession, PrintGuard now runs the model shown in Settings.
- Editing a printer's connection resets its defect count. The dashboard warns you if changing a camera or printer switches off a monitor's verifier.
- A frame from a previous print can no longer stop the next one, even if the print changes while PrintGuard is capturing or checking the picture.
- Starting another print clears pending pauses and cancellations. PrintGuard recognises a reprint of the same file when the layer number goes backwards and progress drops or reads zero.
- Switching off detection or choosing Alert only stops retries. If the printer rejected a command, the notification tells you which one failed.
- If a printer refuses to cancel and the camera then drops out, PrintGuard still tries to pause the print if you've enabled that option.
- Once a printer accepts a pause or cancellation, other monitors watching the same print won't send the command again.
- PrintGuard skips a file upload if you remove the printer, change its connection, delete the file or assign it to another printer before the upload starts.

### Security

- I updated parse5 to 8.1.1 to fix a crash when the plugin linter reads malformed HTML.
- I updated Vite in the dashboard and feedback worker and patched semver in the feedback worker.

## [3.1.1] - 2026-12-09

### Changed

- The bundled MediaMTX is updated to 1.22.1, which fixes a crash with WebRTC cameras that send audio.

### Fixed

- Auto-detect waits for the first layer on Klipper, Bambu Lab and Ultimaker printers, and for a Creality's self-test to finish, so the empty bed isn't watched while they heat, home and level. The API, Home Assistant and plugins show those printers as `preparing`.
- Klipper toolchangers such as the Snapmaker U1 show and preheat the nozzle of the toolhead in use.

## [3.1.0] - 2026-12-04

### Added

- The desktop app installs its own updates, downloading each release in the background and asking before it restarts. If you don't answer it installs once no monitor is watching a print. It's on for new installs, and you can turn it on under Settings, in Updates. This is the last release you need to download by hand.
- Each monitor's Control tab can start and stop detection by hand, in place of Watch this monitor in the Configure tab. With a printer linked, an Auto-detect switch beside it starts detection when the printer starts printing and stops it when the print ends, and a stop by hand lasts until the print ends. API and MCP tokens with the control scope can start and stop it too.
- Monitors can pause their printer when the camera has been offline or frozen for longer than the fault grace period, switched on in the monitor's Tune tab.
- Prints kept for review keep every frame of the streak that set off an alert, and up to five spikes that scored over the alert threshold without setting one off. Flagging an alert on the review page flags the frames that built up to it too.
- Frames sent for training note what was true when they were scored, such as the model, the alert settings and the printer's progress, along with how the print ended and whether a print PrintGuard paused was resumed. [docs/feedback.md](docs/feedback.md#whats-sent) lists all of it.
- FlashForge's Adventurer 5M, 5M Pro and AD5X connect on stock firmware over their local HTTP API, so a defect pauses the print and you can preheat them and send them G-code. The integration is experimental.
- The dashboard shows each release's highlights once after you update, and you can open them again under Settings, in Updates.
- Picking a detection model shows how much of each kind of failure it flags, such as spaghetti and first-layer failures.
- The printer state in the API and plugins has an `outcome` saying how the last print ended (finished, cancelled or error) where the printer says.
- Frames sent for training go with up to two smaller frames from the recording about 15 and 60 seconds earlier, shown beside each frame on the review page, and the first frame carries the print's risk score every five seconds.

### Changed

- The Windows download is an installer that needs no admin rights, `PrintGuard-windows-x64-Setup.exe`. The portable zip is still on every release.
- The Standard and Light detection model weights are now dual-licensed under `AGPL-3.0-only` and a commercial licence (see [models/LICENSE.md](models/LICENSE.md)), with an exception so self-hosted PrintGuard continues to bundle and run them under `GPL-2.0-only`. PrintGuard itself and the Legacy model remain under `GPL-2.0-only`.
- Light has been retrained on the frames you've sent from your prints. It catches as many failed prints as Standard in my tests, 10 of 20 where it used to catch 5, with no false alarms on the 70 good prints. It's the same size and speed as before.
- Light is the default model for new installs. If you're already set up your choice is kept, and you can switch any time under Settings, in Detection.
- Regular frames and near misses wait until a linked printer reports it's past 0%, so the empty bed while it heats and levels isn't kept.
- Klipper reads as 0% through a print until the first extrusion, where it used to count the start code and thumbnails.
- In Home Assistant the Enabled switch is called Auto-detect and only shows on monitors with a printer, and every monitor has a Detection switch that starts and stops detection. An automation that flips Enabled on a monitor without a printer needs to use Detection.

### Fixed

- The Windows app no longer crashes at launch on ARM PCs, such as Snapdragon laptops and Windows VMs on Apple silicon Macs.

## [3.0.1] - 2026-11-23

### Changed

- The bundled MediaMTX is updated to 1.21.4, which fixes the video headers it writes for some H.265 cameras.

## [3.0.0] - 2026-11-23

### Added

- Two new detection models, **Standard** and **Light**, trained on over 9,000 real frames submitted by the community. Tested on 30 hubs none of the models had seen before, Standard catches 10 of 20 failed prints compared to 1 of 20 for the old dissertation model, with the same single false alarm out of 70 good prints. You can pick a model during first-run setup or switch any time under **Settings** -> **Detection**, which also charts them against Obico's open models. Full details on how the new models were trained and benchmarked are in [this blog post](https://oliverbravery.uk/blog/rebuilding-printguards-brain).
- Plugins now get their own rows in the fleet list, and can render cards with an image, title and buttons in the dashboard's native style.
- Plugins can declare a `min_printguard` version in their manifest so older hubs refuse to install ones they can't run (Spotify 1.1.0 now requires 3.0.0).

### Changed

- Full dashboard redesign. Your fleet sits in a side list like every other page, and selecting a monitor puts its live feed, risk score and printer controls front and centre beside it. Prints, Cameras, Printers and Settings each move onto their own full pages instead of cramped dialogs.
- Standard is now the default model after updating. Because it's around 5x heavier on CPU than the old model, switch to **Light** (or **Legacy**) in Settings if your host's capacity readout drops below what your cameras need.
- The inference runtime picker has moved from **Advanced** into **Settings** -> **Detection**.
- Creality and Ultimaker integrations are no longer marked experimental.
- Monitor settings and end-of-print review now live in **Configure** and **Review** tabs on each monitor. Reviewing a print is simpler too: just flag the frames where something went wrong instead of answering a separate pass/fail question for the whole print, and you can opt in or out during first-run setup.
- Printer model is now set once on the printer itself instead of being asked on every review, and clicking **Ignore** on a review deletes its kept frames and recording to free up disk space.
- The Docker image and desktop apps are roughly 45 MB larger to bundle the new models.
- A print is kept and recorded for review from the moment its monitor starts watching, even when the linked printer can't be reached.

### Removed

- Classification results and `last_result` no longer include `distances` or `margin`, and `result` events no longer include `margin` (those were specific to Legacy's prototype classifier). Read `defect_score` instead.

### Fixed

- The dashboard and its camera feeds work behind a proxy that serves the hub under a path, such as Home Assistant Ingress.

## [2.6.7] - 2026-11-14

### Added

- Creality's K1, K2, Ender-3 V3, Hi and CR-10 SE connect on stock firmware over their local WebSocket, so a defect pauses the print and you can preheat them and send them G-code. Thanks to @JohnSt99.

### Security

- dnspython is updated to 2.9.2 for an advisory about excessive memory and CPU use.
- OpenTelemetry, which the MCP server depends on, is updated to 1.45.2 for an advisory that let a crafted trace header take quadratic time to parse.

## [2.6.6] - 2026-11-07

### Fixed

- Brightness, contrast and sharpening take about a quarter of the time on a Raspberry Pi 5 with a high-resolution camera. Thanks to @JohnSt99.
- An Ultimaker that has finished a print shows as idle while it waits for you to confirm the bed is clear, instead of printing at 0%. Thanks to @tsaman01.

## [2.6.5] - 2026-11-04

### Added

- Starting a print from the print library shows the printer's camera first, so you can check the build plate is on and the bed is clear.
- A camera crop can be freeform, up to 4 to 1, so the model watches the whole bed of a wide camera. A wide crop is scored as overlapping squares and takes that many times the work. Crops stay square by default, since square ones tend to detect better. Thanks to @advgiraffe.
- Each print is recorded, one frame every 5 seconds, so you can scrub through it when you review it and add frames PrintGuard didn't pick. Recordings are deleted once you send or skip the print, or after 7 days, and the Storage tab in Settings lists them with their sizes. Thanks to @advgiraffe.
- The review sheet counts the frames you have chosen against the 60 a day the training inbox takes.
- Ultimaker printers, from the Ultimaker 3 to the S7 and Factor 4, connect over their local API, so a defect pauses the print and the printer's camera is added for you. Thanks to @tsaman01.

### Changed

- A print you skip with Not this print is listed as reviewed, not sent. Thanks to @jsbrich.
- The bundled MediaMTX is updated to 1.21.3, which handles H.264 cameras that send recovery points instead of keyframes.

### Security

- Authlib and joserfc, which the MCP server depends on, are updated past 11 advisories in how they check signed tokens, one of them critical.
- dnspython is updated to 2.9.1 for an advisory that let a crafted DNS name use excessive CPU.

## [2.6.4] - 2026-10-27

### Added

- The review sheet has a button to leave every frame out at once, so you can send just the few you pick. Thanks to @jsbrich.
- Telegram alerts can go to a topic in a forum group. Thanks to @Gleb1982.

### Changed

- The review sheet asks whether a print finished without any problems, so it's clear a print you rescued and resumed counts as one that went wrong. Thanks to @jsbrich.
- The image runs on Python 3.14.
- The bundled MediaMTX is updated to 1.21.2, which drops the stray SEI units some TP-Link Tapo cameras send and fixes several RTSP and RTMP disconnects.
- The image's UI is built on the current Node 26 image, and releases with current versions of the GitHub Actions they use.

### Security

- The MCP server is updated past advisories in how FastMCP authorises tool calls and how OpenTelemetry parses trace headers.
- DOMPurify, which cleans the plugin READMEs the dashboard shows, is updated to 3.4.17 for three advisories.

## [2.6.3] - 2026-10-21

### Fixed

- The live view of a camera PrintGuard transcodes, such as MJPEG over HTTP, no longer sends every frame as a keyframe, so it uses a fraction of the bandwidth. Thanks to @solnqq7-gif.

### Security

- The MCP server is updated past an advisory that let a client exhaust the hub's memory by opening sessions without end.
- Pillow is updated to 13.0.0 for 25 advisories in its image decoders, and certifi drops the emSign root certificates whose intermediate keys were compromised.

## [2.6.2] - 2026-10-10

### Fixed

- The live view of a camera PrintGuard transcodes, such as MJPEG over HTTP, no longer drops every few seconds on the Windows desktop app with "Invalid argument ... returned 22". Thanks to @solnqq7-gif.

## [2.6.1] - 2026-10-08

### Changed

- The image and the desktop apps are built on Node 26 and with current versions of the GitHub Actions they use.

### Fixed

- The crop square is drawn and can be dragged on a camera whose feed reports no size when it first loads. It was missing, so the crop couldn't be set.

## [2.6.0] - 2026-10-08

### Added

- A detection rate for each camera, under Cameras. Lower it to cut the load PrintGuard puts on a
  shared host. A defect takes longer to confirm at a lower rate. It's `detect_fps` over the API and
  MCP server. Thanks to @eikaramba.
- A review at the end of each print. PrintGuard keeps a few frames per print on your hub, and you
  can label them and send them to help train the detection model. Nothing is sent unless you send
  it, and the training inbox keeps no logs or traces. Settings, under Advanced, switches the review
  off, which also stops frames other than alert snapshots being kept. [What's sent](https://github.com/oliverbravery/PrintGuard/blob/main/docs/feedback.md). Thanks to @eikaramba.
- A plugin panel receives the names of the secrets its plugin holds as `pg.secrets`, never the values.

### Changed

- The hub only answers to IP addresses, `localhost`, names with no dot, names ending `.local`,
  `.lan`, `.home`, `.home.arpa`, `.internal` or `.localhost`, and the addresses in
  `PRINTGUARD_ORIGINS`, which stops a DNS rebinding page reaching it. If you open PrintGuard at any
  other name, such as a domain, a Tailscale `ts.net` name or `printguard.fritz.box`, add it to
  `PRINTGUARD_ORIGINS` with its `http://` or `https://` before updating. The API and MCP server are
  held to the same rule. [Host and origin checking](https://github.com/oliverbravery/PrintGuard/blob/main/docs/deployment.md#host-and-origin-checking).
- `PRINTGUARD_ORIGINS` matches whatever the capitals, a `:443` or a trailing dot, and only takes
  `http://` and `https://` entries. The hub warns at start about one with another scheme, no scheme,
  a wildcard or one it can't read, and ignores it. An `Origin` has to match the scheme and port you opened the
  hub on, so behind a proxy that ends TLS send `X-Forwarded-Proto`. A request with no `Host` header,
  an `Origin` header that can't be read, or an engine or camera publish WebSocket with no `Origin`
  is refused. The API and MCP server refuse a request whose `Origin` is another site's, so a web
  page can't call them. Scripts and agents send none and are unaffected.
- A name with letters outside ASCII in `PRINTGUARD_ORIGINS`, such as `müller.example`, matches the
  punycode a browser sends.
- The hub won't start when `state.json` is there but can't be read, or when the data directory
  or `prints/` in it can't be created or written, such as with the wrong owner on it. The log names the directory, or
  the nearest one that exists, and its owner. An unreadable file used to start an empty hub.
- Alert snapshots in the risk history survive a restart. They're kept 512 pixels on the short
  side, 40 a print, for the last 20 prints or 200 MB. The chart and the alert log still reset.
- The history's watch time is how long the readings spanned, in whole minutes with gaps over 30
  seconds left out, and each history bucket carries the seconds it `watched`, never more than 60.
- Review frames, snapshots and sliced files are stored readable by the hub's user only. Files stored
  before 2.6.0 keep the permissions they had.
- A recovery notice, and one sent by a plugin, goes quietly, so only the test alert, a
  fault warning and a defect alert ring as urgent. ntfy leaves out its urgent priority, Pushover
  sends at normal priority or lower, and Telegram and Discord suppress the notification.
- Live scores, alerts, warnings, printer status and errors only reach a plugin granted
  Read the dashboard.
- A plugin's request or WebSocket doesn't follow redirects, and its sign-in endpoints must be
  https, with a plain host that has no login, backslash or percent-encoded name in it. An installed
  plugin that signs in over plain http is removed when the hub starts.
- A plugin that signs in at an address on your own network needs Reach your own network to install
  or to open its sign-in page.
- A plugin's address pattern matches the path on its own, and one without a `?` covers any query
  string.
- Site-local and multicast addresses count as your own network for plugins.
- A printer, alert channel or MQTT setting of the wrong type is refused, and `mqtt` refuses a field
  it doesn't have.
- A notification sent by a plugin is refused when its title or text isn't text.
- Adding a camera whose device, path or address isn't text is refused.
- A plugin that lists a local address written as `127.1`, `0x7f.0.0.1` or one long number, or a
  wildcard over a local suffix such as `*.local` or `*.lan`, needs Reach your own network to
  install. One already installed without it stays installed, off and with its data, until you
  accept it. `.home.arpa` names count as your own network for plugins.
- A plugin request with a secret anywhere before the path of its address is refused, and so is
  one with `..` in its path.
- A plugin's `panel.html` can't use inline handlers such as `onclick="..."`, and makes no sound,
  audio or video, unless its plugin was granted `sound`.
- A plugin's `ctx.background` only takes a base64 `data:` URL of a PNG, JPEG, WebP or GIF.
- A plugin can only call, publish to or answer another plugin over its link.
- A plugin that doesn't run on your platform is refused when it's installed from GitHub or a
  zip and when it's updated. Only the plugin store used to check.
- A manifest that asks for sign-in without describing it is refused.
- An update that changes where a plugin signs in signs it out and has to be accepted again.
- The consent dialog and the update view show the addresses a plugin signs in at.
- A plugin's README is shown as Markdown only, so it can't put forms, audio, video or its own
  styling on the plugin's page, and its images load from the plugin's own repository only.
- An answer to a plugin's request over 256 KB fails the request, where text used to be cut short.
- A plugin's request fails when the answer is compressed any way but gzip.
- A plugin zip over 12 MB is refused in the dashboard before it's sent and again by the hub. One
  with a member that unpacks past its size limit is refused, whatever size the zip gives for it,
  and so is one with a member compressed any way but stored or deflate.
- A plugin route that answers a status outside 100 to 599, or headers that aren't text, stops the
  plugin and answers 502.
- A plugin's own pages under `/plugins/<id>/` can't load anything from another host or use `fetch`,
  `XMLHttpRequest` or WebSockets. A page that loaded its scripts, styles or images from its own
  routes needs them inline.
- A plugin worker's `state` handler runs on the hub's once-a-second tick, not on every command, and
  a worker call saves only the keys it changed.
- `/api/v1/state` and the MCP `get_state` tool no longer return what a plugin has stored or list the
  API tokens. `startup_warnings` lists what the hub found wrong or worked around at start, and
  `secrets_set`, `reviews` and `feedback_hub` are new.
- The dashboard, API and MCP server show the query values of a camera or printer address as
  `[redacted]`, so `?action=stream` reads back as `?action=[redacted]`. A path segment of 16 or
  more letters and digits, or a UUID, is redacted too. A new or changed address that still holds
  `[redacted]` is refused when you save it, with "type it in full".
- The dashboard takes 10 MB of bug report attachments in total, down from 20 MB. A report's
  diagnostics no longer carry the MQTT broker's address or login, the theme or layout, or the file
  a printer is printing, and the dialog lists what is sent, including the dashboard's address, your
  browser's user agent and window size.
- A printer can't be registered with a required field left blank, and an alert channel can't be
  saved or tested with one.
- Changing a printer's, an alert channel's or the MQTT broker's address needs its key or password
  typed again, and the whole address, since the one shown leaves out any login it carries.
- A printer or notifier address with a stray square bracket is refused when you save it. A printer
  saved with a `[` in its password needs it written as `%5B`.
- An MQTT port must be a whole number from 1 to 65535. Text such as "1883", 0, decimals and
  anything over 65535 are refused, and so is turning the Home Assistant bridge on with no host.
- The test alert carries a picture, so a channel that can't take one shows up at setup.
- Sliced files with over 32 MB of gcode upload without the 3D toolpath or a drawn preview.
- A sliced file with nothing in it is refused.
- A 3mf is refused when its files unpack to more than 512 MB between them, including one that
  understates its size, when any member is compressed any way but stored or deflate, when it's
  damaged, and when the gcode of its plate is empty. A binary gcode file with no gcode in it is
  refused too. A file with a print time over a year, or a filament amount or temperature no slicer
  would write, is refused and leaves nothing in the library, and the slicer and printer names it
  carries are cut to 80 characters.
- The alert threshold stops at 0.95, since a higher one almost never alerted. A monitor set above
  it is lowered.
- A heater target above 350°C for the nozzle or 150°C for the bed is refused over the REST API,
  MCP server and dashboard socket, where it used to be clamped. The dashboard's own heater field,
  preheat presets and the temperatures corrected on upload still stop at those limits, and so do a
  file's other shifted temperatures.
- A file tagged only for a printer you then remove stays tagged, so it can't start on another
  printer until you tag it for one.
- The same camera device or stream address can't be registered twice, whether it's written with a
  default port, a trailing dot or slash, `127.1`, another spelling of an IPv6 address, its query in
  another order or with credentials. That includes a printer's webcam you add by hand while the
  printer is opening it, the same WHEP endpoint written `http` or `whep`, and a path that is
  another camera's own stream.
- The ntfy topic address is treated as a secret, so it's hidden in Settings and left out of
  bug reports and API responses.
- A theme or layout of the wrong shape is refused when saved, and one already stored is reset
  when the hub starts.
- The dashboard and website serve their own fonts and no longer contact Google Fonts.
- The interactive API docs pages are gone, so the hub no longer loads Swagger UI or ReDoc from a
  CDN. The schema is at `/api/v1/openapi.json`.
- `POST /api/v1/classify` and the MCP `classify_frame` tool refuse a frame over 32 MB or 50
  megapixels, and take a JPEG or a PNG only.
- PrusaLink takes a Username, for a Raspberry Pi set up with one other than `maker`.
- Empty values in the camera and print details read "none".
- Removing a camera, printer, monitor, print or API token that doesn't exist is an error, where it
  used to answer as if it had worked. The REST API answers 400 for a camera, printer, monitor or
  print.
- A monitor can't be bound to a camera or printer that isn't registered.
- A monitor or camera setting with the wrong kind of value is refused, such as text for a switch,
  which used to read as on, and a number sent as text or `true`. That holds over the dashboard
  socket, the REST API and the MCP server, and covers preheat targets. The REST API and MCP server
  take `fault_grace_s`, `update_check` and `feedback` as settings. A value of the wrong type answers
  422 over REST and a tool error over MCP. A REST 422 no longer repeats the value that was sent. An
  unknown setting is refused over the socket, and the REST API and MCP server still
  drop a field they don't know.
- A camera rotation of -90 or 450 is refused.
- Once a token is issued, the MCP server refuses a connection without one. It used to answer with an
  empty tool list.
- The MCP server answers at `/mcp` as well as `/mcp/`.
- Once a token exists, a bearer token with a non-ASCII character answers 401, where it was a server
  error.
- Adding a camera waits up to 40 seconds for a first frame, refreshing a printer's cameras 115 and
  switching the inference runtime 85, over the REST API, MCP server and plugins. REST used to give
  up at 15. The dashboard's socket has no deadline.
- A pause or cancel the printer never answers is reported as failed after 45 seconds, 135 on an
  Elegoo printer, when PrintGuard sends it after a defect. On a Centauri Carbon 2 it could take 4.5
  minutes. A pause, resume or cancel you send over the REST API, MCP server or Home Assistant waits
  15 seconds, 105 on an Elegoo printer, where resuming a Centauri Carbon 2 timed out after 15.
- A plugin update that answers other plugins on a new channel or asks for a new sign-in scope waits
  for you to accept it.
- Recent events no longer hold a printer's status updates, so an alert stays in them.
- Reading a camera's stream from the hub on port 8554 or 1935 needs a login the hub makes up at
  each start, so another program such as VLC, Frigate or Home Assistant can no longer read it there.
  Publishing to those ports is unchanged.
- To run a MediaMTX of your own with the shipped `mediamtx.yml`, use 1.19.0 or newer. The file
  grants its API and reading to no login, so add a user with `api` and `read` and put its login in
  `MEDIAMTX_API`, `MEDIAMTX_RTSP` and `MEDIAMTX_HLS`.
- Running from source needs Python 3.12.4 or newer.
- The image and both desktop apps include `LICENSE.md` and the notices for the Intel GPU packages,
  WebView2 and the other native wheels.
- Light theme accent and red are a shade darker for contrast, and the dark theme's red a shade
  lighter.
- A settings edit naming an alert channel that doesn't exist is refused.
- The image declares port 1935 as well as 8000 and 8554.
- A USB camera missing when the container starts stays under Cameras as offline and keeps its
  name, crop and tuning. Remove it there if it's gone for good.
- Resume is only offered while a print is paused, Cancel while one is printing or paused, and Pause
  while one is printing. A switched-off monitor reads "off".
- A startup notice, such as a GPU the hub skipped, shows on the dashboard once per page load.
- Cancelling a print, deleting a monitor, removing a printer, camera, file, plugin or theme,
  revoking a token and resetting the layout each ask for a second press. So does closing the upload
  sheet with files still in it.
- Buttons, tabs and the dialog close button are 44 pixels tall on touch screens.
- Enter submits the add monitor, API token and register printer forms.
- A printer or alert channel is refused when a choice isn't one of those offered, such as a Pushover
  priority of 7 or an unknown Elegoo family.
- An alert channel keeps only the fields its service has, as a printer does, so a field sent by
  mistake isn't stored or shown.
- `POST /api/v1/classify` and the MCP `classify_frame` tool read two images at a time. Eight more
  callers wait and one past that answers `503`. The MCP server answers `413` to a request body over
  42 MB without reading it.
- A retained MQTT message on a command topic is ignored, so a retained `cancel` no longer cancels
  the print each time the hub reconnects.
- A plugin's stored data, the JSON it sends in a request and what it passes another plugin can nest
  32 levels deep at most. A deeper store could stop the hub saving its settings, or starting at all.
  One already saved that deep is emptied when the hub starts, and a `state.json` nested too deep to
  read is kept as `state.json.corrupt`.
- A plugin that signs in at a local address written with a trailing dot, such as `localhost.`, needs
  Reach your own network to install. A sign-in address is refused when its host ends in a number but
  isn't an IPv4 address, such as `256.256.256.256`.
- A plugin can't be installed from a GitHub repository or path containing `.` or `..`, which fetched
  it from a different repository to the one shown.
- A zip that verifies against the catalogue is recorded as an install from the catalogue, so its
  page shows the README, icon and screenshots from the pinned commit and not the ones in the zip.
- A plugin manifest with a field of the wrong type is refused with a message naming the field,
  `permissions` written as one string is refused, and a plugin's name is cut at 80 characters.
- A plugin worker's `ctx.log` can't start a new line in the hub's log, and a worker no longer has
  `gc`, `scriptArgs`, `argv0` or `execArgv` in scope.
- A plugin's gate approval is only reused for a request with the same client address and browser as
  well as the same cookie, path and query.
- The consent dialog no longer says a plugin's code matches what it asks for when the code reaches
  its API under another name, and the code check refuses the same addresses the hub does.
- The `camera:control` permission says it changes a camera's detection rate, not its frame rate, and
  the plugin manifest schema agrees with the hub on asset name length, the number of OAuth scopes
  and the letter case of an address.
- An alert counts as delivered only when ntfy, Discord, Telegram or Pushover answers in its own way.
  A topic or webhook address that answers with a sign-in page is reported as failed, where it
  counted as sent.
- A printer, ntfy or Discord address without `http://` or `https://` is refused when saved or
  tested.
- A pause, resume, cancel or heater target the printer doesn't take in time answers `400` naming the
  printer over the REST API, where it was a `504`. The dashboard waits the same 15 seconds, 105 on
  an Elegoo printer.
- Messages sent through your alert channels by a plugin or the API are limited to 20 a minute.
- A plugin's request is cut off after 10 seconds in total, where each read had 10 seconds.
- A plugin's WebSocket sent more than 300 frames in 10 seconds is closed with an error.
- A plugin's `render` runs when its state or store has changed, not on every update from the hub,
  and a store written more than once a second is saved once a second.
- Every request, socket and sign-in the hub makes for a plugin carries an `X-PrintGuard-Plugin`
  header, which a plugin can't set.
- Removing a plugin that isn't installed is an error, where it answered as if it had worked.
- An MCP tool call with `NaN` or `Infinity` anywhere in its arguments is a tool error. A nested one
  used to be read as a field left out.
- The shipped `mediamtx.yml` no longer grants `playback` without a login.
- Stopping the container gives open requests 3 seconds before it shuts down.
- The container's health check ignores `HTTP_PROXY`, so a hub behind a proxy no longer reads as
  unhealthy.
- The website's download button says the macOS app is for Apple silicon.
- `THIRD_PARTY_NOTICES.md` carries the PyInstaller bootloader's licence, which is inside both
  desktop apps.

### Fixed

- A damaged `state.json` is kept as `state.json.corrupt`, where it used to be overwritten with an
  empty hub. So is one of the wrong shape, such as `null` or a list. A later damaged file is kept
  beside it, up to `state.json.corrupt.4`, so the first is never replaced, and a file saved
  with a byte order mark, as Notepad does, is read.
- One unreadable entry in `state.json`, or a setting of the wrong kind, no longer stops the hub
  starting. The entry is left out or the setting goes back to its default, with the reason in the
  log and a startup warning, and a print's file is kept. A NaN or infinite number in the file is
  left out with a line in the log, and a monitor bound to a printer that was left out is unlinked
  from it.
- Saving state no longer runs on the event loop, so a slow disk such as an SD card doesn't stall
  detection. A save that fails is reported once.
- Editing settings or a printer over REST no longer wipes its secrets. A secret sent blank or left
  out keeps the saved one and `null` clears it.
- Removing a camera, printer, monitor or print, or editing a printer, finishes even when the tab
  that asked disconnects or the request times out. A removal whose clean-up fails still removes it
  and warns.
- Quitting while a camera is opening no longer risks saving a state with cameras missing.
- A settings change made while the inference runtime is switching is no longer undone, a camera
  that stalls during a switch is restarted and an image sent to `/api/v1/classify` during one no
  longer fails.
- Two people starting a print on one printer at the same moment no longer send it two files.
- An error from a printer or notification that timed out says what kind of failure it was, where the
  reason used to be blank.
- A failed update check is tried again after 15 minutes, not the next day.
- A print upload that times out no longer leaves its file behind. When the hub starts it deletes
  unfinished uploads and keeps the files of a record it couldn't read. The files in `prints/` with
  a name it generated that no print or review uses are deleted too, unless the state file is missing
  or a `state.json.corrupt` is waiting.
- A very thin image sent to `/api/v1/classify` no longer uses hundreds of megabytes.
- A print upload that outruns the engine answers 504, not 500.
- Starting a print on OctoPrint or Moonraker holds the file in memory once, not three times.
- A streaming server that can't start no longer fills the log a bug report attaches, stopping the
  hub while it launches no longer hangs, and Ctrl+C no longer reports the video server as failed.
- Correcting a large file's temperatures on upload uses about half the memory it did.
- A camera looking at a still scene holds a steady score, where a grainy webcam used to jump
  from frame to frame. Frames are shrunk for the model the way it was trained, which also stops
  noise pulling a failing print's score under the threshold.
- A GPU or NPU that's offered but can't run the model, or returns output it can't use, is skipped,
  and detection falls back to the next device or the CPU with a notice on the dashboard and in the
  log. Some failures used to stop PrintGuard starting.
- A slow camera no longer holds the cameras beside it to a few detections a second.
- An inference cancelled while its camera restarts no longer stops that camera detecting.
- A heater target, threshold or camera setting sent as NaN or Infinity is refused. NaN used to be
  read as the top of the range, so a nozzle target of NaN heated to 350°C. A REST body carrying
  either answers 422, and the engine socket refuses a command that carries them.
- A camera that stays connected while its feed is frozen or the model keeps failing on it is
  reported as stalled after the fault grace period.
- A camera that keeps freezing and briefly recovering is reported as an unreliable feed, and one
  warned about as unreliable is no longer announced as steady again while it's offline.
- A stalled camera watched by several monitors is restarted once, not once per monitor.
- A camera that is restarted or moved is no longer opened twice.
- A monitor with no camera warns that it has none and no longer reads as watching.
- Switching a monitor off resets its defect streak, as does a camera dropout or a frozen feed, so
  defect frames either side of one no longer count as consecutive. Removing a monitor clears what
  the watchdog held for it.
- A monitor that stands down forgets its camera faults, so the next print starts with the full
  fault grace period.
- A cooldown of zero no longer repeats the pause or cancel command on every defect frame.
- A defect cooldown no longer carries into the next print, and a pause or cancel the printer didn't
  take is tried again after 30 seconds if the defect is still there, however short the cooldown.
- A defect alert is pushed when the hub starts within 30 seconds of its computer booting, which used
  to hold it back, and a full disk no longer stops an alert or the next pause attempt.
- A pause that worked is pushed even when a failed attempt was pushed seconds earlier.
- A pause refused because the print is already paused or over is no longer announced as
  "AUTOMATIC PAUSE FAILED".
- A status read that began before a pause, resume, cancel, heater target or print start, whether
  PrintGuard or you sent it, no longer replaces the one read after it, which could pause a paused
  print a second time.
- A pause no longer waits behind a slow command, such as registering a stream, sent from the
  same tab.
- Stopping the hub no longer lets an inference in flight start a pause after the printers are
  closed.
- A command that worked is no longer reported as failed when the status read after it fails, and a
  pause or cancel PrintGuard sends after a defect is sent once and doesn't mark the printer offline.
- Camera adjustments no longer hold up the hub while a frame is prepared, and neither does
  uploading a large print file.
- The camera frame from the API, MCP server and plugins is no longer a stale one while the camera
  is on standby.
- A stream FFmpeg can open but can't decode, such as an SVG, no longer ends the hub. Adding it fails
  with "no decoder for this stream", a saved one shows offline with that reason, and an image
  sent to `/api/v1/classify` answers "could not decode image".
- A `whep://` or MediaMTX path camera that fails names the address you gave with its credentials
  removed, and a mistyped stream address says "PrintGuard can't use that address" and why, where it
  showed a raw MediaMTX 404.
- A saved camera that can't be opened shows why it's offline, on its entry in the registry and in
  the camera rail, and keeps trying. The API's camera carries it as `reason`.
- A crop that runs off the right or bottom edge of the frame is cut back to the part inside it.
- Discover no longer lists the hub's own camera streams, so one can't become a second camera.
- A USB, MJPEG or Bambu A1 or P1 camera keeps detecting when its live view can't start, such as
  with another program on port 8554 beside the desktop app. It used to read as offline.
- A live view that stops answering is given up on after 3 seconds and is pushed from a thread of its
  own, so it never delays detection.
- A sleeping camera's live view comes back after the video server restarts, not only at the next
  print.
- A Linux webcam with no MJPEG format opens with its other formats.
- A USB camera that stops answering no longer piles up capture threads, and one that delivers no
  frames is released when it stands down.
- A Mac running from source can add its cameras, where it failed with no module named `objc`.
- Two USB cameras of the same model can both be added in the Windows app.
- A Bambu A1 or P1 camera is given its measured frame rate, not 25 fps, and gives up on a frame that
  never finishes arriving or can't be right.
- A printer's webcam you had already added by hand is no longer added a second time, and one that
  can't be opened shows a warning on the dashboard. A printer's camera follows the printer to a new
  address or access code.
- A webcam is found where it used to be missed. OctoPrint's on port 5000, a Moonraker one with a
  relative address when the printer is on another port, and one on MediaMTX or go2rtc, which is
  pulled over WHEP in place of its web page or a still. Press Refresh under Printer cameras or
  restart the hub to pick them up. A camera that already works is left where it is.
- A Moonraker webcam whose uid or name has a space or other character a stream path can't take
  registers under a safe one.
- Restarting PrintGuard while an idle printer is switched off no longer warns that the printer
  and its camera are offline. The printer's last status is kept across restarts. Thanks to
  @dnstkrv for the report.
- An unexpected error in a printer poll or health check is reported and retried, where it could stop
  printer status updating until a restart.
- A printer that isn't answering no longer delays status updates from the others, or the wake of
  their cameras when one starts printing.
- A printer whose address you edit no longer keeps the status read from the old one, and its old
  service can't register a camera on the new one.
- A printer that answers with a number the dashboard can't read, such as NaN, shows offline and no
  longer drops the dashboard.
- Removing a printer while its webcam is still opening no longer leaves that camera behind.
- Changing a printer's service keeps its files tagged and a monitor on the printer's own webcam
  watching it, and carries none of the old service's settings across to the new one.
- A Bambu pause, cancel, heater target or print start the printer rejects is reported as failed,
  including with Developer Mode off or a wrong access code.
- PrintGuard holds one connection to a Bambu printer, where it used to reconnect and ask for a
  full report every 5 seconds. It reads the printer on threads of its own, so inference doesn't
  hold it up, and a printer that never reports says to check the serial number.
- A Bambu upload starts the print, where it could hang after sending the file.
- Bambu H2C, H2D and H2S printers start an uploaded print. Every model outside the X1, P1 and A1
  series is handed the file the same way, which I haven't tested on a P2S, X2D or H2D Pro.
- A malformed report from a Bambu printer no longer leaves it showing a stale state for up to a
  minute.
- A different Centauri Carbon at a previous one's address connects without restarting PrintGuard.
- A Moonraker webcam whose host name contains `snapshot` or `webrtc` is read from the right
  address. One set to Janus with no snapshot URL, an iframe or jMuxer is no longer registered as a
  camera that can't open.
- A Bambu printer whose last job failed reads as idle, and it can start a print from the library
  after a cancelled or failed job.
- A large 3mf sent to a Bambu printer from the dashboard is no longer cut off after five minutes,
  and the printer gets 60 seconds to confirm it has stored it. A start over the REST API or MCP
  server waits up to 10 minutes.
- Test connection gives the reason when a Bambu printer refuses the connection.
- An Elegoo Centauri Carbon command the printer refuses is reported as failed.
- An Elegoo Centauri Carbon that stops reporting shows as offline.
- A paused Centauri Carbon whose connection drops is found again, so it can be resumed.
- A Centauri connection a cancelled request left opening is closed, and closing a Centauri Carbon
  2's no longer freezes the hub for several seconds.
- A heater target outside what an Elegoo Centauri takes no longer drops its connection.
- A Centauri Carbon 2 that is starting up, loading filament, levelling or calibrating is no
  longer read as idle or printing.
- An original Centauri Carbon shows the time left on a print, never below zero once it runs over its
  estimate, and a command a Carbon 2 refuses no longer drops its connection.
- A file OctoPrint stores but doesn't start is reported as a failed print.
- A Klipper print that uploads but doesn't start is reported as failed, on an Elegoo Neptune 4
  or OrangeStorm too, and one Moonraker queued says it's queued.
- Prusa uploads skip read-only storage, PrusaLink's error state reads as error and a printer with
  no job reports its own state, or unknown when it reports none. Its attention and busy states
  read as unknown, since a warning can sit over a print that keeps running, so watching carries
  on. A PrusaLink upload sends the file once, not twice.
- A file starts on PrusaLink on a Raspberry Pi when the printer holds none of that name, where the
  upload used to fail.
- Test connection says when OctoPrint, Moonraker or PrusaLink rejects the key or password, or doesn't
  answer like its API, where it read offline. The log says why a printer went offline.
- A command counts as taken only when OctoPrint, Moonraker or PrusaLink answers it in its own way,
  so an address that answers with a sign-in page is reported as failed.
- A print start cut short by a cancelled request says to check whether it started.
- A print whose file has gone from the data directory answers 404 to a download and 400 to a start,
  without naming the path.
- A temperature correction on upload also moves `M109 R` and `M190 R` waits, and one that would
  move nothing in the file is refused, where it uploaded the file unchanged.
- A 3mf whose plate is written as `plate_01.gcode` is read, rewritten and started under that name.
- A file sliced with several filaments shows the temperature of the one its first layer prints
  with, and changing it moves only that filament.
- Tagging a file for two printers in quick succession keeps both.
- A binary gcode file whose metadata and previews come to more than 16 MB, compressed or not, or
  that holds more than 1000 blocks before its gcode, is refused.
- A desktop notification the system won't schedule or refuses is reported as failed.
- ntfy alerts send when a monitor name has accents or other non-ASCII characters.
- A monitor or camera name too long for Pushover, Telegram, Discord or ntfy is cut with an ellipsis,
  where it made the alert fail.
- A defect alert reaches a self-hosted ntfy server with attachments switched off. It's sent as
  text and the dashboard says the picture was refused.
- An alert whose picture can't be encoded is sent without it, and the dashboard says so.
- A notification channel that never answers no longer holds up the others.
- Home Assistant shows the hub as unavailable after it stops.
- Home Assistant commands run side by side, in order for one monitor, so a slow printer holds up
  only its own buttons, and one that times out says it timed out.
- The MQTT bridge recovers from a bad setting. A `+` or `#` in the base topic or discovery prefix is
  reported once.
- An MQTT broker that's down raises one warning, not one every 5 seconds, so alerts stay in the
  recent events.
- Two hubs on one MQTT broker no longer disconnect each other.
- An unrecognised MQTT payload no longer disables a monitor.
- Removing a monitor also clears its Home Assistant state and snapshot topics. One removed while the
  MQTT bridge was off is cleared when the bridge comes back, as long as the hub hasn't restarted.
- MCP returns alert snapshots as images.
- The dashboard shows when it has lost the hub and re-sends unsaved changes once it reconnects. Its
  boot screen says what to check when the hub isn't answering.
- A connection test, an alert channel test, a diagnostics download or a plugin sign-in only shows in
  the dashboard tab that started it, and a failed command no longer clears another test's spinner.
  A key typed for a test no longer comes back in its error. A test button no longer sticks when its
  test was never sent, and a dashboard only shows the errors of commands it sent itself.
- A printer's connection test result shows only under the printer tested, and clears when you edit
  the form it tested.
- A button pressed while the dashboard is reconnecting says the command wasn't sent, and the
  dashboard reconnects on its own when its connection has died without closing or never answers,
  after 10 seconds.
- A heater target the printer refuses goes back to the printer's value.
- A setting the hub refuses goes back on screen at once. Layout edits no longer jump back for a
  moment after you change them, and a setting changed while another is still saving no longer sends
  the first one again.
- Deleting a monitor or camera right after renaming it no longer reports an error for the rename.
- Closing Settings while editing a custom theme no longer leaves the theme controls dead, and
  a theme saved while the hub is away is sent once it reconnects.
- Selecting text and releasing outside a dialog no longer closes it.
- Copy buttons work when the hub is reached over plain http.
- Download logs saves the file in the desktop app.
- Clicking the defect banner on a tile opens the monitor.
- A tile whose camera is offline, or whose monitor is switched off or on standby, no longer shows
  its last score and rate as live, and an offline camera shows no rate or risk in the camera list
  or history sheet. Switching a monitor off clears its "DEFECT DETECTED" banner.
- Deleting a monitor from its panel no longer leaves the other tiles on "starting stream", and a
  history sheet closes when its monitor is removed elsewhere.
- The history sheet asks the hub for the history once a minute, not on every result, and loads an
  alert's snapshot as it nears the screen. The history chart leaves a gap between prints and says
  when it's still loading.
- A page that fails to draw says so and offers a reload, where the dashboard used to go blank.
- A notice raised while a dialog is open is read out by a screen reader.
- Sliders give a screen reader their value as it's shown on screen.
- A camera floated with picture in picture keeps playing when you switch tabs or open a dialog.
- A feed the browser won't autoplay, such as on an iPhone in Low Power Mode, shows "Tap to play".
- A live view that fails in a browser that plays HLS itself, with no Media Source support, is tried
  again.
- A camera published from a browser stops capturing when it fails to register or is removed from
  another device, and one that's unplugged says so once.
- The add camera forms clear once the camera registers, and Enter in a camera's name or address
  registers it.
- A stream address sent over the API with spaces around it or a capital in its scheme opens.
- A sliced file your browser can't draw a preview for uploads without one.
- A file dropped just outside the print library's drop zone uploads, where the browser used to
  open it.
- The upload sheet stays open while the file uploads and keeps what you typed if the hub refuses it.
  It says why Upload is off when a first layer temperature is cleared.
- Removing or sending one file, camera or printer no longer greys out the same button on the
  others.
- Print times read "2h 0m", not "1h 60m", and a file uploaded seconds ago reads "just now".
- The print library scrolls as a whole on a phone held sideways, where its list was squeezed into
  a strip.
- Sheets and the page keep clear of the right safe area on a phone held sideways.
- Toasts no longer run off the edge of a phone screen, and the header wraps on narrow tablets.
- The Add monitor dialog stays open with what you typed if the add fails.
- The Register printer form keeps what you typed when the registration fails.
- A token's name stays in its form until the hub accepts it, and Revoke greys out only that
  token's button. The saved chip only shows on the form or tab that saved.
- Switching an alert channel off and on keeps what you typed in it.
- Dashboard alerts say what happened to the print, such as "print paused", and one from an
  alert-only monitor no longer reads "(none)".
- Stream and printer addresses are no longer capitalised or corrected by an iPhone's keyboard.
- Small touch targets are larger, focus rings no longer appear after a tap, and more controls are
  named for screen readers, including progress bars, file inputs and Glass sliders.
- Form fields and the setup checklist's Open buttons have names for screen readers.
- Glass keeps accent and status colours readable and distinct over a background picture, and applies
  to sheets. A background picture the browser can't decode is ignored, and the popover opens in a
  fixed place in browsers that can't anchor it to its button.
- A custom theme started from dark keeps readable text on its accent buttons.
- The landing page's links that open in a new tab show their icon.
- The guide and website say watchdog warnings come after the grace period.
- Guide buttons open the settings tab they name.
- A removed bug report attachment can be attached again, and the attach button works from the
  keyboard.
- Opening Updates no longer contacts GitHub when the daily check is off. It has a Release notes
  button, and the links in the notes open on GitHub.
- The consecutive detections slider goes up to 30, matching the API.
- An edit made just before closing the tab is saved, and so is a monitor name or heater target
  typed when a dialog is closed with Escape, a click outside it or its close button.
- A dashboard left open through an update reloads itself onto the new version.
- The dashboard loads in Safari with Block All Cookies on.
- The How PrintGuard works dialog scrolls on a short screen, where it covered its own buttons.
- `PRINTGUARD_PLUGINS=off` switches off every plugin, including the half that runs in your
  dashboard, and the hub answers nothing a plugin sends for itself. It used to stop only the half
  on the hub.
- A plugin that's switched off can't make requests.
- A hub plugin that returns a malformed answer is switched off and reported, where it could stop
  every plugin's timer until a restart.
- A plugin answer holding NaN or Infinity no longer drops every open dashboard.
- A plugin sign-in survives a restart straight after connecting, works from a hub opened as
  `localhost.lan`, and keeps a secret typed while it finishes.
- A plugin is signed out once when its provider refuses the refresh token, where it kept asking.
- Plugin sign-in opens its tab as you click Connect, so Safari no longer blocks it, and works
  with a provider whose authorise address already has a query. One answered after 10 minutes is
  refused.
- A plugin sign-in fails with the usual page, not a server error, when the provider sends a token
  lifetime that isn't a number, can't be reached or answers with more than 64 KB.
- Two plugin requests on an expired token refresh it once, and a late duplicate answer to a plugin
  is ignored.
- Updating a plugin installed from a branch, as `owner/repo@branch`, follows that branch. Reinstall
  one installed on 2.5.0 to pick it up.
- An updated plugin restarts on its new code, and its stored data written while the hub was away is
  sent when it reconnects.
- A GitHub plugin install or update fails with the status when a file errors, instead of leaving
  that file out.
- A plugin whose `plugin.json` isn't an object is refused cleanly, and the manifest schema's `urls`
  pattern compiles in editors.
- A plugin address pattern with a capital letter in its path, such as Telegram's
  `/bot*/sendMessage`, matches, and reinstalling keeps its consent. A zip keeps its credentials and
  stored data but asks for its permissions again.
- A plugin address pattern with many wildcards can't stall the hub, and one with an IPv6 host
  matches.
- A plugin's WebSocket closes when the plugin is stopped for failing or loses its network
  permission.
- A plugin whose README contains an SVG link or a picture named `constructor`, or whose store page
  holds a `plugin.json` with the wrong kinds of field, no longer blanks the dashboard.
- A plugin panel's scripts run wherever they sit in its markup. It's drawn on a hub with no
  monitors too, and a password manager doesn't fill a plugin's secret field.
- A plugin held at its limit of 60 requests a minute gets through again once its earlier requests
  age out, and opening a socket counts towards the limit.
- The store page of a plugin that signs in no longer crashes while it loads.
- A button a plugin draws says so when its command couldn't be sent.
- The Spotify panel polls only while you're signed in. Once Spotify turns the sign-in down it stops
  asking and says to disconnect and connect again. Spotify is 1.0.1. Press Update on an installed
  copy to get it.
- A worker-only plugin granted `sound` plays its own audio files.
- Alert tones from plugins play in Safari after your next tap or key press, on iPhone and iPad too.
  A tone held back for more than a second is dropped, where they used to all play at once.
- The Windows desktop app opens its window when the zip was downloaded in a browser and
  extracted with Explorer. It used to show only the tray icon.
- The Windows desktop app no longer opens a terminal window for its video server.
- The desktop app shows its "PrintGuard could not start" page, with the reason in the log under
  it, when another program is using its port. On Windows it used to start anyway and could show that
  program's page in its window.
- The Windows desktop app opens the dashboard in your browser on a PC without WebView2, where
  it used to show a blank window. It does the same while the hub is still starting.
- Opening the desktop app a second time, while it runs or while it's still starting, opens the
  dashboard in your browser, where it showed a failure page. On macOS, opening the running app again
  shows its window.
- The desktop app shows "PrintGuard is still starting" and opens the dashboard when it's ready,
  where a slow first launch used to say it could not start.
- A desktop app window that fails to open writes the reason to the log, and the log file is written
  as UTF-8.
- Start at login follows the installed app and is left alone by a copy run from a disk image or
  from source. It works on macOS when the app's path contains `&` or `<`.
- The macOS app reports its version.
- Only the standard image is tagged `latest`, so a GPU image can't take the default tag.
- A change of inference runtime, or installing, removing or changing a plugin, finishes when the
  dashboard tab closes or the request times out part way.
- A browser camera that declares under one frame a second no longer drops its connection.
- MediaMTX is still restarted after a crash when the hub couldn't tie it to its own lifetime.
- An answer from one plugin to another is labelled with the channel it was asked on.
- A monitor whose camera has dropped shows No signal under the Defect detected banner, not behind
  it.
- Glass is tinted for the background picture on show when a plugin changes or clears it quickly.
- Saving or deleting a custom theme no longer flashes the old theme.
- The guide holds the space for each picture, so it no longer jumps as they load.
- Setting the nozzle target no longer locks the bed target while the printer answers.
- The update dialog loads its changelog once the hub is back if it was opened while reconnecting.
- The history chart shows the date at each end when it crosses midnight, and a single minute of
  history is drawn as a line across its minute.
- Switching the inference runtime gives up after 10 seconds behind an inference that never finishes
  and says the runtime wasn't switched.
- Why a camera can't be removed, and which printers can't print a file, is written out, where it
  only showed on hover.
- Closing a 3D preview frees its WebGL context, so previews keep drawing after you've opened many
  files.
- A print or plugin edit the hub refuses changes nothing, where part of it could be applied.
- A sliced file whose print time is written as a very long run of digits no longer freezes the hub
  while it's read.
- Removing a camera whose inference had hung no longer stops every other camera being checked or
  blocks a runtime switch.
- Switching the update check on checks straight away, where it could wait up to a day.
- The risk history stays in time order when the hub's clock is set back.
- An API key, token or address pasted with a space or a line break after it works, where every
  request used to fail with "Illegal header value".
- A printer or alert channel saved by an earlier version with a number where text belongs, such as a
  Pushover priority, no longer stops every alert channel being saved. A value that can't be used is
  cleared and named in a warning when the hub starts.
- Correcting a file's temperatures also moves `M104S215` written without a space, an indented or
  lowercase command and Klipper's `SET_HEATER_TEMPERATURE`, and reads a file whose lines end in a
  carriage return alone. A line a host numbered and checksummed is left as it is.
- A long monitor or camera name is cut in an ntfy title too, at 250 characters.
- A Discord alert mentions nobody, so a monitor named `@everyone` no longer pings the channel.
- A camera published from this browser no longer drops in and out every two seconds when the
  dashboard is open in a second tab on the same device, and one that can't be reopened after a
  reload, such as an unplugged webcam, says so.
- A browser camera that fails to publish no longer shows the streaming server's login in its error
  on a hub with an external MediaMTX.
- A deeply nested WebSocket frame, an unreadable `/hls/` path or a recording sent faster than it
  plays can no longer crash a handler, answer `500` or hold up a stopping hub.
- A heater target, file rename or plugin secret entered while the hub is reconnecting no longer
  shows as saved.
- The plugins tab lists installed plugins while the catalogue loads, and loads the catalogue again
  after a reconnect. Installing with Enter sends once.
- A plugin with a sign-in address the browser can't read no longer replaces the dashboard with the
  error page.
- A dashboard with every monitor hidden says so and offers Customise.
- An unpinned tile or camera can no longer be dropped among the pinned ones, where it used to snap
  back.
- The toolpath preview no longer blocks scrolling in the upload sheet on a phone held sideways,
  toasts no longer cover a dialog's Save button on a phone, and a short dashboard no longer scrolls
  by the toolbar's height on iOS Safari.
- An open dashboard no longer reapplies its theme every second when nothing has changed.
- A Bambu X1 or H2 camera follows a changed access code or certificate, where it stayed offline with
  "that stream is already registered".
- A monitor switched off or set to alert only while another monitor on its camera was keeping a
  frame no longer pauses the print.
- A monitor removed while its camera is being reattached is no longer warned about.
- A stream pushed to the hub and added by its address, such as `rtsp://localhost:8554/cam`, opens
  with the hub's own login. In Docker with bridge networking, add it as
  `rtsp://localhost:8554/<path>`.
- Pausing, resuming or cancelling from the API, MCP server or Home Assistant no longer reports a
  timeout when the printer took the command and was slow to be read back.
- A Moonraker or OctoPrint webcam whose address is on the printer's own loopback, such as
  `http://127.0.0.1:8080/?action=snapshot`, is read from the printer's address. A camera-streamer
  webcam whose snapshot address is only a still is read from its stream.
- A pause, resume or cancel PrusaLink turns down for a wrong password says so, where it said
  "InvalidAuth".
- Starting a print on OctoPrint older than 1.8.0 no longer reports a failure for a file it started.
- Correcting a file's first layer temperature is refused when it would bring a later layer to 0°C or
  below, where it wrote a set-point that turned the heater off mid-print.
- Unlinking a printer from a monitor removes its Pause, Resume, Cancel, status, progress and
  temperature entities from Home Assistant.
- Quitting the desktop app or stopping the container while an MCP client is connected no longer
  skips the shutdown, so Home Assistant is told the hub is offline and the last state is saved.
- A streaming server that restarts gets every camera path back when one of them is refused.
- A failed inference is reported for each camera it happens on, where one camera's error hid the
  others' for 30 seconds.
- An offline camera reports a detection rate of 0 over the API, where it kept its last one.
- A refused API or MCP command no longer pushes alerts out of `GET /events` and bug reports, and
  logs one line where each printed a traceback.
- `/hls//…` answers `404`, where it was a `500`.
- Refreshing printer cameras finishes when the tab that asked closes, so a camera it found is saved.
- Notifier, MQTT or printer settings of the wrong kind, and a camera name that isn't text, are
  refused in words over the dashboard socket, where they answered a Python error or were stored as
  given.
- A dashboard, MQTT or plugin connection the hub drops after an error raises a warning, where it
  only wrote a log line.
- A training upload answered with a reset time that isn't a number is retried in six hours, where it
  restarted every second.
- The training inbox counts what it holds a few pages at a time, so a count cut short picks up where
  it stopped.
- A cancelled request for a camera's frame can no longer leave two conversions running on one
  scaler.
- A plugin's panel saving its store no longer undoes a key its worker saved in the meantime, and a
  `plugin.js` that writes its store on every render no longer saves and redraws in a loop.
- A plugin removed or reinstalled while its sign-in is being renewed no longer has its request sent,
  and a reinstall keeps the renewed sign-in. Disconnecting during a renewal stays disconnected.
- A plugin that signs in can make its other requests before a client id is typed.
- The redirect URI shown for a plugin's sign-in is right on a hub opened at a name that starts with
  `localhost`, such as `localhost.lan`.
- A plugin's icon or screenshot with a capital in its path, such as `shots/Panel.png`, shows on its
  page.
- Picture in picture and Spotify show their current screenshots in the plugin store.
- A dialog the browser closes by itself, such as on a second Escape some seconds after the first or
  the Android back gesture, no longer leaves the page unable to scroll and later upload sheets
  hidden until a reload.
- A double click or double tap no longer goes straight through a button that asks twice.
- The preset remove button, the drag handles, the review frame buttons and the small chips are 44
  pixels on touch screens.
- Keyboard focus moves to the next control when the one you pressed goes away, such as Next on the
  introduction's last page, Set crop, an attachment's remove button and a new token's Dismiss.
- The print library shows every file again when the printer it was filtered by is removed.
- A dashboard with plugin panels hidden counts them as panels, where it called them monitors.
- The guide says a monitor's printer is optional.

### Security

- The bundled MediaMTX is updated to 1.21.1, past the advisories against 1.18.2. The worst let a
  request to the stream server exhaust its memory.
- PyJWT is updated to 2.15.1 and DOMPurify to 3.4.16, past the advisories against the versions
  2.5.0 carried.
- Other websites can't put the dashboard in a frame. An origin in `PRINTGUARD_ORIGINS`, such as a
  Home Assistant panel, still can.
- A new API token's secret is only sent to the dashboard tab that created it, where every open
  tab used to receive it.
- Saved keys, passwords and topic addresses are no longer sent to the dashboard, so they can't be
  read back from it. The field reads "Saved. Leave blank to keep it". Typing replaces the saved
  one and Clear removes it. A provider switch carries no saved key across.
- A plugin that gates the hub and then fails refuses requests, the dashboard included, where it used
  to leave the hub open. A flood of requests can no longer switch a healthy gate off. Start the hub
  with `PRINTGUARD_PLUGINS=off` to remove a failed one.
- A password or key in a printer, notifier or camera address no longer appears in warnings, errors,
  the log or bug reports, including a password that contains `/`, `?`, `#`, quotes, backslashes or
  non-ASCII letters. An address with an `@` later in its path or query loses everything between
  `://` and the last `@`.
- A login in `MEDIAMTX_API`, `MEDIAMTX_RTSP` or `MEDIAMTX_HLS` is scrubbed from warnings, errors, the log and bug
  reports.
- A printer's or alert channel's request never follows a redirect, so an API key can't go on to
  another host. A test or a command sent to an address that redirects fails and names the address to
  register, where a pause, heater target, print start or text alert used to be reported as done and
  never arrive.
- A private plugin catalogue's token is scrubbed from the dashboard, the API, bug reports and the
  log wherever it sits in the address, and its address shows its host with the path and query values
  hidden.
- A web page open on the same computer as the desktop app can no longer read your camera addresses
  and passwords, run a command or watch a camera through the video server's ports, even by pointing
  a name at the computer. The video server's API and its HLS, RTSP and RTMP readers need a login the
  hub makes up at each start, in the image as well as the desktop app, and publishing takes none.
- A dashboard plugin without the network permission can no longer send what it reads to another
  server by navigating its own frame or over WebRTC.
- A web page on another origin can no longer read a camera stream through the hub.
- A plugin without Reach your own network is only connected to a public address, checked when the
  connection opens, so a name that resolves to your network gets nowhere. That covers its requests,
  its WebSockets and its sign-in endpoint, and an IPv4 address written inside an IPv6 one, such as
  `[64:ff9b::c0a8:101]`, counts as that IPv4 address.
- An error that answers a command no longer reaches a plugin, and a plugin's own errors never quote
  what it sent, which stops a plugin testing guesses against your stored credentials.
- A plugin's request can only refer to a sign-in's access token, so it can't send the refresh token
  or client id to a second host.
- A plugin sign-in finishes only at the endpoint it started at and only while the plugin may still
  connect an account.
- A plugin zip is read from the folder that holds its one `plugin.json`, and one that holds two or
  lists a file twice is refused.
- `state.json` is never readable by other accounts while it's being saved.
- The REST API checks the token before it reads a request body.
- A request to `/api/v1/classify` can't make the hub listen for a network stream and stall
  detection, since only a JPEG or PNG is read.
- A query string can't stand in for part of the path in a plugin's address pattern, so a plugin
  allowed `/bot*/sendMessage` reaches that endpoint only.
- A plugin's request can't set a `Host` header to reach another site on the same server.
- The hub talks to its own MediaMTX directly when `HTTP_PROXY` is set, so the stream server's login
  never goes to the proxy.
- A plugin allowed to reach your network can no longer call the hub's own API, MCP server or live
  streams, which gave it state, camera stills and history it had no permission for.
- A plugin guarding the hub that an update or restart switches off keeps refusing requests until you
  accept or remove it, where the hub was left open.
- A plugin's server flooding its WebSocket, or a dashboard that stops reading, can no longer use up
  the hub's memory. A dashboard 256 events behind is disconnected and reconnects.
- A plugin address pattern with a wildcard over the end of an IP address, such as
  `http://*.168.1.1/*`, needs Reach your own network and is listed under it.
- A printer address saved without its scheme, such as `admin:password@host`, used to be shown with
  its password. It's now refused.
- A key after a `#` in an address is redacted, and a percent-encoded password is scrubbed in its
  decoded form too.

## [2.5.0] - 2026-09-21

### Added

- A print library, behind **Prints** in the header. Drop sliced files in and each
  opens in a panel that draws its toolpath on your device before it's uploaded, where you can
  name it and correct its nozzle and bed temperatures. Files stay on the hub with the preview,
  print time and filament the slicer wrote into them. Cura and a few others write no preview, so
  your browser draws one into the file as it's uploaded. Open a file to orbit that toolpath in
  3D, layer by layer. Tag a file with the printers it was sliced for
  and it can only ever start on those, and a printer has to be idle before a file is sent to it.
  OctoPrint, Klipper and Elegoo take gcode, PrusaLink also takes bgcode and Bambu Lab takes a
  sliced 3mf. The REST API and MCP server can list, tag and start files too.
  [docs/printers.md](docs/printers.md#sending-prints) has the details.
- Nozzle and bed temperatures for a linked printer, on its monitor tile and in the monitor's
  panel, with a progress bar and the time left while it prints. The panel takes a target for
  either heater and has preheat presets you can edit in place, starting with PLA, PETG and ABS,
  plus an Off that cools everything. PrusaLink reports temperatures but has no way to set them,
  so a Prusa printer's heaters are read-only. The REST API and MCP server can set targets too,
  and Home Assistant gets a temperature sensor per heater.
  [docs/printers.md](docs/printers.md#temperatures-and-preheat) has the details.
- The container reports its own health, so `docker ps` shows when the hub is ready and
  `docker compose up --wait` waits for it.

### Changed

- Camera crops are square, since the model only ever watches a square of the view and ignored
  the sides of anything wider. The crop editor shows the watched square before you set a crop.
- The dashboard fits phones and tablets, folding ones included. Phones get a bottom bar with
  icons and a more menu in the header, while tablets and landscape phones get a side rail.
  Buttons, fields and switches are sized for a thumb, and tabs that run off the edge of a
  dialog fade there so you know to scroll. A long dialog no longer sits under Safari's toolbar
  on an iPhone.
- The macOS app is signed and notarised, so it opens without a trip to Privacy & Security and
  keeps its camera permission when you update.

### Removed

- Local mode, which ran the engine in a browser tab with nothing installed. Few people used it
  and it made everything else harder to build, so PrintGuard runs only as a hub, in Docker or as
  the macOS and Windows app. [The website](https://oliverbravery.github.io/PrintGuard/) has the
  downloads where the live demo was. The state the REST API, MCP server and plugins read has no
  `mode` field any more.
- The sensitivity setting, which only ever moved the same line as the alert threshold. The
  REST API and MCP server's classify calls no longer take one.

### Fixed

- A printer switched off or unreachable after a print leaves its monitor in standby, where
  inference used to start again and run until the printer came back. A printer that drops off
  mid-print is still watched and still warns you.
- The Progress reports plugin only sends a report while its monitor is watching, so nothing
  arrives while the printer is idle or paused.
- The Windows desktop app starts on Windows 11 24H2 and newer without the Windows App Runtime
  installed, where it used to stop at a prompt to install it. Detection runs on the CPU until
  you install it.
- The Windows desktop app starts on a PC without a GPU driver, such as a virtual machine, where
  it used to close straight away.
- The Windows desktop app's server starts, where 2.4.1 showed "PrintGuard could not start" after
  looking for cameras plugged into the PC.

- A monitor left on its default settings could never raise an alert, since its score topped
  out at 0.68 under the 0.75 threshold. The score is now the model's own confidence that the
  print is failing, and existing thresholds carry over. If you raised sensitivity to make
  alerts fire, check the threshold after updating.

## [2.4.1] - 2026-09-09

### Added

- USB cameras plugged into the machine running the hub. Pass one into the container with a
  `devices:` entry and it registers itself, ready to name and bind to a monitor, so a Raspberry
  Pi with webcams attached needs nothing else on it. The camera registry's **This machine** tab
  lists them too, and `PRINTGUARD_CAMERAS=off` leaves them to be added by hand.
  [USB camera setup](docs/cameras.md#cameras-plugged-into-the-hub) has the line to add.
- Pushover as an alert channel, alongside ntfy, Telegram and Discord. Create an application at
  [pushover.net/apps/build](https://pushover.net/apps/build), then paste its API token and your
  user key into the Alerts tab in Settings. Defect snapshots arrive as an attachment. Priority
  covers every notice the channel carries, warnings and recoveries included, and defaults to
  High, which bypasses the quiet hours set on the device. It works in both hub and local mode.
- Renaming a camera or a monitor. The name sits behind **Edit** in the camera registry and at
  the top of a monitor's settings.
- A fault grace period, in the Alerts tab in Settings. A camera or printer fault has to last
  this long before it pushes a notification, which is two minutes by default, so a wireless
  camera that drops out and comes straight back no longer reaches your phone. Raise it as far
  as fifteen minutes for a flaky one. It cannot be turned off, since an unwatched print is
  worth hearing about, and the dashboard shows every fault as it happens whatever it is set to.

### Changed

- An outage that nobody has answered is announced again every thirty minutes rather than only
  once, so a warning you slept through is still there in the morning.
- A camera that keeps dropping out and reconnecting is warned about once, naming the share of
  the last ten minutes it was actually delivering frames. Each drop is too short to announce on
  its own, but a print that is only being watched some of the time is worth knowing about.
- A dropped camera is re-attached on its own timer instead of waiting for the warning, so
  lengthening the grace period delays the notification and never the recovery.

### Fixed

- A long error from a test alert or a printer connection test wraps in the dialog instead of
  stretching it sideways.

## [2.4.0] - 2026-08-24

### Added

- A plugin store, in the Plugins tab in Settings. Plugins are written in JavaScript and run in
  a sandbox, drawing a panel on your dashboard or running a job on the hub. Install verified
  ones from the catalogue, or from a GitHub repo or a zip.
  [docs/plugins.md](docs/plugins.md) has the API, and [CONTRIBUTING.md](CONTRIBUTING.md) covers
  getting one listed.
- Each catalogue plugin has a page: an icon, screenshots or GIFs and its README, rendered the
  way GitHub renders it, with the permissions it will ask for and the author's reason for each.
  Everything is read from the plugin's repository at the pinned commit, so nothing new is
  installed or executed by looking. Installed plugins sit in the same list behind an
  Installed filter, a search box covers it all, every plugin's page opens from its card,
  and a plugin installed from a zip carries its page inside the zip.
- Four come as standard. Picture in picture floats a camera above your other windows, alert
  sounds plays a horn when a defect is caught, progress reports sends a tally of a print through
  your alert channels, and Spotify puts the current cover behind the dashboard.
- A five-page walkthrough on first load, covering what PrintGuard does, cameras and printers,
  monitors, and when inference runs and when it stands down. Each page carries a shot of the part
  of the dashboard it describes, as does the guide behind the ? in the header. It opens once in
  every browser that has not seen it.
- A Glass theme, alongside System, Light and Dark. The panels frost over whatever is behind
  them, which is what the Spotify plugin's cover shows through. It opens dark and as clear as
  the text can carry, and two sliders adjust how solid the panels are and how light or dark,
  with text taking whichever colour holds 4.5:1 over what the glass lets through.

- Plugins install switched off. Enable lists every permission with the author's reason for it,
  and it is all or nothing. An update that asks for more waits until you accept it.
- What you gave a plugin carries across updates from the repository it came from. A bundle that
  shares only its id starts with nothing.
- Enabling one shows what its code does against what it asks for. The catalogue is held to the
  same check, so a listed plugin is one whose code and claims agree.
- Plugins can reach the network on match patterns like `https://*.example.com/*`, hold a
  WebSocket open, and read what they fetch. Reaching your own network is a separate permission.
- Plugins can add printers, cameras and monitors, change settings and mint API tokens, each
  behind its own permission.
- Plugins can hold credentials they can never read back, and PrintGuard runs OAuth sign-ins on
  their behalf.
- Plugins can take camera stills and read risk history, each behind its own permission.
- A plugin can ship a `panel.html` and draw its own panel, with video and larger images. Panels
  drag, pin and hide with your monitors.
- Plugins can call each other on channels both sides declared.
- `PRINTGUARD_PLUGINS=off` starts the hub with every plugin switched off.

### Fixed

- The walkthrough and guide screenshots show whole panels, where several stopped mid-slider or
  mid-list. Dialogs and the walkthrough pages also move with a softer ease.
- `state.json` is written readable only by the account running the hub. It holds printer
  passwords, notifier keys and API token hashes, and was taking the system default.
- A plugin's credentials are scrubbed from bug reports.
- A plugin's own pages can no longer pull a live camera stream.
- A camera that keeps dropping out no longer alerts on every reconnect. A recovery is announced
  once the feed has held for a minute, and each one doubles what the next has to hold for, up to
  fifteen minutes. Outages are never delayed. Worth pulling if you run a camera on marginal
  wifi. Thanks to @subpanel0576 for the report.
- The `latest-intel` image now carries Intel's current GPU runtime, covering Arc, Battlemage
  and every iGPU from Tiger Lake on. Debian's driver predates Meteor Lake, so OpenVINO was
  handed no GPU and inference quietly stayed on the CPU. Gen8 to Gen11 iGPUs stay on the CPU
  path, since Intel publishes no current driver for them.
- The compute readout names the hardware, so `intel openvino` now reads `intel gpu` or
  `intel cpu`, and the log lists what the providers offered at start.
- The Getting Started progress bar is visible in dark and Glass, where its track was taking a
  colour that all but vanished into the panel behind it.
- A monitor whose printer reports a state PrintGuard cannot read now warns and says so on its
  panel. It keeps watching, which is the safe direction, but only an unreachable printer warned
  before, so a printer stuck in something like OctoPrint's "Connecting" ran inference at the
  camera's full frame rate with nothing explaining why. A printer that starts reporting again
  is announced as recovered even if it comes back idle.

## [2.3.12] - 2026-08-13

### Fixed

- The `latest-nvidia` image never carried the CUDA 12 runtime the TensorRT RTX provider
  links against, so since 2.3.7 it exited at startup with `libcudart.so.12: cannot open
  shared object file`. It carries it now. Thanks to @ForceConstant for the report.

## [2.3.11] - 2026-08-04

### Security

- **Picked up the `cryptography` 50.0.0 security fix** ([CVE-2026-69247](https://github.com/advisories/GHSA-g6cj-pr64-35w5),
  high). The flaw is in that library's PKCS#7 `EnvelopedData` decryption, which PrintGuard
  never calls: the package is here only as a dependency of the JWT and token libraries
  behind sign-in and push notifications, so no PrintGuard install was exposed. Nothing else
  changed in this release. Pull the new image if you want a clean dependency scan.

## [2.3.10] - 2026-08-04

### Added

- **You can now sponsor PrintGuard.** Apple charges $99 a year for the Developer Program, and
  without it the macOS desktop app cannot be signed or notarised, which is why macOS calls it
  an unidentified developer the first time you open it. Sponsorship goes towards that licence
  first, and nothing in PrintGuard is locked behind it. Nothing else changed in this release,
  so there is nothing to gain by updating from 2.3.9.

## [2.3.9] - 2026-08-03

### Fixed

- **The macOS desktop app no longer opens to a blank white window.** On 2.3.7 and 2.3.8 the
  app started, showed an empty window and never loaded, while the menu bar icon stayed
  alive: Core ML could not load the model from the app's own data folder, because the
  runtime's cache lookup rejects any path containing a space and macOS puts that folder in
  `~/Library/Application Support`. Nothing was watched for as long as the window sat there.
  Core ML now compiles the model each time the app starts, which adds about a fifth of a
  second to startup and no longer depends on where your data lives. Update and open the
  app; you can delete the leftover `model-cache` folder in the data directory.

- **When the server does fail to start, the window says so.** Instead of a blank page, it
  now shows what went wrong, the end of the log and where the full log is kept, so a broken
  start can be reported or fixed rather than guessed at. A failed start also no longer
  leaves the bundled streaming server running behind it, holding port 8554 against the next
  hub you start.

## [2.3.8] - 2026-08-02

### Added

- **Keep a copy of your diagnostics, or send them wherever you like.** The bug report
  dialog now has a **Download logs** button that saves exactly what a report would carry,
  the diagnostics bundle plus PrintGuard's own and the dashboard's recent logs, with every
  credential stripped and no camera frames, as a single zip. Read it before anything
  leaves your machine, attach it to a GitHub issue, or hand it to whoever is helping you.
  Nothing is sent when you download.

- **Read the changelog for any version, not just the pending ones.** The version chip in
  the header now opens a picker covering every published release, with the one you are
  running and the newest one both marked, so you can see what a version changed before you
  take it, or catch up on what you already have.

- **The live demo says what it cannot do.** Local mode now opens with a short notice
  covering the four things that need an installed hub: watching after the tab closes,
  network and printer cameras, Bambu Lab, Prusa and Elegoo printers, and GPU or NPU
  inference across several cameras. It appears once per browser, and the **local** chip in
  the header reopens it.

### Changed

- **The Docker image is a third smaller.** The amd64 image drops from 1.1 GB to 720 MB on
  disk, a 377 MB download becomes 263 MB, and arm64 from 623 MB to 566 MB. Compiled
  dependencies now ship without their debug symbols, and the 290 MB Intel GPU compute
  runtime moved into its own image. Pulls and updates are quicker, and nothing about how
  PrintGuard runs changes.
- **Intel GPU inference now uses the `-intel` image.** Pair `--device /dev/dri` with
  `ghcr.io/oliverbravery/printguard:latest-intel`, which carries the Intel GPU compute
  runtime; if you pass `/dev/dri` to the standard image today, switch tags to keep GPU
  inference. Intel **CPU** acceleration through OpenVINO is unchanged on the standard
  image, and NVIDIA hosts keep using `latest-nvidia`.
- **The report button in the header is now a bug icon** rather than a flag, so it is clear
  at a glance what it opens.
- **Elegoo and Prusa printers, and desktop notifications, are no longer marked
  experimental.** They have held up in use, so the warning is gone from their setup forms;
  nothing about how they are configured changes.

### Fixed

- **CPU inference is fast again after 2.3.7 cut it to a quarter of its throughput.** 2.3.7
  ran at most two frames at once on hosts that could sustain many more, so capacity fell
  from roughly 2,000 fps to under 500 on the same machine, and both LiteRT and ONNX Runtime
  were affected. PrintGuard now measures how far the runtime on your host actually scales
  instead of guessing from the core count, and runs that many frames at once. Expect the
  **capacity** readout to return to what 2.3.6 showed or better, on Intel CPUs through
  OpenVINO especially. Nothing to change: the measurement runs at startup and its result is
  in the log as `inference ready:`. Thanks to @hedger for the report.
- **A hub that is force quit or crashes no longer blocks the next one from starting.** The
  bundled streaming server was left running when PrintGuard did not exit cleanly, and it
  kept port 8554, so the next start, whether the desktop app, a container or another hub
  on that machine, failed with "address already in use" from an app that was no longer
  running. The streaming server now always stops with the hub, however the hub ends.

## [2.3.7] - 2026-07-24

### Added

- **Health checks can now read the running PrintGuard version.** The unauthenticated
  `/api/health` endpoint reports readiness and the installed version for uptime and update
  monitors without exposing printer, camera or configuration data.
- **Hub and desktop model inference now selects the fastest runtime on each machine.**
  Automatic mode benchmarks LiteRT and ONNX Runtime locally, with ONNX able to use Apple
  Core ML, Windows ML, Intel OpenVINO or NVIDIA TensorRT RTX. The new **Advanced** settings
  tab can pin either model runtime, and the dashboard's compute readout opens it directly.
  Docker and Unraid users can expose `/dev/dri` for Intel hardware, while NVIDIA hosts can
  use the `-nvidia` image with GPU passthrough.

### Fixed

- **Dashboard feeds no longer stick on "no signal" while the camera is live.** Opening a
  monitor's details or a dialog left a second player running for the same camera behind it,
  and once the platform paused that hidden one it never resumed — the tile stayed frozen
  under a "no signal" overlay although the camera was streaming and monitoring never
  stopped. A tile now hands its stream to whatever opens on top and takes it back on close,
  any feed that is paused resumes itself at the live edge, and the overlay only reads "no
  signal" when the camera really has none.
- **Webcams no longer drop out at random during long runs.** Every captured frame started a
  fresh pool of operating-system threads to convert it, faster than they could be reclaimed,
  so after a few minutes the feed froze and monitoring stopped until the camera restarted
  itself, while memory climbed by hundreds of megabytes. Capture now holds a flat thread
  count and steady memory over hours. This affected the desktop app's own webcams most, and
  MJPEG and Bambu cameras on any hub; a snapshot taken during inference could also read a
  half-converted frame.
- **Live risk no longer appears stuck at zero while inference is running.** PrintGuard now
  keeps the latest score in authoritative state, bounds and conflates live telemetry
  without dropping ordered events, and uses the engine clock for detailed history.

## [2.3.6] - 2026-07-19

### Fixed

- **Idle cameras no longer keep decoding and converting every frame.** When a printer is
  positively idle and nobody is viewing its feed, PrintGuard puts the camera in standby and
  resumes it automatically when printing or viewing starts. RTSP, RTMP and WHEP feeds are pulled
  on demand, while MJPEG, Bambu and device cameras keep their existing browser-compatible H.264
  bridge without running it unnecessarily. Unknown or unreachable printers remain monitored.
- **Desktop webcams now preview immediately after registration.** The camera stays live while its
  preview connects, then still enters standby after viewing or monitoring stops. Slow desktop
  camera startup no longer leaves orphaned captures running after the window closes.
- **Camera and monitor status lights no longer flicker between healthy colours.** Camera indicators
  now show stable availability, while monitor indicators stay green when watching and switch red
  only for a genuine defect alert.
- **RTSP cameras recover after a damaged stream.** If packet loss or decoder errors leave a camera
  offline, PrintGuard now replaces the failed reader and its MediaMTX pull automatically instead
  of retrying the same broken session until the camera is toggled manually.
- **Alert-only notifications now state that no printer action is configured.** This makes clear that
  detection and push alerts are still active when a printer is powered off or unreachable.
- **Printer actions and notifications no longer pause camera inference.** Slow or unreachable
  services are handled independently while monitoring continues, and genuinely stalled camera
  sources are replaced automatically after a fresh-frame timeout.

## [2.3.5] - 2026-07-15

### Fixed

- **Centauri Carbon printer status now stays connected instead of flickering offline.**
  PrintGuard keeps one local connection open for status checks, camera discovery and printer
  controls, then reconnects only if that session is lost. Connection tests are reliable, and
  original Centauri Carbon printers can still be reached while paused or in an error state.

## [2.3.4] - 2026-07-14

### Added

- **Elegoo printers can now be monitored and controlled directly on the local network.**
  Register a Centauri Carbon or Centauri Carbon 2 to read its job, progress and state,
  automatically add its chamber camera, and let PrintGuard pause or cancel a failed print.
  The same Elegoo option covers Neptune 4 Pro/Plus/Max and OrangeStorm Giga printers through
  their stock Moonraker service. Centauri Carbon 2 owners need to enable **LAN Only Mode** and
  enter the access code shown in the printer's network settings. Elegoo control is available in
  hub and desktop mode, keeps all traffic on your LAN, and never uses Elegoo's cloud.

### Fixed

- **Mobile pages no longer widen around connection errors or install controls.** Long printer
  test errors wrap inside their dialog, while the landing page keeps desktop download buttons
  and Docker commands within the viewport.

## [2.3.3] - 2026-07-13

### Added

- **WebRTC cameras with a WHEP endpoint can now be watched directly.** Paste a `whep://`
  or `wheps://` URL into **Cameras → Stream URL** and PrintGuard pulls the original feed
  through its bundled MediaMTX server, without converting it to MJPEG or adding another
  service. This also gives go2rtc users a lower-overhead bridge for printer cameras: use
  `whep://<go2rtc-host>:1984/api/webrtc?src=<stream>` instead of its MJPEG output. Cameras
  with proprietary WebRTC signalling, including camera-streamer and Creality feeds, still
  need their MJPEG endpoint or a bridge such as go2rtc.

### Fixed

- **Updates now load the matching dashboard instead of a cached older one.** The HTML shell
  is revalidated while Vite's content-hashed assets remain safely cached, so Docker browsers
  pick up the new interface on reload. Desktop builds also open a versioned local URL, which
  bypasses HTML cached by an earlier app version without erasing saved settings or camera state.

## [2.3.2] - 2026-07-10

### Fixed

- **Landing-page macOS install steps match current macOS.** The desktop-app panel on the
  [project site](https://oliverbravery.github.io/PrintGuard/) now shows the macOS Sequoia unlock
  path — **System Settings → Privacy & Security → Open Anyway** — in place of the old
  right-click → **Open** that newer macOS no longer offers. Website copy only; the app and Docker
  image are unchanged.

## [2.3.1] - 2026-07-10

### Changed

- **The macOS app installs like a normal Mac app.** The download now presents PrintGuard beside
  your Applications folder to drag it into, instead of a lone app icon. The builds are still
  unsigned for now, so the first launch needs one manual approval — and on macOS Sequoia that moved
  from the old right-click → **Open** to **System Settings → Privacy & Security → Open Anyway**
  (double-click the app once, then approve it there).

### Security

- **API token secrets stay out of the hub's logs.** Generating a token under **Settings → API &
  MCP access** now hands its one-time secret to the dashboard without that secret ever passing
  through the server's log writer, resolving a code-scanning finding about clear-text logging of
  sensitive data. The token is still shown once and only its hash is stored — nothing about your
  existing tokens changes.

## [2.3.0] - 2026-07-10

### Added

- **A desktop app for macOS and Windows — run a hub as an application.** PrintGuard now ships as a
  native app that runs the full hub from your menu bar / system tray. Close the window and the hub
  keeps watching, so it covers the multi-hour prints that matter; quit from the tray. The computer's
  own webcams register straight on the hub — the app's window offers them under **Cameras →
  This device**, and macOS asks for camera access the first time you register one — so they
  keep watching with every window closed (Linux Docker hubs can still attach mapped
  `/dev/video*` devices through the API). Reach it from your phone on the same network at `http://<computer>:8000`. Detection still runs entirely on
  your own machine; no frame leaves your hardware. Turn on **Start at login** and forget about it.
  Download it from the landing page or the
  [Releases page](https://github.com/oliverbravery/PrintGuard/releases) — the builds are unsigned for
  now, so the first launch needs a right-click → **Open** on macOS, or **More info → Run anyway** on
  Windows. On Linux, run the Docker hub as before. When a newer version ships, the update dialog
  offers the right download for your computer; the Docker hub keeps its pull instructions.

- **Native notifications on the desktop app.** The macOS and Windows desktop app can now post
  defect alerts to the operating system's own notification centre — with the snapshot attached —
  so a native banner reaches you even with the window closed and no phone app set up. Turn on
  **Desktop notification** under **Settings → Alerts** (it is offered only inside the desktop app,
  next to ntfy, Telegram and Discord); on macOS, allow notifications for PrintGuard the first time
  it asks. The Docker hub, which has no desktop of its own, keeps using the push channels.

- **Prusa printers now connect over PrusaLink.** Register a Prusa printer — MK4, MK4S, MK3.9,
  MK3.5, MINI, XL, CORE One, or an MK3/MK2.5 running PrusaLink on a Raspberry Pi — alongside
  OctoPrint, Klipper and Bambu. PrintGuard reads its job, progress and state, gates inference
  while it is idle, and can **pause or cancel** the print when a defect holds. Enable PrusaLink
  on the printer, then link it with its URL and the password shown under Settings → Network →
  PrusaLink (the username is `maker`). Everything stays on your network: PrintGuard talks to the
  printer directly and never to Prusa's cloud, so **PrusaConnect is not involved**. Like Bambu,
  Prusa is offered in **hub mode only**.

- **Report a bug straight from the dashboard.** Hit the ⚑ chip in the header, describe what
  happened, attach screenshots and optionally leave an email for follow-up — anonymously, no
  account needed. Each report carries a diagnostics bundle (version, platform, configuration,
  recent errors and warnings) with **every credential stripped**, and no camera frames unless
  you attach them yourself. Nothing is ever sent unless you submit a report.

- **Everything leaves a trace.** The hub now logs its whole lifecycle — boot, camera
  attach/drop, printer actions, alerts, rejected API and socket attempts — to `docker logs`,
  and the desktop app writes a self-rotating `printguard.log` beside its data, so problems on
  a computer with no terminal can still be diagnosed. Bug reports automatically attach the
  recent engine and interface logs, scrubbed of every credential, so a report carries the
  story leading up to the bug. Set `LOG_LEVEL=DEBUG` for deeper traces when asked during
  support.

- **A detection history for every monitor.** Open a monitor's detail page to see its defect risk
  charted over selectable periods, alongside a snapshot of every alert it fired — what the camera
  saw at the moment PrintGuard acted.

- **Monitor settings now explain themselves.** The alert threshold, sensitivity and
  consecutive-detections sliders carry inline hints on what each one does and which way to move
  it.

- **The `/api/v1` read surface now describes its response bodies.** PrintGuard's API reference
  (`docs/api.md`) documents the camera and monitor object shapes — including where a camera's
  failure signal lives (`last_result.prediction`), since the smoothed 0–1 defect score is a
  per-monitor quantity, not a field on the camera. The camera and monitor routes now carry
  response schemas too, so the interactive `/api/v1/docs` shows the shapes instead of empty bodies.

- **`POST /api/v1/classify` — score a single supplied frame.** Hand the model a frame directly
  (POST the bytes as `image/jpeg`, `read` scope, optional `?sensitivity=`) and get back
  `{prediction, distances, margin, defect_score}` — the same per-frame verdict the scheduler
  produces for a registered camera, without registering one. Useful for an external orchestrator
  that can reach a camera PrintGuard can't (e.g. a cloud tool tunnelling to a LAN printer), or an
  agent wanting a one-off check. Exposed both over REST and as a `classify_frame` MCP tool, so an
  agent can hand PrintGuard an image from the conversation and get a verdict back. Reuses the
  engine's own inference; hub only.

### Fixed

- Registering a camera could report "no frames" even though the stream was healthy — the hub
  gave a source eight seconds to produce a frame, which a freshly published "this device"
  camera or a slow-starting stream often exceeds. Registration now waits out a cold start
  before giving up.

## [2.2.2] - 2026-06-26

### Fixed

- **Bambu A1, A1 mini, P1P and P1S chamber cameras now show up on the dashboard.** Adding one of
  these printers registered the printer but not its chamber camera — PrintGuard kept probing the
  live camera stream instead of opening it, so no camera and no video appeared. The stream now
  opens on its first frame and the camera registers like any other. (X1- and H2-series cameras use
  RTSP and were never affected.)

## [2.2.1] - 2026-06-25

### Changed

- **One container, no second image, no terminal needed.** PrintGuard now ships as a **single
  image** with the streaming server built in — there is no separate MediaMTX container to install
  and no specific version of it to track down (the sticking point on Unraid and similar). Install
  it with a single `docker run`, the now one-service `docker-compose.yaml`, or **one click from
  Unraid Community Applications**. The hub still serves everything — dashboard, live video and all
  — on `:8000`; the camera-publish ports `8554`/`1935` are optional and only matter if a camera
  pushes a stream into PrintGuard. To put it on your network your own way — private over Tailscale,
  public behind Cloudflare Access or an auth proxy — see the deployment guide.

  *Upgrading from the two-container setup?* Pull the new image and remove the `mediamtx` service
  (and its `mediamtx.yml` mount) from your compose file — the built-in server replaces it. Your
  `/data` volume and settings carry over untouched.

- **Settings now save themselves.** Camera image adjustments (brightness, contrast, sharpness,
  rotation, crop) and monitor settings (thresholds, sensitivity, defect response, notifications)
  now apply **live everywhere the moment you change them** — the camera preview, dashboard tiles
  and risk gauges update as you drag, with no **Save** button to remember. A small **saved ✓**
  indicator confirms each change is stored, and anything still in flight is saved automatically
  when you close the panel. Notification channels, printers and Home Assistant (MQTT) keep an
  explicit **Save**, since they hold credentials or open a live connection and shouldn't act on
  half-typed input.

## [2.2.0] - 2026-06-25

### Added

- **Built-in guide and a setup checklist** — a new **?** in the header opens a Guide that explains
  every part of PrintGuard — cameras, printers, monitors, how detection and alerts work, and what
  you can automate — each with a shortcut that jumps straight to the right place. Until your first
  monitor is watching, the dashboard shows a **Getting started** checklist that tracks your progress
  from camera to printer to alerts to monitor, so you always know what to do next. Works the same in
  local (in-browser) mode.
- **Light, dark and custom themes** — pick **System** (follows your device), **Light** or
  **Dark** from the new header toggle or **Settings → Appearance**, or design your own. The
  theme editor lets you set every colour — surfaces, text, lines and the accent/ok/warn/bad
  status colours — with a live preview as you go, and your themes are saved and synced to every
  browser that opens the hub. The selection defaults to System, so each device follows its own
  light/dark preference until you choose one, and the correct theme paints on load with no
  flash. Works the same in local (in-browser) mode.
- **Customisable dashboard layout** — tap **Customise** (the ▦ in the header) to arrange the
  dashboard around your workflow: drag monitors into any order, **pin** the ones that matter
  to the front, and **hide** the ones you don't, with a tray to bring hidden ones back. The
  camera registry can be reordered and hidden the same way. Dragging works with mouse, touch
  and keyboard, your layout is saved and synced to every browser that opens the hub, and it
  works the same in local (in-browser) mode.
- **Home Assistant integration over MQTT** — point the hub at your MQTT broker (**Settings →
  Home Assistant (MQTT)**) and every monitor appears in Home Assistant automatically through
  MQTT discovery, each as its own device: a **Defect** problem sensor, defect-score and state
  sensors, the latest failure **snapshot**, an **Enabled** switch, and — when the monitor is
  linked to a printer — live status and progress with **Pause / Resume / Cancel** buttons.
  Control is two-way, so Home Assistant dashboards and automations can arm a monitor or stop
  a print, and the hub publishes an availability signal so entities show as unavailable if it
  goes offline. Monitor state is published on change rather than on every inference frame — a
  defect or printer-status transition appears at once while the live score updates in steps —
  so monitors never flood Home Assistant's history. The broker is yours and the bridge runs on
  the hub, so no frames leave your hardware. Optional TLS, username/password and custom topic
  prefixes are supported. Anyone
  with access to the broker can control PrintGuard, so treat broker access as you would the
  dashboard.
- **Accessibility pass** — the dashboard is now fully keyboard-operable and screen-reader
  friendly. Every control, camera and monitor tile is reachable by Tab with a clear focus
  outline; dialogs and the monitor panel trap focus while open, close on **Esc** or a click
  outside, lock the page behind them and return focus to wherever you left off; the
  **Settings** tabs follow the standard arrow-key pattern. Switches, tabs and icon buttons
  carry proper labels, defect alerts are announced aloud, and a "skip to monitors" link
  starts the page. Text, status colours and the light theme were tuned to meet **WCAG 2.2 AA**
  contrast, and all motion respects your system's reduced-motion setting.

## [2.1.2] - 2026-06-22

### Fixed

- **WebRTC camera feeds no longer fail silently.** PrintGuard reads cameras with FFmpeg,
  which cannot ingest WebRTC (WHEP/WHIP) streams. A camera that only offered WebRTC — most
  often a Klipper/Crowsnest setup on **camera-streamer**, the Crowsnest V5 default — was
  registered but produced no frames, with nothing to say why. Such streams are now detected
  up front: adding one by hand is rejected with a clear message pointing at the MJPEG
  (`…?action=stream`) or RTSP URL to use instead, and a printer that exposes only a WebRTC
  webcam raises a visible warning rather than quietly skipping it.
- **Klipper webcams on camera-streamer fix.** When Moonraker advertises a webcam as
  WebRTC, PrintGuard automatically attaches to the same feed's MJPEG endpoint (derived from
  the webcam's snapshot URL) instead of the unreadable WebRTC one, so no manual reconfiguration
  is needed. Webcams already served as MJPEG/HLS are unaffected.
- **Klipper webcam URLs resolve to the right port.** A webcam advertised by a relative path
  (e.g. `/webcam/?action=stream`) is now fetched from the printer's web port, where the stream
  is actually served, rather than Moonraker's API port (7125) — which carries no webcam routes
  and silently produced no frames when the printer was added with its `…:7125` base URL.

## [2.1.1] - 2026-06-19

### Added

- **Camera rotation** — every camera now has a rotation control (0°, 90°, 180°, 270°) in the
  camera registry. The rotation is applied to **both** the live view and the frames the
  on-device model runs on, so a camera mounted sideways or upside down can be set upright
  once and everything follows: monitoring, the crop region, REST/MCP snapshots and the
  images attached to defect alerts. Crops are defined on the rotated image, so what you see
  is what the model sees.

### Fixed

- Camera snapshots returned over the REST API and MCP now apply the same image pipeline as
  the live view and alert images (rotation, crop, brightness/contrast/sharpness) instead of
  returning the raw frame.

## [2.1.0] - 2026-06-19

### Added

- **Camera, printer and monitor registries** — printers (OctoPrint, Klipper, Bambu Lab) are
  now registered once in their own registry, exactly like cameras, then picked from a list;
  the registry is the only place to create or delete one. A **monitor** binds a registered
  camera and an optional registered printer and carries the inference thresholds and
  defect-response policy, so one printer connection can back several monitors and its
  connection details are entered once instead of re-typed per printer.
- **Bambu Lab printers** — link a printer over its local MQTT API alongside the existing
  OctoPrint and Klipper services, with the same pause/cancel-on-defect response, job and
  progress reporting, and inference gating. Enable **LAN Only Mode** and **Developer Mode**
  on the printer, then link it with its IP, serial number and access code — the form links
  Bambu's official setup guide. The protocol is MQTT over TLS, which needs a raw socket the
  browser sandbox forbids, so Bambu Lab is offered in **hub mode only** — the same
  constraint that already makes some notifiers hub-only.
- **Printer-exposed cameras** — when a registered printer's service exposes a webcam,
  PrintGuard registers it as a camera automatically (no stream URL to copy). A camera
  attached to the printer later is picked up from the camera registry's new **Printer
  cameras** tab with a **Refresh** button. Covers OctoPrint and Klipper (Moonraker) webcam
  streams and the Bambu Lab chamber camera — RTSP on the X1/H2 series and the proprietary
  port-6000 JPEG protocol on the A1/P1 series (hub mode). These cameras are managed by their
  printer: they cannot be removed on their own and are dropped with it, and the REST and MCP
  read surface strips the access codes their sources carry.
- **Setup guides in config forms** — each printer service and notification channel now
  shows a one-line setup hint and a link to its official setup docs, so steps taken
  outside PrintGuard (API keys, CORS, bot tokens, webhooks, LAN mode) are spelled out
  where you configure them.
- **Experimental tag** — a reusable badge that flags new, not-yet-battle-tested features
  and links to the issue tracker for reports. Bambu Lab carries it.
- **MCP server and REST API for hub mode** — agents and developers can now drive the
  same engine protocol the dashboard speaks. The Model Context Protocol server
  (Streamable HTTP, at `/mcp/`) lets an agent read monitor, printer and camera status, fetch
  the current camera frame as an image, and pause, resume or cancel a print; the versioned
  REST API at `/api/v1` exposes the same operations to any HTTP client, with the frame
  served as `image/jpeg`. Both are thin transports over the existing engine commands, so
  they never drift from the UI. See
  [docs/api.md](https://github.com/oliverbravery/PrintGuard/blob/main/docs/api.md).
- **Scoped access tokens, managed from the UI** — capability is configurable per token
  through cumulative `read` ⊂ `control` ⊂ `manage` scopes. Issue, name and revoke tokens
  from the dashboard (**Settings → API & MCP access**); each secret (a `pg_…` string) is
  shown once and stored only as a SHA-256 hash, and tokens are managed over the dashboard's
  own protocol, never over the API itself. With no token issued the surface is read-only
  behind your existing auth proxy; issuing scoped tokens unlocks control and management, and
  MCP hides any tool a token cannot use.
- **Update notifications** — the hub checks the public GitHub releases once a day for a newer
  version and flags it in the header. A dialog shows the changelog for every version above
  the one you run and the `docker compose pull && docker compose up -d` command to upgrade.
  The check runs server-side with no telemetry and can be switched off in **Settings →
  Software updates**; local mode, which is always the latest deployed build, never calls out.

### Changed

- **The dashboard entity is now a "monitor".** What 2.0 called a printer — a camera bound
  to a service with thresholds — is a monitor; the printer is the registered service
  connection it points at. Upgrading from 2.0 preserves registered cameras, but printers
  must be re-registered and their monitors re-created.

### Fixed

- Klipper's API-reference link pointed at Moonraker's old `/web_api/` page, which now
  404s; repointed to the current reference.

## [2.0.1] - 2026-06-15

### Added

- `LICENSE.md` with the full GNU General Public License v2 text, matching the
  `GPL-2.0-only` declaration in `pyproject.toml`.

## [2.0.0] - 2026-06-15

A ground-up rewrite. One Python engine now runs everywhere — in your browser on Pyodide
or on a server on CPython — with every runtime difference behind a single `Platform`
contract. Nothing from 1.x is migrated: a 2.0 hub starts from a fresh configuration.

### Added

- **Local mode** — the full engine runs in the browser (Pyodide, with
  [LiteRT.js](https://developers.google.com/edge/litert) WASM inference). Nothing is
  installed and no frame leaves the device; a
  [live demo](https://oliverbravery.github.io/PrintGuard/) deploys to GitHub Pages on
  every release.
- **Klipper (Moonraker) integration** alongside OctoPrint: read printer state, pause or
  cancel jobs, with per-printer thresholds, consecutive-detection counts and cooldowns.
- **ntfy, Telegram and Discord notifications**, each carrying a snapshot of the defect.
- **Live video via MediaMTX** — pull any RTSP/RTMP/HTTP source, publish this device's
  camera over a WebSocket, auto-discover streams already pushed to the server. Playback
  is HLS served through the hub's own port, so a single HTTPS port — and the auth proxy
  in front of it — covers the dashboard, control and video.
- **Print-aware gating** — printers linked to a service are only watched while they
  actually print; inference stands by when they sit idle.
- **Fail-safe watchdog** — warnings on the dashboard and through notification channels
  when a camera drops, a feed freezes or a printer service stops answering; a failed
  pause is announced, never swallowed.
- **Fair multi-camera scheduling** — inference capacity is shared evenly across as many
  cameras as the hardware sustains.

### Changed

- The UI is rewritten in React + TypeScript; one dashboard serves both modes.
- Inference moved from PyTorch/ONNX Runtime to LiteRT (TFLite): a ≈5 MB ShuffleNetV2
  encoder classified by nearest prototype, with per-printer sensitivity and threshold
  sliders mapped to prototype distances.
- Cameras are network streams through MediaMTX instead of host devices, so the container
  no longer needs `--privileged`.
- Securing a hub is delegated to an identity layer in front — Tailscale, Cloudflare
  Access or oauth2-proxy, documented step by step in
  [docs/deployment.md](https://github.com/oliverbravery/PrintGuard/blob/main/docs/deployment.md)
  — instead of in-app SSL certificates and tunnel management.
- Docker is the only supported distribution: multi-arch (`amd64`, `arm64`) images on
  [`ghcr.io/oliverbravery/printguard`](https://github.com/oliverbravery/PrintGuard/pkgs/container/printguard),
  with a compose file that includes MediaMTX.

### Removed

- The PyPI package — use the Docker image, or local mode for an install-free run.
- Web push notifications and VAPID key setup — replaced by ntfy, Telegram and Discord.
- The setup page's SSL certificate generation and built-in Cloudflare/ngrok tunnelling —
  replaced by
  [docs/deployment.md](https://github.com/oliverbravery/PrintGuard/blob/main/docs/deployment.md).
- 32-bit ARM (`arm/v7`) images — `arm64` (Raspberry Pi 4/5) remains supported.

[2.6.0]: https://github.com/oliverbravery/PrintGuard/compare/v2.5.0...v2.6.0
[2.5.0]: https://github.com/oliverbravery/PrintGuard/compare/v2.4.1...v2.5.0
[2.4.1]: https://github.com/oliverbravery/PrintGuard/compare/v2.4.0...v2.4.1
[2.4.0]: https://github.com/oliverbravery/PrintGuard/compare/v2.3.12...v2.4.0
[2.3.12]: https://github.com/oliverbravery/PrintGuard/compare/v2.3.11...v2.3.12
[2.3.11]: https://github.com/oliverbravery/PrintGuard/compare/v2.3.10...v2.3.11
[2.3.10]: https://github.com/oliverbravery/PrintGuard/compare/v2.3.9...v2.3.10
[2.3.9]: https://github.com/oliverbravery/PrintGuard/compare/v2.3.8...v2.3.9
[2.3.8]: https://github.com/oliverbravery/PrintGuard/compare/v2.3.7...v2.3.8
[2.3.7]: https://github.com/oliverbravery/PrintGuard/compare/v2.3.6...v2.3.7
[2.3.6]: https://github.com/oliverbravery/PrintGuard/compare/v2.3.5...v2.3.6
[2.3.5]: https://github.com/oliverbravery/PrintGuard/compare/v2.3.4...v2.3.5
[2.3.4]: https://github.com/oliverbravery/PrintGuard/compare/v2.3.3...v2.3.4
[2.3.3]: https://github.com/oliverbravery/PrintGuard/compare/v2.3.2...v2.3.3
[2.3.2]: https://github.com/oliverbravery/PrintGuard/compare/v2.3.1...v2.3.2
[2.3.1]: https://github.com/oliverbravery/PrintGuard/compare/v2.3.0...v2.3.1
[2.3.0]: https://github.com/oliverbravery/PrintGuard/compare/v2.2.2...v2.3.0
[2.2.2]: https://github.com/oliverbravery/PrintGuard/compare/v2.2.1...v2.2.2
[2.2.1]: https://github.com/oliverbravery/PrintGuard/compare/v2.2.0...v2.2.1
[2.2.0]: https://github.com/oliverbravery/PrintGuard/compare/v2.1.2...v2.2.0
[2.1.2]: https://github.com/oliverbravery/PrintGuard/compare/v2.1.1...v2.1.2
[2.1.1]: https://github.com/oliverbravery/PrintGuard/compare/v2.1.0...v2.1.1
[2.1.0]: https://github.com/oliverbravery/PrintGuard/compare/v2.0.1...v2.1.0
[2.0.1]: https://github.com/oliverbravery/PrintGuard/compare/v2.0.0...v2.0.1
[2.0.0]: https://github.com/oliverbravery/PrintGuard/compare/v1.0.0b3...v2.0.0
