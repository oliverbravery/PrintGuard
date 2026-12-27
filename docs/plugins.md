<div align="center">

# Plugins

[Docs](README.md) · [Printers](printers.md) · [Cameras](cameras.md) · [Monitoring](monitoring.md) · [Notifications](notifications.md) · [Training frames](feedback.md) · [Hardware](hardware.md) · [Deployment](deployment.md) · [API & MCP](api.md) · **Plugins** · [Writing plugins](plugin-development.md) · [Architecture](architecture.md) · [Troubleshooting](troubleshooting.md)

</div>

Plugins add features to PrintGuard. You can keep a camera feed above your other windows, for example, or ask a second model to check for false alarms.

- [What plugins are](#what-plugins-are)
- [Plugins in the catalogue](#plugins-in-the-catalogue)
- [Installing a plugin](#installing-a-plugin)
- [Verified and third party](#verified-and-third-party)
- [Enabling a plugin](#enabling-a-plugin)
- [Checking defect alerts](#checking-defect-alerts)
- [Updates](#updates)
- [Permissions](#permissions)
- [What a plugin can and cannot do](#what-a-plugin-can-and-cannot-do)
- [Credentials](#credentials)
- [Switching plugins off at boot](#switching-plugins-off-at-boot)
- [Writing a plugin](#writing-a-plugin)

## What plugins are

A plugin can run in the dashboard, on the hub or both. A sound alert needs an open browser tab. Progress reports run on the hub, so you can close the dashboard and still get updates.

![The Spotify plugin's row under two monitors, with the cover art behind the dashboard](assets/plugins-live.png)

You can pin, hide and rearrange plugin rows just like monitors. Some plugins add a button beside the camera feed or a section to the monitor's Configure tab.

## Plugins in the catalogue

I keep the source for the catalogue plugins in [`plugins/`](../plugins).

| Plugin | What it does | Permissions |
|---|---|---|
| [Picture in picture](../plugins/picture-in-picture) | Adds a button on every monitor to pop its live camera out into a floating window | `state:read`, `camera:view` |
| [Alert sounds](../plugins/alert-sounds) | Plays a sound in your browser when a monitor raises an alert | `state:read`, `sound` |
| [Progress reports](../plugins/progress-reports) | Sends regular updates on your print through your alert channels | `state:read`, `alert:send` |
| [Second opinion](../plugins/second-opinion) | Uses a vision model to check for false alarms or suggest why a print failed | `alert:verify`, `camera:frames`, `print:preview`, `net`, `net:local` |
| [Spotify](../plugins/spotify) | Shows what's playing and lets you control playback. The Glass theme uses the album cover as your background | `net`, `oauth`, `background` |

## Installing a plugin

![Plugins in Settings, with one plugin installed, three more in the catalogue, a box for a repository and a button to import a zip](assets/plugins.png)

Open Plugins in Settings. You can install a plugin from any of these sources.

| Source | How to install |
|---|---|
| The catalogue | Open a plugin to see its screenshots, instructions and permissions. Click Install |
| A GitHub repository | Enter `owner/repo` or `owner/repo/path@branch` (full `https://github.com/owner/repo` URLs and `@tag` / `@sha` refs work too) |
| A local `.zip` | Click **Import a .zip** (up to 12 MB) containing a single `plugin.json` and its accompanying files |

If GitHub can't fetch a file, PrintGuard shows the HTTP status code. It ignores a 404 for an optional file.

![The Spotify plugin's page in the store, with its screenshot, its README and the permissions it will ask for](assets/plugin-page.png)

Open an installed plugin to read its instructions. PrintGuard displays the README as Markdown and strips unsupported HTML.

The catalogue only shows plugins for your platform. If a plugin needs a newer version of PrintGuard, you'll see which version to install first. The same checks apply to manual installs.

## Verified and third party

I review the code in the default catalogue. Verified means the plugin's manifest and code match the exact version I reviewed. If you use a different `catalogue_url`, PrintGuard checks against that catalogue instead.

Other plugins appear as third party. Read the code before you enable one. PrintGuard runs all plugins in the same sandbox.

A matching zip also counts as verified. PrintGuard loads its README, icon and screenshots from the commit listed in the catalogue.

Before you enable a plugin, PrintGuard checks its JavaScript against the permissions it asks for.

| Finding | What it means |
|---|---|
| Asks for a permission but never uses it | The manifest requests more than the code actually touches |
| Uses a permission without asking. PrintGuard will refuse it | PrintGuard blocks the call |
| Uses something, so its reach cannot be read from the code | The code builds a command, URL or channel name dynamically at runtime |

These warnings come from reading the code. PrintGuard checks permissions again when the plugin runs.

## Enabling a plugin

Plugins start off disabled. Turn one on to see which permissions it needs and why. You can accept the whole list or leave the plugin off. Switching it off later keeps your choices.

Check which URLs the plugin can contact, where it signs you in and which other plugins it can talk to.

## Checking defect alerts

Installing [Second opinion](../plugins/second-opinion#set-it-up) doesn't send any pictures. Set up the model, then open a monitor's Configure tab and choose Second opinion under Alert checks.

### Connecting a model

| Service | What to enter in Second opinion |
|---|---|
| Ollama on the same computer as the desktop app | Choose Vision language model, enter `http://localhost:11434/v1/chat/completions` and use the name of the vision model you installed |
| OpenAI | Choose Vision language model, enter `https://api.openai.com/v1/chat/completions` and the name of a model that accepts images |
| OpenRouter | Choose Vision decision model. This fills in `https://openrouter.ai/api/v1/decisions` and `google/gemini-decision-2` |

If you run PrintGuard in Docker, `localhost` points to the container. Use an address the container can reach. Choose whether to send your saved API key again if you change the URL or model type. Keys require HTTPS.

### What the model decides

Verify alerts is on when you select a verifier. A model can dismiss a real failure, so only use it if you're happy for it to stop a pause, cancellation or notification. You can turn on Identify failures on its own to get a suspected cause in History and MQTT.

A language model replies with a single label. A decision model scores a list of possible answers. For Second opinion I set the minimum score at 85% to dismiss an alert and 80% to confirm a failure. A lower score counts as unsure.

Second opinion sends the picture that triggered the alert, a newer frame if available and a preview of the current layer if PrintGuard has one. It doesn't send the G-code file. Identify failures can send these even with notifications off. Set Verifier to Off to stop checks on that monitor.

If your verifier accepts print previews, you can also choose a layer context plugin. The [Layer supports example](examples/layer-supports) tells the model when the slicer marked supports. The verifier can forward the note and image even if the layer plugin has no network permission.

See [Checking an alert](notifications.md#checking-an-alert) for timing and what happens if a check fails.

## Updates

PrintGuard keeps the exact version you installed from GitHub. Click Update on the plugin page to check the original branch, or the repository's default branch if you didn't pick one.

If an update asks for more access, PrintGuard switches the plugin off until you approve it. This includes new permissions, URL patterns, links to other plugins and OAuth scopes. A change to the sign-in URL also signs you out.

| Reinstalling over | Saved grants, plugin data and credentials |
|---|---|
| Same GitHub repo and path | Preserved |
| A `.zip` over a previous `.zip` | Data and credentials carry over if nothing new is requested; permissions are re-prompted |
| A different source | Starts fresh |

If you upgraded from before 2.6.0 and had a plugin accessing local network addresses without `net:local`, it stays installed (with its data and credentials intact) but switched off, with a startup warning prompting you to accept **Reach your own network**. Pre-2.6.0 plugins with plain `http://` OAuth URLs are removed on startup with a warning since insecure OAuth endpoints are no longer allowed.

## Permissions

| Permission | What it allows |
|---|---|
| `state:read` | Read monitor names, scores and alerts plus camera/printer status, and receive live score, alert, warning, printer and error events |
| `camera:view` | Embed a live camera player in its panel |
| `sound` | Play short alert sounds or media inside its panel |
| `monitor:control` | Enable, disable and retune monitors |
| `printer:control` | Pause, resume and cancel prints |
| `notify` | Show toast messages on the dashboard |
| `alert:send` | Push notifications through your configured ntfy, Pushover, Telegram, Discord or desktop channels |
| `alert:verify` | Check an alert on a monitor where you select this verifier, and stop its pause, cancellation or push. Also needs `camera:frames` |
| `print:preview` | See the matching library print's slicer metadata, thumbnail and expected shape up to this layer during a check |
| `print:gcode` | Read the current layer's raw slicer instructions and comments during a check. Also needs `print:preview` |
| `print:context` | Share a note or image with the verifier you select. Also needs `print:preview` |
| `net` | Make HTTP/WebSocket requests to the public URLs declared in its manifest |
| `net:local` | Reach addresses on this machine or your local network (private IPs, `localhost`, `.local`, `.lan`, `.home`, `.home.arpa`, `.internal`, `.localhost`, wildcards matching them like `*.local` or `*.168.1.50`, and IPv4-mapped IPv6 addresses) |
| `monitor:manage` | Create and delete monitors |
| `camera:control` | Rename cameras and adjust brightness, contrast, sharpness, crop, rotation and detection rate |
| `camera:manage` | Register/delete cameras and scan for unregistered devices |
| `camera:frames` | Grab still frames from cameras and read raw image pixels |
| `history:read` | Read monitor risk history and past alerts |
| `printer:manage` | Add, edit, test and delete printers, refresh printer webcams and list integrations |
| `settings` | Modify Settings (alert channels, theme, etc.), send test alerts and list notifiers |
| `tokens` | Create and revoke API tokens |
| `oauth` | Run an OAuth sign-in flow and use the resulting token |
| `link:provide` | Expose channels that other plugins can call |
| `link:consume` | Call channels exposed by specific other plugins |
| `background` | Set a background image behind the dashboard (visible through Glass theme panels) |
| `routes` | Serve custom HTTP pages/endpoints under `/plugins/<id>/` (can read incoming request headers) |
| `gate` | Inspect and allow/reject every other HTTP request to the hub (allow decisions cache for 10 seconds per identical method, path, query and inspected headers) |

Every permission needs a reason or the plugin won't install. You'll see the author's reason alongside PrintGuard's description when you enable it.

A plugin can trigger a device scan (`camera:manage`), printer test (`printer:manage`) or test alert (`settings`), though PrintGuard never passes the test results back to the plugin.

Each plugin can save up to 16 KB in PrintGuard's state file without asking for permission.

## What a plugin can and cannot do

PrintGuard checks what a plugin can read and which actions it can take. For example, a plugin can show a live feed with `camera:view`. To read the pixels it also needs `camera:frames`.

```mermaid
flowchart LR
    engine["PrintGuard"] -- "the state its permissions allow" --> plugin["Plugin in its sandbox"]
    plugin -- "what to draw, things to do" --> check{"Granted?"}
    check -- "yes" --> engine
    check -- "no" --> refused["Refused"]
```

A plugin can include up to three code files, each isolated in its own sandbox:

| File | Where it runs |
|---|---|
| `plugin.js` | A hidden opaque-origin iframe in the dashboard with `default-src 'none'` |
| `panel.html` | A visible opaque-origin iframe allowing only its own markup, styles and inline scripts |
| `worker.js` | [QuickJS](https://github.com/quickjs-ng/quickjs) compiled to WebAssembly inside wasmtime on the hub |

Dashboard iframes are only allowed to load once from the hub; if a plugin tries to navigate its iframe elsewhere, PrintGuard destroys it immediately with `sandbox navigated away`.

| Threat | How PrintGuard stops it |
|---|---|
| Exfiltrating data | Neither sandbox has direct sockets. Browser iframes run with `connect-src 'none'`, block external scripts and strip WebRTC; the hub worker has no WASI network and no filesystem. All outbound requests go through PrintGuard to manifest-declared URLs only (aside from the three config permissions noted below), redirects are never followed, and without `net:local`, hostnames are resolved once and blocked if any resolved IP is non-public (see [What a browser still allows](#what-a-browser-still-allows)) |
| Reading stored credentials | Engine state is filtered down to permission-allowed fields. Printer passwords, notifier keys, MQTT credentials and API tokens aren't exposed by any permission (except `routes` and `gate`, which receive `Cookie` and `Authorization` headers on requests they handle) |
| Spying on camera feeds | Cameras in plugin panels are placeholders rendered by PrintGuard's own player, so video frames never enter the sandbox. Reading actual pixels requires the separate `camera:frames` permission, and plugin routes can't access live streams |
| Freezing or crashing the hub | Workers run with strict memory and CPU budgets, and calls queued longer than 5 seconds are dropped. Any plugin that errors or returns malformed data is disabled immediately with an error report |
| Calling the hub's own API | Every outbound request, OAuth exchange and WebSocket made on behalf of a plugin carries an `X-PrintGuard-Plugin` header the plugin can't forge or strip; the hub returns `403` to any request bearing that header, and MediaMTX requires a per-boot hub credential |
| Bypassing a broken `gate` plugin | If a `gate` plugin crashes, gets switched off by a permission-expanding update, or fails to load on boot, the hub fails closed and rejects requests until you re-enable, reinstall, remove or restart with plugins off |
| Exceeding granted permissions | Every command maps to a permission enforced at the sandbox edge |
| Spoofing PrintGuard UI | `plugin.js` returns abstract UI nodes that PrintGuard renders itself. `panel.html` renders inside a clearly labelled plugin panel. Custom `routes` pages run in a separate sandboxed origin |
| Tampering after review | Catalogue entries pin SHA-256 hashes of the manifest and every source file at a specific commit |

Check the addresses a plugin can set as well as the ones it can contact. With `settings`, `printer:manage` or `camera:manage` it can tell PrintGuard to contact an address outside its URL list, for example by adding a camera. PrintGuard flags these permissions when you enable the plugin.

### What a browser still allows

Browser plugins have three limits worth knowing about.

| What's still possible | Impact |
|---|---|
| An iframe navigates to another URL on your hub | One request to the hub; the dashboard destroys the iframe as soon as it loads |
| An iframe injects `<link rel="preconnect">` in Safari | No HTTP request or body, though the chosen hostname leaks a few bytes via DNS lookup |
| A page served via `routes` under `/plugins/<id>/` navigates the tab to another site or opens WebRTC | It can pass data in the target URL (the page itself can't load external resources or make fetch calls, though a browser tab can always navigate away) |

The browser sandbox test suite runs in both Chromium and WebKit (Safari's engine). Firefox isn't currently part of the automated sandbox tests.

## Credentials

Plugins can write credentials (like a printer password if granted `printer:manage`), though they can never read them back. A plugin with `printer:manage` or `settings` can test an already-saved printer or notifier using its stored key at its saved address.

If a plugin needs its own API key, enable it and open its page under Plugins in Settings. PrintGuard stores the key and adds it to requests for the plugin.

Check the URLs before saving a key. A plugin with `net` can ask PrintGuard to send the key to an address on its list. The key itself stays out of the plugin's sandbox, its saved data, dashboard state and bug reports.

For services such as Spotify, register your own app with the provider.

1. Open the plugin's page and click **Create one** to open the service's developer portal.
2. Register an app using the exact **redirect URI** shown on the plugin page.
3. Paste the new **client ID** back into PrintGuard.
4. Click **Connect** and sign in.

The redirect URI is your PrintGuard origin plus `/oauth/callback` (using `127.0.0.1` instead of `localhost`, since providers like Spotify reject `localhost`). Sign-in uses PKCE so no client secret is needed. Clicking **Disconnect** forgets your tokens while keeping your client ID saved.

## Switching plugins off at boot

A `gate` plugin decides which requests get through to the hub. If it fails, it can lock you out.

To start with all plugins off, set `PRINTGUARD_PLUGINS=off` and restart the hub. Remove or fix the plugin before switching plugins back on.

See [Deployment](deployment.md#plugins) for the Docker Compose snippet and extra notes on exposing a hub with `routes` or `gate` plugins.

## Writing a plugin

Start with a `plugin.json` file and up to three JavaScript or HTML files. There's no build step. [Writing plugins](plugin-development.md) walks through an example and explains how to submit yours to the catalogue.
