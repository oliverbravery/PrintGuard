"""The hub's plugin sandbox, QuickJS compiled to WebAssembly under wasmtime.

A plugin's ``worker.js`` runs here as a pure function. Each call gets a fresh VM
with the event, the state its permissions allow and its own stored data on
stdin, and returns its new data plus a list of effects on stdout. PrintGuard
performs the effects.

The instance has no preopened directories and no sockets, so there is no
filesystem and no network whatever the code asks for. A memory cap and a CPU
fuel budget trap a hung or greedy plugin in milliseconds, and it is disabled.
WASI's one blocking call is stubbed out: without it, a sleeping plugin would sit
in a host call where neither the fuel budget nor an epoch deadline can reach it.
"""

from __future__ import annotations

import asyncio
import errno
import json
import logging
import math
import tempfile
import time
from pathlib import Path
from typing import Any, Awaitable, Callable, Literal

import wasmtime

from ..engine import plugins
from ..engine.registry import Plugin

logger = logging.getLogger(__name__)

QJS_WASM = Path(__file__).parent / "runtime" / "qjs.wasm"
FUEL = 400_000_000
MEMORY_BYTES = 96 * 1024 * 1024
QUEUE_TIMEOUT_S = 5.0
MAX_OUTPUT_BYTES = 512 * 1024
MAX_EFFECTS = 32
ENOTSUP = 58

SHIM = """
import * as __io from "qjs:std";
const __input = JSON.parse(__io.in.readAsString());
const __stringify = JSON.stringify;
const __effects = [];
const __hooks = { events: new Map(), route: null, gate: null, serve: null, verify: null, context: null };
const __assets = __input.assets || {};
const plugin = {
  on(name, fn) { __hooks.events.set(String(name), fn); },
  route(fn) { __hooks.route = fn; },
  gate(fn) { __hooks.gate = fn; },
  serve(fn) { __hooks.serve = fn; },
  verify(fn) { __hooks.verify = fn; },
  context(fn) { __hooks.context = fn; },
};
const ctx = {
  store: __input.store,
  state: __input.state,
  assets: __assets,
  command(cmd) { __effects.push({ kind: "command", cmd }); },
  http(request) { __effects.push({ kind: "http", request }); },
  socket(request) { __effects.push({ kind: "socket", action: "open", request }); },
  socketSend(tag, text) { __effects.push({ kind: "socket", action: "send", request: { tag, text: String(text) } }); },
  socketClose(tag) { __effects.push({ kind: "socket", action: "close", request: { tag } }); },
  call(request) { __effects.push({ kind: "link", action: "call", request }); },
  publish(request) { __effects.push({ kind: "link", action: "publish", request }); },
  notify(text) { __effects.push({ kind: "notify", text: String(text) }); },
  sound(sound) { __effects.push(typeof sound === "string" ? { kind: "sound", asset: sound } : { kind: "sound", tones: Array.isArray(sound) ? sound : [sound] }); },
  background(image) { __effects.push({ kind: "background", image: String(image) }); },
  log(text) { __effects.push({ kind: "log", text: String(text) }); },
};
for (const name of ["print", "console", "gc", "scriptArgs", "argv0", "execArgv"]) delete globalThis[name];
new Function("plugin", '"use strict";' + __input.worker)(plugin);
let __result = null;
const __private = __input.kind === "verify" || __input.kind === "context";
if (__private) {
  __result = __hooks[__input.kind]?.(__input.request, { store: __input.store, secrets: __input.secrets });
} else if (__input.kind === "event" || __input.kind === "tick") {
  const event = __input.event;
  if (event.event === "call" && __hooks.serve) {
    __effects.push({
      kind: "link",
      action: "answer",
      request: { call_id: event.call_id, channel: event.channel, body: __hooks.serve(event, ctx) },
    });
  }
  const handler = __hooks.events.get(String(event.event));
  if (handler) handler(event, ctx);
} else if (__input.kind === "request" && __hooks.route) {
  __result = __hooks.route(__input.request, ctx);
} else if (__input.kind === "gate" && __hooks.gate) {
  __result = __hooks.gate(__input.request, ctx) === true;
}
__io.out.puts(__stringify(__private ? { result: __result } : { store: ctx.store, effects: __effects, result: __result }));
__io.out.flush();
__io.exit(0);
"""
"""What runs around a worker, which is handed over as text and compiled with
``new Function``. A function made that way sees globals and nothing of this
module, so the worker cannot name the std module or the bindings above, and its
own ``import`` is a syntax error. The driver exits as soon as it has answered,
before any job runs, so an ``import()`` never resolves either.

None of that makes the answer trustworthy. The driver keeps its own
``JSON.stringify``, but a worker shares the prototypes it serialises through, so
an answer of the wrong shape is that worker failing, and everything in one of
the right shape is treated as the worker's own word and checked against its
grants."""


class Busy(Exception):
    """A call waited too long for a thread to run on, and was never started."""


class Capped:
    """Collects what a worker writes, refusing whatever would pass a cap.

    A stream is handed over a write at a time, so nothing a worker prints is
    held past ``MAX_OUTPUT_BYTES`` however much of it there is.
    """

    def __init__(self) -> None:
        self.data = bytearray()
        self.overflowed = False

    def __call__(self, chunk: bytes) -> int | None:
        """Takes one write, or fails it once the cap is reached."""
        if len(self.data) + len(chunk) > MAX_OUTPUT_BYTES:
            self.overflowed = True
            return -errno.EFBIG
        self.data += chunk
        return None


class Sandbox:
    """One plugin's worker, instantiated fresh for every call."""

    def __init__(self, engine: wasmtime.Engine, module: wasmtime.Module, linker: wasmtime.Linker, plugin: Plugin) -> None:
        self._engine = engine
        self._module = module
        self._linker = linker
        self.plugin = plugin
        self._worker = plugin.sources["worker.js"]

    def call(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Runs the worker once and returns its parsed output.

        Returns:
            The worker's answer, carrying only a result for private checks.

        Raises:
            RuntimeError: If the sandbox trapped, timed out or wrote anything
                but an answer of that shape.
        """
        out, err = Capped(), Capped()
        with tempfile.TemporaryDirectory() as work:
            stdin = Path(work) / "in"
            stdin.write_text(json.dumps({**payload, "worker": self._worker}))
            wasi = wasmtime.WasiConfig()
            wasi.argv = ["qjs", "-e", SHIM]
            wasi.stdin_file = str(stdin)
            wasi.stdout_custom = out
            wasi.stderr_custom = err
            store = wasmtime.Store(self._engine)
            store.set_wasi(wasi)
            store.set_fuel(FUEL)
            store.set_limits(memory_size=MEMORY_BYTES)
            try:
                self._linker.instantiate(store, self._module).exports(store)["_start"](store)
            except wasmtime.Trap as exc:
                raise RuntimeError(self._diagnose(out, err, exc)) from exc
            except wasmtime.ExitTrap as exc:
                if exc.code:
                    raise RuntimeError(self._diagnose(out, err, exc)) from exc
        if out.overflowed:
            raise RuntimeError(self._diagnose(out, err, None))
        try:
            answer = json.loads(out.data)
        except ValueError as exc:
            raise RuntimeError("worker returned nothing usable") from exc
        if not isinstance(answer, dict) or (payload["kind"] not in plugins.CHECK_PERMISSIONS and not isinstance(answer.get("effects"), list)):
            raise RuntimeError("worker returned nothing usable")
        return answer

    @staticmethod
    def _diagnose(out: Capped, err: Capped, exc: Exception | None) -> str:
        if out.overflowed:
            return f"worker returned more than {MAX_OUTPUT_BYTES // 1024} KB"
        detail = err.data.decode(errors="replace").strip().splitlines()
        if detail:
            return detail[0][:200]
        return "ran out of time or memory" if isinstance(exc, wasmtime.Trap) else str(exc)[:200]


class WasmPluginRuntime:
    """Runs every enabled plugin's worker and performs the effects they ask for."""

    def __init__(self) -> None:
        config = wasmtime.Config()
        config.consume_fuel = True
        self._engine = wasmtime.Engine(config)
        self._module = wasmtime.Module.from_file(self._engine, str(QJS_WASM))
        self._linker = wasmtime.Linker(self._engine)
        self._linker.allow_shadowing = True
        self._linker.define_wasi()
        i32 = wasmtime.ValType.i32()
        self._linker.define_func(
            "wasi_snapshot_preview1", "poll_oneoff", wasmtime.FuncType([i32] * 4, [i32]), lambda *_: ENOTSUP
        )
        self._sandboxes: dict[str, Sandbox] = {}
        self._request: Callable[..., Awaitable[Any]] | None = None
        self._failed: Callable[[str, str], None] | None = None
        self._state: dict[str, Any] = {}
        self._ticker: asyncio.Task[None] | None = None
        self._busy: set[str] = set()
        self._failed_gates: set[str] = set()
        self._lock = asyncio.Lock()

    def attach(self, request: Callable[..., Awaitable[Any]], failed: Callable[[str, str], None]) -> None:
        """Takes the engine's command channel and failure report."""
        self._request = request
        self._failed = failed

    def on_event(self, event: dict[str, Any]) -> None:
        """Delivers an engine event to the plugins that asked to hear it.

        A worker still busy with the last one is skipped rather than queued
        behind it: result events run at several hertz per monitor, and a plugin
        slower than its own event rate would otherwise accumulate calls without
        bound. An event carrying an id is an answer to one plugin's own request,
        so it goes to that plugin rather than to everything listening.

        A state event that closes a command is kept for what workers read but
        never delivered, since the engine's own tick is what makes ``state`` a
        once a second event and a plugin's commands must not wake it again.
        """
        if event.get("event") == "state":
            self._state = event
            if event.get("req_id") is not None:
                return
        addressed = event.get("id")
        for sandbox in list(self._sandboxes.values()):
            plugin = sandbox.plugin
            if event.get("event") not in plugin.manifest["events"] or plugin.id in self._busy:
                continue
            if addressed is not None and addressed != plugin.id:
                continue
            seen = plugins.project_event(event, plugin.granted)
            if seen:
                self._busy.add(plugin.id)
                asyncio.ensure_future(self._invoke(sandbox, "event", event=seen))

    async def reload(self, running: list[Plugin], failed_gates: set[str]) -> None:
        """Starts sandboxes for plugins with a worker and drops the rest.

        Args:
            running: The enabled plugins.
            failed_gates: Plugins that were gating and stopped on a failure, or
                that the hub stood down or could not read at start.
        """
        async with self._lock:
            self._failed_gates = set(failed_gates)
            wanted = {p.id: p for p in running if "worker.js" in p.sources}
            self._sandboxes = {
                plugin_id: Sandbox(self._engine, self._module, self._linker, plugin)
                for plugin_id, plugin in wanted.items()
            }
        if self._ticker is None:
            self._ticker = asyncio.ensure_future(self._tick())
        logger.info("plugin runtime holding %d worker(s)", len(self._sandboxes))

    async def serve(self, plugin_id: str, request: dict[str, Any]) -> dict[str, Any] | None:
        """Hands a request to a plugin's route handler."""
        sandbox = self._sandboxes.get(plugin_id)
        if sandbox is None or not sandbox.plugin.may("routes"):
            return None
        result = await self._invoke(sandbox, "request", request=request)
        return result if isinstance(result, dict) else None

    async def check(self, plugin: Plugin, kind: Literal["verify", "context"], request: dict[str, Any]) -> Any:
        """Asks only the chosen worker, ignoring a reply from a replaced or disabled plugin.

        Args:
            plugin: The plugin the monitor selected.
            kind: The private hook to run.
            request: Inputs allowed for that hook.

        Returns:
            The result alone, or None if the check is unavailable.
        """
        sandbox = self._sandboxes.get(plugin.id)
        if sandbox is None or sandbox.plugin is not plugin:
            return None
        required = set(plugins.CHECK_PERMISSIONS[kind])
        if kind == "context" and request.keys() & {"jpeg", "latest_jpeg", "context", "response"}:
            return None
        if request.get("print") is not None or request.get("context") is not None:
            required.add("print:preview")
        if request.get("print") and request["print"].get("gcode") is not None:
            required.add("print:gcode")

        def authorised() -> bool:
            return self._sandboxes.get(plugin.id) is sandbox and plugin.enabled and all(plugin.may(name) for name in required)

        if not authorised():
            return None
        result = await self._invoke(sandbox, kind, request=request)
        return result if authorised() else None

    def gate_paths(self) -> tuple[str, ...]:
        """Finds the route prefixes belonging to the plugins that gate requests.

        Returns:
            One prefix per gating plugin. A gate is asked about every request
            except those, which stay open so the sign-in page a gate serves
            cannot be refused by itself.
        """
        return tuple(f"/plugins/{s.plugin.id}/" for s in self._sandboxes.values() if s.plugin.may("gate"))

    async def authorise(self, request: dict[str, Any]) -> bool | None:
        """Asks the gating plugin whether a request may proceed.

        A gate that fails refuses, and goes on refusing after it has been
        disabled for it, so a broken plugin cannot open the hub up.
        ``PRINTGUARD_PLUGINS=off`` is the way back in. A request the gate was
        too busy to be asked about is refused on its own.
        """
        if self._failed_gates:
            return False
        gates = [s for s in self._sandboxes.values() if s.plugin.may("gate")]
        if not gates:
            return None
        for sandbox in gates:
            if await self._invoke(sandbox, "gate", request=request) is not True:
                return False
        return True

    async def close(self) -> None:
        """Stops the timer and drops every sandbox."""
        if self._ticker is not None:
            self._ticker.cancel()
            await asyncio.gather(self._ticker, return_exceptions=True)
            self._ticker = None
        self._sandboxes.clear()

    async def _tick(self) -> None:
        last: dict[str, float] = {}
        while True:
            await asyncio.sleep(plugins.MIN_TICK_S)
            now = time.monotonic()
            for sandbox in list(self._sandboxes.values()):
                every = sandbox.plugin.manifest["tick_s"]
                if every and now - last.get(sandbox.plugin.id, 0.0) >= every:
                    last[sandbox.plugin.id] = now
                    await self._invoke(sandbox, "tick", event={"event": "tick"})

    @staticmethod
    def _run(sandbox: Sandbox, request: dict[str, Any], expires: float) -> dict[str, Any]:
        """Runs a call on the thread it was given, unless it got there too late.

        Raises:
            Busy: If the call sat in the queue past ``expires``.
        """
        if time.monotonic() > expires:
            raise Busy
        return sandbox.call(request)

    async def _invoke(self, sandbox: Sandbox, kind: str, **payload: Any) -> Any:
        """Runs a worker off the event loop, then performs what it asked for.

        A worker's budget is its fuel and memory, which only its own code can
        spend. Time spent waiting for a thread belongs to whatever else the hub
        is doing, so a call that waits too long is dropped without the plugin
        being blamed for it. Otherwise a flood of requests could disable a
        healthy gate and lock everybody out. An alert check has a time limit of
        its own, which takes it out of the queue.
        """
        plugin = sandbox.plugin
        started_with = plugin.config
        private = kind in plugins.CHECK_PERMISSIONS
        request = {"kind": kind, "store": started_with, **payload}
        if private:
            request["secrets"] = sorted(plugins.fillable(plugin.secrets))
        else:
            request["state"] = plugins.project_state(self._state, plugin.granted)
            request["assets"] = plugins.text_assets(plugin.assets)
            self._busy.add(plugin.id)
        expires = math.inf if private else time.monotonic() + QUEUE_TIMEOUT_S
        try:
            output = await asyncio.to_thread(self._run, sandbox, request, expires)
        except Busy:
            logger.warning("plugin %s was not reached in time, so one %s call was dropped", plugin.id, kind)
            return None
        except Exception as exc:
            if self._sandboxes.get(plugin.id) is not sandbox:
                return None
            reason = "private alert check failed" if private else str(exc)
            self._sandboxes.pop(plugin.id, None)
            if plugin.may("gate"):
                self._failed_gates.add(plugin.id)
            if self._failed:
                self._failed(plugin.id, reason)
            logger.warning("plugin %s worker failed: %s", plugin.id, reason)
            return None
        finally:
            if not private:
                self._busy.discard(plugin.id)
        if private:
            return output.get("result")
        await self._store(plugin, started_with, output.get("store"))
        await self._perform(plugin, output["effects"])
        return output.get("result")

    async def _store(self, plugin: Plugin, started_with: dict[str, Any], store: Any) -> None:
        """Sends the keys a worker's call wrote and removed, which the engine applies over whatever the plugin has stored by now.

        Writing the whole store back would undo anything the dashboard or a
        route saved to another key while the call ran.
        """
        if not isinstance(store, dict) or store == started_with or self._request is None:
            return
        written = {key: value for key, value in store.items() if started_with.get(key) != value}
        removed = sorted(started_with.keys() - store.keys())
        try:
            await self._request({"cmd": "plugin.update", "id": plugin.id, "patch": {"store": {"written": written, "removed": removed}}})
        except Exception as exc:
            logger.warning("plugin %s could not save its data: %s", plugin.id, exc)

    async def _perform(self, plugin: Plugin, effects: list[Any]) -> None:
        """Carries out a worker's effects, refusing any it was not granted.

        Anything a dashboard has to perform, a notification, a sound or the
        background, goes to the engine to be handed on, since nothing here has
        speakers or a screen.
        """
        if self._request is None:
            return
        for effect in effects[:MAX_EFFECTS]:
            kind = effect.get("kind") if isinstance(effect, dict) else None
            try:
                if kind == "command":
                    command = dict(effect["cmd"])
                    permission = plugins.PERMISSION_COMMANDS.get(str(command.get("cmd")))
                    if permission is None or not plugin.may(permission):
                        raise PermissionError(f"{command.get('cmd')!r} needs a permission this plugin was not granted")
                    await self._request(command)
                elif kind == "http":
                    await self._request(plugins.outbound_request(plugin.id, effect.get("request")))
                elif kind == "socket":
                    await self._request(plugins.outbound_socket(plugin.id, str(effect.get("action")), effect.get("request")))
                elif kind == "link":
                    await self._request(plugins.outbound_link(plugin.id, str(effect.get("action")), effect.get("request")))
                elif kind in plugins.UI_EFFECTS:
                    await self._request({"cmd": "plugin.effect", "id": plugin.id, "effect": effect})
                elif kind == "log":
                    logger.info("plugin %s: %s", plugin.id, "".join(char if char.isprintable() else " " for char in str(effect["text"])[:400]))
            except Exception as exc:
                logger.warning("plugin %s effect %s refused: %s", plugin.id, kind, exc)
