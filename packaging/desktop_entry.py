"""PyInstaller entry point that runs the desktop app as a package import.

Velopack's install, update and uninstall hooks run and exit before the app
opens, after ``freeze_support`` so a spawned window process never reaches them.
It never installs a downloaded release at launch by itself, since the engine
decides when that is, and a skipped release must stay uninstalled.

On Windows ``platform.machine()`` names the PC's processor rather than this process's,
so the x64 app emulated on an ARM PC reports ARM64 and wasmtime looks for a DLL it
doesn't ship. Reporting the interpreter's own architecture keeps native libraries on
the build's.
"""

from __future__ import annotations

import multiprocessing
import platform
import sys
import sysconfig

if sys.platform == "win32":
    platform.machine = lambda: sysconfig.get_platform().removeprefix("win-").upper()

import velopack

from printguard.server.desktop import main

if __name__ == "__main__":
    multiprocessing.freeze_support()
    velopack.App().set_auto_apply_on_startup(False).run()
    main()
