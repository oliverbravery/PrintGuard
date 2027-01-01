# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for the PrintGuard desktop app.

Set ``MEDIAMTX_BUNDLE`` to the path of a MediaMTX binary to ship video streaming,
``PRINTGUARD_ICON`` to a platform icon (.icns / .ico), and ``APPLE_SIGNING_IDENTITY`` to
sign the macOS app with the hardened runtime. The web UI must be built
into ``web/dist`` and ``scripts/stage_models.py --bundle build/models`` run before building.
"""

import os
import shutil
import sys
import tempfile
from importlib.metadata import requires, version
from pathlib import Path

from packaging.requirements import Requirement
from packaging.version import Version
from PyInstaller.utils.hooks import collect_all, collect_dynamic_libs, collect_submodules, copy_metadata

ROOT = Path(SPECPATH).parent
VERSION = version("printguard")
ICON = os.environ.get("PRINTGUARD_ICON") or None
MEDIAMTX = os.environ.get("MEDIAMTX_BUNDLE")

staging = Path(tempfile.mkdtemp(prefix="printguard-build-"))
icon_png = staging / "icon.png"
shutil.copyfile(ROOT / "web" / "public" / "apple-touch-icon.png", icon_png)

binaries = collect_dynamic_libs("av") + collect_dynamic_libs("onnxruntime") + collect_dynamic_libs("ai_edge_litert")
binaries += collect_dynamic_libs("wasmtime")
if MEDIAMTX:
    binaries.append((MEDIAMTX, "."))

datas = [
    (str(ROOT / "build" / "models"), "models"),
    (str(ROOT / "mediamtx.yml"), "."),
    (str(ROOT / "THIRD_PARTY_NOTICES.md"), "."),
    (str(ROOT / "LICENSE.md"), "."),
    (str(ROOT / "web" / "dist"), "static"),
    (str(icon_png), "."),
    (str(ROOT / "printguard" / "server" / "runtime"), "printguard/server/runtime"),
]
datas += copy_metadata("printguard")
for requirement in map(Requirement, requires("printguard")):
    if requirement.marker is None or requirement.marker.evaluate({"extra": "desktop"}):
        datas += copy_metadata(requirement.name, recursive=True)

hiddenimports = (
    collect_submodules("uvicorn")
    + collect_submodules("av")
    + collect_submodules("onnxruntime.capi")
    + collect_submodules("fastmcp.server")
    + collect_submodules("mcp.server")
    + collect_submodules("desktop_notifier")
    + ["onnxruntime"]
)

if sys.platform == "darwin":
    hiddenimports += collect_submodules("rubicon")

if sys.platform == "win32":
    clr_datas, clr_binaries, clr_hidden = collect_all("clr_loader")
    datas += clr_datas + copy_metadata("pythonnet")
    binaries += clr_binaries
    hiddenimports += clr_hidden + ["clr"]
    winrt_datas, winrt_binaries, winrt_hidden = collect_all("winrt")
    datas += winrt_datas
    binaries += winrt_binaries + collect_dynamic_libs("winui3")
    hiddenimports += winrt_hidden + collect_submodules("winui3") + ["win32api", "win32con", "win32job"]

    from PyInstaller.utils.win32.versioninfo import (
        FixedFileInfo,
        StringFileInfo,
        StringStruct,
        StringTable,
        VarFileInfo,
        VarStruct,
        VSVersionInfo,
    )

    numeric_version = (*Version(VERSION).release, 0)
    # SignPath signs only an exe whose ProductName and ProductVersion match the artifact configuration.
    version_resource = VSVersionInfo(
        ffi=FixedFileInfo(filevers=numeric_version, prodvers=numeric_version),
        kids=[
            StringFileInfo([
                StringTable("040904B0", [
                    StringStruct("CompanyName", "Oliver Bravery"),
                    StringStruct("FileDescription", "PrintGuard"),
                    StringStruct("FileVersion", VERSION),
                    StringStruct("OriginalFilename", "PrintGuard.exe"),
                    StringStruct("ProductName", "PrintGuard"),
                    StringStruct("ProductVersion", VERSION),
                ])
            ]),
            VarFileInfo([VarStruct("Translation", [0x0409, 0x04B0])]),
        ],
    )
else:
    version_resource = None

a = Analysis(
    [str(Path(SPECPATH) / "desktop_entry.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    exclude_binaries=True,
    name="PrintGuard",
    console=False,
    icon=ICON,
    version=version_resource,
    codesign_identity=os.environ.get("APPLE_SIGNING_IDENTITY"),
    entitlements_file=str(Path(SPECPATH) / "PrintGuard.entitlements"),
)
coll = COLLECT(exe, a.binaries, a.datas, name="PrintGuard")

if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name="PrintGuard.app",
        icon=ICON,
        bundle_identifier="io.printguard.desktop",
        info_plist={
            "CFBundleName": "PrintGuard",
            "CFBundleShortVersionString": VERSION,
            "NSHighResolutionCapable": True,
            "LSUIElement": True,
            "NSCameraUsageDescription": "PrintGuard watches this device's camera for print defects.",
        },
    )
