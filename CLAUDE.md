# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

PrintGuard watches 3D-printer cameras with an on-device vision model, pauses the printer
on a sustained defect, and pushes a snapshot alert. It runs as a self-hosted **hub**, either
the Docker image or the macOS and Windows desktop app, and that is the only way to run it.
Detection stays local. Pictures can go to configured alert channels and MQTT, to plugins with
camera and network grants, and to training when the user submits a review. An opt-in verifier
is asked before an alert pauses, cancels or pushes, and only its dismissal stops one: an unsure
answer, an error or a timeout lets the alert go ahead. Failure identification alone never holds
up a printer action, and neither holds up a fault warning or a camera loss pause.

## Commands

```bash
uv sync                                   # Python engine + hub server (use uv, never pip)
uv run printguard                         # hub on :8000 (MediaMTX is bundled into the image. For video in dev: brew install mediamtx, 1.19.0 or newer, && MEDIAMTX_BINARY=$(which mediamtx) uv run printguard)
cd web && npm install && npm run dev      # UI hot-reload on :5173, proxied to :8000

uv run --locked scripts/stage_models.py   # check model licences against the file list
uv run pytest                             # engine simulation + adapter contract tests
uv run pytest tests/test_engine.py::test_fair_allocation_and_dedup   # a single test (asyncio_mode=auto)
cd web && npm run typecheck               # strict TypeScript over the UI
cd web && npm run test:sandbox            # the browser plugin sandbox in Playwright, chromium and webkit
cd web && npm run build                   # production UI build
cd feedback-worker && npm ci && npm test  # the training inbox Worker
bash tests/saved_states/capture.sh 3.0.1  # what a release saves, from its image (Docker, port 8010)
```

There is no Python lint step. The **tests** check in CI runs `uv run pytest`, on Python 3.12 and
again on the image's 3.14, `npm run typecheck` and `npm run test:sandbox` in
`web/`, and the feedback Worker's `typecheck` and tests.

To keep CI fast, those run as parallel jobs, and `tests` is only a gate that passes once they all
have, so branch protection never changes. Playwright is sharded four ways per browser with
`fullyParallel`, inside the `mcr.microsoft.com/playwright` image matched to the lockfile's
version, so every test in `web/tests/` must stand alone and never rely on another running first.
Shards split by test count, so the slow `a11y.spec.ts` tests fill shard 1. To check a shard as
CI runs it use `npx playwright test --project=sandbox-webkit --shard=1/4`, and to rebalance change
the `shard` list in `.github/workflows/ci.yml`. Add a new suite as its own job that the `tests`
gate `needs`, not as a step on an existing one.

## Architecture

Read [docs/architecture.md](docs/architecture.md) for the full picture and diagrams. The
essentials a change must respect:

- **The engine decides, the platform does.** The engine's own logic in `printguard/engine/` does
  no I/O. Inference, capture, HTTP, sockets, JPEG coding and storage live
  behind the `Platform` protocol in [`engine/platform.py`](printguard/engine/platform.py),
  implemented for the hub in `server/platform.py` and in memory by `tests/fakes.py`. **The
  engine never imports from `server/`.** When engine code needs a runtime service, add it to
  the `Platform` protocol and implement it on the hub and in the fake. There is no local or
  browser mode any more (removed in 2.5.0), so never add a mode, a `browser_ok`-style flag or
  an optional capability for a runtime that does not exist.

- **The engine owns one JSON command/event protocol.**
  [`engine/engine.py`](printguard/engine/engine.py) dispatches commands through its
  `_handlers` map and broadcasts events to subscribed transport "sinks". `state_event()`
  is the full snapshot the UI renders, and any new engine-owned data the UI needs is added
  there. The UI is **presentation-only** - it never holds logic the engine should own, and
  it reaches the engine over one WebSocket (`/api/ws`), bar a sliced file's bytes, which go to
  `POST /api/prints`. Its pages are hash routes in [`web/src/router.tsx`](web/src/router.tsx),
  so the dashboard keeps working under a proxy subpath, and only true modals stay in the store's
  `dialog`.

- **Resources vs monitors.** A **camera** (video source) and a **printer** (control-service
  connection) are registered resources, created/deleted only in their registry. A
  **monitor** binds one of each (printer optional) and carries the thresholds and
  defect-response policy. A printer integration that exposes a webcam auto-registers it as a
  camera owned by that printer.

- **Detection.** Keep the model definitions and sensitivity settings in the engine. Time
  synthetic frames on the hub. The detection percentages come from saved prints and stay
  separate from the speed each hub measures. Use percentages in the UI and docs, and use
  the Pi 5 for published speed comparisons.

- **Model releases.** Keep all weights out of Git, Docker images and desktop installers.
  Commit the file hashes, licence terms and upstream notices before publishing any weights
  on GitHub Releases. Download only on request. See [CONTRIBUTING.md](CONTRIBUTING.md#model-weights).

- **Adapters are the extension points.** Printer integrations
  ([`engine/integrations/`](printguard/engine/integrations/)) and alert notifiers
  ([`engine/notifiers/`](printguard/engine/notifiers/)) subclass `IntegrationAdapter` and
  `NotifierAdapter` in their package's `base.py`, which share
  [`engine/adapters.py`](printguard/engine/adapters.py). They reach HTTP services through
  `platform.http` so the tests can pin every request, and are registered in their package
  `__init__.py`. An adapter built on a vendor's client library (Bambu, Elegoo Centauri, PrusaLink,
  the native notifier) opens its own connections, the main place engine code does its own I/O
  ([docs/architecture.md](docs/architecture.md#the-platform-contract) lists them all), and its tests monkeypatch the adapter's private connection functions.
  Adding one needs no other code change - the config form, connection test, polling and
  actions all follow from the adapter. CONTRIBUTING.md has the step-by-step.

- **Plugins are third-party code, and none of it runs in the engine.**
  [`engine/plugins.py`](printguard/engine/plugins.py) only sources and hash-pins it. Execution
  is a sandbox on each side (an opaque-origin iframe in the dashboard for `plugin.js` and
  `panel.html`, QuickJS in WebAssembly on the hub for `worker.js`, via
  `platform.plugin_runtime`). A plugin returns a view and a list of effects and
  performs nothing itself, and each side checks every effect against the granted permissions
  before acting: the engine cannot tell a plugin's command from the dashboard's. `PERMISSIONS`
  in that module is the single policy both sides apply.

- **The programmatic surface adds no logic.** The REST API (`server/api.py`, `/api/v1`) and MCP
  server (`server/mcp.py`, `/mcp`) are thin transports over the engine, with every command going
  through `engine.request()`, scoped by cumulative `read ⊂ control ⊂ manage` tokens. The Home Assistant MQTT bridge
  (`server/mqtt.py`) is a third such transport: it consumes engine events via `add_sink` and
  routes inbound commands through `engine.request()`, publishing one Home Assistant device
  per monitor via MQTT discovery (config in `settings.mqtt`, gated by broker access). None
  add logic, so they cannot drift from the dashboard.

- **Fail safe, fail loud.** A monitor's `watching` state gates inference, and only a *positive*
  "not printing" stands it down (losing the signal keeps the last answer). Nothing on the alert
  path swallows errors - failed printer actions, notifier failures, an alert picture that cannot
  be encoded and dropped feeds emit `error`/`warning` events. See `engine/watchdog.py`.

- **State** persists through `platform.load_state()`/`save_state()`, a JSON file in the
  hub's data directory.

## Conventions

- **No comments, let names document intent.** The TypeScript/React UI carries **no** comments
  or JSDoc - never narrate what the code does. Everything under [`plugins/`](plugins) is the
  exception, since it is what a plugin author reads to learn the API:
  [`plugin.d.ts`](plugins/plugin.d.ts) carries TSDoc on every member for the hover, and the
  shipped plugins are commented throughout to work as examples. In the Python engine/server,
  every module, class and public method gets a docstring, but still no inline comments unless
  the *why* is genuinely non-obvious.
- **Docstrings are Google style.** A summary line, then `Args:`, `Returns:` and `Raises:`
  whenever the function takes arguments, gives something back or fails. Never repeat a type
  there: the signature is annotated, so say what a value means, not what it is.
- **Minimal and consolidated.** No fallbacks, defensive guards or speculative abstractions
  unless asked. Prefer extending/refactoring existing code over adding parallel variants,
  and delete code a change makes dead.
- `from __future__ import annotations` heads every Python module. Type everything.
- **The version lives only in `pyproject.toml`.** Read it at runtime via
  `importlib.metadata.version("printguard")` and bump it with `uv version --bump {patch,minor,major}`.
- **Tests.** `tests/test_engine.py` simulates the engine against `tests/fakes.py`
  (`FakePlatform`). `tests/test_engine_detectors.py` covers switching and confirmation,
  `test_detector.py` the detector outputs, `test_benchmark.py` the hardware tests and
  recommendations, `test_scheduler.py` the live check rates and camera caps, and
  `test_model_store.py` model downloads and verification. `tests/test_adapters.py`
  pins each adapter's exact request shapes.
  `tests/test_plugin_runtime.py` runs real JavaScript in the shipped QuickJS build to hold the
  hub's plugin sandbox to what it promises, and `web/tests/sandbox.spec.ts` does the same for
  the browser sandbox through Playwright (`npm run test:sandbox`, chromium and webkit), beside
  `web/tests/dashboard.spec.ts`, which drives the dashboard against a faked hub,
  `web/tests/a11y.spec.ts`, which runs axe for WCAG 2.2 AA over every page and dialog in both
  themes at phone and desktop widths, and `web/tests/markdown.spec.ts` for README rendering. The
  faked hub and its builders live in `web/tests/fixtures.ts`. `tests/test_plugin_network.py` holds where
  a plugin's requests, sockets and sign-in may go, with `test_urls.py` and
  `test_plugin_schema.py` beside it. `tests/test_app.py` and `tests/test_platform.py` cover the
  hub's routes and its `Platform`. `tests/test_desktop.py` holds the desktop app's launch
  decisions and `tests/test_feedback_pull.py` the training inbox's pull script. The REST API, MCP
  server, MQTT bridge, tokens, update check, gcode reader, MediaMTX client, plugin linter, plugin
  install, state file and feedback each have a `tests/test_<name>.py`.
  `tests/test_saved_states.py` starts the engine on the state each earlier release saved, kept in
  `tests/saved_states/`, and fails if a record, stored value or file is lost.
  `web/launch/launch.spec.ts` drives a running build from camera to alert, and CI runs it on
  the container and both desktop apps before a release merges. The same job installs the last
  release, seeds it through `web/launch/upgrade.spec.ts` and checks every record survives each
  way users update. New
  scheduler/monitor/watchdog/protocol behaviour extends the former, and a new adapter is tested
  in the latter. Tests reach the engine through `engine.handle()`/`engine.request()`, not by
  poking internals.
- **Prose: English, no em dashes.** Never use `—` in docs, changelog entries, commit
  messages, PR descriptions or UI copy. Use a comma, colon, brackets or a spaced hyphen.
  Use [Second opinion](plugins/second-opinion/README.md) as the reference for docs and dashboard copy.
  Start with what it does for the reader. Use a printing example where it helps. Keep setup steps short,
  put limits beside the feature and cut repeated reassurance. Use first person for my decisions and experience.
- **Anything published is written in the first person, as the maintainer.** PR titles and
  descriptions, issue and PR comments, commit messages and release notes all go out under the
  maintainer's account, so never write in the third person, never mention having been asked,
  and never sign off as an assistant. Say what changed and what the reader needs to do, then
  stop.

## Documentation is part of every change

**Docs are not optional follow-up work: a change is unfinished while a page still describes
the old behaviour.** Before finishing any change, check the table below and update every page
it touches in the same change - add what is new, correct what moved, and delete what the
change made wrong or redundant. Never leave a doc describing something that no longer exists.

| Changed | Update |
|---|---|
| Install steps, ports, image tags, headline features | `README.md` |
| A supported printer service, camera source or alert channel | The lists in `README.md` and `web/src/guide.tsx` |
| Engine protocol, events, `Platform` contract, scheduler, logging, repo layout | `docs/architecture.md` |
| A printer integration or its setup, the print library, temperatures | `docs/printers.md` |
| A camera source | `docs/cameras.md` |
| A monitor or camera setting, risk history | `docs/monitoring.md` |
| The frames kept from a print, what's sent for training, the Worker's limits | `docs/feedback.md` |
| A notifier, or when a notice is sent | `docs/notifications.md` |
| Detection models, model runtimes, execution providers, image variants, GPU setup | `docs/hardware.md` |
| Exposure, proxies, origin checks, ports, hardening, an environment variable, the data directory | `docs/deployment.md` |
| A REST endpoint, MCP tool, scope, response shape or Home Assistant entity | `docs/api.md` |
| Installing plugins, a permission, what a plugin can reach | `docs/plugins.md` |
| The plugin API, a manifest field, a limit, either sandbox, the catalogue | `docs/plugin-development.md` |
| A failure mode users will hit, or its fix | `docs/troubleshooting.md` |
| Anything user-visible | `CHANGELOG.md` (see Release) |
| The UI's appearance | `docs/assets/` screenshots: `cd web && npm run screenshots` |
| Dev setup, tests, adapter how-tos, release process | `CONTRIBUTING.md` |

Docs favour tables and Mermaid diagrams over long prose, keep the centred nav line at the top
of each page, and link rather than restate: duplicated documentation rots. `docs/README.md`
indexes the set, so a new page goes in that table, in the README's Documentation table and in
the nav line of every page.

## Release

Merging to `main` publishes a release, so work collects on a `release/vX.Y.Z` branch first.
Check `gh pr list` for an open one before branching. A fix or feature branches off `main` and
PRs into the release branch with **no version bump**, adding its line under the release's
heading in [CHANGELOG.md](CHANGELOG.md). The release branch owns the bump and that heading
([Keep a Changelog](https://keepachangelog.com) form), and its PR into `main` is the release.
The changelog section is published **verbatim** as the GitHub release notes - write it for
someone deciding whether to pull the new image, not about the implementation.

The release branch also owns `WHATS_NEW` in [`web/src/guide.tsx`](web/src/guide.tsx), the What's
new dialog an updated hub shows once. Add the release's highlights if users should see or act on
something, delete pages it supersedes, drop entries older than three releases and check each
remaining page's `shownWhen` still holds. A dashboard test fails if the list isn't kept that way.
It also captures the previous release's saved state with `tests/saved_states/capture.sh`, which
`tests/test_saved_states.py` fails without.

Five checks are required: **tests** (`uv run pytest`, the UI's `typecheck` and
`test:sandbox`, and the feedback Worker's `typecheck` and tests), **audit** (`uv audit` and `npm audit`
over the lockfiles), the production **image** build (which
also builds the UI), **version** (not yet tagged, with a matching
changelog section) and, on pull requests into `main` only, **launch** (the container and both
desktop apps download Standard and catch a failing print) plus the changelog date, which must be the day it
merges into `main` in London time. PrintGuard is distributed as the Docker image and the macOS
and Windows desktop app.

The closing keyword (`Fixes #123`) goes on the release PR into `main`, and a PR into a release
branch says `Reported in #123` instead. The issue lifecycle hangs off that link: the merge
reopens the issue rather than closing it, marks it `status: completed`, and the published
release asks the reporter to verify. See
[CONTRIBUTING.md](CONTRIBUTING.md#what-a-merge-does-to-the-issues-it-fixes).
