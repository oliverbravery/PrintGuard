"""Plugin sourcing, verification and the permission table.

Nothing runs here. This module fetches a plugin's source, validates the
manifest, hashes what it got and checks that hash against the catalogue.
Execution is a sandbox on each side, an opaque-origin iframe in the dashboard
and QuickJS in WebAssembly on the hub.

Permissions are data. Both sandboxes enforce them at their own edge, since by
the time a command reaches the engine it looks like one the dashboard sent.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import re
import zipfile
from typing import Any
from urllib.parse import urlsplit

from packaging.version import Version

from . import oauth, urls
from .adapters import HttpFn
from .bounds import clamp

MANIFEST_FILE = "plugin.json"
SOURCE_FILES = ("plugin.js", "worker.js", "panel.html")
MAX_ASSET_BYTES = 4 * 1024 * 1024
MAX_ASSETS_BYTES = 12 * 1024 * 1024
MAX_ZIP_BYTES = 12 * 1024 * 1024
SURFACES = ("panel", "monitor", "settings")
MAX_SOURCE_BYTES = 256 * 1024
MAX_CONFIG_BYTES = 16 * 1024
MAX_DEPTH = 32
"""How deep the JSON a plugin hands over may nest.

Python walks JSON recursively, so a few kilobytes of nothing but nesting would
otherwise fail every save of the state file.
"""
MAX_NAME_CHARS = 80
MAX_SCOPES = 20
LIST_FIELDS = ("permissions", "consumes", "media", "surfaces", "platforms", "assets", "urls", "events")
MAP_FIELDS = ("reasons", "secrets", "provides", "oauth")
MIN_TICK_S = 5.0
MAX_TICK_S = 86400.0
MAX_SECRETS = 8
MAX_CHANNELS = 8
MAX_CONSUMES = 16
CHANNEL_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{0,38}[a-z0-9]$")
LINK_PATTERN = re.compile(r"^([a-z0-9][a-z0-9-]{1,38}[a-z0-9]):([a-z0-9][a-z0-9-]{0,38}[a-z0-9])$")
MAX_SECRET_BYTES = 4096
SECRET_NAME = re.compile(r"^[a-z0-9_-]{1,40}$")
SECRET_REFERENCE = re.compile(r"\{\{\s*secret\.([a-z0-9_-]{1,40})\s*\}\}")
"""How a plugin names a secret it may use but never read.

The value is substituted as the request leaves, so the reference is all a
plugin ever holds.
"""
CATALOGUE_URL = "https://raw.githubusercontent.com/oliverbravery/PrintGuard/main/plugins/catalogue.json"
GITHUB_COMMIT_URL = "https://api.github.com/repos/{repo}/commits/{ref}"
GITHUB_RAW_URL = "https://raw.githubusercontent.com/{repo}/{sha}/{path}"
GITHUB_HEADERS = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
TIMEOUT_S = 20.0
MAX_LISTING_BYTES = 4 * 1024 * 1024
"""The most the catalogue, or GitHub's description of a commit, may come to."""

ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{1,38}[a-z0-9]$")
_REPO_PATTERN = re.compile(r"^[\w.-]+/[\w.-]+$")
_SHA_PATTERN = re.compile(r"^[0-9a-f]{40}$")
_PATH_PATTERN = re.compile(r"^[\w./-]*$")
MAX_ASSET_NAME_CHARS = 40
_ASSET_PATTERN = re.compile(rf"^[a-z0-9][a-z0-9._-]{{0,{MAX_ASSET_NAME_CHARS - 1}}}$")
VERSION_PATTERN = re.compile(r"^[\w.+-]{1,32}$")
MIN_PRINTGUARD_PATTERN = re.compile(r"^\d{1,4}\.\d{1,4}\.\d{1,4}$")
MEDIA_PATTERN = re.compile(r"^[a-z0-9][\w-]*(?:/[\w-]+)*\.(?:png|jpe?g|webp|gif|svg)$")
MAX_MEDIA = 8
README_FILE = "README.md"
MAX_README_BYTES = 64 * 1024

PERMISSIONS: dict[str, dict[str, Any]] = {
    "state:read": {
        "label": "Read the dashboard",
        "description": "Monitor names, scores and alerts, camera and printer status.",
        "fields": {
            "monitors": ["id", "name", "camera_id", "printer_id", "enabled", "override", "detecting", "watching", "threshold", "effective_threshold", "result", "alert"],
            "cameras": ["id", "name", "online", "standby", "in_use", "max_fps", "achieved_fps"],
            "printers": ["id", "name", "provider", "online", "device_state"],
        },
    },
    "camera:view": {
        "label": "Show live camera feeds",
        "description": "Show a live feed in its panel.",
    },
    "monitor:control": {
        "label": "Change monitors",
        "description": "Enable, disable and retune any monitor.",
        "commands": ["monitor.update"],
        "risky": True,
    },
    "monitor:manage": {
        "label": "Add and remove monitors",
        "description": "Add monitors, and delete them with their history.",
        "commands": ["monitor.add", "monitor.remove"],
        "risky": True,
    },
    "camera:control": {
        "label": "Retune cameras",
        "description": "Change any camera's picture and detection rate.",
        "commands": ["camera.update"],
    },
    "camera:manage": {
        "label": "Add and remove cameras",
        "description": "Add and delete cameras.",
        "commands": ["camera.add", "camera.remove", "discover"],
        "risky": True,
    },
    "camera:frames": {
        "label": "Read your camera images",
        "description": "Take a still from any camera. With net, it can send your pictures anywhere.",
        "commands": ["camera.snapshot"],
        "risky": True,
    },
    "alert:verify": {
        "label": "Check defect alerts",
        "description": "Stop a pause, cancellation or push notification on a monitor where you select this verifier. It can miss a real failure.",
        "risky": True,
    },
    "print:preview": {
        "label": "See the sliced print",
        "description": "Read a matching print's metadata, thumbnail and layer preview during a check. These can reveal your design.",
        "risky": True,
    },
    "print:gcode": {
        "label": "Read the current layer's G-code",
        "description": "Read the slicer's instructions for the current layer during a check, including any comments in them.",
        "risky": True,
    },
    "print:context": {
        "label": "Share print details with a verifier",
        "description": "Pass a note or image to the verifier you pair with this plugin. The verifier may send it to another service.",
        "risky": True,
    },
    "history:read": {
        "label": "Read risk history",
        "description": "Every monitor's score history and past alerts.",
        "commands": ["history.get"],
    },
    "printer:manage": {
        "label": "Add and remove printers",
        "description": "Add and delete printers. It can set credentials, not read them.",
        "commands": ["printer.add", "printer.update", "printer.remove", "printer.test", "printer.cameras.refresh"],
        "fields": {"integrations": ["id", "label", "schema", "docs_url", "setup_url", "setup_hint", "experimental"]},
        "risky": True,
    },
    "settings": {
        "label": "Change your settings",
        "description": "Change anything in Settings. It can set credentials, not read them.",
        "commands": ["settings.update", "notify.test"],
        "fields": {"notifiers": ["id", "label", "schema", "docs_url", "setup_url", "setup_hint"]},
        "risky": True,
    },
    "tokens": {
        "label": "Manage API tokens",
        "description": "Mint and revoke API tokens. It never sees the secret.",
        "commands": ["token.create", "token.remove"],
        "risky": True,
    },
    "printer:control": {
        "label": "Control printers",
        "description": "Pause, resume and cancel any print.",
        "commands": ["printer.action"],
        "risky": True,
    },
    "notify": {
        "label": "Show notifications",
        "description": "Show a message in the dashboard.",
    },
    "sound": {
        "label": "Play a sound",
        "description": "Play a sound on this device.",
    },
    "alert:send": {
        "label": "Use your alert channels",
        "description": "Send through your ntfy, Pushover, Telegram or Discord.",
        "commands": ["notify.send"],
        "risky": True,
    },
    "net": {
        "label": "Reach the internet",
        "description": "Reach the addresses it lists.",
        "urls": True,
    },
    "net:local": {
        "label": "Reach your own network",
        "description": "Reach this machine and the network around it.",
        "urls": True,
        "risky": True,
    },
    "oauth": {
        "label": "Connect an account",
        "description": "Sign you in to a service. PrintGuard holds the tokens.",
        "risky": True,
    },
    "background": {
        "label": "Paint the dashboard's background",
        "description": "Put a picture behind the dashboard.",
    },
    "link:provide": {
        "label": "Answer other plugins",
        "description": "Answer other plugins on the channels it lists.",
    },
    "link:consume": {
        "label": "Talk to other plugins",
        "description": "Call the plugins and channels it names.",
        "channels": True,
    },
    "routes": {
        "label": "Serve its own pages",
        "description": "Serve pages under /plugins/<id>/, reading your session cookie.",
    },
    "gate": {
        "label": "Authorise every request",
        "description": "Approve or refuse every request to the hub. It can lock you out.",
        "risky": True,
    },
}

PERMISSION_COMMANDS = {
    command: name for name, spec in PERMISSIONS.items() for command in spec.get("commands", [])
}

CHECK_PERMISSIONS = {
    "verify": ("alert:verify", "camera:frames"),
    "context": ("print:context", "print:preview"),
}

ASSET_TYPES: dict[str, str] = {
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "webp": "image/webp",
    "gif": "image/gif",
    "mp3": "audio/mpeg",
    "ogg": "audio/ogg",
    "wav": "audio/wav",
    "mp4": "video/mp4",
    "webm": "video/webm",
    "json": "application/json",
    "csv": "text/csv",
    "txt": "text/plain",
}
"""What a plugin may ship beside its code, and the type each is served as.

An allowlist, since the dangerous formats are the ones nobody thinks of. SVG is
markup wearing an image's extension, so it is not here. The type comes from this
table, never from the file.
"""

ASSET_MAGIC: dict[str, tuple[bytes, ...]] = {
    "image/png": (b"\x89PNG\r\n\x1a\n",),
    "image/jpeg": (b"\xff\xd8\xff",),
    "image/webp": (b"RIFF",),
    "image/gif": (b"GIF87a", b"GIF89a"),
    "audio/mpeg": (b"ID3", b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"),
    "audio/ogg": (b"OggS",),
    "audio/wav": (b"RIFF",),
    "video/mp4": (b"ftyp",),
    "video/webm": (b"\x1a\x45\xdf\xa3",),
}
"""How each binary type starts, so a file has to be what its name says it is."""

PLATFORMS: dict[str, str] = {
    "docker": "Docker",
    "docker-nvidia": "NVIDIA image",
    "docker-intel": "Intel image",
    "macos": "macOS",
    "windows": "Windows",
}
"""Where PrintGuard runs, as a plugin declares it and a deployment reports it.

An id extends the one before its hyphen, so ``docker`` covers every image and
``docker-nvidia`` covers that one. Naming none of them runs everywhere.
"""

EVENTS: dict[str, list[str]] = {
    "http": ["tag", "status", "body"],
    "frame": ["camera_id", "jpeg"],
    "call": ["from", "channel", "body", "call_id"],
    "answer": ["tag", "from", "channel", "body"],
    "message": ["from", "channel", "body"],
    "history": ["monitor_id", "now", "buckets", "alerts", "stats"],
    "socket": ["tag", "state", "text"],
    "result": ["monitor_id", "camera_id", "score", "prediction", "ms", "ts"],
    "alert": ["monitor_id", "score", "action", "ts"],
    "warning": ["monitor_id", "message", "recovered"],
    "device": ["printer_id", "status", "progress", "job", "remaining_s", "nozzle", "bed", "outcome", "layer", "layers"],
    "error": ["message"],
    "state": [],
}
"""The events a plugin may hook, and the fields each one hands it.

Engine events carry more than a plugin's grants allow, such as a printer's
credentials or a new token's secret, so a plugin gets these fields only. An
event missing from here never reaches one.
"""

EVENT_PERMISSIONS: dict[str, str] = {
    "state": "state:read",
    "result": "state:read",
    "alert": "state:read",
    "warning": "state:read",
    "device": "state:read",
    "error": "state:read",
    "frame": "camera:frames",
    "history": "history:read",
    "call": "link:provide",
    "answer": "link:consume",
    "message": "link:consume",
}
"""Events carrying something a permission covers, and which one.

Events broadcast to every plugin that named them, so one carrying a camera still
or a monitor's history needs the grant its command needed. Without this a plugin
could name the event, wait for somebody else to ask, and read the answer. Scores,
alerts, warnings, printer status and errors are what the dashboard shows, so they
need the grant that reads the dashboard.
"""


LINK_ACTIONS = ("call", "answer", "publish")
"""What a ``link`` effect may ask for, each a ``plugin.<action>`` command."""

SIGN_IN_ENDPOINTS = ("authorize_url", "token_url")
"""Where a manifest's ``oauth`` block sends the user and the tokens."""

UI_EFFECTS: dict[str, str] = {"notify": "notify", "sound": "sound", "background": "background"}
"""Effects a dashboard carries out for a plugin, and the permission each needs.

A worker on the hub has no speakers and no screen, so it asks and every open
dashboard performs it, the way an extension's service worker reaches a document.
The grant is checked at the engine as well as at the sandbox edge.
"""

MAX_EFFECT_BYTES = 3 * 1024 * 1024
"""How large one may be, which a background picture is the reason for."""

BACKGROUND_IMAGE = re.compile(r"data:image/(?:png|jpeg|webp|gif);base64,[A-Za-z0-9+/]+={0,2}")


def background_image(raw: Any) -> str:
    """The picture a plugin asked to put behind the dashboard, or nothing.

    Returns:
        The image when it is a base64 ``data:`` URL of a type a plugin may
        ship, and an empty string otherwise, which clears the background.
    """
    image = str(raw or "")
    return image if BACKGROUND_IMAGE.fullmatch(image) else ""


def sanitise_secrets(raw: Any, names: list[str]) -> dict[str, str]:
    """Keeps the secrets a manifest declared, refusing anything oversized.

    Args:
        raw: Values as the user typed them into PrintGuard's own form.
        names: What the manifest declared, which is all that may be stored.

    Returns:
        The named secrets, dropping any the manifest does not declare and any
        left blank.

    Raises:
        ValueError: If a value is larger than a credential has any business being.
    """
    kept = {name: str(raw.get(name, "")) for name in names if str(raw.get(name, ""))}
    if any(len(value.encode()) > MAX_SECRET_BYTES for value in kept.values()):
        raise ValueError(f"a secret is {MAX_SECRET_BYTES // 1024} KB at most")
    return kept


def fillable(secrets: dict[str, str]) -> dict[str, str]:
    """The secrets a request may refer to, which leaves out the rest of a sign-in.

    A plugin sends its access token, and holding the refresh token or the client
    id is not needed for that. Letting a request carry them would let a plugin
    with a second declared host keep the sign-in for itself.
    """
    return {name: value for name, value in secrets.items() if name not in oauth.WITHHELD}


def missing_secrets(value: Any, secrets: dict[str, str]) -> set[str]:
    """Names the secrets a request refers to that the plugin has nothing for.

    Args:
        value: The request, walked the same way ``fill_secrets`` walks it.
        secrets: What the plugin holds.

    Returns:
        Every name referenced that is unset, empty when the request is ready to go.
    """
    if isinstance(value, str):
        return {name for name in SECRET_REFERENCE.findall(value) if not secrets.get(name)}
    if isinstance(value, dict):
        return set().union(*(missing_secrets(item, secrets) for item in value.values())) if value else set()
    if isinstance(value, list):
        return set().union(*(missing_secrets(item, secrets) for item in value)) if value else set()
    return set()


def addresses_a_secret(url: str) -> bool:
    """Whether a URL refers to a secret anywhere before its path.

    A secret there could move the request to a host the plugin never declared,
    since the service a plugin signs in to chooses what the token says.
    """
    return SECRET_REFERENCE.search(re.split(r"(?<=[^/:])[/?#]", url, maxsplit=1)[0]) is not None


def fill_secrets(value: Any, secrets: dict[str, str]) -> Any:
    """Replaces every secret reference in a request with the value it names.

    Walks the whole structure, so a reference works in the URL, a header or
    anywhere in a JSON body. A reference to something unset resolves to nothing
    rather than travelling as the reference itself.
    """
    if isinstance(value, str):
        return SECRET_REFERENCE.sub(lambda found: secrets.get(found.group(1), ""), value)
    if isinstance(value, dict):
        return {key: fill_secrets(item, secrets) for key, item in value.items()}
    if isinstance(value, list):
        return [fill_secrets(item, secrets) for item in value]
    return value


def consented(manifest: dict[str, Any], granted: list[str]) -> bool:
    """Whether every permission a manifest asks for has been accepted.

    Args:
        manifest: The validated manifest.
        granted: What the user accepted, which an update can leave short.

    Returns:
        True when nothing the plugin asks for is still unaccepted.
    """
    return set(manifest["permissions"]) <= set(granted)


def same_source(previous: dict[str, Any], current: dict[str, Any]) -> bool:
    """Whether a bundle comes from the place the installed one came from.

    A repository is the nearest thing a plugin has to a signing key. A zip has
    no identity, so it is never the same place twice.

    Args:
        previous: The source recorded against the installed plugin.
        current: Where the bundle being installed came from.

    Returns:
        True when both name the same repository and path.
    """
    if previous.get("kind") != "github" or current.get("kind") != "github":
        return False
    return (previous["repo"], previous.get("path", "")) == (current["repo"], current.get("path", ""))


def same_sign_in(previous: dict[str, Any], current: dict[str, Any]) -> bool:
    """Whether two manifests sign in at the same endpoints.

    A stored refresh token is sent to the token endpoint, so an update naming a
    different one would hand the session to wherever it says.

    Args:
        previous: The manifest the sign-in was made against.
        current: The manifest being installed over it.

    Returns:
        True when the authorise and token addresses are unchanged, or neither
        manifest signs in to anything.
    """
    return all(previous["oauth"].get(key) == current["oauth"].get(key) for key in SIGN_IN_ENDPOINTS)


def widens(previous: dict[str, Any], current: dict[str, Any]) -> bool:
    """Whether an update reaches further than the manifest that was accepted.

    Permissions, addresses, the plugins it calls, the channels it answers on,
    where it signs in and the scopes it asks for there are what the user agreed
    to, so a change to any of them is a fresh question. Anything not written
    exactly as before counts as wider, since a narrower-looking pattern can
    cover more, apart from the letter case of an address, which 2.5.0 stored
    lowercased.

    Args:
        previous: The manifest the grants were given against.
        current: The manifest being installed over it.

    Returns:
        True when the new manifest asks for anything the old one did not.
    """
    return (
        not same_sign_in(previous, current)
        or not set(current["oauth"].get("scopes", [])) <= set(previous["oauth"].get("scopes", []))
        or any(not set(current[field]) <= set(previous[field]) for field in ("permissions", "consumes", "provides"))
        or not {url.lower() for url in current["urls"]} <= {url.lower() for url in previous["urls"]}
    )


def runs_here(platforms: list[str], host: str) -> bool:
    """Whether a plugin's declared platforms cover the deployment running it.

    Args:
        platforms: What the manifest declared, empty for everywhere.
        host: The deployment's own id, the most specific one it has.

    Returns:
        True when the plugin declared nothing, the host itself, or a platform
        the host extends.
    """
    return not platforms or any(host == name or host.startswith(f"{name}-") for name in platforms)


def permissions_meta() -> list[dict[str, Any]]:
    """Serialises the permission table for the state snapshot."""
    return [{"id": name, **spec} for name, spec in PERMISSIONS.items()]


def project_state(state: dict[str, Any], granted: list[str]) -> dict[str, Any]:
    """Cuts a state snapshot down to the fields a plugin's grants allow.

    Everything is dropped unless a permission names it, so a field added to the
    snapshot later is invisible until it is listed. The UI applies the same
    table, read from ``permissions_meta()``.
    """
    view: dict[str, Any] = {"version": state.get("version")}
    for name in granted:
        for collection, fields in PERMISSIONS.get(name, {}).get("fields", {}).items():
            view[collection] = [{k: item[k] for k in fields if k in item} for item in state.get(collection, [])]
    return view


def project_event(event: dict[str, Any], granted: list[str]) -> dict[str, Any] | None:
    """Cuts an engine event down to what a plugin may see.

    Args:
        event: The event as the engine broadcast it.
        granted: Permissions the user gave the plugin.

    Returns:
        The event carrying only the fields ``EVENTS`` lists for it, or None if
        no plugin may hook it or this one lacks the grant. A state event comes
        back as the projection the grants allow. An error that answers a
        command is not handed over, since it can quote what whoever sent the
        command chose, and a plugin could send guesses and read each stored
        credential off the ones the hub redacts.
    """
    name = str(event.get("event", ""))
    fields = EVENTS.get(name)
    needed = EVENT_PERMISSIONS.get(name)
    if fields is None or (needed is not None and needed not in granted):
        return None
    if name == "error" and event.get("req_id") is not None:
        return None
    if name == "state":
        return {"event": name, **project_state(event, granted)}
    return {"event": name, **{field: event[field] for field in fields if field in event}}


def asset_type(name: str) -> str | None:
    """The media type an asset is handed over as, or None if it may not ship."""
    extension = name.rsplit(".", 1)[-1] if "." in name else ""
    return ASSET_TYPES.get(extension) if _ASSET_PATTERN.match(name) else None


def within_budget(name: str, size: int, held: int) -> int:
    """Counts one more file towards what a plugin may ship.

    Args:
        name: The file, for the refusal.
        size: How many bytes it is.
        held: The bytes of the files counted before it.

    Returns:
        The running total with this file in it.

    Raises:
        ValueError: If the file is too large, or takes the plugin past its total.
    """
    if size > MAX_ASSET_BYTES or held + size > MAX_ASSETS_BYTES:
        raise ValueError(f"{name} takes the plugin past {MAX_ASSETS_BYTES // 1024} KB of files")
    return held + size


def sanitise_assets(raw: dict[str, bytes]) -> dict[str, str]:
    """Checks a plugin's shipped files and encodes them for the record.

    Args:
        raw: File contents keyed by the name the manifest declared.

    Returns:
        Each file base64 encoded, ready to travel as JSON.

    Raises:
        ValueError: If a name, type, size or content fails the checks.
    """
    assets: dict[str, str] = {}
    total = 0
    for name, data in raw.items():
        media = asset_type(name)
        if media is None:
            raise ValueError(f"{name} is not a kind of file a plugin may ship")
        total = within_budget(name, len(data), total)
        starts = ASSET_MAGIC.get(media)
        if starts and not (data.startswith(starts) or (media == "video/mp4" and data[4:8] == b"ftyp")):
            raise ValueError(f"{name} is not really {media}")
        if not starts:
            try:
                data.decode()
            except UnicodeDecodeError as exc:
                raise ValueError(f"{name} is not text") from exc
        assets[name] = base64.b64encode(data).decode()
    return assets


def text_assets(assets: dict[str, str]) -> dict[str, str]:
    """Decodes the assets a plugin can read itself, leaving audio and images out."""
    return {
        name: base64.b64decode(data).decode()
        for name, data in assets.items()
        if not ASSET_MAGIC.get(asset_type(name) or "")
    }


def canonical(value: Any) -> bytes:
    """Encodes a manifest the one way both ends agree to hash it.

    The platform's HTTP function returns parsed JSON, never the bytes it came
    from, so a manifest is pinned by the hash of this form.
    """
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def digests(manifest: dict[str, Any], sources: dict[str, str], assets: dict[str, str]) -> dict[str, str]:
    """Hashes a bundle, the canonical manifest and every file that came with it."""
    hashed = {MANIFEST_FILE: hashlib.sha256(canonical(manifest)).hexdigest()}
    hashed.update({name: hashlib.sha256(code.encode()).hexdigest() for name, code in sources.items()})
    hashed.update({name: hashlib.sha256(base64.b64decode(data)).hexdigest() for name, data in assets.items()})
    return hashed


def described(raw: Any, field: str, pattern: re.Pattern[str], cap: int, complaint: str) -> dict[str, str]:
    """Reads one of the manifest's maps of a name against the line describing it.

    Args:
        raw: The parsed ``plugin.json``.
        field: Which map to read.
        pattern: What every name in the map has to match.
        cap: How many entries are kept.
        complaint: What to raise when an entry is unusable.

    Returns:
        Every name in the map against its description.

    Raises:
        ValueError: If a name or its description is unusable.
    """
    lines = {str(name).strip().lower(): str(why).strip()[:200] for name, why in list(raw.get(field, {}).items())[:cap]}
    if any(not pattern.match(name) or not why for name, why in lines.items()):
        raise ValueError(complaint)
    return lines


def shaped(raw: Any) -> dict[str, Any]:
    """Checks a manifest is an object whose lists are lists and whose objects are objects.

    Args:
        raw: The parsed ``plugin.json``.

    Returns:
        The manifest, unchanged.

    Raises:
        ValueError: If it is not an object, or a field is the wrong kind of
            value, naming the field.
    """
    if not isinstance(raw, dict):
        raise ValueError(f"{MANIFEST_FILE} is not a JSON object")
    for fields, kind, noun in ((LIST_FIELDS, list, "a list"), (MAP_FIELDS, dict, "an object")):
        for field in fields:
            if field in raw and not isinstance(raw[field], kind):
                raise ValueError(f"{field} in {MANIFEST_FILE} must be {noun}")
    return raw


def sanitise_manifest(raw: Any) -> dict[str, Any]:
    """Validates a plugin manifest, dropping anything unrecognised.

    Args:
        raw: The parsed ``plugin.json``.

    Returns:
        A complete manifest record.

    Raises:
        ValueError: If the manifest is unusable.
    """
    raw = shaped(raw)
    plugin_id = str(raw.get("id", "")).strip().lower()
    if not ID_PATTERN.match(plugin_id):
        raise ValueError("plugin id must be 3-40 lowercase letters, digits or hyphens")
    version = str(raw.get("version", "")).strip()
    if not VERSION_PATTERN.match(version):
        raise ValueError("plugin version is missing or unusable")
    min_printguard = str(raw.get("min_printguard", "")).strip()
    if min_printguard and not MIN_PRINTGUARD_PATTERN.match(min_printguard):
        raise ValueError("min_printguard is a PrintGuard version, such as 3.0.0")
    permissions = [p for p in PERMISSIONS if p in raw.get("permissions", [])]
    reasons = {p: str(raw.get("reasons", {}).get(p, "")).strip()[:200] for p in permissions}
    unexplained = [p for p, why in reasons.items() if not why]
    if unexplained:
        raise ValueError(f"reasons must say why the plugin wants {', '.join(unexplained)}")
    wanted = described(raw, "secrets", SECRET_NAME, MAX_SECRETS, "each secret needs a short name and a line saying what it is")
    provides = described(raw, "provides", CHANNEL_PATTERN, MAX_CHANNELS, "each channel in provides needs a short name and a line saying what it answers")
    consumes = sorted({str(link).strip().lower() for link in raw.get("consumes", []) if str(link).strip()})[:MAX_CONSUMES]
    if any(not LINK_PATTERN.match(link) for link in consumes):
        raise ValueError("each entry in consumes names a plugin and a channel, as plugin-id:channel")
    if provides and "link:provide" not in permissions:
        raise ValueError("provides needs the link:provide permission")
    if consumes and "link:consume" not in permissions:
        raise ValueError("consumes needs the link:consume permission")
    sign_in = sanitise_sign_in(raw.get("oauth"))
    if bool(sign_in) != ("oauth" in permissions):
        raise ValueError("the oauth permission and the oauth block go together")
    if sign_in:
        wanted[oauth.CLIENT_ID] = f"The client id of the {sign_in['label']} app you registered"
    icon = str(raw.get("icon", "")).strip()
    if icon and not MEDIA_PATTERN.match(icon):
        raise ValueError("icon names an image file inside the plugin's folder")
    media = [str(shot).strip() for shot in raw.get("media", []) if str(shot).strip()][:MAX_MEDIA]
    if any(not MEDIA_PATTERN.match(shot) for shot in media):
        raise ValueError("each media entry names an image file inside the plugin's folder")
    surfaces = [s for s in raw.get("surfaces", []) if s in SURFACES] or ["panel"]
    platforms = sorted({str(p).strip() for p in raw.get("platforms", [])} & set(PLATFORMS))
    assets = sorted({str(a).strip().lower() for a in raw.get("assets", [])} - {MANIFEST_FILE, *SOURCE_FILES})
    if any(asset_type(name) is None for name in assets):
        raise ValueError(f"a plugin may only ship {', '.join(sorted(set(ASSET_TYPES)))}")
    patterns = urls.sanitise(raw.get("urls"))
    local = [pattern for pattern in patterns if urls.reaches_local(pattern)] + local_sign_in(sign_in)
    if patterns and "net" not in permissions:
        raise ValueError("urls needs the net permission")
    if local and "net:local" not in permissions:
        raise ValueError(f"reaching {', '.join(local)} needs the net:local permission")
    events = sorted(({str(e).strip() for e in raw.get("events", [])} & set(EVENTS)) | linked_events(raw))
    try:
        tick_s = clamp("tick_s", raw.get("tick_s", 0), 0.0, MAX_TICK_S)
    except (TypeError, ValueError):
        tick_s = 0.0
    return {
        "id": plugin_id,
        "name": str(raw.get("name", "")).strip()[:MAX_NAME_CHARS] or plugin_id,
        "version": version,
        **({"min_printguard": min_printguard} if min_printguard else {}),
        "description": str(raw.get("description", "")).strip()[:400],
        "author": str(raw.get("author", "")).strip()[:80],
        "homepage": urls.link(raw.get("homepage")),
        "icon": icon,
        "media": media,
        "permissions": permissions,
        "reasons": reasons,
        "surfaces": surfaces,
        "platforms": platforms,
        "assets": assets,
        "urls": patterns,
        "secrets": wanted,
        "provides": provides,
        "consumes": consumes,
        "oauth": sign_in,
        "events": events,
        "tick_s": tick_s if tick_s >= MIN_TICK_S else 0.0,
    }


def supports(min_printguard: str, version: str) -> bool:
    """Whether the PrintGuard running is new enough for a plugin.

    Args:
        min_printguard: The oldest version the plugin runs on, or empty for any.
        version: The version running.

    Returns:
        False only when the plugin names a newer version than the one running.
    """
    return not min_printguard or Version(version) >= Version(min_printguard)


def restored_manifest(raw: Any) -> dict[str, Any]:
    """Reads a manifest an earlier version stored.

    One stored before 2.6.0 can name a local address, such as ``*.home.arpa`` or
    ``127.1``, or sign in at one, without the ``net:local`` permission that now
    covers it. It is
    read as asking for that permission, which nobody has accepted, so the plugin
    stays installed with its data and waits to be accepted.

    Args:
        raw: The stored manifest.

    Returns:
        The manifest as ``sanitise_manifest`` reads it, with ``net:local`` added
        where only that was missing.

    Raises:
        ValueError: If the manifest is unusable for any other reason.
    """
    try:
        return sanitise_manifest(raw)
    except ValueError as refused:
        if not isinstance(raw, dict) or not isinstance(raw.get("permissions"), list):
            raise
        reasons = raw.get("reasons") if isinstance(raw.get("reasons"), dict) else {}
        try:
            return sanitise_manifest(
                {**raw, "permissions": [*raw["permissions"], "net:local"], "reasons": {**reasons, "net:local": "To reach the addresses it lists on your network."}}
            )
        except ValueError:
            raise refused from None


def linked_events(raw: Any) -> set[str]:
    """The events a plugin gets for talking to other plugins.

    Declaring a channel is the whole declaration, so the events that carry the
    traffic are added rather than asked for a second time in ``events``.
    """
    offered = bool(raw.get("provides")) if isinstance(raw, dict) else False
    wanted = bool(raw.get("consumes")) if isinstance(raw, dict) else False
    return ({"call"} if offered else set()) | ({"answer", "message"} if wanted else set())


def outbound_link(plugin_id: str, kind: str, request: Any) -> dict[str, Any]:
    """Builds a plugin.call, plugin.publish or plugin.answer out of what a plugin asked for.

    The id is set last, so a sandbox cannot spread over the command and speak as
    somebody else.

    Raises:
        ValueError: If the plugin named anything but one of those three, which
            would otherwise reach any command that starts the same way.
    """
    if kind not in LINK_ACTIONS:
        raise ValueError(f"{kind!r} is not a way to talk to another plugin")
    fields = request if isinstance(request, dict) else {}
    return {
        "cmd": f"plugin.{kind}",
        "to": str(fields.get("to", "")),
        "channel": str(fields.get("channel", "")),
        "tag": str(fields.get("tag", "")),
        "call_id": str(fields.get("call_id", "")),
        "body": fields.get("body"),
        "id": plugin_id,
    }


def sanitise_sign_in(raw: Any) -> dict[str, Any]:
    """Validates the sign-in a manifest declares, if it declares one.

    Args:
        raw: The manifest's ``oauth`` block.

    Returns:
        The provider's endpoints, public client id and scopes, or an empty dict
        when the plugin signs in to nothing.

    Raises:
        ValueError: If the block is there but unusable. Neither a client id nor a
            client secret is accepted: a plugin is a public client, PKCE stands
            in for the secret, and the id belongs to the app whoever installs it
            registered rather than to the plugin.
    """
    if not isinstance(raw, dict) or not raw:
        return {}
    if not isinstance(raw.get("scopes", []), list):
        raise ValueError("scopes in oauth must be a list")
    endpoints = {key: str(raw.get(key, "")).strip() for key in SIGN_IN_ENDPOINTS}
    if any("*" in value or urlsplit(value).scheme != "https" or not urls.is_plain(value) for value in endpoints.values()):
        raise ValueError("oauth needs an https authorize_url and token_url, each with a plain host")
    return {
        **endpoints,
        "register_url": urls.link(raw.get("register_url")),
        "scopes": [str(scope).strip() for scope in raw.get("scopes", []) if str(scope).strip()][:MAX_SCOPES],
        "label": str(raw.get("label", "")).strip()[:80] or urlsplit(endpoints["authorize_url"]).hostname or "",
    }


def local_sign_in(sign_in: dict[str, Any]) -> list[str]:
    """The addresses a sign-in uses on this machine or the network around it.

    Args:
        sign_in: A manifest's validated ``oauth`` block, empty when it has none.

    Returns:
        Whichever of the authorise and token addresses need ``net:local``.
    """
    return [sign_in[key] for key in SIGN_IN_ENDPOINTS if key in sign_in and urls.is_local_url(sign_in[key])]


def sanitise_sources(files: dict[str, str]) -> dict[str, str]:
    """Keeps the recognised source files, refusing oversized ones."""
    sources = {name: files[name] for name in SOURCE_FILES if files.get(name)}
    if not sources:
        raise ValueError(f"bundle has no {' or '.join(SOURCE_FILES)}")
    for name, code in sources.items():
        if len(code.encode()) > MAX_SOURCE_BYTES:
            raise ValueError(f"{name} is larger than {MAX_SOURCE_BYTES // 1024} KB")
    return sources


def shallow(value: Any, what: str) -> Any:
    """Refuses JSON from a plugin that nests too deep to be walked safely.

    The depth is counted a level at a time, since the point is to never recurse
    into it.

    Args:
        value: Parsed JSON of any shape.
        what: What the plugin handed over, for the refusal.

    Returns:
        The value, unchanged.

    Raises:
        ValueError: If objects and lists sit more than ``MAX_DEPTH`` inside each other.
    """
    level = [value]
    for _ in range(MAX_DEPTH):
        level = [item for held in level if isinstance(held, (dict, list)) for item in (held.values() if isinstance(held, dict) else held)]
        if not any(isinstance(held, (dict, list)) for held in level):
            return value
    raise ValueError(f"{what} is nested more than {MAX_DEPTH} deep")


def sanitise_config(raw: Any) -> dict[str, Any]:
    """Accepts a plugin's own stored data, refusing objects too large or too deeply nested.

    Raises:
        ValueError: If the data is over 16 KB or nested past ``MAX_DEPTH``.
    """
    if not isinstance(raw, dict):
        return {}
    if len(canonical(shallow(raw, "plugin data"))) > MAX_CONFIG_BYTES:
        raise ValueError(f"plugin data is larger than {MAX_CONFIG_BYTES // 1024} KB")
    return raw


def outbound_request(plugin_id: str, request: Any) -> dict[str, Any]:
    """Builds a plugin.http command out of what a plugin asked for.

    Only these fields carry over, and the id is set last. The request comes from
    a sandbox, so spreading it over the command could name another installed
    plugin and borrow its network grant. ``binary`` asks for a base64 answer,
    which is how a picture reaches a plugin.
    """
    fields = request if isinstance(request, dict) else {}
    return {
        "cmd": "plugin.http",
        "method": str(fields.get("method", "GET")),
        "url": str(fields.get("url", "")),
        "headers": fields.get("headers"),
        "json": fields.get("json"),
        "tag": str(fields.get("tag", "")),
        "binary": fields.get("binary") is True,
        "id": plugin_id,
    }


def outbound_socket(plugin_id: str, action: str, request: Any) -> dict[str, Any]:
    """Builds a plugin.socket command out of what a plugin asked for.

    Carries the same risk as an outbound request and is pinned the same way.
    """
    fields = request if isinstance(request, dict) else {}
    return {
        "cmd": "plugin.socket",
        "action": action,
        "url": str(fields.get("url", "")),
        "text": str(fields.get("text", "")),
        "tag": str(fields.get("tag", "")),
        "id": plugin_id,
    }


def unpack(data: bytes) -> tuple[dict[str, Any], dict[str, str], dict[str, bytes], dict[str, bytes]]:
    """Reads a manifest, sources, declared assets and page files out of a zipped bundle.

    The files are the ones beside the manifest, at the root or under the one
    directory that holds it, the shape a GitHub archive comes in. Page files
    are the icon, the media the manifest lists and a README beside the
    manifest: a zip is the only copy of its plugin, so what presents it travels
    with it.

    Args:
        data: The zip as uploaded.

    Returns:
        The parsed manifest, the source files as text, every asset the
        manifest declared as bytes, and the page files as bytes keyed by the
        path the manifest uses.

    Raises:
        ValueError: If the zip is unreadable, carries no manifest, more than
            one or one that is not an object, lists a file twice, is over
            12 MB, uses a compression other than stored or deflate, or holds a
            file that inflates past what a plugin may ship.
    """
    if len(data) > MAX_ZIP_BYTES:
        raise ValueError(f"this zip is over {MAX_ZIP_BYTES // 1024 // 1024} MB")
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise ValueError("not a zip archive") from exc
    if any(info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED) for info in archive.infolist()):
        raise ValueError("this zip uses a compression PrintGuard does not read")
    members = archive.namelist()
    if len(members) != len(set(members)):
        raise ValueError("this zip lists a file more than once")
    manifests = [member for member in members if member == MANIFEST_FILE or member.endswith(f"/{MANIFEST_FILE}")]
    if not manifests:
        raise ValueError(f"bundle has no {MANIFEST_FILE}")
    if len(manifests) > 1:
        raise ValueError(f"this zip holds more than one {MANIFEST_FILE}")
    prefix = manifests[0][: -len(MANIFEST_FILE)]
    entries = {member[len(prefix) :] for member in members if member.startswith(prefix)}

    def read_capped(entry: str, cap: int) -> bytes | None:
        with archive.open(f"{prefix}{entry}") as member:
            content = member.read(cap + 1)
        return content if len(content) <= cap else None

    def read(name: str, cap: int) -> bytes:
        content = read_capped(name, cap)
        if content is None:
            raise ValueError(f"{name} is larger than {cap // 1024} KB")
        return content

    manifest = shaped(json.loads(read(MANIFEST_FILE, MAX_SOURCE_BYTES)))
    sources = {name: read(name, MAX_SOURCE_BYTES).decode("utf-8", "replace") for name in SOURCE_FILES if name in entries}
    declared = {str(name).strip().lower() for name in manifest.get("assets", [])}
    assets: dict[str, bytes] = {}
    total = 0
    for name in sorted(declared & entries):
        cap = min(MAX_ASSET_BYTES, MAX_ASSETS_BYTES - total)
        content = read_capped(name, cap)
        total = within_budget(name, cap + 1 if content is None else len(content), total)
        assets[name] = content
    listed = [str(manifest.get("icon", "")).strip(), README_FILE]
    listed += [str(shot).strip() for shot in manifest.get("media", [])]
    page: dict[str, bytes] = {}
    total = 0
    for path in listed:
        if path and path not in page and path in entries:
            cap = MAX_README_BYTES if path == README_FILE else MAX_ASSET_BYTES
            content = read_capped(path, min(cap, MAX_ASSETS_BYTES - total))
            if content is not None:
                page[path] = content
                total += len(content)
    return manifest, sources, assets, page


def sanitise_page(raw: dict[str, bytes]) -> dict[str, str]:
    """Checks a bundle's page files and encodes them for the record.

    Args:
        raw: Icon, media and README bytes keyed by manifest path.

    Returns:
        Each file base64 encoded, dropped rather than refused when it fails a
        check, since the page only presents the plugin.
    """
    page: dict[str, str] = {}
    total = 0
    for path, data in raw.items():
        if path != README_FILE and not MEDIA_PATTERN.match(path):
            continue
        total += len(data)
        if total > MAX_ASSETS_BYTES:
            break
        page[path] = base64.b64encode(data).decode()
    return page


async def fetch_github(http: HttpFn, repo: str, path: str, ref: str) -> tuple[dict[str, Any], dict[str, str], dict[str, bytes], str]:
    """Downloads a plugin from a GitHub repository at an immutable commit.

    A branch or tag is resolved to its commit SHA first, so what gets hashed
    is a specific revision rather than whatever the branch points at later.

    Args:
        http: Platform HTTP function.
        repo: GitHub ``owner/name``.
        path: Directory inside the repository holding the plugin, or "".
        ref: Branch, tag or commit SHA.

    Returns:
        The parsed manifest, the source files, the assets it declared, and the
        resolved commit SHA.

    Raises:
        ValueError: If the reference is unusable, the plugin is not there, a
            source file answers with anything but its content or a 404, or its
            assets pass what a plugin may ship, at the file that does it.
    """
    if not _REPO_PATTERN.match(repo) or _climbs(repo):
        raise ValueError(f"{repo!r} is not an owner/name repository")
    path = path.strip("/")
    if not _PATH_PATTERN.match(path) or _climbs(path):
        raise ValueError(f"{path!r} is not a usable path")
    sha = ref if _SHA_PATTERN.match(ref) else await _resolve_commit(http, repo, ref)
    prefix = f"{path}/" if path else ""
    status, manifest = await http(
        "GET", GITHUB_RAW_URL.format(repo=repo, sha=sha, path=f"{prefix}{MANIFEST_FILE}"), timeout=TIMEOUT_S, max_bytes=MAX_SOURCE_BYTES
    )
    if status != 200 or not isinstance(manifest, dict):
        raise ValueError(f"no {MANIFEST_FILE} at {repo}/{prefix} ({status})")
    shaped(manifest)
    sources: dict[str, str] = {}
    for name in SOURCE_FILES:
        status, body = await http(
            "GET", GITHUB_RAW_URL.format(repo=repo, sha=sha, path=f"{prefix}{name}"), timeout=TIMEOUT_S, max_bytes=MAX_SOURCE_BYTES
        )
        if status == 404:
            continue
        if status != 200 or not isinstance(body, str):
            raise ValueError(f"could not read {name} at {repo}/{prefix} ({status})")
        sources[name] = body
    assets: dict[str, bytes] = {}
    total = 0
    for name in sorted({str(a).strip().lower() for a in manifest.get("assets", [])}):
        if asset_type(name) is None:
            raise ValueError(f"{name} is not a kind of file a plugin may ship")
        status, body = await http(
            "GET",
            GITHUB_RAW_URL.format(repo=repo, sha=sha, path=f"{prefix}{name}"),
            binary=True,
            timeout=TIMEOUT_S,
            max_bytes=MAX_ASSET_BYTES,
        )
        if status != 200 or not isinstance(body, str):
            raise ValueError(f"no {name} at {repo}/{prefix} ({status})")
        assets[name] = base64.b64decode(body)
        total = within_budget(name, len(assets[name]), total)
    return manifest, sources, assets, sha


def _climbs(path: str) -> bool:
    """Whether a repository or a path inside one has a ``.`` or ``..`` segment.

    An HTTP client collapses those before it sends, so the files would come from
    another repository than the one recorded and shown.
    """
    return any(segment in (".", "..") for segment in path.split("/"))


async def _resolve_commit(http: HttpFn, repo: str, ref: str) -> str:
    status, body = await http(
        "GET", GITHUB_COMMIT_URL.format(repo=repo, ref=ref), headers=GITHUB_HEADERS, timeout=TIMEOUT_S, max_bytes=MAX_LISTING_BYTES
    )
    if status != 200 or not isinstance(body, dict) or not _SHA_PATTERN.match(str(body.get("sha", ""))):
        raise ValueError(f"GitHub could not resolve {repo}@{ref} ({status})")
    return str(body["sha"])


async def fetch_catalogue(http: HttpFn, url: str) -> list[dict[str, Any]]:
    """Reads the catalogue of reviewed plugins.

    Raises:
        RuntimeError: If the catalogue cannot be read.
    """
    status, body = await http("GET", url, timeout=TIMEOUT_S, max_bytes=MAX_LISTING_BYTES)
    if status != 200:
        raise RuntimeError(f"catalogue at {url} returned {status}")
    if not isinstance(body, dict) or not isinstance(body.get("plugins"), list):
        raise RuntimeError(f"catalogue at {url} is not a plugin catalogue")
    return [entry for entry in body["plugins"] if isinstance(entry, dict) and ID_PATTERN.match(str(entry.get("id", "")))]


def verified_by(catalogue: list[dict[str, Any]], plugin_id: str, hashed: dict[str, str]) -> dict[str, Any] | None:
    """Returns the catalogue entry vouching for these exact bytes, or None."""
    for entry in catalogue:
        if entry.get("id") == plugin_id and entry.get("digests") == hashed:
            return entry
    return None


def pinned_source(entry: dict[str, Any]) -> dict[str, Any]:
    """Where the catalogue pins a plugin, as an install from its repository records it.

    A zip the catalogue vouches for is recorded this way. The digests cover the
    manifest and the code but not the README, icon or screenshots, so those are
    read from the pinned commit like any catalogue install's, never from the zip.

    Args:
        entry: The catalogue entry vouching for the bundle.

    Returns:
        The repository, path and commit the entry names.
    """
    return {"kind": "github", "repo": str(entry["repo"]), "path": str(entry.get("path", "")), "ref": str(entry["ref"])}
