"""Desktop app that runs the hub behind a tray icon on macOS and Windows.

Packaged with PyInstaller, this is the install-free, no-terminal way to run a hub
on a personal computer. The hub server and a system-tray icon live in this
process; the window runs in a child process, so closing the window ends only that
process while the tray and the engine keep running and the printer stays watched.
Quit from the tray. Linux is served by the container image. The hub's FastAPI
application is reused unchanged; only resource discovery and the window/process
lifecycle differ from the container entry point in :mod:`printguard.server.app`.
"""

from __future__ import annotations

import asyncio
import html
import io
import logging
import logging.handlers
import multiprocessing
import os
import plistlib
import signal
import socket
import sys
import threading
import time
import webbrowser
from importlib import metadata
from pathlib import Path
from string import Template
from typing import Any, Callable

import httpx
import platformdirs
import uvicorn
from PIL import Image

from ..engine import logs

logger = logging.getLogger(__name__)

APP_NAME = "PrintGuard"
BUNDLE_ID = "io.printguard.desktop"
REPO_ROOT = Path(__file__).resolve().parent.parent.parent
READY_TIMEOUT_S = 30.0
STOP_TIMEOUT_S = 10.0
FAILURE_LOG_LINES = 30
WIN_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
TRANSIENT_LOCATIONS = ("/Volumes/", "/AppTranslocation/")
WEBVIEW2_DOWNLOAD = "https://developer.microsoft.com/microsoft-edge/webview2/"
RELEASES_REPO = "https://github.com/oliverbravery/PrintGuard"

FAILURE_PAGE = Template("""<!doctype html>
<meta charset="utf-8">
<title>PrintGuard</title>
<style>
  :root { color-scheme: light dark; }
  body { font: 14px/1.6 -apple-system, "Segoe UI", system-ui, sans-serif; margin: 0; padding: 40px 44px; }
  h1 { font-size: 19px; margin: 0 0 14px; }
  p { margin: 0 0 14px; max-width: 62ch; }
  code { font-size: 13px; }
  pre { background: rgba(127, 127, 127, 0.14); border-radius: 10px; font-size: 12px; overflow: auto; padding: 16px; }
</style>
<h1>PrintGuard could not start</h1>
<p>Its server stopped while starting up, so there is nothing to show here and no printer is
being watched. The reason is at the end of the log below, kept in full at
<code>$log</code>.</p>
<p>Quit PrintGuard from its menu bar or system tray icon and open it again once the cause is
dealt with. If the log does not explain it, report it with the log attached at
<a href="https://github.com/oliverbravery/PrintGuard/issues">github.com/oliverbravery/PrintGuard/issues</a>.</p>
<pre>$log_tail</pre>
""")

STARTING_PAGE = Template("""<!doctype html>
<meta charset="utf-8">
<title>PrintGuard</title>
<style>
  :root { color-scheme: light dark; }
  body { font: 14px/1.6 -apple-system, "Segoe UI", system-ui, sans-serif; margin: 0; padding: 40px 44px; }
  h1 { font-size: 19px; margin: 0 0 14px; }
  p { margin: 0 0 14px; max-width: 62ch; }
  code { font-size: 13px; }
</style>
<h1>PrintGuard is still starting</h1>
<p>Its server is taking longer than usual to come up, which a first launch can do while it sets up
the graphics card. This window opens the dashboard as soon as it answers.</p>
<p>If it stays here for more than a few minutes, the reason is at the end of the log at
<code>$log</code>.</p>
""")


def _configure_environment() -> None:
    """Points the hub at a per-user data directory and bundled read-only assets.

    The data directory is always a writable per-user location; the model, UI and
    MediaMTX assets come from the bundle when frozen and from the repository when
    running from source. The update asset names this platform's installer on each
    release, so the update dialog can offer it for download. ``setdefault`` leaves
    any explicit override in place.
    """
    data_dir = Path(platformdirs.user_data_dir(APP_NAME, APP_NAME))
    data_dir.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("DATA_DIR", str(data_dir))
    os.environ.setdefault("LOG_FILE", str(data_dir / "printguard.log"))
    os.environ.setdefault(
        "UPDATE_ASSET", "PrintGuard-macos-arm64.dmg" if sys.platform == "darwin" else "PrintGuard-windows-x64-Setup.exe"
    )
    if not getattr(sys, "frozen", False):
        return
    bundle = Path(sys._MEIPASS)  # type: ignore[attr-defined]
    os.environ.setdefault("MODEL_DIR", str(bundle / "models"))
    os.environ.setdefault("STATIC_DIR", str(bundle / "static"))
    os.environ.setdefault("MEDIAMTX_CONFIG", str(bundle / "mediamtx.yml"))
    os.environ.setdefault("MEDIAMTX_BINARY", str(bundle / ("mediamtx.exe" if os.name == "nt" else "mediamtx")))
    if sys.platform == "win32":
        os.environ.setdefault("APP_ICON", str(bundle / "icon.png"))


def _set_windows_app_id() -> None:
    """Ties this process to a stable AppUserModelID so Windows attributes its toasts.

    Windows groups a program's taskbar entry and its toast notifications by AppUserModelID;
    a frozen Python process has none of its own, so the desktop notifier's toasts would appear
    under a generic identity. Pinning it to the app name - the same id desktop-notifier registers
    the app icon against - gives those toasts PrintGuard's name and icon.
    """
    if sys.platform != "win32":
        return
    import ctypes

    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(ctypes.c_wchar_p(APP_NAME))


def _enable_wkwebview_media() -> None:
    """Turns on the macOS WKWebView media features the dashboard needs.

    WKWebView ships with the media-stream feature disabled, so ``navigator.mediaDevices``
    is undefined even on a secure localhost page and the UI reports the camera as blocked.
    It also disables picture-in-picture off iOS, which leaves ``document.pictureInPictureEnabled``
    true while every request is refused, so the picture-in-picture plugin drew a button that
    could never float anything. Turn the WebKit preferences on and auto-grant the capture
    permission that pywebview otherwise leaves unhandled (WebKit then defaults to deny); the
    bundle's ``NSCameraUsageDescription`` covers the macOS device-access prompt.
    """
    import objc
    from webview.platforms import cocoa

    media_preferences = (
        "mediaDevicesEnabled",
        "mediaStreamEnabled",
        "peerConnectionEnabled",
        "allowsPictureInPictureMediaPlayback",
    )
    host_class = cocoa.BrowserView.WebKitHost

    class WebKitHost(objc.Category(host_class)):
        def initWithFrame_configuration_(self, frame, configuration):
            preferences = configuration.preferences()
            for key in media_preferences:
                preferences.setValue_forKey_(True, key)
            return objc.super(host_class, self).initWithFrame_configuration_(frame, configuration)

    class BrowserDelegate(objc.Category(cocoa.BrowserView.BrowserDelegate)):
        def webView_requestMediaCapturePermissionForOrigin_initiatedByFrame_type_decisionHandler_(
            self, web_view, origin, frame, capture_type, decision_handler
        ):
            decision_handler(1)


def _run_webview(
    log_records: multiprocessing.Queue[logging.LogRecord], awaiting: int | None = None, **contents: Any
) -> None:
    """Child-process entry point that shows the hub, or why it is not there, in a native window.

    Args:
        log_records: Where this process's log records go, for the tray process to write.
        awaiting: The port of a hub that is still starting, whose dashboard replaces
            the window's contents once it answers.
        **contents: What the window shows, a ``url`` or a page of ``html``.

    The window owns its process's main thread, so it never contends with the
    tray's, and closing it ends only this process. The webview must keep its
    website data between windows - pywebview's default private mode erases
    localStorage on every launch (on macOS it wipes the whole store), which
    would lose the page's record of which "this device" cameras it publishes,
    so a reopened window would never resume them.

    ``PRINTGUARD_DEBUG_PORT`` opens the Windows webview to the DevTools protocol on
    that port, which is how CI drives the window. WebView2 ignores its own
    environment switch for this, since pywebview sets the browser arguments itself.

    Windows without the WebView2 runtime would draw the window with Internet Explorer's
    engine, which cannot run the dashboard, so the dashboard opens in the browser there,
    once it answers when the hub is still starting.
    """
    root = logging.getLogger()
    root.addHandler(logging.handlers.QueueHandler(log_records))
    root.setLevel(logging.INFO)
    try:
        import webview

        if sys.platform == "darwin":
            _enable_wkwebview_media()
        if sys.platform == "win32" and ("url" in contents or awaiting):
            from webview.platforms import winforms

            if not winforms.is_chromium:
                logger.warning(
                    "WebView2 is not installed, so the dashboard is opening in the browser; "
                    "install it from %s for the app window",
                    WEBVIEW2_DOWNLOAD,
                )
                if awaiting:
                    _wait_until_answering(awaiting, threading.Event())
                webbrowser.open(contents.get("url") or _webview_url(awaiting))
                return
        webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
        webview.settings["ALLOW_DOWNLOADS"] = True
        webview.settings["REMOTE_DEBUGGING_PORT"] = os.environ.get("PRINTGUARD_DEBUG_PORT")
        window = webview.create_window(APP_NAME, width=1280, height=820, **contents)
        follow_up = (_open_when_serving, (window, awaiting)) if awaiting else ()
        webview.start(*follow_up, private_mode=False, storage_path=os.path.join(os.environ["DATA_DIR"], "webview"))
    except Exception:
        logger.exception("the window could not open")


def _webview_url(port: int) -> str:
    return f"http://localhost:{port}/?v={metadata.version('printguard')}"


def _starting_page() -> str:
    """The page shown while the hub's server is still coming up."""
    return STARTING_PAGE.substitute(log=html.escape(os.environ["LOG_FILE"]))


def _wait_until_answering(port: int, abandoned: threading.Event, timeout: float | None = None) -> bool:
    """Waits for a PrintGuard hub to answer on a port.

    Whatever else answers on the port is not waited for, since a window opened on it would
    show that program.

    Args:
        port: The port the hub serves on.
        abandoned: Set to stop waiting.
        timeout: Seconds to wait, or None to wait until it answers.

    Returns:
        True once the hub answers, False if the wait was abandoned or ran out first.
    """
    deadline = None if timeout is None else time.monotonic() + timeout
    while not abandoned.wait(1.0):
        if _hub_running(port):
            return True
        if deadline is not None and time.monotonic() >= deadline:
            break
    return False


def _open_when_serving(window: Any, port: int) -> None:
    """Swaps the starting page for the dashboard once the hub answers, giving up when the window closes."""
    closed = threading.Event()
    window.events.closed += closed.set
    if _wait_until_answering(port, closed):
        window.load_url(_webview_url(port))


def _failure_page() -> str:
    """The page shown in place of the hub when its server never came up."""
    return FAILURE_PAGE.substitute(
        log=html.escape(os.environ["LOG_FILE"]), log_tail=html.escape("\n".join(logs.recent()[-FAILURE_LOG_LINES:]))
    )


class _Window:
    """Shows the hub window in a child process spawned from the tray.

    The window process has no log of its own, so its records come back over a queue
    and are written by this process's handlers.
    """

    def __init__(self, **contents: Any) -> None:
        self._contents = contents
        self._context = multiprocessing.get_context("spawn")
        self._process: multiprocessing.process.BaseProcess | None = None
        self._log_records = self._context.Queue()
        logging.handlers.QueueListener(self._log_records, *logging.getLogger().handlers).start()

    def open(self) -> None:
        """Opens the window, reusing the existing one if it is still up."""
        if self._process is None or not self._process.is_alive():
            self._process = self._context.Process(
                target=_run_webview, args=(self._log_records,), kwargs=self._contents, daemon=True
            )
            self._process.start()

    def close(self) -> None:
        """Closes the window if it is open."""
        if self._process is not None and self._process.is_alive():
            self._process.terminate()


def _listening_socket(port: int) -> socket.socket:
    """Binds the hub's port so that no other program can share it.

    uvicorn binds with ``SO_REUSEADDR``, which on Windows lets it take a port another
    program is already serving, and both then report that they are listening.

    Args:
        port: The port the hub serves on.

    Returns:
        The bound socket for uvicorn to serve on.

    Raises:
        OSError: If another program holds the port.
    """
    listener = socket.socket()
    listener.setsockopt(
        socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE if sys.platform == "win32" else socket.SO_REUSEADDR, 1
    )
    listener.bind(("0.0.0.0", port))
    return listener


def _health(port: int) -> Any:
    """What localhost answers on a port's health route, or None if nothing sensible does."""
    try:
        return httpx.get(f"http://localhost:{port}/api/health", trust_env=False).json()
    except (httpx.HTTPError, ValueError):
        return None


def _hub_running(port: int) -> bool:
    """Whether a PrintGuard hub, of any version, already serves a port."""
    health = _health(port)
    return isinstance(health, dict) and health.get("ok") is True and "version" in health


class _Server:
    """Runs the hub's uvicorn server on a background daemon thread.

    Attributes:
        port_held: True once another program was found holding the port the server needs.
    """

    def __init__(self, port: int, updater: _Updater | None) -> None:
        from .app import SHUTDOWN_GRACE_S, WEBSOCKET_MAX_BYTES, create_app

        self._port = port
        self._server = uvicorn.Server(
            uvicorn.Config(
                create_app(updater), log_config=None, access_log=False, ws_max_size=WEBSOCKET_MAX_BYTES, timeout_graceful_shutdown=SHUTDOWN_GRACE_S
            )
        )
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self.port_held = False

    def _serve(self) -> None:
        try:
            listener = _listening_socket(self._port)
        except OSError:
            logger.error("another program holds port %d, so the hub server cannot listen on it", self._port)
            self.port_held = True
            return
        self._server.run(sockets=[listener])

    def _answers(self) -> bool:
        """Whether this hub is what a window opened on localhost would reach.

        A program listening on the port over IPv6 does not stop the hub binding it over
        IPv4, and localhost resolves to IPv6 first, so the window would show that program.
        """
        return _health(self._port) == {"ok": True, "version": metadata.version("printguard")}

    def start(self) -> bool | None:
        """Starts serving and waits for startup to complete.

        A startup that fails ends the serving thread, so the wait stops there
        instead of running the timeout out: what the window shows next depends on
        the answer, and the user should not sit in front of a blank one until then.

        Returns:
            True once the hub is serving, False if its startup failed, and None
            if it is still starting when the wait ends, as a first launch that
            downloads a graphics provider can be.
        """
        self._thread.start()
        deadline = time.monotonic() + READY_TIMEOUT_S
        while time.monotonic() < deadline and self._thread.is_alive() and not self._server.started:
            time.sleep(0.1)
        if not self._server.started:
            if self._thread.is_alive():
                logger.warning("hub server is still starting on :%d after %ds", self._port, READY_TIMEOUT_S)
                return None
            logger.error("hub server did not start on :%d", self._port)
            return False
        if not self._answers():
            logger.error("another program answers on localhost:%d, so the hub server is stopping", self._port)
            self.stop()
            return False
        logger.info("hub server listening on :%d", self._port)
        return True

    def stop(self) -> None:
        """Asks the server to exit and waits for the thread to finish."""
        logger.info("hub server stopping")
        self._server.should_exit = True
        self._thread.join(timeout=STOP_TIMEOUT_S)


class _Updater:
    """Installs the app's GitHub releases over it with Velopack.

    Velopack swaps the new release in once this process has exited, then opens
    it again, so installing ends the app the same clean way a termination
    signal does.
    """

    def __init__(self, manager: Any, quit_app: Callable[[], None]) -> None:
        self._manager = manager
        self._quit_app = quit_app
        self._downloaded: Any = None

    async def download(self) -> str | None:
        """Downloads the newest release, as only the files that changed when Velopack can.

        Returns:
            The version downloaded, or None when no newer release is published.
        """
        update = await asyncio.to_thread(self._manager.check_for_updates)
        if update is None:
            return None
        await asyncio.to_thread(self._manager.download_updates, update)
        self._downloaded = update
        return update.TargetFullRelease.Version

    async def install(self) -> None:
        """Hands the downloaded release to Velopack and quits for it to be installed.

        The quit runs on its own thread, since stopping the server waits for the
        event loop this is called from.
        """
        self._manager.wait_exit_then_apply_updates(self._downloaded, silent=True, restart=True)
        threading.Thread(target=self._quit_app, daemon=True).start()


def _updater(quit_app: Callable[[], None]) -> _Updater | None:
    """Builds the updater for a copy that can install its own updates.

    A copy run from source or a disk image has nowhere to put them, and
    Velopack refuses a PyInstaller build that vpk never packed as not
    installed, so those run without one. ``PRINTGUARD_UPDATE_FEED`` points it
    at a folder holding a Velopack feed instead of GitHub releases, which is
    how CI updates a release it packed itself.

    Args:
        quit_app: Ends the app once an update is handed to Velopack.

    Returns:
        The updater, or None for a copy that cannot install updates.
    """
    if not _installed():
        return None
    import velopack

    try:
        manager = velopack.UpdateManager(os.environ.get("PRINTGUARD_UPDATE_FEED") or RELEASES_REPO)
    except RuntimeError as exc:
        logger.info("this copy does not install its own updates: %s", exc)
        return None
    return _Updater(manager, quit_app)


def _installed() -> bool:
    """Whether this is the packaged app run from where it stays, rather than from source or a disk image."""
    return getattr(sys, "frozen", False) and not any(location in sys.executable for location in TRANSIENT_LOCATIONS)


def _autostart_args() -> list[str]:
    """Command that relaunches this app, used by the platform's login service."""
    if getattr(sys, "frozen", False):
        return [sys.executable]
    return [sys.executable, "-m", "printguard.server.desktop"]


def _refresh_autostart() -> None:
    """Repoints an existing login entry at this copy when it is the installed app.

    A copy run from source or from a mounted disk image names a path that will not
    be there at the next login, so only the installed app takes the entry over.
    """
    if _installed() and _autostart_enabled():
        _set_autostart(True)


def _macos_plist() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{BUNDLE_ID}.plist"


def _autostart_enabled() -> bool:
    """Whether an app is registered to launch at login on this platform.

    The entry names a path, which can be a copy that has since been moved or
    replaced, so ``main`` writes it again for the copy that is running.
    """
    if sys.platform == "darwin":
        return _macos_plist().exists()
    if sys.platform == "win32":
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, WIN_RUN_KEY) as key:
                winreg.QueryValueEx(key, APP_NAME)
            return True
        except FileNotFoundError:
            return False
    return False


def _set_autostart(enabled: bool) -> None:
    """Registers or removes the login-launch entry for this platform."""
    if sys.platform == "darwin":
        path = _macos_plist()
        if enabled:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(
                plistlib.dumps({"Label": BUNDLE_ID, "ProgramArguments": _autostart_args(), "RunAtLoad": True})
            )
        else:
            path.unlink(missing_ok=True)
    elif sys.platform == "win32":
        import winreg

        command = " ".join(f'"{arg}"' if " " in arg else arg for arg in _autostart_args())
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, WIN_RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, command)
            else:
                try:
                    winreg.DeleteValue(key, APP_NAME)
                except FileNotFoundError:
                    pass


def _shut_down(window: _Window, server: _Server) -> None:
    """Closes the window and stops the hub with its streaming server, then ends the process."""
    window.close()
    server.stop()
    os._exit(0)


def _watch_termination(window: _Window, server: _Server) -> None:
    """Turns SIGTERM and Ctrl-C into the same clean shutdown as the tray's Quit.

    Without this, a kill or logout ends the process without stopping the window
    process or the MediaMTX child, leaving the streaming ports held by an orphan
    that makes the next launch crash-loop. Python-level signal handlers cannot do
    it: they only run when the main thread executes bytecode, and the Cocoa run
    loop owns the main thread. The C-level handler however always writes the
    signal number to the wakeup fd no matter which thread received the signal,
    so a reader thread performs the shutdown.
    """
    received, notify = socket.socketpair()
    notify.setblocking(False)
    signal.set_wakeup_fd(notify.fileno())
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: None)

    def wait() -> None:
        watched = {int(signal.SIGTERM), int(signal.SIGINT)}
        while received.recv(1)[0] not in watched:
            pass
        logger.info("termination signal received, shutting down")
        notify.close()
        _shut_down(window, server)

    threading.Thread(target=wait, daemon=True).start()


def _load_icon() -> Image.Image:
    """Loads the tray icon, reduced to a macOS menu-bar template silhouette.

    macOS status-bar icons are template images that the system tints for the light or dark
    menu bar, so the colour app icon is flattened to its opaque shape there to sit among the
    other status items; every other platform keeps the full-colour icon.
    """
    bundle = Path(sys._MEIPASS) if getattr(sys, "frozen", False) else None  # type: ignore[attr-defined]
    path = (bundle / "icon.png") if bundle else (REPO_ROOT / "web" / "public" / "apple-touch-icon.png")
    icon = Image.open(path)
    if sys.platform != "darwin":
        return icon
    silhouette = icon.convert("L").point(lambda level: max(0, min(255, (level - 16) * 12)))
    template = Image.new("RGBA", icon.size, (0, 0, 0, 0))
    template.putalpha(silhouette)
    return template


def _show_tray(icon: Any) -> None:
    """Reveals the tray icon, rebuilding it as a crisp macOS menu-bar template.

    pystray sizes the status-bar NSImage to the menu-bar thickness in pixels, so on Retina it
    is upscaled and blurry and it carries no template flag. Rebuild it from the full-resolution
    silhouette, cap its point size to the menu-bar thickness so macOS keeps the surplus pixels
    for high-DPI, and tag it as a template so it adapts to the light or dark menu bar. A
    ``setup`` callback owns making the icon visible.
    """
    icon.visible = True
    if sys.platform != "darwin":
        return
    import AppKit
    import Foundation

    buffer = io.BytesIO()
    icon._icon.save(buffer, "png")
    image = AppKit.NSImage.alloc().initWithData_(Foundation.NSData(buffer.getvalue()))
    thickness = icon._status_bar.thickness()
    image.setSize_(AppKit.NSMakeSize(thickness, thickness))
    image.setTemplate_(True)
    icon._status_item.button().setImage_(image)


def _show_running_copy(port: int) -> None:
    """Opens the dashboard of the copy already serving the port in the browser."""
    logger.info("PrintGuard is already running on :%d, so its dashboard is opening in the browser", port)
    webbrowser.open(_webview_url(port))


def _reopen_from_finder(window: _Window) -> Any:
    """Opens the window when macOS reopens the running app.

    Launching a running app again never starts a second process on macOS. It sends the
    running one a reopen request, which pystray's status item ignores.

    Args:
        window: The window to open.

    Returns:
        The application delegate, which AppKit holds only weakly, so the caller keeps it.
    """
    import AppKit

    class ReopenDelegate(AppKit.NSObject):
        def applicationShouldHandleReopen_hasVisibleWindows_(self, application, has_visible_windows):
            window.open()
            return True

    delegate = ReopenDelegate.alloc().init()
    AppKit.NSApplication.sharedApplication().setDelegate_(delegate)
    return delegate


def main() -> None:
    """Console entry point that serves the hub behind a tray icon on the main thread.

    The window runs in a child process; closing it leaves the tray and the hub
    server running so the printer stays watched, and the tray's Quit exits. Opened while
    another copy is already running or still starting, it shows that copy's dashboard in the
    browser and exits. On macOS, opening the running app again opens its window. Only the
    installed app installs its own updates, since a copy run from source, a disk image or
    a build vpk never packed has nowhere to put them.
    """
    _configure_environment()
    _set_windows_app_id()
    logs.setup_from_env()
    logger.info("desktop app starting (frozen=%s, data=%s)", getattr(sys, "frozen", False), os.environ["DATA_DIR"])
    port = int(os.environ.get("PORT", "8000"))
    if _hub_running(port):
        _show_running_copy(port)
        return
    updater = _updater(lambda: _shut_down(window, server))
    server = _Server(port, updater)
    started = server.start()
    if server.port_held and _wait_until_answering(port, threading.Event(), READY_TIMEOUT_S):
        _show_running_copy(port)
        return
    _refresh_autostart()
    if started is None:
        window = _Window(html=_starting_page(), awaiting=port)
    else:
        window = _Window(url=_webview_url(port)) if started else _Window(html=_failure_page())
    window.open()
    if sys.platform == "darwin":
        _watch_termination(window, server)
        reopen_delegate = _reopen_from_finder(window)

    import pystray

    def open_window(icon: pystray.Icon, item: pystray.MenuItem) -> None:
        window.open()

    def toggle_autostart(icon: pystray.Icon, item: pystray.MenuItem) -> None:
        _set_autostart(not _autostart_enabled())

    def quit_app(icon: pystray.Icon, item: pystray.MenuItem) -> None:
        logger.info("quit from tray")
        window.close()
        server.stop()
        icon.stop()

    icon = pystray.Icon(
        APP_NAME,
        _load_icon(),
        APP_NAME,
        menu=pystray.Menu(
            pystray.MenuItem("Open PrintGuard", open_window, default=True),
            pystray.MenuItem("Start at login", toggle_autostart, checked=lambda item: _autostart_enabled()),
            pystray.MenuItem("Quit", quit_app),
        ),
    )
    icon.run(setup=_show_tray)


if __name__ == "__main__":
    main()
