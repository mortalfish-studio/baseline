#!/usr/bin/env python3
"""Baseline control: looks, modes, wallpapers, tweaks, and the system's health.

The Baseline bar panel drives this; it works on its own from a terminal too.

  afterlight state                       everything the panel shows, as JSON
  afterlight mode [day|night|saver|toggle|auto|status]
  afterlight wallpaper [next|set <id>|toggle <id> day|night]
  afterlight wallpaper add <file|https url>... | paste | remove <id>
  afterlight set <key.path> <json>       change a setting, e.g. tweaks.night.dim 0.5
  afterlight bar [glassy|opaque|none]    the bar's background
  afterlight agents [open <id>]          T3 Code threads: what's working, waiting, done
  afterlight sync                        rebuild night/saver wallpapers, tweaks, timer
  afterlight library                     every picture, and which looks use it
  afterlight assign <id> <look> day|night on|off
  afterlight look [list|set <id>|next|previous|build <id>]   the colour scheme and its wallpapers
  afterlight mouse [status|light|bind|daemon]  the Razer mouse's lighting and extra buttons
  afterlight prompt                      the starship prompt in the current look's colours
  afterlight check [--json]              is every part of Baseline in place?
  afterlight catalog [list|add <id>|update <id>|remove <id>]   looks shared by others
  afterlight share <look> --preview | --author=<name> --include=<picture ids>   share a look (pull request)
  afterlight looks backup                run your backup command (settings backup.command)
  afterlight apps [set coding|chat <id>|custom …]   which apps own workspaces 3 and 4
  afterlight sonos [state|use <room>|off|volume <n|+n|-n>|toggle|next|…]   Sonos rooms on your network
  afterlight pictures [<look>]           download the built-in looks' pictures from their links
  afterlight updates [--fetch] | update  is Baseline behind GitHub? / pull, repair, restart
  afterlight repair [--quiet|--keep-bar|--system]  put back what an update knocked out
  afterlight snapshot                    record how things are before installing (install.sh does this)
  afterlight uninstall [--dry-run] [--packages] [--yes]   take Baseline off, put back the snapshot

Settings live in ~/.config/omarchy/afterlight/settings.json. Night wallpapers
are darkened copies made from the day originals. Night and Saver each have
their own colour temperature (Day is neutral); Saver ends by putting the
screen brightness, power profile and bar back as they were.
"""

import colorsys
import contextlib
import copy
import datetime
import time
import fcntl
import hashlib
import json
import math
import struct
import os
import random
import re
import select
import shutil
import subprocess
import sys
import tempfile
import threading
import zlib
from pathlib import Path

HOME = Path.home()
CONFIG = Path(os.environ.get("XDG_CONFIG_HOME") or HOME / ".config")
STATE_HOME = Path(os.environ.get("XDG_STATE_HOME") or HOME / ".local/state")
CACHE = Path(os.environ.get("XDG_CACHE_HOME") or HOME / ".cache")

THEMES = CONFIG / "omarchy/themes"
REPO = Path(__file__).resolve().parent.parent
USER_BG = CONFIG / "omarchy/backgrounds"
# Where pictures come from: each look's own folder (filled in by use_look),
# and the folder of ones you add, shared by every look.
SOURCES = {"extra": USER_BG / "afterlight-2049"}
NIGHT_DIR = USER_BG / "afterlight-2049-night"
SAVER_DIR = USER_BG / "afterlight-2049-saver"
BLACK_DIR = USER_BG / "afterlight-black"
SETTINGS = CONFIG / "omarchy/afterlight/settings.json"
TWEAKS = CONFIG / "omarchy/afterlight/tweaks.lua"
STATE = STATE_HOME / "afterlight/state.json"
THUMBS = CACHE / "afterlight/thumbs"
TIMER = CONFIG / "systemd/user/afterlight-mode.timer"

SLUGS = {"day": "afterlight-2049", "night": "afterlight-2049-night", "saver": "afterlight-2049-saver"}
LOOK_DIR = REPO
LOOKS_DIR = REPO / "looks"                                   # built in: part of Baseline
MINE_DIR = HOME / ".local/share/baseline/mine"               # yours, made in the Studio
MODE_FOLDERS = {"day": "", "night": "night", "saver": "saver"}
IMAGES = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif"}
VIDEOS = {".mp4", ".m4v", ".mov", ".webm", ".mkv"}

DEFAULTS = {
    "ui": {"tab": "system"},
    # Which look (colour scheme and wallpapers) Day, Night and Saver are drawn in.
    "look": "afterlight",
    # Which apps own workspace 3 (code) and 4 (chat); see `afterlight apps`.
    "apps": {"coding": "t3code", "chat": "grok", "custom": {}},
    # Run after you save or delete a look of your own, e.g. a dotfiles sync.
    "backup": {"command": ""},
    # Sonos: the room the Player tab controls, and whether it has the volume keys.
    "sonos": {"on": False, "room": ""},
    # Where "play <something>" looks when it isn't a Beatport chart or playlist
    # and no service is named: "ytmusic" or "applemusic".
    "music": {"service": "ytmusic"},
    "deck": {"home": True, "crate": True},   # the Deck kept open on workspace 7; its crate unfolded
    "battery": {"limit": False, "limitPercent": 80},
    # Beatport links pinned in the Player tab: [{"name": ..., "url": ...}]
    "beatport": {"pins": []},
    # Lines the morning check adds between two dates (inclusive), YYYY-MM-DD:
    # [{"from": "2026-12-19", "until": "2026-12-26", "text": "..."}]
    "reminders": [],
    "agents": {"notify": True},
    # The Razer mouse: theme-coloured lighting and what its extra buttons do
    # (ids from MOUSE_ACTIONS; "default" leaves a button doing its own thing).
    "mouse": {"lighting": True, "sniper": "dictate", "front": "voice", "rear": "next",
              "tiltLeft": "workspacePrev", "tiltRight": "workspaceNext",
              # Each light's colour (a name from MOUSE_COLOURS), how far its
              # theme colour is pushed towards full colour, and how bright per mode.
              "logo": "orange", "wheel": "blue", "strip": "orange", "strength": 0.8,
              "brightnessDay": 100, "brightnessNight": 80, "brightnessSaver": 60},
    "schedule": {"auto": True, "day": "07:00", "night": "20:00", "saverOnBattery": False},
    "wallpapers": {
        "day": ["afterlight/1-vegas-haze.jpg", "afterlight/4-vegas-towers.jpg", "extra/lone-walk.jpg",
                "extra/wallace-office.jpg", "extra/snowfall.jpg"],
        "night": ["afterlight/2-spinner-rain.jpg", "afterlight/3-los-angeles.jpg", "extra/la-night.jpg",
                  "extra/pyramid-approach.jpg", "extra/amber-transit.mp4"],
        "cycleMinutes": 0,
        "black": False,
    },
    "tweaks": {
        "day": {"dim": 0.3, "blur": True, "blurBrightness": 0.8, "terminalOpacity": 0.9, "webDim": 0.0, "animations": True},
        "night": {"dim": 0.55, "blur": True, "blurBrightness": 0.6, "terminalOpacity": 0.9, "webDim": 0.25, "animations": True,
                  "wallpaperBrightness": 35, "warmth": 5000},
        "saver": {"dim": 0.6, "blur": False, "terminalOpacity": 1.0, "webDim": 0.35, "animations": False,
                  "backlight": 60, "warmth": 4500, "powerSaver": True, "opaqueBar": True,
                  "wallpaper": "black"},
    },
}

# Bounds on what the panel (or a typo) can write.
LIMITS = {
    "dim": (0.0, 0.9), "blurBrightness": (0.2, 1.0), "terminalOpacity": (0.6, 1.0), "webDim": (0.0, 0.6),
    "wallpaperBrightness": (10, 100), "backlight": (5, 100), "warmth": (2500, 6500),
    "cycleMinutes": (0, 240),
    "strength": (0.0, 1.0), "brightnessDay": (5, 100), "brightnessNight": (5, 100), "brightnessSaver": (5, 100),
}


# ---------------------------------------------------------------- utilities

def run(*cmd, quiet=True):
    try:
        return subprocess.run(cmd, capture_output=quiet, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired):
        return None


def out(*cmd):
    result = run(*cmd)
    return result.stdout.strip() if result and result.returncode == 0 else ""


def write_atomic(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as handle:
        handle.write(text)
    Path(handle.name).replace(path)


def read_json(path, fallback):
    try:
        value = json.loads(path.read_text())
        return value if isinstance(value, dict) else fallback
    except (OSError, ValueError):
        return fallback


def read_list(path):
    try:
        value = json.loads(path.read_text())
        return value if isinstance(value, list) else []
    except (OSError, ValueError):
        return []


def merge(base, override):
    result = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = merge(result[key], value)
        else:
            result[key] = value
    return result


def load():
    settings = merge(DEFAULTS, read_json(SETTINGS, {}))
    # Pictures were once "theme/<file>" for whichever look was on; now each
    # id names its look, so one picture can be picked by several looks.
    changed = False
    def fix(ids, look_id):
        nonlocal changed
        fixed = [f"{look_id}/{i[6:]}" if i.startswith("theme/") else i for i in ids]
        changed = changed or fixed != ids
        return fixed
    for period in ("day", "night"):
        settings["wallpapers"][period] = fix(settings["wallpapers"][period], settings["look"])
    for look_id, picks in settings.get("lookWallpapers", {}).items():
        for period in ("day", "night"):
            picks[period] = fix(picks.get(period, []), look_id)
    if changed:
        save(settings)
    return settings


def save(settings):
    write_atomic(SETTINGS, json.dumps(settings, indent=2) + "\n")


def load_state():
    return read_json(STATE, {})


def save_state(state):
    write_atomic(STATE, json.dumps(state, indent=2) + "\n")


def current_slug():
    try:
        return (STATE_HOME / "omarchy/current/theme.name").read_text().strip()
    except OSError:
        return ""


def current_mode():
    slug = current_slug()
    for look_id in look_ids():
        for mode, name in look_info(look_id)["slugs"].items():
            if slug == name:
                return mode
    return "other"


def notify(title, body=""):
    run("omarchy-notification-send", "--app-name", "T3 Code", "-u", "low", title, body)


# ---------------------------------------------------------------- wallpapers

def library():
    items = []
    for prefix, folder in SOURCES.items():
        if not folder.is_dir():
            continue
        for path in sorted(folder.iterdir()):
            suffix = path.suffix.lower()
            if path.is_file() and (suffix in IMAGES or suffix in VIDEOS):
                items.append({"id": f"{prefix}/{path.name}", "name": path.stem, "path": str(path),
                              "video": suffix in VIDEOS})
    return items


def by_id():
    return {item["id"]: item for item in library()}


def thumbnail(item):
    source = Path(item["path"])
    key = hashlib.sha1(f"{source}:{source.stat().st_mtime_ns}".encode()).hexdigest()[:16]
    target = THUMBS / f"{key}.jpg"
    if not target.exists():
        THUMBS.mkdir(parents=True, exist_ok=True)
        if item["video"]:
            run("ffmpeg", "-v", "error", "-y", "-ss", "2", "-i", str(source), "-frames:v", "1",
                "-vf", "scale=360:-2", str(target))
        else:
            run("vipsthumbnail", str(source), "--size", "360x", "-o", f"{target}[Q=85]")
    return str(target) if target.exists() else ""


def darken(source, target, percent):
    """Scale the encoded values, so 35% looks like 35% to the eye."""
    factor = max(0.05, min(1.0, percent / 100))
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".tmp-{target.name}")
    if source.suffix.lower() in VIDEOS:
        chroma = "128+(val-128)*0.85"
        result = run("ffmpeg", "-v", "error", "-y", "-i", str(source), "-an",
                     "-vf", f"lutyuv=y=val*{factor}:u={chroma}:v={chroma}",
                     "-c:v", "libx264", "-crf", "22", "-preset", "medium", "-pix_fmt", "yuv420p",
                     "-f", "mp4", str(temporary))
    else:
        result = run("magick", str(source), "-evaluate", "multiply", str(factor),
                     "-modulate", "100,85", "-quality", "92", str(temporary))
    if result and result.returncode == 0 and temporary.exists():
        temporary.replace(target)
        return True
    temporary.unlink(missing_ok=True)
    return False


def sync_folder(folder, wanted):
    """Make folder hold exactly `wanted` {name: (source, percent)}, rebuilding stale copies."""
    folder.mkdir(parents=True, exist_ok=True)
    manifest_path = folder / ".afterlight.json"
    manifest = read_json(manifest_path, {})
    fresh = {}
    for name, (source, percent) in wanted.items():
        if source == "black":
            stamp = f"black:{monitor_size()}"
        else:
            stamp = f"{source}:{Path(source).stat().st_mtime_ns}:{percent}"
        target = folder / name
        if manifest.get(name) != stamp or not target.exists():
            if source == "black":
                size = monitor_size()
                ok = run("magick", "-size", size, "xc:black", str(target))
                ok = ok and ok.returncode == 0
            else:
                ok = darken(Path(source), target, percent)
            if not ok:
                continue
        fresh[name] = stamp
    for path in folder.iterdir():
        if path.name != ".afterlight.json" and path.name not in fresh:
            path.unlink(missing_ok=True)
    write_atomic(manifest_path, json.dumps(fresh, indent=2) + "\n")


def monitor_size():
    try:
        monitors = json.loads(out("hyprctl", "monitors", "-j") or "[]")
        biggest = max(monitors, key=lambda m: m["width"] * m["height"])
        return f"{biggest['width']}x{biggest['height']}"
    except (ValueError, KeyError):
        return "2560x1600"


def night_name(item_id):
    return item_id.replace("/", "-")


def sync_wallpapers(settings):
    items = by_id()
    percent = settings["tweaks"]["night"]["wallpaperBrightness"]
    night = {night_name(i): (items[i]["path"], percent) for i in settings["wallpapers"]["night"] if i in items}
    # The night theme no longer ships copies of its own; its backgrounds are these.
    sync_folder(NIGHT_DIR, night)
    if settings["tweaks"]["saver"]["wallpaper"] == "black":
        saver = {"black.png": ("black", 0)}
    else:
        # Stills only: a playing video costs more power than anything else on screen.
        saver = {night_name(i): (items[i]["path"], max(10, percent - 15))
                 for i in settings["wallpapers"]["night"] if i in items and not items[i]["video"]}
        saver = saver or {"black.png": ("black", 0)}
    sync_folder(SAVER_DIR, saver)


def black_wallpaper():
    sync_folder(BLACK_DIR, {"black.png": ("black", 0)})
    return str(BLACK_DIR / "black.png")


def pool(settings, mode):
    # "No wallpaper": plain black in every mode, until a picture is chosen.
    if settings["wallpapers"].get("black"):
        return [black_wallpaper()]
    if mode == "night":
        folder = NIGHT_DIR
    elif mode == "saver":
        folder = SAVER_DIR
    else:
        items = by_id()
        return [items[i]["path"] for i in settings["wallpapers"]["day"] if i in items]
    if not folder.is_dir():
        return []
    return sorted(str(p) for p in folder.iterdir() if p.is_file() and not p.name.startswith("."))


def current_background():
    try:
        return str((STATE_HOME / "omarchy/current/background").resolve())
    except OSError:
        return ""


def show(path):
    run("omarchy-theme-bg-set", path)


def wallpaper_next(settings, shuffle=False):
    mode = current_mode()
    if mode == "other":
        return
    choices = pool(settings, mode)
    if not choices:
        return
    now = current_background()
    if shuffle:
        others = [c for c in choices if c != now] or choices
        show(random.choice(others))
    else:
        index = choices.index(now) if now in choices else -1
        show(choices[(index + 1) % len(choices)])


def wallpaper_black(settings, want):
    on = (not settings["wallpapers"].get("black")) if want == "toggle" else want == "on"
    settings["wallpapers"]["black"] = on
    save(settings)
    if on:
        show(black_wallpaper())
    else:
        wallpaper_next(settings, shuffle=True)


def wallpaper_set(settings, item_id):
    items = by_id()
    if item_id not in items:
        sys.exit(f"Unknown wallpaper: {item_id}")
    if settings["wallpapers"].get("black"):
        settings["wallpapers"]["black"] = False
        save(settings)
    mode = current_mode()
    if mode == "night" and item_id in settings["wallpapers"]["night"]:
        candidate = NIGHT_DIR / night_name(item_id)
        show(str(candidate) if candidate.exists() else items[item_id]["path"])
    else:
        show(items[item_id]["path"])


# ---------------------------------------------------------------- adding wallpapers

MAX_BYTES = 200 * 1024 * 1024
RECENT_DIRS = [HOME / "Downloads", HOME / "Pictures"]


def media_kind(path):
    mime = out("file", "--brief", "--mime-type", str(path))
    if mime.startswith("image/") and mime not in {"image/svg+xml"}:
        return "image"
    if mime.startswith("video/"):
        return "video"
    return ""


def safe_name(name, kind, mime_ext=""):
    stem, suffix = os.path.splitext(os.path.basename(name))
    stem = "".join(c if c.isalnum() or c in "-_" else "-" for c in stem.lower()).strip("-")[:60] or "wallpaper"
    suffix = suffix.lower()
    if suffix not in IMAGES | VIDEOS:
        suffix = mime_ext or (".mp4" if kind == "video" else ".jpg")
    target = SOURCES["extra"] / f"{stem}{suffix}"
    n = 2
    while target.exists():
        target = SOURCES["extra"] / f"{stem}-{n}{suffix}"
        n += 1
    return target


def adopt(temporary, original_name, settings, looks=None):
    """Move a checked file into the library and turn it on for Day, in this
    look or the looks named."""
    kind = media_kind(temporary)
    if not kind:
        temporary.unlink(missing_ok=True)
        sys.exit("That isn't an image or a video.")
    ext = {"image": "", "video": ""}[kind]
    if kind == "image":
        ext = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp", "image/gif": ".gif"}.get(
            out("file", "--brief", "--mime-type", str(temporary)), ".jpg")
    SOURCES["extra"].mkdir(parents=True, exist_ok=True)
    target = safe_name(original_name, kind, ext)
    shutil.move(str(temporary), target)
    item_id = f"extra/{target.name}"
    for look_id in looks or [settings["look"]]:
        picks = get_picks(settings, look_id)
        if item_id not in picks["day"]:
            picks["day"].append(item_id)
        set_picks(settings, look_id, picks)
    save(settings)
    print(item_id)
    return item_id


def add_wallpaper(settings, source, looks=None):
    staging = Path(tempfile.mkdtemp(prefix="afterlight-"))
    try:
        if source.startswith("file://"):
            from urllib.parse import unquote, urlparse
            source = unquote(urlparse(source).path)
        if source.startswith("https://") or source.startswith("http://"):
            if not source.startswith("https://"):
                sys.exit("Only https links can be downloaded.")
            from urllib.parse import unquote, urlparse
            # A Wallhaven page link fetches its picture, and remembers the page.
            origin = wallhaven_resolve(source) or {"page": source, "image": source, "credit": "", "source": ""}
            source = origin["image"] or source
            name = unquote(os.path.basename(urlparse(source).path)) or "download"
            temporary = staging / "download"
            result = run("curl", "--fail", "--location", "--silent", "--show-error", "--proto", "=https",
                         "--max-time", "90", "--max-filesize", str(MAX_BYTES), "-o", str(temporary), source)
            if not result or result.returncode != 0 or not temporary.exists():
                sys.exit("The download didn't work: " + ((result.stderr or "").strip()[:200] if result else "curl failed"))
            item_id = adopt(temporary, name, settings, looks)
            record_source(item_id, origin)
            return item_id
        path = Path(source).expanduser()
        if not path.is_file():
            sys.exit(f"No such file: {source}")
        if path.stat().st_size > MAX_BYTES:
            sys.exit("That file is over 200 MB.")
        temporary = staging / "copy"
        shutil.copyfile(path, temporary)
        return adopt(temporary, path.name, settings, looks)
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def paste_wallpaper(settings, looks=None):
    types = out("wl-paste", "--list-types").splitlines()
    for mime in ("image/png", "image/jpeg", "image/webp"):
        if mime in types:
            staging = Path(tempfile.mkdtemp(prefix="afterlight-"))
            temporary = staging / "pasted"
            with temporary.open("wb") as handle:
                subprocess.run(["wl-paste", "--type", mime], stdout=handle, timeout=30)
            try:
                return adopt(temporary, "pasted", settings, looks)
            finally:
                shutil.rmtree(staging, ignore_errors=True)
    if "text/uri-list" in types:
        uris = [u.strip() for u in out("wl-paste", "--type", "text/uri-list").splitlines() if u.strip() and not u.startswith("#")]
        if uris:
            return add_wallpaper(settings, uris[0], looks)
    text = out("wl-paste", "--no-newline").strip()
    if text.startswith(("https://", "http://", "file://", "/", "~/")) and "\n" not in text:
        return add_wallpaper(settings, text, looks)
    sys.exit("Copy an image, an image link, or a file first.")


def remove_wallpaper(settings, item_id):
    if not item_id.startswith("extra/"):
        sys.exit("Only wallpapers you added can be removed; switch the theme's own off instead.")
    item = by_id().get(item_id)
    if not item:
        sys.exit(f"Unknown wallpaper: {item_id}")
    if run("gio", "trash", item["path"]) is None:
        sys.exit("Couldn't move it to the trash.")
    for look_id in look_ids():
        picks = get_picks(settings, look_id)
        for period in ("day", "night"):
            if item_id in picks[period]:
                picks[period].remove(item_id)
        set_picks(settings, look_id, picks)
    save(settings)
    sync_wallpapers(settings)


def recent_files(limit=8):
    """Newest pictures and videos in Downloads and Pictures that aren't in the library yet."""
    known = {(Path(i["path"]).name, Path(i["path"]).stat().st_size) for i in library()}
    found = []
    for folder in RECENT_DIRS:
        if not folder.is_dir():
            continue
        for path in folder.iterdir():
            suffix = path.suffix.lower()
            if path.is_file() and (suffix in IMAGES or suffix in VIDEOS):
                try:
                    stat = path.stat()
                except OSError:
                    continue
                if ((path.name, stat.st_size) not in known and stat.st_size > 50_000
                        and not path.name.lower().startswith("screenshot")):
                    found.append((stat.st_mtime, path))
    found.sort(reverse=True)
    items = []
    for _, path in found[:limit]:
        item = {"path": str(path), "name": path.stem, "video": path.suffix.lower() in VIDEOS}
        item["thumb"] = thumbnail(item)
        items.append(item)
    return items


# ---------------------------------------------------------------- agents (T3 Code)

T3_HOME = Path(os.environ.get("T3CODE_HOME") or HOME / ".t3")
T3_DB = T3_HOME / "userdata/statev2.sqlite"
AGENTS_STATE = STATE_HOME / "afterlight/agents.json"
WORKING = {"preparing", "queued", "starting", "running"}
FAILED = {"failed", "interrupted", "rolled_back"}


CHAT_PROJECT = "Chat"   # OmaRelay's T3 project for questions and chats


def group_for(status, pending):
    # "waiting" without an open request means waiting on its own subagents or
    # background work, not on you.
    if pending:
        return "waiting"
    if status == "waiting":
        return "working"
    if status in WORKING:
        return "working"
    if status in FAILED:
        return "failed"
    if status == "completed":
        return "done"
    return "idle"


def agents_from_db():
    """Read T3's own database, read-only: cheap enough to poll every few seconds.
    It's T3's internal format, so any surprise falls back to the t3 command."""
    import sqlite3
    db = sqlite3.connect(f"file:{T3_DB}?mode=ro", uri=True, timeout=1)
    try:
        projects = {pid: title for pid, title in db.execute(
            "select project_id, title from projection_projects where deleted_at is null")}
        latest = {}
        for thread_id, status, requested, completed in db.execute(
                "select thread_id, status, requested_at, completed_at from orchestration_v2_projection_runs "
                "order by thread_id, ordinal"):
            latest[thread_id] = (status, requested, completed)
        pending = {}
        for thread_id, kind in db.execute(
                "select thread_id, kind from orchestration_v2_projection_runtime_requests where resolved_at is null"):
            pending[thread_id] = kind or "input"
        threads = []
        for thread_id, project_id, title, archived, deleted, updated, payload in db.execute(
                "select thread_id, project_id, title, archived_at, deleted_at, updated_at, payload_json "
                "from orchestration_v2_projection_threads"):
            if archived or deleted:
                continue
            info = json.loads(payload or "{}")
            status, started, completed = latest.get(thread_id, ("idle", None, None))
            lineage = info.get("lineage") or {}
            prs = info.get("pullRequests") or []
            model = (info.get("modelSelection") or {}).get("model") or ""
            threads.append({
                "id": thread_id, "title": title or "Untitled", "project": projects.get(project_id, ""),
                "status": status, "pending": pending.get(thread_id, ""),
                "startedAt": started, "completedAt": completed, "updatedAt": updated,
                "lastVisitedAt": info.get("lastVisitedAt"),
                "settled": bool(info.get("settledAt")), "snoozed": bool(info.get("snoozedUntil")),
                "parent": lineage.get("parentThreadId"), "relationship": lineage.get("relationshipToParent"),
                "model": model, "branch": info.get("branch") or "",
                "pullRequests": len(prs),
            })
        return threads
    finally:
        db.close()


def agents_from_cli():
    """The supported but slower path: one `t3 thread list` per project we know of."""
    import sqlite3
    try:
        db = sqlite3.connect(f"file:{T3_DB}?mode=ro", uri=True, timeout=1)
        project_ids = [r[0] for r in db.execute("select project_id from projection_projects where deleted_at is null")]
        db.close()
    except Exception:
        project_ids = []
    threads = []
    for project_id in project_ids or [None]:
        command = ["t3", "thread", "list", "--json"] + (["--project", project_id] if project_id else [])
        result = run(*command)
        if not result or result.returncode != 0:
            continue
        try:
            listing = json.loads(result.stdout)
        except ValueError:
            continue
        for t in listing if isinstance(listing, list) else []:
            threads.append({
                "id": t.get("threadId"), "title": t.get("title") or "Untitled", "project": "",
                "status": t.get("status") or "idle", "pending": "",
                "startedAt": None, "completedAt": None, "updatedAt": t.get("updatedAt"),
                "lastVisitedAt": None, "settled": bool(t.get("settled")), "snoozed": bool(t.get("snoozed")),
                "parent": t.get("parentThreadId"), "relationship": t.get("relationshipToParent"),
                "model": t.get("model") or "", "branch": "",
                "pullRequests": int(t.get("openPullRequestCount") or 0),
            })
    return threads


def agents_report(settings, notify=True):
    from datetime import datetime, timezone
    source = "db"
    try:
        threads = agents_from_db() if T3_DB.exists() else None
    except Exception:
        threads = None
    if threads is None:
        source = "cli"
        threads = agents_from_cli() if shutil.which("t3") else []
        if not threads:
            source = "none"

    now = datetime.now(timezone.utc)

    def age_hours(stamp):
        try:
            return (now - datetime.fromisoformat(stamp.replace("Z", "+00:00"))).total_seconds() / 3600
        except (AttributeError, ValueError):
            return 1e9

    for t in threads:
        t["group"] = group_for(t["status"], t["pending"])
        finished = t["completedAt"] or t["updatedAt"]
        t["unseen"] = (t["group"] in {"done", "failed"} and not t["settled"]
                       and (not t["lastVisitedAt"] or (finished or "") > t["lastVisitedAt"]))

    # Chat threads (OmaRelay's questions) live in the Relay tab, not here.
    chats = [t for t in threads if t["project"] == CHAT_PROJECT]
    work = [t for t in threads if t["project"] != CHAT_PROJECT]
    by_id = {t["id"]: t for t in work}
    for t in work:
        # A fork is its own conversation; only subagents nest under a parent.
        if t["relationship"] != "subagent" or t["parent"] not in by_id:
            t["parent"] = None
    kids = {}
    for t in work:
        if t["parent"]:
            kids.setdefault(t["parent"], []).append(t)
    top = [t for t in work if not t["parent"]]
    for t in top:
        mine = kids.get(t["id"], [])
        live = [k for k in mine if k["group"] in {"working", "waiting", "failed"}]
        t["children"] = len(live)
        t["finishedChildren"] = sum(1 for k in mine if k["group"] in {"done", "idle"}
                                    and age_hours(k["updatedAt"]) < 24)
        t["_live"] = live
        # A parent waiting on its subagents is busy, not waiting on you.
        if live and t["group"] == "waiting" and not t["pending"]:
            t["group"] = "working"

    order = {"waiting": 0, "failed": 1, "working": 2, "done": 3, "idle": 4}

    def recent_first(t):
        return t["updatedAt"] or ""

    shown_top = [t for t in top if t["group"] in {"working", "waiting"} or t["unseen"]
                 or t["children"] or (not t["settled"] and age_hours(t["updatedAt"]) < 24)]
    shown_top.sort(key=recent_first, reverse=True)
    shown_top.sort(key=lambda t: (order[t["group"]], not t["unseen"]))
    shown = []
    for t in shown_top[:12]:
        shown.append(t)
        shown.extend(sorted(t.pop("_live"), key=lambda k: order[k["group"]]))
    for t in top:
        t.pop("_live", None)

    counts = {g: sum(1 for t in top if t["group"] == g) for g in ("working", "waiting")}
    counts["working"] += sum(t["children"] for t in top)
    counts["unseen"] = sum(1 for t in top if t["unseen"] and t["group"] == "done")
    counts["failed"] = sum(1 for t in top if t["group"] == "failed" and t["unseen"])

    recent_chats = sorted([t for t in chats if not t["settled"] and age_hours(t["updatedAt"]) < 72],
                          key=recent_first, reverse=True)[:5]

    if notify and source != "none":
        notify_changes(settings, top)

    return {"source": source, "counts": counts, "threads": shown,
            "chats": recent_chats, "notify": settings["agents"]["notify"], "now": now.isoformat()}


def notify_changes(settings, threads):
    previous = read_json(AGENTS_STATE, {})
    known = previous.get("groups", {})
    first_run = not known
    lines = []
    for t in threads:
        was = known.get(t["id"])
        now = t["group"]
        # Nothing on the first look, nothing unchanged, and a thread first seen
        # mid-flight only counts once it needs you.
        if first_run or was == now or (was is None and now != "waiting"):
            continue
        if now == "done" and was in {"working", "waiting"}:
            lines.append(("󰄬 Finished", t))
        elif now == "failed" and was in {"working", "waiting"}:
            lines.append(("󰅙 Stopped: " + t["status"].replace("_", " "), t))
        elif now == "waiting":
            lines.append(("󰋗 Waiting for you", t))
    write_atomic(AGENTS_STATE, json.dumps({"groups": {t["id"]: t["group"] for t in threads}}) + "\n")
    if not settings["agents"]["notify"]:
        return
    for headline, t in lines[:4]:
        urgency = "normal" if t["group"] in {"waiting", "failed"} else "low"
        body = t["title"] + (f"\n{t['project']}" if t["project"] else "")
        # Named "T3 Code" so the notification filter lets it through.
        run("omarchy-notification-send", "--app-name", "T3 Code", "-u", urgency, headline, body)


def open_thread(thread_id):
    if not all(c.isalnum() or c == "-" for c in thread_id):
        sys.exit("Bad thread id")
    run("xdg-open", f"t3code://app/threads/{thread_id}")
    run("hyprctl", "dispatch", 'hl.dsp.focus({ window = "class:com.t3tools.T3Code" })')


# ---------------------------------------------------------------- tweaks and timer

def lua_value(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(float(value)) if isinstance(value, float) else str(value)
    return json.dumps(str(value))


def write_tweaks(settings):
    keys = ("dim", "blur", "blurBrightness", "terminalOpacity", "webDim", "animations")
    lines = ["-- Written by `afterlight` from settings.json; edit there or in the Baseline panel.", "return {"]
    for mode in ("day", "night", "saver"):
        values = settings["tweaks"][mode]
        fields = ", ".join(f"{k} = {lua_value(values[k])}" for k in keys if k in values)
        lines.append(f"  {mode} = {{ {fields} }},")
    lines.append("}")
    text = "\n".join(lines) + "\n"
    try:
        if TWEAKS.read_text() == text:
            return False
    except OSError:
        pass
    write_atomic(TWEAKS, text)
    return True


def reload_hyprland():
    if current_mode() != "other":
        run("hyprctl", "reload")


def write_timer(settings):
    schedule = settings["schedule"]
    text = (
        "[Unit]\nDescription=Baseline day/night switch (written by afterlight)\n\n"
        f"[Timer]\nOnCalendar=*-*-* {schedule['day']}:00\nOnCalendar=*-*-* {schedule['night']}:00\n"
        "# Catch a switch missed while the laptop was off or asleep.\nPersistent=true\n\n"
        "[Install]\nWantedBy=timers.target\n"
    )
    try:
        if TIMER.read_text() == text:
            return
    except OSError:
        pass
    write_atomic(TIMER, text)
    run("systemctl", "--user", "daemon-reload")
    if schedule["auto"]:
        run("systemctl", "--user", "restart", "afterlight-mode.timer")


def minutes(hhmm):
    hours, mins = hhmm.split(":")
    return int(hours) * 60 + int(mins)


def period_now(settings):
    from datetime import datetime
    now = datetime.now()
    current = now.hour * 60 + now.minute
    day, night = minutes(settings["schedule"]["day"]), minutes(settings["schedule"]["night"])
    if day < night:
        return "day" if day <= current < night else "night"
    return "night" if night <= current < day else "day"


def on_battery():
    """Draining counts as on battery, so a charger too weak to keep up does too."""
    for supply in Path("/sys/class/power_supply").glob("*"):
        try:
            if (supply / "type").read_text().strip() == "Battery":
                return (supply / "status").read_text().strip() == "Discharging"
        except OSError:
            continue
    return False


# ---------------------------------------------------------------- saver

def enter_saver(settings):
    saver = settings["tweaks"]["saver"]
    state = load_state()
    if not state.get("saverRestore"):
        restore = {}
        level = out("brightnessctl", "-m")
        if level:
            restore["backlight"] = level.split(",")[2]
        restore["profile"] = out("powerprofilesctl", "get") or None
        restore["bar"] = out("omarchy-bar", "background") or None
        state["saverRestore"] = restore
        save_state(state)
    run("brightnessctl", "-q", "set", f"{int(saver['backlight'])}%")
    run("hyprctl", "hyprsunset", "temperature", str(int(saver["warmth"])))
    if saver["powerSaver"]:
        run("powerprofilesctl", "set", "power-saver")
    if saver["opaqueBar"]:
        run("omarchy-bar", "background", "opaque")


def apply_warmth(settings, mode):
    """Each mode's colour temperature: Night and Saver their own, Day neutral."""
    kelvin = int(settings["tweaks"].get(mode, {}).get("warmth", 6500)) if mode in {"night", "saver"} else 6500
    run("hyprctl", "hyprsunset", "temperature", str(kelvin))
    if kelvin >= 6500:
        run("hyprctl", "hyprsunset", "identity")


def leave_saver():
    state = load_state()
    restore = state.pop("saverRestore", None)
    if not restore:
        return
    if restore.get("backlight"):
        run("brightnessctl", "-q", "set", restore["backlight"])
    # The colour temperature isn't put back here: set_mode sets the next mode's.
    if restore.get("profile"):
        run("powerprofilesctl", "set", restore["profile"])
    if restore.get("bar") in {"opaque", "glassy", "none"}:
        run("omarchy-bar", "background", restore["bar"])
    save_state(state)


# ---------------------------------------------------------------- modes

def set_mode(settings, want, manual=True):
    mode = current_mode()
    state = load_state()
    if manual:
        # A Saver picked by hand stays until it's left by hand; the clock
        # and the charger only steer day and night.
        state["saverManual"] = want == "saver"
        save_state(state)
    if want == mode:
        return
    if mode == "saver":
        leave_saver()
    if want == "saver":
        sync_wallpapers(settings)
        enter_saver(settings)
    elif want == "night":
        sync_wallpapers(settings)
    run("omarchy-theme-set", SLUGS[want])
    apply_warmth(settings, want)
    mouse_light(settings, want)
    wallpaper_next(settings, shuffle=True)


def auto_mode(settings):
    mode = current_mode()
    if mode == "other":
        return
    state = load_state()
    if mode == "saver" and state.get("saverManual"):
        return
    if settings["schedule"]["saverOnBattery"] and on_battery():
        want = "saver"
    elif settings["schedule"]["auto"] or mode == "saver":
        want = period_now(settings)
    else:
        return
    set_mode(settings, want, manual=False)


# ---------------------------------------------------------------- looks

# A look is a whole colour scheme with its own wallpapers, each in Day, Night
# and Saver. The original amber one lives at the top of the repo; the others
# in looks/<id>/ (colors.toml, night/, saver/, backgrounds/, look.json).
def look_ids():
    found = ["afterlight"]
    if LOOKS_DIR.is_dir():
        others = [d for d in LOOKS_DIR.iterdir() if (d / "look.json").is_file()]
        found += [d.name for d in sorted(others, key=lambda d: (read_json(d / "look.json", {}).get("order", 99), d.name))]
    if MINE_DIR.is_dir():
        mine = [d for d in MINE_DIR.iterdir() if (d / "look.json").is_file() and d.name not in found]
        found += [d.name for d in sorted(mine, key=lambda d: (read_json(d / "look.json", {}).get("order", 500), d.name))]
    shared = HOME / ".local/share/baseline/looks"
    if shared.is_dir():
        added = [d for d in shared.iterdir() if (d / "look.json").is_file() and (d / "colors.toml").is_file()]
        found += ["c-" + d.name for d in sorted(added, key=lambda d: (read_json(d / "look.json", {}).get("order", 9999), d.name))]
    return found


def look_info(look_id):
    if look_id == "afterlight":
        return {"id": "afterlight", "name": "Afterlight", "tagline": "Sodium amber and teal through the smog",
                "shared": False, "author": "", "builtin": True, "dir": REPO, "slugs": {"day": "afterlight-2049", "night": "afterlight-2049-night",
                                       "saver": "afterlight-2049-saver"}}
    shared = look_id.startswith("c-")
    if shared:
        folder = HOME / ".local/share/baseline/looks" / look_id[2:]
    elif (LOOKS_DIR / look_id / "look.json").is_file():
        folder = LOOKS_DIR / look_id
    else:
        folder = MINE_DIR / look_id
    meta = read_json(folder / "look.json", {})
    base = f"afterlight-{look_id}"
    return {"id": look_id, "name": meta.get("name", look_id.title()), "tagline": meta.get("tagline", ""),
            "shared": shared, "author": meta.get("author", "") if shared else "",
            "builtin": look_id == "afterlight" or folder.parent == LOOKS_DIR,
            "dir": folder, "slugs": {"day": base, "night": f"{base}-night", "saver": f"{base}-saver"}}


def use_look(look_id):
    """Point the module at a look: its theme names, folders and wallpapers."""
    global SLUGS, LOOK_DIR, NIGHT_DIR, SAVER_DIR
    info = look_info(look_id if look_id in look_ids() else "afterlight")
    SLUGS, LOOK_DIR = info["slugs"], info["dir"]
    for other in look_ids():
        SOURCES[other] = look_info(other)["dir"] / "backgrounds"
    NIGHT_DIR = USER_BG / SLUGS["night"]
    SAVER_DIR = USER_BG / SLUGS["saver"]
    return info


def install_looks():
    """Each look's three themes linked into Omarchy's themes folder, each
    with Chrome's seed colour: the accent, not Omarchy's default of the
    background, so Chrome's frame, tabs and highlights take the look's hue
    (light or dark still follows the system)."""
    for look_id in look_ids():
        info = look_info(look_id)
        for mode, slug in info["slugs"].items():
            target = info["dir"] / MODE_FOLDERS[mode] if MODE_FOLDERS[mode] else info["dir"]
            try:
                accent = read_colors(target / "colors.toml")["accent"]
                seed = ",".join(str(int(accent[i:i + 2], 16)) for i in (1, 3, 5))
                chrome = target / "chromium.theme"
                if not chrome.exists() or chrome.read_text().strip() != seed:
                    write_atomic(chrome, seed + "\n")
                    chrome.chmod(0o644)
            except (OSError, KeyError, ValueError):
                pass
            link = THEMES / slug
            if link.is_symlink() and link.resolve() == target.resolve():
                continue
            if link.exists() and not link.is_symlink():
                continue    # someone's own folder of that name: leave it alone
            link.unlink(missing_ok=True)
            link.symlink_to(target)


def look_pools(look_id):
    """A look's starting wallpapers: all its own pictures, day and night."""
    folder = look_info(look_id)["dir"] / "backgrounds"
    names = sorted(p.name for p in folder.iterdir() if p.suffix.lower() in IMAGES | VIDEOS) if folder.is_dir() else []
    ids = [f"{look_id}/{n}" for n in names]
    return {"day": ids, "night": list(ids)}


def set_look(settings, look_id):
    if look_id not in look_ids():
        sys.exit(f"Unknown look: {look_id} (have: {', '.join(look_ids())})")
    old = settings["look"]
    mode = current_mode()
    if old != look_id or mode == "other":
        # Each look remembers its own wallpaper picks.
        stash = settings.setdefault("lookWallpapers", {})
        stash[old] = {"day": settings["wallpapers"]["day"], "night": settings["wallpapers"]["night"]}
        picks = stash.get(look_id) or look_pools(look_id)
        settings["wallpapers"]["day"], settings["wallpapers"]["night"] = list(picks["day"]), list(picks["night"])
        settings["look"] = look_id
        save(settings)
    use_look(look_id)
    install_looks()
    if mode == "other":
        mode = period_now(settings)
    sync_wallpapers(settings)
    run("omarchy-theme-set", SLUGS[mode])
    apply_warmth(settings, mode)
    mouse_light(settings, mode)
    wallpaper_next(settings, shuffle=True)


def read_colors(path):
    colours = {}
    for line in path.read_text().splitlines():
        key, _, value = line.partition("=")
        value = value.strip()
        if value.startswith('"'):
            value = value[1:].split('"', 1)[0]     # a quoted value, then maybe a comment
        else:
            value = value.split("#", 1)[0].strip()
        if key.strip() and not key.strip().startswith("#") and value:
            colours[key.strip()] = value
    return colours


def scale_colour(hexa, value=1.0, saturation=1.0):
    r, g, b = (int(hexa[i:i + 2], 16) / 255 for i in (1, 3, 5))
    h, sat, val = colorsys.rgb_to_hsv(r, g, b)
    r, g, b = colorsys.hsv_to_rgb(h, min(1, sat * saturation), min(1, val * value))
    return "#" + "".join(f"{round(c * 255):02x}" for c in (r, g, b))


LOOK_KEYS = ("accent", "selection", "muted", "background", "dark_background", "darker_background",
             "lighter_background", "foreground", "dark_foreground", "light_foreground", "bright_foreground",
             "red", "yellow", "orange", "green", "cyan", "blue", "magenta", "brown",
             "bright_red", "bright_yellow", "bright_green", "bright_cyan", "bright_blue", "bright_magenta")


def build_look(look_id):
    """From a look's Day colors.toml, write its Night and Saver palettes (true
    black, the colours pulled back to embers, as Afterlight's own are) and
    each mode's hyprland.lua (borders, plus the shared atmosphere)."""
    info = look_info(look_id)
    if look_id == "afterlight":
        sys.exit("Afterlight's own palettes are hand-made; build is for looks/<id>")
    meta = read_json(info["dir"] / "look.json", {})
    day = read_colors(info["dir"] / "colors.toml")
    missing = [k for k in LOOK_KEYS if k not in day]
    if missing:
        sys.exit(f"{look_id}/colors.toml is missing: {', '.join(missing)}")
    # How far each mode pulls the day colours back (value, saturation).
    pulls = {"night": {"text": (0.79, 0.95), "colour": (0.76, 0.92), "accent": (0.76, 0.92),
                       "lighter": 0.47, "selection": 0.6, "border": "cc"},
             "saver": {"text": (0.70, 0.9), "colour": (0.72, 0.9), "accent": (0.66, 0.9),
                       "lighter": 0.47, "selection": 0.5, "border": "aa"}}
    for mode, pull in pulls.items():
        out = {}
        for key in LOOK_KEYS:
            value = day[key]
            if key in {"background", "dark_background", "darker_background"}:
                out[key] = "#000000"
            elif key == "lighter_background":
                out[key] = scale_colour(value, pull["lighter"])
            elif key == "selection":
                out[key] = scale_colour(value, pull["selection"])
            elif key == "accent":
                out[key] = scale_colour(value, *pull["accent"])
            elif key.endswith("foreground") or key == "muted":
                out[key] = scale_colour(value, *pull["text"])
            else:
                out[key] = scale_colour(value, *pull["colour"])
        a, c = out["accent"][1:], out["cyan"][1:]
        inactive = scale_colour(day["lighter_background"], 0.55)[1:]
        lines = ['mode = "dark"', "",
                 f"# {meta.get('name', look_id)} {mode.title()}: written by `afterlight look build {look_id}`",
                 "# from the Day palette; edit that and build again.", ""]
        lines += [f'{k} = "{out[k]}"' for k in LOOK_KEYS]
        lines += ["", f'hyprland_active_border = "rgba({a}{pull["border"]}) rgba({c}{pull["border"]}) 45deg"',
                  f'hyprland_inactive_border = "rgba({inactive}aa)"', ""]
        write_atomic(info["dir"] / mode / "colors.toml", "\n".join(lines))
    for mode in ("day", "night", "saver"):
        folder = info["dir"] / MODE_FOLDERS[mode] if MODE_FOLDERS[mode] else info["dir"]
        colours = read_colors(folder / "colors.toml")
        alpha = {"day": "ee", "night": "cc", "saver": "aa"}[mode]
        inactive = colours.get("hyprland_inactive_border") or f"rgba({day['lighter_background'][1:]}aa)"
        text = (f"-- {meta.get('name', look_id)} {mode.title()} window atmosphere, written by `afterlight look build`.\n"
                "-- A theme-shipped hyprland.lua replaces the one Omarchy generates, so the borders\n"
                "-- are set here too; the rest lives in Afterlight's shared atmosphere.lua.\n\n"
                f'local active_border_color = {{ colors = {{ "rgba({colours["accent"][1:]}{alpha})", '
                f'"rgba({colours["cyan"][1:]}{alpha})" }}, angle = 45 }}\n'
                f'local inactive_border_color = "{inactive}"\n\n'
                'local ok, atmosphere = pcall(dofile, os.getenv("HOME") .. "/.config/omarchy/themes/afterlight-2049/atmosphere.lua")\n'
                "if ok then\n"
                f'  atmosphere("{mode}", active_border_color, inactive_border_color)\n'
                "else\n"
                "  hl.config({ general = { col = { active_border = active_border_color, inactive_border = inactive_border_color } } })\n"
                "end\n")
        write_atomic(folder / "hyprland.lua", text)


def get_picks(settings, look_id):
    """A look's Day and Night pictures: the live lists for the look that's
    on, its stash for the others (or all its own pictures, if never set)."""
    if look_id == settings["look"]:
        return {"day": list(settings["wallpapers"]["day"]), "night": list(settings["wallpapers"]["night"])}
    stash = settings.get("lookWallpapers", {}).get(look_id)
    return {"day": list(stash["day"]), "night": list(stash["night"])} if stash else look_pools(look_id)


def set_picks(settings, look_id, picks):
    if look_id == settings["look"]:
        settings["wallpapers"]["day"], settings["wallpapers"]["night"] = picks["day"], picks["night"]
    else:
        settings.setdefault("lookWallpapers", {})[look_id] = picks


def assign(settings, item_id, look_id, period, on):
    if look_id not in look_ids():
        sys.exit(f"Unknown look: {look_id}")
    if period not in {"day", "night"}:
        sys.exit("assign takes day or night")
    if item_id not in by_id():
        sys.exit(f"Unknown wallpaper: {item_id}")
    picks = get_picks(settings, look_id)
    if on and item_id not in picks[period]:
        picks[period].append(item_id)
    elif not on and item_id in picks[period]:
        picks[period].remove(item_id)
    set_picks(settings, look_id, picks)
    save(settings)
    if look_id == settings["look"] and period == "night":
        sync_wallpapers(settings)


def library_state(settings):
    """Every picture, and which looks use it by day and by night."""
    picks = {look_id: get_picks(settings, look_id) for look_id in look_ids()}
    items = library()
    for item in items:
        item["thumb"] = thumbnail(item)
        item["owner"] = item["id"].split("/", 1)[0]
        item["looks"] = {look_id: {"day": item["id"] in p["day"], "night": item["id"] in p["night"]}
                         for look_id, p in picks.items()}
    return {"look": settings["look"], "items": items, "looks": looks_state(),
            "extraFolder": str(SOURCES["extra"])}


def looks_state():
    result = []
    for look_id in look_ids():
        info = look_info(look_id)
        folder = info["dir"] / "backgrounds"
        pictures = sorted(p for p in folder.iterdir() if p.suffix.lower() in IMAGES) if folder.is_dir() else []
        result.append({"id": look_id, "name": info["name"], "tagline": info["tagline"],
                       "palette": palette("day", look_id), "nightPalette": palette("night", look_id),
                       "thumbs": [thumbnail({"path": str(p), "video": False}) for p in pictures[:4]]})
    return result


# ---------------------------------------------------------------- making looks

def hex_to_rgb(hexa):
    return tuple(int(hexa[i:i + 2], 16) / 255 for i in (1, 3, 5))


def rgb_to_hex(rgb):
    return "#" + "".join(f"{round(max(0, min(1, c)) * 255):02x}" for c in rgb)


def hsv_hex(h, sat, val):
    return rgb_to_hex(colorsys.hsv_to_rgb(h % 1, max(0, min(1, sat)), max(0, min(1, val))))


def mix(a, b, t):
    ra, rb = hex_to_rgb(a), hex_to_rgb(b)
    return rgb_to_hex(tuple(x + (y - x) * t for x, y in zip(ra, rb)))


def luminance(hexa):
    def lin(c):
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (lin(c) for c in hex_to_rgb(hexa))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b):
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def image_palette(path):
    """Suggest a look from a picture: its strongest neon for the accent, a
    second neon well round the colour wheel from it, a near-black ground in
    the picture's own shadow hue, and pale text tinted by the accent."""
    result = run("magick", str(path) + "[0]", "-resize", "200x200", "-colors", "16", "-depth", "8",
                 "-format", "%c", "histogram:info:-")
    if not result or result.returncode != 0:
        sys.exit("Couldn't read that picture.")
    swatches = []
    for line in result.stdout.splitlines():
        m = re.search(r"(\d+):.*?(#[0-9A-Fa-f]{6})", line)
        if m:
            count, hexa = int(m.group(1)), m.group(2).lower()
            h, sat, val = colorsys.rgb_to_hsv(*hex_to_rgb(hexa))
            swatches.append({"hex": hexa, "count": count, "h": h, "s": sat, "v": val})
    if not swatches:
        sys.exit("Couldn't read that picture.")
    total = sum(w["count"] for w in swatches)

    def vivid(w):
        return w["s"] * w["v"] * (0.35 + (w["count"] / total) ** 0.35)
    ranked = sorted(swatches, key=vivid, reverse=True)
    first = ranked[0]
    second = next((w for w in ranked[1:] if min(abs(w["h"] - first["h"]), 1 - abs(w["h"] - first["h"])) > 0.12 and w["s"] > 0.25), None)
    accent = hsv_hex(first["h"], max(first["s"], 0.6), max(first["v"], 0.9))
    cyan = hsv_hex(second["h"], max(second["s"], 0.55), max(second["v"], 0.88)) if second \
        else hsv_hex(first["h"] + 0.5, 0.6, 0.9)
    dark = min(swatches, key=lambda w: w["v"] - (w["count"] / total) * 0.3)
    background = hsv_hex(dark["h"], min(dark["s"], 0.45), 0.085)
    foreground = hsv_hex(first["h"], 0.12, 0.93)
    return {"accent": accent, "cyan": cyan, "background": background, "foreground": foreground,
            "swatches": [w["hex"] for w in sorted(swatches, key=lambda w: w["count"], reverse=True)]}


def derive_palette(seed):
    """A whole Day palette from four key colours (accent, cyan as the second
    neon, background, foreground); any other key given in seed is kept."""
    accent, cyan, bg, fg = seed["accent"], seed["cyan"], seed["background"], seed["foreground"]
    ah, a_s, a_v = colorsys.rgb_to_hsv(*hex_to_rgb(accent))
    # Keep body text readable: lift it until it's 7:1 on the ground.
    while contrast(fg, bg) < 7 and luminance(fg) < 0.95:
        fg = mix(fg, "#ffffff", 0.12)
    sat = max(0.42, min(0.72, a_s * 0.85))
    val = max(0.82, min(0.95, a_v))
    bh, bs, bv = colorsys.rgb_to_hsv(*hex_to_rgb(bg))
    colours = {
        "accent": accent, "cyan": cyan, "background": bg, "foreground": fg,
        "selection": mix(bg, accent, 0.28),
        "muted": mix(fg, bg, 0.55),
        "dark_background": hsv_hex(bh, bs, bv * 0.72),
        "darker_background": hsv_hex(bh, bs, bv * 0.45),
        "lighter_background": hsv_hex(bh, min(1, bs * 1.1 + 0.05), min(1, bv + 0.075)),
        "dark_foreground": mix(fg, bg, 0.35),
        "light_foreground": mix(fg, "#ffffff", 0.35),
        "bright_foreground": mix(fg, "#ffffff", 0.7),
        "red": hsv_hex(0.985, sat, val), "yellow": hsv_hex(0.115, sat * 0.9, val),
        "orange": hsv_hex(0.06, sat, val), "green": hsv_hex(0.42, sat * 0.75, val * 0.92),
        "blue": hsv_hex(0.62, sat, val), "magenta": hsv_hex(0.82, sat, val),
        "brown": hsv_hex(0.07, sat * 0.55, val * 0.62),
    }
    for name in ("red", "yellow", "green", "cyan", "blue", "magenta"):
        h, s_, v = colorsys.rgb_to_hsv(*hex_to_rgb(colours[name]))
        colours["bright_" + name] = hsv_hex(h, s_ * 0.72, min(1, v + 0.1))
    for key, value in seed.items():
        # The foreground keeps its lift: a dim one given here would undo it.
        if key in LOOK_KEYS and key != "foreground" and isinstance(value, str) \
                and re.fullmatch(r"#[0-9a-fA-F]{6}", value):
            colours[key] = value.lower()
    return colours


def look_slug(name):
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:24] or "look"
    return "afterlight" + "-mine" if slug == "afterlight" else slug


def save_look(settings, data):
    """Create or update a look from the Studio: {id?, name, tagline,
    colours: {...}, derive: bool, inspiredBy: picture id?}."""
    name = str(data.get("name") or "").strip()[:40]
    if not name:
        sys.exit("A look needs a name.")
    look_id = data.get("id") or look_slug(name)
    if look_id.startswith("c-"):
        sys.exit("Looks from the catalog stay as their author made them: save a copy under a new name instead.")
    if look_id == "afterlight" or (LOOKS_DIR / look_id / "look.json").is_file():
        sys.exit("The built-in looks are part of Baseline: save a copy under a new name instead.")
    if not re.fullmatch(r"[a-z0-9-]{1,32}", look_id):
        sys.exit("Bad look id.")
    folder = MINE_DIR / look_id
    fresh = not folder.exists()
    if fresh and look_id in look_ids():
        sys.exit("That name is taken.")
    colours = data.get("colours") or {}
    if data.get("derive", True):
        colours = derive_palette(colours)
    missing = [k for k in LOOK_KEYS if k not in colours]
    if missing:
        sys.exit("Missing colours: " + ", ".join(missing))
    meta = read_json(folder / "look.json", {})
    meta.update({"name": name, "tagline": str(data.get("tagline") or "").strip()[:80]})
    if fresh:
        others = [read_json(look_info(i)["dir"] / "look.json", {}).get("order", 0) for i in look_ids()
                  if not look_info(i)["builtin"] and not i.startswith("c-")]
        meta["order"] = max(others, default=500) + 1
    if data.get("inspiredBy"):
        meta["inspiredBy"] = data["inspiredBy"]
    (folder / "backgrounds").mkdir(parents=True, exist_ok=True)
    write_atomic(folder / "look.json", json.dumps(meta, indent=2) + "\n")
    lines = ['mode = "dark"', "", f"# {name}: made in Baseline Studio.", ""]
    lines += [f'{k} = "{colours[k]}"' for k in LOOK_KEYS]
    lines += ["", f'hyprland_active_border = "rgba({colours["accent"][1:]}ee) rgba({colours["cyan"][1:]}ee) 45deg"',
              f'hyprland_inactive_border = "rgba({colours["lighter_background"][1:]}aa)"', ""]
    write_atomic(folder / "colors.toml", "\n".join(lines))
    build_look(look_id)
    install_looks()
    # A look inspired by a picture starts with that picture.
    if fresh and data.get("inspiredBy") in by_id():
        picks = {"day": [data["inspiredBy"]], "night": [data["inspiredBy"]]}
        set_picks(settings, look_id, picks)
        save(settings)
    # Saving the look that's on shows the change straight away.
    if look_id == settings["look"] and current_mode() != "other":
        run("omarchy-theme-set", SLUGS[current_mode()])
        mouse_light(settings)
    looks_backup(f"Look: {name}")
    print(look_id)
    return look_id


def delete_look(settings, look_id):
    if look_id.startswith("c-") and look_id in look_ids():
        return catalog_remove(settings, look_id[2:])
    if look_id not in look_ids() or look_info(look_id)["builtin"]:
        sys.exit("That look can't be deleted.")
    if look_id == settings["look"]:
        set_look(settings, "afterlight")
        settings = load()
    info = look_info(look_id)
    for slug in info["slugs"].values():
        link = THEMES / slug
        if link.is_symlink():
            link.unlink()
    if run("gio", "trash", str(info["dir"])) is None:
        sys.exit("Couldn't move it to the trash.")
    settings.get("lookWallpapers", {}).pop(look_id, None)
    save(settings)
    looks_backup(f"Look removed: {info['name']}")


def look_detail(look_id):
    """Everything the Studio edits for one look."""
    info = look_info(look_id)
    day = read_colors(info["dir"] / "colors.toml")
    meta = read_json(info["dir"] / "look.json", {}) if look_id != "afterlight" else {}
    return {"id": look_id, "name": info["name"], "tagline": info["tagline"],
            "builtin": info["builtin"] or info["shared"], "shared": info["shared"], "author": info["author"],
            "inspiredBy": meta.get("inspiredBy", ""),
            "colours": {k: day[k] for k in LOOK_KEYS if k in day},
            "night": palette("night", look_id), "saver": palette("saver", look_id)}


# ---------------------------------------------------------------- your looks, backed up

def looks_backup(message="Looks: update"):
    """Back up your own looks (in ~/.local/share/baseline/mine, outside the
    repo) by running the command in settings backup.command, if you set one,
    e.g. a dotfiles sync. It runs in the background; the message is passed on
    as BASELINE_BACKUP_REASON."""
    command = (load().get("backup") or {}).get("command", "").strip()
    if not command:
        return False
    subprocess.Popen(["bash", "-c", command], env={**os.environ, "BASELINE_BACKUP_REASON": message},
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    return True


# ---------------------------------------------------------------- where pictures came from

SOURCES_FILE = CONFIG / "omarchy/afterlight/sources.json"
# Sites a shared look's pictures may be downloaded from (direct image links).
PICTURE_HOSTS = {"w.wallhaven.cc", "images.unsplash.com", "upload.wikimedia.org"}
# Original sources that are paid stock: never shared, even as links.
STOCK_HOSTS = ("istockphoto.", "shutterstock.", "gettyimages.", "stock.adobe.", "alamy.", "dreamstime.", "123rf.",
               "depositphotos.")


def wallhaven_resolve(url):
    """A Wallhaven page (wallhaven.cc/w/<id>) to its picture's details."""
    found = re.fullmatch(r"https://(?:www\.)?wallhaven\.cc/w/([a-z0-9]{4,10})/?", url.strip())
    if not found:
        return None
    from urllib.request import Request, urlopen
    try:
        with urlopen(Request(f"https://wallhaven.cc/api/v1/w/{found.group(1)}",
                             headers={"User-Agent": "baseline-looks/1"}), timeout=20) as response:
            data = json.loads(response.read(200_000))["data"]
    except Exception:
        return None
    return {"page": f"https://wallhaven.cc/w/{found.group(1)}", "image": data.get("path", ""),
            "credit": "uploaded to Wallhaven by " + ((data.get("uploader") or {}).get("username") or "unknown"),
            "source": data.get("source") or ""}


def record_source(item_id, info):
    sources = read_json(SOURCES_FILE, {})
    sources[item_id] = {k: str(v)[:300] for k, v in info.items() if k in {"page", "image", "credit", "source"}}
    SOURCES_FILE.parent.mkdir(parents=True, exist_ok=True)
    write_atomic(SOURCES_FILE, json.dumps(sources, indent=2) + "\n")


def picture_sources(look_id):
    """{picture id: source info} for a look's own pictures and the added ones it uses."""
    info = look_info(look_id)
    found = {}
    for entry in read_list(info["dir"] / "pictures.json"):
        if isinstance(entry, dict) and entry.get("file"):
            found[f"{look_id}/{entry['file']}"] = entry
    sources = read_json(SOURCES_FILE, {})
    settings = load()
    picks = get_picks(settings, look_id)
    for item_id in picks["day"] + picks["night"]:
        if item_id in sources:
            found[item_id] = sources[item_id]
    return found


def shareable(entry):
    """(ok, reason) for sharing one picture as a link."""
    from urllib.parse import urlparse
    image, page, source = entry.get("image", ""), entry.get("page", ""), entry.get("source", "")
    if not image or not page:
        return False, "no recorded source"
    host = urlparse(image).hostname or ""
    if not image.startswith("https://") or host not in PICTURE_HOSTS:
        return False, f"{host or 'that site'} isn't a site shared looks download from"
    if any(stock in (urlparse(source).hostname or "") for stock in STOCK_HOSTS):
        return False, "its original is a paid stock photo"
    if not re.search(r"\.(jpe?g|png|webp)$", urlparse(image).path, flags=re.I):
        return False, "not a jpg, png or webp"
    return True, ""


# ---------------------------------------------------------------- shared looks: the public catalog

CATALOG_REPO = "mortalfish-studio/baseline-looks"
CATALOG_URL = f"https://github.com/{CATALOG_REPO}"
CATALOG_CACHE = HOME / ".cache/baseline/catalog"
COMMUNITY_DIR = HOME / ".local/share/baseline/looks"
CATALOG_FORMAT = 1
SHARED_PREFIX = "c-"     # a look added from the catalog is c-<its id>
MAX_PICTURES = 8
PICTURE_BYTES = 25 * 1024 * 1024


def clean_text(value, limit):
    """Plain, single-line text: no control characters, no markup brackets."""
    text = re.sub(r"[\x00-\x1f\x7f<>]", "", str(value or "")).strip()
    return text[:limit]


def parse_palette(text):
    """A shared colors.toml, strictly: only known colour keys with #rrggbb values."""
    colours, mode = {}, "dark"
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        found = re.fullmatch(r'([a-z_]+)\s*=\s*"([^"]*)"', line)
        if not found:
            raise ValueError(f"unexpected line in colors.toml: {line[:40]}")
        key, value = found.groups()
        if key == "mode":
            if value not in {"dark", "light"}:
                raise ValueError("mode must be dark or light")
            mode = value
        elif key in LOOK_KEYS:
            if not re.fullmatch(r"#[0-9a-fA-F]{6}", value):
                raise ValueError(f"{key} isn't a #rrggbb colour")
            colours[key] = value.lower()
        elif key.startswith("hyprland_"):
            continue    # generated locally from the palette instead
        else:
            raise ValueError(f"unknown key in colors.toml: {key}")
    missing = [k for k in LOOK_KEYS if k not in colours]
    if missing:
        raise ValueError("colors.toml is missing " + ", ".join(missing))
    return colours, mode


def validate_shared(folder):
    """A catalog look, checked as data: (meta, colours, pictures). Raises ValueError."""
    def small(path, limit=65536):
        if not path.is_file() or path.is_symlink() or path.stat().st_size > limit:
            raise ValueError(f"{path.name} missing or too large")
        return path.read_text(errors="strict")
    extra = sorted(p.name for p in folder.iterdir() if p.name not in {"look.json", "colors.toml", "pictures.json"})
    if extra:
        raise ValueError("unexpected files: " + ", ".join(extra[:5]))
    raw = json.loads(small(folder / "look.json"))
    if not isinstance(raw, dict) or raw.get("format") != CATALOG_FORMAT:
        raise ValueError("look.json isn't format 1")
    look_id = str(raw.get("id", ""))
    if look_id != folder.name or not re.fullmatch(r"[a-z0-9-]{1,32}", look_id):
        raise ValueError("look.json id doesn't match its folder")
    meta = {"format": CATALOG_FORMAT, "id": look_id, "name": clean_text(raw.get("name"), 40),
            "tagline": clean_text(raw.get("tagline"), 120), "author": clean_text(raw.get("author"), 40),
            "version": raw.get("version")}
    if not meta["name"] or not isinstance(meta["version"], int) or not 1 <= meta["version"] <= 9999:
        raise ValueError("look.json needs a name and a version number")
    colours, mode = parse_palette(small(folder / "colors.toml"))
    pictures = []
    if (folder / "pictures.json").exists():
        listed = json.loads(small(folder / "pictures.json"))
        if not isinstance(listed, list) or len(listed) > MAX_PICTURES:
            raise ValueError(f"pictures.json must list at most {MAX_PICTURES} pictures")
        for entry in listed:
            if not isinstance(entry, dict):
                raise ValueError("pictures.json entries must be objects")
            item = {"title": clean_text(entry.get("title"), 60), "page": clean_text(entry.get("page"), 300),
                    "image": clean_text(entry.get("image"), 300), "credit": clean_text(entry.get("credit"), 120),
                    "source": clean_text(entry.get("source"), 300)}
            ok, reason = shareable(item)
            if not ok:
                raise ValueError(f"picture {item['title'] or item['page']}: {reason}")
            if not item["page"].startswith("https://") or (item["source"] and not item["source"].startswith("https://")):
                raise ValueError("picture links must be https")
            pictures.append(item)
    return meta, colours, pictures, mode


def catalog_refresh(force=False):
    """A local copy of the public catalog (git, read as data only)."""
    marker = CATALOG_CACHE / ".git/FETCH_HEAD"
    fresh = marker.exists() and time.time() - marker.stat().st_mtime < 600
    if (CATALOG_CACHE / ".git").is_dir():
        if force or not fresh:
            run("git", "-C", str(CATALOG_CACHE), "pull", "-q", "--ff-only")
            marker.touch(exist_ok=True) if marker.parent.exists() else None
    else:
        CATALOG_CACHE.parent.mkdir(parents=True, exist_ok=True)
        result = run("git", "clone", "-q", "--depth", "1", CATALOG_URL + ".git", str(CATALOG_CACHE))
        if not result or result.returncode:
            return False
    return (CATALOG_CACHE / "looks").is_dir()


def catalog_installed(settings):
    return settings.setdefault("catalog", {}).setdefault("installed", {})


def catalog_list(settings, force=False):
    reachable = catalog_refresh(force)
    installed = catalog_installed(settings)
    looks = []
    for folder in sorted((CATALOG_CACHE / "looks").iterdir()) if reachable else []:
        if not folder.is_dir():
            continue
        try:
            meta, colours, pictures, mode = validate_shared(folder)
        except (ValueError, OSError, UnicodeDecodeError) as error:
            looks.append({"id": folder.name, "problem": str(error)[:160]})
            continue
        have = installed.get(meta["id"])
        looks.append({**meta, "colours": {k: colours[k] for k in ("background", "foreground", "accent", "cyan",
                                                                   "magenta", "blue", "lighter_background")},
                      "pictures": [{"title": p["title"], "credit": p["credit"], "page": p["page"]} for p in pictures],
                      "installed": bool(have), "installedVersion": have["version"] if have else None,
                      "update": bool(have) and have["version"] < meta["version"],
                      "lookId": SHARED_PREFIX + meta["id"]})
    return {"reachable": reachable, "url": CATALOG_URL, "looks": looks}


def fetch_picture(url, target):
    """Download one picture from an allowed site: https only, no redirects,
    size-capped, and kept only if it really is an image."""
    staging = Path(tempfile.mkdtemp(prefix="baseline-"))
    try:
        temporary = staging / "picture"
        result = run("curl", "--fail", "--silent", "--proto", "=https", "--max-time", "90",
                     "--max-filesize", str(PICTURE_BYTES), "-A", "baseline-looks/1", "-o", str(temporary), url)
        if not result or result.returncode or not temporary.is_file():
            return False
        if out("file", "--brief", "--mime-type", str(temporary)) not in {"image/jpeg", "image/png", "image/webp"}:
            return False
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(temporary), target)
        return True
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def catalog_add(settings, catalog_id, with_pictures=True):
    """Add (or update) a look from the catalog. Its palette is re-written
    here and its window files generated here: nothing from the catalog runs."""
    if not catalog_refresh():
        sys.exit("The catalog can't be reached.")
    folder = CATALOG_CACHE / "looks" / catalog_id
    if not re.fullmatch(r"[a-z0-9-]{1,32}", catalog_id) or not folder.is_dir():
        sys.exit("No such look in the catalog.")
    try:
        meta, colours, pictures, mode = validate_shared(folder)
    except (ValueError, OSError, UnicodeDecodeError) as error:
        sys.exit(f"That look didn't pass the checks: {error}")
    look_id = SHARED_PREFIX + catalog_id
    dest = COMMUNITY_DIR / catalog_id
    had = look_id in look_ids()
    (dest / "backgrounds").mkdir(parents=True, exist_ok=True)
    order = 1000 + len([i for i in look_ids() if i.startswith(SHARED_PREFIX)])
    old = read_json(dest / "look.json", {})
    write_atomic(dest / "look.json", json.dumps({"name": meta["name"], "tagline": meta["tagline"],
                                                 "author": meta["author"], "order": old.get("order", order),
                                                 "catalog": {"id": catalog_id, "version": meta["version"]}},
                                                indent=2) + "\n")
    lines = [f'mode = "{mode}"', "", f"# {meta['name']}: from the Baseline looks catalog.", ""]
    lines += [f'{k} = "{colours[k]}"' for k in LOOK_KEYS]
    lines += ["", f'hyprland_active_border = "rgba({colours["accent"][1:]}ee) rgba({colours["cyan"][1:]}ee) 45deg"',
              f'hyprland_inactive_border = "rgba({colours["lighter_background"][1:]}aa)"', ""]
    write_atomic(dest / "colors.toml", "\n".join(lines))
    got = []
    if with_pictures:
        entries = []
        for n, picture in enumerate(pictures, 1):
            name = f"{n}-{look_slug(picture['title'] or 'picture')}{Path(picture['image']).suffix.lower()}"
            if (dest / "backgrounds" / name).is_file() or fetch_picture(picture["image"], dest / "backgrounds" / name):
                got.append(name)
                entries.append({"file": name, **picture})
        write_atomic(dest / "pictures.json", json.dumps(entries, indent=2) + "\n")
    build_look(look_id)
    install_looks()
    catalog_installed(settings)[catalog_id] = {"version": meta["version"], "pictures": bool(with_pictures)}
    if not had or not get_picks(settings, look_id)["day"]:
        ids = [f"{look_id}/{n}" for n in got]
        set_picks(settings, look_id, {"day": ids, "night": list(ids)})
    save(settings)
    print(json.dumps({"lookId": look_id, "pictures": len(got), "of": len(pictures) if with_pictures else 0}))
    return look_id


def catalog_remove(settings, catalog_id):
    look_id = SHARED_PREFIX + catalog_id
    if look_id == settings["look"]:
        set_look(settings, "afterlight")
        settings = load()
    info = look_info(look_id)
    for slug in info["slugs"].values():
        link = THEMES / slug
        if link.is_symlink():
            link.unlink()
    if info["dir"].is_dir() and info["dir"].is_relative_to(COMMUNITY_DIR):
        shutil.rmtree(info["dir"])
    catalog_installed(settings).pop(catalog_id, None)
    settings.get("lookWallpapers", {}).pop(look_id, None)
    save(settings)


def share_preview(settings, look_id, author=""):
    """Exactly what Share would publish for a look: nothing leaves the machine."""
    if look_id not in look_ids() or look_id.startswith(SHARED_PREFIX):
        sys.exit("Only your own looks (and the built-in ones) can be shared.")
    info = look_info(look_id)
    day = read_colors(info["dir"] / "colors.toml")
    catalog_id = "afterlight" if look_id == "afterlight" else look_slug(info["name"])
    published = None
    if catalog_refresh():
        try:
            published = validate_shared(CATALOG_CACHE / "looks" / catalog_id)[0]
        except (ValueError, OSError, UnicodeDecodeError):
            published = None
    pictures = []
    for item_id, entry in picture_sources(look_id).items():
        item = {"id": item_id, "title": clean_text(Path(item_id).stem.split("-", 1)[-1].replace("-", " "), 60),
                "page": entry.get("page", ""), "image": entry.get("image", ""), "credit": entry.get("credit", ""),
                "source": entry.get("source", "")}
        item["ok"], item["reason"] = shareable(item)
        pictures.append(item)
    unknown = [p for p in by_id() if p.startswith(f"{look_id}/") and p not in picture_sources(look_id)]
    return {"lookId": look_id, "id": catalog_id, "name": info["name"], "tagline": info["tagline"],
            "author": clean_text(author or settings.get("catalog", {}).get("author", ""), 40),
            "version": (published["version"] + 1) if published else 1, "update": bool(published),
            "colours": {k: day[k] for k in LOOK_KEYS if k in day},
            "pictures": pictures, "withoutSource": len(unknown), "catalog": CATALOG_URL}


def share_look(settings, look_id, author, include):
    """Open a pull request adding (or updating) the look in the catalog.
    Commits carry your GitHub no-reply address, never your own email."""
    preview = share_preview(settings, look_id, author)
    author = preview["author"]
    if not re.fullmatch(r"[A-Za-z0-9 _.-]{2,40}", author or ""):
        sys.exit("Pick an author name (letters, numbers, spaces, . _ -).")
    settings.setdefault("catalog", {})["author"] = author
    save(settings)
    login = out("gh", "api", "user", "-q", ".login").strip()
    user_id = out("gh", "api", "user", "-q", ".id").strip()
    if not login:
        sys.exit("Sign in to GitHub first: gh auth login")
    pictures = [{k: p[k] for k in ("title", "page", "image", "credit", "source")}
                for p in preview["pictures"] if p["ok"] and p["id"] in include][:MAX_PICTURES]
    package = {"look.json": json.dumps({"format": CATALOG_FORMAT, "id": preview["id"], "name": preview["name"],
                                        "tagline": preview["tagline"], "author": author,
                                        "version": preview["version"]}, indent=2) + "\n",
               "colors.toml": "\n".join(['mode = "dark"', ""] + [f'{k} = "{v}"' for k, v in preview["colours"].items()]) + "\n"}
    if pictures:
        package["pictures.json"] = json.dumps(pictures, indent=2) + "\n"
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp) / "catalog"
        # Check the package passes the same checks everyone's install does.
        check = Path(tmp) / "check" / preview["id"]
        check.mkdir(parents=True)
        for name, text in package.items():
            (check / name).write_text(text)
        validate_shared(check)
        if run("gh", "repo", "clone", CATALOG_REPO, str(work), "--", "-q", "--depth", "1").returncode:
            sys.exit("Couldn't fetch the catalog.")
        can_push = out("gh", "api", f"repos/{CATALOG_REPO}", "-q", ".permissions.push").strip() == "true"
        remote = "origin"
        if not can_push:
            run("gh", "repo", "fork", CATALOG_REPO, "--clone=false")
            run("git", "-C", str(work), "remote", "add", "fork", f"https://github.com/{login}/{CATALOG_REPO.split('/')[1]}.git")
            remote = "fork"
        branch = f"look/{preview['id']}-v{preview['version']}"
        run("git", "-C", str(work), "checkout", "-q", "-b", branch)
        target = work / "looks" / preview["id"]
        if target.exists():
            shutil.rmtree(target)
        target.mkdir(parents=True)
        for name, text in package.items():
            (target / name).write_text(text)
        run("git", "-C", str(work), "add", "-A")
        email = f"{user_id}+{login}@users.noreply.github.com"
        verb = "Update" if preview["update"] else "Add"
        run("git", "-C", str(work), "-c", f"user.name={author}", "-c", f"user.email={email}",
            "commit", "-q", "-m", f"{verb} look: {preview['name']} (v{preview['version']})")
        pushed = run("git", "-C", str(work), "push", "-q", remote, branch)
        if not pushed or pushed.returncode:
            sys.exit("Couldn't push: " + ((pushed.stderr or "").strip()[:200] if pushed else ""))
        body = (f"**{preview['name']}**: {preview['tagline']}\n\nBy {author}. "
                f"{len(pictures)} picture link(s), palette only otherwise.\n\n"
                "- [x] Palette made by the author\n- [x] Pictures are links to their original pages, with credit\n"
                "- [x] No stock photos, no personal details\n\nOpened from Baseline Studio.")
        head = branch if can_push else f"{login}:{branch}"
        result = run("gh", "pr", "create", "--repo", CATALOG_REPO, "--head", head, "--base", "main",
                     "--title", f"{verb} look: {preview['name']}", "--body", body)
    url = (result.stdout or "").strip().splitlines()[-1] if result and result.returncode == 0 else ""
    if not url:
        sys.exit("The pull request didn't open: " + ((result.stderr or "").strip()[:200] if result else ""))
    print(json.dumps({"url": url}))
    return url


# ---------------------------------------------------------------- updates to Baseline itself

OMARELAY_POINTER = HOME / ".local/share/omarelay/source-checkout"


def omarelay_dir():
    try:
        path = Path(OMARELAY_POINTER.read_text().strip())
        return path if (path / "install.py").is_file() else None
    except OSError:
        return None


def updates_state(fetch=False):
    """How far each checkout is behind GitHub. Fetches at most every 6 hours."""
    repos = {"baseline": REPO, "omarelay": omarelay_dir()}
    found = {}
    for name, path in repos.items():
        if not path or not (path / ".git").exists():
            continue
        marker = path / ".git/FETCH_HEAD"
        if fetch and (not marker.exists() or time.time() - marker.stat().st_mtime > 6 * 3600):
            run("timeout", "20", "git", "-C", str(path), "fetch", "-q")
        behind = out("git", "-C", str(path), "rev-list", "--count", "HEAD..@{u}").strip()
        found[name] = int(behind) if behind.isdigit() else 0
    return {"behind": found, "total": sum(found.values())}


def update_all(settings):
    """Pull Baseline and OmaRelay, reinstall OmaRelay, repair, restart the shell."""
    lines = []
    for name, path in (("Baseline", REPO), ("OmaRelay", omarelay_dir())):
        if not path:
            continue
        result = run("git", "-C", str(path), "pull", "-q", "--ff-only")
        lines.append(f"{name}: " + ("up to date" if result and result.returncode == 0
                                    else "has its own changes, not updated"))
    if omarelay_dir():
        run("python3", str(omarelay_dir() / "install.py"))
    result = health_run(load(), fix=True)
    subprocess.Popen(["omarchy", "restart", "shell"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)
    print("\n".join(lines + [f"{len(result['checks']) - result['failing']} of {len(result['checks'])} parts in place"]))


# ---------------------------------------------------------------- T3 Code

T3_MARK_START, T3_MARK_END = "/* afterlight neon */", "/* afterlight neon end */"


def t3_neon(theme):
    """After Omarchy writes T3 Code's "omarchy" theme from the palette, add a
    neon layer in an Afterlight look's colours (marked, so it's replaced, not
    stacked): an accent-to-cyan rule under the chat header, a glow round the
    composer while typing, accent edges on your messages and the selected
    thread. Other themes get the plain Omarchy theme back."""
    target = HOME / ".t3/userdata/themes/omarchy.json"
    if not target.is_file():
        return
    data = json.loads(target.read_text())
    css = re.sub(re.escape(T3_MARK_START) + r".*?" + re.escape(T3_MARK_END) + r"\n?", "", data.get("css", ""), flags=re.S)

    def rgba(hexa, alpha):
        r, g, b = (int(hexa[i:i + 2], 16) for i in (1, 3, 5))
        return f"rgba({r}, {g}, {b}, {alpha})"
    if theme.lower().startswith("afterlight"):
        colours = read_colors(STATE_HOME / "omarchy/current/theme/colors.toml")
        accent, cyan = colours.get("accent"), colours.get("cyan")
        if accent and cyan:
            css += f"""{T3_MARK_START}
[data-chat-header] {{ border-bottom: 1px solid transparent !important;
  border-image: linear-gradient(90deg, {rgba(accent, 0.75)}, {rgba(cyan, 0.15)}) 1 !important; }}
[data-slot="composer-host"] {{ border-color: {rgba(accent, 0.35)} !important;
  transition: box-shadow 180ms ease-out, border-color 180ms ease-out; }}
[data-slot="composer-host"]:focus-within {{ border-color: {rgba(accent, 0.8)} !important;
  box-shadow: 0 0 0 1px {rgba(accent, 0.35)}, 0 0 22px {rgba(accent, 0.18)}, 0 0 48px {rgba(cyan, 0.08)} !important; }}
[data-user-message-bubble] {{ box-shadow: inset 2px 0 0 {rgba(accent, 0.85)} !important; }}
[data-thread-item][data-active="true"], [data-thread-item][aria-current="page"] {{ box-shadow: inset 2px 0 0 {accent} !important; }}
[data-slot="scroll-area-thumb"], ::-webkit-scrollbar-thumb {{ background: {rgba(accent, 0.35)} !important; }}
{T3_MARK_END}
"""
    if css != data.get("css", ""):
        data["css"] = css
        write_atomic(target, json.dumps(data, indent=2) + "\n")


# ---------------------------------------------------------------- terminal prompt

PROMPT_MARK_START, PROMPT_MARK_END = "# baseline palette", "# baseline palette end"


def prompt_palette():
    """Point starship's prompt at the current theme: the folder and the prompt
    mark in its accent, git in its highlight, a failed command in its red.
    Starship reads its config at every prompt, so open terminals follow at once."""
    target = CONFIG / "starship.toml"
    path = STATE_HOME / "omarchy/current/theme/colors.toml"
    if not target.is_file() or not path.is_file():
        return
    colours = read_colors(path)
    text = re.sub(r"\n*" + re.escape(PROMPT_MARK_START) + r".*?" + re.escape(PROMPT_MARK_END) + r"\n?", "\n", target.read_text(), flags=re.S)
    if re.search(r'^palette\s*=', text, flags=re.M):
        text = re.sub(r'^palette\s*=.*$', 'palette = "baseline"', text, count=1, flags=re.M)
    else:
        text = 'palette = "baseline"\n' + text
    block = [PROMPT_MARK_START, "[palettes.baseline]"]
    for name, key in (("accent", "accent"), ("highlight", "cyan"), ("alert", "red"), ("dim", "muted")):
        block.append(f'{name} = "{colours.get(key, "#ffffff")}"')
    text = text.rstrip("\n") + "\n\n" + "\n".join(block) + "\n" + PROMPT_MARK_END + "\n"
    if text != target.read_text():
        write_atomic(target, text)


# ---------------------------------------------------------------- state for the panel

def palette(mode, look_id=None):
    """The colours a mode is drawn in, read from its colors.toml."""
    base = look_info(look_id)["dir"] if look_id else LOOK_DIR
    folder = base / MODE_FOLDERS[mode] if MODE_FOLDERS[mode] else base
    colours = {}
    try:
        for line in (folder / "colors.toml").read_text().splitlines():
            key, _, value = line.partition("=")
            value = value.strip().strip('"')
            if key.strip() in {"background", "foreground", "accent", "cyan", "red", "lighter_background", "muted",
                                  "magenta", "blue", "selection"} \
                    and value.startswith("#") and len(value) == 7:
                colours[key.strip()] = value
    except OSError:
        pass
    return colours


def panel_state(settings):
    # The panel shows this look's pictures: its own, ones you added, and
    # any it has picked from other looks.
    chosen = set(settings["wallpapers"]["day"]) | set(settings["wallpapers"]["night"])
    items = [i for i in library() if i["id"].split("/", 1)[0] in {settings["look"], "extra"} or i["id"] in chosen]
    for item in items:
        item["thumb"] = thumbnail(item)
        item["day"] = item["id"] in settings["wallpapers"]["day"]
        item["night"] = item["id"] in settings["wallpapers"]["night"]
    now = current_background()
    current_id = ""
    for item in items:
        if item["path"] == now or (item["night"] and str(NIGHT_DIR / night_name(item["id"])) == now):
            current_id = item["id"]
    return {
        "mode": current_mode(),
        "period": period_now(settings),
        "onBattery": on_battery(),
        "saverManual": bool(load_state().get("saverManual")),
        "settings": settings,
        "wallpapers": items,
        "currentWallpaper": current_id,
        "extraFolder": str(SOURCES["extra"]),
        "bar": out("omarchy-bar", "background") or "opaque",
        "recent": recent_files(),
        "palettes": {mode: palette(mode) for mode in SLUGS},
        "look": settings["look"],
        "looks": looks_state(),
        "beatportGenres": [{"name": g["name"], "path": g["path"]} for g in BEATPORT_GENRES],
    }


# ---------------------------------------------------------------- setting changes

def set_path(settings, dotted, value):
    keys = dotted.split(".")
    node = settings
    defaults = DEFAULTS
    for key in keys[:-1]:
        if key not in node or not isinstance(node[key], dict):
            sys.exit(f"Unknown setting: {dotted}")
        node, defaults = node[key], defaults.get(key, {})
    leaf = keys[-1]
    if leaf not in defaults:
        sys.exit(f"Unknown setting: {dotted}")
    expected = defaults[leaf]
    if isinstance(expected, bool):
        if not isinstance(value, bool):
            sys.exit(f"{dotted} takes true or false")
    elif isinstance(expected, (int, float)):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            sys.exit(f"{dotted} takes a number")
        low, high = LIMITS.get(leaf, (value, value))
        value = max(low, min(high, value))
    elif isinstance(expected, str):
        if not isinstance(value, str):
            sys.exit(f"{dotted} takes text")
        if leaf in {"day", "night"} and keys[0] == "schedule":
            try:
                hours, mins = value.split(":")
                value = f"{int(hours) % 24:02d}:{int(mins) % 60:02d}"
            except ValueError:
                sys.exit(f"{dotted} takes a time like 07:00")
        if keys == ["music", "service"] and value not in {"ytmusic", "applemusic"}:
            sys.exit("music.service is ytmusic or applemusic")
        if keys == ["look"]:
            sys.exit("Change the look with: afterlight look set <id>")
        if keys[0] == "ui" and value not in {"system", "player", "status", "wallpapers", "theme", "setup"}:
            sys.exit("ui.tab takes system, player, status, wallpapers, theme or setup")
        if keys[0] == "mouse" and leaf in MOUSE_ZONES:
            if value not in MOUSE_COLOURS:
                sys.exit(f"{dotted} takes one of: {', '.join(MOUSE_COLOURS)}")
        elif keys[0] == "mouse":
            if value not in MOUSE_ACTIONS:
                sys.exit(f"{dotted} takes one of: {', '.join(MOUSE_ACTIONS)}")
            if leaf in TILTS and MOUSE_ACTIONS[value][1]:
                sys.exit(f"{dotted} is a tilt: it takes a tap action, not a hold")
        if leaf == "wallpaper" and value not in {"black", "night"}:
            sys.exit("tweaks.saver.wallpaper takes black or night")
    node[leaf] = value
    return keys


def apply_change(settings, keys):
    group = keys[0]
    if group == "tweaks":
        if write_tweaks(settings):
            reload_hyprland()
        leaf = keys[-1]
        mode = current_mode()
        if leaf in {"wallpaperBrightness", "wallpaper"}:
            sync_wallpapers(settings)
            if mode in {"night", "saver"}:
                wallpaper_next(settings, shuffle=True)
        elif mode == "saver" and keys[1] == "saver":
            enter_saver(settings)
        elif mode == "night" and keys[1] == "night" and leaf == "warmth":
            apply_warmth(settings, "night")
    elif group == "mouse":
        if keys[-1] == "lighting" or keys[-1] in MOUSE_ZONES or keys[-1] == "strength" \
                or keys[-1].startswith("brightness"):
            mouse_light(settings)
        elif write_mouse(settings):
            run("hyprctl", "reload")
    elif group == "schedule":
        write_timer(settings)
        run("systemctl", "--user", "enable" if settings["schedule"]["auto"] else "disable",
            "--now", "afterlight-mode.timer")


def toggle_wallpaper(settings, item_id, period):
    if period not in {"day", "night"}:
        sys.exit("toggle takes day or night")
    if item_id not in by_id():
        sys.exit(f"Unknown wallpaper: {item_id}")
    chosen = settings["wallpapers"][period]
    if item_id in chosen:
        chosen.remove(item_id)
    else:
        chosen.append(item_id)
    save(settings)
    if period == "night":
        sync_wallpapers(settings)


# ---------------------------------------------------------------- audio

def audio_outputs():
    """Every playback device, which one is default, and whether its jack or
    link reports something connected."""
    try:
        sinks = json.loads(subprocess.run(["pactl", "-f", "json", "list", "sinks"], capture_output=True,
                                          text=True, timeout=4, check=True).stdout)
        default = subprocess.run(["pactl", "get-default-sink"], capture_output=True, text=True,
                                 timeout=4).stdout.strip()
    except (OSError, ValueError, subprocess.SubprocessError):
        return {"outputs": [], "default": None}
    outputs = []
    for sink in sinks:
        props = sink.get("properties", {})
        if props.get("node.virtual") == "true" or sink["name"].endswith(".monitor"):
            continue
        ports = sink.get("ports", [])
        active = next((port for port in ports if port.get("name") == sink.get("active_port")), ports[0] if ports else {})
        text = " ".join([sink["name"], sink.get("description", ""), props.get("device.icon_name", ""),
                         active.get("type", ""), active.get("name", "")]).lower()
        bus = props.get("device.bus", "")
        kind = ("bluetooth" if bus == "bluetooth" else "headphones" if "headphone" in text or "headset" in text
                else "speaker" if "speaker" in text else "usb" if bus == "usb" else "hdmi" if "hdmi" in text
                else "other")
        label = re.sub(r"^Built-in Audio\s+", "", sink.get("description", sink["name"]))
        label = re.sub(r"\s+playback$", "", label, flags=re.I) or sink["name"]
        volume = None
        try:
            volume = round(int(next(iter(sink["volume"].values()))["value_percent"].rstrip("%")))
        except (KeyError, StopIteration, ValueError, AttributeError):
            pass
        outputs.append({
            "name": sink["name"], "label": label, "kind": kind,
            "connected": active.get("availability") != "not available",
            "default": sink["name"] == default, "volume": volume, "muted": bool(sink.get("mute")),
        })
    order = {"speaker": 0, "headphones": 1, "bluetooth": 2, "usb": 3, "hdmi": 4, "other": 5}
    outputs.sort(key=lambda o: order.get(o["kind"], 9))
    return {"outputs": outputs, "default": default}


AUDIO_PIN = STATE.parent / "audio-pin"


def audio_use(name, pin=True):
    """Play through output name (and move what's playing there). With pin,
    it's where you chose: while the Deck is open, plugging something in
    (headphones the system switches to) doesn't move the music."""
    known = {o["name"] for o in audio_outputs()["outputs"]}
    if name not in known:
        sys.exit("That output isn't there any more.")
    if pin:
        write_atomic(AUDIO_PIN, name + "\n")
    run("pactl", "set-default-sink", name)
    # Move whatever is already playing, so the switch is heard straight away.
    try:
        inputs = json.loads(subprocess.run(["pactl", "-f", "json", "list", "sink-inputs"], capture_output=True,
                                           text=True, timeout=4, check=True).stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        inputs = []
    for stream in inputs:
        subprocess.run(["pactl", "move-sink-input", str(stream["index"]), name], capture_output=True, timeout=4)
    where_toast()


def where_toast():
    """After switching where sound goes: "Playing on Headphones", with the
    laptop's song and cover, in the bar's music popup. Quiet when nothing plays."""
    track = laptop_track()
    if not track or not track["playing"]:
        return
    output = next((o for o in audio_outputs()["outputs"] if o["default"]), None)
    if output:
        toast(f"Playing on {output['label']}", f"{track['title']} · {track['artist']}", art=track["art"],
              glyph="󰓃")


# ---------------------------------------------------------------- Sonos, on the home network

# Sonos speakers answer on the local network (UPnP, port 1400): rooms, group
# volume, mute, play/pause/skip and what's playing, in a fraction of a second,
# with no account and no internet. Picking Sonos in the Player tab makes the
# volume slider, mute and the volume keys drive the chosen room; the laptop's
# own sound stays where it is. Needs "UPnP" left on in the Sonos app
# (Account > Privacy & Security). Playing something by name goes through the
# Grok agent instead (OmaRelay: "play ... on Sonos").
SONOS_CACHE = STATE.parent / "sonos.json"
SONOS_TARGET = STATE.parent / "sonos-target"      # present while Sonos has the volume keys
SONOS_ART = HOME / ".cache/afterlight/sonos-art"
SONOS_PORT = 1400
SONOS_STEP = 5
_UPNP = {
    "AVTransport": "/MediaRenderer/AVTransport/Control",
    "RenderingControl": "/MediaRenderer/RenderingControl/Control",
    "GroupRenderingControl": "/MediaRenderer/GroupRenderingControl/Control",
    "ZoneGroupTopology": "/ZoneGroupTopology/Control",
    "ContentDirectory": "/MediaServer/ContentDirectory/Control",
}
SONOS_SERVICE = "Apple Music"      # the service Grok's Sonos tools play laptop music from
SONOS_GROK_TIMEOUT = 150


def sonos_private(ip):
    """Only ever talk to addresses on the local network."""
    import ipaddress
    try:
        address = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return address.is_private and not address.is_loopback


def sonos_call(ip, service, action, args=None, timeout=2.5):
    """One UPnP action on one speaker; the reply's fields as a dict, or None."""
    if action in {"BecomeCoordinatorOfStandaloneGroup", "SetAVTransportURI"}:
        SONOS_ROOMS_HELD.clear()        # the groups may be about to change: asked afresh next time
    import urllib.request
    import xml.etree.ElementTree as ET
    from xml.sax.saxutils import escape
    if not sonos_private(ip):
        return None
    body = "".join(f"<{k}>{escape(str(v))}</{k}>" for k, v in (args or {}).items())
    urn = f"urn:schemas-upnp-org:service:{service}:1"
    envelope = ('<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
                's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>'
                f'<u:{action} xmlns:u="{urn}">{body}</u:{action}></s:Body></s:Envelope>')
    request = urllib.request.Request(f"http://{ip}:{SONOS_PORT}{_UPNP[service]}", data=envelope.encode(),
                                     headers={"Content-Type": 'text/xml; charset="utf-8"',
                                              "SOAPACTION": f'"{urn}#{action}"'})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as reply:
            root = ET.fromstring(reply.read(512 * 1024))
    except (OSError, ET.ParseError, ValueError):
        return None
    response = next((el for el in root.iter() if el.tag.endswith(f"{action}Response")), None)
    return {child.tag.split("}")[-1]: (child.text or "") for child in response} if response is not None else None


def sonos_discover(timeout=4):
    """Speakers' addresses, from the system's own discovery service (Avahi,
    mDNS), which a firewall leaves alone. Sonos announce _sonos._tcp."""
    out = quiet_out("avahi-browse", "-rtp", "_sonos._tcp", timeout=timeout)
    found = {line.split(";")[7] for line in out.splitlines()
             if line.startswith("=") and len(line.split(";")) > 8 and line.split(";")[2] == "IPv4"}
    return sorted(ip for ip in found if sonos_private(ip))


def sonos_room_name(name):
    """'Kitchen - Sonos' reads as 'Kitchen'; extra spaces go."""
    name = re.sub(r"\s+-\s+Sonos$", "", re.sub(r"\s+", " ", str(name or "")).strip())
    return clean_text(name, 40) or "Sonos"


def sonos_parse_groups(xml_text):
    """Rooms from a GetZoneGroupState reply: one per group, named by its
    visible members, led by its coordinator."""
    import html as htmlmod
    import xml.etree.ElementTree as ET
    try:
        root = ET.fromstring(htmlmod.unescape(xml_text) if xml_text.lstrip().startswith("&lt;") else xml_text)
    except ET.ParseError:
        return []
    rooms = []
    for group in root.iter("ZoneGroup"):
        members = [m for m in group.findall("ZoneGroupMember") if m.get("Invisible") != "1"]
        coordinator = next((m for m in group.findall("ZoneGroupMember") if m.get("UUID") == group.get("Coordinator")), None)
        if coordinator is None or not members:
            continue
        ip = re.sub(r"^https?://([^:/]+).*$", r"\1", coordinator.get("Location", ""))
        if not sonos_private(ip):
            continue
        names = list(dict.fromkeys(sonos_room_name(m.get("ZoneName")) for m in members))
        # Each speaker of the group on its own too (rooms join and leave groups).
        speakers = []
        for m in members:
            at = re.sub(r"^https?://([^:/]+).*$", r"\1", m.get("Location", ""))
            if sonos_private(at) and re.fullmatch(r"RINCON_[0-9A-Fa-f]{12}\d{5}", m.get("UUID", "")):
                speakers.append({"id": m.get("UUID"), "name": sonos_room_name(m.get("ZoneName")), "ip": at})
        rooms.append({"id": group.get("Coordinator"), "name": " + ".join(names), "ip": ip,
                      "members": names, "speakers": speakers})
    rooms.sort(key=lambda r: r["name"].lower())
    return rooms


SONOS_ROOMS_KEEP = 2.0         # seconds the rooms heard are kept, within one run
SONOS_ROOMS_HELD = {}


def sonos_rooms(refresh=False):
    """The rooms right now, from any speaker we know (found again when none answer)."""
    # Asked many times a second by the Deck's watcher, and a speaker that's slow
    # to answer made each asking take seconds (the watcher then looked at a
    # room every ten seconds, not every two): what was heard is kept for a
    # couple of seconds, and the speaker that answered is asked first next time.
    held = SONOS_ROOMS_HELD
    if not refresh and held.get("by") is sonos_call and time.time() - held.get("at", 0) < SONOS_ROOMS_KEEP:
        return held["rooms"]
    cache = read_json(SONOS_CACHE, {})
    known = [ip for ip in cache.get("speakers", []) if sonos_private(ip)]
    if held.get("ip") in known:
        known = [held["ip"]] + [ip for ip in known if ip != held["ip"]]
    tries = [lambda: known, sonos_discover] if known and not refresh else [sonos_discover]
    for find in tries:      # the search only runs if no known speaker answers
        ips = find()
        for ip in ips[:6]:
            reply = sonos_call(ip, "ZoneGroupTopology", "GetZoneGroupState")
            rooms = sonos_parse_groups(reply.get("ZoneGroupState", "")) if reply else []
            if rooms:
                held.update(at=time.time(), rooms=rooms, ip=ip, by=sonos_call)
                known = sorted(known)
                # Remember the speakers, and the room names for OmaRelay to hand
                # Grok (kept up to date: rewritten when they change, or daily).
                speakers = sorted({r["ip"] for r in rooms} | set(ips))[:32]
                names = sorted({m for r in rooms for m in r["members"]})[:40]
                if speakers != known or names != cache.get("rooms") or time.time() - cache.get("updated", 0) > 86400:
                    write_atomic(SONOS_CACHE, json.dumps({"speakers": speakers, "rooms": names,
                                                          "updated": int(time.time())}) + "\n")
                return rooms
    return []


def sonos_parse_track(meta_xml, uri=""):
    """Title, artist, album and art from a track's DIDL metadata. TV and
    line-in say so."""
    import xml.etree.ElementTree as ET
    track = {"title": "", "artist": "", "album": "", "art": ""}
    if uri.startswith("x-sonos-htastream:"):
        track["title"] = "TV"
        return track
    if uri.startswith("x-rincon-stream:"):
        track["title"] = "Line-in"
        return track
    if not meta_xml or meta_xml == "NOT_IMPLEMENTED":
        return track
    try:
        root = ET.fromstring(meta_xml)
    except ET.ParseError:
        return track
    def find(name):
        el = next((e for e in root.iter() if e.tag.split("}")[-1] == name), None)
        return (el.text or "").strip() if el is not None else ""
    stream = find("streamContent")      # radio: "Artist - Title"
    track.update(title=clean_text(find("title"), 120), artist=clean_text(find("creator") or find("albumArtist"), 120),
                 album=clean_text(find("album"), 120), art=find("albumArtURI"))
    if stream and not track["artist"]:
        artist, _, title = stream.partition(" - ")
        track.update(artist=clean_text(artist, 120), title=clean_text(title or stream, 120))
    return track


def sonos_art(ip, art):
    """Cache a cover the speaker serves (/getaa?...) and return its path.
    Covers elsewhere on the internet aren't fetched."""
    import urllib.request
    if not art.startswith("/getaa?") or not sonos_private(ip):
        return ""
    target = SONOS_ART / (hashlib.sha256(art.encode()).hexdigest()[:24] + ".jpg")
    if target.is_file():
        return str(target)
    try:
        with urllib.request.urlopen(f"http://{ip}:{SONOS_PORT}{art}", timeout=3) as reply:
            kind = reply.headers.get("Content-Type", "")
            data = reply.read(3 * 1024 * 1024 + 1)
    except OSError:
        return ""
    if len(data) > 3 * 1024 * 1024 or not kind.startswith("image/"):
        return ""
    SONOS_ART.mkdir(parents=True, exist_ok=True)
    old = sorted(SONOS_ART.glob("*.jpg"), key=lambda p: p.stat().st_mtime)
    for stale in old[:-40]:
        stale.unlink(missing_ok=True)
    target.write_bytes(data)
    return str(target)


def sonos_room(settings, rooms):
    wanted = (settings.get("sonos") or {}).get("room", "")
    return next((r for r in rooms if r["id"] == wanted), None)


def sonos_now(room):
    """What the room is doing: playing state, track, volume, mute."""
    ip = room["ip"]
    transport = sonos_call(ip, "AVTransport", "GetTransportInfo", {"InstanceID": 0}) or {}
    position = sonos_call(ip, "AVTransport", "GetPositionInfo", {"InstanceID": 0}) or {}
    volume = sonos_call(ip, "GroupRenderingControl", "GetGroupVolume", {"InstanceID": 0}) or {}
    mute = sonos_call(ip, "GroupRenderingControl", "GetGroupMute", {"InstanceID": 0}) or {}
    track = sonos_parse_track(position.get("TrackMetaData", ""), position.get("TrackURI", ""))
    track["art"] = sonos_art(ip, track["art"]) if track["art"] else ""
    state = transport.get("CurrentTransportState", "")
    try:
        level = max(0, min(100, int(volume.get("CurrentVolume", ""))))
    except ValueError:
        level = None
    return {"playing": state in {"PLAYING", "TRANSITIONING"}, "state": state.lower(), "track": track,
            "volume": level, "muted": mute.get("CurrentMute") == "1",
            "canSkip": not track["title"] in {"TV", "Line-in"}}


def where_in_step(settings):
    """Baseline's room (the Player tab, the volume keys) and the Deck's are
    one choice; each move sets both. Should they ever differ (the Deck's
    state written some other way), Baseline follows the Deck, which is
    where the music actually plays."""
    where = deck_read().get("where") or {}
    deck_room = where.get("room", "") if where.get("kind") == "sonos" else ""
    sonos = settings.get("sonos") or {}
    base_room = sonos.get("room", "") if sonos.get("on") else ""
    if deck_room != base_room:
        sonos_remember(settings, deck_room)
        return True
    return False


def sonos_state(settings):
    """For the Player tab: rooms, which one is picked, and what it's doing."""
    where_in_step(settings)
    rooms = sonos_rooms()
    picked = sonos_room(settings, rooms)
    on = bool((settings.get("sonos") or {}).get("on")) and picked is not None
    return {"available": bool(rooms), "on": on,
            "rooms": [{"id": r["id"], "name": r["name"]} for r in rooms],
            "room": {"id": picked["id"], "name": picked["name"], **sonos_now(picked)} if picked else None}


def sonos_set_target(settings, on):
    settings.setdefault("sonos", {})["on"] = bool(on)
    save(settings)
    if on:
        write_atomic(SONOS_TARGET, settings["sonos"].get("room", "") + "\n")
    else:
        SONOS_TARGET.unlink(missing_ok=True)


def sonos_use(settings, room_id):
    rooms = sonos_rooms()
    room = next((r for r in rooms if r["id"] == room_id), None)
    if room is None:
        sys.exit("That Sonos room isn't there.")
    settings.setdefault("sonos", {})["room"] = room_id
    sonos_set_target(settings, True)
    deck_follow(room_id)            # the Deck plays where Baseline points
    # Say what the room is playing, with its cover.
    now = sonos_now(room)
    track = now["track"]
    if now["playing"] and track["title"]:
        toast(f"Playing in {room['name']}", " · ".join(x for x in (track["title"], track["artist"]) if x),
              art=track["art"])
    else:
        toast(room["name"], "Nothing playing here: the volume keys now follow this room")


def sonos_volume(settings, value, osd=False):
    """Set ('30'), nudge ('+5', '-5', 'raise', 'lower') or mute ('mute-toggle')
    the picked room's group volume."""
    room = sonos_room(settings, sonos_rooms())
    if room is None:
        sys.exit("No Sonos room picked.")
    ip = room["ip"]
    def failed():
        if osd:
            run("omarchy-osd", "-i", "volume-muted", "-m", f"{room['name']} isn't answering")
        sys.exit("That Sonos room didn't answer.")
    if value == "mute-toggle":
        reply = sonos_call(ip, "GroupRenderingControl", "GetGroupMute", {"InstanceID": 0})
        if reply is None:
            failed()
        muted = reply.get("CurrentMute") == "1"
        sonos_call(ip, "GroupRenderingControl", "SetGroupMute", {"InstanceID": 0, "DesiredMute": 0 if muted else 1})
        if osd:
            run("omarchy-osd", "-i", "volume-muted" if not muted else "volume", "-m", f"{room['name']} · " +
                ("muted" if not muted else "sound on"))
        return
    step = {"raise": f"+{SONOS_STEP}", "lower": f"-{SONOS_STEP}"}.get(value, value)
    if not re.fullmatch(r"[+-]?\d{1,3}", step):
        sys.exit("Volume is 0-100, or +N / -N.")
    sonos_call(ip, "GroupRenderingControl", "SnapshotGroupVolume", {"InstanceID": 0})
    if step[0] in "+-":
        reply = sonos_call(ip, "GroupRenderingControl", "SetRelativeGroupVolume", {"InstanceID": 0, "Adjustment": int(step)})
        if reply is None:
            failed()
        level = int(reply.get("NewVolume", "0") or 0)
    else:
        level = max(0, min(100, int(step)))
        if sonos_call(ip, "GroupRenderingControl", "SetGroupVolume", {"InstanceID": 0, "DesiredVolume": level}) is None:
            failed()
    if osd:
        run("omarchy-osd", "-i", "volume", "-p", str(level), "-m", room["name"])


def sonos_transport(settings, action):
    room = sonos_room(settings, sonos_rooms())
    if room is None:
        sys.exit("No Sonos room picked.")
    ip = room["ip"]
    if action == "toggle":
        state = (sonos_call(ip, "AVTransport", "GetTransportInfo", {"InstanceID": 0}) or {}).get("CurrentTransportState")
        action = "pause" if state in {"PLAYING", "TRANSITIONING"} else "play"
    args = {"InstanceID": 0, **({"Speed": 1} if action == "play" else {})}
    name = {"play": "Play", "pause": "Pause", "next": "Next", "previous": "Previous"}[action]
    if sonos_call(ip, "AVTransport", name, args) is None:
        sys.exit("Sonos didn't take that (nothing to skip on TV or line-in).")


# Music messages (Sonos sending, playing, or not) show in the bar's music
# popup near the top of the screen, beside the track popups, rather than as
# notifications: the bar watches this file.
TOAST = STATE.parent / "toast.json"


def toast(title, detail="", art="", glyph="󰜟"):
    art = f"file://{art}" if art and Path(art).is_file() else ""
    write_atomic(TOAST, json.dumps({"title": clean_text(title, 120), "detail": clean_text(detail, 160),
                                    "art": art, "glyph": glyph[:2], "at": time.time()}) + "\n")


# Send to Sonos: the laptop's song carries on in a room. Sonos can't play a
# browser tab, so Grok's Sonos tools find the same album on Apple Music and
# start it there; then Baseline, over the home network, jumps to the same
# song and second and pauses the laptop. The laptop keeps playing until the
# room has started, so there's no gap.

def sane_length(seconds):
    """A song's length as a player reports it, or 0 when it's not one: a
    browser gives a page that hasn't loaded its song yet a length of
    9,223,372,036,854 seconds (the biggest number it has), and anything
    drawn or timed from that goes very wrong."""
    try:
        seconds = int(seconds)
    except (TypeError, ValueError):
        return 0
    return seconds if 0 < seconds < 24 * 3600 else 0


def laptop_track():
    """What the laptop plays (MPRIS): title, artist, album, position in
    seconds, and the player's bus name. Playing players first."""
    found = []
    for line in quiet_out("busctl", "--user", "list", "--no-legend").splitlines():
        name = line.split()[0] if line.strip() else ""
        if not name.startswith("org.mpris.MediaPlayer2."):
            continue
        def prop(p):
            try:
                return json.loads(quiet_out("busctl", "--user", "get-property", "--json=short", name,
                                            "/org/mpris/MediaPlayer2", "org.mpris.MediaPlayer2.Player", p)).get("data")
            except ValueError:
                return None
        meta = prop("Metadata") or {}
        title = (meta.get("xesam:title") or {}).get("data", "")
        if not title:
            continue
        artists = (meta.get("xesam:artist") or {}).get("data", [])
        position = prop("Position")
        art = str((meta.get("mpris:artUrl") or {}).get("data", ""))
        found.append({"title": clean_text(title, 120), "art": art[7:] if art.startswith("file:///") else "",
                      "artist": clean_text(", ".join(artists) if isinstance(artists, list) else str(artists), 120),
                      "album": clean_text((meta.get("xesam:album") or {}).get("data", ""), 120),
                      "position": int(position) // 1_000_000 if isinstance(position, int) else 0,
                      "length": sane_length(int((meta.get("mpris:length") or {}).get("data", 0) or 0) // 1_000_000),
                      "playing": prop("PlaybackStatus") == "Playing", "player": name})
    found.sort(key=lambda t: not t["playing"])
    return found[0] if found else None


def song_key(title):
    """A title made comparable across services: no "(feat. …)", "- Remastered",
    brackets or punctuation."""
    import unicodedata
    # Accents folded away: "El Sueño" and "El Sueno" are one song (a catalogue spells it either way).
    title = "".join(c for c in unicodedata.normalize("NFKD", title.lower()) if unicodedata.category(c) != "Mn")
    title = re.sub(r"\s*[(\[][^)\]]*[)\]]", "", title)
    title = re.sub(r"\s+-\s+.*$", "", title)
    return re.sub(r"[^\w]+", " ", title).strip()


def sonos_queue(ip, limit=200):
    """Titles in the room's queue, in order."""
    import xml.etree.ElementTree as ET
    reply = sonos_call(ip, "ContentDirectory", "Browse", {
        "ObjectID": "Q:0", "BrowseFlag": "BrowseDirectChildren", "Filter": "dc:title",
        "StartingIndex": 0, "RequestedCount": limit, "SortCriteria": ""}, timeout=4) or {}
    try:
        root = ET.fromstring(reply.get("Result") or "<x/>")
    except ET.ParseError:
        return []
    return [(next((c.text or "" for c in item if c.tag.endswith("}title")), ""))
            for item in root if item.tag.endswith("}item")]


def hms(seconds):
    seconds = max(0, int(seconds))
    return f"{seconds // 3600}:{seconds // 60 % 60:02d}:{seconds % 60:02d}"


def grok_has_sonos():
    import tomllib
    config = Path(os.environ.get("GROK_HOME") or HOME / ".grok") / "config.toml"
    try:
        entry = tomllib.loads(config.read_text()).get("mcp_servers", {}).get("sonos")
    except (OSError, tomllib.TOMLDecodeError):
        return False
    return isinstance(entry, dict) and entry.get("enabled", True) is not False


def sonos_send_brief(track, room_name):
    said = lambda s: s.replace("«", "").replace("»", "")[:120]
    album = f' from the album «{said(track["album"])}»' if track["album"] else ""
    return f"""You control the user's Sonos speakers with the sonos tools, and nothing else.

Start the song «{said(track["title"])}» by «{said(track["artist"])}»{album} in the Sonos room «{said(room_name)}», using music_service "{SONOS_SERVICE}".

- Look up the room's group first.
- Best: play that album, so the songs after it follow (another program will skip to the right song). If the album can't be found, play the song itself.
- Don't change the volume or grouping, and don't use any other music service.
- Don't ask questions: nobody can answer.

Reply with one short line, under 90 characters, saying what you started, or why it couldn't be done."""


def sonos_find_room(rooms, said):
    """A room by id, or by name said loosely ("the kitchen", "lounge sonos"):
    the whole name first, then a room whose name holds every word said."""
    match = next((r for r in rooms if r["id"] == said), None)
    if match:
        return match
    plain = lambda text: re.sub(r"[^\w]+", " ", text.lower()).split()
    words = [w for w in plain(said) if w not in {"the", "my", "room", "sonos", "speaker", "speakers"}]
    if not words:
        return None
    for room in rooms:
        if [w for w in plain(room["name"]) if w != "room"] == words:
            return room
    hits = [r for r in rooms if set(words) <= set(plain(r["name"]))]
    return min(hits, key=lambda r: len(r["name"])) if hits else None


def sonos_send(settings, room_id=""):
    """Carry the laptop's song on in a room (the picked one by default).
    Takes as long as Grok does (15-45 s); says how it went in a notification."""
    def done(headline, detail="", failed=False, art=""):
        toast(headline, detail, art=art, glyph="󰀦" if failed else "󰜟")
        if failed:
            sys.exit(f"{headline}: {detail}")
    rooms = sonos_rooms()
    room = sonos_find_room(rooms, room_id) if room_id else sonos_room(settings, rooms)
    if room is None:
        done("Send to Sonos", f"No Sonos room called {room_id[:40]}" if room_id else "Pick a Sonos room first", failed=True)
    track = laptop_track()
    if track is None:
        done("Send to Sonos", "Nothing is playing on the laptop", failed=True)
    if not shutil.which("grok") or not grok_has_sonos():
        done("Send to Sonos", "Needs the Grok agent with Sonos set up (see the README's Sonos section)", failed=True)
    toast(f"Sending to {room['name']}…", f"{track['title']} · {track['artist']}, finding it on {SONOS_SERVICE}",
          art=track["art"])
    started = time.time()
    workdir = STATE.parent / "sonos-grok"
    workdir.mkdir(parents=True, exist_ok=True)
    try:
        result = subprocess.run(["grok", "-p", sonos_send_brief(track, room["name"]), "--allow", "MCPTool(sonos__*)",
                                 "--deny", "Bash", "--deny", "Edit", "--deny", "Write", "--deny", "WebFetch",
                                 "--deny", "WebSearch", "--max-turns", "24", "--no-auto-update"],
                                cwd=workdir, capture_output=True, text=True, timeout=SONOS_GROK_TIMEOUT,
                                stdin=subprocess.DEVNULL)
        lines = [line.strip() for line in result.stdout.splitlines() if line.strip()]
        answer = re.sub(r"[`*_#>]", "", lines[-1])[:120] if lines else ""
    except subprocess.TimeoutExpired:
        done("Send to Sonos", "Sonos took too long to answer", failed=True)
    except OSError:
        done("Send to Sonos", "Couldn't start the Grok agent", failed=True)
    ip = room["ip"]
    # Wait for the room to start, then find the laptop's song in its queue.
    for _ in range(20):
        if (sonos_call(ip, "AVTransport", "GetTransportInfo", {"InstanceID": 0}) or {}).get(
                "CurrentTransportState") == "PLAYING":
            break
        time.sleep(0.5)
    else:
        done("Sonos didn't play", answer or "Grok couldn't start it", failed=True)
    wanted = song_key(track["title"])
    queue = sonos_queue(ip)
    number = next((i + 1 for i, title in enumerate(queue) if song_key(title) == wanted), None)
    if number is None:
        now = sonos_now(room)["track"]
        if song_key(now["title"]) != wanted:
            done(f"Playing in {room['name']}", f"{answer or now['title']} (not the same song: "
                 f"{track['title']} wasn't on {SONOS_SERVICE})")
            return
    elif int((sonos_call(ip, "AVTransport", "GetPositionInfo", {"InstanceID": 0}) or {}).get("Track") or 0) != number:
        sonos_call(ip, "AVTransport", "Seek", {"InstanceID": 0, "Unit": "TRACK_NR", "Target": number})
    # The laptop has kept playing meanwhile: take its second now, then pause it.
    latest = laptop_track()
    if latest and latest["player"] == track["player"] and song_key(latest["title"]) == wanted:
        second = latest["position"]
    else:
        second = track["position"] + (int(time.time() - started) if track["playing"] else 0)
    if media_command("pause") != "tab":
        quiet_out("busctl", "--user", "call", track["player"], "/org/mpris/MediaPlayer2",
                  "org.mpris.MediaPlayer2.Player", "Pause")
    if second > 2:
        sonos_call(ip, "AVTransport", "Seek", {"InstanceID": 0, "Unit": "REL_TIME", "Target": hms(second + 1)})
    done(f"Playing in {room['name']}", f"{track['title']} · {track['artist']}, from {hms(second)[2:] if second < 3600 else hms(second)}"
         f" ({SONOS_SERVICE})", art=sonos_now(room)["track"].get("art", "") or track["art"])


def quiet_out(*argv, timeout=4):
    try:
        return subprocess.run(argv, capture_output=True, text=True, timeout=timeout).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


SPEAKER_TUNING = REPO / "plugin/mortalfish.baseline/tuning/speaker.py"


def sound_extras():
    """Mic and speaker tuning, beside the outputs."""
    mic = quiet_out("wpctl", "get-volume", "@DEFAULT_AUDIO_SOURCE@")
    tuning = {"available": False, "tuned": False}
    if SPEAKER_TUNING.exists():
        try:
            tuning = json.loads(quiet_out("python3", str(SPEAKER_TUNING), "status", timeout=6))
        except ValueError:
            pass
    return {"mic": {"present": mic.startswith("Volume:"), "muted": "MUTED" in mic},
            "tuning": {"available": bool(tuning.get("available")), "tuned": bool(tuning.get("tuned"))}}


def quick_state():
    """Wi-Fi, Bluetooth, do not disturb and stay awake, for the System tab."""
    wifi = {"on": quiet_out("nmcli", "radio", "wifi").strip() == "enabled", "ssid": "", "signal": None}
    for line in quiet_out("nmcli", "-t", "-f", "IN-USE,SIGNAL,SSID", "dev", "wifi", "list", "--rescan", "no").splitlines():
        if line.startswith("*:"):
            _, signal, ssid = line.split(":", 2)
            wifi.update(ssid=ssid.replace("\\:", ":"), signal=int(signal) if signal.isdigit() else None)
            break
    bt_on = quiet_out("omarchy-bluetooth-power", "is-on").strip() == "on"
    devices = [line.split(" ", 2)[2] for line in quiet_out("bluetoothctl", "devices", "Connected").splitlines()
               if line.startswith("Device ") and line.count(" ") >= 2] if bt_on else []
    return {"wifi": wifi, "bluetooth": {"on": bt_on, "devices": devices},
            "dnd": quiet_out("omarchy-shell", "notifications", "isDnd").strip() == "on",
            "awake": (Path.home() / ".local/state/omarchy/indicators/stay-awake").exists(),
            "focus": "focus" in load_state()}


def wifi_list():
    on = quiet_out("nmcli", "radio", "wifi").strip() == "enabled"
    known = {line.rsplit(":", 1)[0].replace("\\:", ":") for line in
             quiet_out("nmcli", "-t", "-f", "NAME,TYPE", "con", "show").splitlines()
             if line.endswith(":802-11-wireless")}
    nets = {}
    if on:
        for line in quiet_out("nmcli", "-t", "-f", "IN-USE,SIGNAL,SECURITY,SSID", "dev", "wifi", "list",
                              "--rescan", "no").splitlines():
            parts = re.split(r"(?<!\\):", line, maxsplit=3)
            if len(parts) != 4 or not parts[3]:
                continue
            use, signal, security, ssid = parts
            ssid = ssid.replace("\\:", ":")
            signal = int(signal) if signal.isdigit() else 0
            net = nets.setdefault(ssid, {"ssid": ssid, "signal": 0, "secure": False, "known": ssid in known,
                                         "active": False})
            net["signal"] = max(net["signal"], signal)
            net["secure"] = net["secure"] or security not in {"", "--"}
            net["active"] = net["active"] or use == "*"
    order = sorted(nets.values(), key=lambda n: (not n["active"], not n["known"], -n["signal"]))
    return {"on": on, "networks": order[:12]}


def wifi_command(args):
    action = args[0] if args else "list"
    if action == "list":
        print(json.dumps(wifi_list()))
    elif action == "scan":
        quiet_out("nmcli", "dev", "wifi", "rescan", timeout=10)
        print(json.dumps(wifi_list()))
    elif action == "power" and len(args) == 2 and args[1] in {"on", "off"}:
        run("nmcli", "radio", "wifi", args[1])
    elif action == "connect" and len(args) == 2:
        ssid = args[1]
        if ssid in {n["ssid"] for n in wifi_list()["networks"] if n["known"]}:
            result = subprocess.run(["nmcli", "con", "up", "id", ssid], capture_output=True, text=True, timeout=40)
        else:
            # A password, if any, arrives on stdin so it never shows in the process list.
            password = sys.stdin.read().strip() if not sys.stdin.isatty() else ""
            result = subprocess.run(["nmcli", "--ask", "dev", "wifi", "connect", ssid],
                                    input=(password + "\n") if password else "", capture_output=True,
                                    text=True, timeout=40)
        if result.returncode != 0:
            sys.exit((result.stderr or result.stdout).strip().splitlines()[-1] if (result.stderr or result.stdout).strip()
                     else "Couldn't connect.")
    elif action == "disconnect":
        for line in quiet_out("nmcli", "-t", "-f", "DEVICE,TYPE", "dev").splitlines():
            if line.endswith(":wifi"):
                run("nmcli", "dev", "disconnect", line.split(":")[0])
    else:
        sys.exit("Usage: afterlight wifi [list|scan|power on|off|connect <ssid>|disconnect]")


def bt_list():
    on = quiet_out("omarchy-bluetooth-power", "is-on").strip() == "on"
    def devices(*which):
        found = {}
        for line in quiet_out("bluetoothctl", "devices", *which).splitlines():
            bits = line.split(" ", 2)
            if len(bits) == 3 and bits[0] == "Device":
                found[bits[1]] = bits[2]
        return found
    every, paired, connected = devices(), devices("Paired"), devices("Connected") if on else {}
    rows = [{"address": a, "name": n, "paired": a in paired, "connected": a in connected}
            for a, n in every.items()
            # Unpaired devices only when they have a proper name (scan noise otherwise).
            if a in paired or not re.fullmatch(r"([0-9A-F]{2}-){5}[0-9A-F]{2}", n)]
    rows.sort(key=lambda d: (not d["connected"], not d["paired"], d["name"].lower()))
    return {"on": on, "devices": rows[:12]}


def bt_command(args):
    action = args[0] if args else "list"
    if action == "list":
        print(json.dumps(bt_list()))
    elif action == "scan":
        quiet_out("bluetoothctl", "--timeout", "8", "scan", "on", timeout=12)
        print(json.dumps(bt_list()))
    else:
        sys.exit("Usage: afterlight bt [list|scan]")


def audio_swap():
    """Move to the next output (Speaker -> Headphones -> ...), with an OSD."""
    outputs = audio_outputs()["outputs"]
    if len(outputs) < 2:
        return
    index = next((i for i, o in enumerate(outputs) if o["default"]), -1)
    target = outputs[(index + 1) % len(outputs)]
    audio_use(target["name"])
    # Omarchy's OSD knows a few icon names; anything else is drawn as given, so glyphs.
    icon = {"headphones": "󰋋", "bluetooth": "󰂯", "speaker": "volume-high"}.get(target["kind"], "volume")
    run("omarchy-osd", "-i", icon, "-m", target["label"])


# ---------------------------------------------------------------- liked tracks

LIKED = STATE.parent / "liked.json"
LIKED_ART = STATE.parent / "liked-art"


def playing_track():
    """Title, artist, album and cover of what's playing (MPRIS), or None."""
    best = None
    for line in quiet_out("busctl", "--user", "list", "--no-legend").splitlines():
        name = line.split()[0] if line.strip() else ""
        if not name.startswith("org.mpris.MediaPlayer2."):
            continue
        def prop(p):
            try:
                return json.loads(quiet_out("busctl", "--user", "get-property", "--json=short", name,
                                            "/org/mpris/MediaPlayer2", "org.mpris.MediaPlayer2.Player", p)).get("data")
            except ValueError:
                return None
        meta = prop("Metadata") or {}
        title = (meta.get("xesam:title") or {}).get("data", "")
        if not title:
            continue
        artists = (meta.get("xesam:artist") or {}).get("data", [])
        track = {"title": title, "artist": ", ".join(artists) if isinstance(artists, list) else str(artists),
                 "album": (meta.get("xesam:album") or {}).get("data", ""),
                 "art": (meta.get("mpris:artUrl") or {}).get("data", "")}
        if prop("PlaybackStatus") == "Playing":
            return track
        best = best or track
    return best


def track_key(track):
    return hashlib.sha1(f"{track['title'].lower()}|{track['artist'].lower()}".encode()).hexdigest()[:12]


def liked_list():
    try:
        value = json.loads(LIKED.read_text())
        return value if isinstance(value, list) else []
    except (OSError, ValueError):
        return []


def like_current():
    track = playing_track()
    if not track:
        run("omarchy-osd", "-i", "󰋑", "-m", "Nothing playing")
        sys.exit("Nothing is playing.")
    items = liked_list()
    key = track_key(track)
    if any(i["id"] == key for i in items):
        run("omarchy-osd", "-i", "󰋑", "-m", "Already liked")
        return
    art = ""
    source = track["art"][7:] if track["art"].startswith("file://") else ""
    if source and Path(source).is_file():
        LIKED_ART.mkdir(parents=True, exist_ok=True)
        art = str(LIKED_ART / f"{key}.jpg")
        shutil.copy(source, art)
    # Beatport playing: put it straight into <3. Anything else (or Beatport
    # not answering) stays on the list for adding by hand.
    added = beatport_is_playing(track["title"]) and beatport_add_playing("<3")
    items.insert(0, {"id": key, "title": track["title"], "artist": track["artist"], "album": track["album"],
                     "art": art, "at": datetime.datetime.now().isoformat(timespec="minutes"), "added": bool(added)})
    write_atomic(LIKED, json.dumps(items, indent=2) + "\n")
    run("omarchy-osd", "-i", "󰋑", "-m", f"♥ {track['title']}" + ("  → <3" if added else ""))
    if not added and beatport_bridge({"type": "tabs"}, timeout=3) is not None:
        # Liked on YouTube or YouTube Music: look for it on Beatport and add it
        # from a background tab. Stays on the list if it isn't found.
        try:
            like_add(key)
        except SystemExit:
            pass


def beatport_is_playing(title):
    """Is this title the one in Beatport's player bar (not YouTube's)?"""
    reply = beatport_bridge({"type": "page", "op": {"type": "probe", "region": "bar", "filter": "^Go to track page"}}, timeout=4)
    base = spoken(re.sub(r"\s*\([^)]*\)\s*$", "", title))
    for item in (reply or {}).get("items", []):
        if base and spoken(item.get("label", "")).startswith("go to track page " + base):
            return True
    return False


def media_playing():
    try:
        return bool(json.loads(quiet_out("omarchy-shell", "media", "status") or "{}").get("playing"))
    except ValueError:
        return False


def beatport_player_playing():
    """Is Beatport itself playing (its player bar shows Pause)? Something
    else (YouTube Music) playing doesn't count."""
    reply = beatport_bridge({"type": "page", "op": {"type": "probe", "region": "bar", "filter": "^Pause$"}}, timeout=3) or {}
    return any(i.get("label") == "Pause" for i in reply.get("items", []))


def beatport_press_play(url, wait=20, first=False):
    """Once the Beatport tab shows url, press the page's Play button (the
    chart's or playlist's, data-testid play-button) and check music started.
    Presses again only while nothing plays, so it never pauses by mistake."""
    target = url.split("#")[0].split("?")[0].rstrip("/")
    track = re.search(r"/track/[^/]+/(\d+)", target)
    # A track page's own Play is the first on it; the smallest is often a
    # recommendation's (another track entirely).
    first = first or bool(track)
    deadline = time.time() + wait
    time.sleep(1.5)   # let the old page go
    def right_track():
        # A track page: the player bar's track link names this track. (Its
        # Recommendations have a Play of their own, which plays something else.)
        if not track:
            return True
        bar = beatport_bridge({"type": "page", "op": {"type": "probe", "region": "bar", "filter": "^/track/"}}, timeout=3) or {}
        return any(re.search(rf"/track/[^/]+/{track.group(1)}$", str(i.get("href", ""))) for i in bar.get("items", []))
    full, tries = [None], [0]
    def whole():
        """Not just its sample: pressed before the page has settled, Beatport's
        Play starts the two-minute sample of a track it streams in full (seen
        many times: a 5-6 minute song that played 2:00, then nothing; no mix
        could be made from it). What plays is checked against the track's
        real length; a sample is stopped and Play pressed again, a few times."""
        if not track or tries[0] >= 4:
            return True
        if full[0] is None:
            t = beatport_next_data(target).get("track") or {}
            ms = t.get("length") or t.get("track_length_ms") or t.get("length_ms") or 0
            full[0] = round(ms / 1000) if isinstance(ms, int) and ms > 1000 else 0
        if not full[0]:
            return True
        # What's playing takes a moment to say how long it is.
        heard = 0
        for _ in range(8):
            time.sleep(0.5)
            media = next((m for m in mix_op("a", {"type": "state"}, timeout=4).get("media", []) if not m.get("paused")), None)
            heard = (media or {}).get("duration") or 0
            if heard > 0:
                break
        if not (0 < heard <= 150 and full[0] > heard + 45):
            return True
        if tries[0] == 0 and not beatport_ready():
            # Only the sample because Beatport signed you out, and it couldn't sign back in.
            mix_log("only the sample plays: Beatport is signed out", target.rsplit("/", 2)[-2], {})
            beatport_bridge({"type": "page", "op": {"type": "click", "label": "^Pause$", "region": "bar"}}, timeout=4)
            deck_update(lambda d: deck_signed_out(d, d["now"]) if d.get("now") and d["now"].get("service") == "beatport" else None)
            tries[0] = 99
            return True
        if tries[0] == 0 and (read_json(ACCOUNTS, {}) or {}).get("beatportTried", 0) > time.time() - 30:
            # Just signed back in: the page again, signed in this time.
            mix_log("signed back in to Beatport: loading the song again", target.rsplit("/", 2)[-2], {})
            beatport_bridge({"type": "open", "url": target, "play": False})
            tries[0] += 1
            time.sleep(3)
            return False
        tries[0] += 1
        again = tries[0] % 2 == 0
        mix_log("the sample started, not the song: " + ("loading the page again" if again else "pressing Play again"),
                target.rsplit("/", 2)[-2], {"plays": heard, "is": full[0]})
        # Stopped with the page's own Pause: pausing the player behind its back
        # left the page showing it playing, and Play was then never pressed again.
        beatport_bridge({"type": "page", "op": {"type": "click", "label": "^Pause$", "region": "bar"}}, timeout=4)
        if again:
            # Play pressed again only carried the sample on: the page afresh, then.
            beatport_bridge({"type": "open", "url": target, "play": False})
            time.sleep(3)
        time.sleep(1.5 + tries[0])
        return False
    while time.time() < deadline:
        reply = beatport_bridge({"type": "page", "op": {"type": "probe", "region": "page", "filter": "^play-button$|^/release/"}}, timeout=3) or {}
        here = str(reply.get("url", "")).split("#")[0].split("?")[0].rstrip("/")
        items = reply.get("items", [])
        # On a track page, wait for the track's own part (its "Track …" row)
        # to be drawn, so the first Play is the track's, not Recommendations'.
        # (Its row reads "Track …" on a wide page; on a narrower one just its
        # price, so the Play near the top of the page counts as well: the
        # Recommendations' ones are further down.)
        drawn = not track or any(str(i.get("row", "")).startswith("Track ") for i in items) \
            or any(i.get("testid") == "play-button" and 0 < (i.get("y") or 0) < 450 for i in items)
        # A track's page is known by its number: Beatport sends you on to its
        # own spelling of the name in the address ("…-extended-version"), which
        # the one asked for needn't match, and Play was then never pressed.
        there = bool(re.search(rf"/track/[^/]+/{track.group(1)}$", here)) if track else here == target
        if there and drawn and any(i.get("testid") == "play-button" for i in items):
            if beatport_player_playing() and right_track():
                if whole():
                    return True
                deadline = max(deadline, time.time() + 16)
                continue
            beatport_bridge({"type": "page", "op": {"type": "click", "testid": "^play-button$", "region": "page",
                                                    **({"first": True} if first else {})}}, timeout=3)
            for _ in range(8):
                time.sleep(0.5)
                if beatport_player_playing():
                    if right_track():
                        if whole():
                            return True
                        deadline = max(deadline, time.time() + 16)
                    break               # something else (or only its sample) started: press the track's own Play again
        else:
            time.sleep(0.5)
    return False


def beatport_resume():
    """Start Beatport playing when there's nothing to resume (after a reboot,
    or a page change): press the player bar's Play, else the page's own Play,
    else start the last chart or playlist again. True when something started."""
    for op in ({"type": "click", "label": "^Play$", "region": "bar", "wait": 800},
               {"type": "click", "testid": "^play-button$", "region": "page", "wait": 800}):
        if (beatport_bridge({"type": "page", "op": op}, timeout=4) or {}).get("ok"):
            return True
    music_last = load_state().get("musicLast") or {}
    if music_last.get("service") == "ytmusic" and isinstance(music_last.get("item"), dict):
        ytm_play(music_last["item"])
        return True
    last = load_state().get("beatportLast")
    if last and BEATPORT_URL.match(last):
        beatport_open(last, play=True)
        return True
    return False


def media_command(action):
    """Play, pause, next or previous in the tab you were listening to
    (Beatport, YouTube Music or YouTube), through the browser add-on, which
    knows which tab that was; the system's media keys go to whichever tab
    Chrome last picked. With nothing to resume, play starts the last chart,
    playlist or search result again. True when it worked."""
    reply = beatport_bridge({"type": "media", "action": action}, timeout=5)
    if reply and reply.get("ok"):
        return "tab"
    if action == "play" and beatport_resume():
        return "restarted"
    return ""


def beatport_add_playing(playlist="<3"):
    """Add the track in Beatport's player bar to one of your playlists, the
    way you would: Add to playlist, tick the playlist, Add to Playlist.
    True when every step was pressed."""
    row = "^" + re.escape(playlist) + r"(\s|$)"
    reply = beatport_bridge({"type": "page", "op": {"type": "steps", "steps": [
        # The player bar's button (it has a label); a chart's own button,
        # which would add the whole chart, has none.
        {"testid": "^add-to-playlist-button$", "label": "^Add to playlist$", "region": "bar", "wait": 1500},
        # The dialog's tick box: no words of its own, on the playlist's row.
        # (The sidebar's "<3" link has words, so it can't be picked by mistake.)
        {"row": row, "text": "^$", "label": "^$", "region": "page", "wait": 4000, "pause": 400},
        {"text": "^Add to Playlist$", "region": "any", "wait": 3000},
    ]}}, timeout=15)
    if reply and reply.get("ok"):
        return True
    # Leave nothing half-open.
    beatport_bridge({"type": "page", "op": {"type": "click", "text": "^Cancel$", "wait": 500}}, timeout=3)
    return False


# ---- Liked elsewhere (YouTube, YouTube Music) → found on Beatport → <3

NOISE = re.compile(r"\s*[\(\[](?:official|lyric|lyrics|audio|video|visuali[sz]er|hd|hq|4k|music video|"
                   r"official (?:music )?video|official audio|out now|free download|premiere)[^\)\]]*[\)\]]", re.I)


def track_query(item):
    """(artist, title, mix) from a liked item, undoing YouTube's habits:
    "Artist - Title (Official Video)", channels called "Artist - Topic" or "ArtistVEVO"."""
    title, artist = item["title"], item.get("artist", "")
    artist = re.sub(r"\s*-\s*Topic$|VEVO$", "", artist).strip()
    title = NOISE.sub("", title).strip()
    if " - " in title:   # YouTube's "Artist - Title"
        left, right = title.split(" - ", 1)
        artist, title = left.strip(), right.strip()
    mix = ""
    m = re.search(r"\s*\(([^)]*(?:mix|edit|remix|version|dub|rework|vip)[^)]*)\)\s*$", title, re.I)
    if m:
        mix, title = m.group(1).strip(), title[:m.start()].strip()
    title = re.sub(r"\s*[\(\[](?:ft\.?|feat\.?|featuring|with)\s[^\)\]]*[\)\]]", "", title, flags=re.I)
    title = re.sub(r"\s+(?:ft\.?|feat\.?|featuring)\s+.*$", "", title, flags=re.I).strip()
    return artist, title, mix


def beatport_find(item):
    """The Beatport track a liked item most likely is: {id, name, mix, artists}, or None."""
    from difflib import SequenceMatcher
    import urllib.parse
    artist, title, mix = track_query(item)
    reply = beatport_bridge({"type": "fetch", "url": "https://www.beatport.com/search/tracks?q="
                             + urllib.parse.quote(f"{artist} {title}".strip())}, timeout=20)
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', (reply or {}).get("text", ""), re.S)
    if not m:
        return None
    try:
        queries = json.loads(m.group(1))["props"]["pageProps"]["dehydratedState"]["queries"]
        tracks = next(q["state"]["data"]["data"] for q in queries if q["queryKey"][0] == "search-tracks")
    except (ValueError, KeyError, StopIteration, TypeError):
        return None
    best, best_score = None, 0
    for t in tracks[:40]:
        name = spoken(t.get("track_name", ""))
        names = spoken(" ".join(a.get("artist_name", "") for a in t.get("artists", [])))
        title_score = SequenceMatcher(None, spoken(title), name).ratio()
        artist_score = SequenceMatcher(None, spoken(artist), names).ratio() if artist else 0.5
        if artist and spoken(artist).split()[0] in names.split():
            artist_score = max(artist_score, 0.8)
        # The mix named, or with none named the original rather than a remix.
        mix_name = spoken(t.get("mix_name", ""))
        mix_score = (0.1 if spoken(mix) == mix_name else 0) if mix else \
            (0.1 if mix_name in {"original mix", "extended mix", "extended", "original"} else 0)
        score = title_score * 0.6 + artist_score * 0.4 + mix_score
        if title_score >= 0.75 and artist_score >= 0.5 and score > best_score:
            best, best_score = t, score
    if not best:
        return None
    return {"id": best["track_id"], "name": best["track_name"], "mix": best.get("mix_name", ""),
            "artists": ", ".join(a["artist_name"] for a in best.get("artists", [])),
            "bpm": best.get("bpm") if isinstance(best.get("bpm"), (int, float)) else 0,
            "key": str(best.get("key_name") or "")[:20],
            "length": round(best["length"] / 1000) if isinstance(best.get("length"), int) else 0}


def beatport_add_track(track_id, playlist="<3"):
    """Add a Beatport track to a playlist from its own page, in a background
    tab, so the player is left alone. True when every step was pressed."""
    url = f"https://www.beatport.com/track/t/{int(track_id)}"
    row = "^" + re.escape(playlist) + r"(\s|$)"
    reply = beatport_bridge({"type": "scratch", "url": url, "op": {"type": "steps", "steps": [
        # The track's own button (no label), not the player bar's.
        {"testid": "^add-to-playlist-button$", "label": "^$", "region": "page", "wait": 6000},
        {"row": row, "text": "^$", "label": "^$", "region": "page", "wait": 5000, "pause": 400},
        # The dialog's own button: its words are unique, and in a short
        # background tab it can sit where the player bar would be.
        {"text": "^Add to Playlist$", "region": "any", "wait": 3000, "pause": 1500},
    ]}}, timeout=45)
    beatport_bridge({"type": "scratch-close"}, timeout=5)
    return bool(reply and reply.get("ok"))


def like_add(key):
    """Find a liked track on Beatport and add it to <3. Prints what happened."""
    items = liked_list()
    item = next((i for i in items if i["id"] == key), None)
    if not item:
        sys.exit("No liked track with that id.")
    found = beatport_find(item)
    if not found:
        run("omarchy-osd", "-i", "󰀦", "-m", f"Couldn't find {item['title'][:40]} on Beatport")
        sys.exit("Not found on Beatport.")
    if not beatport_add_track(found["id"]):
        run("omarchy-osd", "-i", "󰀦", "-m", "Found it, but couldn't add it to <3")
        sys.exit("Couldn't add it.")
    item["added"] = True
    item["beatport"] = found["id"]
    write_atomic(LIKED, json.dumps(items, indent=2) + "\n")
    run("omarchy-osd", "-i", "󰋑", "-m", f"♥ {found['name']} → <3")
    print(f"Added {found['artists']} – {found['name']} ({found['mix']}) to <3")


def like_update(key, action):
    items = liked_list()
    if action == "remove":
        for i in items:
            if i["id"] == key and i.get("art"):
                Path(i["art"]).unlink(missing_ok=True)
        items = [i for i in items if i["id"] != key]
    else:
        for i in items:
            if i["id"] == key:
                i["added"] = action == "added"
    write_atomic(LIKED, json.dumps(items, indent=2) + "\n")


# ---------------------------------------------------------------- beatport

BEATPORT_APP = "jopilafkghibglefecikcmpaoolnpcjg"
BEATPORT_CLASS = f"chrome-{BEATPORT_APP}-Default"
BEATPORT_URL = re.compile(r"^https://(www\.)?beatport\.com/[A-Za-z0-9_./?=&%+-]*$")


# Genre Top 100 charts: Baseline's chips and spoken "play … top 100". Checked
# against beatport.com on 2026-11-26 (afterlight beatport check).
BEATPORT_GENRES = [
    {"name": "All genres", "path": "top-100", "say": ["all", "everything", "beatport", "overall"]},
    {"name": "House", "path": "genre/house/5/top-100", "say": []},
    {"name": "Funky House", "path": "genre/funky-groove-jackin-house/81/top-100", "say": ["funky", "groove", "funky groove"]},
    {"name": "Jackin House", "path": "genre/jackin-house/97/top-100", "say": ["jacking house", "jackin", "jacking"]},
    {"name": "Nu Disco", "path": "genre/nu-disco-disco/50/top-100", "say": ["new disco", "disco", "nudisco"]},
    {"name": "Deep House", "path": "genre/deep-house/12/top-100", "say": ["deep"]},
    {"name": "Tech House", "path": "genre/tech-house/11/top-100", "say": ["tech"]},
    {"name": "Afro House", "path": "genre/afro-house/89/top-100", "say": ["afro"]},
    {"name": "Melodic H&T", "path": "genre/melodic-house-techno/90/top-100", "say": ["melodic", "melodic house", "melodic techno", "melodic house and techno"]},
    {"name": "Indie Dance", "path": "genre/indie-dance/37/top-100", "say": ["indie"]},
    {"name": "Organic House", "path": "genre/organic-house/93/top-100", "say": ["organic", "downtempo"]},
    {"name": "Progressive", "path": "genre/progressive-house/15/top-100", "say": ["progressive house", "prog"]},
    {"name": "Techno", "path": "genre/techno-peak-time-driving/6/top-100", "say": ["peak time techno", "techno peak time"]},
    {"name": "Drum & Bass", "path": "genre/drum-bass/1/top-100", "say": ["drum and bass", "dnb", "d and b", "drum n bass", "jungle"]},
    {"name": "UK Garage", "path": "genre/uk-garage-bassline/86/top-100", "say": ["garage", "ukg", "bassline", "uk garage bassline"]},
]
BEATPORT_STATE = STATE.parent / "beatport.json"
# Ways to say the playlist called "<3".
HEART_WORDS = ["heart", "hearts", "love", "love heart", "less than three", "favourites", "favorites"]


def beatport_playlists(settings):
    """Library playlists the extension reported, then your pinned links."""
    known = read_json(BEATPORT_STATE, {}).get("playlists", [])
    return [p for p in known if isinstance(p, dict)] + list(settings["beatport"]["pins"])


def spoken(text):
    text = text.lower().replace("&", " and ").replace("<3", " heart ")
    return " ".join(re.sub(r"[^a-z0-9 ]+", " ", text).split())


def beatport_say(settings, words):
    """Play what someone asked for by name: "nu disco top 100", "my heart
    playlist", "funky practice". Prints what it chose."""
    from difflib import SequenceMatcher
    said = spoken(words)
    said = re.sub(r"^(?:please |can you |could you )?(?:play|put on|start|listen to)\s+", "", said)
    wants_chart = bool(re.search(r"\b(?:top (?:100|one hundred|hundred)|chart|charts)\b", said))
    wants_list = bool(re.search(r"\bplay ?lists?\b", said))
    target = re.sub(r"\b(?:the|my|a|some|on beatport|beatport s|from|top (?:100|one hundred|hundred)|chart|charts"
                    r"|play ?lists?|music|tracks|please|now)\b", " ", said)
    target = " ".join(target.split())
    def likeness(names):
        if not target:
            return 0
        best = 0
        for n in names:
            if not n:
                continue
            best = max(best, SequenceMatcher(None, target, n).ratio())
            # Every word said is in the name: "liked tracks" for "Liked Tracks (djay)".
            if set(target.split()) <= set(n.split()):
                best = max(best, 0.85)
        return best

    choices = []   # (score, label, url)
    if not wants_chart:
        for p in beatport_playlists(settings):
            names = [spoken(p["name"])] + (HEART_WORDS if p["name"].strip() == "<3" else [])
            choices.append((likeness(names) + (0.05 if wants_list else 0), p["name"], p["url"]))
    if not wants_list:
        for g in BEATPORT_GENRES:
            names = [spoken(g["name"])] + g["say"]
            best = likeness(names) if target else (1 if wants_chart and g["path"] == "top-100" else 0)
            choices.append((best, g["name"] + " Top 100", "https://www.beatport.com/" + g["path"]))
    choices.sort(reverse=True)
    if AM_SAID.search(words):
        return am_say(words)
    if re.search(r"\b(?:youtube music|yt music|you tube music|on youtube)\b", words, re.I):
        return ytm_say(words)
    if not choices or choices[0][0] < 0.6:
        # Not a Beatport chart or playlist: an artist, song or album, so look
        # on your music service (YouTube Music unless set to Apple Music).
        if (settings.get("music") or {}).get("service") == "applemusic":
            return am_say(words)
        return ytm_say(words)
    _, label, url = choices[0]
    beatport_open(url, play=True)
    run("omarchy-osd", "-i", "media-play", "-m", f"Playing {label}")
    print(f"Playing {label}")


def beatport_windows():
    try:
        clients = json.loads(out("hyprctl", "clients", "-j"))
    except ValueError:
        return []
    return [c["address"] for c in clients if c.get("class") == BEATPORT_CLASS]


BEATPORT_SOCK = Path(os.environ.get("XDG_RUNTIME_DIR") or "/tmp") / "afterlight-beatport.sock"


def beatport_bridge(request, timeout=5):
    """Send one request to the Baseline for Beatport extension through its
    native host (repo chrome/native). Returns the extension's reply, or None
    when the bridge is down (Chrome closed, extension off)."""
    import socket
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
            conn.settimeout(timeout + 3)
            conn.connect(str(BEATPORT_SOCK))
            conn.sendall((json.dumps({**request, "timeout": timeout}) + "\n").encode())
            reply = json.loads(conn.makefile().readline() or "null")
    except (OSError, ValueError):
        return None
    return reply if isinstance(reply, dict) else None


def addon_wanted():
    return str(read_json(REPO / "chrome/beatport-baseline/manifest.json", {}).get("version", ""))


def addon_version():
    """The version of the add-on running in Chrome: "" when it's too old to
    say, None when Chrome or the add-on isn't running."""
    reply = beatport_bridge({"type": "version"}, timeout=2)
    if reply is None:
        return None
    return str(reply.get("version") or "")


def addon_reload(force=False):
    """Ask the add-on to reload itself, so a pulled update takes; True when
    it's then on the repo's version. Not while the Deck plays a Beatport
    song (unless forced): a reload closes the Deck's second window and
    forgets the mix under way, so it waits for a quiet moment."""
    deck = read_json(DECK, {}) if not force else {}
    if isinstance(deck, dict) and deck.get("playing") and (deck.get("now") or {}).get("service") == "beatport":
        return False
    if not (beatport_bridge({"type": "reload"}, timeout=2) or {}).get("ok"):
        return False
    for _ in range(20):
        time.sleep(0.5)
        if addon_version() == addon_wanted():
            return True
    return False


# ---- Signed in? Chrome stays signed in to each service for weeks, but now and
# then one signs you out, and then Beatport plays only its two-minute sample
# (and the Deck heard that as songs that wouldn't play). The add-on reads each
# service's sign-in cookie (its name and expiry, never its value); Beatport
# signs itself back in, since its account outlasts the shop's sign-in by far.
# Apple Music and YouTube are never signed in to by Baseline: their window is
# brought up for you.

ACCOUNTS = STATE.parent / "accounts.json"
ACCOUNTS_EVERY = 120          # seconds between checks while the Deck is open
ACCOUNTS_RETRY = 300          # seconds between Beatport's own tries at signing in
ACCOUNT_APPS = {"beatport": ("Beatport", "chrome-jopilafkghibglefecikcmpaoolnpcjg-Default"),
                "ytmusic": ("YouTube Music", "chrome-music.youtube.com__-Default"),
                "youtube": ("YouTube", "chrome-youtube.com__-Default"),
                "applemusic": ("Apple Music", "chrome-music.apple.com__-Default")}


def accounts_check(sign_in=True):
    """{service: signed in?} for beatport, ytmusic, youtube and applemusic, as
    Chrome holds them now; with sign_in, Beatport is signed back in first if
    it's out (at most every few minutes). None when the add-on isn't there."""
    reply = beatport_bridge({"type": "accounts"}, timeout=5)
    if not reply or not reply.get("ok"):
        return None
    before = read_json(ACCOUNTS, {})
    tried = before.get("beatportTried", 0) if isinstance(before, dict) else 0
    if sign_in and not reply["beatport"]["signedIn"] and time.time() - tried > ACCOUNTS_RETRY:
        tried = time.time()
        done = beatport_bridge({"type": "signin", "service": "beatport"}, timeout=90) or {}
        mix_log("beatport was signed out: " + ("signed back in" if done.get("ok") else "it needs you to sign in"))
        reply = beatport_bridge({"type": "accounts"}, timeout=5) or reply
    youtube = bool(reply["youtube"]["signedIn"])
    state = {"beatport": bool(reply["beatport"]["signedIn"]), "ytmusic": youtube, "youtube": youtube,
             "applemusic": bool(reply["applemusic"]["signedIn"]), "at": int(time.time()), "beatportTried": int(tried)}
    write_atomic(ACCOUNTS, json.dumps(state) + "\n")
    return state


def accounts_cached():
    state = read_json(ACCOUNTS, {})
    return state if isinstance(state, dict) else {}


def accounts_soon():
    """The Deck is open: check the sign-ins now and then, in the background."""
    if time.time() - accounts_cached().get("at", 0) < ACCOUNTS_EVERY:
        return
    write_atomic(ACCOUNTS, json.dumps({**accounts_cached(), "at": int(time.time())}) + "\n")   # one check at a time
    subprocess.Popen([str(REPO / "bin/afterlight"), "deck", "accounts", "--check"], stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


def beatport_ready():
    """Before a Beatport song: signed in, or signed back in now. False only
    when Beatport is surely signed out and couldn't sign itself in."""
    state = accounts_check(sign_in=False)
    if state is None or state["beatport"]:
        return True
    write_atomic(ACCOUNTS, json.dumps({**state, "beatportTried": 0}) + "\n")
    state = accounts_check()
    return bool(state is None or state["beatport"])


def account_show(service):
    """Sign in to a service by hand: its window, brought up (Beatport's on its
    sign-in page, after trying by itself once more)."""
    if service == "beatport":
        write_atomic(ACCOUNTS, json.dumps({**accounts_cached(), "beatportTried": 0}) + "\n")
        state = accounts_check()
        if state is None or state["beatport"]:
            if state:
                toast("Signed in to Beatport", "The Deck can play again", glyph="󰄬")
            return
        beatport_open("https://www.beatport.com/api/auth/signin?callbackUrl=https%3A%2F%2Fwww.beatport.com%2F", focus=True)
        return
    name, klass = ACCOUNT_APPS[service]
    if any(c.get("class") == klass for c in json.loads(quiet_out("hyprctl", "clients", "-j") or "[]")):
        run("hyprctl", "dispatch", f'hl.dsp.focus({{ window = "class:{klass}" }})')
    else:
        subprocess.Popen(["gtk-launch", name], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)


def deck_signed_out(deck, song):
    """A Beatport song couldn't start because Beatport is signed out and
    couldn't sign itself back in: the Deck stops (rather than skip through
    the set) and says so; the song stays next."""
    deck["playing"] = False
    deck["paused"] = True
    if deck.get("now") and deck["now"].get("uid") == song.get("uid"):
        deck["now"] = None
    if not any(s.get("uid") == song.get("uid") for s in deck["set"]):
        deck["set"].insert(0, song)
    toast("Beatport signed you out", "Sign in from the Deck, then press Play", glyph="󰀦")
    return False


def deck_reset():
    """Playback stuck: the Deck stops, its hidden Beatport windows close, and
    any half-done mix is forgotten. The set and the song stay; Play starts
    it afresh."""
    def stop(d):
        if d.get("now") and d["playing"]:
            try:
                deck_pause(d)
            except SystemExit:
                pass
        d["playing"] = False
        d["paused"] = True
        d["mixNow"] = None
        d["mixDeck"] = None
        d["expect"] = None
        d["unplayable"] = None
    deck_update(stop)
    reply = beatport_bridge({"type": "deck-reset"}, timeout=8) or {}
    mix_log("reset", {"closed": reply.get("closed", 0)})
    accounts_check()
    toast("The Deck is reset", "Press Play to start the song again", glyph="󰑓")


def beatport_open(url, play=False, focus=True):
    """Open a Beatport page in the Beatport app; the new window replaces the
    old one, so there's only ever one player. With play, the Baseline for
    Beatport extension (repo chrome/) presses the page's Play button. When
    the extension's bridge is up, the page loads in place instead. Without
    focus (the Deck playing a song by itself), a new window never takes you
    away from where you are."""
    if not BEATPORT_URL.match(url):
        sys.exit("Not a Beatport link.")
    if play:
        # Remember it, so a bare "play" can start it again later.
        state = load_state()
        state["beatportLast"] = url.split("#")[0]
        state["musicLast"] = {"service": "beatport", "url": url.split("#")[0]}
        save_state(state)
    # Load it in the Beatport tab that's already open, so nothing moves, then
    # press that page's own Play once it has loaded.
    reply = beatport_bridge({"type": "open", "url": url, "play": False})
    if (reply or {}).get("inPlace"):
        if play and not beatport_press_play(url):
            run("omarchy-osd", "-i", "󰀦", "-m", "Opened in Beatport, but couldn't press Play")
        return
    if reply is None and beatport_windows():
        # Beatport is open but the add-on isn't answering (Chrome dropped it once after a reboot).
        run("omarchy-osd", "-i", "󰀦", "-d", "4000",
            "-m", "Beatport add-on isn't running: reload it in chrome://extensions")
    if play:
        url = url.split("#")[0] + "#baseline-play"
    before = set(beatport_windows())
    here = active_workspace()
    subprocess.Popen(["/opt/google/chrome/google-chrome", "--profile-directory=Default", f"--app-id={BEATPORT_APP}",
                      f"--app-launch-url-for-shortcuts-menu-item={url}"],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    for _ in range(40):
        time.sleep(0.25)
        new = [a for a in beatport_windows() if a not in before]
        if new:
            for address in before:
                run("hyprctl", "dispatch", f'hl.dsp.window.close({{ window = "address:{address}" }})')
            if focus:
                run("hyprctl", "dispatch", f'hl.dsp.focus({{ window = "address:{new[0]}" }})')
            elif here is not None and active_workspace() != here:
                run("hyprctl", "dispatch", f'hl.dsp.focus({{ workspace = "{here}" }})')
            return
    if focus:
        run("hyprctl", "dispatch", 'hl.dsp.focus({ workspace = "6" })')
    elif here is not None and active_workspace() != here:
        run("hyprctl", "dispatch", f'hl.dsp.focus({{ workspace = "{here}" }})')


def active_workspace():
    """The workspace you're on (its number), or None."""
    try:
        return int(json.loads(out("hyprctl", "activeworkspace", "-j") or "{}")["id"])
    except (ValueError, KeyError, TypeError):
        return None


def beatport_pin_clipboard(settings):
    url = out("wl-paste", "--no-newline").strip()
    if not BEATPORT_URL.match(url):
        run("omarchy-osd", "-i", "󰀦", "-m", "Copy a Beatport link first")
        sys.exit("The clipboard doesn't hold a Beatport link.")
    pins = settings["beatport"]["pins"]
    if any(p["url"] == url for p in pins):
        return
    parts = [p for p in url.split("?")[0].split("/") if p and not p.isdigit()]
    name = parts[-1].replace("-", " ").title() if len(parts) > 2 else "Beatport"
    pins.append({"name": name[:40], "url": url})
    save(settings)
    run("omarchy-osd", "-i", "󰋑", "-m", f"Pinned {name[:40]}")


# ---------------------------------------------------------------- youtube music

YTM = "https://music.youtube.com"
YTM_CLASS = "chrome-music.youtube.com__-Default"
YTM_STATE = STATE.parent / "ytmusic.json"
YTM_ID = re.compile(r"^[A-Za-z0-9_-]{2,64}$")
YTM_KINDS = {"MUSIC_PAGE_TYPE_ARTIST": "artist", "MUSIC_PAGE_TYPE_ALBUM": "album",
             "MUSIC_PAGE_TYPE_PLAYLIST": "playlist", "MUSIC_PAGE_TYPE_AUDIOBOOK": "album"}


def ytm_call(endpoint, body):
    """YouTube Music's own web API, signed out (search needs no account)."""
    import urllib.request
    payload = {"context": {"client": {"clientName": "WEB_REMIX", "clientVersion": "1.20261118.01.00",
                                      "hl": "en", "gl": "GB"}}, **body}
    request = urllib.request.Request(f"{YTM}/youtubei/v1/{endpoint}?prettyPrint=false",
                                     data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json", "Origin": YTM,
                                              "Referer": YTM + "/", "User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(request, timeout=12) as response:
        return json.loads(response.read(4_000_000))


def _runs(obj):
    return "".join(r.get("text", "") for r in (obj or {}).get("runs", []))


def _find(obj, key):
    stack = [obj]
    while stack:
        o = stack.pop(0)
        if isinstance(o, dict):
            if key in o:
                return o[key]
            stack.extend(o.values())
        elif isinstance(o, list):
            stack.extend(o)
    return None


def _ytm_item(r, top=False):
    if top:
        title, subtitle = _runs(r.get("title")), _runs(r.get("subtitle"))
        nav = (r.get("title", {}).get("runs") or [{}])[0].get("navigationEndpoint") or {}
    else:
        cols = r.get("flexColumns", [])
        col = lambda n: _runs(cols[n]["musicResponsiveListItemFlexColumnRenderer"]["text"]) if len(cols) > n else ""
        title, subtitle = col(0), col(1)
        nav = r.get("navigationEndpoint") or {}
    browse = nav.get("browseEndpoint") or {}
    kind = YTM_KINDS.get(_find(browse, "pageType") or "", "")
    video = (r.get("playlistItemData") or {}).get("videoId") or (nav.get("watchEndpoint") or {}).get("videoId") or ""
    if not kind and video:
        kind = {"song": "song", "video": "video"}.get(subtitle.split(" • ")[0].strip().lower(), "")
    play = _find(r.get("overlay") or r.get("thumbnailOverlay") or {}, "watchPlaylistEndpoint") or {}
    playlist = play.get("playlistId") or ""
    browse_id = browse.get("browseId", "")
    if kind == "playlist" and not playlist and browse_id.startswith("VL"):
        playlist = browse_id[2:]
    if not kind or (kind in {"song", "video"} and not video) or (kind in {"album", "playlist"} and not playlist) \
            or (kind == "artist" and not browse_id):
        return None
    thumbs = _find(r.get("thumbnail") or {}, "thumbnails") or []
    return {"kind": kind, "title": title[:100], "subtitle": " • ".join(subtitle.split(" • ")[1:])[:120],
            "video": video, "playlist": playlist, "browse": browse_id,
            "thumb": thumbs[-1]["url"] if thumbs and str(thumbs[-1].get("url", "")).startswith("https://") else ""}


def ytm_search(query):
    """Songs, videos, albums, artists and playlists for a query, best first."""
    data = ytm_call("search", {"query": query[:200]})
    items = []
    try:
        sections = data["contents"]["tabbedSearchResultsRenderer"]["tabs"][0]["tabRenderer"]["content"][
            "sectionListRenderer"]["contents"]
    except (KeyError, IndexError, TypeError):
        return items
    for section in sections:
        if "musicCardShelfRenderer" in section:
            item = _ytm_item(section["musicCardShelfRenderer"], top=True)
            if item:
                items.append({**item, "top": True})
        for c in (section.get("itemSectionRenderer") or section.get("musicShelfRenderer") or {}).get("contents", []):
            if "musicResponsiveListItemRenderer" in c:
                item = _ytm_item(c["musicResponsiveListItemRenderer"])
                if item and not any(i["kind"] == item["kind"] and i["title"] == item["title"] for i in items):
                    items.append(item)
    return items[:40]


def ytm_rows(data):
    rows, stack = [], [data]
    while stack:
        o = stack.pop(0)
        if isinstance(o, dict):
            if isinstance(o.get("musicResponsiveListItemRenderer"), dict):
                rows.append(o["musicResponsiveListItemRenderer"])
                continue
            stack.extend(o.values())
        elif isinstance(o, list):
            stack.extend(o)
    return rows


def ytm_video_title(title, uploader):
    """An uploaded video's 'Artist - Song (Official Video) (1999)' as song and
    artist; anything else stays as it is, with the uploader as the artist."""
    title = re.sub(r"\s*[\(\[][^)\]]*\b(official|video|audio|lyrics?|visuali[sz]er|hd|hq|remaster(ed)?|\d{4})\b[^)\]]*[\)\]]",
                   "", title, flags=re.I).strip()
    if " - " in title:
        artist, song = (part.strip() for part in title.split(" - ", 1))
        if artist and song:
            return song, artist
    return title, uploader


def ytm_tracks(item, limit=200):
    """The songs of a YouTube Music playlist or album, in order:
    [{video, title, artist, album, thumb}]. Public ones are read signed out;
    your own private ones through the open YouTube Music window."""
    kind = item.get("kind")
    if kind == "playlist" and YTM_ID.match(str(item.get("playlist", ""))):
        browse = "VL" + item["playlist"]
    elif kind == "album" and re.fullmatch(r"MPRE[\w-]{4,60}", str(item.get("browse", ""))):
        browse = item["browse"]
    else:
        return []
    by = str(item.get("subtitle", "")).split(" • ")[0] if kind == "album" else ""
    tracks, seen = [], set()
    def take(data):
        for r in ytm_rows(data):
            video = (r.get("playlistItemData") or {}).get("videoId") or ""
            cols = r.get("flexColumns", [])
            col = lambda n: _runs(cols[n]["musicResponsiveListItemFlexColumnRenderer"]["text"]) if len(cols) > n else ""
            if not YTM_ID.match(video) or video in seen or not col(0):
                continue
            seen.add(video)
            thumbs = _find(r.get("thumbnail") or {}, "thumbnails") or []
            thumb = thumbs[-1]["url"] if thumbs and str(thumbs[-1].get("url", "")).startswith("https://") else item.get("thumb", "")
            title, artist = col(0), col(1) or by
            if kind == "playlist" and not col(2):
                title, artist = ytm_video_title(title, artist)
            tracks.append({"video": video, "title": title[:120], "artist": artist[:120],
                           "album": (item["title"] if kind == "album" else col(2))[:120], "thumb": thumb})
    try:
        data = ytm_call("browse", {"browseId": browse})
        take(data)
        for _ in range(6):          # the next pages of a long playlist
            token = (_find(data, "continuationCommand") or {}).get("token") or ""
            if len(tracks) >= limit or not token:
                break
            data = ytm_call("browse", {"continuation": token})
            take(data)
    except (OSError, ValueError):
        pass
    if not tracks:                  # private: ask the signed-in window
        reply = beatport_bridge({"type": "page", "site": "ytmusic", "op": {"type": "ytm-browse", "browseId": browse}},
                                timeout=15) or {}
        try:
            take(json.loads(reply.get("text") or ""))
        except ValueError:
            pass
    return tracks[:limit]


def ytm_url(item):
    kind = item.get("kind")
    for key in ("video", "playlist", "browse"):
        if item.get(key) and not YTM_ID.match(item[key]):
            sys.exit("Bad YouTube Music id.")
    if kind in {"song", "video"}:
        return f"{YTM}/watch?v={item['video']}"
    if kind in {"album", "playlist"}:
        return f"{YTM}/watch?list={item['playlist']}"
    if kind == "artist":
        return f"{YTM}/channel/{item['browse']}"
    sys.exit("Can't play that.")


def ytm_player_state():
    """'playing', 'paused' or '' from YouTube Music's own Play/Pause button."""
    reply = beatport_bridge({"type": "page", "site": "ytmusic", "op": {"type": "probe", "region": "any",
                             "filter": "^(Play|Pause)$"}}, timeout=3) or {}
    labels = {i.get("label") for i in reply.get("items", []) if i.get("y", 0) > reply.get("height", 0) - 160}
    return "playing" if "Pause" in labels else "paused" if "Play" in labels else ""


def ytm_play(item):
    """Play a search result in the YouTube Music window without moving you there."""
    url = ytm_url(item)
    state = load_state()
    state["musicLast"] = {"service": "ytmusic", "item": item}
    save_state(state)
    opened = False
    for attempt in range(30):
        reply = beatport_bridge({"type": "open", "url": url, "play": False})
        if reply is None:
            run("omarchy-osd", "-i", "󰀦", "-d", "4000",
                "-m", "Baseline's browser add-on isn't running: reload it in chrome://extensions")
            sys.exit("The add-on isn't answering.")
        if reply.get("inPlace"):
            opened = True
            break
        if attempt == 0:
            # No YouTube Music window yet: open the app (it lands on workspace 6).
            subprocess.Popen(["omarchy-launch-webapp", YTM + "/"], stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
        time.sleep(0.5)
    if not opened:
        sys.exit("YouTube Music didn't open.")
    time.sleep(2.5)
    if item["kind"] == "artist":
        # An artist's page: press its Shuffle (or Play) like you would.
        # The real button carries the label; its styled wrapper doesn't.
        beatport_bridge({"type": "page", "site": "ytmusic", "op": {"type": "click", "label": "^Shuffle$",
                         "region": "page", "wait": 8000}}, timeout=12)
    for _ in range(12):
        if ytm_player_state() == "playing":
            break
        time.sleep(0.5)
    else:
        # Didn't start on its own: press the player's Play once.
        if ytm_player_state() == "paused":
            beatport_bridge({"type": "page", "site": "ytmusic", "op": {"type": "click", "label": "^Play$",
                             "region": "bar", "wait": 2000}}, timeout=5)
    label = item["title"] + (f" ({item['kind']})" if item["kind"] in {"artist", "album", "playlist"} else "")
    run("omarchy-osd", "-i", "media-play", "-m", f"Playing {label[:60]}")
    print(f"Playing {label}")


def ytm_say(words):
    """Play the best YouTube Music match for something said or typed."""
    said = re.sub(r"\b(?:on|from|in|with)\s+(?:youtube music|yt music|you tube music|youtube)\b", " ", words, flags=re.I)
    said = re.sub(r"^\s*(?:please\s+)?(?:play|put on|start playing|listen to)\s+", "", said, flags=re.I)
    kind = None
    m = re.search(r"\b(?:the\s+)?(album|playlist|artist|song|track|video)\b\s*$", said, re.I) or \
        re.match(r"^\s*(?:the\s+)?(album|playlist|artist|song|track|video)\s+", said, re.I)
    if m:
        kind = {"track": "song"}.get(m.group(1).lower(), m.group(1).lower())
        said = (said[:m.start()] + " " + said[m.end():])
    query = " ".join(re.sub(r"^(?:some|the|my)\s+", "", said.strip(), flags=re.I).split())
    if not query:
        sys.exit("Say what to play.")
    # One of your own playlists, by name, first.
    for p in ytm_playlists() if kind in {None, "playlist"} else []:
        if song_key(p["name"]) == song_key(query) and YTM_ID.match(p["playlist"]):
            return ytm_play({"kind": "playlist", "title": p["name"], "playlist": p["playlist"], "video": "",
                             "browse": "", "subtitle": ""})
    try:
        items = ytm_search(query)
    except (OSError, ValueError):
        items = []
    if kind:
        items = [i for i in items if i["kind"] == kind] or items
    if items and confident(items[0], query):
        return ytm_play(items[0])
    suggest("ytmusic", query, items)


def ytm_playlists(refresh=False):
    """Your YouTube Music library playlists, asked for from the open YouTube
    Music window (signed in), kept in ytmusic.json for up to a day."""
    known = read_json(YTM_STATE, {})
    if not refresh and time.time() - known.get("updated", 0) < 86400:
        return known.get("playlists", [])
    reply = beatport_bridge({"type": "page", "site": "ytmusic",
                             "op": {"type": "ytm-browse", "browseId": "FEmusic_liked_playlists"}}, timeout=15) or {}
    try:
        data = json.loads(reply.get("text") or "")
    except ValueError:
        return known.get("playlists", [])
    playlists, stack = [], [data]
    while stack:
        o = stack.pop(0)
        if isinstance(o, dict):
            r = o.get("musicTwoRowItemRenderer")
            if isinstance(r, dict):
                browse = _find(r.get("navigationEndpoint") or {}, "browseId") or ""
                name = _runs(r.get("title"))
                if browse.startswith("VL") and name and YTM_ID.match(browse[2:]):
                    playlists.append({"name": "Liked music" if browse == "VLLM" else name[:60], "playlist": browse[2:]})
                continue
            stack.extend(o.values())
        elif isinstance(o, list):
            stack.extend(o)
    seen, unique = set(), []
    for p in playlists:
        if p["playlist"] not in seen:
            seen.add(p["playlist"])
            unique.append(p)
    write_atomic(YTM_STATE, json.dumps({"playlists": unique[:30], "updated": int(time.time())}, indent=2) + "\n")
    return unique[:30]


# ---------------------------------------------------------------- apple music

# Searched with Apple's public catalogue search (no account), played in the
# Apple Music web app through Apple's own player there (the add-on's
# "applemusic" request), so a whole album or the artist's top songs queue up.
AM = "https://music.apple.com"
AM_CLASS = "chrome-music.apple.com__-Default"
AM_SAID = re.compile(r"\b(?:on|from|in|with|using)\s+(?:apple music|apple|i ?tunes)\b|\bapple music\b", re.I)


AM_STOREFRONT = STATE.parent / "applemusic-storefront"


AM_CLASS = "chrome-music.apple.com__-Default"


def am_open_quietly(wait=25):
    """Open the Apple Music window on its own workspace without taking you
    there: whatever you were looking at stays in front."""
    def active():
        try:
            return json.loads(quiet_out("hyprctl", "activeworkspace", "-j") or "{}").get("id")
        except ValueError:
            return None
    def there():
        try:
            return any(c.get("class") == AM_CLASS for c in json.loads(quiet_out("hyprctl", "clients", "-j") or "[]"))
        except ValueError:
            return False
    if there():
        return True
    before = active()
    subprocess.Popen(["omarchy-launch-webapp", AM + "/"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)
    give_up = time.time() + wait
    while time.time() < give_up and not there():
        time.sleep(0.3)
    if before is not None and active() != before:
        quiet_out("hyprctl", "dispatch", f'hl.dsp.focus({{ workspace = "{int(before)}" }})')
    return there()


def am_country():
    """The catalogue to search: your Apple Music account's own storefront (the
    player says which; a song from another country's catalogue may not play),
    else your region's (en_GB: gb)."""
    try:
        front = AM_STOREFRONT.read_text().strip()
        if re.fullmatch(r"[a-z]{2}", front):
            return front
    except OSError:
        pass
    for var in ("LC_ALL", "LC_MESSAGES", "LANG"):
        m = re.match(r"^[a-z]{2,3}_([A-Z]{2})", os.environ.get(var, ""))
        if m:
            return m.group(1).lower()
    return "us"


AM_CACHE = CACHE / "afterlight/applemusic"


def am_lookup(params):
    """Apple's catalogue search or lookup. Answers are kept for a day (Apple
    allows only about 20 searches a minute), and a refusal waits and retries."""
    import urllib.error
    import urllib.parse
    import urllib.request
    query = urllib.parse.urlencode({**params, "country": am_country()})
    endpoint = "lookup" if "id" in params else "search"
    cached = AM_CACHE / (hashlib.sha256(f"{endpoint}?{query}".encode()).hexdigest()[:24] + ".json")
    try:
        if time.time() - cached.stat().st_mtime < 86400:
            return json.loads(cached.read_text())
    except (OSError, ValueError):
        pass
    request = urllib.request.Request(f"https://itunes.apple.com/{endpoint}?{query}", headers={"User-Agent": "Mozilla/5.0"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                results = json.loads(response.read(2_000_000)).get("results", [])
            break
        except urllib.error.HTTPError as error:
            if error.code not in {403, 429} or attempt == 2:
                raise
            time.sleep(2 + attempt * 3)
    AM_CACHE.mkdir(parents=True, exist_ok=True)
    write_atomic(cached, json.dumps(results))
    for stale in sorted(AM_CACHE.glob("*.json"), key=lambda f: f.stat().st_mtime)[:-400]:
        stale.unlink(missing_ok=True)
    return results


def am_songs(query, limit=10):
    """Songs only, in one call: for looking up songs Grok named."""
    return [{"kind": "song", "title": clean_text(t.get("trackName", ""), 100),
             "subtitle": clean_text(f"{t.get('artistName', '')} • {t.get('collectionName', '')}", 120),
             "id": str(t["trackId"]), "album": str(t.get("collectionId", "")), "thumb": am_art(t.get("artworkUrl100", ""))}
            for t in am_lookup({"term": query[:200], "media": "music", "entity": "song", "limit": limit})
            if t.get("trackId") and t.get("isStreamable", True)]


def am_art(url):
    return re.sub(r"/\d+x\d+bb\.", "/300x300bb.", url) if str(url).startswith("https://") else ""


def am_search(query):
    """Songs, albums and artists for a query, best first, as items like
    YouTube Music's: {kind, title, subtitle, id, album, thumb}."""
    query = query[:200]
    items = []
    try:
        songs = am_lookup({"term": query, "media": "music", "entity": "song", "limit": 12})
        albums = am_lookup({"term": query, "media": "music", "entity": "album", "limit": 6})
        artists = am_lookup({"term": query, "media": "music", "entity": "musicArtist", "limit": 3})
    except (OSError, ValueError):
        return items
    for a in artists:
        if a.get("artistId"):
            items.append({"kind": "artist", "title": clean_text(a.get("artistName", ""), 100),
                          "subtitle": clean_text(a.get("primaryGenreName", ""), 60), "id": str(a["artistId"]), "thumb": ""})
    for a in albums:
        if a.get("collectionId"):
            items.append({"kind": "album", "title": clean_text(a.get("collectionName", ""), 100),
                          "subtitle": clean_text(a.get("artistName", ""), 100), "id": str(a["collectionId"]),
                          "thumb": am_art(a.get("artworkUrl100", ""))})
    for t in songs:
        if t.get("trackId") and t.get("isStreamable", True):
            items.append({"kind": "song", "title": clean_text(t.get("trackName", ""), 100),
                          "subtitle": clean_text(f"{t.get('artistName', '')} • {t.get('collectionName', '')}", 120),
                          "id": str(t["trackId"]), "album": str(t.get("collectionId", "")),
                          "thumb": am_art(t.get("artworkUrl100", ""))})
    # Apple's own order within each kind; an artist first when the words are
    # just their name; live, remixed and karaoke takes last unless asked for.
    said = song_key(query)
    # An artist goes first only when it's the one the songs found are by: an
    # unknown band called "Get Lucky" doesn't beat Daft Punk's song.
    song_artists = {song_key(t.get("artistName", "")) for t in songs}
    extra = re.compile(r"\b(?:live|remix|karaoke|cover|instrumental|acoustic|sped up|slowed)\b", re.I)
    def rank(item):
        if item["kind"] == "artist":
            return 0 if song_key(item["title"]) == said and song_key(item["title"]) in song_artists else 3
        unwanted = bool(extra.search(item["title"])) and not extra.search(query)
        words = set(said.split())
        by = set(song_key(item["subtitle"].split(" • ")[0]).split())
        named = set(song_key(item["title"]).split()) <= words and (song_key(item["title"]) == said or bool(by & words))
        if item["kind"] == "album":     # a single is a song: the song comes first
            single = bool(re.search(r" - (?:Single|EP)$", item["title"]))
            # Named with its artist: the album. Its name alone: a song of that name first.
            return (0.5 if named and bool(by & words) and not single else 1.2 if named else 2) + unwanted * 2
        return (1 if named else 1.5) + unwanted * 2
    items.sort(key=rank)
    return items[:30]


def am_bridge(op, timeout=8):
    return beatport_bridge({"type": "applemusic", "op": op}, timeout=timeout)


AM_PLAYLIST = re.compile(r"^(pl\.[A-Za-z0-9.-]{1,80}|p\.[A-Za-z0-9]{1,40})$")


def am_playlists(query):
    """Apple Music playlists for a query: yours first (library), then Apple's
    and curators' (catalogue). Through Apple's own player in the page, so the
    Apple Music window has to be open and signed in."""
    reply = am_bridge({"action": "playlists", "term": query[:100]}, timeout=12) or {}
    out = []
    for p in reply.get("items") or []:
        if not isinstance(p, dict) or not AM_PLAYLIST.match(str(p.get("id", ""))):
            continue
        art = str(p.get("art", ""))
        out.append({"kind": "playlist", "id": str(p["id"]), "title": clean_text(str(p.get("name", "")), 100),
                    "subtitle": clean_text(str(p.get("curator", "")), 100), "mine": bool(p.get("library")),
                    "thumb": art if art.startswith("https://") else ""})
    return out[:100 if query == "*" else 20]


def am_playlist_tracks(playlist_id):
    """A playlist's songs, as catalogue songs (library songs not in the
    catalogue are left out: Sonos and the Deck can't play them)."""
    if not AM_PLAYLIST.match(str(playlist_id)):
        return []
    reply = am_bridge({"action": "tracks", "id": playlist_id}, timeout=25) or {}
    out = []
    for t in reply.get("items") or []:
        if isinstance(t, dict) and re.fullmatch(r"\d{1,15}", str(t.get("id", ""))):
            art = str(t.get("art", ""))
            out.append({"id": str(t["id"]), "title": str(t.get("title", "")), "artist": str(t.get("artist", "")),
                        "album_name": str(t.get("album", "")), "thumb": art if art.startswith("https://") else ""})
    return out[:300]


def am_now():
    """What the Apple Music app is playing, from its player: item, time,
    signed in. None when the app or add-on isn't there."""
    reply = am_bridge({"action": "now"}, timeout=3)
    front = str((reply or {}).get("storefront") or "")
    if re.fullmatch(r"[a-z]{2}", front) and front != am_country():
        AM_STOREFRONT.parent.mkdir(parents=True, exist_ok=True)
        write_atomic(AM_STOREFRONT, front + "\n")
    return reply if reply and reply.get("ok") else None


def am_play(item):
    """Play a search result in the Apple Music app without moving you there:
    a song plays within its album, so the album carries on after it."""
    kind = item.get("kind")
    ident = str(item.get("id", ""))
    if not re.fullmatch(r"\d{1,15}", ident) or kind not in {"song", "album", "artist"}:
        sys.exit("Bad Apple Music item.")
    if kind == "artist":
        tops = [t for t in am_lookup({"id": ident, "entity": "song", "limit": 25, "sort": "popular"})
                if t.get("wrapperType") == "track" and t.get("trackId")]
        op = {"action": "queue", "kind": "songs", "ids": [str(t["trackId"]) for t in tops]}
        if not op["ids"]:
            sys.exit("No songs for that artist.")
    elif kind == "song" and re.fullmatch(r"\d{1,15}", str(item.get("album", ""))):
        op = {"action": "queue", "kind": "album", "id": item["album"], "start": ident}
    else:
        op = {"action": "queue", "kind": kind, "id": ident}
    state = load_state()
    state["musicLast"] = {"service": "applemusic", "item": item}
    save_state(state)
    reply = None
    for attempt in range(40):
        reply = am_bridge(op, timeout=12)
        if reply is None and attempt == 0 and not Path(BEATPORT_SOCK).exists():
            run("omarchy-osd", "-i", "󰀦", "-d", "4000",
                "-m", "Baseline's browser add-on isn't running: reload it in chrome://extensions")
            sys.exit("The add-on isn't answering.")
        if reply and reply.get("ok"):
            break
        if reply and reply.get("error") == "signed out":
            run("omarchy-osd", "-i", "󰀦", "-d", "4000", "-m", "Sign in to Apple Music first")
            sys.exit("Apple Music is signed out.")
        if attempt == 0 and (not reply or reply.get("error") == "no Apple Music tab"):
            # No Apple Music window yet: open the app (it lands on workspace 6).
            subprocess.Popen(["omarchy-launch-webapp", AM + "/"], stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
        time.sleep(0.5)
    else:
        sys.exit("Apple Music didn't play it.")
    label = item.get("title", "") + (f" ({kind})" if kind in {"artist", "album"} else "")
    run("omarchy-osd", "-i", "media-play", "-m", f"Playing {label[:60]}")
    print(f"Playing {label}")


def am_say(words):
    """Play the best Apple Music match for something said or typed."""
    said = AM_SAID.sub(" ", words)
    said = re.sub(r"^\s*(?:please\s+)?(?:play|put on|start playing|listen to)\s+", "", said, flags=re.I)
    kind = None
    m = re.search(r"\b(?:the\s+)?(album|artist|song|track)\b\s*$", said, re.I) or \
        re.match(r"^\s*(?:the\s+)?(album|artist|song|track)\s+", said, re.I)
    if m:
        kind = {"track": "song"}.get(m.group(1).lower(), m.group(1).lower())
        said = said[:m.start()] + " " + said[m.end():]
    query = " ".join(re.sub(r"^(?:some|the|my)\s+", "", said.strip(), flags=re.I).split())
    if not query:
        sys.exit("Say what to play.")
    items = am_search(query)
    if kind:
        items = [i for i in items if i["kind"] == kind] or items
    if items and confident(items[0], query):
        return am_play(items[0])
    suggest("applemusic", query, items)


# ---------------------------------------------------------------- suggestions
# "Play …" plays only when the best match is clearly what was asked for.
# Otherwise nothing plays: the Player tab opens on suggestions, the closest
# matches at once and, a few seconds later, ideas from Grok's fast model
# (searched for on the same service, so each one plays). suggest.json holds them.
SUGGEST = STATE.parent / "suggest.json"
GROK_FAST = "grok-4.7-build-fast"
FILLER = {"the", "a", "an", "my", "some", "songs", "song", "music", "playlist", "please", "by", "from", "track",
          "tracks", "album", "artist", "on", "of", "for", "me", "by"}


MOODS = {"chill", "chilled", "relaxing", "relax", "calm", "sunset", "sunrise", "party", "workout", "gym", "focus",
         "study", "sleep", "sleepy", "happy", "sad", "upbeat", "dinner", "cooking", "morning", "evening", "night",
         "summer", "winter", "rainy", "rain", "background", "easy", "mellow", "dance", "something", "anything",
         "kitchen", "lounge", "vibes", "vibe", "mood", "good", "nice", "new", "fresh", "old", "classic", "hits"}


def confident(item, query):
    """Is this search result clearly what was asked for? The title is all
    said, and for a song or album the artist is said too (or nothing else is).
    A mood ("chill music", "something for dinner") is never a match: that's
    what suggestions are for."""
    said = set(song_key(query).split()) - FILLER
    if said and said <= MOODS:
        return False
    title = set(song_key(item.get("title", "")).split()) - FILLER
    if not said or not title or not title <= said:
        return False
    if item.get("kind") in {"artist", "playlist"}:
        return title == said
    by = set(song_key(str(item.get("subtitle", "")).split(" • ")[0]).split()) - FILLER
    rest = said - title - by
    return title == said or (bool(by & said) and len(rest) <= 1)


def suggest_write(value):
    write_atomic(SUGGEST, json.dumps({**value, "at": time.time()}) + "\n")


def suggest(service, query, items, open_tab=True):
    """No clear match: show the closest ones and ask Grok for more."""
    suggest_write({"service": service, "query": query[:120], "close": items[:6], "grok": [], "try": [],
                   "pending": bool(agent_for("fast"))})
    if open_tab:
        # The panel says it itself; a popup at the same moment would close it.
        run("omarchy-shell", "-q", "mortalfish.baseline", "openTab", "player")
    if agent_for("fast"):
        subprocess.Popen([str(REPO / "bin/afterlight"), "music", "grok", service, query[:200]],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
    print(f"No exact match for {query}: suggestions are in the Player tab")


CHAPTERS = ("Warm up", "Build", "Peak", "Wind down")


# ---- agents: which AI answers the music questions. Each job asks for a tier,
# not a model: fast (look-ups, quick ideas), scout (hunting for songs) and
# judge (taste and the night's shape, rarely). Your choice of agent per tier
# is in agents.json; each agent's model for a tier is below. The agents run
# as their own programs, signed in as you (Omarchy keeps them signed in),
# with every tool off but web search where a job needs it. Sonos control
# stays with Grok (its Sonos connection), whatever is picked here.

AGENTS_FILE = STATE.parent / "deck-agents.json"             # {"fast": "grok", "scout": "claude", "judge": "claude"}
AGENT_LOG = STATE.parent / "agent-calls.jsonl"      # each question: when, the job, agent, model, seconds, ok
AGENT_NOW = STATE.parent / "agents-now.json"        # the questions being worked on now (the Deck's waveform)
AGENT_TIERS = ("fast", "scout", "judge")
AGENT_MODELS = {
    "grok": {"fast": ("grok-4.7-build-fast", "low"), "scout": ("grok-4.7", "medium"), "judge": ("grok-4.7", "high")},
    "claude": {"fast": ("claude-haiku-5-5", "low"), "scout": ("claude-sonnet-5-5", "medium"),
               "judge": ("claude-opus-5-5", "high")},
    "codex": {"fast": ("gpt-6-luna", "low"), "scout": ("gpt-6.2-sol", "medium"), "judge": ("gpt-6.2-astra", "high")},
}
AGENT_NAMES = {"grok": "Grok", "claude": "Claude", "codex": "Codex"}
AGENT_LOG_KEEP = 2000           # questions remembered (for tryouts: which agent is quick, and right)


def agents_installed():
    return [a for a in AGENT_MODELS if shutil.which(a)]


def agent_choices():
    """The agent for each tier: yours, if it's installed; otherwise the fit one
    with the most allowance left (Grok, or whichever is there, to start)."""
    have = agents_installed()
    saved = read_json(AGENTS_FILE, {})
    saved = saved if isinstance(saved, dict) else {}
    default = "grok" if "grok" in have else (have[0] if have else None)
    record = agent_record() if len(have) > 1 and any(saved.get(t) not in have for t in AGENT_TIERS) else {}
    # Not chosen: the quickest agent that's fit for the job, by its record.
    choices = {tier: saved.get(tier) if saved.get(tier) in have else (agent_best(tier, have, record) or default)
               for tier in AGENT_TIERS}
    if saved.get("scout") == "mix" and len(have) > 1:
        choices["scout"] = "mix"
    return choices


def scout_agents(count):
    """Who digs: the scouts' agent for every angle, or with "mix", each
    installed agent in turn, so their notes come from different minds."""
    choice = agent_for("scout")
    if choice != "mix":
        return [choice] * count
    have = agents_installed()
    record = agent_record()
    # Mix leaves out an agent that's too slow or unreliable for digging
    # (it gets another try after a week).
    have = [a for a in have if agent_suited(a, "scout", record)] or have
    used = agent_allowance()
    have = [a for a in have if not agent_spent(a, used)] or have     # nor one whose allowance is nearly spent
    return [have[n % len(have)] for n in range(count)]


def agent_for(tier="fast"):
    return agent_choices().get(tier)


def agents_set(tier, agent):
    """Pick the agent for a tier (deck agents use <tier> <agent>)."""
    if tier not in AGENT_TIERS or (agent not in AGENT_MODELS and not (tier == "scout" and agent == "mix")):
        sys.exit(f"Usage: afterlight deck agents use {'|'.join(AGENT_TIERS)} {'|'.join(AGENT_MODELS)} (scouts: or mix)")
    if agent == "mix" and len(agents_installed()) < 2:
        sys.exit("Mixing scouts needs two agents installed.")
    if agent != "mix" and agent not in agents_installed():
        sys.exit(f"{AGENT_NAMES[agent]} isn't installed (omarchy agent account add {agent}).")
    saved = read_json(AGENTS_FILE, {})
    saved = saved if isinstance(saved, dict) else {}
    saved[tier] = agent
    write_atomic(AGENTS_FILE, json.dumps(saved) + "\n")


def agents_state():
    """For the Deck: what's installed, what's picked, and who's working now."""
    choices = agent_choices()
    return {"installed": agents_installed(), "use": choices,
            # with Mix, only those who'll dig (not one left out as slow, or nearly spent)
            "models": {tier: AGENT_MODELS[a][tier][0] if a in AGENT_MODELS else
                       " + ".join(AGENT_MODELS[b][tier][0] for b in dict.fromkeys(scout_agents(3)))
                       for tier, a in choices.items() if a},
            "now": agent_working(), "record": agent_record(), "prep": read_json(DECK_PREP, {}),
            "best": {tier: agent_best(tier, agents_installed()) for tier in AGENT_TIERS},
            "budget": AGENT_BUDGET, "used": agent_allowance(), "spent": AGENT_SPENT}


def agent_record(last=300):
    """How each agent has done lately, per tier, from the log: questions,
    seconds on average, and the share answered properly (for tryouts)."""
    try:
        lines = AGENT_LOG.read_text().splitlines()[-last:]
    except OSError:
        return {}
    record = {}
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if entry.get("agent") not in AGENT_MODELS or entry.get("tier") not in AGENT_TIERS:
            continue
        slot = record.setdefault(entry["agent"], {}).setdefault(entry["tier"], {"n": 0, "seconds": 0.0, "ok": 0, "last": 0})
        slot["n"] += 1
        slot["last"] = max(slot["last"], int(entry.get("at") or 0))
        slot["seconds"] += float(entry.get("seconds") or 0)
        slot["ok"] += bool(entry.get("ok"))
    for tiers in record.values():
        for tier, slot in tiers.items():
            slot["seconds"] = round(slot["seconds"] / slot["n"], 1)
            slot["ok"] = round(slot["ok"] / slot["n"], 2)
            slot["fit"] = agent_fit(slot, tier)
    return record


# How long each kind of job may take, on average, before an agent counts as
# too slow for it; and how often it must answer usably.
AGENT_BUDGET = {"fast": 30, "scout": 60, "judge": 120}
AGENT_RELIABLE = 0.6
AGENT_RETRY = 7 * 86400          # an agent left out gets another try after a week


def agent_fit(slot, tier):
    """"ok", "slow" or "unreliable" for a tier, from at least two questions
    (or one that ran past twice the time it's given: no need to wait twice)."""
    if not slot or (slot.get("n", 0) < 2 and slot.get("seconds", 0) <= 2 * AGENT_BUDGET[tier]):
        return "ok"
    if slot["ok"] < AGENT_RELIABLE:
        return "unreliable"
    return "slow" if slot["seconds"] > AGENT_BUDGET[tier] else "ok"


def agent_suited(agent, tier, record=None):
    """Fit for the job, or left out long enough to deserve another try."""
    slot = (record if record is not None else agent_record()).get(agent, {}).get(tier)
    return agent_fit(slot, tier) == "ok" or time.time() - (slot or {}).get("last", 0) > AGENT_RETRY


# Each agent runs on a subscription with a weekly allowance, and the quick
# ones cost the most of it; so speed only decides who's fit for a job, and the
# job goes to whoever has the most allowance left. One nearly spent sits out.
AGENT_ALLOWANCE = STATE.parent / "agent-allowance.json"      # {"at": t, "used": {"claude": 0.69, ...}}
AGENT_ALLOWANCE_FRESH = 600
AGENT_SPENT = 0.9


def agent_allowance():
    """How much of each agent's allowance is used ({agent: 0..1}, the fullest
    of its limits), from omarchy agent account list, kept ten minutes."""
    kept = read_json(AGENT_ALLOWANCE, {})
    if isinstance(kept, dict) and time.time() - float(kept.get("at") or 0) < AGENT_ALLOWANCE_FRESH:
        return kept.get("used") or {}
    used = {}
    try:
        listing = json.loads(subprocess.run(["omarchy", "agent", "account", "list", "--json"], capture_output=True,
                                            text=True, timeout=15).stdout or "[]")
        for provider in listing if isinstance(listing, list) else []:
            name = provider.get("provider")
            active = [a for a in provider.get("accounts") or [] if a.get("active")]
            limits = [float(x.get("percent") or 0) for a in active for x in a.get("limits") or []
                      if isinstance(x.get("percent"), (int, float))]
            if name in AGENT_MODELS and limits:
                used[name] = round(max(limits), 3)
    except (OSError, ValueError, subprocess.SubprocessError, AttributeError, TypeError):
        used = (kept or {}).get("used") or {} if isinstance(kept, dict) else {}
    write_atomic(AGENT_ALLOWANCE, json.dumps({"at": int(time.time()), "used": used}) + "\n")
    return used


def agent_spent(agent, used=None):
    return (agent_allowance() if used is None else used).get(agent, 0) >= AGENT_SPENT


def agent_best(tier, have, record=None, used=None):
    """Of the agents fit for a tier (quick and sound enough, by their record),
    the one with the most allowance left, or None. Grok first on a tie, then
    the quicker."""
    record = agent_record() if record is None else record
    used = agent_allowance() if used is None else used
    fit = [a for a in have if agent_fit(record.get(a, {}).get(tier), tier) == "ok"]
    fit = [a for a in fit if not agent_spent(a, used)] or fit
    timed = lambda a: (record.get(a, {}).get(tier) or {}).get("seconds") or AGENT_BUDGET[tier]
    left = lambda a: round(used.get(a, 0.5), 1)        # not known: taken as middling
    return min(fit, key=lambda a: (left(a), a != "grok", timed(a))) if fit else None


def agent_working():
    """The questions being worked on now: [{id, agent, tier, job, since}]."""
    now = read_list(AGENT_NOW)
    alive = []
    for item in now if isinstance(now, list) else []:
        if not isinstance(item, dict):
            continue
        try:
            os.kill(int(item.get("pid", 0)), 0)
        except (OSError, ValueError, TypeError):
            continue                    # its process is gone: it isn't working any more
        alive.append(item)
    return alive


def agent_note(add=None, done=None):
    """Add or take away a question in agents-now.json, one process at a time."""
    AGENT_NOW.parent.mkdir(parents=True, exist_ok=True)
    with open(AGENT_NOW.with_suffix(".lock"), "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        now = [i for i in agent_working() if i.get("id") != done]
        if add:
            now.append(add)
        write_atomic(AGENT_NOW, json.dumps(now) + "\n")


def agent_log(entry):
    AGENT_LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(AGENT_NOW.with_suffix(".lock"), "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            lines = AGENT_LOG.read_text().splitlines()[-(AGENT_LOG_KEEP - 1):]
        except OSError:
            lines = []
        write_atomic(AGENT_LOG, "\n".join(lines + [json.dumps(entry)]) + "\n")


def agent_command(agent, model, effort, prompt, web, turns, out):
    """The agent's own program, asked one question: no shell, no files, no
    MCP servers; web search and fetch only when the job needs them."""
    if agent == "grok":
        return ["grok", "-m", model, "--effort", effort, "--tools", "WebSearch,WebFetch" if web else "",
                *(["--allow", "WebSearch", "--allow", "WebFetch"] if web else []),
                "--deny", "MCPTool(*)", "--deny", "Bash", "--deny", "Edit", "--deny", "Write",
                "-p", prompt, "--max-turns", str(turns), "--no-auto-update"]
    if agent == "claude":
        return ["claude", "-p", prompt, "--model", model, "--effort", effort,
                "--tools=WebSearch,WebFetch" if web else "--tools=",
                *(["--allowedTools=WebSearch,WebFetch"] if web else []),
                "--strict-mcp-config", "--no-session-persistence", "--output-format", "text"]
    return ["codex", "exec", "--skip-git-repo-check", "--ephemeral", "-s", "read-only", "-m", model,
            "-c", f"model_reasoning_effort={effort}", *(["-c", 'web_search="live"'] if web else []),
            "-o", str(out), prompt]


def agent_ask(prompt, tier="fast", job="", web=False, timeout=60, turns=1, agent=None):
    """One question to the agent picked for this tier; its JSON answer (the
    first {...} in what it says) or None. Each question is noted while it's
    worked on (the Deck's waveform) and logged afterwards (tryouts)."""
    import secrets
    agent = agent or agent_for(tier)
    if not agent or not shutil.which(agent):
        return None
    model, effort = AGENT_MODELS[agent][tier]
    workdir = STATE.parent / "agent-music"
    workdir.mkdir(parents=True, exist_ok=True)
    qid = secrets.token_hex(4)
    out = workdir / f"answer-{qid}.txt"
    started = time.time()
    agent_note(add={"id": qid, "pid": os.getpid(), "agent": agent, "tier": tier, "job": job, "since": started})
    value, text = None, ""
    try:
        result = subprocess.run(agent_command(agent, model, effort, prompt, web, turns, out), cwd=workdir,
                                capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
        text = out.read_text() if agent == "codex" and out.is_file() else result.stdout
        value = agent_json(text)
    except (OSError, subprocess.SubprocessError, ValueError):
        value = None
    finally:
        out.unlink(missing_ok=True)
        agent_note(done=qid)
        agent_log({"at": int(started), "job": job, "agent": agent, "model": model, "tier": tier, "web": web,
                   "seconds": round(time.time() - started, 1), "ok": isinstance(value, dict), "chars": len(text)})
    return value if isinstance(value, dict) else None


def agent_json(text):
    """The JSON object in an agent's answer, or None. Agents wrap it in a code
    fence or a sentence, or mention {braces} around it: each { is tried in
    turn, and the biggest object that parses wins."""
    decoder, best, at = json.JSONDecoder(), None, text.find("{")
    while at != -1:
        try:
            value, end = decoder.raw_decode(text, at)
            if isinstance(value, dict) and (best is None or end - at > best[1]):
                best = (value, end - at)
        except ValueError:
            pass
        at = text.find("{", at + 1)
    return best[0] if best else None


def grok_ideas(query, ask=None, count=6, timeout=45, shape=False, mix=False, job="ideas"):
    """Songs that fit what was asked, and searches to try, from the fast
    agent with every tool off: {"songs": [{"t", "a", "w"}], "q": [...]}."""
    ask = ask or (f"Someone asked to play: «{query.replace('»', '')[:200]}». There was no exact match.")
    song = '{"t":"title","a":"artist","w":"why it fits, max 30 chars"' + (',"e":7,"c":"Build"' if shape else "") \
        + (',"e":7,"b":118,"k":"8A"' if mix and not shape else "") + "}"
    prompt = (f"Answer from your own knowledge; use no tools. Music helper. {ask} Reply with ONLY compact JSON, no prose: "
              '{"songs":[' + song + '],"q":["search phrase"]} '
              f"with {count} real, findable songs that fit (or the song they most likely meant first) and 3 short searches."
              + (' "e" is the song\'s energy from 1 (calm) to 10 (peak); "c" is its chapter of the set, one of '
                 '"Warm up", "Build", "Peak", "Wind down".' if shape else "")
              + (' "e" is its energy from 1 (calm) to 10 (peak), "b" its tempo in BPM and "k" its key on the Camelot wheel '
                 '(1A to 12B): rough is fine, don\'t deliberate.' if mix else ""))
    # Every tool off: it answers from what it knows.
    value = agent_ask(prompt, tier="fast", job=job, timeout=timeout)
    if value is None:
        return {"songs": [], "q": []}
    songs = [{"t": clean_text(str(x.get("t", "")), 100), "a": clean_text(str(x.get("a", "")), 100),
              "w": clean_text(str(x.get("w", "")), 40),
              "e": x["e"] if isinstance(x.get("e"), int) and 1 <= x["e"] <= 10 else 0,
              "c": x["c"] if x.get("c") in CHAPTERS else "",
              "b": x["b"] if isinstance(x.get("b"), (int, float)) and 50 <= x["b"] <= 220 else 0,
              "k": x["k"] if camelot_ok(x.get("k")) else ""}
             for x in value.get("songs", []) if isinstance(x, dict) and x.get("t")][:max(8, count + 4)]
    searches = [clean_text(str(q), 60) for q in value.get("q", []) if isinstance(q, str) and q.strip()][:4]
    return {"songs": songs, "q": searches}


ODD_VERSIONS = ("live", "instrumental", "karaoke", "acapella", "a cappella", "tribute", "cover", "8-bit", "lullaby")


def dj_version_rank(title, asked=""):
    """How well a Beatport version suits mixing, best first: an extended mix
    (0), an original or club mix (1), anything else (2), a radio or short
    edit (3), unless that's what was asked for."""
    t, a = title.lower(), asked.lower()
    if re.search(r"\b(radio|short|single)\b|\bedit\)", t) and not re.search(r"\bedit\b|\bradio\b", a) and "extended" not in t:
        return 3
    if "extended" in t:
        return 0
    if re.search(r"\b(original|club)\b", t):
        return 1
    return 2


def find_songs(service, ideas):
    """Each of Grok's ideas looked up on the service at once: [(idea, best song or None)]."""
    from concurrent.futures import ThreadPoolExecutor
    search = am_songs if service == "applemusic" else beatport_search_tracks if service == "beatport" else ytm_search
    def look(idea):
        try:
            results = [i for i in search(f"{idea['t']} {idea['a']}")
                       if isinstance(i, dict) and i.get("kind") == "song" and isinstance(i.get("title"), str)
                       and not i.get("preview")]          # a track that only plays its preview here is no use in a set
        except (OSError, ValueError, KeyError, TypeError, AttributeError):     # one odd search doesn't sink a set
            return idea, None
        same = [i for i in results if song_key(i["title"]) == song_key(idea["t"])]
        # The version people know first: not a live take, instrumental or karaoke one, unless that was asked for.
        odd = lambda i: any(w in i["title"].lower() and w not in idea["t"].lower() for w in ODD_VERSIONS)
        same.sort(key=odd)
        if service == "beatport":
            # For the decks: the version made to be mixed (its long intro and
            # outro), not the radio edit, unless an edit was asked for.
            same.sort(key=lambda i: (odd(i), dj_version_rank(i["title"], idea["t"])))
        artist = set(song_key(idea["a"]).split())
        by = lambda i: set(song_key(str(i.get("subtitle", "")).split(" • ")[0]).split())
        # The artist Grok named, not a cover or a tribute act.
        return idea, next((i for i in same if artist & by(i)), None) or (same[0] if same and not artist else None)
    with ThreadPoolExecutor(max_workers=3 if service in {"applemusic", "beatport"} else 6) as pool:
        return list(pool.map(look, ideas))


def grok_suggest(service, query):
    """Fill in Grok's ideas, each found on the service so it plays."""
    ideas = grok_ideas(query, job="suggest")
    found = []
    for idea, match in find_songs(service, ideas["songs"]):
        if match and not any(f.get("id", f.get("video")) == match.get("id", match.get("video")) for f in found):
            found.append({**match, "why": idea["w"]})
    current = read_json(SUGGEST, {})
    if current.get("query") != query[:120] or current.get("service") != service:
        return      # a newer search has taken over
    current.update(grok=found, pending=False, **{"try": ideas["q"]})
    suggest_write(current)


# ---------------------------------------------------------------- the deck
# The Deck: a set of songs from YouTube Music and Apple Music you arrange by
# hand (the Deck window), played on the laptop or in a Sonos room.
#   deck.json      the set: now, up next, played, pinned, where it plays
#   deck-now.json  where the song is (time, length, playing), for the window
# On the laptop, songs play one at a time in their own app and a watcher
# (`afterlight deck run`, started on play) starts the next when one ends; if
# you start something else yourself, the Deck steps back. In a Sonos room the
# set becomes the room's queue (Apple Music songs, added by their catalogue
# number), so the speaker plays it gaplessly and the watcher follows along.
DECK = STATE.parent / "deck.json"
DECK_NOW = STATE.parent / "deck-now.json"
DECK_LOCK = STATE.parent / "deck.lock"
DECK_RUN_LOCK = STATE.parent / "deck-run.lock"
DECK_MIX_LOCK = STATE.parent / "deck-mix.lock"
DECK_DETAILS = STATE.parent / "deck-details.json"     # each song's length, tempo, key and energy
DECK_DETAILS_LOCK = STATE.parent / "deck-details.lock"
DECK_UNDO = STATE.parent / "deck-undo.json"           # the set before each of the last changes
DECK_SETS = STATE.parent / "deck-sets.json"           # sets you saved
DECK_EMPTY = {"now": None, "set": [], "played": [], "pinned": [], "where": {"kind": "laptop"}, "playing": False,
              "paused": False, "sleep": None, "crossfade": True, "mixes": True, "mixStyle": None, "mixBars": 0, "mixView": "overlap", "mixTempo": "own", "mixPicks": {},
              "mixNow": None, "mixDeck": None, "primed": None,
              "autodj": False, "autodjAt": 0, "handoff": "",
              "pushed": [], "pushedFrom": 1, "expect": None, "was": None, "updated": 0,
              "lock": False, "requests": [], "guests": None, "requestsAuto": False, "votes": {}, "lastCall": 0,
              "shaped": [], "smoothed": [], "voice": True, "spoken": [], "voiceUntil": 0, "voicePrep": {}, "voiceName": "",
              "micViz": False, "speaking": None, "asks": [], "awoke": False, "phoneSeen": 0, "ready": None,
              "recapAt": 0, "closedAt": 0, "skipped": [], "direction": "", "toward": None,
              "autoTidy": True, "autodjSettle": None, "autodjBusy": None, "softSkip": True, "unplayable": None, "silent": None, "batteryWarned": 0, "setGen": 0,
              "roomStream": True, "roomSwitch": None}
APPLE_SID = 204                 # Apple Music's service number on Sonos
DECK_HISTORY = 300              # songs kept in what's played (a whole night)
SONOS_AHEAD = 30                # songs put in a room's queue at a time (topped up as it plays)
DECK_SERVICES = {"applemusic", "ytmusic", "beatport"}
DECK_SERVICE_NAMES = {"applemusic": "Apple Music", "ytmusic": "YouTube Music", "beatport": "Beatport"}


def deck_read():
    value = read_json(DECK, {})
    deck = copy.deepcopy(DECK_EMPTY)
    if isinstance(value, dict):
        deck.update({k: v for k, v in value.items() if k in DECK_EMPTY})
    deck["set"] = [i for i in deck["set"] if isinstance(i, dict) and i.get("uid")][:300]
    deck["played"] = [i for i in deck["played"] if isinstance(i, dict) and i.get("uid")][-DECK_HISTORY:]
    return deck


def deck_update(change):
    """Read, change and write deck.json under a lock (the window and the
    watcher both write it). Returns what change returned."""
    DECK.parent.mkdir(parents=True, exist_ok=True)
    with open(DECK_LOCK, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        deck = deck_read()
        coming = deck_mix_coming(deck)
        result = change(deck)
        deck_mix_hold(deck, coming)
        deck["updated"] = time.time()
        write_atomic(DECK, json.dumps(deck) + "\n")
    return result


def deck_mix_coming(deck):
    """The song a mix is bringing in right now (lined up on the other deck, or
    already heard), or None."""
    mix = deck.get("mixNow") or {}
    if mix.get("stage") not in {"cueing", "mixing"} or mix.get("from") != (deck.get("now") or {}).get("uid"):
        return None
    return next((song for song in deck.get("set") or [] if song.get("uid") == mix.get("to")), None)


def deck_mix_hold(deck, coming):
    """Whatever was just done to the set (a song added next, a shuffle, a
    shape, one taken out), the song a mix is bringing in stays where it is,
    first: it's on the other deck already, and when it takes over the Deck
    has to find it there. (Before this, a song added *next* mid-mix went in
    ahead of it: the new song played while the Deck still showed the old.)
    Only while that mix is still the one under way."""
    if not coming or deck_mix_coming({**deck, "set": [coming]}) is None:
        return
    rest = [song for song in deck.get("set") or [] if song.get("uid") != coming["uid"]]
    if not deck.get("set") or deck["set"][0].get("uid") != coming["uid"]:
        deck["set"] = [coming] + rest


def deck_item(service, item):
    """A search result as a Deck song: checked ids, plain text."""
    if service not in DECK_SERVICES or not isinstance(item, dict):
        sys.exit("Only YouTube Music and Apple Music songs go in the Deck for now.")
    subtitle = str(item.get("subtitle", "")).split(" • ")
    song = {"uid": os.urandom(4).hex(), "service": service, "title": clean_text(str(item.get("title", "")), 120),
            "artist": clean_text(str(item.get("artist") or subtitle[0]), 120),
            "album": clean_text(str(item.get("album_name") or (subtitle[1] if len(subtitle) > 1 else "")), 120),
            "thumb": str(item.get("thumb", "")) if str(item.get("thumb", "")).startswith("https://") else ""}
    if re.fullmatch(r"\d{1,2}(:\d{2}){1,2}", song["album"]):
        song["album"] = ""                  # YouTube Music's search puts the length where the album goes
    if item.get("from"):                    # picked out of a playlist or album you opened
        song["from"] = clean_text(str(item["from"]), 80)
    if service == "applemusic":
        if not re.fullmatch(r"\d{1,15}", str(item.get("id", ""))):
            sys.exit("Bad Apple Music song.")
        song["id"] = str(item["id"])
    elif service == "beatport":
        if not re.fullmatch(r"\d{1,12}", str(item.get("id", ""))):
            sys.exit("Bad Beatport track.")
        song["id"] = str(item["id"])
        song["slug"] = re.sub(r"[^a-z0-9-]+", "", str(item.get("slug", "")).lower())[:120] or "track"
        known = {k: item[k] for k in ("bpm", "length") if isinstance(item.get(k), (int, float)) and item[k] > 0}
        if camelot_ok(item.get("key")):
            known["key"] = item["key"]
        if item.get("preview"):
            known["preview"] = True
        if known:
            deck_details_note(song, **known)
    else:
        if not YTM_ID.match(str(item.get("video", ""))):
            sys.exit("Bad YouTube Music song.")
        song["video"] = str(item["video"])
    return song


def deck_expand(service, item):
    """A song is one song; an album or playlist is its songs, in order, each
    remembering where it came from."""
    songs = deck_expand_songs(service, item)
    if item.get("kind") in {"album", "playlist"}:
        origin = clean_text(str(item.get("title", "")), 60)
        for song in songs:
            song["from"] = origin
    return songs


def deck_expand_songs(service, item):
    if service == "applemusic" and item.get("kind") == "album" and re.fullmatch(r"\d{1,15}", str(item.get("id", ""))):
        tracks = [t for t in am_lookup({"id": item["id"], "entity": "song", "limit": 60})
                  if t.get("wrapperType") == "track" and t.get("trackId")]
        tracks.sort(key=lambda t: (t.get("discNumber", 1), t.get("trackNumber", 0)))
        return [deck_item(service, {"id": t["trackId"], "title": t.get("trackName", ""), "artist": t.get("artistName", ""),
                                    "album_name": t.get("collectionName", ""), "thumb": am_art(t.get("artworkUrl100", ""))})
                for t in tracks]
    if service == "applemusic" and item.get("kind") == "playlist":
        return [deck_item(service, t) for t in am_playlist_tracks(item.get("id", ""))]
    if service == "beatport" and item.get("kind") == "playlist":
        return [deck_item(service, t) for t in beatport_playlist_tracks(str(item.get("url", "")))]
    if service == "ytmusic" and item.get("kind") in {"playlist", "album"}:
        return [deck_item(service, {**t, "album_name": t["album"]}) for t in ytm_tracks(item)]
    if item.get("kind") not in {"song", "video"}:
        sys.exit("Add songs, albums or playlists to the Deck.")
    return [deck_item(service, item)]


# ---- Sonos: Apple Music songs straight into a room's queue

def sonos_apple_sn(refresh=False):
    """Your Apple Music account's number on Sonos, read from any room's queue
    or favourites that holds an Apple Music song (it's in every one of them)."""
    cache = read_json(SONOS_CACHE, {})
    if cache.get("appleSn") and not refresh:
        return str(cache["appleSn"])
    for room in sonos_rooms():
        for folder in ("Q:0", "FV:2"):
            reply = sonos_call(room["ip"], "ContentDirectory", "Browse", {
                "ObjectID": folder, "BrowseFlag": "BrowseDirectChildren", "Filter": "*", "StartingIndex": 0,
                "RequestedCount": 100, "SortCriteria": ""}, timeout=4) or {}
            m = re.search(rf"sid={APPLE_SID}&(?:amp;)?flags=\d+&(?:amp;)?sn=(\d+)", reply.get("Result") or "")
            if m:
                cache["appleSn"] = m.group(1)
                write_atomic(SONOS_CACHE, json.dumps(cache) + "\n")
                return m.group(1)
    return ""


def sonos_apple_uri(song_id, sn):
    uri = f"x-sonos-http:song%3a{song_id}.mp4?sid={APPLE_SID}&flags=8232&sn={sn}"
    service = APPLE_SID * 256 + 7
    meta = ('<DIDL-Lite xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/" '
            'xmlns:r="urn:schemas-rinconnetworks-com:metadata-1-0/" xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/">'
            f'<item id="10032020song%3a{song_id}" parentID="" restricted="true"><dc:title></dc:title>'
            '<upnp:class>object.item.audioItem.musicTrack</upnp:class>'
            f'<desc id="cdudn" nameSpace="urn:schemas-rinconnetworks-com:metadata-1-0/">SA_RINCON{service}_X_#Svc{service}-0-Token</desc>'
            '</item></DIDL-Lite>')
    return uri, meta


def deck_apple_id(song):
    """The Apple Music song for a Deck song: its own, or a YouTube Music song
    found on Apple Music by title and artist (remembered on the song)."""
    if song.get("service") == "applemusic":
        return song.get("id", "")
    if song.get("am") is not None:
        return song["am"]
    try:
        found = am_songs(f"{re.sub(r'[(\[][^)\]]*[)\]]', '', song['title']).strip()} {song['artist']}")
    except (OSError, ValueError):
        return ""
    match = next((i for i in found if song_key(i["title"]) == song_key(song["title"])), None)
    song["am"] = match["id"] if match else ""
    return song["am"]


def deck_sonos_add(ip, song, sn):
    """One Deck song onto the end of a room's queue. True if it went on."""
    apple = deck_apple_id(song)
    if not apple:
        return False
    uri, meta = sonos_apple_uri(apple, sn)
    return sonos_call(ip, "AVTransport", "AddURIToQueue", {"InstanceID": 0, "EnqueuedURI": uri, "EnqueuedURIMetaData": meta,
                                                           "DesiredFirstTrackNumberEnqueued": 0, "EnqueueAsNext": 0},
                      timeout=6) is not None


def deck_sonos_push(room, songs, sn, start_at=0):
    """Make the first song (that Apple Music has) the room's queue and play it
    from start_at seconds, straight away; the songs after it are added in the
    background (deck_sonos_soon). Returns the uids queued."""
    ip = room["ip"]
    sonos_call(ip, "AVTransport", "RemoveAllTracksFromQueue", {"InstanceID": 0}, timeout=5)
    pushed = []
    for song in songs[:SONOS_AHEAD + 1]:
        if deck_sonos_add(ip, song, sn):
            pushed.append(song["uid"])
            break
    if not pushed:
        return []
    sonos_call(ip, "AVTransport", "SetAVTransportURI", {"InstanceID": 0, "CurrentURI": f"x-rincon-queue:{room['id']}#0",
                                                       "CurrentURIMetaData": ""})
    sonos_call(ip, "AVTransport", "Seek", {"InstanceID": 0, "Unit": "TRACK_NR", "Target": 1})
    if start_at > 2:
        sonos_call(ip, "AVTransport", "Seek", {"InstanceID": 0, "Unit": "REL_TIME", "Target": hms(start_at)})
    sonos_call(ip, "AVTransport", "Play", {"InstanceID": 0, "Speed": 1})
    sonos_call(ip, "GroupRenderingControl", "SetGroupMute", {"InstanceID": 0, "DesiredMute": 0}, timeout=3)
    return pushed


def deck_sonos_plan(pushed, pushed_from, current, now_uid, wanted):
    """What to change in a room's queue so that after the song it's on come
    the wanted songs (uids, in order): (keep, add). keep is how many queued
    songs after the current one are already right; the rest after them go,
    and add goes on the end. Only what differs is touched."""
    at = current - pushed_from
    if not (0 <= at < len(pushed)) or pushed[at] != now_uid:
        return 0, list(wanted)          # the queue isn't what we think: redo what follows
    queued = pushed[at + 1:]
    keep = 0
    while keep < len(queued) and keep < len(wanted) and queued[keep] == wanted[keep]:
        keep += 1
    return keep, list(wanted[keep:])


def deck_sonos_sync():
    """Bring the room's queue in line with the set, after the song it's on:
    only the songs that differ are taken off or added. Runs outside the Deck's
    lock (one at a time), so pausing or skipping never waits for it."""
    DECK.parent.mkdir(parents=True, exist_ok=True)
    with open(DECK.with_name("deck-sonos.lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        while True:                         # again while asked again meanwhile
            try:
                DECK.with_name("deck-sonos.again").unlink()
            except FileNotFoundError:
                return
            deck_sonos_sync_once()


def deck_sonos_sync_once():
    """One pass of deck_sonos_sync."""
    deck = deck_read()
    room = deck_queue_room(deck)
    if not room or not deck["playing"] or not deck.get("now") or deck_switch_pending(deck):
        return
    if (deck.get("voiceUntil") or 0) > time.time():
        return                              # saying a dedication: the room isn't on its queue; deck_say syncs after
    ip, sn = room["ip"], sonos_apple_sn()
    if not sn:
        return
    position = sonos_call(ip, "AVTransport", "GetPositionInfo", {"InstanceID": 0}) or {}
    total = int((sonos_call(ip, "AVTransport", "GetMediaInfo", {"InstanceID": 0}) or {}).get("NrTracks") or 0)
    current = int(position.get("Track") or 1)
    at = current - (deck.get("pushedFrom") or 1)
    if 0 <= at < len(deck["pushed"]) and deck["pushed"][at] != deck["now"]["uid"]:
        return                              # the room moved on; the watcher catches up, then this runs again
    wanted = [x for x in deck_queue_run(deck, deck["set"]) if deck_apple_id(x)][:SONOS_AHEAD]
    keep, add = deck_sonos_plan(deck["pushed"], deck.get("pushedFrom") or 1, current, deck["now"]["uid"],
                                [x["uid"] for x in wanted])
    if total > current + keep:
        sonos_call(ip, "AVTransport", "RemoveTrackRangeFromQueue", {"InstanceID": 0, "UpdateID": 0,
                                                                   "StartingIndex": current + keep + 1,
                                                                   "NumberOfTracks": total - current - keep}, timeout=5)
    pushed = [deck["now"]["uid"]] + (deck["pushed"][at + 1:at + 1 + keep] if keep else [])
    by_uid = {x["uid"]: x for x in wanted}
    for uid in add:
        if deck_sonos_add(ip, by_uid[uid], sn):
            pushed.append(uid)
    def record(d):
        # Only if nothing restarted the room's queue meanwhile (a skip, a new
        # room): then this pass is stale, and the next one puts it right.
        if (d.get("now") or {}).get("uid") == deck["now"]["uid"] and d.get("pushed") == deck["pushed"] \
                and d.get("pushedFrom") == deck.get("pushedFrom"):
            d.update(pushed=pushed, pushedFrom=current)
            return True
        return False
    if not deck_update(record):
        DECK.with_name("deck-sonos.again").touch()


def deck_sonos_soon():
    """deck_sonos_sync in the background: one at a time; asked while one
    runs, that one goes round again."""
    DECK.parent.mkdir(parents=True, exist_ok=True)
    DECK.with_name("deck-sonos.again").touch()
    try:
        with open(DECK.with_name("deck-sonos.lock"), "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return
    subprocess.Popen([str(REPO / "bin/afterlight"), "deck", "sonos-sync"], stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


# ---- the live stream: songs Sonos can't play itself (Beatport, YouTube
# Music) play in Chrome on the laptop into a silent output, and the room plays
# what that output hears as an endless MP3 stream, like a radio station. Apple
# Music songs still go into the room's own queue. Nothing is ever saved: the
# server keeps only the last few seconds in memory, and only the home
# network can reach it. A room runs a few seconds behind the laptop.

DECK_STREAM_SINK = "baseline_sonos"
DECK_STREAM_PORT = 8766             # its own port; until the firewall allows it, the guest page's when that's free
DECK_STREAM_STATE = STATE.parent / "deck-stream.json"
DECK_STREAM_LAG = 4.5               # seconds a room runs behind the laptop, until the server has measured it
DECK_STREAM_RING = 10.0             # seconds kept, so a room switching over starts at once, from the song's start
DECK_STREAM_MARK = STATE.parent / "deck-stream-mark"    # when the laptop started the song a room is about to join
DECK_STREAM_QUEUE_EARLY = 2.0       # a queued song takes about this long to start: switch that much sooner
DECK_STREAM_CATCH = 1.5             # seconds spent catching Chrome's sound as a streamed song starts
DECK_STREAM_PREROLL = {"beatport": 8.0, "ytmusic": 6.0}     # started this long before the room's song ends
DECK_STREAM_APPS = ("chrome", "chromium", "pw-play")         # what the room hears: the music and spoken dedications
QUEUE_SERVICES = {"applemusic"}     # Sonos plays these itself, from its queue


def deck_streams(deck, song):
    """Does this song reach a Sonos room through the live stream (rather
    than the room's queue)? Only with the stream on (deck room-stream)."""
    return bool(song) and deck.get("roomStream", True) and song.get("service") not in QUEUE_SERVICES


def deck_queue_room(deck):
    """The room, when the playing song is in its queue; None on the laptop
    or while the room plays the live stream (the laptop plays the song)."""
    room = deck_where_room(deck)
    return None if room and deck_streams(deck, deck.get("now")) else room


def deck_queue_run(deck, songs):
    """The songs from the start that go in a room's queue, up to the first
    that streams: the room plays those, then switches over."""
    run = []
    for song in songs:
        if deck_streams(deck, song):
            break
        run.append(song)
    return run


def ufw_allows(port):
    """Can the home network reach this port? (No firewall, or a rule for it.)"""
    if quiet_out("systemctl", "is-active", "ufw").strip() != "active":
        return True
    try:
        rules = Path("/etc/ufw/user.rules").read_text()
    except OSError:
        return False
    return bool(re.search(rf"--dport {port}\b.*-j ACCEPT", rules))


def deck_stream_info():
    """The running stream server ({pid, port, token}) or None."""
    info = read_json(DECK_STREAM_STATE, {})
    pid = info.get("pid") if isinstance(info, dict) else None
    try:
        alive = isinstance(pid, int) and pid > 1 and "deck stream" in Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode()
    except OSError:
        alive = False
    return info if alive and info.get("ready") else None


def deck_stream_ensure(wait=6):
    """Start the stream server if it isn't running; its info, or None."""
    info = deck_stream_info()
    if info:
        return info
    subprocess.Popen([str(REPO / "bin/afterlight"), "deck", "stream"], stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    end = time.time() + wait
    while time.time() < end:
        time.sleep(0.25)
        info = deck_stream_info()
        if info:
            return info
    return None


def deck_stream_lag(info=None):
    """How far behind the laptop the room is (what the server measured)."""
    info = info or deck_stream_info() or {}
    lag = info.get("lag")
    return float(lag) if isinstance(lag, (int, float)) and 1 <= lag <= 15 else DECK_STREAM_LAG


def deck_stream_soon():
    """Have the stream server running before a streamed song is due (it
    takes a few seconds to start), without waiting for it."""
    if not deck_stream_info():
        subprocess.Popen([str(REPO / "bin/afterlight"), "deck", "stream"], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


def deck_stream_uri(info):
    return f"x-rincon-mp3radio://{lan_address()}:{info['port']}/live/{info['token']}.mp3"


def deck_room_on_live(room, info=None):
    info = info or deck_stream_info()
    uri = (sonos_call(room["ip"], "AVTransport", "GetMediaInfo", {"InstanceID": 0}) or {}).get("CurrentURI", "")
    return bool(info) and uri.endswith(f"/live/{info['token']}.mp3")


def deck_room_live(room, info):
    """Point the room at the live stream and play it."""
    didl = ('<DIDL-Lite xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/" '
            'xmlns:r="urn:schemas-rinconnetworks-com:metadata-1-0/" xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/">'
            '<item id="R:0/0/0" parentID="R:0/0" restricted="true"><dc:title>Baseline</dc:title>'
            '<upnp:class>object.item.audioItem.audioBroadcast</upnp:class>'
            '<desc id="cdudn" nameSpace="urn:schemas-rinconnetworks-com:metadata-1-0/">SA_RINCON65031_</desc></item></DIDL-Lite>')
    sonos_call(room["ip"], "AVTransport", "SetAVTransportURI", {"InstanceID": 0, "CurrentURI": deck_stream_uri(info),
                                                               "CurrentURIMetaData": didl}, timeout=6)
    sonos_call(room["ip"], "AVTransport", "Play", {"InstanceID": 0, "Speed": 1}, timeout=6)
    sonos_call(room["ip"], "GroupRenderingControl", "SetGroupMute", {"InstanceID": 0, "DesiredMute": 0}, timeout=3)


def deck_room_switch_soon(d, to, after):
    """Switch the room (to the live stream, or to its queue) in a few seconds,
    in the background: when the laptop starts a song ahead of the room, or
    the room still has the end of a streamed song to play."""
    uid = (d.get("now") or {}).get("uid", "")
    d["roomSwitch"] = {"to": to, "uid": uid, "at": time.time() + after}
    subprocess.Popen([str(REPO / "bin/afterlight"), "deck", "room-switch", to, uid, f"{after:.2f}"], stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


def deck_room_switch(to, uid, after):
    """deck room-switch: wait, then switch the room, if the Deck is still on
    that song in that room."""
    time.sleep(max(0.0, min(after, 20.0)))
    def switch(d):
        pending = d.get("roomSwitch") or {}
        room = deck_where_room(d)
        if pending.get("uid") != uid or pending.get("to") != to or not room or (d.get("now") or {}).get("uid") != uid:
            return
        d["roomSwitch"] = None
        if to == "live":
            info = deck_stream_ensure()
            if info:
                deck_room_live(room, info)
        elif to == "queue":
            sn = sonos_apple_sn()
            if sn and d.get("playing"):
                d["pushed"] = deck_sonos_push(room, deck_queue_run(d, [d["now"]] + d["set"]), sn)
                d["pushedFrom"] = 1
                deck_sonos_soon()
        elif to == "unmute":
            sonos_call(room["ip"], "GroupRenderingControl", "SetGroupMute", {"InstanceID": 0, "DesiredMute": 0}, timeout=3)
    deck_update(switch)


def deck_switch_pending(deck):
    """A room switch is waiting (or just happened): the room isn't where the
    Deck's song is yet, so don't follow it meanwhile."""
    pending = deck.get("roomSwitch") or {}
    return bool(pending) and time.time() < pending.get("at", 0) + 4


def pactl_json(*what):
    try:
        return json.loads(subprocess.run(["pactl", "-f", "json", *what], capture_output=True, text=True, timeout=4).stdout or "[]")
    except (OSError, subprocess.SubprocessError, ValueError):
        return []


def deck_stream_route(sink, back=None):
    """Send what the room should hear (Chrome, spoken dedications) to the
    silent output; with back, return it all to that output."""
    target = back or sink
    index = next((s.get("index") for s in pactl_json("list", "sinks") if s.get("name") == target), None)
    cueing = (read_json(DECK_CUE, {}) or {}).get("stream")
    for item in pactl_json("list", "sink-inputs"):
        if item.get("index") == cueing:
            continue            # listening ahead in headphones: never the room's
        props = item.get("properties") or {}
        app = f"{props.get('application.process.binary', '')} {props.get('application.name', '')}".lower()
        if any(name in app for name in DECK_STREAM_APPS) and item.get("sink") != index:
            subprocess.run(["pactl", "move-sink-input", str(item["index"]), target], capture_output=True, timeout=4)


def deck_stream_serve():
    """deck stream: the live stream server. One at a time; it ends itself
    when the Deck stops needing it, and puts the sound back."""
    import http.server
    import queue as queues
    import secrets
    import socket
    import socketserver
    import threading
    with open(STATE.parent / "deck-stream.lock", "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        def free(port):
            with socket.socket() as s:
                try:
                    s.bind(("0.0.0.0", port))
                    return True
                except OSError:
                    return False
        port = DECK_STREAM_PORT if ufw_allows(DECK_STREAM_PORT) and free(DECK_STREAM_PORT) \
            else DECK_GUESTS_PORT if free(DECK_GUESTS_PORT) else None
        if port is None:
            toast("The room can't hear the laptop", f"Let the home network reach port {DECK_STREAM_PORT}: "
                  f"sudo ufw allow from 192.168.0.0/16 to any port {DECK_STREAM_PORT} proto tcp", glyph="󰀦")
            return
        sinks = {s.get("name"): s for s in pactl_json("list", "sinks")}
        module = None
        if DECK_STREAM_SINK not in sinks:
            module = quiet_out("pactl", "load-module", "module-null-sink", f"sink_name={DECK_STREAM_SINK}",
                               "sink_properties=device.description=Baseline-Sonos").strip()
        encoder = subprocess.Popen(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "pulse", "-fragment_size", "4096",
                                    "-i", f"{DECK_STREAM_SINK}.monitor", "-ac", "2", "-ar", "44100", "-c:a", "libmp3lame",
                                    "-b:a", "320k", "-write_xing", "0", "-flush_packets", "1", "-f", "mp3", "pipe:1"],
                                   stdout=subprocess.PIPE, stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        token = secrets.token_hex(8)
        ring, listeners, guard = [], [], threading.Lock()
        last_client = [time.time()]
        title = ["Baseline"]
        lag = [DECK_STREAM_LAG]

        def pump():
            while True:
                chunk = encoder.stdout.read1(4096)
                if not chunk:
                    return
                now = time.time()
                with guard:
                    ring.append((now, chunk))
                    while ring and now - ring[0][0] > DECK_STREAM_RING:
                        ring.pop(0)
                    for q in listeners:
                        try:
                            q.put_nowait(chunk)
                        except queues.Full:
                            pass
        threading.Thread(target=pump, daemon=True).start()

        class Live(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.0"      # no length, not chunked: Sonos plays it as radio
            server_version = "Baseline"
            sys_version = ""

            def log_message(self, *args):
                pass

            def do_GET(self):
                if self.path.split("?")[0] != f"/live/{token}.mp3":
                    self.send_response(404)
                    self.end_headers()
                    return
                icy = self.headers.get("Icy-MetaData") == "1"
                self.send_response(200)
                self.send_header("Content-Type", "audio/mpeg")
                self.send_header("icy-name", "Baseline")
                if icy:
                    self.send_header("icy-metaint", "16000")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                q = queues.Queue(maxsize=4000)
                try:
                    mark = float(DECK_STREAM_MARK.read_text())
                except (OSError, ValueError):
                    mark = 0
                now = time.time()
                # A room joining a song the laptop has just started hears it
                # from its start (sent at once, so it starts straight away);
                # otherwise the last few seconds, for a quick start.
                since = mark - 0.3 if 0 < now - mark < DECK_STREAM_RING else now - 3
                with guard:
                    burst = [(at, chunk) for at, chunk in ring if at >= since]
                    for _, chunk in burst:
                        q.put_nowait(chunk)
                    listeners.append(q)
                lag[0] = round(now - (burst[0][0] if burst else now) + 1.0, 1)
                write_atomic(DECK_STREAM_STATE, json.dumps({"pid": os.getpid(), "port": port, "token": token,
                                                            "ready": True, "lag": max(lag[0], 2.0)}) + "\n")
                until, said = 16000, None
                try:
                    while True:
                        data = q.get(timeout=15)
                        last_client[0] = time.time()
                        while data:
                            if not icy:
                                self.wfile.write(data)
                                break
                            part, data = data[:until], data[until:]
                            self.wfile.write(part)
                            until -= len(part)
                            if until == 0:
                                until = 16000
                                if title[0] != said:
                                    said = title[0]
                                    text = f"StreamTitle='{said.replace(chr(39), '’')[:200]}';".encode()
                                    text += b"\0" * (-len(text) % 16)
                                    self.wfile.write(bytes([len(text) // 16]) + text)
                                else:
                                    self.wfile.write(b"\0")
                except (OSError, queues.Empty):
                    pass
                finally:
                    with guard:
                        if q in listeners:
                            listeners.remove(q)
                    last_client[0] = time.time()

        class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
            daemon_threads = True
            allow_reuse_address = True

        server = Server(("0.0.0.0", port), Live)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        write_atomic(DECK_STREAM_STATE, json.dumps({"pid": os.getpid(), "port": port, "token": token, "ready": True}) + "\n")
        idle_since = None
        try:
            while encoder.poll() is None:
                deck = deck_read()
                room = deck_where_room(deck)
                song = deck.get("now") or {}
                if song:
                    title[0] = f"{song.get('artist', '')} - {song.get('title', '')}".strip(" -")
                streaming = bool(room) and deck_streams(deck, song)
                if streaming:
                    deck_stream_route(DECK_STREAM_SINK)
                # Done: the Deck left the room, or a minute with nothing to stream and no room listening.
                busy = streaming and (deck.get("playing") or deck.get("paused"))
                with guard:
                    heard = bool(listeners)
                if not room:
                    break
                idle_since = None if busy or heard else (idle_since or time.time())
                if idle_since and time.time() - idle_since > 60:
                    break
                time.sleep(1)
        finally:
            write_atomic(DECK_STREAM_STATE, json.dumps({"pid": 0}) + "\n")
            server.shutdown()
            encoder.terminate()
            back = quiet_out("pactl", "get-default-sink").strip()
            if back and back != DECK_STREAM_SINK:
                deck_stream_route(DECK_STREAM_SINK, back=back)
            if module and module.isdigit():
                quiet_out("pactl", "unload-module", module)


# ---- playing

def deck_where_room(deck):
    where = deck.get("where") or {}
    if where.get("kind") != "sonos":
        return None
    return next((r for r in sonos_rooms() if r["id"] == where.get("room")), None)


def deck_play_laptop(song, start_at=0):
    """Start one song in its app on the laptop. False when its app said it
    couldn't play it (only Apple Music says so)."""
    if song["service"] == "beatport":
        # Load the track's page now; press its Play in the background, so the
        # Deck isn't held up while the page loads.
        if not beatport_ready():
            return "signed out"
        url = beatport_track_url(song)
        beatport_open(url, focus=False)
        subprocess.Popen([str(REPO / "bin/afterlight"), "beatport", "press", url], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        return
    if song["service"] == "applemusic":
        # Put next in Apple's player ahead of time (deck_prime_next): it's loaded,
        # so a skip brings it in without the second or two a fresh load takes;
        # or the player has already run on into it by itself.
        if not start_at and (deck_read().get("primed") or {}).get("id") == str(song.get("id")):
            here = am_bridge({"action": "now"}, timeout=4) or {}
            if str((here.get("item") or {}).get("id")) != str(song["id"]):
                here = am_bridge({"action": "next"}, timeout=6) or {}
            if here.get("ok") and str((here.get("item") or {}).get("id")) == str(song["id"]):
                if not here.get("playing"):
                    am_bridge({"action": "play"}, timeout=4)
                return
        reply, give_up, refused = None, time.time() + 25, 0
        for attempt in range(30):
            reply = am_bridge({"action": "queue", "kind": "song", "id": song["id"]}, timeout=12)
            if (reply and reply.get("ok")) or time.time() > give_up:
                break
            # The tab answered but wouldn't take this song (gone from Apple
            # Music, or not in this country): trying for longer won't help.
            refused += bool(reply) and reply.get("error") not in {"no Apple Music tab", "signed out"}
            if refused >= 3:
                break
            if attempt == 0 and (not reply or reply.get("error") == "no Apple Music tab"):
                threading.Thread(target=am_open_quietly, daemon=True).start()
                give_up = time.time() + 40          # the window has to open first
            time.sleep(0.5)
        if not (reply and reply.get("ok")) and refused:
            # Maybe it's another country's catalogue number: the same song in
            # your own Apple Music, by title and artist.
            other = deck_apple_id({"title": song.get("title", ""), "artist": song.get("artist", "")})
            if other and other != str(song.get("id")):
                reply = am_bridge({"action": "queue", "kind": "song", "id": other}, timeout=12)
                if reply and reply.get("ok"):
                    song["id"] = other
        if not (reply and reply.get("ok")):
            note = STATE.parent / "deck-errors.log"
            with open(note, "a") as log:
                log.write(json.dumps({"at": int(time.time()), "song": song.get("id"), "title": song["title"][:80],
                                      "reply": reply}, default=str)[:600] + "\n")
            return False
        if start_at > 2:
            am_bridge({"action": "seek", "seconds": start_at}, timeout=4)
    else:
        with open(os.devnull, "w") as quiet, contextlib.redirect_stdout(quiet):
            ytm_play({"kind": "song", "video": song["video"], "title": song["title"], "playlist": "", "browse": "",
                      "subtitle": ""})
    return True


def deck_status(deck):
    """Where the playing song is: {time, length, playing}, from its player."""
    room = deck_queue_room(deck)
    if room:
        position = sonos_call(room["ip"], "AVTransport", "GetPositionInfo", {"InstanceID": 0}) or {}
        state = (sonos_call(room["ip"], "AVTransport", "GetTransportInfo", {"InstanceID": 0}) or {}).get("CurrentTransportState", "")
        def secs(text):
            try:
                h, m, s = (int(x) for x in text.split(":"))
                return h * 3600 + m * 60 + s
            except ValueError:
                return 0
        return {"time": secs(position.get("RelTime", "")), "length": secs(position.get("TrackDuration", "")),
                "playing": state in {"PLAYING", "TRANSITIONING"}, "track": int(position.get("Track") or 0)}
    song = deck.get("now") or {}
    if song.get("service") == "applemusic":
        reached = am_now()
        now = reached or {}
        item = now.get("item") or {}
        return {"time": now.get("time", 0), "length": now.get("duration", 0), "playing": bool(now.get("playing")),
                "id": str(item.get("id", "")), "title": str(item.get("title", "")), "reach": reached is not None}
    if song.get("service") == "beatport":
        # The page's own player says best (the system's view of Chrome lags a
        # seek); after a mix the song may be on either deck.
        look = mix_op(deck.get("mixDeck") or "a", {"type": "look"}, timeout=4)
        if look.get("ok") and look.get("duration"):
            length = deck_mix_song(song).get("length")
            right = not length or abs(look["duration"] - length) <= MIX_LENGTH_SLACK
            return {"time": int(look.get("time", 0)), "length": int(look["duration"]), "playing": not look.get("paused"),
                    "title": look.get("title") or (song["title"] if right else ""), "reach": True}
    reached = laptop_track()
    track = reached or {}
    return {"time": track.get("position", 0), "length": sane_length(track.get("length", 0)), "playing": bool(track.get("playing")),
            "title": track.get("title", ""), "reach": reached is not None}


# ---- Mixing: one Beatport song into the next, like a DJ. Two decks in
# Chrome (the Beatport app window and a small window of its own, see the
# add-on's mixer.js): the next song is cued on the idle deck, its beats
# lined up with the playing one's, and both are shaped on one clock (EQ,
# filters, level; the tempo matched with the key held) over a phrase. The
# sound goes wherever the laptop's does, the live stream to a room too.

MIX_WORKSPACE = "baseline-deck"   # the hidden workspace the second deck's window sits on
MIX_RATE_MAX = 0.06            # tempo matched (keylocked) up to 6%; past that, a cut on the downbeat
MIX_KILL = -26                 # dB: a band "off"
MIX_TAIL = 2.0                 # seconds of the outgoing song kept clear after a mix
MIX_LISTEN = 16                # seconds each deck is heard for, to find its beats
MIX_LISTEN_KNOWN = 8           # ...or half as long, when their tempo is already known and only where they fall is wanted
MIX_LENGTH_SLACK = 4           # seconds a song's length may differ from the catalogue's
MIX_SURE = 0.35                # how clearly the kicks must fold onto the beat to blend on it
MIX_FAIR_TEMPO = 0.012         # ...or half as clearly, with the tempo heard within 1.2% of the catalogue's
MIX_SURE_PLACE = 0.5           # ...and this clearly for where they fall to be taken as known (fainter, it was
                               # heard up to half a beat out)
MIX_SURE_TEMPO = 0.7           # ...and this clearly for a tempo that isn't the catalogue's to be believed


MIX_STYLES = ("swap", "beat", "smooth", "filter", "cut")
MIX_LENGTHS = (0, 8, 16, 32)      # bars; 0 = as suits the songs


def mix_style(a, b):
    """The style that suits song a into song b (each with bpm, key): a bass
    swap when the keys mix, a filter when they clash, a cut when the tempos
    are too far apart to match."""
    ta, tb = a.get("bpm") or 0, b.get("bpm") or 0
    if not ta or not tb or abs(ta / tb - 1) > MIX_RATE_MAX:
        return "cut"
    return "swap" if keys_fit(a.get("key"), b.get("key")) else "filter"


def mix_bars(a, b, style, bars=0):
    """How long a mix runs, in bars: the length asked for, else a long one
    between two extended mixes (made to be mixed: long intros and outros),
    shorter otherwise. A cut is always 4."""
    if style == "cut":
        return 4
    if bars in MIX_LENGTHS[1:]:
        return bars
    extended = all("extended" in str(x.get("title", "")).lower() for x in (a, b))
    return 16 if style == "filter" or not extended else 32


def mix_lanes(style, seconds, beat):
    """Each deck's moves for a style over a mix of that many seconds: per
    control, [seconds from the start, value] (gain 0-1, low/mid/high dB,
    hp/lp Hz), and when the new song takes over (its bass in)."""
    k, half, s = MIX_KILL, seconds / 2, seconds
    if style == "swap":
        # Bass swap: the new song's top creeps in, the basses trade places
        # on the halfway downbeat (never two at once), the old song's top goes.
        # Mids trade a little either side of the swap, so two songs at once
        # never come out louder than one.
        a = {"low": [[half - beat / 2, 0], [half, k]], "mid": [[s * 0.25, 0], [half, -4], [s * 0.9, -10]],
             "high": [[half, 0], [s * 0.9, -12]], "gain": [[s * 0.7, 1], [s, 0]]}
        b = {"gain": [[0, 0], [s * 0.25, 1]], "low": [[0, k], [half - beat / 2, k], [half, 0]],
             "mid": [[0, -10], [half, -2], [s * 0.75, 0]], "high": [[0, -10], [half, 0]]}
        return a, b, half
    if style == "beat":
        # Beat first: a hint of the new song's hats, then its kick and bass
        # take over a quarter of the way in, under the old song's melody,
        # and the rest of it crossfades in slowly after.
        q = s * 0.25
        a = {"low": [[q - beat / 2, 0], [q, k]], "mid": [[s * 0.4, 0], [s * 0.95, -20]],
             "high": [[s * 0.4, 0], [s * 0.95, -20]], "gain": [[s * 0.8, 1], [s, 0]]}
        b = {"gain": [[0, 0], [q * 0.5, 1]], "low": [[0, k], [q - beat / 2, k], [q, 0]],
             "mid": [[0, k], [q, k], [s * 0.85, 0]], "high": [[0, -26], [q, -14], [s * 0.85, 0]]}
        return a, b, q
    if style == "smooth":
        # Smooth fade: one long crossfade, the basses handing over gently in the middle.
        a = {"gain": [[s * 0.25, 1], [s, 0]], "low": [[s * 0.35, 0], [s * 0.6, k]]}
        b = {"gain": [[0, 0], [s * 0.75, 1]], "low": [[0, k], [s * 0.4, k], [s * 0.65, 0]]}
        return a, b, half
    if style == "filter":
        # Filter: the old song thins out through a rising high-pass while the new one comes up under it.
        # The sweep sings a little as it rises (resonance), the way a DJ
        # mixer's filter does.
        a = {"hp": [[0, 10], [s * 0.85, 900]], "hpq": [[0, 0.9], [s * 0.5, 2.2], [s * 0.85, 3]],
             "low": [[half - beat / 2, 0], [half, k]], "gain": [[s * 0.75, 1], [s, 0]]}
        b = {"gain": [[0, 0], [half, 1]], "low": [[0, k], [half - beat / 2, k], [half, 0]]}
        return a, b, half
    # Cut: the old song closes down through a low-pass, its last bar fed into
    # an echo that rings on in time after it's gone; the new one lands on the downbeat.
    a = {"lp": [[0, 22000], [s, 320]], "lpq": [[0, 0.9], [s, 2]], "gain": [[s * 0.4, 1], [s - 0.03, 0.55], [s, 0]],
         "echo": [[s - 4 * beat, 0], [s - 0.03, 0.8], [s, 0]]}
    b = {"gain": [[s - 0.02, 0], [s, 1]]}          # silent through its pre-roll, then in on the downbeat
    return a, b, s


# ---- Two voices at once: a song singing over another is the clash a DJ
# avoids most. The hearing says how much of the voice's band moves off the
# beat (instruments repeat on it; a singer doesn't), and the title helps
# ("feat.", a vocal mix; a dub or instrumental hasn't one). When both songs
# likely sing where they meet, the mids trade places sooner and deeper, so
# only one voice is ever up front.

MIX_VOICE = 0.6                # the voice's band this far off the beat: someone's singing (provisional)
MIX_VOICE_TITLE = re.compile(r"\b(feat\.?|ft\.|vocal|vox)\b", re.I)
MIX_NO_VOICE_TITLE = re.compile(r"\b(dub|instrumental|tool|beats?)\b(?![^()]*\bvocal)", re.I)


def mix_sings(song, grid):
    """Does song likely sing where it was heard? True, False, or None (can't tell)."""
    title = str(song.get("title", ""))
    if MIX_NO_VOICE_TITLE.search(title):
        return False
    heard = (grid or {}).get("voice")
    if isinstance(heard, (int, float)) and heard >= MIX_VOICE:
        return True
    if MIX_VOICE_TITLE.search(title):
        return True
    return False if isinstance(heard, (int, float)) else None


def mix_vocal_guard(style, lanes, seconds):
    """A plan's lanes with the mids traded so only one voice is up front."""
    k, s, half = MIX_KILL, seconds, seconds / 2
    mids = {"swap": ([[s * 0.2, 0], [half, -10], [s * 0.8, -18]], [[0, -14], [half, -6], [s * 0.8, 0]]),
            "beat": ([[s * 0.3, 0], [s * 0.6, -20]], [[0, k], [s * 0.6, k], [s * 0.9, 0]]),
            "smooth": ([[s * 0.25, 0], [half, -14]], [[0, -14], [half, -14], [s * 0.75, 0]]),
            "filter": ([[s * 0.3, 0], [s * 0.6, -12]], [[0, -10], [s * 0.55, -10], [s * 0.8, 0]])}
    if style not in mids:
        return lanes
    a, b = mids[style]
    return {"a": {**lanes["a"], "mid": a}, "b": {**lanes["b"], "mid": b}}


def png_heights(data):
    """A waveform picture (a PNG, as Beatport draws one per track): per
    column, how much of its height is drawn, 0-1. None if it isn't a PNG
    this reads (8-bit or less, not interlaced)."""
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    pos, idat, trns, head = 8, b"", b"", None
    while pos + 8 <= len(data):
        n, kind = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + n]
        pos += 12 + n
        if kind == b"IHDR":
            head = struct.unpack(">IIBBBBB", body)
        elif kind == b"IDAT":
            idat += body
        elif kind == b"tRNS":
            trns = body
    if not head:
        return None
    w, h, depth, ct, _, _, interlace = head
    chans = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(ct)
    if not chans or depth > 8 or interlace or not 0 < w <= 4000 or not 0 < h <= 1000:
        return None
    try:
        raw = zlib.decompress(idat)
    except zlib.error:
        return None
    stride, bpp = (w * depth * chans + 7) // 8, max(1, depth * chans // 8)
    if len(raw) < h * (stride + 1):
        return None
    def drawn(line, x):
        if ct in (0, 3):
            v = (line[x * depth // 8] >> (8 - depth - (x * depth) % 8)) & ((1 << depth) - 1)
            return (trns[v] if v < len(trns) else 255) > 127 if ct == 3 else v > 0
        return line[(x + 1) * chans - 1] > 127 if ct in (4, 6) else any(line[x * 3:x * 3 + 3])
    counts, prev = [0] * w, bytearray(stride)
    for y in range(h):
        p = y * (stride + 1)
        f, line = raw[p], bytearray(raw[p + 1:p + 1 + stride])
        for i in range(stride):
            a, b, c = (line[i - bpp] if i >= bpp else 0), prev[i], (prev[i - bpp] if i >= bpp else 0)
            if f == 1:
                line[i] = (line[i] + a) & 255
            elif f == 2:
                line[i] = (line[i] + b) & 255
            elif f == 3:
                line[i] = (line[i] + (a + b) // 2) & 255
            elif f == 4:
                pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                line[i] = (line[i] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        for x in range(w):
            counts[x] += drawn(line, x)
        prev = line
    return [c / h for c in counts]


def song_shape(heights, length, bpm):
    """Where a dance song's sections turn, from its waveform: "outro", when
    the body ends and the drawn-out ending a DJ mixes over begins, and
    "lift", the first lift after the intro (its drop), and "turns", the
    breakdowns in its last stretch (more places a DJ could mix out). Seconds
    into the song, on 8-bar blocks from its start (the mix snaps them to
    the beats it hears), or None (empty) where there's no clear one."""
    nothing = {"outro": None, "lift": None, "turns": []}
    if not heights or not length or not bpm or length < 120:
        return nothing
    block = 8 * 4 * 60 / bpm
    def level(t0, t1):
        a, b = int(max(0, t0) / length * len(heights)), int(min(length, t1) / length * len(heights))
        return sum(heights[a:b]) / (b - a) if b > a else 0
    edges = [i * block for i in range(1, int(length // block) + 1)]
    blocks = sorted(level(t - block, t) for t in edges)
    body = blocks[len(blocks) * 3 // 4] if blocks else 0           # how full the song is when it's going
    if body <= 0:
        return nothing
    outro = None
    for t in reversed(edges):
        if t < length * 0.6 or length - t < block:
            continue
        two = (level(t - 2 * block, t - block), level(t - block, t))
        after = level(t, length - 4)
        if after <= 0.85 * sum(two) / 2 and min(two) >= 0.8 * body:     # full right up to it, thinner after
            outro = round(t, 1)
            break
    turns = []
    for t in edges:
        if t < length * 0.6 or t >= (outro or length - block):     # a song is played well over half way
            continue
        two = (level(t - 2 * block, t - block), level(t - block, t))
        if level(t, t + block) <= 0.8 * sum(two) / 2 and min(two) >= 0.8 * body:
            turns.append(round(t, 1))
    lift = None
    for t in edges:
        if t > length * 0.4:
            break
        before, after = level(t - block, t), level(t, t + block)
        if after >= 1.2 * before and after >= 0.8 * body:
            lift = round(t, 1)
            break
    return {"outro": outro, "lift": lift, "turns": turns}


def mix_points(details, uid):
    """Where this play of a song mixes, picked from its shape so mixes
    don't all fall the same way, the same each time it's asked (seeded by
    the song's place in the set): "out", where the next song takes over
    (mostly its outro, sometimes a breakdown, sometimes just near the end:
    None), and "land", where in it the takeover lands when it comes in
    (its lift, so the drop hits there; or None, its whole intro)."""
    pick = random.Random(f"{uid}:mix")
    outs = ([(details["outro"], 5)] if details.get("outro") else []) \
        + [(t, 1.5) for t in (details.get("turns") or [])[-3:]] + [(None, 2)]
    out = pick.choices([o for o, _ in outs], weights=[w for _, w in outs])[0]
    land = details.get("lift") if details.get("lift") and pick.random() < 0.6 else None
    return {"out": out, "land": land}


def mix_plan(a, b, length_a, offset_a, offset_b, beat_a=None, beat_b=None, style=None, bars=0, soonest=None,
             notbefore=None):
    """How song a goes into song b: the style, how many bars, where in a it
    starts (on a phrase), where b comes in (its first beat), b's tempo
    (a's, keylocked), how long it lasts, when b takes over, and the lanes
    (mix_lanes). beat_a and beat_b are the beats as heard (seconds); the
    catalogue's tempo is only the fallback, as it's often rounded. style
    and bars force them (else they suit the songs). None when a is too
    short to mix out of. soonest (seconds into a) asks for the first 8-bar
    phrase from then instead of the last one before the end: Mix now.

    Otherwise it mixes like a DJ when the songs' shapes are known
    (mix_points): the new song takes over at a["out"], the point picked in
    the old one (its outro, or a breakdown), on the phrase, shortening the
    mix if a long one wouldn't fit; and with b["land"] it comes in far
    enough into its intro that its lift lands right there too. notbefore
    (seconds into a) is the earliest the mix can start."""
    beat_a = beat_a or 60 / (a.get("bpm") or b.get("bpm") or 120)
    beat_b = beat_b or 60 / (b.get("bpm") or 60 / beat_a)
    style = style if style in MIX_STYLES else mix_style({**a, "bpm": 60 / beat_a}, {**b, "bpm": 60 / beat_b})
    beat = beat_a
    bar = 4 * beat
    phrase, eight = 16 * bar, 8 * bar
    rate = round(beat_b / beat_a, 5) if style != "cut" else 1.0
    def fit(n):
        """A mix of n bars: (n, seconds, lanes a, lanes b, swap, the usual
        start: the last phrase it fits before the end, the latest start)."""
        seconds = n * bar
        last = length_a - MIX_TAIL - seconds
        if last < phrase:
            return None
        lanes_a, lanes_b, swap = mix_lanes(style, seconds, beat)
        return [n, seconds, lanes_a, lanes_b, swap, offset_a + int((last - offset_a) // phrase) * phrase, last]
    first = mix_bars(a, b, style, bars)
    picked = fit(first)
    if not picked:
        return None
    if soonest is not None:
        # The first phrase from then; a shorter mix if a long one no longer
        # fits before the end (unless the length was asked for). With no room
        # even for that, the usual place if it's still to come, else no mix.
        early = offset_a + math.ceil((soonest - offset_a) / eight) * eight
        for n in [first] + ([m for m in (16, 8) if m < first] if bars not in MIX_LENGTHS[1:] else []):
            option = fit(n)
            if option and early <= option[6]:
                picked = option[:5] + [early, option[6]]
                break
        else:
            # Very near the end (Play pressed after a pause in the song's last
            # minute): four bars from the next bar line, if even that fits.
            option = fit(4) if bars not in MIX_LENGTHS[1:] else None
            soon4 = offset_a + math.ceil((soonest - offset_a) / bar) * bar
            if option and soon4 <= option[6]:
                picked = option[:5] + [soon4, option[6]]
            elif picked[5] < soonest:
                return None
    elif a.get("out"):
        # The takeover on the point picked in the old song, on its phrase;
        # a shorter mix if a long one would run past the end from there
        # (unless the length was asked for).
        for n in [first] + ([m for m in (16, 8) if m < first] if bars not in MIX_LENGTHS[1:] else []):
            option = fit(n)
            if not option:
                continue
            shaped = offset_a + round((a["out"] - offset_a) / eight) * eight - option[4]
            early = 0 if a.get("outPicked") else length_a * 0.4      # a takeover you chose can be anywhere
            if early <= shaped <= option[6] and (notbefore is None or shaped >= notbefore):
                picked = option[:5] + [shaped, option[6]]
                break
    bars, seconds, lanes_a, lanes_b, swap, start, _ = picked
    enter = seconds if style == "cut" else 0
    entry = offset_b
    if b.get("entryAt") is not None:
        # Where you chose the new song to come in from: on its nearest 8-bar phrase.
        phrase_b = 8 * 4 * beat_b
        entry = offset_b + max(0, round((b["entryAt"] - offset_b) / phrase_b)) * phrase_b
    elif soonest is None and b.get("land") and start + swap < length_a:
        # The new song's lift on the takeover: into its intro by whole phrases.
        phrase_b = 8 * 4 * beat_b
        k = math.floor((b["land"] - (swap - enter) * rate - offset_b) / phrase_b + 0.25)
        entry = offset_b + max(0, k) * phrase_b
    return {"style": style, "bars": bars, "start": round(start, 3), "entry": round(entry, 3), "rate": rate,
            "seconds": round(seconds, 3), "beat": round(beat, 4), "lanes": {"a": lanes_a, "b": lanes_b},
            "swap": round(swap, 3),
            # a cut brings b in on the downbeat after a's fade; otherwise b runs under a from the start
            "enter": round(enter, 3),
            # each song's beats as heard (first beat, seconds apart), for drawing them
            "grids": {"a": [round(offset_a, 4), round(beat_a, 5)], "b": [round(offset_b, 4), round(beat_b, 5)]}}


MIX_TRIM_DB = 3                # the most a mix evens out two songs' levels, either way


def mix_trim(loud_a, loud_b, trim_a=1.0):
    """The new song's level, to sit as loud as the old one as heard (trim_a
    is the old one's own): half the difference, at most 3 dB either way,
    as an intro is quieter than the body of a song."""
    if loud_a is None or loud_b is None:
        return trim_a
    db = max(-MIX_TRIM_DB, min(MIX_TRIM_DB, (loud_a - loud_b) / 2))
    return round(max(0.5, min(1.45, trim_a * 10 ** (db / 20))), 3)


def mix_scaled(lanes, trim):
    """A deck's lanes with its level scaled by trim."""
    if trim == 1 or "gain" not in lanes:
        return lanes
    return {**lanes, "gain": [[t, round(v * trim, 3)] for t, v in lanes["gain"]]}


def mix_curves(lanes, seconds, points=48):
    """What each deck gives over a mix, for drawing it: its bass (kick and
    bass line) and its top (the rest) as 0-1, sampled evenly."""
    def at(points_list, t, neutral):
        if not points_list:
            return neutral
        if t <= points_list[0][0]:
            return points_list[0][1]
        for (t0, v0), (t1, v1) in zip(points_list, points_list[1:]):
            if t <= t1:
                return v0 + (v1 - v0) * ((t - t0) / (t1 - t0) if t1 > t0 else 1)
        return points_list[-1][1]
    level = lambda db: 10 ** (db / 20)
    share = lambda x, lo, hi: max(0.0, min(1.0, math.log(x / lo) / math.log(hi / lo)))
    out = {}
    for deck in ("a", "b"):
        lane = lanes.get(deck, {})
        bass, top = [], []
        for i in range(points):
            t = seconds * i / (points - 1)
            g = at(lane.get("gain"), t, 1.0)
            hp, lp = at(lane.get("hp"), t, 10), at(lane.get("lp"), t, 22000)
            bass.append(round(g * level(at(lane.get("low"), t, 0)) * (1 - share(max(hp, 40), 40, 300))
                              * share(min(max(lp, 60), 200), 60, 200), 2))
            top.append(round(g * level((at(lane.get("mid"), t, 0) + at(lane.get("high"), t, 0)) / 2)
                             * share(min(max(lp, 320), 8000), 320, 8000), 2))
        out[deck] = {"bass": bass, "top": top}
    return out


_MIX_SHAPES = {}


def mix_shapes():
    """Every style drawn over a 32-bar mix (a cut over its 4), for the Mix card."""
    if _MIX_SHAPES:
        return _MIX_SHAPES
    shapes = _MIX_SHAPES
    for style in MIX_STYLES:
        bars = 4 if style == "cut" else 32
        seconds = bars * 4 * 0.48
        lanes_a, lanes_b, swap = mix_lanes(style, seconds, 0.48)
        shapes[style] = {**mix_curves({"a": lanes_a, "b": lanes_b}, seconds), "swap": round(swap / seconds, 3)}
    return shapes


def mix_wall(lanes, start_ms):
    """Lanes in seconds from the mix's start, as times on the shared clock (ms)."""
    return {name: [[round(start_ms + t * 1000), v] for t, v in points] for name, points in lanes.items()}


def mix_op(deck, op, timeout=8, url=None):
    """One request to a deck's page (a or b) through the add-on."""
    return beatport_bridge({"type": "deck", "deck": deck, **({"url": url} if url else {}),
                            "op": {"type": "mixer", "op": op}}, timeout=timeout) or {}


def mix_other(deck):
    return "b" if deck == "a" else "a"


def mix_press_play(deck, length=0, wait=30, why=None):
    """Start the track on a deck's page, silently (it was opened quiet): its
    own Play, the first on the page (the smallest is often a
    recommendation's). The right song is the one as long as the catalogue
    says; another is paused and Play tried again as the page fills in.
    Returns its player's state, or None (and what went wrong in `why`)."""
    page = lambda op: beatport_bridge({"type": "deck", "deck": deck, "op": op}, timeout=5) or {}
    note = why if why is not None else {}
    note.update({"buttons": 0, "presses": 0, "wrong": []})
    deadline = time.time() + wait
    while time.time() < deadline:
        items = page({"type": "probe", "region": "page", "filter": "^play-button$"}).get("items", [])
        if not items:
            time.sleep(0.5)
            continue
        note["buttons"] = len(items)
        note["presses"] += 1
        page({"type": "click", "testid": "^play-button$", "region": "page", "first": True})
        for _ in range(16):
            time.sleep(0.5)
            media = next((m for m in mix_op(deck, {"type": "state"}).get("media", [])
                          if m.get("ready", 0) >= 3 and not m.get("paused")), None)
            if media:
                if not length or not media.get("duration") or abs(media["duration"] - length) <= MIX_LENGTH_SLACK:
                    return media
                note["wrong"] = (note["wrong"] + [round(media["duration"])])[-4:]
                mix_op(deck, {"type": "pause"})      # a recommendation started: try the track's own again
                if length > 180 and len(note["wrong"]) >= 2 and max(note["wrong"][-2:]) <= 150:
                    # Twice, its two-minute preview: Beatport doesn't stream it here. No use
                    # pressing on for half a minute (and again): the song playing would
                    # run out before the one after it could be lined up.
                    note["preview"] = True
                    return None
                time.sleep(1)
                break
    return None


def deck_mix(a, b, live="a", url_b=None, log=None, route=None, wanted=None, style=None, bars=0, chosen=False, soon=False,
             quick=False):
    """Mix song a (playing on deck live) into song b, now. Blocks until it's
    done; returns the plan with how it went, or None if it couldn't (and
    nothing was changed that the song playing would notice)."""
    idle = mix_other(live)
    beatport_bridge({"type": "mixing", "seconds": 600})
    plan = None
    try:
        plan = deck_mix_cue(a, b, live, idle, url_b or beatport_track_url(b), log or (lambda *x: None), route,
                            wanted or (lambda: True), style, bars, chosen, soon, quick)
    except (KeyError, TypeError, ValueError):
        plan = None
    if not plan:
        # Nothing heard changed: the other deck goes quiet again.
        mix_op(idle, {"type": "pause"})
        if idle == "b":
            beatport_bridge({"type": "deck-close"})
        beatport_bridge({"type": "mixing", "seconds": 0})
    return plan


def mix_grid_clear(grid):
    """The beats were heard clearly enough to blend on."""
    return bool(grid.get("ok")) and grid.get("sure", 0) >= MIX_SURE


def mix_grid_placed(grid):
    """Where the beats fall is known: heard clearly enough (now, or when the
    song came in) that nothing rougher should move them far."""
    return bool(grid.get("ok")) and grid.get("sure", 0) >= MIX_SURE_PLACE


MIX_LISTED_TEMPO = 0.004       # a heard tempo this close to the catalogue's is the catalogue's, mis-heard
MIX_SPLIT = 0.03               # seconds: a hearing's two halves put the beats this close on the song's real tempo
MIX_SPLIT_TIGHT = 0.012        # ...this close for a tempo that isn't the catalogue's to be the song's
MIX_SPLIT_LOOSE = 0.04         # ...and only when the catalogue's puts them at least this far apart
MIX_SPLIT_DRIFT = 0.008        # the catalogue's holds, but drifts this much over a hearing: a song a hair off a whole number
MIX_TEMPO_HAIR = 0.6           # ...when the search finds one within this many beats a minute that holds twice as tightly


def mix_tempos(song):
    """The tempos a song might really have: the catalogue's and the whole
    numbers around it. (Songs keep to a whole one exactly, from start to end;
    the catalogue's is that one nearly every time, and a beat a minute out
    now and then.)"""
    listed = song.get("bpm") or 0
    if listed <= 0:
        return []
    whole = round(listed)
    return sorted({round(listed, 2), *(float(whole + k) for k in (-2, -1, 0, 1, 2))})


def mix_grid_listed(grid, song, at=None):
    """A hearing, placed on the song's real tempo. The add-on folds what it
    heard onto each tempo the song might have (mix_tempos) and says how far
    apart the hearing's two halves put the beats on it (`split`): next to
    nothing on the real one, a twentieth of a second a beat a minute out.
    The catalogue's stands unless another whole number holds tightly where it
    plainly doesn't (a "123" that plays at 124); failing both, the search's
    own find if that holds (a song that isn't on a whole number). Heard this way a song's beats fall in the same place from
    its first minute to its last, to a hundredth of a second or two, where
    the search alone was up to 6% out on a busy intro and its placing half a
    beat away. `true` marks a tempo that held together.

    (From an add-on that doesn't fold yet: a hearing within a hair of the
    catalogue's tempo, or not a very clear one, takes the catalogue's, the
    beats kept where they were heard around `at` seconds into the song.)"""
    listed, period = song.get("bpm") or 0, grid.get("period") or 0
    if not grid.get("ok") or grid.get("kept") or listed <= 0 or period <= 0:
        return grid
    folds = [f for f in grid.get("folds") or [] if isinstance(f, dict) and f.get("bpm")]
    if folds:
        held = [f for f in folds if f.get("split", 1) <= MIX_SPLIT and f.get("weak", 0) >= MIX_SURE / 2]
        mine = next((f for f in folds if abs(f["bpm"] - listed) < 0.005), None)
        # Another tempo only when it holds tightly and the catalogue's plainly doesn't.
        other = min((f for f in held if f is not mine and f["split"] <= MIX_SPLIT_TIGHT), key=lambda f: f["split"], default=None)
        loose = mine is None or mine.get("split", 1) >= MIX_SPLIT_LOOSE
        # A song a hair off the catalogue's (124.25): the catalogue's holds, but
        # the beats creep along it (2 ms a second, a sixteenth of a beat over a
        # mix), and the search's own find, right beside it, holds twice as tightly.
        found = grid.get("bpm") or 0
        hair = (mine is not None and mine.get("split", 0) >= MIX_SPLIT_DRIFT and 0.05 <= abs(found - listed) <= MIX_TEMPO_HAIR
                and grid.get("split", 1) <= mine["split"] / 2 and grid.get("sure", 0) >= MIX_SURE)
        if hair:
            return {k: v for k, v in {**grid, "true": True}.items() if k != "folds"}
        if mine in held or not loose:
            pick = mine
        elif other:
            pick = other
        elif grid.get("split", 1) <= MIX_SPLIT_TIGHT and grid.get("sure", 0) >= MIX_SURE:
            return {k: v for k, v in {**grid, "true": True}.items() if k != "folds"}    # not on a whole number, but it holds
        else:
            pick = mine or min(folds, key=lambda f: abs(f["bpm"] - listed))
        return {k: v for k, v in {**grid, "offset": pick.get("offset") or 0, "period": round(60 / pick["bpm"], 5),
                                  "bpm": pick["bpm"], "sure": pick.get("sure", 0), "split": pick.get("split"),
                                  "true": pick in held, "heard": grid.get("bpm")}.items() if k != "folds"}
    if abs(period - 60 / listed) < 1e-6:
        return grid
    if abs(60 / period - listed) / listed > MIX_LISTED_TEMPO and grid.get("sure", 0) >= MIX_SURE_TEMPO:
        return grid
    if at is None:
        return grid
    true = 60 / listed
    beat_at = (grid.get("offset") or 0) + round((at - (grid.get("offset") or 0)) / period) * period
    return {**grid, "offset": round(beat_at % true, 4), "period": round(true, 5), "bpm": round(listed, 2), "heard": grid.get("bpm")}


def mix_grid_keep(song, grid):
    """Remember where a song's beats fall once they've been heard clearly
    (with its details), for a time it's playing a part without them: first
    beat, beat length, how clearly, and whether the tempo held together
    (`true`: then it's the song's, whatever the catalogue says). A clearer
    hearing replaces it; one on a tempo that held replaces one that didn't."""
    if not mix_grid_clear(grid) or grid.get("kept") or grid.get("period", 0) <= 0:
        return
    kept = (deck_details_read().get(deck_song_key(song)) or {}).get("grid")
    old = isinstance(kept, list) and len(kept) >= 3
    held, was = bool(grid.get("true")), bool(old and len(kept) > 3 and kept[3])
    # Held before on a whole tempo, now on one a hair off it: that's the song's (the whole one only held loosely).
    bpm = 60 / grid["period"]
    moved = bool(old and held and was and kept[1] > 0 and abs(bpm - 60 / kept[1]) > 0.04 and abs(bpm - round(bpm)) > 0.04)
    if not old or (held and not was) or moved or (held == was and grid.get("sure", 0) > kept[2]):
        deck_details_note(song, grid=[round(grid.get("offset") or 0, 4), round(grid["period"], 5), grid.get("sure", 0),
                                      1 if held else 0])


def mix_grid_kept(song, heard=None):
    """The grid remembered for a song, as a reading (marked `kept`), or None.
    Its tempo is its own when that held together (`true`); else the
    catalogue's when the two near enough agree or it wasn't heard very
    clearly. Its loudness is what was just heard."""
    kept = (deck_details_read().get(deck_song_key(song)) or {}).get("grid")
    if not isinstance(kept, list) or len(kept) < 3 or not kept[1] or kept[1] <= 0:
        return None
    period, listed = kept[1], song.get("bpm") or 0
    held = len(kept) > 3 and bool(kept[3])
    if not held and listed > 0 and (abs(60 / period - listed) / listed <= MIX_LISTED_TEMPO or kept[2] < MIX_SURE_TEMPO):
        period = 60 / listed
    return {"ok": True, "offset": kept[0] % period, "period": round(period, 5), "bpm": round(60 / period, 2),
            "sure": kept[2], "loud": (heard or {}).get("loud"), "kept": True, "true": held,
            "listed": held or (listed > 0 and abs(period - 60 / listed) < 1e-9)}


def mix_rated(plan, rate_a):
    """A plan (made in the playing song's own time) for that song playing at
    rate_a: its start stays a place in the song, but the mix's lengths, its
    beat and its lanes become real seconds, and the new song plays at the
    tempo heard, not the old song's own. Unchanged at its own tempo."""
    if not plan or abs(rate_a - 1) < 1e-4:
        return plan
    k = 1 / rate_a
    plan = {**plan, "rateA": round(rate_a, 5)}
    for key in ("seconds", "swap", "enter"):
        plan[key] = round(plan[key] * k, 3)
    plan["beat"] = round(plan["beat"] * k, 4)
    plan["lanes"] = {d: {name: [[round(t * k, 3), v] for t, v in points] for name, points in lanes.items()}
                     for d, lanes in plan["lanes"].items()}
    if plan["style"] != "cut":
        plan["rate"] = round(plan["rate"] * rate_a, 5)
    return plan


def deck_mix_cue(a, b, live, idle, url_b, say, route=None, wanted=lambda: True, style=None, bars=0, chosen=False,
                 soon=False, quick=False):
    """deck_mix's work: hear both songs' beats, cue b silently on the idle
    deck, plan it and set it going. None if any step falls short, or once
    wanted() says the mix isn't wanted any more (paused, skipped)."""
    if not mix_op(live, {"type": "arm"}).get("ok"):
        say("no player on deck", live)
        return None
    # Mix now is waited for, and a mix taken up again after Pause has little of
    # the song left: a song whose beats are already known is then heard only
    # long enough for how loud it is.
    def listen(song):
        kept = mix_grid_kept(song) if soon or quick else None
        return MIX_LISTEN_KNOWN if kept and kept["listed"] and mix_grid_clear(kept) else MIX_LISTEN
    def hear(deck, song, secs):
        grid = mix_op(deck, {"type": "grid", "bpm": song["bpm"], "seconds": secs, "tempos": mix_tempos(song)},
                      timeout=secs + 10)
        at = mix_op(deck, {"type": "look"}).get("time")
        return mix_grid_listed(grid, song, at - secs / 2 if at is not None else None)
    secs = listen(a)
    grid_a = hear(live, a, secs)
    say("grid a", grid_a)
    # Heard clearly here, the beats are placed by this hearing: it's where the
    # mix will be, and a kick can sit a few hundredths of a second differently
    # in the outro than it did in the intro. So are they heard fainter but on a
    # tempo that held together, unless the grid kept from when the song came in
    # did too: that one places them when this hearing can't (a breakdown), and
    # on the song's tempo it holds to the end. It lends its tempo to a short
    # hearing too.
    kept = mix_grid_kept(a, grid_a)
    here = mix_grid_placed(grid_a) or (grid_a.get("true") and grid_a.get("sure", 0) >= MIX_SURE / 2
                                       and not (kept and kept["true"]))
    # Held here on another tempo than the kept grid's (a song a hair off a whole
    # number, kept on the whole one): the kept one creeps, and can't place beats minutes on.
    if not here and kept and grid_a.get("true") and grid_a.get("sure", 0) >= MIX_SURE and grid_a.get("period", 0) > 0:
        here = abs(60 / grid_a["period"] - kept["bpm"]) > 0.04
    if kept and not here and (kept["true"] or kept["sure"] >= grid_a.get("sure", 0)):
        say("grid a as kept", kept)
        grid_a = kept
    elif kept and secs < MIX_LISTEN:
        grid_a = {**grid_a, "period": kept["period"], "bpm": kept["bpm"]}
    if not mix_grid_clear(grid_a) and wanted():
        # A breakdown, most likely: listen again a little further on.
        again = hear(live, a, MIX_LISTEN)
        say("grid a again", again)
        grid_a = again if again.get("sure", 0) > grid_a.get("sure", 0) else grid_a
    mix_grid_keep(a, grid_a)
    if not wanted():
        say("not wanted any more")
        return None
    # The next song on the other deck: heard silently for a moment, to find its beats.
    loaded = beatport_bridge({"type": "deck", "deck": idle, "url": url_b + "#baseline-quiet"}, timeout=40) or {}
    if not loaded.get("ok"):
        say("couldn't load deck", idle, loaded)
        return None
    why = {}
    media = mix_press_play(idle, b.get("length") or 0, why=why)
    if not media and wanted() and not why.get("preview"):
        # Once more from a fresh page: a page that loaded half-way never shows its Play.
        say("couldn't start the song on deck, loading it again", idle, why)
        loaded = beatport_bridge({"type": "deck", "deck": idle, "url": url_b + "#baseline-quiet"}, timeout=40) or {}
        media = mix_press_play(idle, b.get("length") or 0, why=why) if loaded.get("ok") else None
    if not media:
        say("couldn't start the song on deck", idle, why)
        wrong = why.get("wrong") or []
        if why.get("preview") or (len(wrong) >= 2 and max(wrong) <= 150 and (b.get("length") or 0) > 180):
            # Only ever its two-minute preview: Beatport doesn't stream it here.
            # (Unless its page says it does: then it was the sample starting, which
            # a page does now and then, and the song isn't marked for it.)
            t = beatport_next_data(url_b.split("#")[0]).get("track") or {}
            if t.get("is_available_for_streaming") is True \
                    or "available_for_streaming" in ((t.get("availability") or {}).get("tags") or []):
                say("its sample kept starting, though Beatport streams it here", b.get("title"))
            else:
                deck_details_note(b, preview=True)
                say("only a preview plays here: it'll be passed over", b.get("title"))
        return None
    mix_op(idle, {"type": "cue", "time": 0, "rate": 1}, timeout=10)
    mix_op(idle, {"type": "play"})
    if route:
        route()             # streaming to a room: the other deck's sound goes there too
    secs = listen(b)
    grid_b = hear(idle, b, secs)
    say("grid b", grid_b)
    if secs < MIX_LISTEN:
        # Heard from its start, where the kept grid was heard too: that one stands.
        grid_b = mix_grid_kept(b, grid_b)
        say("grid b as kept", grid_b)
    if not (mix_grid_clear(grid_b) or grid_b.get("true")) and wanted():
        # An intro with no beat to speak of: heard again where its beat is in
        # full (its lift, or a third of the way in). On the song's tempo, beats
        # placed there are placed for the intro too.
        known = deck_details_read().get(deck_song_key(b), {})
        solid = known.get("lift") or (b.get("length") or 0) * 0.3
        if solid > MIX_LISTEN:
            mix_op(idle, {"type": "seek", "time": round(solid + 2, 2)})
            time.sleep(1.5)
        again = hear(idle, b, MIX_LISTEN)
        say("grid b again", again, "from", round(solid, 1) if solid > MIX_LISTEN else "where it was")
        grid_b = again if again.get("sure", 0) > grid_b.get("sure", 0) else grid_b
    mix_grid_keep(b, grid_b)
    if not wanted():
        say("not wanted any more")
        return None
    look_a = mix_op(live, {"type": "look"})
    length_a = look_a.get("duration") or a.get("length") or 0
    # Mix now: the first phrase from a little after the cueing's done (with
    # room for the rehearsal, if the song has it).
    soonest = (look_a.get("time") or 0) + MIX_SOON_REHEARSED if soon else None
    clear = mix_grid_clear
    # A style picked by hand blends even on a faint beat: then where the
    # beats were heard to fall is still the best guess (the re-syncs through
    # the mix put it right), but not a tempo heard that faintly: the
    # catalogue's stands then.
    # Heard faintly (busy percussion blurs the kick): still good enough to blend
    # on when the tempo it heard agrees with the catalogue's, since both songs
    # are checked against each other four seconds into the mix and put right.
    def fair(g, song):
        if clear(g):
            return True
        listed = song.get("bpm") or 0
        return bool(g.get("ok")) and g.get("sure", 0) >= MIX_SURE / 2 and listed > 0 and g.get("period", 0) > 0 \
            and abs(60 / g["period"] - listed) / listed <= MIX_FAIR_TEMPO
    def heard(g, key, song):
        return g.get(key) if fair(g, song) else None
    # Beats that can't be lined up aren't blended: a cut on the downbeat
    # instead, unless this mix's style was picked by hand.
    blend = chosen or (fair(grid_a, a) and fair(grid_b, b))
    # The playing song may not be at its own tempo (the set's tempo carried on
    # from the last mix): the plan is in its own time, and timed on the wall.
    rate_a = look_a.get("rate") if 0.9 <= (look_a.get("rate") or 0) <= 1.1 else 1.0
    def planned(soonest, notbefore, bars):
        def make(chosen_style):
            return mix_plan(a, b, length_a, heard(grid_a, "offset", a) or 0, heard(grid_b, "offset", b) or 0,
                            heard(grid_a, "period", a), heard(grid_b, "period", b),
                            style=chosen_style, bars=bars, soonest=soonest, notbefore=notbefore)
        plan = make(style if blend else "cut")
        if plan and plan["style"] != "cut" and abs(plan["rate"] * rate_a - 1) > MIX_RATE_MAX:
            plan = make("cut")       # matching the carried tempo would stretch the new song too far
        return mix_rated(plan, rate_a)
    plan = planned(soonest, (look_a.get("time") or 0) + 10, bars)
    if not plan and soon:
        plan = planned((look_a.get("time") or 0) + 10, (look_a.get("time") or 0) + 10, bars)
    if plan and plan["style"] != "cut" and plan["entry"] > MIX_LISTEN and not soon and not quick and wanted():
        # The new song comes in well into itself (its lift lands on the takeover):
        # its beats are heard right there, where they'll be mixed, not carried
        # from its first seconds. (A song's intro isn't always on the tempo of
        # the rest of it: one in the set starts at 123 and plays at 124.)
        mix_op(idle, {"type": "cue", "time": plan["entry"], "rate": 1}, timeout=10)
        mix_op(idle, {"type": "play"})
        there = hear(idle, b, MIX_LISTEN)
        say("grid b at its entry", there)
        if there.get("true") or (clear(there) and there.get("sure", 0) >= grid_b.get("sure", 0)):
            grid_b = there
            mix_grid_keep(b, grid_b)
            blend = chosen or (fair(grid_a, a) and fair(grid_b, b))
            look_a = mix_op(live, {"type": "look"})
            plan = planned(soonest, (look_a.get("time") or 0) + 10, bars)
    if not plan:
        say("too short to mix out of", length_a)
        return None
    # Where a song's beats fall was a guess (too faint to blend on, but the style
    # was picked by hand): the first check comes sooner, and may move the new song
    # a long way. Otherwise the checks only ever fine-tune: heard against each
    # other, a kick band full of off-beat bass lined two songs up a quarter or half
    # a beat away, again and again, when the plan had them within a few hundredths.
    unsure = not (clear(grid_a) and clear(grid_b))
    def cue(plan):
        cued = mix_op(idle, {"type": "cue", "time": plan["entry"], "rate": plan["rate"]}, timeout=10)
        look = mix_op(live, {"type": "look"})
        if not look.get("ok") or look.get("paused"):
            say("the playing song stopped", look)
            return None, None, 0
        start = look["wall"] + (plan["start"] - look["time"]) / plan.get("rateA", 1) * 1000
        lead = (start - time.time() * 1000) / 1000
        say("plan", {k: v for k, v in plan.items() if k != "lanes"}, "starts in", round(lead, 1), "cued", cued)
        return look, start, lead
    look_a, start_ms, lead = cue(plan)
    if look_a and lead < 5 and wanted():
        # The place it was going to mix has gone by (the listening took too long,
        # or the song was already past it): mix at the next phrase instead of
        # not at all, shorter if that's what fits.
        say("too late for that place: the next phrase instead", round(lead, 1))
        for ahead in ((7,) if quick else (MIX_SOON_REHEARSED, 10)):
            plan = planned((look_a.get("time") or 0) + ahead, (look_a.get("time") or 0) + ahead, 0)
            if plan:
                break
        if not plan:
            say("too short to mix out of", length_a)
            return None
        look_a, start_ms, lead = cue(plan)
    if not look_a:
        return None
    if lead < 5 or not wanted():
        say("too late to start" if lead < 5 else "not wanted any more", round(lead, 1))
        return None
    if plan["style"] != "cut" and mix_nearer(live, plan, lead, wanted):
        # The playing song's beats, heard again half a minute before: the mix starts on them.
        look_a, start_ms, lead = cue(plan)
        if not look_a or lead < 5 or not wanted():
            say("the playing song stopped" if not look_a else "too late to start" if lead < 5 else "not wanted any more")
            return None
    enter_ms = start_ms + plan["enter"] * 1000
    # A rehearsal nobody hears: the new song plays silently, in the place the
    # plan gives its beats, against the old one, and is moved onto them before
    # the mix (a remembered grid, or a faint hearing, can be half a beat out).
    moved = mix_rehearse(live, idle, plan, enter_ms, say, unsure) if plan["style"] != "cut" else 0.0
    if moved is None or not wanted():
        say("the playing song stopped" if moved is None else "not wanted any more")
        return None
    # Two voices where they meet: the mids trade sooner and deeper.
    sings = (mix_sings(a, grid_a), mix_sings(b, grid_b))
    plan["vocals"] = {"a": grid_a.get("voice"), "b": grid_b.get("voice"), "guard": sings == (True, True)}
    if sings == (True, True):
        plan["lanes"] = mix_vocal_guard(plan["style"], plan["lanes"], plan["seconds"])
    # Levels: the old song stays where it is; the new one is evened out to it.
    trim_a = (look_a.get("eq") or {}).get("gain") or 1.0
    trim_a = trim_a if 0.3 <= trim_a <= 1.5 else 1.0
    trim_b = mix_trim(grid_a.get("loud"), grid_b.get("loud"), trim_a)
    plan.update(trimA=trim_a, trimB=trim_b)
    plan["lanes"] = {"a": mix_scaled(plan["lanes"]["a"], trim_a), "b": mix_scaled(plan["lanes"]["b"], trim_b)}
    mix_op(live, {"type": "automate", "lanes": mix_wall(plan["lanes"]["a"], start_ms), "echo": plan["beat"] / 2})
    end_ms = start_ms + plan["seconds"] * 1000
    mix_op(idle, {"type": "go", "start": enter_ms, "time": plan["entry"], "rate": plan["rate"], "preroll": 3,
                  "until": end_ms + 20000, "lanes": mix_wall(plan["lanes"]["b"], start_ms)},
           timeout=max(10, lead + 10))
    plan.update(startMs=start_ms, endMs=end_ms, live=idle, unsure=unsure)
    return plan


def deck_mix_finish(plan, live_before):
    """After a mix: the old deck stops and goes back to plain, the new one
    eases its tempo home (mix_home_seconds)."""
    mix_op(live_before, {"type": "pause"})
    if plan.get("style") == "cut":
        time.sleep(3)                       # the echo rings on after the old song's gone
    mix_op(live_before, {"type": "reset"})
    mix_op(plan["live"], {"type": "reset", "seconds": mix_home_seconds(plan), "ease": True, "gain": plan.get("trimB", 1),
                          "rate": mix_ride_rate(plan)})
    beatport_bridge({"type": "mixing", "seconds": 0})


MIX_RIDE_MAX = 0.03            # riding the set's tempo: a song plays at most 3% off its own
MIX_RIDE_SHARE = 0.5           # ...and after each mix eases this share of the way back to its own


def mix_ride_rate(plan):
    """Where the new song's tempo settles after a mix: its own (1), or with
    the set's tempo carried on (deck mixes tempo ride), the tempo it came in
    at, eased only part of the way home, so a set drifts with its songs
    rather than stepping at each one; never more than a few percent out."""
    if (deck_read().get("mixTempo") or "own") != "ride" or plan.get("style") == "cut":
        return 1.0
    rate = 1 + (plan["rate"] - 1) * (1 - MIX_RIDE_SHARE)
    return round(max(1 - MIX_RIDE_MAX, min(1 + MIX_RIDE_MAX, rate)), 5)


MIX_HOME_BARS = 64             # the new song's tempo eases back to its own over about this many bars
MIX_HOME_LEAST = 16            # ...and never faster than this
MIX_HOME_CLEAR = 20            # seconds: and is home this long before the next mix starts listening


def mix_home_seconds(plan):
    """How long the new song takes to ease back to its own tempo after a
    mix: about two minutes, on a gentle S-curve (no step at either end), and
    done before the next mix hears it (a song still easing would sound a
    tempo it isn't at), so sooner in a short song."""
    bar = 4 * plan["beat"]
    seconds = MIX_HOME_BARS * bar
    media = next((m for m in mix_op(plan["live"], {"type": "state"}, timeout=4).get("media", []) if not m.get("paused")), {})
    left = (media.get("duration") or 0) - (media.get("time") or 0)
    if 0 < left < 24 * 3600:
        seconds = min(seconds, left - MIX_LEAD - MIX_HOME_CLEAR)
    return round(max(MIX_HOME_LEAST * bar, seconds), 1)


# ---- The Deck mixing its set: about two and a half minutes before a
# Beatport song ends, with another Beatport song next, the mix is worked out
# in the background (deck mixes go); the set moves along when the new song
# takes over (the bass swap, or a cut's downbeat), and a press of Pause or
# Next stops it at once.

MIX_LEAD = 150                 # seconds before the end a mix gets going (hearing both songs, cueing)
MIX_LEAD_MOST = 300            # ...or earlier, for an outro that starts early, but never more than this
MIX_STUCK = 300                # a mix not done by then is forgotten


def deck_mix_song(song, details=None, points=None):
    """A song as the mixer needs it: its tempo, key and length from the
    details. points: the mix you prepared into the next song, {out, entry}:
    out is where in this song the next takes over, entry where the next
    comes in from."""
    details = details if details is not None else deck_details_read()
    known = details.get(deck_song_key(song), {})
    out = {**song, **{k: known[k] for k in ("bpm", "key", "length") if known.get(k)},
           **{k: v for k, v in mix_points(known, song.get("uid", "")).items() if v}}
    if points and points.get("out") is not None:
        out.update(out=points["out"], outPicked=True)
    if points and points.get("entry") is not None:
        out["entryAt"] = points["entry"]
    return out


# ---- Preparing the next mix by hand: where in the playing song the next one
# takes over, and where the next one comes in from, each snapped to a phrase
# (8 bars) on the song's beat; and listening ahead in headphones: the next
# song plays on the other deck, its sound moved to another output (Chrome
# gives each playing window a sound stream of its own), so only you hear it.

DECK_CUE = STATE.parent / "deck-cue.json"


def mix_song_grid(song):
    """(first beat, seconds per beat) for a song: the grid remembered, else its tempo from its first second."""
    kept = mix_grid_kept(song)
    if kept:
        return kept["offset"], kept["period"]
    return 0.0, 60 / (song.get("bpm") or 120)


def mix_snap(song, seconds, bars=8):
    first, beat = mix_song_grid(song)
    phrase = bars * 4 * beat
    return round(first + max(0, round((seconds - first) / phrase)) * phrase, 3)


def deck_mix_points_set(uid, which, value):
    """deck mixes point <uid> out|entry <seconds|auto>: where the next song
    (uid, next in the set) takes over in the playing one, or comes in from."""
    deck = deck_read()
    b = next((x for x in deck["set"] if x["uid"] == uid), None)
    if b is None or which not in {"out", "entry"} or not (value == "auto" or re.fullmatch(r"\d{1,4}(\.\d+)?", value)):
        sys.exit("Usage: afterlight deck mixes point <uid> out|entry <seconds|auto>")
    details = deck_details_read()
    song = deck_mix_song(deck["now"] if which == "out" and deck.get("now") else b, details)
    at = None if value == "auto" else mix_snap(song, float(value))
    def put(d):
        points = {k: v for k, v in (d.get("mixPoints") or {}).items() if any(x["uid"] == k for x in d["set"])}
        mine = {**points.get(uid, {}), which: at}
        points[uid] = {k: v for k, v in mine.items() if v is not None}
        if not points[uid]:
            points.pop(uid)
        d["mixPoints"] = points
    deck_update(put)
    print(json.dumps({"at": at}))


def deck_mix_editor(uid):
    """What the Prepare panel draws: both songs' shapes, beats and lengths,
    the points chosen (or the Deck's own), and where you can listen."""
    deck = deck_with_details(deck_read())
    a, b = deck.get("now"), next((x for x in deck["set"] if x["uid"] == uid), None)
    if not a or not b:
        return {}
    details = deck_details_read()
    points = (deck.get("mixPoints") or {}).get(uid) or {}
    def side(song, picked):
        known = details.get(deck_song_key(song), {})
        first, beat = mix_song_grid(deck_mix_song(song, details))
        return {"uid": song["uid"], "title": song.get("title", ""), "artist": song.get("artist", ""), "thumb": song.get("thumb", ""),
                "length": known.get("length") or song.get("length") or 0, "env": known.get("env") or [],
                "first": round(first, 3), "beat": round(beat, 5), "picked": picked,
                "lift": known.get("lift"), "outro": known.get("outro"), "turns": known.get("turns") or []}
    # The Deck's own plan for it (what Auto means here): where the takeover
    # and the entry would be, from the beats known so far.
    style, bars, _ = deck_mix_choice(deck, uid)
    song_a, song_b = deck_mix_song(a, details, {"out": points.get("out")}), deck_mix_song(b, details, {"entry": points.get("entry")})
    (fa, ba), (fb, bb) = mix_song_grid(song_a), mix_song_grid(song_b)
    plan = mix_plan(song_a, song_b, song_a.get("length") or 0, fa, fb, ba, bb, style=style, bars=bars) or {}
    outs = [o for o in audio_outputs()["outputs"] if o["connected"] and not o["default"]]
    cue = read_json(DECK_CUE, {}) or {}
    return {"a": side(a, points.get("out")), "b": side(b, points.get("entry")),
            "plan": {"takeover": round(plan["start"] + plan["swap"], 2) if plan else None, "start": plan.get("start"),
                     "entry": plan.get("entry"), "seconds": plan.get("seconds"), "swap": plan.get("swap"),
                     "style": plan.get("style"), "bars": plan.get("bars")},
            "outs": [{"name": o["name"], "label": o["label"], "kind": o["kind"]} for o in outs],
            "cueOut": deck.get("cueOut") or "", "cue": cue if cue.get("uid") == uid else None}


def cue_sink(deck):
    """Where listening ahead goes: the output you chose, else the first one
    that isn't what everyone hears (headphones, a Bluetooth pair)."""
    outs = [o for o in audio_outputs()["outputs"] if o["connected"] and not o["default"]]
    chosen = next((o for o in outs if o["name"] == deck.get("cueOut")), None)
    return chosen or (outs[0] if outs else None)


def chrome_streams():
    """Chrome's sound streams: {index: playing (not corked)}."""
    out = {}
    for item in pactl_json("list", "sink-inputs"):
        props = item.get("properties") or {}
        app = f"{props.get('application.process.binary', '')} {props.get('application.name', '')}".lower()
        if "chrome" in app:
            out[item["index"]] = not item.get("corked")
    return out


def cue_play(uid, seconds):
    """Listen ahead: the next song (uid) from seconds, in headphones only."""
    deck = deck_read()
    song = next((x for x in deck["set"] if x["uid"] == uid), None)
    if not song or song.get("service") != "beatport":
        sys.exit("Only a Beatport song next in the set can be listened to ahead.")
    if deck_mixing(deck):
        toast("A mix is on its way", "Listen ahead once it's done", glyph="󰋋")
        sys.exit("A mix is under way.")
    sink = cue_sink(deck)
    if not sink:
        toast("Plug in headphones to listen ahead", "Or connect a Bluetooth pair: the room keeps hearing the playing song",
              glyph="󰋋")
        sys.exit("No second output to listen on.")
    cue_stop(quiet=True)
    live = deck.get("mixDeck") or "a"
    idle = mix_other(live)
    before = chrome_streams()
    url = beatport_track_url(song)
    loaded = beatport_bridge({"type": "deck", "deck": idle, "url": url + "#baseline-quiet"}, timeout=40) or {}
    if not loaded.get("ok") or not mix_press_play(idle, song.get("length") or 0):
        toast("Couldn't load it to listen", song.get("title", ""), glyph="󰋋")
        sys.exit("Couldn't start the song on the other deck.")
    mix_op(idle, {"type": "automate", "lanes": {"gain": [[round(time.time() * 1000), 0]]}})   # silent until it's moved
    mix_op(idle, {"type": "cue", "time": max(0.0, float(seconds)), "rate": 1}, timeout=10)
    mix_op(idle, {"type": "play"})
    found = None
    for _ in range(20):
        time.sleep(0.25)
        now = chrome_streams()
        fresh = [i for i, on in now.items() if on and (i not in before or not before[i])]
        if len(fresh) == 1:
            found = fresh[0]
            break
    if found is None:
        mix_op(idle, {"type": "pause"})
        toast("Couldn't listen ahead", "Chrome didn't give the other deck a sound of its own", glyph="󰋋")
        sys.exit("Couldn't find the other deck's sound.")
    subprocess.run(["pactl", "move-sink-input", str(found), sink["name"]], capture_output=True, timeout=4)
    write_atomic(DECK_CUE, json.dumps({"uid": uid, "deck": idle, "stream": found, "sink": sink["name"],
                                        "from": float(seconds), "at": time.time()}) + "\n")
    mix_op(idle, {"type": "automate", "lanes": {"gain": [[round(time.time() * 1000) + 300, 1]]}})
    toast("Listening ahead", f"{song.get('title', '')} in {sink['label']}", art=song.get("thumb", ""), glyph="󰋋")


def cue_stop(quiet=False):
    """Stop listening ahead: the other deck quiet and paused, its sound back
    with everyone's (silent), ready for the mix."""
    cue = read_json(DECK_CUE, {}) or {}
    if not cue.get("deck"):
        return
    mix_op(cue["deck"], {"type": "automate", "lanes": {"gain": [[round(time.time() * 1000) + 150, 0]]}})
    time.sleep(0.2)
    mix_op(cue["deck"], {"type": "pause"})
    default = subprocess.run(["pactl", "get-default-sink"], capture_output=True, text=True, timeout=4).stdout.strip()
    if cue.get("stream") is not None and default:
        subprocess.run(["pactl", "move-sink-input", str(cue["stream"]), default], capture_output=True, timeout=4)
    DECK_CUE.unlink(missing_ok=True)


# ---- How a mix went, by your word: 👍 or 👎 on a song that was mixed in.
# Kept per pair of songs (the same two together, the same way again, or
# another way), and per style (one you keep turning down is picked less).

MIX_RATINGS = STATE.parent / "deck-mix-ratings.json"
MIX_STYLE_SHY = -3             # a style rated down this much more than up isn't picked by itself


def mix_ratings():
    data = read_json(MIX_RATINGS, {})
    return data if isinstance(data, dict) else {}


def deck_rate_mix(uid, rating):
    """Rate how song uid came in (up, down, or clear), from the song playing
    or one played tonight."""
    if rating not in {"up", "down", "clear"}:
        sys.exit("Usage: afterlight deck rate-mix <uid> up|down|clear")
    found = {}
    def mark(d):
        for song in ([d["now"]] if d.get("now") else []) + d["played"][::-1]:
            if song.get("uid") == uid and song.get("mixedIn"):
                if rating == "clear":
                    song["mixedIn"].pop("rating", None)
                else:
                    song["mixedIn"]["rating"] = rating
                found.update(song=copy.deepcopy(song))
                return
    deck_update(mark)
    song = found.get("song")
    if not song:
        sys.exit("That song wasn't mixed in.")
    came = song["mixedIn"]
    data = mix_ratings()
    pairs, styles = data.setdefault("pairs", {}), data.setdefault("styles", {})
    key = f"{came.get('fromKey', '')}>{deck_song_key(song)}"
    old = pairs.pop(key, None)
    if old and old.get("style") in MIX_STYLES:
        styles[old["style"]] = styles.get(old["style"], 0) - (1 if old["rating"] == "up" else -1)
    if rating != "clear" and came.get("style") in MIX_STYLES:
        pairs[key] = {"style": came["style"], "bars": came.get("bars") or 0, "rating": rating, "at": int(time.time())}
        styles[came["style"]] = styles.get(came["style"], 0) + (1 if rating == "up" else -1)
    write_atomic(MIX_RATINGS, json.dumps(data) + "\n")


def mix_learned(a, b, style):
    """What your ratings say about mixing a into b: (style, bars) to use, or
    (None, 0) for whatever suits. A pair you liked goes the same way again;
    one you didn't goes another way; a style you keep turning down gives way
    to the next best (a filter for a swap, a swap for the rest)."""
    data = mix_ratings()
    pair = (data.get("pairs") or {}).get(f"{deck_song_key(a)}>{deck_song_key(b)}")
    if pair and pair.get("style") in MIX_STYLES:
        if pair["rating"] == "up":
            return pair["style"], pair.get("bars") or 0
        other = "filter" if pair["style"] == "swap" else "swap" if pair["style"] != "cut" else None
        return other, 0
    if style and (data.get("styles") or {}).get(style, 0) <= MIX_STYLE_SHY:
        return ("filter" if style == "swap" else "swap"), 0
    return None, 0


def deck_tracklist(deck, copy_it=False):
    """Tonight's set as text: time, artist - title, and how each came in.
    Tonight is what's played with no gap over an hour, back from now."""
    songs = [s for s in deck["played"] if s.get("playedAt")] + ([deck["now"]] if deck.get("now") else [])
    night, last = [], time.time()
    for s in reversed(songs):
        ended = s.get("playedAt") or time.time()
        if last - ended > 3600:
            break
        night.insert(0, s)
        last = s.get("startedAt") or ended - 300
    names = {"swap": "bass swap", "beat": "beat mix", "smooth": "smooth", "filter": "filter", "cut": "cut"}
    lines = []
    for n, s in enumerate(night, 1):
        at = s.get("startedAt") or (night[n - 2].get("playedAt") if n > 1 else 0) or 0
        when = time.strftime("%H:%M", time.localtime(at)) if at else "--:--"
        came = s.get("mixedIn") or {}
        how = f"  ({names.get(came['style'], came['style'])}" + (f", {came['bars']} bars" if came.get("bars") else "") \
            + (", 👍" if came.get("rating") == "up" else ", 👎" if came.get("rating") == "down" else "") + ")" \
            if came.get("style") else ""
        lines.append(f"{n:>2}. {when}  {s.get('artist', '')} - {s.get('title', '')}{how}")
    text = "\n".join(lines)
    if copy_it and text and shutil.which("wl-copy"):
        subprocess.run(["wl-copy"], input=text, text=True, timeout=4)
        toast("Tracklist copied", f"{len(lines)} songs, ready to paste", glyph="󰆏")
    return text


def deck_mix_choice(deck, uid):
    """How the mix into song uid should go: (style or None for whatever
    suits, bars or 0, picked by hand for this one song)."""
    picked = (deck.get("mixPicks") or {}).get(uid)
    style = picked if picked in MIX_STYLES else deck.get("mixStyle") if deck.get("mixStyle") in MIX_STYLES else None
    bars = deck.get("mixBars") if deck.get("mixBars") in MIX_LENGTHS else 0
    b = next((s for s in deck["set"] if s["uid"] == uid), None)
    if picked not in MIX_STYLES and deck.get("now") and b:
        # Nothing picked for this one: what you've said about mixes before.
        a = deck["now"]
        learned, learned_bars = mix_learned(a, b, style or mix_style(a, b))
        if learned:
            style, bars = learned, bars or learned_bars
    return style, bars, picked in MIX_STYLES


def deck_mix_preview(deck):
    """How each Beatport song in the set will come in from the one before
    (the playing one, for the first): {uid: {style, bars, picked}}, from
    the choices and what the details say. The mix itself goes by what it
    hears, so a mix it can't line up becomes a cut."""
    if not deck.get("mixes", True):
        return {}
    out, before = {}, deck.get("now")
    for song in deck.get("set") or []:
        if before and before.get("service") == "beatport" == song.get("service"):
            chosen, bars, picked = deck_mix_choice(deck, song["uid"])
            style = chosen or mix_style(before, song)
            out[song["uid"]] = {"style": style, "bars": mix_bars(before, song, style, bars), "picked": picked}
        before = song
    return out


def deck_mix_set(d, args):
    """deck mixes style <style|auto>, bars <0|8|16|32>, view <overlap|stacked|split>, tempo <own|ride>,
    pick <uid> <style|auto>."""
    if args[:1] == ["style"] and len(args) == 2 and args[1] in MIX_STYLES + ("auto",):
        d["mixStyle"] = None if args[1] == "auto" else args[1]
        d["mixes"] = True
    elif args[:1] == ["bars"] and len(args) == 2 and args[1].isdigit() and int(args[1]) in MIX_LENGTHS:
        d["mixBars"] = int(args[1])
    elif args[:1] == ["view"] and len(args) == 2 and args[1] in ("overlap", "stacked", "split"):
        d["mixView"] = args[1]
    elif args[:1] == ["tempo"] and len(args) == 2 and args[1] in ("own", "ride"):
        d["mixTempo"] = args[1]
    elif args[:1] == ["pick"] and len(args) == 3 and args[2] in MIX_STYLES + ("auto",):
        picks = {u: v for u, v in (d.get("mixPicks") or {}).items()
                 if any(x["uid"] == u for x in d["set"])}          # only songs still to come
        if args[2] == "auto":
            picks.pop(args[1], None)
        elif any(x["uid"] == args[1] for x in d["set"]):
            picks[args[1]] = args[2]
        d["mixPicks"] = picks
    else:
        return False
    return True


def deck_mix_due(deck, status):
    """Time to start mixing the song playing into the next."""
    now, coming = deck.get("now") or {}, (deck["set"][:1] or [None])[0]
    if not (deck.get("mixes", True) and coming and now.get("service") == "beatport" == coming.get("service")):
        return False
    # One go per song, except a mix that Pause stopped: played again, the song still mixes out.
    mixed = deck.get("mixNow") or {}
    if deck_queue_room(deck) or (deck.get("sleep") or {}).get("song") \
            or (mixed.get("from") == now["uid"] and mixed.get("stage") != "stopped"):
        return False
    if deck_details_read().get(deck_song_key(coming), {}).get("preview"):
        deck_pass_over(coming)          # known to play only its preview: out, and the song after it is looked at next time round
        return False
    length = status.get("length", 0)
    left = length - status.get("time", 0)
    # A song mixing out early (its outro, a breakdown) is heard in time to take over there
    # (about a minute before it for the mix, a minute to hear and cue).
    out = mix_points(deck_details_read().get(deck_song_key(now), {}), now.get("uid", ""))["out"] or 0
    lead = min(MIX_LEAD_MOST, max(MIX_LEAD, length - out + 120)) if out else MIX_LEAD
    return bool(status.get("playing") and length > 150 and 20 < left <= lead)


def deck_mix_claim(mixing):
    """Take the mix of the playing song, if nobody has: two looks at the Deck
    at once (Play just pressed, and the watcher's own) each found it due, and
    two mixes fought over the second deck. True when it's this one's."""
    took = []
    def claim(d):
        held = d.get("mixNow") or {}
        if (d.get("now") or {}).get("uid") != mixing["from"] \
                or (held.get("from") == mixing["from"] and held.get("stage") != "stopped"):
            return
        # Taken up again after Pause stopped it: quickly, there may be little of the song left.
        d["mixNow"] = {**mixing, "quick": True} if held.get("from") == mixing["from"] else mixing
        took.append(True)
    deck_update(claim)
    return bool(took)


def deck_mix_ready(deck):
    """A mix could start now (Mix now): a Beatport song playing where the
    laptop plays it, another next, and no mix of it under way."""
    now, coming = deck.get("now") or {}, (deck.get("set") or [None])[0]
    return bool(deck.get("playing") and coming and now.get("service") == "beatport" == coming.get("service")
                and not deck_queue_room(deck) and not deck_mixing(deck))


def deck_mixing(deck):
    """A mix of the playing song is being worked out or heard."""
    now = deck.get("mixNow") or {}
    return now.get("stage") in {"cueing", "mixing"} and now.get("from") == (deck.get("now") or {}).get("uid") \
        and time.time() - now.get("at", 0) < MIX_STUCK


def deck_mixed_in(d, from_uid, to_uid, live):
    """The new song has taken over: the set moves along as deck_start would,
    but nothing is started (it's already playing, on deck live)."""
    if (d.get("now") or {}).get("uid") != from_uid or not d["set"] or d["set"][0]["uid"] != to_uid:
        return False
    d["played"] = (d["played"] + [{**d["now"], "playedAt": int(time.time())}])[-DECK_HISTORY:]
    mix = d.get("mixNow") or {}
    came = {"style": mix.get("style"), "bars": mix.get("bars"), "rate": mix.get("rate"),
            "from": d["now"].get("title", ""), "fromKey": deck_song_key(d["now"])}
    d["now"], d["set"] = {**d["set"][0], "startedAt": int(time.time()), "mixedIn": came}, d["set"][1:]
    d["playing"], d["paused"], d["silent"] = True, False, None
    d["mixDeck"] = live
    d["mixNow"] = {**(d.get("mixNow") or {}), "stage": "out"}
    d["expect"] = {"uid": to_uid, "since": time.time()}
    return True


def deck_mix_stop(d):
    """Back to one deck (deck a), before the Deck starts a song itself."""
    if d.get("mixDeck") == "b" or (d.get("mixNow") or {}).get("stage") in {"cueing", "mixing", "out"}:
        beatport_bridge({"type": "deck-close"}, timeout=3)
        beatport_bridge({"type": "mixing", "seconds": 0}, timeout=3)
    d["mixDeck"] = None
    if (d.get("mixNow") or {}).get("stage") in {"cueing", "mixing", "out"}:
        d["mixNow"] = {**d["mixNow"], "stage": "stopped"}


def deck_mix_pause(d):
    """Pause with a mix about: a mix under way stops (the next song's deck
    goes quiet, the playing one back to plain), and the song's own deck
    pauses, keeping its place for Play."""
    stage = (d.get("mixNow") or {}).get("stage")
    live = d.get("mixDeck") or "a"
    if stage in {"cueing", "mixing", "out"}:
        d["mixNow"] = {**d["mixNow"], "stage": "stopped"}
        # The other deck: the next song being cued, or the last one fading out.
        mix_op(mix_other(live), {"type": "pause"})
        if mix_other(live) == "b":
            beatport_bridge({"type": "deck-close"}, timeout=3)
        mix_op(live, {"type": "reset"})
        beatport_bridge({"type": "mixing", "seconds": 0}, timeout=3)
    mix_op(live, {"type": "pause"})


MIX_SYNC_BINS = 96


def mix_gap(env_a, env_b, beat, within=None):
    """How far song b's beats fall after song a's (seconds, either way, up to
    half a beat) from both decks' kick-onset envelopes over the same moments
    (on the shared clock), and how sure: each folded onto the beat, then the
    shift that lines the two up best. (0, 0) when either is empty. With
    `within` (seconds), only shifts that small are looked at, and only a real
    peak among them counts: once two songs are in time, a rolling off-beat
    bassline can line up better half a beat away than the kicks do."""
    def fold(env):
        bins = [0.0] * MIX_SYNC_BINS
        for i, v in enumerate(env.get("rise") or []):
            if v:
                t = (env["t0"] + i * env["dt"]) / 1000
                bins[int((t % beat) / beat * MIX_SYNC_BINS) % MIX_SYNC_BINS] += v
        total = sum(bins)
        n = MIX_SYNC_BINS
        return [(bins[k - 1] + 2 * bins[k] + bins[(k + 1) % n]) / total for k in range(n)] if total else None
    fa, fb = fold(env_a or {}), fold(env_b or {})
    if not fa or not fb:
        return 0.0, 0.0
    n = MIX_SYNC_BINS
    score = [sum(fa[k] * fb[(k + lag) % n] for k in range(n)) for lag in range(n)]
    if within is not None:
        reach = max(1, int(within / beat * n))
        near = [lag % n for lag in range(-reach, reach + 1)]
        best = max(near, key=lambda lag: score[lag])
        if best in (near[0], near[-1]):
            return 0.0, 0.0        # still climbing at the edge: no peak this close
    else:
        best = max(range(n), key=lambda lag: score[lag])
    left, mid, right = score[best - 1], score[best], score[(best + 1) % n]
    bend = 0.5 * (left - right) / (left - 2 * mid + right) if left - 2 * mid + right else 0
    lag = (best + max(-0.5, min(0.5, bend))) % n
    lag = lag - n if lag > n / 2 else lag
    mean = sum(score) / n
    return lag / n * beat, (mid / mean if mean else 0)


MIX_SYNC_LISTEN = 10           # seconds both decks are heard together at the start of a mix
MIX_SYNC_DRIFT = 0.06          # the most the beats can drift between two re-checks (s): more is a mis-hearing
MIX_SYNC_EASE = 0.6            # how much of a re-check's gap is taken up at once
MIX_SYNC_BEND = 0.005          # the most a re-check bends the new song's tempo (of it)
MIX_SYNC_SURE = 1.25            # how clearly the two must line up to be nudged
MIX_SYNC_SMALL = 0.006         # seconds: closer than this is left be


def mix_heard_gap(env_a, env_b, beat, first):
    """How far b's beats fall after a's, from what both decks heard: from the
    hits' attack (sharp, to a few ms) when both have one that lines up
    clearly close by, else from the kicks' thump (to about 20 ms). The thump
    is looked at anywhere in the beat the first time (the plan may be well
    out), only close by after that. Returns gap, sure, which ("attack" or
    "thump"), and the other reading for the log."""
    low = mix_gap(env_a, env_b, beat, within=None if first else MIX_SYNC_DRIFT)
    sharp_a, sharp_b = (env_a or {}).get("attack"), (env_b or {}).get("attack")
    fine = mix_gap(sharp_a, sharp_b, beat, within=MIX_SYNC_DRIFT) if sharp_a and sharp_b else (0.0, 0.0)
    # The thump saying they're far apart, clearly, comes first: the attack only looks close by.
    # (Well apart: the thump is only good to about 20 ms, and one just past what
    # the attack looks over has, heard live, been the attack's 17 ms mis-read as 61.)
    far = first and low[1] >= MIX_SYNC_SURE and abs(low[0]) > MIX_SYNC_DRIFT * 1.5
    if fine[1] >= MIX_SYNC_SURE and not far:
        return fine[0], fine[1], "attack", low
    return low[0], low[1], "thump", fine


MIX_NEARER_LEAD = 34           # seconds before a mix the playing song's beats are heard again (leaving room for
                               # the hearing and the rehearsal after it)
MIX_NEARER_LISTEN = 8          # ...for this long
MIX_NEARER_SURE = 0.2          # ...and believed when they fold on its tempo this clearly, and hold together


def mix_nearer(live, plan, lead, wanted=lambda: True):
    """Where the playing song's beats fall was heard a minute or two before
    the mix starts, or remembered from when it came in, and carried forward on
    its tempo: a song a hair off a whole number (one in the set plays at
    124.15) is a fifth of a second on by then. So half a minute before, they
    are heard again on that tempo, and the plan's start moved onto them.
    Returns the seconds it moved (0 when there wasn't time, or they weren't
    heard clearly enough)."""
    grid = (plan.get("grids") or {}).get("a") or []
    if len(grid) < 2 or grid[1] <= 0 or lead < MIX_NEARER_LEAD - 1:
        return 0.0
    until = time.time() + lead - MIX_NEARER_LEAD
    while time.time() < until:
        time.sleep(min(1.0, max(0.05, until - time.time())))
        if not wanted():
            return 0.0
    bpm = round(60 / grid[1], 3)
    heard = mix_op(live, {"type": "grid", "bpm": bpm, "seconds": MIX_NEARER_LISTEN, "tempos": [bpm]},
                   timeout=MIX_NEARER_LISTEN + 8)
    fold = next(iter(heard.get("folds") or []), None)
    told = {"sure": fold and fold.get("sure"), "split": fold and fold.get("split")}
    if not fold or fold.get("sure", 0) < MIX_NEARER_SURE or fold.get("split", 1) > MIX_SPLIT:
        mix_log("a nearer", {**told, "moved": False})
        return 0.0
    moved = ((fold.get("offset") or 0) - grid[0] + grid[1] / 2) % grid[1] - grid[1] / 2
    mix_log("a nearer", {**told, "ms": round(moved * 1000), "moved": abs(moved) >= MIX_SYNC_SMALL})
    if abs(moved) < MIX_SYNC_SMALL:
        return 0.0
    plan["start"] = round(plan["start"] + moved, 3)
    grid[0] = round((grid[0] + moved) % grid[1], 4)
    return moved


MIX_REHEARSALS = ((6, 9), (4, 6))  # seconds the two are heard together (the new one silent) before a mix, and
                                   # seconds left clear after, to cue the new song again: unhurried, or in a hurry
MIX_SOON_REHEARSED = 19        # seconds ahead a mix asked for now is placed, so the short rehearsal fits


def mix_rehearse(live, idle, plan, enter_ms, say=lambda *x: None, unsure=False):
    """Before a mix, with time in hand: the new song (deck idle) plays
    silently, its beats where the plan puts them (so many whole beats before
    it comes in), both decks are heard over the same seconds, and the plan's
    entry is moved by how far apart the beats were heard to fall: a little
    (the hits' attack, within 60 ms), or a long way only when where a song's
    beats fall was a guess (`unsure`). Leaves the
    new song cued at the entry again. Returns the seconds moved (0 when there
    wasn't time, or nothing was heard clearly), None if the cue was lost."""
    beat = plan["beat"]
    for seconds, clear in MIX_REHEARSALS:
        begin = enter_ms - math.ceil((1 + seconds + 1 + clear) / beat) * beat * 1000    # the same place in the beat, sooner
        if begin - 3000 >= time.time() * 1000 + 1500:
            break
    else:
        return 0.0
    mix_op(idle, {"type": "go", "start": begin, "time": plan["entry"], "rate": plan["rate"], "preroll": 3,
                  "until": begin + (2 + seconds) * 1000, "lanes": {}},
           timeout=max(10, (begin - time.time() * 1000) / 1000 + 10))
    wait = begin / 1000 + 1 - time.time()
    if wait > 0:
        time.sleep(wait)
    heard = {}
    def listen(deck):
        heard[deck] = mix_op(deck, {"type": "envelope", "seconds": seconds}, timeout=seconds + 8)
    threads = [threading.Thread(target=listen, args=(d,)) for d in (live, idle)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    gap, sure, by, other = mix_heard_gap(heard.get(live), heard.get(idle), beat, unsure)
    move = sure >= MIX_SYNC_SURE and abs(gap) >= MIX_SYNC_SMALL
    mix_log("sync ahead", {"gap ms": round(gap * 1000), "sure": round(sure, 2), "by": by,
                           "other ms": round(other[0] * 1000), "other sure": round(other[1], 2), "moved": move})
    if move:
        # b late by gap: it comes in that much further on (in its own time).
        entry = plan["entry"] + gap * plan["rate"]
        plan["entry"] = round(entry if entry >= 0 else entry + beat * plan["rate"], 3)
    cued = mix_op(idle, {"type": "cue", "time": plan["entry"], "rate": plan["rate"]}, timeout=10)
    if not cued.get("ok"):
        say("couldn't cue the new song again", cued)
        return None
    return gap if move else 0.0


def mix_resync(plan, old):
    """Once both songs play, hear them together for a few seconds (before
    the new one's bass comes in) and nudge the new one's beats onto the old
    one's: the plan's own guess of where its beats fall can be out by a few
    tens of milliseconds on a soft kick. Logged either way."""
    new = plan["live"]
    if plan["style"] == "cut":
        return 0.0          # the old song is gone before the new one plays: nothing to line up
    begin = plan["startMs"] / 1000 + plan["enter"] + 0.5
    if time.time() < begin:
        time.sleep(begin - time.time())
    seconds = max(5, min(MIX_SYNC_LISTEN, plan["swap"] - plan["enter"] - 4))
    if plan.get("unsure"):
        seconds = 4             # the beats were lined up on a guess: hear them and put them right at once
    heard = {}
    def listen(deck):
        heard[deck] = mix_op(deck, {"type": "envelope", "seconds": seconds}, timeout=seconds + 8)
    threads = [threading.Thread(target=listen, args=(d,)) for d in (old, new)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    # Anywhere in the beat only when a song's beats were placed on a guess.
    gap, sure, by, other = mix_heard_gap(heard.get(old), heard.get(new), plan["beat"], bool(plan.get("unsure")))
    nudge = sure >= MIX_SYNC_SURE and abs(gap) >= MIX_SYNC_SMALL
    if nudge:
        # b late by gap: it should be that much further on (in its own time).
        mix_op(new, {"type": "shift", "seconds": round(gap * plan["rate"], 4)})
    told = lambda: {"gap ms": round(gap * 1000), "sure": round(sure, 2), "by": by,
                    "other ms": round(other[0] * 1000), "other sure": round(other[1], 2)}
    mix_log("sync", {**told(), "nudged": nudge})
    first = gap if nudge else 0.0
    # Then again every 4 bars while both are heard, and if the beats keep
    # drifting the same way, the tempo was a touch off: put it right too.
    rate, last, drift = plan["rate"], None, 0.0
    every = 4 * 4 * plan["beat"]
    seconds = min(seconds, max(4, every - 2))
    end = plan["endMs"] / 1000 - MIX_SYNC_LISTEN / 2 - 2
    while time.time() + every / 2 + seconds < end:
        time.sleep(max(0.0, every - seconds))
        heard = {}
        threads = [threading.Thread(target=listen, args=(d,)) for d in (old, new)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        gap, sure, by, other = mix_heard_gap(heard.get(old), heard.get(new), plan["beat"], False)
        # Once in time, the beats can only drift a little in 4 bars, so only a
        # small shift is looked for (a rolling off-beat bassline lines up best
        # half a beat away), and a big one is never a reason to jump.
        if sure < MIX_SYNC_SURE or abs(gap) > MIX_SYNC_DRIFT:
            mix_log("sync again", {**told(), "nudged": False})
            last, drift = None, 0.0
            continue
        # Most of the way, not all of it: readings a few bars apart differ by
        # 10-20 ms on their own, and chasing each one whole swings back and forth.
        op = {"type": "shift", "seconds": round(gap * rate * MIX_SYNC_EASE, 4)}
        if last and abs(gap) >= MIX_SYNC_SMALL and drift * gap > 0:
            # b fell behind by gap over that time, and did last time too: it plays
            # that much too slowly (one reading alone may just be the listening).
            # Only ever a hair: a tempo heard right is out by well under 1%.
            rate = round(max(rate * (1 - MIX_SYNC_BEND), min(rate * (1 + MIX_SYNC_BEND), rate * (1 + gap / (time.time() - last)))), 5)
            op["rate"] = rate
        if abs(gap) >= MIX_SYNC_SMALL:
            mix_op(new, op)
        last, drift = time.time(), (gap if abs(gap) >= MIX_SYNC_SMALL else 0.0)
        mix_log("sync again", {**told(), "rate": rate})
    return first


MIX_LOG = STATE.parent / "deck-mix.log"


def mix_log(*parts):
    """A line about a mix in deck-mix.log (what was heard, the plan, why one
    didn't happen), kept short."""
    try:
        if MIX_LOG.is_file() and MIX_LOG.stat().st_size > 200_000:
            MIX_LOG.write_text("\n".join(MIX_LOG.read_text().splitlines()[-400:]) + "\n")
        with open(MIX_LOG, "a") as log:
            log.write(time.strftime("%H:%M:%S ") + " ".join(
                json.dumps(p, default=str) if isinstance(p, (dict, list)) else str(p) for p in parts)[:800] + "\n")
    except OSError:
        pass


def deck_drop_previews():
    """Songs still to come that Beatport only previews here (found as their
    details came in) are taken out of the set before their turn, with one
    note saying how many: each would play two minutes and stop."""
    known = deck_details_read()
    gone = []
    def drop(d):
        coming = deck_mix_coming(d)
        for song in list(d["set"]):
            if song.get("service") == "beatport" and known.get(deck_song_key(song), {}).get("preview") \
                    and not (coming and coming["uid"] == song["uid"]):
                d["set"].remove(song)
                gone.append(song)
    deck_update(drop)
    if gone:
        deck_after_edit()
        names = ", ".join(x.get("title", "") for x in gone[:3]) + (f" and {len(gone) - 3} more" if len(gone) > 3 else "")
        toast(f"Left out {len(gone)} song{'s' if len(gone) != 1 else ''}: only a preview plays here",
              f"{names} · Beatport doesn't stream {'them' if len(gone) != 1 else 'it'} in this country", glyph="󰒭")
    return gone


def deck_pass_over(song):
    """A song that can't be played in full here (Beatport only gives its
    preview) is taken out of what's to come, and said so; the set carries
    on with the song after it."""
    def drop(d):
        d["set"] = [x for x in d["set"] if x["uid"] != song["uid"]]
    deck_update(drop)
    deck_after_edit()
    toast("Passed over: only a preview plays here", f"{song.get('title', '')} · Beatport doesn't stream it in this country", glyph="󰒭")


def deck_mix_run():
    """deck mixes go: mix the playing song into the next, then move the set
    along. Run by the watcher, in the background."""
    # One at a time: the one before (stopped by Pause, say) may still be letting go of the decks.
    DECK_MIX_LOCK.parent.mkdir(parents=True, exist_ok=True)
    lock = open(DECK_MIX_LOCK, "a")
    for _ in range(40):
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except OSError:
            time.sleep(0.5)
    else:
        return
    try:
        deck_mix_run_locked()
    finally:
        lock.close()


MIX_RETRY_LEFT = 75            # seconds of the playing song a failed mix needs left to try once more


def deck_health(deck):
    """The Deck's light: {level: ok | warn | bad, notes: [...]}, from what's
    cheap to know at once (the add-on answering, the sign-ins last checked,
    the last mix). Every note says what's wrong in a few words."""
    notes, level = [], "ok"
    def note(text, bad=False):
        nonlocal level
        notes.append(text)
        level = "bad" if bad or level == "bad" else "warn"
    services = {s.get("service") for s in ([deck["now"]] if deck.get("now") else []) + deck["set"][:12]}
    browser = services & {"beatport", "ytmusic", "applemusic", "youtube"}
    have = addon_version() if browser else ""
    if have is None:
        note("Chrome's Baseline add-on isn't answering: is Chrome open?", bad=True)
    elif have and have != addon_wanted():
        note("An add-on update waits for a quiet moment")
    accounts = accounts_cached()
    for service in sorted(browser):
        if accounts.get(service) is False:
            note(f"{ACCOUNT_APPS[service][0]} is signed out", bad=True)
    mix = deck.get("mixNow") or {}
    if mix.get("stage") == "failed" and time.time() - (mix.get("at") or time.time()) < 900:
        note("The last mix didn't come together, so that song came in plainly")
    if deck.get("unplayable") and time.time() - deck["unplayable"].get("at", 0) < 300:
        note(f"{deck['unplayable']['title'][:40]} wouldn't play")
    return {"level": level, "notes": notes}


def deck_heal():
    """The light's Fix: what can be put right without stopping the music:
    the sign-ins checked (Beatport signed back in), an add-on update taken
    while nothing plays from it, and the Deck's spare Beatport windows tidied
    when no mix is using them."""
    deck = deck_read()
    write_atomic(ACCOUNTS, json.dumps({**accounts_cached(), "beatportTried": 0}) + "\n")
    state = accounts_check()
    if addon_version() not in (None, addon_wanted()):
        addon_reload()
    if not deck_mixing(deck) and not deck.get("mixDeck") == "b":
        beatport_bridge({"type": "deck-close"}, timeout=5)
    out = [k for k, v in (state or {}).items() if v is False and k in ACCOUNT_APPS]
    toast("The Deck is checked", ("Still signed out: " + ", ".join(ACCOUNT_APPS[k][0] for k in out)) if out
          else "Signed in everywhere it plays from", glyph="󰄬" if not out else "󰀦")


def deck_mix_run_locked():
    deck = deck_read()
    now = deck.get("mixNow") or {}
    a = deck.get("now")
    b = deck["set"][0] if deck["set"] else None
    if not a or not b or now.get("from") != a["uid"] or now.get("to") != b["uid"] or now.get("stage") != "cueing":
        return      # (a second runner, started while the first still had the decks, finds its mix already had its go)
    details = deck_details_read()
    points = (deck.get("mixPoints") or {}).get(b["uid"]) or {}
    a, b = deck_mix_song(a, details, {"out": points.get("out")}), deck_mix_song(b, details, {"entry": points.get("entry")})
    live = deck.get("mixDeck") or "a"
    cue_stop()              # listening ahead uses the other deck: the mix needs it now
    mark = lambda **fields: deck_update(lambda d: d["mixNow"].update(fields)
                                        if (d.get("mixNow") or {}).get("from") == a["uid"] else None)
    route = (lambda: deck_stream_route(DECK_STREAM_SINK)) if deck_where_room(deck) else None
    def wanted():
        d = deck_read()
        return d["playing"] and (d.get("now") or {}).get("uid") == a["uid"] \
            and (d.get("mixNow") or {}).get("stage") == "cueing" and (d.get("mixNow") or {}).get("from") == a["uid"]
    style, bars, chosen = deck_mix_choice(deck, b["uid"])
    plan = deck_mix(a, b, live=live, route=route, wanted=wanted, log=mix_log, style=style, bars=bars, chosen=chosen,
                    soon=bool(now.get("soon")), quick=bool(now.get("quick")))
    mix_log("mix", a.get("title"), "→", b.get("title"), plan and {k: v for k, v in plan.items() if k != "lanes"})
    if not plan:
        if deck_details_read().get(deck_song_key(b), {}).get("preview"):
            deck_pass_over(b)
            deck_update(lambda d: d.update(mixNow=None) if (d.get("mixNow") or {}).get("from") == a["uid"] else None)
            return
        if now.get("soon"):
            # Mix now couldn't: the usual mix near the end can still have a go.
            deck_update(lambda d: d.update(mixNow=None) if (d.get("mixNow") or {}).get("from") == a["uid"] else None)
            return
        look = mix_op(live, {"type": "look"})
        left = (look.get("duration") or 0) - (look.get("time") or 0)
        if not now.get("retry") and wanted() and not look.get("paused") and left > MIX_RETRY_LEFT:
            # Once more, quickly, from a fresh second window: a deck window lost
            # (Chrome reloading the add-on, a page that never loaded) is the usual
            # reason, and a fresh one usually mixes.
            mix_log("the mix didn't come together: trying once more", {"left": round(left)})
            if live == "a":
                beatport_bridge({"type": "deck-close"}, timeout=5)
            mark(retry=1, quick=True)
            return deck_mix_run_locked()
        mark(stage="failed", at=int(time.time()))
        return
    takeover = plan["startMs"] / 1000 + plan["swap"]
    mark(stage="mixing", style=plan["style"], bars=plan["bars"], rate=plan["rate"], startMs=plan["startMs"],
         endMs=plan["endMs"], takeover=takeover, live=plan["live"], entry=plan["entry"], enter=plan["enter"],
         fromAt=plan["start"], grids=plan["grids"], seconds=plan["seconds"],
         curves=mix_curves(plan["lanes"], plan["seconds"]))
    # Both songs heard together, the new one's beats nudged onto the old one's.
    mix_resync(plan, live)
    moved = False
    while time.time() * 1000 < plan["endMs"] + 500:
        time.sleep(0.4)
        d = deck_read()
        mine = (d.get("mixNow") or {}).get("from") == a["uid"]
        playing_uid = (d.get("now") or {}).get("uid")
        if not mine or d["mixNow"].get("stage") not in {"mixing", "out"} or not d["playing"] \
                or playing_uid != (b["uid"] if moved else a["uid"]):
            # Paused, Next, another song: stop mixing now, whichever deck is heard.
            for deck_name in ("a", "b"):
                mix_op(deck_name, {"type": "reset"})
            if not d["playing"]:
                mix_op("a", {"type": "pause"})
                mix_op("b", {"type": "pause"})
            beatport_bridge({"type": "mixing", "seconds": 0})
            mark(stage="stopped")
            return
        if not moved and time.time() >= takeover:
            moved = bool(deck_update(lambda d: deck_mixed_in(d, a["uid"], b["uid"], plan["live"])))
            if not moved:
                break
    deck_mix_finish(plan, live)
    if plan["live"] == "a":
        beatport_bridge({"type": "deck-close"})
    deck_update(lambda d: d["mixNow"].update(stage="done") if (d.get("mixNow") or {}).get("from") == a["uid"] else None)


DECK_UNPLAYABLE_TRIES = 3     # songs in a row that won't play before the Deck stops


def deck_start(deck, song=None, start_at=0, tries=0, natural=False, room_after=None):
    """Play song (or the next in the set) wherever the Deck plays. A song its
    app can't play is passed over for the next, so the Deck never sits
    "playing" in silence. In a Sonos room, natural is the song before ending
    by itself (the room still has the end of a streamed song to play), and
    room_after is how long the room's own song has left (a streamed song
    starts on the laptop that far ahead)."""
    was = deck.get("now") or deck.pop("was", None)
    was_playing = deck.get("playing")
    if song is None:
        if not deck["set"]:
            deck["playing"] = False
            return False
        song = deck["set"].pop(0)
    if deck.get("now") and deck["now"]["uid"] != song["uid"]:
        deck["played"] = (deck["played"] + [{**deck["now"], "playedAt": int(time.time())}])[-DECK_HISTORY:]
    deck_mix_stop(deck)
    if not was or was.get("uid") != song["uid"]:
        song = {k: v for k, v in song.items() if k != "mixedIn"}
        song["startedAt"] = int(time.time())       # for the night's tracklist
    deck["now"] = song
    deck["set"] = [s for s in deck["set"] if s["uid"] != song["uid"]]
    deck["playing"] = True
    deck["paused"] = False
    deck["silent"] = None
    room = deck_where_room(deck)
    if room and deck_streams(deck, song):
        return deck_start_streamed(deck, room, song, was, was_playing, start_at, tries, room_after)
    if room:
        sn = sonos_apple_sn()
        if not sn:
            toast("Sonos needs one Apple Music song first", "Play any Apple Music song in a room once (Send to Sonos does it)",
                  glyph="󰀦")
            deck["playing"] = False
            return False
        pushed = deck.get("pushed") or []
        on_queue = (sonos_call(room["ip"], "AVTransport", "GetMediaInfo", {"InstanceID": 0}) or {}).get(
            "CurrentURI", "").startswith("x-rincon-queue:")
        streamed_before = was_playing and was and was.get("uid") != song["uid"] and deck_streams(deck, was)
        if streamed_before and natural and start_at <= 2:
            # A streamed song just ended on the laptop: the room is a few
            # seconds behind, so it plays the end of it before its queue starts.
            deck_quiet(was)
            deck["pushed"], deck["pushedFrom"] = [], 1
            wait = max(0.5, deck_stream_lag() - DECK_STREAM_QUEUE_EARLY)
            deck_room_switch_soon(deck, "queue", wait)
            toast(f"Playing in {room['name']}", f"{song['title']} · {song['artist']}", art=song.get("thumb", ""))
            deck["expect"] = {"uid": song["uid"], "since": time.time() + wait}
            deck_watch()
            return True
        if start_at <= 2 and on_queue and song["uid"] in pushed and sonos_call(
                room["ip"], "AVTransport", "Seek",
                {"InstanceID": 0, "Unit": "TRACK_NR", "Target": (deck.get("pushedFrom") or 1) + pushed.index(song["uid"])}) is not None:
            # Already in the room's queue (Next, or a song further on): jump to it.
            sonos_call(room["ip"], "AVTransport", "Play", {"InstanceID": 0, "Speed": 1})
        else:
            deck["roomSwitch"] = None
            deck["pushed"] = deck_sonos_push(room, deck_queue_run(deck, [song] + deck["set"]), sn, start_at)
            deck["pushedFrom"] = 1
            if deck.get("crossfade"):
                sonos_call(room["ip"], "AVTransport", "SetCrossfadeMode", {"InstanceID": 0, "CrossfadeMode": 1})
            laptop = laptop_track()
            if laptop and laptop["playing"] and media_command("pause") != "tab":
                quiet_out("busctl", "--user", "call", laptop["player"], "/org/mpris/MediaPlayer2", "org.mpris.MediaPlayer2.Player", "Pause")
        deck_sonos_soon()
        if streamed_before:
            deck_quiet(was)         # skipped off a streamed song: the laptop stops it
        if song["uid"] not in deck["pushed"]:
            toast(f"{song['title']} isn't on Apple Music", "Sonos plays the Deck from Apple Music; skipped it", glyph="󰀦")
        toast(f"Playing in {room['name']}", f"{song['title']} · {song['artist']}", art=sonos_now(room)["track"].get("art", ""))
    else:
        # One app at a time: the one that played before stops. When it can be
        # paused on its own, the new song starts first (no silence between);
        # otherwise it's paused first, so the pause can't catch the new one.
        other = was and was.get("service") != song.get("service") and was_playing
        if other and deck_can_quiet(was):
            played = deck_play_laptop(song, start_at)
            deck_quiet(was)
        else:
            if other:
                deck_quiet(was)
            played = deck_play_laptop(song, start_at)
        if played == "signed out":
            return deck_signed_out(deck, song)
        if played is False:
            return deck_unplayable(deck, song, was, tries)
    deck["expect"] = {"uid": song["uid"], "since": time.time()}
    deck_watch()
    return True


def deck_start_streamed(deck, room, song, was, was_playing, start_at, tries, room_after):
    """deck_start for a song the room hears through the live stream: it plays
    on the laptop (into the silent output), and the room listens. room_after:
    the room's own song has that long left, so it switches over then; it
    starts at once otherwise (or keeps listening, if it already is)."""
    switch_at = time.time() + room_after if room_after else 0
    info = deck_stream_ensure()
    if not info:
        deck["playing"] = False
        toast("The room can't hear the laptop", "The live stream didn't start: see deck-stream in the Deck's check", glyph="󰀦")
        return False
    # Moving an already playing song into a room: it carries on, no restart.
    carrying = was and was.get("uid") == song["uid"] and was_playing \
        and song_key((laptop_track() or {}).get("title", "")) == song_key(song["title"])
    deck_stream_route(DECK_STREAM_SINK)
    if not carrying:
        write_atomic(DECK_STREAM_MARK, f"{time.time():.2f}\n")
        other = was and was_playing and was.get("uid") != song["uid"] and deck_streams(deck, was) \
            and was.get("service") != song.get("service")
        if other and deck_can_quiet(was):
            played = deck_play_laptop(song, start_at)
            deck_quiet(was)
        else:
            if other:
                deck_quiet(was)
            played = deck_play_laptop(song, start_at)
        if played == "signed out":
            return deck_signed_out(deck, song)
        if played is False:
            return deck_unplayable(deck, song, was, tries)
    # Chrome may open a new sound stream as the song starts: catch it at
    # once, so the laptop's own speaker doesn't let a moment out.
    caught = time.time() + DECK_STREAM_CATCH
    while time.time() < caught:
        deck_stream_route(DECK_STREAM_SINK)
        time.sleep(0.1)
    deck["pushed"], deck["pushedFrom"] = [], 1
    after = switch_at - time.time() if switch_at else 0
    if after > 0.5:
        deck_room_switch_soon(deck, "live", after)
    elif not deck_room_on_live(room, info):
        deck["roomSwitch"] = None
        deck_room_live(room, info)
    toast(f"Playing in {room['name']}", f"{song['title']} · {song['artist']}", art=song.get("thumb", ""))
    deck["expect"] = {"uid": song["uid"], "since": time.time()}
    deck_watch()
    return True


def deck_unplayable(deck, song, was, tries):
    """song wouldn't start: it doesn't count as played; the next one starts
    instead, or after a few in a row the Deck stops and says why."""
    deck["now"] = None
    deck["was"] = was
    deck["unplayable"] = {"title": song["title"], "artist": song.get("artist", ""), "at": int(time.time())}
    app = {"applemusic": "Apple Music", "ytmusic": "YouTube Music", "beatport": "Beatport"}.get(song.get("service"), "Its app")
    if deck["set"] and tries + 1 < DECK_UNPLAYABLE_TRIES:
        toast(f"Skipped {song['title'][:60]}", f"{app} couldn't play it, so the next song is on",
              glyph="󰒭")
        return deck_start(deck, tries=tries + 1)
    deck["playing"] = False
    toast(f"{app} couldn't play {song['title'][:60]}",
          "The Deck has stopped. Press Play to try the next song", glyph="󰝛")
    return False


def deck_page(song, op):
    """An op for the page a song plays in (YouTube Music or Beatport)."""
    request = {"type": "page", "op": op}
    if song.get("service") == "ytmusic":
        request["site"] = "ytmusic"
    return beatport_bridge(request, timeout=3) or {}


def deck_can_quiet(song):
    """Can the app a song plays in be paused on its own, without touching any
    other tab? (Apple Music always; the others with add-on 1.12.)"""
    if song.get("service") == "applemusic":
        return True
    reply = deck_page(song, {"type": "pause-media", "dry": True})
    # Beatport's player isn't an element on the page; its bar's Pause button is.
    return bool(reply.get("ok")) and (reply.get("count", 0) > 0 or song.get("service") == "beatport")


def deck_quiet(song):
    """Pause the app a song played in (switching to another app mid-song)."""
    if song.get("service") == "applemusic":
        am_bridge({"action": "pause"}, timeout=4)
        return
    reply = deck_page(song, {"type": "pause-media"})
    if song.get("service") == "beatport" and reply.get("ok") and not reply.get("count"):
        if beatport_player_playing():
            beatport_bridge({"type": "page", "op": {"type": "click", "label": "^Pause$", "region": "bar", "wait": 1500}}, timeout=4)
        return
    if not reply.get("ok") or not reply.get("count"):
        media_command("pause")


def deck_previous(deck):
    """Back: to the start of the song if it's a few seconds in, else the song
    before it (from what's played), with this one next again."""
    if deck.get("now") and deck["playing"] and deck_status(deck).get("time", 0) > 5:
        return deck_start(deck, deck["now"])
    if not deck["played"]:
        return deck_start(deck, deck["now"]) if deck.get("now") else False
    before = deck["played"].pop()
    if deck.get("now"):
        deck["set"].insert(0, deck["now"])
        deck["was"] = deck["now"]   # its app stops, if the one before plays elsewhere
        deck["now"] = None          # so it isn't counted as played again
    return deck_start(deck, before)


def deck_watch():
    """Start the watcher if it isn't running."""
    try:
        with open(DECK_RUN_LOCK, "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return
    except OSError:
        return
    subprocess.Popen([str(REPO / "bin/afterlight"), "deck", "run"], stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


def deck_tick(last):
    """One look at the player: move the set along when a song ends, follow a
    Sonos room through its queue, step back if you've taken over. Returns the
    status for next time."""
    deck = deck_read()
    deck_closing(deck)
    if deck_settle_due(deck):
        uids = set(deck["autodjSettle"]["uids"])
        # Auto-DJ tidying its own songs isn't yours to undo: Ctrl+Z stays with what you did.
        deck_update(lambda d: (deck_tidy(d, uids), d.update(autodjSettle=None)))
        deck_after_edit()
    deck_fade_heal()
    deck_battery_watch(deck)
    if not deck["playing"] or not deck.get("now"):
        DECK_OUT.clear()        # unplugged while paused: Play carries on through the speaker
        return None
    if deck_unplugged(deck):
        return None
    if deck_autodj_due(deck):
        # Marked busy now, not when the fill gets going: the next tick mustn't start another.
        deck_update(lambda d: d.update(autodjAt=time.time(), autodjBusy={"at": time.time(), "toward": "", "seed": ""}))
        service = (deck.get("now") or {}).get("service") or "applemusic"
        subprocess.Popen([str(REPO / "bin/afterlight"), "deck", "fill", "--auto", "--service", service], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    if deck_sleep_due(deck):
        deck_update(lambda d: (deck_pause(d), d.update(sleep=None)) if d["playing"] else None)
        toast("Good night", "The Deck stopped, as asked", glyph="󰒲")
        return None
    if deck_voice_due(deck):
        rid = deck["now"]["rid"]
        deck_update(lambda d: d.update(spoken=((d.get("spoken") or []) + [rid])[-200:]))
        subprocess.Popen([str(REPO / "bin/afterlight"), "deck", "say", deck["now"]["uid"]], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    # The next song has a dedication: have its clip ready (in the voice picked,
    # and as an mp3 for a room) long before it's needed.
    coming = deck["set"][0] if deck["set"] else None
    if coming and deck_voice_due({**deck, "now": coming}) and not deck_voice_made(coming, deck) \
            and time.time() - (deck.get("voicePrep") or {}).get(coming["rid"], 0) > 45:
        deck_update(lambda d: d.update(voicePrep={coming["rid"]: time.time()}))
        subprocess.Popen([str(REPO / "bin/afterlight"), "deck", "voice", "make", coming["rid"]], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    if (deck.get("voiceUntil") or 0) > time.time():
        return last         # a Sonos room is saying a dedication: don't follow its queue meanwhile
    if deck_switch_pending(deck):
        return last         # the room is switching between its queue and the live stream
    status = deck_status(deck)
    write_atomic(DECK_NOW, json.dumps({**status, "uid": deck["now"]["uid"], "at": time.time()}) + "\n")
    room = deck_queue_room(deck)
    if room:
        # The room plays the queue itself: follow which song it's on.
        index = status.get("track", 0) - deck.get("pushedFrom", 1)
        pushed = deck.get("pushed") or []
        if 0 < index < len(pushed) and pushed[index] != deck["now"]["uid"]:
            uid = pushed[index]
            def advance(d):
                ordered = [d["now"]] + d["set"] if d.get("now") else d["set"]
                at = next((i for i, s in enumerate(ordered) if s["uid"] == uid), None)
                if at is None:
                    return
                d["played"] = (d["played"] + [{**x, "playedAt": int(time.time())} for x in ordered[:at]])[-DECK_HISTORY:]
                d["now"], d["set"] = ordered[at], ordered[at + 1:]
            deck_update(advance)
        # The next song has a dedication: as this one ends, the room says it
        # first and then goes straight into the song.
        left = status.get("length", 0) - status.get("time", 0)
        # (A room that crossfades starts the next song some seconds before
        # this one's end: the voice has to come in before that.)
        if status.get("playing") and status.get("length") and 0 < left <= (ROOM_SAY_LEAD_FADE if deck.get("crossfade", True) else ROOM_SAY_LEAD) \
                and 0 <= index < len(pushed) - 1:
            coming = next((s for s in deck["set"][:1] if s["uid"] == pushed[index + 1]), None)
            if coming and deck_voice_due({**deck, "now": coming}):
                rid = coming["rid"]
                deck_update(lambda d: d.update(spoken=((d.get("spoken") or []) + [rid])[-200:]))
                subprocess.Popen([str(REPO / "bin/afterlight"), "deck", "say", coming["uid"], "--before"], stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        # The last of a run of queued songs, and the next one streams: start
        # it on the laptop a few seconds early, and the room switches over
        # to the live stream as its song ends (from the song's first beat).
        coming = deck["set"][0] if deck["set"] else None
        if coming and deck_streams(deck, coming) and pushed and index == len(pushed) - 1 and left <= 90:
            deck_stream_soon()
        if coming and deck_streams(deck, coming) and pushed and index == len(pushed) - 1 \
                and deck.get("handoff") != deck["now"]["uid"] and status.get("playing") and status.get("length") \
                and left <= DECK_STREAM_PREROLL.get(coming.get("service"), 6.0) + 2.5:
            uid = deck["now"]["uid"]
            deck_update(lambda d: d.update(handoff=uid))
            deck_update(lambda d: deck_start(d, room_after=max(0.0, left))
                        if d.get("playing") and (d.get("now") or {}).get("uid") == uid else None)
            return None
        # Near the end of what the room was given: give it the next songs.
        if pushed and index >= len(pushed) - 3 and len(deck["set"]) > len(pushed) - 1 - max(index, 0):
            deck_sonos_soon()
        return status
    if last is None or time.time() - (deck.get("expect") or {}).get("since", 0) < 6:
        return status       # give a song a moment to start
    if deck_mixing(deck):
        return status       # a mix is under way: deck mixes go moves the set along
    if deck_mix_due(deck, status):
        mixing = {"from": deck["now"]["uid"], "to": deck["set"][0]["uid"], "at": time.time(), "stage": "cueing"}
        if deck_mix_claim(mixing):
            subprocess.Popen([str(REPO / "bin/afterlight"), "deck", "mixes", "go"], stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        return status
    stall = deck_stalled(deck, status, last)
    if stall is not None:
        return stall or None
    song = deck["now"]
    if deck_sample_playing(deck, song, status):
        return status
    started = (deck.get("expect") or {}).get("since")
    def same(d):
        return d.get("playing") and (d.get("now") or {}).get("uid") == song["uid"] \
            and (d.get("expect") or {}).get("since") == started
    left = status.get("length", 0) - status.get("time", 0)
    deck_prime_next(deck, song, status, left)
    # Nearly over, with more to come: crossfade (fade it out, the next one
    # coming in under it), unless it's set to go straight on.
    # (Not when the player has the next song in hand already, deck_prime_next: it
    # runs on into it by itself with no gap at all, which no fade-and-skip can
    # match in one player, and the Deck follows.)
    handed = deck_read().get("primed") or {}
    runs_on = handed.get("after") == song["uid"] and bool(handed.get("id")) and bool(deck["set"]) \
        and str(deck["set"][0].get("id")) == handed["id"]
    if status.get("playing") and status.get("length", 0) > 40 and 0 < left <= 8 and deck["set"] and deck.get("crossfade", True) \
            and deck.get("handoff") != song["uid"] and not (deck.get("sleep") or {}).get("song") and not runs_on:
        deck_update(lambda d: d.update(handoff=song["uid"]))
        was = deck_handoff(song, left)
        if was is not None:
            deck_update(lambda d: deck_start(d, natural=True) if same(d) else None)
            deck_app_volume(song, was)
            deck_fade_mark(None)
            return None
    ran_out = last.get("length", 0) and last.get("time", 0) >= last["length"] - 12
    if song["service"] == "applemusic":
        # Apple sometimes plays a song under another catalogue number (the
        # same recording in another album): it's only "something else" when
        # the title differs too.
        changed = status.get("id") and status["id"] != song["id"] \
            and song_key(status.get("title", "")) != song_key(song["title"])
        stopped = not status["playing"] and status.get("time", 0) == 0 and last.get("time", 0) > 5
    else:
        changed = status.get("title") and song_key(status["title"]) != song_key(song["title"])
        # Not "something else" when it's the next song, sitting paused on the
        # second deck after a mix into it fell through (Chrome names whichever
        # tab it likes): that stopped the set, the Deck counting itself paused.
        held = deck.get("mixNow") or {}
        if changed and song["service"] == "beatport" and not status.get("playing") and deck["set"] \
                and held.get("from") == song["uid"] and held.get("to") == deck["set"][0]["uid"] \
                and song_key(status["title"]) == song_key(deck["set"][0]["title"]):
            changed = False
        # A Beatport track's page plays that track and stops: at its very end and
        # not playing, it has finished. (The fade into the next song usually gets
        # there first; when it can't, the set stopped here for good.)
        stopped = song["service"] == "beatport" and not status.get("playing") and status.get("length", 0) > 40 \
            and status.get("time", 0) >= status["length"] - 1.5
    if not (changed or stopped):
        return status
    # The player ran on by itself into the song it was handed ahead of time
    # (deck_prime_next): that's the song finishing, whatever the last reading
    # said (Apple reports the old song at 0:00 for a moment as it goes).
    if changed and song["service"] == "applemusic" and runs_on and str(status.get("id")) == handed.get("id"):
        ran_out = True
    # Only if the song judged is still the Deck's (same): pressing Next (or
    # Previous, or playing a song) while this looked would otherwise skip again.
    if ran_out or stopped or not last.get("length"):
        deck_update(lambda d: deck_start(d, natural=True) if same(d) else None)        # the song finished: next
    else:
        # You played something else; or nothing plays at all (a Beatport page
        # Chrome wouldn't start), when the Deck counts as paused, so Play tries again.
        quiet = not status.get("playing")
        deck_update(lambda d: d.update(playing=False, paused=quiet) if same(d) else None)
    return None


DECK_SAMPLE = {}               # the song last started again because only its sample was playing


def deck_sample_playing(deck, song, status):
    """Beatport's page now and then starts a track's two-minute sample though
    it streams the whole of it (seen once: a 5:28 song that played 2:00 and
    stopped the set). When what plays is two minutes long and the song is
    known to be a good deal longer, it's started again, once per song. True
    when it was."""
    if song.get("service") != "beatport" or deck.get("mixDeck") or not status.get("playing"):
        return False
    known = deck_details_read().get(deck_song_key(song), {})
    full, heard = known.get("length") or song.get("length") or 0, status.get("length") or 0
    if not (0 < heard <= 150 and full > heard + 45) or known.get("preview") or DECK_SAMPLE.get("uid") == song["uid"]:
        return False
    DECK_SAMPLE["uid"] = song["uid"]
    mix_log("only the sample was playing: started again", song.get("title"), {"plays": heard, "is": full})
    deck_play_laptop(song)
    started = time.time()
    deck_update(lambda d: d.update(expect={"uid": song["uid"], "since": started})
                if (d.get("now") or {}).get("uid") == song["uid"] else None)
    return True


PRIME_LEAD = 30                # seconds before a song's end its successor is handed to the player


def deck_prime_next(deck, song, status, left):
    """In a song's last half minute, hand Apple's player the song after it (when
    both are Apple Music's, on the laptop), so the change is gapless. Once per
    pair; a set changed since is simply started the usual way."""
    coming = deck["set"][0] if deck["set"] else None
    if not (coming and status.get("playing") and song.get("service") == "applemusic" == coming.get("service")
            and status.get("length", 0) > 60 and 10 < left <= PRIME_LEAD and not deck_queue_room(deck)):
        return
    if (deck.get("primed") or {}).get("after") == song["uid"]:
        return
    reply = am_bridge({"action": "prime", "id": str(coming["id"])}, timeout=6) or {}
    deck_update(lambda d: d.update(primed={"after": song["uid"], "id": str(coming["id"]) if reply.get("ok") else ""}))


def deck_run():
    """The watcher: one at a time, until the Deck stops playing."""
    with open(DECK_RUN_LOCK, "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        deck_fade_heal()
        DECK_STALL.clear()
        DECK_OUT.clear()
        last, idle = None, 0
        while idle < 3:
            try:
                status = deck_tick(last)
            except Exception:       # a flaky player never kills the watcher
                status = last
            idle = idle + 1 if status is None else 0
            last = status
            deck = deck_read()
            if deck_where_room(deck) is None:
                time.sleep(1.5)
            elif deck_voice_soon(deck, status):
                time.sleep(0.6)     # a dedication to say as this song ends: looked at often enough to catch its last seconds
            else:
                time.sleep(2.5)


ROOM_SAY_LEAD = 4              # seconds before a song's end a room is given the next one's dedication
ROOM_SAY_LEAD_FADE = 15        # ...when the room crossfades (it starts the next song about twelve seconds early)


def deck_voice_soon(deck, status):
    """In a room, the song playing has under twenty-five seconds left and the next
    one has a dedication to say first. (Looked at every few seconds, the
    Deck missed those last seconds: the requested song started, and the voice
    cut in on it twenty seconds later.)"""
    coming = deck["set"][0] if deck.get("set") else None
    left = ((status or {}).get("length") or 0) - ((status or {}).get("time") or 0)
    return bool(coming and (status or {}).get("length") and 0 < left <= 25 and deck_voice_due({**deck, "now": coming}))


# ---- Beatport in the Deck: tracks found through Beatport's own search, your
# library playlists read in a background tab, each track's details from its
# page, played in the Beatport app (on Sonos: the same song from Apple Music).

def beatport_image(release, size=300):
    for key in ("release_image_dynamic_uri", "image_dynamic_uri", "dynamic_uri", "image_url"):
        uri = str((release or {}).get(key) or "")
        if "{w}x{h}" in uri and uri.startswith("https://"):
            return uri.replace("{w}x{h}", f"{size}x{size}")
    image = (release or {}).get("image")
    if isinstance(image, dict):
        return beatport_image(image, size)
    uri = str((release or {}).get("release_image_uri") or "")
    return uri if uri.startswith("https://") else ""


def beatport_preview_only(t):
    """Beatport won't stream this track here (a label's choice for a
    country: "Streaming territory restricted in GB"), so its page plays only
    a two-minute preview: no good in a set, and it can't be mixed. Search
    results say so with a flag, a track's page with its availability tags;
    a track that says nothing is taken to play."""
    if "is_available_for_streaming" in t:
        return not t["is_available_for_streaming"]
    tags = (t.get("availability") or {}).get("tags")
    return isinstance(tags, list) and "available_for_streaming" not in tags


def beatport_item(t):
    """A Beatport track (from search or its page) as a Deck search result."""
    name = clean_text(str(t.get("track_name") or t.get("name") or ""), 100)
    mix = clean_text(str(t.get("mix_name") or ""), 60)
    artists = ", ".join(clean_text(str(a.get("artist_name") or a.get("name") or ""), 60) for a in t.get("artists") or [] if isinstance(a, dict))
    label = clean_text(str((t.get("label") or {}).get("label_name") or (t.get("label") or {}).get("name") or ""), 60)
    length = t.get("length") or t.get("track_length_ms") or t.get("length_ms") or 0
    key = str(t.get("key_camelot") or "") or camelot(t.get("key_name") or t.get("key") or "")
    preview = beatport_preview_only(t)
    return {"kind": "song", "id": str(t.get("track_id") or t.get("id") or ""), "title": f"{name} ({mix})" if mix else name,
            "subtitle": (f"{artists} • {label}" if label else artists) + (" • preview only here" if preview else ""),
            **({"preview": True} if preview else {}), "thumb": beatport_image(t.get("release") or {}),
            "slug": re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:80],
            "bpm": round(t["bpm"]) if isinstance(t.get("bpm"), (int, float)) else 0, "key": key,
            "length": round(length / 1000) if isinstance(length, int) and length > 1000 else 0}


def beatport_next_data(url):
    reply = beatport_bridge({"type": "fetch", "url": url}, timeout=20) or {}
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', reply.get("text", ""), re.S)
    try:
        return json.loads(m.group(1))["props"]["pageProps"] if m else {}
    except (ValueError, KeyError):
        return {}


def beatport_search_tracks(query):
    import urllib.parse
    page = beatport_next_data("https://www.beatport.com/search/tracks?q=" + urllib.parse.quote(query[:200]))
    try:
        tracks = next(q["state"]["data"]["data"] for q in page["dehydratedState"]["queries"] if q["queryKey"][0] == "search-tracks")
    except (KeyError, StopIteration, TypeError):
        return []
    return [i for i in (beatport_item(t) for t in tracks[:24] if isinstance(t, dict)) if i["id"].isdigit()]


def beatport_my_playlists():
    known = read_json(BEATPORT_STATE, {}).get("playlists", [])
    return [{"kind": "playlist", "title": re.sub(r"[\x00-\x1f]", "", str(p.get("name", "")))[:100], "subtitle": "Your playlist",
             "url": p["url"], "thumb": "", "mine": True}
            for p in known if isinstance(p, dict) and BEATPORT_URL.match(str(p.get("url", ""))) and "/playlists/" in p["url"]]


def beatport_playlist_tracks(url, limit=100):
    """A Beatport playlist's tracks: the page opened in a background tab (it
    loads its tracks as you, signed in), then each track's details from its page."""
    from concurrent.futures import ThreadPoolExecutor
    if not BEATPORT_URL.match(str(url)) or "/playlists/" not in url:
        return []
    links, last = [], -1
    for _ in range(12):             # until the list has loaded and stopped growing
        reply = beatport_bridge({"type": "scratch", "url": url, "op": {"type": "probe", "region": "page", "filter": "/track/"}}, timeout=25) or {}
        links = [i.get("href", "") for i in reply.get("items", []) if re.fullmatch(r"/track/[\w-]+/\d{1,12}", str(i.get("href", "")))]
        if links and len(links) == last:
            break
        last = len(links)
        time.sleep(1)
    beatport_bridge({"type": "scratch-close"}, timeout=5)
    links = list(dict.fromkeys(links))[:limit]
    def detail(href):
        track = beatport_next_data("https://www.beatport.com" + href).get("track")
        return beatport_item(track) if isinstance(track, dict) else None
    with ThreadPoolExecutor(max_workers=4) as pool:
        return [i for i in pool.map(detail, links) if i and i["id"].isdigit()]


def beatport_track_url(song):
    return f"https://www.beatport.com/track/{song.get('slug') or 'track'}/{song['id']}"


def deck_mine(service):
    """Your own playlists, for the Deck's search before you type."""
    if service == "applemusic":
        return [p for p in am_playlists("*") if p["mine"]]
    if service == "beatport":
        return beatport_my_playlists()
    return [{"kind": "playlist", "title": p["name"], "subtitle": "Your playlist", "playlist": p["playlist"],
             "video": "", "browse": "VL" + p["playlist"], "thumb": p.get("thumb", ""), "mine": True}
            for p in ytm_playlists() if p.get("playlist")]


def deck_search(service, query):
    """What the Deck's search shows: your own playlists that match first,
    then songs, albums and playlists from the service."""
    query = query.strip()[:200]
    if service == "beatport":
        words = set(song_key(query).split())
        mine = [p for p in beatport_my_playlists() if words and words <= set(song_key(p["title"]).split())]
        return mine + beatport_search_tracks(query)
    if service == "applemusic":
        try:
            found = [i for i in am_search(query) if i["kind"] in {"song", "album"}]
        except (OSError, ValueError):
            found = []
        lists = am_playlists(query)
        mine = [p for p in lists if p["mine"]]
        return mine + found[:16] + [p for p in lists if not p["mine"]][:8]
    words = set(song_key(query).split())
    mine = [{"kind": "playlist", "title": p["name"], "subtitle": "Your playlist", "playlist": p["playlist"],
             "video": "", "browse": "VL" + p["playlist"], "thumb": "", "mine": True}
            for p in ytm_playlists() if words and words <= set(song_key(p["name"]).split())]
    # Plain searches rarely bring up playlists: ask for them as well, at once.
    from concurrent.futures import ThreadPoolExecutor
    def look(words):
        try:
            return ytm_search(words)
        except (OSError, ValueError):
            return []
    with ThreadPoolExecutor(max_workers=2) as pool:
        found, lists = pool.map(look, [query, query + " playlist"])
    found = [i for i in found if i["kind"] in {"song", "video", "album", "playlist"}]
    have = {i.get("playlist") for i in found if i["kind"] == "playlist"} | {m["playlist"] for m in mine}
    said = words - set(FILLER)
    extra = [i for i in lists if i["kind"] == "playlist" and i.get("playlist") not in have
             and said & set(song_key(i["title"]).split())][:6]
    found = [i for i in found if not (i["kind"] == "playlist" and i.get("playlist") in {m["playlist"] for m in mine})]
    return mine + found[:16] + extra


# ---- the Deck's song details: length, tempo, key and energy
# Kept apart from the set (deck-details.json, by service and id), so a song
# keeps them however often it comes back. Lengths from Apple's catalogue and
# YouTube Music; tempo and key from Beatport through its window, when it's
# open; energy (1-10) from Grok's fast model, all songs in one question.

def camelot_ok(key):
    return isinstance(key, str) and re.fullmatch(r"(?:[1-9]|1[0-2])[AB]", key) is not None


def deck_song_key(song):
    if song.get("service") == "applemusic" and song.get("id"):
        return "am:" + str(song["id"])
    if song.get("service") == "beatport" and song.get("id"):
        return "bp:" + str(song["id"])
    if song.get("service") == "ytmusic" and song.get("video"):
        return "yt:" + str(song["video"])
    return ""


def deck_details_read():
    value = read_json(DECK_DETAILS, {})
    return value if isinstance(value, dict) else {}


def deck_details_note(song, **fields):
    key = deck_song_key(song)
    if not key:
        return
    DECK_DETAILS.parent.mkdir(parents=True, exist_ok=True)
    with open(DECK_DETAILS_LOCK, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        details = deck_details_read()
        details[key] = {**details.pop(key, {}), **fields}
        write_atomic(DECK_DETAILS, json.dumps(dict(list(details.items())[-3000:])))


LEARNED_POINTS = 600


def deck_learn(uid, heard):
    """Keep what the Deck heard of a song whose shape isn't known ahead (any
    but Beatport's): its loudness, 0-99, at 600 points over it, as the lane
    drew it while it played. Kept with the song's details (`env`, marked
    `learnt`), so next time the whole ribbon is there from its first second;
    hearing it again fills in what was missed (the louder of the two at
    each point, as a part never heard is 0). A song whose real shape is
    known is left alone. True when something was kept."""
    deck = deck_read()
    song = next((x for x in [deck.get("now")] + deck["set"] + deck["played"] if x and x.get("uid") == uid), None)
    try:
        points = [max(0.0, min(1.0, int(v) / 99)) for v in str(heard).split(",")]
    except ValueError:
        return False
    if not song or not deck_song_key(song) or len(points) != LEARNED_POINTS or not any(points):
        return False
    known = deck_details_read().get(deck_song_key(song), {})
    if known.get("env") and not known.get("learnt"):
        return False
    before = known.get("env") if known.get("learnt") and len(known.get("env") or []) == LEARNED_POINTS else [0.0] * LEARNED_POINTS
    env = [round(max(a, b), 2) for a, b in zip(before, points)]
    deck_details_note(song, env=env, learnt=round(sum(1 for v in env if v > 0) / LEARNED_POINTS, 2))
    return True


CAMELOT_MINOR = ("Ab", "Eb", "Bb", "F", "C", "G", "D", "A", "E", "B", "F#", "Db")      # 1A … 12A
CAMELOT_MAJOR = ("B", "F#", "Db", "Ab", "Eb", "Bb", "F", "C", "G", "D", "A", "E")      # 1B … 12B
SAME_NOTE = {"Gb": "F#", "C#": "Db", "G#": "Ab", "D#": "Eb", "A#": "Bb", "Cb": "B", "E#": "F", "B#": "C", "Fb": "E"}


def camelot(name):
    """'Gb Minor' as the DJ wheel's '11A'; '' when it isn't a key."""
    m = re.fullmatch(r"([A-G][b#]?)\s*(major|minor|maj|min)", str(name).strip(), re.I)
    if not m:
        return ""
    note, minor = SAME_NOTE.get(m.group(1), m.group(1)), m.group(2).lower().startswith("min")
    table = CAMELOT_MINOR if minor else CAMELOT_MAJOR
    return f"{table.index(note) + 1}{'A' if minor else 'B'}" if note in table else ""


def keys_fit(a, b):
    """Neighbours on the wheel mix: the same key, one step round, or its relative."""
    if not a or not b or a == b:
        return True
    na, nb = int(a[:-1]), int(b[:-1])
    return (a[-1] == b[-1] and (na - nb) % 12 in (1, 11)) or na == nb


def tempos_fit(a, b, within=0.08):
    """Within 8% (or within), counting half and double time."""
    if not a or not b:
        return True
    return any(abs(a * f - b) / b <= within for f in (1, 2, 0.5))


DECK_JUMP = 0.15            # a tempo change past this is worth a ◆ (shaping still aims for 8%)


def deck_artists(song):
    return {a.strip() for a in re.split(r"\s*(?:&|,|\bfeat\.?|\bft\.?|\bx\b|\band\b)\s*", song_key(song.get("artist", ""))) if a.strip()}


def deck_with_details(deck):
    """The set with each song's details, and what really doesn't sit well
    after the song before it: a big jump in tempo, or the same artist again.
    A key that clashes isn't flagged on its own (the key shows anyway), and
    songs a shape has already placed aren't flagged at all: only ones added
    since."""
    details = deck_details_read()
    def fill(song):
        d = details.get(deck_song_key(song), {})
        return {**song, **{k: d[k] for k in ("length", "bpm", "key", "energy") if d.get(k)},
                **({"thumb": d["art"]} if not song.get("thumb") and d.get("art") else {}),
                **({"wave": d["wave"]} if d.get("wave") else {})}
    deck["now"] = fill(deck["now"]) if deck.get("now") else None
    deck["set"] = [fill(s) for s in deck["set"]]
    deck["played"] = [fill(s) for s in deck["played"]]
    # The loudness of the songs a mix can be between (playing, next, just
    # played), for the close-up of a mix.
    for song in [deck["now"]] + deck["set"][:1] + deck["played"][-1:]:
        known = details.get(deck_song_key(song), {}) if song else {}
        if known.get("env"):
            song["env"] = known["env"]
            if known.get("learnt"):
                song["learnt"] = known["learnt"]        # heard, not known: how much of it (the lane goes on learning it)
    before = deck["now"]
    shaped = set(deck.get("shaped") or [])
    for song in deck["set"]:
        warn = []
        if before and song["uid"] not in shaped:
            if not tempos_fit(before.get("bpm"), song.get("bpm"), DECK_JUMP):
                warn.append("tempo")
            if deck_artists(before) & deck_artists(song):
                warn.append("artist")
        song["warn"] = warn
        before = song
    return deck


SONG_ENV_POINTS = 600            # a song's loudness, kept for the Deck's close-up of a mix


def song_env(heights, points=SONG_ENV_POINTS):
    """A song's loudness from its waveform, evenly over the song (0-1, the
    loudest of each stretch), for drawing; [] without one."""
    if not heights:
        return []
    step = len(heights) / points
    return [round(max(heights[int(i * step):max(int(i * step) + 1, int((i + 1) * step))]), 2) for i in range(points)]


def deck_song_shape(wave, length, bpm):
    """{"outro", "lift", "turns", "env"} for a Beatport song, from its
    waveform picture (song_shape, song_env); empty when it can't be read."""
    import urllib.request
    heights = None
    if wave.startswith("https://") and length and bpm:
        try:
            with urllib.request.urlopen(wave, timeout=20) as answer:
                data = answer.read(500_001)
            heights = png_heights(data) if len(data) <= 500_000 else None
        except (OSError, ValueError):
            heights = None
    return {**song_shape(heights, length, bpm), "env": song_env(heights)}


def deck_details_wanted(deck, details=None):
    """Songs still missing a detail, not looked for in the last hour."""
    details = deck_details_read() if details is None else details
    songs, seen = [], set()
    asked = [r for r in deck.get("requests") or [] if r.get("service")]     # guests' requests: ready to mix in
    for song in ([deck["now"]] if deck.get("now") else []) + asked + deck["set"] + deck["played"][-10:]:
        key = deck_song_key(song)
        d = details.get(key, {})
        unknown = not all(f in d for f in ("length", "bpm", "energy")) \
            or (not d.get("bpm") and not d.get("web") and song.get("service") != "beatport") \
            or (song.get("service") != "beatport" and "measured" not in d and not deck_details_exact(d) and measure_ready()) \
            or (not song.get("thumb") and "art" not in d) \
            or (song.get("service") == "beatport" and ("wave" not in d or "env" not in d))
        if key and key not in seen and time.time() - d.get("looked", 0) > 3600 and unknown:
            seen.add(key)
            songs.append(song)
    return songs


def grok_json(prompt, timeout=60, job="ask"):
    """One question to the fast agent with every tool off; its JSON answer or None."""
    return agent_ask(prompt, tier="fast", job=job, timeout=timeout)


# Measured tempo and key: the song's 30-second preview from Apple's public
# catalogue, its beats found with aubio (aubiotrack) and its key with
# libkeyfinder (system/keyfinder.cpp, built on first use). Tested against
# Beatport on 31 songs: tempo within 1 BPM whenever the beat was steady (22
# of 23), key exact for 58% and a mixable neighbour for another 26%, against
# 39% and 19% for an agent searching the web. So a measured key wins over the
# web's, and a measured tempo counts only when the beat held steady.
KEYFINDER = STATE.parent / "bin/baseline-keyfinder"
MEASURE_STEADY = 0.85            # share of beat gaps that must agree for the tempo to count


def keyfinder_tool():
    """The key finder, built from system/keyfinder.cpp if it's missing or
    older than its source; None without g++ or libkeyfinder."""
    source = REPO / "system/keyfinder.cpp"
    try:
        if KEYFINDER.is_file() and KEYFINDER.stat().st_mtime >= source.stat().st_mtime:
            return KEYFINDER
    except OSError:
        return None
    if not shutil.which("g++") or not Path("/usr/include/keyfinder/keyfinder.h").is_file():
        return None
    # A build that failed isn't tried again until the source changes (this
    # is asked for every song the Deck shows).
    failed = KEYFINDER.with_suffix(".failed")
    try:
        if failed.is_file() and failed.stat().st_mtime >= source.stat().st_mtime:
            return None
    except OSError:
        pass
    KEYFINDER.parent.mkdir(parents=True, exist_ok=True)
    try:
        built = subprocess.run(["g++", "-O2", "-o", str(KEYFINDER), str(source), "-lkeyfinder"],
                               capture_output=True, timeout=120)
        ok = built.returncode == 0
    except (OSError, subprocess.SubprocessError):
        ok = False
    if not ok:
        failed.write_text(time.strftime("%Y-%m-%d %H:%M\n"))
    return KEYFINDER if ok else None


def deck_details_exact(details):
    """Tempo and key from Beatport (exact, kept): marked so, or from before
    the mark, a tempo that came neither from the web nor measuring."""
    return bool(details.get("beatport") or (details.get("bpm") and not details.get("web") and "measured" not in details))


def measure_ready():
    return bool(shutil.which("aubiotrack") and shutil.which("ffmpeg") and keyfinder_tool())


def preview_url(song):
    """The song's 30-second preview on Apple's catalogue: by its id for Apple
    Music songs, otherwise by title and artist."""
    try:
        if song.get("service") == "applemusic" and song.get("id"):
            found = am_lookup({"id": str(song["id"])})
        else:
            title = re.sub(r"\s*[(\[][^)\]]*[)\]]", "", song["title"]).strip()
            found = [r for r in am_lookup({"term": f"{title} {song.get('artist', '')}", "entity": "song", "limit": 8})
                     if song_key(r.get("trackName", "")) == song_key(song["title"])]
    except (OSError, ValueError):
        return ""
    url = next((r.get("previewUrl") for r in found if isinstance(r, dict) and r.get("previewUrl")), "")
    return url if re.match(r"https://[\w.-]+\.apple\.com/", url) else ""


def beats_tempo(times):
    """Tempo from beat times: the mean of the gaps that agree with the median
    (stray and missed beats dropped), and how steady it was (0-1)."""
    gaps = [b - a for a, b in zip(times, times[1:]) if b > a]
    if len(gaps) < 8:
        return 0.0, 0.0
    middle = sorted(gaps)[len(gaps) // 2]
    good = [g for g in gaps if abs(g - middle) < 0.08 * middle]
    return 60 / (sum(good) / len(good)), len(good) / len(gaps)


def measure_song(song):
    """{"bpm", "steady", "key"} measured from the song's preview, or None."""
    import tempfile
    import urllib.request
    url = preview_url(song)
    tool = keyfinder_tool()
    if not url or not tool:
        return None
    with tempfile.TemporaryDirectory(prefix="baseline-measure-") as folder:
        clip, wav = Path(folder) / "clip.m4a", Path(folder) / "clip.wav"
        try:
            with urllib.request.urlopen(url, timeout=20) as answer:
                data = answer.read(4_000_001)
            if len(data) > 4_000_000:
                return None
            clip.write_bytes(data)
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(clip), "-t", "40", "-ac", "1", "-ar", "44100",
                            str(wav)], check=True, capture_output=True, timeout=60)
            pcm = subprocess.run(["ffmpeg", "-v", "error", "-i", str(wav), "-f", "f32le", "-"],
                                 check=True, capture_output=True, timeout=60).stdout
            key = subprocess.run([str(tool)], input=pcm, capture_output=True, timeout=60).stdout.decode().strip()
            times = [float(x) for x in subprocess.run(["aubiotrack", "-i", str(wav)], capture_output=True, text=True,
                                                      timeout=60).stdout.split() if re.fullmatch(r"[\d.]+", x)]
        except (OSError, ValueError, subprocess.SubprocessError):
            return None
    bpm, steady = beats_tempo(times)
    return {"bpm": round(bpm), "steady": round(steady, 2), "key": camelot(key) if key != "silence" else ""}


def deck_details_measure(songs):
    """Measure what Beatport didn't have; a few songs at a time."""
    from concurrent.futures import ThreadPoolExecutor
    if not songs or not measure_ready():
        return
    with ThreadPoolExecutor(max_workers=3) as pool:
        for song, got in zip(songs, pool.map(measure_song, songs)):
            if deck_details_exact(deck_details_read().get(deck_song_key(song), {})):
                continue                    # Beatport's figures stand
            if got is None:
                deck_details_note(song, measured=0)
                continue
            fields = {"measured": 1, "key": got["key"]} if got["key"] else {"measured": 1}
            if got["steady"] >= MEASURE_STEADY and 60 <= got["bpm"] <= 200:
                fields["bpm"] = got["bpm"]
            deck_details_note(song, **fields)


def deck_details_fill():
    """Look up what's missing for the songs in the Deck (one run at a time)."""
    from concurrent.futures import ThreadPoolExecutor
    with open(STATE.parent / "deck-details-run.lock", "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        songs = deck_details_wanted(deck_read())
        for song in songs:
            deck_details_note(song, looked=time.time())
        def wanting(field):
            details = deck_details_read()
            return [s for s in songs if field not in details.get(deck_song_key(s), {})]
        # Lengths: Apple's catalogue in one lookup, YouTube Music a few at a time.
        apple = [s for s in wanting("length") if s["service"] == "applemusic"][:150]
        if apple:
            try:
                got = {str(t["trackId"]): round(t.get("trackTimeMillis", 0) / 1000)
                       for t in am_lookup({"id": ",".join(s["id"] for s in apple)}) if t.get("trackId")}
            except (OSError, ValueError):
                got = {}
            for song in apple:
                if song["id"] in got:
                    deck_details_note(song, length=got[song["id"]])
        def yt_length(song):
            try:
                return song, int((ytm_call("player", {"videoId": song["video"]}).get("videoDetails") or {}).get("lengthSeconds") or 0)
            except (OSError, ValueError, TypeError, AttributeError):
                return song, None
        with ThreadPoolExecutor(max_workers=4) as pool:
            for song, length in pool.map(yt_length, [s for s in wanting("length") if s["service"] == "ytmusic"][:60]):
                if length is not None:
                    deck_details_note(song, length=length)
        # Beatport songs: the cover (when one didn't come with it) and the
        # waveform, from the song's own track page.
        for song in [s for s in songs if s.get("service") == "beatport" and s.get("id")][:20]:
            had = deck_details_read().get(deck_song_key(song), {})
            checked = "preview" in had          # whether Beatport streams it here: asked once per song
            if song.get("thumb") and "wave" in had and "env" in had and checked:
                continue
            if song.get("thumb") and had.get("wave") and "env" not in had and checked:
                deck_details_note(song, **deck_song_shape(had["wave"], had.get("length"), had.get("bpm")))
                continue
            track = beatport_next_data(beatport_track_url(song)).get("track") or {}
            art = beatport_image(track.get("release") or {}) or beatport_image(track)
            wave = str(track.get("track_waveform_url") or "")
            wave = wave.replace("{w}x{h}", "1500x250") if wave.startswith("https://") and "{w}x{h}" in wave else ""
            # Its length, tempo and key are on that page too: kept when the song
            # didn't bring them (one added by hand, or from an old set), since a
            # song with no tempo can't be mixed and one with no length has no shape.
            length = had.get("length") or song.get("length") \
                or round((track.get("length") or track.get("track_length_ms") or track.get("length_ms") or 0) / 1000)
            bpm = had.get("bpm") or song.get("bpm") or track.get("bpm")
            key = had.get("key") or song.get("key") or str(track.get("key_camelot") or "") \
                or camelot(track.get("key_name") or track.get("key") or "")
            known = {k: v for k, v in (("length", sane_length(length)), ("bpm", bpm), ("key", key)) if v and not had.get(k)}
            if track:
                known["preview"] = beatport_preview_only(track)
            deck_details_note(song, **({"art": art} if art and not song.get("thumb") else {}), wave=wave, **known,
                              **deck_song_shape(wave, length, bpm))
        deck_drop_previews()
        # Covers: anything else without one gets Apple's, by title and artist.
        for song in [s for s in songs if not s.get("thumb") and s.get("service") != "beatport"][:30]:
            try:
                found = am_songs(f"{re.sub(r'[(\[][^)\]]*[)\]]', '', song['title']).strip()} {song.get('artist', '')}", limit=5)
            except (OSError, ValueError):
                continue
            match = next((i for i in found if song_key(i["title"]) == song_key(song["title"])), found[0] if found else None)
            deck_details_note(song, art=(match or {}).get("thumb", ""))
        # Energy: Grok, every song in one question.
        need = wanting("energy")[:80]
        if need:
            listing = "\n".join(f"{i + 1}. {s['title']} by {s['artist']}" for i, s in enumerate(need)).replace("»", "")
            answer = grok_json("Answer from your own knowledge; use no tools. For a DJ, rate each song's energy from 1 "
                               "(calm) to 10 (peak). Reply with ONLY compact JSON, no prose: {\"e\":[7,4]} with one number "
                               "per song, in the same order.\n" + listing[:6000], job="energy") or {}
            energies = answer.get("e") if isinstance(answer.get("e"), list) else []
            if len(energies) == len(need):
                for song, energy in zip(need, energies):
                    deck_details_note(song, energy=energy if isinstance(energy, int) and 1 <= energy <= 10 else 0)
        # Tempo and key: Beatport, while its window is open.
        if beatport_windows():
            for song in [s for s in wanting("bpm") if s["service"] != "beatport"][:25]:
                title = re.sub(r"\s*\[[^\]]*\]", "", song["title"])
                artist = sorted(deck_artists(song), key=lambda a: song_key(song["artist"]).find(a))[:1]
                found = beatport_find({"title": title, "artist": artist[0] if artist else song["artist"]})
                if found is None and beatport_bridge({"type": "ping"}, timeout=2) is None:
                    break           # the bridge went away: try again later
                deck_details_note(song, bpm=round((found or {}).get("bpm") or 0),
                                  key=camelot((found or {}).get("key", "")), beatport=bool(found),
                                  **({"length": found["length"]} if found and found.get("length")
                                     and not deck_details_read().get(deck_song_key(song), {}).get("length") else {}))
        # What Beatport didn't have: measured from the song's preview (once per song).
        details = deck_details_read()
        deck_details_measure([s for s in songs if s["service"] != "beatport"
                              and not deck_details_exact(details.get(deck_song_key(s), {}))
                              and "measured" not in details.get(deck_song_key(s), {})][:24])
        # Still no tempo: the agent on the web, once per song.
        details = deck_details_read()
        missing = [s for s in songs if s["service"] != "beatport"
                   and not details.get(deck_song_key(s), {}).get("bpm") and not details.get(deck_song_key(s), {}).get("web")]
        if missing:
            deck_details_web(missing)


def grok_web_json(prompt, timeout=170, job="look-up"):
    """One question to the fast agent that may search and read the web
    (nothing else: no shell, no files, no other tools); its JSON or None."""
    return agent_ask(prompt, tier="fast", job=job, web=True, timeout=timeout, turns=16)


def deck_details_web(songs):
    """Tempo and key for songs Beatport didn't have: Grok looks each up on the
    web (song tempo sites), a few songs to a question. Marked as from the web."""
    from concurrent.futures import ThreadPoolExecutor
    def ask(batch):
        listing = "\n".join(f"{i + 1}. {s['title']} by {s['artist']}" for i, s in enumerate(batch)).replace("»", "")
        answer = grok_web_json(
            "For a DJ: find each song's tempo (BPM) and musical key, looking it up on the web (sites like "
            "songbpm.com, tunebat.com, musicstax.com, getsongbpm.com). Use the original studio version. Reply with "
            "ONLY compact JSON, no prose: {\"s\":[{\"bpm\":120,\"key\":\"A minor\"}]} with one object per song, "
            "in the same order; null for what you can't find.\n" + listing[:3000], job="tempo and key") or {}
        found = answer.get("s") if isinstance(answer.get("s"), list) else []
        return batch, found if len(found) == len(batch) else []
    batches = [songs[i:i + 8] for i in range(0, min(len(songs), 24), 8)]
    with ThreadPoolExecutor(max_workers=3) as pool:
        for batch, found in pool.map(ask, batches):
            for song, got in zip(batch, found):
                got = got if isinstance(got, dict) else {}
                bpm = got.get("bpm")
                bpm = round(bpm) if isinstance(bpm, (int, float)) and 50 <= bpm <= 220 else 0
                key = camelot(str(got.get("key") or "").replace("♯", "#").replace("♭", "b"))
                had = deck_details_read().get(deck_song_key(song), {})
                if had.get("measured") and had.get("key"):
                    key = had["key"]            # a measured key beats the web's
                deck_details_note(song, bpm=bpm, key=key, web=True)


def deck_details_soon(deck):
    """Start looking up missing details in the background, if any are."""
    if deck_details_wanted(deck):
        subprocess.Popen([str(REPO / "bin/afterlight"), "deck", "details"], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


# ---- changing the set: undo, several songs at once, chapters, saved sets

def deck_edit(change):
    """deck_update for a change you might want to take back: the set as it was
    goes on the undo list (the last 30), with what the change left (so undo
    keeps songs that came in after it) and any songs it took from what's
    played (so undo gives them back). A change that changed nothing isn't
    remembered: one undo is one thing you did."""
    def remembered(d):
        before = {"set": list(d["set"]), "pinned": list(d["pinned"])}
        played = list(d["played"])
        result = change(d)
        left = {s["uid"] for s in d["played"]}
        taken = [s for s in played if s["uid"] not in left]
        if [s["uid"] for s in d["set"]] != [s["uid"] for s in before["set"]] or d["pinned"] != before["pinned"] or taken:
            stack = read_list(DECK_UNDO)
            stack = (stack if isinstance(stack, list) else [])[-29:] + [{
                **before, "after": [s["uid"] for s in d["set"]], "afterPinned": list(d["pinned"]), "taken": taken}]
            write_atomic(DECK_UNDO, json.dumps(stack))
        return result
    return deck_update(remembered)


def deck_undo():
    """Take back the last thing you did to the set. Songs that came in since
    (Auto-DJ's, the song "previous" put back) stay where they are, pins made
    since stay, and songs it took from what's played go back there. Done
    under the Deck's lock, so an edit landing meanwhile isn't lost."""
    def back(d):
        stack = read_list(DECK_UNDO)
        if not isinstance(stack, list) or not stack:
            return False
        last = stack.pop()
        write_atomic(DECK_UNDO, json.dumps(stack))
        gone = ({d["now"]["uid"]} if d.get("now") else set()) | {s["uid"] for s in d["played"]}
        restored = [s for s in last.get("set", []) if isinstance(s, dict) and s.get("uid") not in gone]
        known = {s["uid"] for s in restored} | set(last.get("after") or [])
        if "after" in last:                 # older entries don't know what came after
            # each stays after the song it follows now (or first, if it leads)
            follows = None
            for song in d["set"]:
                if song["uid"] not in known:
                    at = next((i + 1 for i, x in enumerate(restored) if x["uid"] == follows), 0) if follows else 0
                    restored.insert(at, song)
                if any(x["uid"] == song["uid"] for x in restored):
                    follows = song["uid"]
        d["set"] = restored
        since = [u for u in d["pinned"] if u not in (last.get("afterPinned") or [])]
        present = {s["uid"] for s in d["set"]}
        d["pinned"] = [u for u in [*last.get("pinned", []), *since] if isinstance(u, str) and u in present]
        here = {s["uid"] for s in d["set"]} | gone
        back_to_played = [s for s in last.get("taken") or [] if isinstance(s, dict) and s.get("uid") not in here]
        if back_to_played:
            d["played"] = sorted(d["played"] + back_to_played, key=lambda s: s.get("playedAt", 0))[-DECK_HISTORY:]
        return True
    return deck_update(back)


def deck_place(d, where, uids):
    """Several songs (from the set or what's played) now, next or last, in set order."""
    wanted = set(uids)
    songs = [s for s in d["set"] if s["uid"] in wanted] + [s for s in d["played"] if s["uid"] in wanted]
    if not songs:
        return False
    d["set"] = [s for s in d["set"] if s["uid"] not in wanted]
    d["played"] = [s for s in d["played"] if s["uid"] not in wanted]
    d["set"] = d["set"] + songs if where == "end" else songs + d["set"]
    return deck_start(d) if where == "now" else True


def deck_chapter_run(d, uid):
    """Where the chapter starting at uid begins and ends in the set."""
    at = next((i for i, s in enumerate(d["set"]) if s["uid"] == uid), None)
    if at is None:
        return None, None
    name = d["set"][at].get("chapter", "")
    end = at + 1
    while end < len(d["set"]) and d["set"][end].get("chapter", "") == name:
        end += 1
    return at, end


def deck_chapter(d, uid, name):
    """Name the chapter from this song on (to where the next one starts);
    an empty name joins it to the one before."""
    at = next((i for i, s in enumerate(d["set"]) if s["uid"] == uid), None)
    if at is None:
        return
    old = d["set"][at].get("chapter", "")
    if not name:
        name = d["set"][at - 1].get("chapter", "") if at > 0 else ""
    for song in d["set"][at:]:
        if song.get("chapter", "") != old:
            break
        if name:
            song["chapter"] = name
        else:
            song.pop("chapter", None)


def deck_move_chapter(d, uid, index):
    at, end = deck_chapter_run(d, uid)
    if at is None:
        return
    run = d["set"][at:end]
    rest = d["set"][:at] + d["set"][end:]
    # index is a gap in the set as it is: before the chapter, inside it (it
    # stays), or after it (less the chapter's own songs).
    index = index if index <= at else at if index <= end else index - len(run)
    index = max(0, min(len(rest), index))
    d["set"] = rest[:index] + run + rest[index:]


def deck_sets():
    value = read_list(DECK_SETS)
    return [s for s in value if isinstance(s, dict) and s.get("name") and isinstance(s.get("songs"), list)] \
        if isinstance(value, list) else []


def deck_save_set(name, part="next"):
    """Save what's to come (with what's playing), what's been played (with
    what's playing), or the whole night, under a name."""
    name = clean_text(name, 60)
    deck = deck_read()
    now = [deck["now"]] if deck.get("now") else []
    songs = {"played": deck["played"] + now, "all": deck["played"] + now + deck["set"]}.get(part, now + deck["set"])
    if not name or not songs:
        return False
    saved = [s for s in deck_sets() if s["name"].lower() != name.lower()]
    saved.insert(0, {"name": name, "saved": time.time(), "songs": [deck_set_song(s) for s in songs][:300]})
    write_atomic(DECK_SETS, json.dumps(saved[:50]))
    return True


# A saved set keeps the songs, not who asked for them: a guest's name,
# photo, phone and message stay with that night.
DECK_SET_DROP = {"warn", "playedAt", "rid", "by", "photo", "phone", "gid", "note"}


def deck_set_song(song):
    return {k: v for k, v in song.items() if k not in DECK_SET_DROP}


def deck_load_set(name, replace=False):
    found = next((s for s in deck_sets() if s["name"].lower() == name.lower()), None)
    if not found:
        return False
    songs = [{**deck_set_song(s), "uid": os.urandom(4).hex()} for s in found["songs"]
             if isinstance(s, dict) and s.get("service") in DECK_SERVICES]
    def load(d):
        if replace:
            d["set"], d["pinned"] = songs, []
            d["setGen"] = d.get("setGen", 0) + 1
        else:                               # added to the set: not a song twice
            key = lambda s: (s["service"], s.get("id"), s.get("video"))
            known = {key(s) for s in d["set"] + ([d["now"]] if d.get("now") else [])}
            d["set"] = d["set"] + [s for s in songs if key(s) not in known]
    deck_edit(load)
    return True


def deck_origin_tidy(origin):
    """A song's origin, to read: a brief is kept to its first 50 characters,
    which can stop mid-word; end it on a whole word and say there was more."""
    if origin.startswith("✦ ") and len(origin) >= 52 and " " in origin[2:]:
        return origin.rstrip().rsplit(" ", 1)[0].rstrip(" ,;:(-") + "…"
    return origin


def deck_set_list():
    """Saved sets, each with what's in it: how long, which services, and
    where its songs came from (playlists, albums, a brief), most first."""
    from collections import Counter
    details = deck_details_read()
    names = {"applemusic": "Apple Music", "ytmusic": "YouTube Music", "beatport": "Beatport"}
    out = []
    for s in deck_sets():
        services = Counter(names.get(x.get("service"), "") for x in s["songs"])
        origins = Counter(x.get("from") or "" for x in s["songs"])
        out.append({"name": s["name"], "saved": s.get("saved", 0), "count": len(s["songs"]),
                    "minutes": round(sum(details.get(deck_song_key(x), {}).get("length", 0) for x in s["songs"]) / 60),
                    "services": [f"{n} {c}" for n, c in services.most_common() if n],
                    "from": [deck_origin_tidy(o) for o, _ in origins.most_common() if o][:3] + (["search"] if origins.get("") else []),
                    "thumbs": [x.get("thumb", "") for x in s["songs"][:4]]})
    return out


# ---- pausing, crossfade and the sleep timer

def deck_shape(d, how):
    """Reorder the set by its details, around pinned songs:
    tempo      slowest to fastest
    smooth     each song the nearest tempo to the one before (from what's playing)
    energy     calm to peak
    arc        ease in, peak about two thirds of the way, wind down
    harmonic   each song in a key that mixes with the one before, near in tempo
    Songs without the detail keep their order, after the others."""
    details = deck_with_details({**d, "set": list(d["set"]), "played": [], "now": d.get("now")})
    full = {s["uid"]: s for s in details["set"]}
    slots = [i for i, s in enumerate(d["set"]) if s["uid"] not in d["pinned"]]
    songs = [d["set"][i] for i in slots]
    info = lambda s: full.get(s["uid"], {})
    field = {"tempo": "bpm", "smooth": "bpm", "energy": "energy", "arc": "energy", "harmonic": "key"}.get(how)
    if not field and how != "bumps":
        return False
    if how == "bumps":
        # What's left after smoothing still shows: those bumps are real.
        d["shaped"] = []
        moved = deck_smooth_bumps(d, full, details.get("now"))
        deck_rechapter(d)
        return moved
    d["shaped"] = [s["uid"] for s in d["set"]]      # placed by a shape: no ◆ for these
    known = [s for s in songs if info(s).get(field)]
    rest = [s for s in songs if not info(s).get(field)]
    if how == "tempo":
        known.sort(key=lambda s: info(s)["bpm"])
    elif how == "energy":
        known.sort(key=lambda s: info(s)["energy"])
    elif how == "arc":
        rising = sorted(known, key=lambda s: info(s)["energy"])
        head = [s for i, s in enumerate(rising) if i % 3 != 2]
        tail = [s for i, s in enumerate(rising) if i % 3 == 2]
        known = head + tail[::-1]
    else:
        # From the song just before the first one that moves (a pinned one, or what's playing).
        here = (full.get(d["set"][slots[0] - 1]["uid"]) if slots and slots[0] > 0 else details.get("now")) or {}
        ordered, left = [], list(known)
        while left:
            def cost(s):
                x = info(s)
                tempo = abs((x.get("bpm") or 0) - (here.get("bpm") or x.get("bpm") or 0))
                if how == "smooth":
                    return tempo
                return (0 if keys_fit(here.get("key"), x.get("key")) else 40) + tempo / 2 \
                    + abs((x.get("energy") or 5) - (here.get("energy") or 5))
            best = min(left, key=cost)
            ordered.append(best)
            left.remove(best)
            here = info(best)
        known = ordered
    for i, song in zip(slots, known + rest):
        d["set"][i] = song
    deck_rechapter(d, arc=how == "arc")
    return True


def deck_rechapter(d, arc=True):
    """A set that has chapters, put in a new order (a song keeping the name of
    the chapter it left turns the headings into a scatter of one-song Builds
    and Warm ups). Still shaped like a night (an arc, or a few bumps put
    right): its chapters go by where each song now falls. Any other order
    (shuffled, by tempo, by key) has no warm-up or peak: the chapters go."""
    if not any(song.get("chapter") for song in d["set"]):
        return
    if arc:
        night_chapters(d["set"])
    else:
        for song in d["set"]:
            song.pop("chapter", None)


def deck_bump(before, song):
    """How badly song sits after before: a key clash or a tempo jump 2 each,
    the same artist again 3."""
    if not before:
        return 0
    return (0 if keys_fit(before.get("key"), song.get("key")) else 2) \
        + (0 if tempos_fit(before.get("bpm"), song.get("bpm")) else 2) \
        + (3 if deck_artists(before) & deck_artists(song) else 0)


def deck_smooth_bumps(d, full, now, fixed=None):
    """Fix the bumps: keep the order, but move a song that doesn't sit well
    (the ◆ ones) to wherever it fits best, one move at a time, while that
    makes the set smoother. Pinned songs stay put, and so does every song
    between a pinned one and where a move would push it.

    A move changes only the pairs around where the song left and where it
    lands, so each try is scored from those few pairs: a long set smooths
    in well under a second (it's done holding the Deck's lock)."""
    info = lambda s: full.get(s["uid"], s)
    pinned = set(d["pinned"]) | set(fixed or ())
    bumps = {}

    def bump(a, b):                      # a None: the song playing now
        key = (a["uid"] if a else None, b["uid"] if b else None)
        if key not in bumps:
            bumps[key] = 0 if b is None else deck_bump(info(a) if a else now, info(b))
        return bumps[key]
    seq = list(d["set"])
    # A song moves only within its part of the set: the songs next to it from
    # the same build, in the same chapter. The night's shape (warm up, build,
    # peak, wind down) and a set built after another stay as they are.
    part = lambda s: (s.get("from") or "", s.get("chapter") or "")
    moved = False
    for _ in range(40):
        n = len(seq)
        at = lambda k: seq[k] if 0 <= k < n else None
        bumpy = [i for i in range(n) if seq[i]["uid"] not in pinned
                 and (bump(at(i - 1), seq[i]) or bump(seq[i], at(i + 1)))]
        pins = [k for k in range(n) if seq[k]["uid"] in pinned]
        choice = None
        for i in bumpy:
            song, before, after = seq[i], at(i - 1), at(i + 1)
            lift = bump(before, after) - bump(before, song) - bump(song, after)
            rest = seq[:i] + seq[i + 1:]
            for j in range(len(rest) + 1):
                if j == i:
                    continue
                # songs between here and there shift one place: never a pinned one
                low, high = (j, i - 1) if j < i else (i + 1, j)
                if any(low <= k <= high for k in pins) or any(part(seq[k]) != part(song) for k in range(low, high + 1)):
                    continue
                left, right = (rest[j - 1] if j else None), (rest[j] if j < len(rest) else None)
                change = lift + bump(left, song) + bump(song, right) - bump(left, right)
                if change < -1e-9 and (choice is None or change < choice[0]):
                    choice = (change, i, j)
        if not choice:
            break
        _, i, j = choice
        rest = seq[:i] + seq[i + 1:]
        seq, moved = rest[:j] + [seq[i]] + rest[j:], True
    d["set"] = seq
    d["smoothed"] = [s["uid"] for s in seq]     # as smooth as it goes: the Deck stops offering it, till the set changes
    return moved or True


DECK_TIDY_WAIT = 240           # seconds to wait for Auto-DJ's songs' tempos before tidying anyway


def deck_tidy(d, uids):
    """Auto-DJ's songs, once their real tempo and key are in: Fix bumps, but
    only those songs move. The next song, yours, and pinned ones stay."""
    full = {s["uid"]: s for s in deck_with_details({**d, "set": list(d["set"]), "played": [], "now": d.get("now")})["set"]}
    now = deck_with_details({**d, "set": [], "played": []}).get("now")
    fixed = {s["uid"] for i, s in enumerate(d["set"]) if i == 0 or s["uid"] not in uids}
    return deck_smooth_bumps(d, full, now, fixed)


def deck_settle_due(deck):
    """Auto-DJ added songs a while ago and their tempos are in (or it's waited long enough)."""
    settle = deck.get("autodjSettle") or {}
    if not settle.get("uids") or not deck.get("autoTidy", True):
        return False
    details = deck_details_read()
    waiting = [s for s in deck["set"] if s["uid"] in settle["uids"] and not details.get(deck_song_key(s), {}).get("bpm")]
    return not waiting or time.time() - settle.get("at", 0) > DECK_TIDY_WAIT


def deck_pause(d):
    d["playing"] = False
    d["paused"] = bool(d.get("now"))      # the play key carries on with the Deck
    room = deck_queue_room(d)
    if room:
        sonos_call(room["ip"], "AVTransport", "Pause", {"InstanceID": 0})
        return
    streamed = deck_where_room(d)
    if streamed:
        # The room is a few seconds behind the laptop: hush it now, so the
        # pause is heard at once, then stop the song on the laptop.
        d["roomSwitch"] = None
        sonos_call(streamed["ip"], "GroupRenderingControl", "SetGroupMute", {"InstanceID": 0, "DesiredMute": 1}, timeout=3)
    if d.get("now", {}) and d["now"].get("service") == "applemusic":
        am_bridge({"action": "pause"}, timeout=4)
    elif (d.get("now") or {}).get("service") == "beatport" and (d.get("mixDeck") or deck_mixing(d)):
        deck_mix_pause(d)
    else:
        media_command("pause")


def deck_crossfade(d, on):
    """Between songs (those that aren't mixed): a crossfade, or straight on.
    On the laptop the song fades over its last seconds with the next coming
    in under it; a Sonos room uses its own crossfade."""
    d["crossfade"] = bool(on)
    room = deck_where_room(d)
    if room:
        sonos_call(room["ip"], "AVTransport", "SetCrossfadeMode", {"InstanceID": 0, "CrossfadeMode": 1 if on else 0})


def deck_sleep(d, when):
    """Stop after some minutes, at the end of this song, or not at all."""
    if when == "song" and d.get("now"):
        d["sleep"] = {"song": d["now"]["uid"]}
    elif str(when).isdigit() and 0 < int(when) <= 600:
        d["sleep"] = {"at": time.time() + int(when) * 60}
    else:
        d["sleep"] = None


def deck_sleep_due(d):
    sleep = d.get("sleep") or {}
    if sleep.get("at"):
        return time.time() >= sleep["at"]
    return bool(sleep.get("song")) and (d.get("now") or {}).get("uid") != sleep["song"]


# ---- export: a set as a new playlist on a service, with the songs found there

def deck_match(service, song):
    """The id of this song on service ("" when it isn't there): its own, or
    found by title and artist (the same title, an artist in common)."""
    if song.get("service") == service:
        return str(song.get("video") if service == "ytmusic" else song.get("id", ""))
    if service == "applemusic":
        return deck_apple_id(song)
    title = re.sub(r"[(\[][^)\]]*[)\]]", "", song.get("title", "")).strip()
    try:
        found = beatport_search_tracks(f"{title} {song.get('artist', '')}") if service == "beatport" else ytm_search(f"{title} {song.get('artist', '')}")
    except (OSError, ValueError):
        return ""
    artists = deck_artists(song)
    for item in found:
        if item.get("kind") != "song" or song_key(item["title"]) != song_key(song.get("title", "")):
            continue
        if not artists or artists & deck_artists({"artist": str(item.get("subtitle", "")).split(" • ")[0]}):
            return str(item.get("video") if service == "ytmusic" else item.get("id", ""))
    return ""


def deck_export(service, name, songs):
    """Make a new playlist called name on service with the songs found there.
    Returns {ok, found, missing: [titles]}."""
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=4) as pool:
        ids = list(pool.map(lambda s: deck_match(service, s), songs[:300]))
    found = list(dict.fromkeys(i for i in ids if i))
    missing = [s["title"] for s, i in zip(songs, ids) if not i]
    if not found:
        return {"ok": False, "found": 0, "missing": missing}
    if service == "applemusic":
        reply = am_bridge({"action": "export", "name": name, "ids": found}, timeout=30)
    elif service == "ytmusic":
        reply = beatport_bridge({"type": "page", "site": "ytmusic", "op": {"type": "ytm-export", "title": name, "ids": found}}, timeout=30)
    else:
        reply = beatport_bridge({"type": "page", "op": {"type": "bp-export", "name": name, "ids": found}}, timeout=30)
    return {"ok": bool((reply or {}).get("ok")), "found": len(found), "missing": missing,
            "error": str((reply or {}).get("error") or ("" if reply else "the add-on isn't answering"))[:120]}


# ---- guests' requests: a page on the home network where guests search Apple
# Music and ask for a song; requests wait in the Deck until you take them.

DECK_GUESTS_QR = STATE.parent / "deck-guests.png"
DECK_GUESTS_PEOPLE = STATE.parent / "deck-guests.json"     # who's asked before: a name, maybe a photo
DECK_GUESTS_PHOTOS = STATE.parent / "deck-guests"
DECK_GUESTS_PICKS = 5          # songs a guest can send at once
DECK_GUESTS_ASKS = STATE.parent / "deck-guests-asks.json"  # what each guest asked for (their phone shows it)


def deck_guest_asks(gid):
    asks = read_json(DECK_GUESTS_ASKS, {})
    mine = asks.get(gid) if isinstance(asks, dict) else None
    return mine if isinstance(mine, list) else []


def deck_guest_status(deck, ask, starts):
    """Where a guest's request is now: waiting, in the set (and about when),
    playing, played, or not this time."""
    rid = ask.get("rid")
    if any(r.get("rid") == rid for r in deck.get("requests") or []):
        return {"state": "waiting"}
    if (deck.get("now") or {}).get("rid") == rid:
        return {"state": "playing"}
    for i, (song, at) in enumerate(zip(deck["set"], starts)):
        if song.get("rid") == rid:
            return {"state": "set", "at": int(time.time() + at), **({"next": True} if i == 0 else {})}
    if any(x.get("rid") == rid for x in deck["played"]):
        return {"state": "played"}
    return {"state": "declined"}


def deck_starts(deck):
    """Seconds from now until each song in the set starts."""
    details = deck_details_read()
    length = lambda s: details.get(deck_song_key(s), {}).get("length") or 210
    mark = read_json(DECK_NOW, {})
    t = 0
    if deck.get("now"):
        t = max(0, (mark.get("length") or length(deck["now"])) - (mark.get("time") or 0)) \
            if mark.get("uid") == deck["now"]["uid"] else length(deck["now"]) / 2
    out = []
    for song in deck["set"]:
        out.append(t)
        t += length(song)
    return out
DECK_GUESTS_PORT = 8765
DECK_GUESTS_HOURS = 8           # the page closes itself after a night


def lan_address():
    try:
        out = subprocess.run(["ip", "route", "get", "1.1.1.1"], capture_output=True, text=True, timeout=3).stdout
    except (OSError, subprocess.SubprocessError):
        return ""
    m = re.search(r"\bsrc (\d{1,3}(?:\.\d{1,3}){3})\b", out)
    return m.group(1) if m else ""


# Words a dedication can't have: it's read out to the whole room. Matched as
# whole words after undoing look-alikes (sh1t, @ss), and a few also inside words.
NOTE_BLOCKED = {"fuck", "fucking", "fucker", "fucked", "motherfucker", "shit", "shitty", "bullshit", "cunt", "cunts",
                "twat", "wanker", "wank", "bitch", "bitches", "bastard", "dickhead", "cock", "prick", "pussy",
                "arse", "arsehole", "ass", "asshole", "slut", "whore", "bollocks", "tits", "nigger", "nigga", "faggot",
                "retard", "retarded", "spastic", "spaz", "paki", "chink", "kike", "tranny", "dyke", "rape", "nazi"}
NOTE_BLOCKED_INSIDE = ("fuck", "nigg", "fagg", "motherf")
NOTE_LOOKALIKE = str.maketrans({"0": "o", "1": "i", "!": "i", "3": "e", "4": "a", "@": "a", "5": "s", "$": "s", "7": "t", "*": "u"})


def note_friendly(note):
    """True if a dedication is fine to show and read out."""
    plain = str(note or "").lower().translate(NOTE_LOOKALIKE)
    words = re.findall(r"[a-z]+", plain)
    # Spelt out a letter at a time ("f u c k"): read the run as one word.
    words += ["".join(run.split()) for run in re.findall(r"\b(?:[a-z]\s+){2,}[a-z]\b", plain)]
    squashed = re.sub(r"(.)\1+", r"\1", re.sub(r"[^a-z]", "", plain))          # fuuuck
    return not (any(w in NOTE_BLOCKED or re.sub(r"(.)\1+", r"\1", w) in NOTE_BLOCKED for w in words)
                or any(bad in squashed for bad in NOTE_BLOCKED_INSIDE))


STAY_AWAKE = Path.home() / ".local/state/omarchy/indicators/stay-awake"


def idle_set(how):
    try:
        return subprocess.run(["omarchy-toggle-idle", how], capture_output=True, timeout=5).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def deck_awake(on):
    """While requests are open the laptop stays awake (no lock, no sleep), and
    afterwards goes back to how it was: idle is let back only if we stopped it."""
    if on and not STAY_AWAKE.exists():
        if idle_set("stay-awake"):
            deck_update(lambda d: d.update(awoke=True))
    elif not on and deck_read().get("awoke"):
        idle_set("allow-idle")
        deck_update(lambda d: d.update(awoke=False))


RECAP_MINUTES = 10             # how long the recap stays on the stage, unless closed sooner


def deck_tonight(deck):
    """Tonight's songs, in the order they played (and the one playing now)."""
    since = (deck.get("guests") or {}).get("since") or time.time() - 6 * 3600
    return [x for x in deck["played"] if x.get("playedAt", 0) >= since - 3600] + ([deck["now"]] if deck.get("now") else [])


def deck_recap(deck):
    """The night in a card: how many songs and how long, requests and
    dedications, the most loved song, the top guests, and covers to fill it."""
    songs = deck_tonight(deck)
    if not songs:
        return None
    start = min((x.get("playedAt") or time.time()) for x in songs)
    votes = deck.get("votes") or {}
    ups = lambda x: sum(1 for v in (votes.get(x.get("uid")) or {}).values() if v == 1)
    loved = max(songs, key=ups)
    covers = []
    for x in reversed(songs):
        if x.get("thumb") and x["thumb"] not in covers:
            covers.append(x["thumb"])
    return {"songs": len(songs), "minutes": int((time.time() - start) / 60),
            "requests": sum(1 for x in songs if x.get("rid")), "dedications": sum(1 for x in songs if x.get("note")),
            "loved": {k: loved.get(k, "") for k in ("title", "artist", "thumb", "by", "photo")} | {"up": ups(loved)} if ups(loved) else None,
            "top": [{k: p.get(k) for k in ("name", "photo", "played")} for p in deck_people(deck) if p.get("played")][:5],
            "covers": covers[:30]}


def deck_closing(deck):
    """Last call ran out: say thank you, and show the night's recap."""
    closes = deck.get("lastCall") or 0
    if not closes or time.time() < closes or deck.get("closedAt") == closes:
        return False
    deck_update(lambda d: d.update(closedAt=closes, recapAt=time.time()))
    subprocess.Popen([str(REPO / "bin/afterlight"), "deck", "voice", "call", "0"], stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    return True


def deck_ready():
    """Before the party: is everything in place? Each check is (ok, words):
    ok True, False (needs fixing) or None (can't tell / not in use)."""
    deck = deck_read()
    out = []
    guests = deck.get("guests") or {}
    up = bool(guests) and deck_guests_alive(guests)
    if up:
        try:
            import urllib.request
            with urllib.request.urlopen(guests["url"] + "/now", timeout=3) as r:
                up = r.status == 200
        except OSError:
            up = False
    out.append({"key": "page", "ok": up if guests else None,
                "text": "Requests page is up" if up else "Requests page isn't answering: close and open requests" if guests
                else "Requests are closed: open them to check the page and phones"})
    if guests:
        seen = deck.get("phoneSeen") or 0
        firewall = quiet_out("systemctl", "is-active", "ufw").strip() == "active"
        rule = None
        if firewall:
            status = subprocess.run(["sudo", "-n", "ufw", "status"], capture_output=True, text=True, timeout=5)
            if status.returncode == 0:
                rule = bool(re.search(rf"^{DECK_GUESTS_PORT}(/tcp)?\s+ALLOW", status.stdout, re.M))
        ok = True if seen >= (guests.get("since") or 0) or not firewall or rule else False if rule is False else None
        out.append({"key": "phones", "ok": ok,
                    "text": "A phone has reached the page" if seen >= (guests.get("since") or 0)
                    else "No firewall in the way of phones" if not firewall
                    else "The firewall lets phones in" if rule
                    else f"The firewall blocks phones: sudo ufw allow from 192.168.0.0/16 to any port {DECK_GUESTS_PORT} proto tcp" if rule is False
                    else "Phones: scan the QR code with yours to check"})
    out.append({"key": "qr", "ok": bool(shutil.which("qrencode")),
                "text": "QR code works" if shutil.which("qrencode") else "No QR code without qrencode (omarchy pkg add qrencode)"})
    if not deck.get("voice", True):
        out.append({"key": "voice", "ok": None, "text": "Dedications aren't read out (Read dedications is off)"})
    else:
        out.append({"key": "voice", "ok": voice_ready(),
                    "text": f"Voice ready: {next((v[1] for v in VOICES if v[0] == deck_voice_name(deck)), 'on')}" if voice_ready()
                    else "No voice yet: afterlight voice install"})
    room = deck_where_room(deck)
    if (deck.get("where") or {}).get("kind") == "sonos":
        answer = sonos_call(room["ip"], "AVTransport", "GetTransportInfo", {"InstanceID": 0}, timeout=2) if room else None
        out.append({"key": "sonos", "ok": answer is not None,
                    "text": f"{room['name']} answers" if answer is not None else "The Sonos room isn't answering"})
        if deck.get("roomStream", True) and any(deck_streams(deck, s) for s in [deck.get("now")] + deck["set"] if s):
            open_port = ufw_allows(DECK_STREAM_PORT)
            out.append({"key": "stream", "ok": True if open_port else None,
                        "text": "The room can hear Beatport and YouTube Music songs from the laptop" if open_port
                        else f"Streamed songs borrow the requests port: sudo ufw allow from 192.168.0.0/16 to any port "
                             f"{DECK_STREAM_PORT} proto tcp"})
    else:
        out.append({"key": "sonos", "ok": None, "text": "Playing on the laptop"})
    awake = STAY_AWAKE.exists()
    out.append({"key": "awake", "ok": awake,
                "text": "The laptop stays awake" if awake else "The laptop may lock or sleep: opening requests keeps it awake"})
    people = len(deck_people(deck))
    waiting = len(deck.get("requests") or [])
    if people or waiting:
        out.append({"key": "fresh", "ok": None,
                    "text": f"{people} guest{'s' * (people != 1)} and {waiting} waiting request{'s' * (waiting != 1)} from before: Start fresh for a clean night"})
    deck_update(lambda d: d.update(ready={"at": time.time(), "items": out}))
    return out


def deck_guests_on():
    """Open the requests page: a server on the home network, at a link with a
    secret in it, and a QR code of that link for the Deck to show."""
    was = deck_read().get("guests") or {}
    deck_guests_off(awake=True)
    ip = lan_address()
    if not ip:
        sys.exit("Not on a network.")
    import secrets
    # Open again within the night (or after an update): the same link, so the
    # QR codes guests already scanned keep working.
    old = str(was.get("url", "")).rsplit("/", 1)[-1]
    fresh = time.time() - (was.get("since") or 0) < DECK_GUESTS_HOURS * 3600
    token = old if fresh and re.fullmatch(r"[A-Za-z0-9_-]{8,40}", old) else secrets.token_urlsafe(9)
    url = f"http://{ip}:{DECK_GUESTS_PORT}/{token}"
    for clip in VOICE_DIR.glob("*.*") if VOICE_DIR.is_dir() else []:
        if time.time() - clip.stat().st_mtime > 2 * 86400:
            clip.unlink(missing_ok=True)        # spoken dedications from earlier nights
    proc = subprocess.Popen([str(REPO / "bin/afterlight"), "deck", "guests", "serve", token], stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    try:
        subprocess.run(["qrencode", "-o", str(DECK_GUESTS_QR), "-s", "10", "-m", "2", url], timeout=5, check=True)
    except (OSError, subprocess.SubprocessError):
        DECK_GUESTS_QR.unlink(missing_ok=True)
    since = int(was.get("since") or time.time()) if token == old else int(time.time())
    if token != old:
        deck_update(lambda d: d.update(lastCall=0))
    deck_update(lambda d: d.update(guests={"url": url, "pid": proc.pid, "since": since,
                                           "qr": str(DECK_GUESTS_QR) if DECK_GUESTS_QR.is_file() else ""}))
    deck_awake(True)
    return url


def deck_guests_alive(guests):
    pid = (guests or {}).get("pid")
    try:
        return isinstance(pid, int) and pid > 1 and "deck guests serve" in \
            Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode(errors="ignore")
    except OSError:
        return False


def deck_guests_heal(deck):
    """Requests are open but their server has gone (a crash, a restart): start
    it again, at the same link. Not after the night's 8 hours."""
    # As the Deck stands this moment, not as the watcher read it a tick ago:
    # requests closed since then (their server stopped on purpose) were being
    # opened again here, under a new link.
    guests = deck_read().get("guests") or {} if deck.get("guests") else {}
    if guests and not deck_guests_alive(guests) and time.time() - (guests.get("since") or 0) < DECK_GUESTS_HOURS * 3600:
        subprocess.Popen([str(REPO / "bin/afterlight"), "deck", "guests", "on"], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        return True
    return False


def deck_guests_off(awake=False):
    guests = deck_read().get("guests") or {}
    # Closed in the Deck first, then the server stopped: the other way round,
    # the watcher could see "open, but its server has gone" in between and
    # start it again (deck_guests_heal), and Close did nothing.
    if guests:
        deck_update(lambda d: d.update(guests=None))
    if deck_guests_alive(guests):
        try:
            os.kill(guests["pid"], 15)
        except OSError:
            pass
    DECK_GUESTS_QR.unlink(missing_ok=True)
    if not awake:
        deck_awake(False)


def deck_crowd(deck):
    """What guests voted for tonight: songs with more 👍 than 👎, and the other way."""
    songs = {x["uid"]: x for x in deck["played"][-60:] + ([deck["now"]] if deck.get("now") else [])}
    up, down = [], []
    for uid, votes in (deck.get("votes") or {}).items():
        total = sum(v for v in votes.values() if v in (1, -1))
        song = songs.get(uid)
        if song and total:
            (up if total > 0 else down).append(f"{song['title']} by {song['artist']}".replace("»", ""))
    return {"up": up[-12:], "down": down[-8:]}


def deck_people(deck):
    """Tonight's guests who asked for something: name, face, how many asked,
    how many played. Most played first (the top contributors)."""
    since = (deck.get("guests") or {}).get("since") or 0
    people = read_json(DECK_GUESTS_PEOPLE, {})
    asks = read_json(DECK_GUESTS_ASKS, {})
    if not isinstance(people, dict) or not isinstance(asks, dict):
        return []
    played = {x.get("rid") for x in deck["played"] + ([deck["now"]] if deck.get("now") else []) if x.get("rid")}
    out = []
    for gid, person in people.items():
        tonight = [a for a in asks.get(gid) or [] if a.get("at", 0) >= since - 3600 * 4]
        if not tonight or not isinstance(person, dict):
            continue
        photo = DECK_GUESTS_PHOTOS / f"{gid}.jpg"
        out.append({"gid": gid, "name": person.get("name", ""), "photo": str(photo) if person.get("photo") and photo.is_file() else "",
                    "asked": len(tonight), "played": sum(1 for a in tonight if a.get("rid") in played)})
    return sorted(out, key=lambda p: (-p["played"], -p["asked"], p["name"].lower()))[:40]


def deck_guest_drop(gid):
    """Forget one guest: their name, selfie and what they asked for. Their
    phone asks who they are next time; songs already in the set stay."""
    for path in (DECK_GUESTS_PEOPLE, DECK_GUESTS_ASKS):
        data = read_json(path, {})
        if isinstance(data, dict) and gid in data:
            data.pop(gid)
            write_atomic(path, json.dumps(data))
    (DECK_GUESTS_PHOTOS / f"{gid}.jpg").unlink(missing_ok=True)
    deck_update(lambda d: d.update(requests=[r for r in d.get("requests") or [] if r.get("gid") != gid]))


def deck_guest_person(gid):
    """Who a guest's code belongs to ({} for a stranger)."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{12}", gid or ""):
        return {}
    people = read_json(DECK_GUESTS_PEOPLE, {})
    person = people.get(gid) if isinstance(people, dict) else None
    return person if isinstance(person, dict) else {}


def deck_guest_song(item):
    """A search result as guests see it (only what the page needs)."""
    artist = str(item.get("subtitle", "")).split(" • ")[0]
    return {"id": item["id"], "title": item["title"], "artist": clean_text(artist, 100), "thumb": item.get("thumb", "")}


def deck_guests_serve(token):
    """The requests page. Only three things are possible: see what's playing,
    search Apple Music, and ask for a song that search returned. Each phone
    can ask once every 20 seconds and have at most 5 waiting."""
    import http.server
    import threading
    import urllib.parse
    template = (REPO / "web/requests.html").read_text()
    own, seen_at = lan_address(), [0]
    def page():
        """The page in the theme you're running now (read each time, so a
        theme change reaches the phones on their next refresh)."""
        try:
            colors = read_colors(STATE_HOME / "omarchy/current/theme/colors.toml")
        except OSError:
            colors = {}
        out = template
        for key, name, default in (("BG", "background", "#120c18"), ("INK", "foreground", "#f2e9f5"),
                                   ("ACCENT", "accent", "#ff5aa5"), ("CYAN", "cyan", "#62b6ff")):
            value = str(colors.get(name, ""))
            out = out.replace(f"__{key}__", value if re.fullmatch(r"#[0-9a-fA-F]{6}", value) else default)
        return out.encode()
    served, asked, lock = {}, {}, threading.Lock()
    started = time.time()

    class Page(http.server.BaseHTTPRequestHandler):
        server_version = "Baseline"
        sys_version = ""

        def log_message(self, *args):
            pass

        def send(self, code, body, kind="application/json"):
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", kind + ("; charset=utf-8" if kind.startswith(("text/", "application/json")) else ""))
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self'; img-src https: data: blob:; style-src 'unsafe-inline'; script-src 'unsafe-inline'")
            self.end_headers()
            self.wfile.write(data)

        def route(self):
            path = urllib.parse.urlsplit(self.path)
            parts = path.path.strip("/").split("/")
            if not parts or parts[0] != token or len(parts) > 2:
                return None, None
            return (parts[1] if len(parts) == 2 else ""), urllib.parse.parse_qs(path.query)

        def seen(self):
            # A phone (not this laptop) reached the page: the firewall lets them in.
            if self.client_address[0] not in (own, "127.0.0.1") and time.time() - seen_at[0] > 60:
                seen_at[0] = time.time()
                deck_update(lambda d: d.update(phoneSeen=int(time.time())))

        def do_GET(self):
            self.seen()
            # A spoken dedication, for a Sonos room to play (made by deck say; nothing else is served).
            parts = urllib.parse.urlsplit(self.path).path.strip("/").split("/")
            if len(parts) == 3 and parts[0] == token and parts[1] == "voice":
                clip = VOICE_DIR / parts[2]
                if re.fullmatch(r"(?:[0-9a-f]{8}|sample|call\d{1,3})-[a-z_]{3,12}\.mp3", parts[2]) and clip.is_file():
                    return self.send(200, clip.read_bytes(), "audio/mpeg")
                return self.send(404, b"", "text/plain")
            where, query = self.route()
            if where is None:
                return self.send(404, b"", "text/plain")
            if where == "":
                return self.send(200, page(), "text/html")
            if where == "mine":
                gid = str((query.get("gid") or [""])[0])
                deck = deck_read()
                starts = deck_starts(deck)
                mine = [{"title": a["title"], "artist": a["artist"], "thumb": a.get("thumb", ""), "id": a["id"],
                         **deck_guest_status(deck, a, starts)} for a in reversed(deck_guest_asks(gid))][:20]
                return self.send(200, {"asks": mine})
            if where == "me":
                person = deck_guest_person(str((query.get("gid") or [""])[0]))
                return self.send(200, {"known": bool(person), "name": person.get("name", ""), "photo": bool(person.get("photo"))})
            if where == "now":
                deck = deck_read()
                gid = str((query.get("gid") or [""])[0])
                # A song that came without a cover (Beatport's) shows the one found for it.
                found = deck_details_read()
                show = lambda x: {"title": x.get("title", ""), "artist": x.get("artist", ""),
                                  "thumb": x.get("thumb") or (found.get(deck_song_key(x)) or {}).get("art", "")}
                now = deck.get("now")
                votes = (deck.get("votes") or {}).get(now["uid"], {}) if now else {}
                closes = deck.get("lastCall") or 0
                speaks = bool(deck.get("voice", True) and voice_ready())
                # How far into the song, so the phone's bar can run on between polls.
                mark = read_json(DECK_NOW, {})
                where_in = {"pos": round((mark.get("time") or 0) + (time.time() - (mark.get("at") or time.time()) if mark.get("playing") else 0), 1),
                            "length": mark.get("length") or 0, "running": bool(mark.get("playing") and deck.get("playing"))} \
                    if now and mark.get("uid") == now["uid"] and mark.get("length") else {}
                return self.send(200, {"now": {**show(now), **where_in, "uid": now["uid"], "by": now.get("by", ""), "note": now.get("note", ""),
                                               "up": sum(1 for v in votes.values() if v == 1),
                                               "down": sum(1 for v in votes.values() if v == -1),
                                               "mine": votes.get(gid, 0)} if now else None,
                                       "next": [show(x) for x in deck["set"][:3]],
                                       "lastCall": closes, "closed": bool(closes and time.time() >= closes), "voice": speaks})
            if where == "played":
                deck = deck_read()
                since = (deck.get("guests") or {}).get("since") or 0
                songs = [x for x in deck["played"] if x.get("playedAt", 0) >= since - 3600] + ([deck["now"]] if deck.get("now") else [])
                mine = {a.get("rid") for a in deck_guest_asks(str((query.get("gid") or [""])[0]))}
                link = lambda x: f"https://music.apple.com/song/{x['id']}" if x.get("service") == "applemusic" and x.get("id") \
                    else "https://music.apple.com/search?term=" + urllib.parse.quote(f"{x.get('title', '')} {x.get('artist', '')}")
                return self.send(200, {"songs": [{"title": x.get("title", ""), "artist": x.get("artist", ""), "thumb": x.get("thumb", ""),
                                                  "link": link(x), "by": x.get("by", ""),
                                                  "mine": bool(x.get("rid") and x["rid"] in mine)} for x in songs][-200:]})
            if where == "search":
                words = clean_text((query.get("q") or [""])[0], 100)
                if not words:
                    return self.send(200, {"songs": []})
                songs = [deck_guest_song(i) for i in am_search(words) if i.get("kind") == "song"][:12]
                with lock:
                    for item in songs:
                        served[item["id"]] = item
                deck = deck_read()
                mine = {a["id"] for a in deck_guest_asks(str((query.get("gid") or [""])[0]))}
                queued = {x.get("id") for x in deck["set"] + [deck.get("now") or {}]} | {r["id"] for r in deck.get("requests") or []}
                for item in songs:
                    item["state"] = "asked" if item["id"] in mine else "set" if item["id"] in queued else ""
                return self.send(200, {"songs": [{k: v for k, v in x.items()} for x in songs]})
            return self.send(404, b"", "text/plain")

        def body(self, most):
            try:
                length = int(self.headers.get("Content-Length") or 0)
                if length > most:
                    return None
                value = json.loads(self.rfile.read(length) or b"{}")
                return value if isinstance(value, dict) else None
            except ValueError:
                return None

        def do_POST(self):
            self.seen()
            where, _ = self.route()
            if where == "hello":
                return self.hello()
            if where == "vote":
                return self.vote()
            if where != "ask":
                return self.send(404, b"", "text/plain")
            body = self.body(4000)
            if body is None:
                return self.send(400, {"ok": False})
            ids = body.get("ids") if isinstance(body.get("ids"), list) else [body.get("id")]
            songs = [served[str(i)] for i in dict.fromkeys(str(i) for i in ids[:DECK_GUESTS_PICKS]) if str(i) in served]
            if not songs:
                return self.send(200, {"ok": False, "error": "Search for it first."})
            closes = deck_read().get("lastCall") or 0
            if closes and time.time() >= closes:
                return self.send(200, {"ok": False, "error": "Requests are closed for tonight. Thanks!"})
            phone = self.client_address[0]
            with lock:
                if time.time() - asked.get(phone, 0) < 20:
                    return self.send(200, {"ok": False, "error": "Hang on a few seconds, then send again."})
                asked[phone] = time.time()
            gid = str(body.get("gid", ""))
            person = deck_guest_person(gid)
            before = {a["id"]: a for a in deck_guest_asks(gid)} if person else {}
            again = [x for x in songs if x["id"] in before]
            songs = [x for x in songs if x["id"] not in before]
            if not songs:
                deck = deck_read()
                state = deck_guest_status(deck, before[again[0]["id"]], deck_starts(deck))["state"]
                words = {"waiting": "it's waiting for the DJ", "set": "it's in the set", "playing": "it's playing now",
                         "played": "it's been played", "declined": "the DJ passed on it this time"}[state]
                return self.send(200, {"ok": False, "error": f"You've asked for {again[0]['title']} already: {words}."})
            by = person.get("name") or clean_text(str(body.get("by", "")), 30)
            note = clean_text(str(body.get("note", "")), 120)
            if note and not note_friendly(note):
                return self.send(200, {"ok": False, "error": "Let's keep the dedication friendly: it's shown and read out to everyone. Try other words."})
            photo = str(DECK_GUESTS_PHOTOS / f"{body.get('gid')}.jpg") if person.get("photo") else ""
            def ask(d):
                waiting = d.get("requests") or []
                mine = sum(1 for r in waiting if r.get("phone") == phone)
                fresh = []
                for song in songs:
                    if any(r["id"] == song["id"] for r in waiting + fresh) or any(x.get("id") == song["id"] for x in d["set"]):
                        continue
                    if mine + len(fresh) >= 8:
                        break
                    fresh.append({**song, "service": "applemusic", "rid": os.urandom(4).hex(), "by": by, "photo": photo, "phone": phone,
                                  "gid": gid if person else "", "note": note, "at": int(time.time())})
                d["requests"] = (waiting + fresh)[-40:]
                d["asks"] = ((d.get("asks") or []) + [{k: r.get(k, "") for k in ("rid", "by", "photo", "title", "artist", "thumb", "note")}
                                                      | {"at": time.time()} for r in fresh])[-8:]
                return [r["rid"] for r in fresh], bool(d.get("requestsAuto"))
            taken, auto = deck_update(ask)
            if person and taken:
                with lock:
                    asks = read_json(DECK_GUESTS_ASKS, {})
                    asks = asks if isinstance(asks, dict) else {}
                    waiting = {r["rid"]: r for r in deck_read().get("requests") or []}
                    mine = asks.pop(gid, []) + [{k: waiting[rid][k] for k in ("rid", "id", "title", "artist", "thumb")}
                                                 | {"at": int(time.time())} for rid in taken if rid in waiting]
                    asks[gid] = mine[-40:]
                    write_atomic(DECK_GUESTS_ASKS, json.dumps(dict(list(asks.items())[-300:])))
            if taken:
                # Its tempo, key and length now, so it's ready to mix in; with
                # Mix in by itself, it goes in once they're known.
                subprocess.Popen([str(REPO / "bin/afterlight"), "deck", "request", "settle", *(taken if auto else [])],
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 start_new_session=True)
            if not taken:
                return self.send(200, {"ok": False, "error": "Someone's asked for that already (or you've 8 waiting)."})
            first = songs[0]
            toast(f"Request: {first['title']}" + (f" +{len(taken) - 1}" if len(taken) > 1 else ""),
                  first["artist"] + (f" · from {by}" if by else ""), art=photo, glyph="󰎈")
            return self.send(200, {"ok": True, "sent": len(taken), "again": [x["title"] for x in again]})

        def vote(self):
            """👍 or 👎 for what's playing (or take it back), one per guest per song."""
            body = self.body(500)
            if body is None:
                return self.send(400, {"ok": False})
            gid, uid, v = str(body.get("gid", "")), str(body.get("uid", "")), body.get("v")
            if not deck_guest_person(gid) or v not in (1, -1, 0):
                return self.send(200, {"ok": False})
            def cast(d):
                if (d.get("now") or {}).get("uid") != uid:
                    return False
                votes = d.get("votes") or {}
                mine = votes.pop(uid, {})
                if v:
                    mine[gid] = v
                else:
                    mine.pop(gid, None)
                votes[uid] = mine
                d["votes"] = dict(list(votes.items())[-80:])
                return True
            return self.send(200, {"ok": bool(deck_update(cast))})

        def hello(self):
            """A guest says who they are (a name, maybe a selfie); they're
            remembered by a code their phone keeps, next time too."""
            body = self.body(400000)
            if body is None:
                return self.send(400, {"ok": False})
            name = clean_text(str(body.get("name", "")), 30)
            gid = str(body.get("gid", ""))
            if not re.fullmatch(r"[A-Za-z0-9_-]{12}", gid):
                import secrets
                gid = secrets.token_urlsafe(9)
            if not name and not deck_guest_person(gid):
                return self.send(200, {"ok": False, "error": "Say who you are."})
            photo = None
            raw = str(body.get("photo") or "")
            if raw.startswith("data:image/jpeg;base64,"):
                import base64
                try:
                    data = base64.b64decode(raw.split(",", 1)[1], validate=True)
                except ValueError:
                    data = b""
                if data[:3] == b"\xff\xd8\xff" and len(data) <= 250000:
                    DECK_GUESTS_PHOTOS.mkdir(parents=True, exist_ok=True)
                    (DECK_GUESTS_PHOTOS / f"{gid}.jpg").write_bytes(data)
                    photo = True
            with lock:
                people = read_json(DECK_GUESTS_PEOPLE, {})
                people = people if isinstance(people, dict) else {}
                known = people.pop(gid, {})
                people[gid] = {"name": name or known.get("name", ""), "photo": bool(photo or known.get("photo")),
                               "seen": int(time.time())}
                write_atomic(DECK_GUESTS_PEOPLE, json.dumps(dict(list(people.items())[-300:])))
            return self.send(200, {"ok": True, "gid": gid, "name": people[gid]["name"], "photo": people[gid]["photo"]})

    class Server(http.server.ThreadingHTTPServer):
        daemon_threads = True
        request_queue_size = 16

    server = Server(("0.0.0.0", DECK_GUESTS_PORT), Page)
    server.timeout = 30
    def closing():
        while True:
            time.sleep(30)
            if time.time() - started > DECK_GUESTS_HOURS * 3600 or (deck_read().get("guests") or {}).get("url", "").rsplit("/", 1)[-1] != token:
                server.shutdown()
                return
    threading.Thread(target=closing, daemon=True).start()
    server.serve_forever()
    if (deck_read().get("guests") or {}).get("url", "").endswith(token):
        deck_update(lambda d: d.update(guests=None))
        deck_awake(False)


def deck_request_take(rid, where="end"):
    """Put a guest's request in the set (next, or at the end); True if it was there."""
    def take(d):
        found = next((r for r in d.get("requests") or [] if r.get("rid") == rid), None)
        if not found:
            return None
        d["requests"] = [r for r in d["requests"] if r.get("rid") != rid]
        song = deck_item("applemusic", {"id": found["id"], "title": found["title"], "artist": found["artist"],
                                        "thumb": found.get("thumb", ""),
                                        "from": f"Request · {found['by']}" if found.get("by") else "Request"})
        song.update({k: found[k] for k in ("rid", "gid", "by", "photo", "note") if found.get(k)})
        if where == "next":
            d["set"].insert(0, song)
        elif where == "mix":
            d["set"].insert(deck_mix_spot(d, song), song)
        else:
            d["set"].append(song)
        return song
    song = deck_edit(take)
    if song and song.get("note") and voice_ready():
        subprocess.Popen([str(REPO / "bin/afterlight"), "deck", "voice", "make", rid], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    return song


DECK_MIX_REACH = 8              # a request mixed in plays within about this many songs


def deck_mix_spot(d, song):
    """Where a song fits best in the next few: the gap it sits in most
    smoothly (key, tempo, artist), a little sooner rather than later, and
    never ahead of a pinned song's place."""
    details = deck_with_details({**d, "set": list(d["set"]) + [song], "played": [], "now": d.get("now")})
    full = {s["uid"]: s for s in details["set"]}
    me = full.get(song["uid"], song)
    ordered = [details.get("now")] + [full.get(s["uid"], s) for s in d["set"]]
    best, spot = None, min(len(d["set"]), 1)
    for i in range(min(len(d["set"]), DECK_MIX_REACH) + 1):
        before, after = ordered[i], ordered[i + 1] if i + 1 < len(ordered) else None
        if after and after.get("uid") in d["pinned"]:
            continue
        cost = deck_bump(before, me) + (deck_bump(me, after) - deck_bump(before, after) if after else 0) + i * 0.3
        if best is None or cost < best:
            best, spot = cost, i
    return spot


# ---- the hand-off on the laptop: the song fades out over its last seconds,
# then the next starts (in whichever app), and the old app's volume goes back.

def deck_app_volume(song, level=None):
    """The volume (0-1) of the app a song plays in; with level, set it first.
    None when it can't be reached."""
    if song.get("service") == "applemusic":
        reply = am_bridge({"action": "volume", "level": level}, timeout=3)
    else:
        request = {"type": "page", "op": {"type": "volume", "level": level}}
        if song.get("service") == "ytmusic":
            request["site"] = "ytmusic"
        reply = beatport_bridge(request, timeout=3)
    value = (reply or {}).get("level") if (reply or {}).get("ok") else None
    return value if isinstance(value, (int, float)) else None


# ---- dedications read aloud: an offline voice (Kokoro; Piper as the
# "robot") says who a request is from and their message as the song starts.
# On the laptop the music dips under it; a Sonos room plays the clip between
# songs (fetched from the guest page's server), then goes on to the song.

KOKORO_DIR = HOME / ".local/share/baseline/kokoro"
KOKORO_URL = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
KOKORO_FILES = ("kokoro-v1.0.onnx", "voices-v1.0.bin")
PIPER_DIR = HOME / ".local/share/baseline/piper"
PIPER_VOICE = "en_GB-cori-high"
PIPER_VOICE_URL = "https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_GB/cori/high/"
VOICE_DIR = STATE.parent / "deck-voice"
VOICE_DUCK = 0.3            # the music, while the voice speaks, as a share of its volume
VOICES = [                  # key, name, what it sounds like (the first is the one we'd pick)
    ("am_michael", "Michael", "warm and relaxed"),
    ("am_fenrir", "Fenrir", "deep, a radio DJ"),
    ("af_heart", "Heart", "warm and smooth"),
    ("bf_emma", "Emma", "soft, British"),
    ("bm_george", "George", "rich, British"),
    ("am_puck", "Puck", "light and playful"),
    ("piper", "Robot", "the first voice, for a laugh"),
]
VOICE_SAMPLE = "Hi, I'm {name}. A request from Sam. For Jess, happy birthday! Here's September, by Earth, Wind and Fire."
KOKORO_SAY = """
import sys, soundfile
from kokoro_onnx import Kokoro
model, voices, voice, lang, out = sys.argv[1:6]
samples, rate = Kokoro(model, voices).create(sys.stdin.read(), voice=voice, speed=0.95, lang=lang)
soundfile.write(out, samples, rate, format="WAV")
"""


def kokoro_ready():
    return (KOKORO_DIR / "venv/bin/python").is_file() and all((KOKORO_DIR / f).is_file() for f in KOKORO_FILES)


def piper_ready():
    return (PIPER_DIR / "venv/bin/piper").is_file() and (PIPER_DIR / f"{PIPER_VOICE}.onnx").is_file() \
        and (PIPER_DIR / f"{PIPER_VOICE}.onnx.json").is_file()


def voices_ready():
    """The voices installed, in VOICES' order."""
    kokoro, piper = kokoro_ready(), piper_ready()
    return [v for v in VOICES if (piper if v[0] == "piper" else kokoro)]


def voice_ready():
    return bool(voices_ready())


def deck_voice_name(deck):
    """The voice the Deck speaks in: the one picked, if it's installed, else the first that is."""
    ready = [v[0] for v in voices_ready()]
    wanted = deck.get("voiceName") or VOICES[0][0]
    return wanted if wanted in ready else (ready[0] if ready else "")


def voice_install(which="kokoro"):
    """Kokoro (about 350 MB) or, with "robot", Piper and one voice (about 175
    MB), each in its own Python made with uv, in ~/.local/share/baseline."""
    if not shutil.which("uv"):
        print("needs uv (omarchy pkg add uv)")
        return False
    if which == "robot":
        folder, packages, ready = PIPER_DIR, ["piper-tts"], piper_ready
        files = [(PIPER_VOICE_URL + n, n) for n in (f"{PIPER_VOICE}.onnx", f"{PIPER_VOICE}.onnx.json")]
    else:
        folder, packages, ready = KOKORO_DIR, ["kokoro-onnx", "soundfile"], kokoro_ready
        files = [(KOKORO_URL + n, n) for n in KOKORO_FILES]
    if ready():
        return True
    folder.mkdir(parents=True, exist_ok=True)
    venv = folder / "venv"
    if not (venv / "bin/python").is_file() and subprocess.run(["uv", "venv", "--python", "3.12", str(venv)],
                                                              stdin=subprocess.DEVNULL).returncode != 0:
        return False
    if subprocess.run(["uv", "pip", "install", "--python", str(venv / "bin/python"), *packages],
                      stdin=subprocess.DEVNULL).returncode != 0:
        return False
    for url, name in files:
        target = folder / name
        if not target.is_file() and subprocess.run(["curl", "-fL", "--retry", "2", "-o", str(target) + ".part", url]).returncode == 0:
            os.replace(str(target) + ".part", target)
    return ready()


def voice_speak(text, voice, wav):
    """Text to a .wav in voice (a Kokoro voice, or "piper"). True if it worked."""
    part = Path(str(wav) + ".part")
    if voice == "piper":
        argv = [str(PIPER_DIR / "venv/bin/piper"), "-m", str(PIPER_DIR / f"{PIPER_VOICE}.onnx"), "-f", str(part)]
    else:
        argv = [str(KOKORO_DIR / "venv/bin/python"), "-I", "-c", KOKORO_SAY, *(str(KOKORO_DIR / f) for f in KOKORO_FILES),
                voice, "en-gb" if voice.startswith("b") else "en-us", str(part)]
    try:
        made = subprocess.run(argv, input=text.encode(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=90)
    except (OSError, subprocess.SubprocessError):
        part.unlink(missing_ok=True)
        return False
    if made.returncode != 0 or not part.is_file():
        part.unlink(missing_ok=True)
        return False
    os.replace(part, wav)
    return True


def voice_mp3(wav):
    """The .mp3 of a clip, for a Sonos room (made once). None if it can't."""
    out = wav.with_suffix(".mp3")
    if not out.is_file():
        if subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(wav), "-af", "apad=pad_dur=0.4", "-codec:a",
                           "libmp3lame", "-b:a", "160k", "-ar", "44100", str(out) + ".part.mp3"],
                          stdin=subprocess.DEVNULL, timeout=60).returncode != 0:
            return None
        os.replace(str(out) + ".part.mp3", out)
    return out


def deck_voice_text(song):
    title = re.split(r"\s+[\(\[]", song.get("title", ""))[0].strip()
    who = song.get("by") or "a guest"
    note = song.get("note", "").strip()
    words = [f"A request from {who}."]
    if note:
        words.append(note if note[-1] in ".!?" else note + ".")
    artist = song.get("artist", "").replace(" & ", " and ")
    words.append(f"Here's {title}" + (f", by {artist}." if artist else "."))
    return " ".join(words)


def deck_voice_clip(song, mp3=False, voice=None):
    """The spoken dedication for a requested song, in voice (made once per
    voice, kept by request id): the .wav, or the .mp3 for a Sonos room."""
    rid = str(song.get("rid", ""))
    if not re.fullmatch(r"[0-9a-f]{8}", rid) or not song.get("note"):
        return None
    voice = voice or deck_voice_name(deck_read())
    if not voice:
        return None
    VOICE_DIR.mkdir(parents=True, exist_ok=True)
    wav = VOICE_DIR / f"{rid}-{voice}.wav"
    if not wav.is_file() and not voice_speak(deck_voice_text(song), voice, wav):
        return None
    return voice_mp3(wav) if mp3 else wav


def deck_voice_made(song, deck):
    """Its dedication is ready to say where the Deck plays (no waiting)."""
    wav = VOICE_DIR / f"{song.get('rid', '')}-{deck_voice_name(deck)}.wav"
    return wav.is_file() and (not deck.get("where", {}).get("kind") == "sonos" or wav.with_suffix(".mp3").is_file())


def clip_seconds(wav):
    import wave
    with wave.open(str(wav)) as w:
        return w.getnframes() / float(w.getframerate() or 1)


def deck_moment(song, length):
    """What the stage shows while a dedication is read: who, what they said,
    for which song, and until when (kind "call" for a last call)."""
    if not song:
        return None
    return {"kind": song.get("kind", "dedication"), "rid": song.get("rid", ""), "by": song.get("by", ""), "photo": song.get("photo", ""), "note": song.get("note", ""),
            "title": song.get("title", ""), "artist": song.get("artist", ""), "thumb": song.get("thumb", ""),
            "start": time.time(), "until": time.time() + length}


def deck_room_clip(deck, room, mp3, length, track, at=0, song=None):
    """A Sonos room plays a clip (from the guest page's server), then goes
    back to its queue at track (from at seconds) and plays on. With song, the
    stage shows its dedication meanwhile."""
    url = (deck.get("guests") or {}).get("url")
    if not url:
        return False
    ip = room["ip"]
    deck_update(lambda d: d.update(voiceUntil=time.time() + length + 12))
    try:
        sonos_call(ip, "AVTransport", "SetAVTransportURI", {"InstanceID": 0, "CurrentURI": f"{url}/voice/{mp3.name}",
                                                            "CurrentURIMetaData": ""})
        sonos_call(ip, "AVTransport", "Play", {"InstanceID": 0, "Speed": 1})
        started = time.time()
        while time.time() - started < 6:    # it fetches the clip first
            state = (sonos_call(ip, "AVTransport", "GetTransportInfo", {"InstanceID": 0}) or {}).get("CurrentTransportState")
            if state == "PLAYING":
                break
            time.sleep(0.3)
        if song:
            deck_update(lambda d: d.update(speaking=deck_moment(song, length)))
        time.sleep(length + 0.6)
    finally:
        sonos_call(ip, "AVTransport", "SetAVTransportURI", {"InstanceID": 0, "CurrentURI": f"x-rincon-queue:{room['id']}#0",
                                                            "CurrentURIMetaData": ""})
        sonos_call(ip, "AVTransport", "Seek", {"InstanceID": 0, "Unit": "TRACK_NR", "Target": track})
        if at > 2:
            sonos_call(ip, "AVTransport", "Seek", {"InstanceID": 0, "Unit": "REL_TIME", "Target": hms(at)})
        if deck.get("crossfade"):
            sonos_call(ip, "AVTransport", "SetCrossfadeMode", {"InstanceID": 0, "CrossfadeMode": 1})
        sonos_call(ip, "AVTransport", "Play", {"InstanceID": 0, "Speed": 1})
        deck_update(lambda d: d.update(voiceUntil=0, speaking=None))
        deck_sonos_soon()
    return True


DECK_DUCK = STATE.parent / "deck-duck.json"


def deck_duck(song, start):
    """Clips can overlap (a voice sample during a dedication): the music's
    level from before the first dip is kept here, so dips never stack and the
    last clip out puts it back. Starting: that level. Ending: True if this was
    the last clip (and the file is gone)."""
    DECK_DUCK.parent.mkdir(parents=True, exist_ok=True)
    with open(str(DECK_DUCK) + ".lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        held = read_json(DECK_DUCK, {})
        held = held if isinstance(held, dict) and isinstance(held.get("level"), (int, float)) else {}
        if start:
            if held:
                # Still dipped from before (even from a clip that died): that's the real level.
                count = held.get("count", 0) + 1 if time.time() - held.get("at", 0) < 120 else 1
                held.update(count=count, at=time.time())
            else:
                level = deck_app_volume(song)
                if not level:
                    return None
                held = {"level": level, "count": 1, "at": time.time()}
            write_atomic(DECK_DUCK, json.dumps(held))
            return held["level"]
        if not held:
            return True
        held["count"] = held.get("count", 1) - 1
        if held["count"] > 0:
            write_atomic(DECK_DUCK, json.dumps(held))
            return False
        DECK_DUCK.unlink(missing_ok=True)
        return True


def deck_laptop_clip(song, wav, length, moment=False):
    """Play a clip on the laptop, the song's app dipping under it (with
    moment, the stage shows the song's dedication meanwhile)."""
    def ramp(start, end, seconds, steps=6):
        for i in range(1, steps + 1):
            deck_app_volume(song, round(start + (end - start) * i / steps, 3))
            time.sleep(seconds / steps)
    was = deck_duck(song, True) if song else None
    if was:
        now = deck_app_volume(song) or was
        if now > was * VOICE_DUCK + 0.01:
            ramp(now, was * VOICE_DUCK, 0.6)
    if moment:
        deck_update(lambda d: d.update(speaking=deck_moment(song, length)))
    try:
        subprocess.run(["pw-play", str(wav)], stdin=subprocess.DEVNULL, timeout=length + 15)
    finally:
        if moment:
            deck_update(lambda d: d.update(speaking=None))
        if was and deck_duck(song, False):     # the last clip out puts the music back
            ramp(was * VOICE_DUCK, was, 1.5)


def deck_say(uid, before=False):
    """Say the dedication for the song now playing (uid), once it's under way;
    before: for the song coming next in a Sonos room, as the one playing ends,
    so the room goes from the clip straight into it."""
    deck = deck_read()
    song = (deck["set"][0] if before and deck["set"] else deck.get("now")) or {}
    if song.get("uid") != uid or not deck.get("voice", True):
        return False
    room = deck_queue_room(deck)
    if before and not room:
        return False
    wav = deck_voice_clip(song, voice=deck_voice_name(deck))
    if not wav:
        return False
    length = clip_seconds(wav)
    if room:
        mp3 = voice_mp3(wav)
        track = int((sonos_call(room["ip"], "AVTransport", "GetPositionInfo", {"InstanceID": 0}) or {}).get("Track") or 0)
        pushed = deck.get("pushed") or []
        if song["uid"] in pushed:
            # Where the song itself sits in the room's queue: the room may already
            # have crossfaded on to it (one after "the track playing" was then the
            # song after, and the requested song was skipped).
            track = (deck.get("pushedFrom") or 1) + pushed.index(song["uid"])
        elif before:
            track += 1
        return bool(mp3 and track) and deck_room_clip(deck, room, mp3, length, track, song=song)
    time.sleep(2.5)             # let the song get going: the voice talks over its intro
    deck_laptop_clip(song, wav, length, moment=True)
    return True


def deck_announce(name, text, voice, moment=None):
    """The voice says text now, over whatever plays (laptop dipped, or a room
    cut in on and picked up where it was). name keeps the clip (it's made
    once); moment, the stage shows it meanwhile."""
    deck = deck_read()
    if voice not in [v[0] for v in voices_ready()]:
        return False
    VOICE_DIR.mkdir(parents=True, exist_ok=True)
    wav = VOICE_DIR / f"{name}-{voice}.wav"
    if not wav.is_file() and not voice_speak(text, voice, wav):
        return False
    length = clip_seconds(wav)
    room = deck_queue_room(deck) if deck.get("playing") else None
    if room:
        mp3 = voice_mp3(wav)
        position = sonos_call(room["ip"], "AVTransport", "GetPositionInfo", {"InstanceID": 0}) or {}
        try:
            h, m, sec = (int(x) for x in (position.get("RelTime") or "0:0:0").split(":"))
        except ValueError:
            h = m = sec = 0
        return bool(mp3) and deck_room_clip(deck, room, mp3, length, int(position.get("Track") or 1), h * 3600 + m * 60 + sec,
                                            song=moment)
    if moment:
        deck_update(lambda d: d.update(speaking=deck_moment(moment, length)))
    try:
        deck_laptop_clip(deck.get("now") if deck.get("playing") else None, wav, length)
    finally:
        if moment:
            deck_update(lambda d: d.update(speaking=None))
    return True


def deck_voice_sample(voice):
    """A voice says hello and a made-up dedication, wherever the Deck plays."""
    name = next((v[1] for v in VOICES if v[0] == voice), "")
    return deck_announce("sample", VOICE_SAMPLE.format(name=name), voice)


def deck_last_call_say(minutes):
    """Last call, out loud: how long's left (or that requests are closed)."""
    deck = deck_read()
    if not deck.get("voice", True) or not voice_ready():
        return False
    if minutes:
        text = (f"Last call for requests! You've got {minutes} minutes to send in your songs. "
                "Scan the code on the screen, and get your dedications in.")
        title = f"{minutes} minutes left to ask"
    else:
        text = "That's it for requests tonight. Thank you for all your songs, and keep dancing!"
        title = "Requests are closed"
    moment = {"kind": "call", "by": "", "note": text, "title": title, "rid": ""}
    return deck_announce(f"call{minutes}", text, deck_voice_name(deck), moment)


def deck_voice_due(deck):
    """The song just started has a dedication not said yet."""
    song = deck.get("now") or {}
    return bool(deck.get("voice", True) and song.get("note") and song.get("rid")
                and song["rid"] not in (deck.get("spoken") or []) and voice_ready())


HANDOFF_FLOOR = 0.35           # how far a song fades before the next is started (of its level)
HANDOFF_LEAD = 2.5           # seconds before the end the next song is started (it takes a moment to load)


def deck_handoff(song, left):
    """Fade the playing song down over what's left of it, until a couple of
    seconds before the end, when the next one is started and the two overlap
    a little. Returns the volume to put back afterwards, or None when it
    couldn't fade."""
    was = deck_app_volume(song)
    if not was:
        return None
    deck_fade_mark(song, was)
    # Down to about a third, evenly, not to nothing: the next song takes a
    # second or two to load once it's asked for, and a song faded right out
    # before that left four or five seconds of silence between two songs.
    # This way the old one is still heard until the new one starts.
    steps = 10
    for i in range(1, steps + 1):
        deck_app_volume(song, round(was * (1 - (1 - HANDOFF_FLOOR) * i / steps), 3))
        time.sleep(max(0.15, (left - HANDOFF_LEAD) / steps))
    return was


SOFT_SKIP_OUT = 1.6          # seconds Next takes to bring the song down
SOFT_SKIP_IN = 1.2           # and to bring the next one up, in the same app


def deck_soft_ok(deck):
    """The playing song can fade: on the laptop, in an app whose volume
    Baseline reaches, with no voice clip dipping it."""
    song = deck.get("now") or {}
    return bool(song) and not deck_queue_room(deck) and song.get("service") in {"applemusic", "ytmusic"} \
        and not DECK_DUCK.exists()


def deck_ramp(song, start, end, seconds, steps=8, curve=1.0):
    for i in range(1, steps + 1):
        share = (i / steps) ** curve
        deck_app_volume(song, round(max(0.05 * max(start, end), start + (end - start) * share), 3))
        time.sleep(seconds / steps)


def deck_soft(deck, change, rise=True):
    """Change what plays, gently, on the laptop: the song fades down over a
    second or two, then change runs (Next, Back, another song, Pause), and
    with rise a song in the same app starts low and comes up (another app
    starts at its own level). A Sonos room, Beatport (no volume Baseline can
    reach), a voice clip speaking or a paused Deck: straight away."""
    song = deck.get("now") or {}
    lock = open(DECK.with_name("deck-skip.lock"), "a")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        # Pressed again mid-fade: straight away (the first press puts the volume back).
        lock.close()
        deck_update(change)
        return
    was = deck_app_volume(song) if deck.get("playing") and deck.get("softSkip", True) and deck_soft_ok(deck) else None
    if not was:
        lock.close()
        deck_update(change)
        return
    deck_fade_mark(song, was)
    try:
        deck_ramp(song, was, 0, SOFT_SKIP_OUT, curve=0.5)
        deck_update(change)
        after = deck_read()
        if rise and after.get("playing") and (after.get("now") or {}).get("service") == song["service"]:
            time.sleep(0.15)                     # let it begin before it rises
            deck_ramp(song, 0.05 * was, was, SOFT_SKIP_IN, curve=1.5)
    finally:
        deck_app_volume(song, was)
        deck_fade_mark(None)
        lock.close()


def deck_soft_next(deck):
    deck_soft(deck, lambda d: deck_start(d))


def deck_soft_resume(deck, resume):
    """Play after Pause: the song comes back up from quiet."""
    song = deck.get("now") or {}
    was = deck_app_volume(song) if deck.get("paused") and deck.get("softSkip", True) and deck_soft_ok(deck) else None
    if not was:
        deck_update(resume)
        return
    deck_fade_mark(song, was)
    try:
        deck_app_volume(song, round(0.05 * was, 3))
        deck_update(resume)
        time.sleep(0.15)
        deck_ramp(song, 0.05 * was, was, SOFT_SKIP_IN, curve=1.5)
    finally:
        deck_app_volume(song, was)
        deck_fade_mark(None)


DECK_WARM = STATE.parent / "deck-warm"
DECK_WARM_EVERY = 600         # seconds between tries


def deck_warm_soon(deck):
    """The Deck is open with Apple Music songs to come and nothing playing:
    have the Apple Music window ready in the background, so the first song
    starts at once (at most every ten minutes; never over a Sonos room)."""
    if deck.get("playing") or deck_where_room(deck):
        return
    coming = ([deck["now"]] if deck.get("now") else []) + deck["set"][:1]
    if not any(s.get("service") == "applemusic" for s in coming):
        return
    try:
        if time.time() - DECK_WARM.stat().st_mtime < DECK_WARM_EVERY:
            return
    except OSError:
        pass
    DECK_WARM.parent.mkdir(parents=True, exist_ok=True)
    DECK_WARM.touch()
    subprocess.Popen([str(REPO / "bin/afterlight"), "deck", "warm"], stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


DECK_FADE = STATE.parent / "deck-fade.json"
DECK_FADE_STALE = 20         # seconds: no fade runs longer, so one older was cut off


def deck_fade_mark(song, level=None):
    """A fade is starting (the app's real level, to put back) or is over (None)."""
    if song is None:
        DECK_FADE.unlink(missing_ok=True)
        return
    DECK_FADE.parent.mkdir(parents=True, exist_ok=True)
    write_atomic(DECK_FADE, json.dumps({"service": song.get("service"), "level": level, "at": time.time()}))


def deck_fade_heal():
    """A fade or voice dip that was cut off (a restart, a crash) left the
    music quiet: put its real level back."""
    for path, stale in ((DECK_FADE, DECK_FADE_STALE), (DECK_DUCK, 120)):
        held = read_json(path, {})
        if not path.exists():
            continue
        if not isinstance(held, dict) or not isinstance(held.get("level"), (int, float)):
            path.unlink(missing_ok=True)
            continue
        if time.time() - held.get("at", 0) < stale:
            continue
        service = held.get("service") or (deck_read().get("now") or {}).get("service") or "applemusic"
        if deck_app_volume({"service": service}, held["level"]) is not None:
            path.unlink(missing_ok=True)


DECK_STALL = {}               # the watcher's view of a song that stopped moving
DECK_STALL_TRY = 10           # seconds of silence before it tries to get the song going again
DECK_STALL_GIVE_UP = 30       # and before it stops and says so


def deck_stalled(deck, status, last):
    """The song stopped moving while the Deck says it's playing: the app's
    window went, it lost the network, or it was signed out. After a few
    seconds it's started again where it was (reopening its window); if that
    doesn't take, the Deck stops and says why, on the Deck and the stage.
    Paused in its own app: the Deck steps back (paused). None: all's well;
    else what to return from the tick."""
    song = deck["now"]
    if song.get("service") not in {"applemusic", "ytmusic"}:
        return None
    t, length = status.get("time", 0) or 0, status.get("length", 0) or 0
    gone = not status.get("reach", True)
    frozen = status.get("playing") and abs(t - (last.get("time", 0) or 0)) < 0.3 and (not length or t < length - 3)
    held_pause = status.get("reach", True) and not status.get("playing") and t > 2 and (not length or t < length - 3)
    if not (gone or frozen or held_pause):
        DECK_STALL.clear()
        return None
    key = (song["uid"], (deck.get("expect") or {}).get("since"), "pause" if held_pause else "stall")
    now = time.time()
    if DECK_STALL.get("key") != key:
        DECK_STALL.clear()
        DECK_STALL.update(key=key, since=now, at=t or (last.get("time", 0) or 0), tried=False)
        return status
    held = now - DECK_STALL["since"]
    started = (deck.get("expect") or {}).get("since")
    same = lambda d: d.get("playing") and (d.get("now") or {}).get("uid") == song["uid"] \
        and (d.get("expect") or {}).get("since") == started
    if held_pause:
        if held >= DECK_STALL_TRY:
            # Paused in the app itself: the Deck follows (Play carries on).
            deck_update(lambda d: d.update(playing=False, paused=True) if same(d) else None)
            DECK_STALL.clear()
            return False
        return status
    if held >= DECK_STALL_TRY and not DECK_STALL["tried"]:
        DECK_STALL["tried"] = True
        if deck_play_laptop(song, start_at=DECK_STALL["at"]) is not False:
            deck_update(lambda d: d.update(expect={"uid": song["uid"], "since": started}) if same(d) else None)
        return status
    if held >= DECK_STALL_GIVE_UP:
        app = {"applemusic": "Apple Music", "ytmusic": "YouTube Music"}[song["service"]]
        why = (f"{app} isn't open" if gone else f"{app} stopped moving, maybe the network")
        deck_update(lambda d: d.update(playing=False, paused=True, silent={"at": int(now), "title": song["title"],
                                                                         "why": why}) if same(d) else None)
        toast("The music stopped", f"{why}. Press Play to try again", glyph="󰝛")
        DECK_STALL.clear()
        return False
    return status


DECK_OUT = {}                 # what the laptop played through, last look


def deck_unplugged(deck):
    """Headphones came out while the Deck plays on the laptop: pause softly,
    rather than the song carrying on out loud from the speaker."""
    if deck_where_room(deck):
        DECK_OUT.clear()
        return False
    out = deck_laptop_out() or {}
    kind, before = out.get("kind"), DECK_OUT.get("kind")
    DECK_OUT["kind"] = kind
    if before in {"headphones", "bluetooth"} and kind and kind not in {"headphones", "bluetooth"}:
        deck_soft(deck, deck_pause, rise=False)
        toast("Headphones out: paused", "Press Play to carry on through the speaker", glyph="󰟎")
        return True
    return False


def deck_battery():
    """The laptop's battery: {level, charging}, or None without one."""
    for bat in sorted(Path("/sys/class/power_supply").glob("*")):
        try:
            if (bat / "type").read_text().strip() != "Battery" or (bat / "present").read_text().strip() == "0":
                continue
            level = int((bat / "capacity").read_text().strip())
            state = (bat / "status").read_text().strip()
        except (OSError, ValueError):
            continue
        plugged = any((p / "online").read_text().strip() == "1"
                      for p in Path("/sys/class/power_supply").glob("*")
                      if (p / "online").exists() and (p / "type").exists() and (p / "type").read_text().strip() == "Mains")
        return {"level": level, "charging": state in {"Charging", "Full"} or plugged}
    return None


def deck_battery_watch(deck):
    """On battery while the Deck plays or guests can ask: say so at 20% and
    again at 10%."""
    if not (deck.get("playing") or deck.get("guests")):
        return
    bat = deck_battery()
    if not bat:
        return
    warned = deck.get("batteryWarned") or 0
    if bat["charging"]:
        if warned:
            deck_update(lambda d: d.update(batteryWarned=0))
        return
    for mark in (10, 20):
        if bat["level"] <= mark and (not warned or warned > mark):
            deck_update(lambda d: d.update(batteryWarned=mark))
            toast(f"Battery at {bat['level']}%", "Plug the laptop in, or the music stops when it runs out", glyph="󰂃")
            return


DECK_AUTODJ_STUCK = 600         # a fill still "busy" after this long died: don't wait on it


def deck_autodj_due(deck):
    """Auto-DJ: with three songs or fewer left, the agent adds more that fit
    (at most every three minutes, and never while a fill is still at work: a
    slow agent's two fills would add the same songs twice)."""
    busy = (deck.get("autodjBusy") or {}).get("at") or 0
    return bool(deck.get("autodj") and deck.get("playing") and len(deck["set"]) <= 3
                and time.time() - (deck.get("autodjAt") or 0) > 180 and time.time() - busy > DECK_AUTODJ_STUCK)


def deck_command(settings, args):
    action = args[0] if args else "state"
    if action == "state":
        deck = deck_read()
        deck["rooms"] = [{"id": r["id"], "name": r["name"]} for r in sonos_rooms()]
        stack = read_list(DECK_UNDO)
        deck["undo"] = len(stack) if isinstance(stack, list) else 0
        deck_guests_heal(deck)
        deck["people"] = deck_people(deck) if deck.get("guests") or deck.get("requests") else []
        room = deck_where_room(deck)
        if room:
            level = (sonos_call(room["ip"], "GroupRenderingControl", "GetGroupVolume", {"InstanceID": 0}, timeout=1.5) or {}).get("CurrentVolume")
            deck["roomVolume"] = int(level) if str(level or "").isdigit() else None
        else:
            deck["laptopOut"] = deck_laptop_out()
        deck["battery"] = deck_battery()
        deck["agents"] = agents_state()
        deck_warm_soon(deck)
        deck["accounts"] = {k: v for k, v in accounts_cached().items() if k in ACCOUNT_APPS}
        accounts_soon()
        deck["voiceReady"] = voice_ready()
        deck["voiceName"] = deck_voice_name(deck)
        if deck.get("recapAt") and time.time() - deck["recapAt"] < RECAP_MINUTES * 60:
            deck["recap"] = deck_recap(deck)
        deck["voices"] = [{"key": k, "name": n, "about": a} for k, n, a in voices_ready()]
        shown = deck_with_details(deck)
        shown["mixPlan"] = deck_mix_preview(shown)
        shown["mixShapes"] = mix_shapes()
        shown["mixReady"] = deck_mix_ready(shown)
        shown["health"] = deck_health(shown)
        # Where the song playing is set to mix out (seconds), for the waveform; None near the end.
        shown["mixAt"] = mix_points(deck_details_read().get(deck_song_key(shown["now"]), {}),
                                    shown["now"].get("uid", ""))["out"] if shown.get("now") else None
        print(json.dumps(shown))
        sys.stdout.flush()
        deck_details_soon(deck)
        if deck["playing"]:
            deck_watch()        # the watcher went away (a restart, a crash): it follows the music again
    elif action == "add" and len(args) >= 3 and args[1] in DECK_SERVICES:
        try:
            item = json.loads(args[2])
        except ValueError:
            sys.exit("Bad song.")
        songs = deck_expand(args[1], item)
        at = -1      # the end
        if "--next" in args or "--play" in args:
            at = 0
        if "--at" in args and args.index("--at") + 1 < len(args) and args[args.index("--at") + 1].isdigit():
            at = int(args[args.index("--at") + 1])
        def add(d):
            known = {(s["service"], s.get("id"), s.get("video")) for s in d["set"]}
            fresh = [s for s in songs if (s["service"], s.get("id"), s.get("video")) not in known]
            if "--scatter" in args:
                # Somewhere: each song at a random spot after the next one, so
                # an album or playlist mixes into the set.
                for song in fresh:
                    d["set"].insert(random.randint(min(1, len(d["set"])), len(d["set"])), song)
                return fresh
            key = lambda s: (s["service"], s.get("id"), s.get("video"))
            if at >= 0:
                # Next, at a spot, or to play: a song already queued moves
                # there too (it isn't added twice, nor left where it was).
                queued = {key(s): s for s in d["set"]}
                moving = [queued.get(key(s)) or s for s in songs]
                d["set"] = [s for s in d["set"] if s not in moving]
                where = min(at, len(d["set"]))
                d["set"][where:where] = moving
                if "--play" in args and moving:
                    deck_start(d, moving[0])
                return {"fresh": fresh, "moved": len(moving) - len(fresh)}
            d["set"].extend(fresh)
            return {"fresh": fresh, "moved": 0}
        done = deck_edit(add)
        fresh = done["fresh"] if isinstance(done, dict) else done
        if fresh and "--play" not in args:
            toast("Added to the Deck", fresh[0]["title"] + (f" and {len(fresh) - 1} more" if len(fresh) > 1 else ""),
                  glyph="󰐒")
        elif songs and isinstance(done, dict) and "--play" not in args:
            toast("Already in the set", songs[0]["title"] + ((" moves up next" if at == 0 else " moves there") if done["moved"] else ""), glyph="󰐒")
        if "--play" not in args:
            deck_after_edit()
    elif action == "move" and len(args) == 3 and args[2].lstrip("-").isdigit():
        def move(d):
            song = next((s for s in d["set"] if s["uid"] == args[1]), None)
            if song is None:
                song = next((s for s in d["played"] if s["uid"] == args[1]), None)
                if song is None:
                    return
                d["played"] = [s for s in d["played"] if s["uid"] != args[1]]
            d["set"] = [s for s in d["set"] if s["uid"] != args[1]]
            d["set"].insert(max(0, min(len(d["set"]), int(args[2]))), song)
        deck_edit(move)
        deck_after_edit()
    elif action == "remove" and len(args) >= 2:
        gone = set(args[1:])
        deck_edit(lambda d: d.update(set=[s for s in d["set"] if s["uid"] not in gone],
                                     pinned=[u for u in d["pinned"] if u not in gone]))
        deck_after_edit()
    elif action == "place" and len(args) >= 3 and args[1] in {"now", "next", "end"}:
        deck_edit(lambda d: deck_place(d, args[1], args[2:]))
        deck_after_edit()
    elif action == "chapter" and len(args) >= 2:
        deck_edit(lambda d: deck_chapter(d, args[1], clean_text(" ".join(args[2:]), 40)))
    elif action == "move-chapter" and len(args) == 3 and args[2].isdigit():
        deck_edit(lambda d: deck_move_chapter(d, args[1], int(args[2])))
        deck_after_edit()
    elif action == "undo":
        if deck_undo():
            deck_after_edit()
    elif action == "details":
        deck_details_fill()
    elif action == "save" and len(args) >= 2:
        part = next((a[2:] for a in args if a in {"--played", "--all", "--next"}), "next")
        name = " ".join(a for a in args[1:] if a not in {"--played", "--all", "--next"})
        if deck_save_set(name, part):
            toast("Set saved", name[:60], glyph="󰆓")
    elif action == "sets":
        print(json.dumps(deck_set_list()))
    elif action == "load" and len(args) >= 2:
        replace = "--replace" in args
        if deck_load_set(" ".join(a for a in args[1:] if a != "--replace"), replace):
            deck_after_edit()
    elif action == "forget" and len(args) >= 2:
        name = " ".join(args[1:]).lower()
        write_atomic(DECK_SETS, json.dumps([x for x in deck_sets() if x["name"].lower() != name]))
    elif action == "shape" and len(args) == 2:
        if deck_edit(lambda d: deck_shape(d, args[1])):
            deck_after_edit()
        if args[1] in DIRECTIONS:           # and Auto-DJ, if it's on, carries on that way
            deck_update(lambda d: d.update(direction=args[1]) if d.get("autodj") else None)
    elif action == "guests" and len(args) == 2 and args[1] in {"on", "off"}:
        if args[1] == "on":
            print(deck_guests_on())
        else:
            deck_guests_off()
    elif action == "guests" and len(args) == 3 and args[1] == "drop" and re.fullmatch(r"[A-Za-z0-9_-]{12}", args[2]):
        deck_guest_drop(args[2])
    elif action == "recap" and args[1:] in ([], ["off"]):
        deck_update(lambda d: d.update(recapAt=0 if args[1:] else time.time()))
    elif action == "ready" and len(args) == 1:
        for item in deck_ready():
            print({True: "ok  ", False: "FIX ", None: "--  "}[item["ok"]] + item["text"])
    elif action == "guests" and args[1:] == ["forget"]:
        DECK_GUESTS_PEOPLE.unlink(missing_ok=True)
        DECK_GUESTS_ASKS.unlink(missing_ok=True)
        shutil.rmtree(DECK_GUESTS_PHOTOS, ignore_errors=True)
        shutil.rmtree(VOICE_DIR, ignore_errors=True)
        deck_update(lambda d: d.update(requests=[]))
        print("forgot every guest, their photos, waiting requests and spoken dedications")
    elif action == "guests" and len(args) == 3 and args[1] == "serve" and re.fullmatch(r"[A-Za-z0-9_-]{8,40}", args[2]):
        deck_guests_serve(args[2])
    elif action == "request" and len(args) >= 2 and args[1] == "settle":
        # A guest's request just came in: look up its details, then (Mix in by
        # itself) put it where it fits.
        with open(STATE.parent / "deck-settle.lock", "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            rids = set(args[2:])
            for _ in range(20):                      # another lookup may be running: wait for it (2 minutes at most)
                deck_details_fill()
                details = deck_details_read()
                waiting = [r for r in deck_read().get("requests") or [] if r.get("rid") in rids]
                if not any(not details.get(deck_song_key(r), {}).get("bpm") and not details.get(deck_song_key(r), {}).get("web")
                           for r in waiting):
                    break
                time.sleep(6)
        if any([deck_request_take(rid, "mix") for rid in args[2:] if re.fullmatch(r"[0-9a-f]{8}", rid)]):
            deck_after_edit()
    elif action == "request" and len(args) >= 3 and args[1] in {"take", "drop"}:
        if args[1] == "take":
            if deck_request_take(args[2], "next" if "--next" in args else "mix" if "--mix" in args else "end"):
                deck_after_edit()
        else:
            deck_update(lambda d: d.update(requests=[r for r in d.get("requests") or [] if r.get("rid") != args[2]]))
    elif action == "requests" and args[1:] == ["clear"]:
        deck_update(lambda d: d.update(requests=[]))
    elif action == "requests" and len(args) == 3 and args[1] == "lastcall" and (args[2] == "off" or args[2].isdigit()):
        closes = 0 if args[2] == "off" else int(time.time()) + max(0, min(240, int(args[2]))) * 60
        deck_update(lambda d: d.update(lastCall=closes))
        if closes:
            toast("Last call", "Requests close at " + time.strftime("%H:%M", time.localtime(closes)), glyph="󰄜")
        if args[2] not in ("off", "0"):
            subprocess.Popen([str(REPO / "bin/afterlight"), "deck", "voice", "call", args[2]], stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        elif args[2] == "0":
            deck_closing(deck_read())       # closed now: thank you, and the recap
    elif action == "requests" and len(args) == 3 and args[1] == "auto" and args[2] in {"on", "off"}:
        deck_update(lambda d: d.update(requestsAuto=args[2] == "on"))
    elif action == "volume" and len(args) == 2 and re.fullmatch(r"[+-]?\d{1,3}", args[1]):
        # The room the Deck plays in (not Baseline's Sonos card, which may be another).
        room = deck_where_room(deck_read())
        if not room:
            deck_laptop_volume(args[1])       # on the laptop: its speaker or headphones
            return
        if args[1][0] in "+-":
            sonos_call(room["ip"], "GroupRenderingControl", "SetRelativeGroupVolume", {"InstanceID": 0, "Adjustment": int(args[1])})
        else:
            sonos_call(room["ip"], "GroupRenderingControl", "SetGroupVolume",
                       {"InstanceID": 0, "DesiredVolume": max(0, min(100, int(args[1])))})
    elif action == "mic" and len(args) == 2 and args[1] in {"on", "off"}:
        deck_update(lambda d: d.update(micViz=args[1] == "on"))
    elif action == "voice" and len(args) == 2 and args[1] in {"on", "off"}:
        deck_update(lambda d: d.update(voice=args[1] == "on"))
    elif action == "voice" and len(args) == 3 and args[1] == "make":
        deck = deck_read()
        song = next((s for s in [deck.get("now") or {}] + deck["set"] if s.get("rid") == args[2]), None)
        print(deck_voice_clip(song, mp3=bool(deck_where_room(deck))) if song else "")
    elif action == "voice" and len(args) == 3 and args[1] == "use" and args[2] in [v[0] for v in VOICES]:
        deck_update(lambda d: d.update(voiceName=args[2]))
        subprocess.Popen([str(REPO / "bin/afterlight"), "deck", "voice", "sample", args[2]], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    elif action == "voice" and len(args) == 3 and args[1] == "call" and args[2].isdigit():
        print("said" if deck_last_call_say(min(240, int(args[2]))) else "the voice is off or not installed")
    elif action == "voice" and len(args) == 3 and args[1] == "sample" and args[2] in [v[0] for v in VOICES]:
        print("said" if deck_voice_sample(args[2]) else "that voice isn't installed")
    elif action == "say" and len(args) in (2, 3) and args[2:] in ([], ["--before"]):
        print("said" if deck_say(args[1], before=args[2:] == ["--before"]) else "nothing to say")
    elif action == "lock" and len(args) == 2 and args[1] in {"on", "off"}:
        deck_update(lambda d: d.update(lock=args[1] == "on"))
    elif action == "autodj" and len(args) == 2 and args[1] in {"on", "off"}:
        deck_update(lambda d: d.update(autodj=args[1] == "on", autodjAt=0,
                                       **({} if args[1] == "on" else {"direction": "", "toward": None, "autodjBusy": None})))
        if args[1] == "on":
            deck_watch()
    elif action == "autodj" and len(args) == 3 and args[1] == "direction" and (args[2] in DIRECTIONS or args[2] == "none"):
        # Which way Auto-DJ takes the night, without reordering the set (Shape does both).
        deck_update(lambda d: d.update(direction="" if args[2] == "none" else args[2]))
    elif action == "autodj" and len(args) == 3 and args[1] == "tidy" and args[2] in {"on", "off"}:
        deck_update(lambda d: d.update(autoTidy=args[2] == "on", **({} if args[2] == "on" else {"autodjSettle": None})))
    elif action == "autodj" and len(args) >= 3 and args[1] == "toward":
        deck_toward(settings, " ".join(args[2:]))
    elif action == "autodj" and len(args) == 4 and args[1] == "from" and args[2] in DECK_SERVICES:
        # Auto-DJ from a song you picked: it goes next, songs that grow from it
        # follow, and Auto-DJ carries the night on from there.
        seed = deck_seed(args[2], args[3])
        deck_update(lambda d: d.update(autodj=True, autodjAt=time.time()))
        deck_fill({**settings, "music": {**(settings.get("music") or {}), "service": args[2]}}, count=6, seed=seed)
        deck_watch()
    elif action == "export" and len(args) >= 3 and args[1] in DECK_SERVICES:
        flags = {"--played", "--all", "--saved", "--tonight"}
        name = " ".join(a for a in args[2:] if a not in flags).strip()[:100]
        deck = deck_read()
        now = [deck["now"]] if deck.get("now") else []
        if "--tonight" in args:
            songs = deck_tonight(deck)
        elif "--saved" in args:
            songs = next((x["songs"] for x in deck_sets() if x["name"].lower() == name.lower()), [])
        else:
            songs = deck["played"] + now if "--played" in args else deck["played"] + now + deck["set"] if "--all" in args else now + deck["set"]
        names = {"applemusic": "Apple Music", "ytmusic": "YouTube Music", "beatport": "Beatport"}
        if not name or not songs:
            sys.exit("Nothing to export.")
        toast(f"Finding the songs on {names[args[1]]}…", name, glyph="󰆓")
        result = deck_export(args[1], name, songs)
        print(json.dumps(result))
        if result["ok"]:
            toast(f"Saved to {names[args[1]]}: {name}",
                  f"{result['found']} songs" + (f"; {len(result['missing'])} aren't on {names[args[1]]}" if result["missing"] else ""),
                  glyph="󰆓")
        else:
            toast(f"Couldn't save to {names[args[1]]}", result.get("error") or "None of the songs were found there", glyph="󰀦")
    elif action == "mixes" and len(args) == 2 and args[1] in {"on", "off"}:
        deck_update(lambda d: d.update(mixes=args[1] == "on"))
    elif action == "mixes" and args[1:] == ["go"]:
        deck_mix_run()
    elif action == "mixes" and args[1:] == ["now"]:
        # Mix now: into the next song at the next phrase, rather than near the end.
        mixing = {}
        def start(d):
            if not deck_mix_ready(d):
                return False
            mixing.update({"from": d["now"]["uid"], "to": d["set"][0]["uid"], "at": time.time(), "stage": "cueing", "soon": True})
            d["mixNow"] = dict(mixing)
            return True
        if not deck_update(start):
            sys.exit("Nothing to mix now: it needs a Beatport song playing and another next.")
        subprocess.Popen([str(REPO / "bin/afterlight"), "deck", "mixes", "go"], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        print("Mixing into", deck_read()["set"][0]["title"], "at the next phrase.")
    elif action == "mixes" and len(args) >= 3:
        if not deck_update(lambda d: deck_mix_set(d, args[1:])):
            sys.exit("deck mixes style <" + "|".join(MIX_STYLES) + "|auto> · bars <0|8|16|32> · view <overlap|stacked|split> · pick <uid> <style|auto>")
    elif action == "crossfade" and len(args) == 2 and args[1] in {"on", "off"}:
        deck_update(lambda d: deck_crossfade(d, args[1] == "on"))
    elif action == "sleep" and len(args) == 2:
        deck_update(lambda d: deck_sleep(d, args[1]))
    elif action == "learn" and len(args) == 3:
        if not deck_learn(args[1], args[2]):
            sys.exit("Nothing kept.")
    elif action == "pin" and len(args) == 2:
        deck_update(lambda d: d.update(pinned=[u for u in d["pinned"] if u != args[1]] if args[1] in d["pinned"]
                                       else d["pinned"] + [args[1]]))
    elif action == "shuffle":
        def shuffle(d):
            slots = [i for i, s in enumerate(d["set"]) if s["uid"] not in d["pinned"]]
            songs = [d["set"][i] for i in slots]
            random.shuffle(songs)
            for i, song in zip(slots, songs):
                d["set"][i] = song
            deck_rechapter(d, arc=False)
        deck_edit(shuffle)
        deck_after_edit()
    elif action == "clear":
        deck_edit(lambda d: d.update(set=[], pinned=[], setGen=d.get("setGen", 0) + 1))
        deck_after_edit()
    elif action == "play":
        uid = args[1] if len(args) > 1 else ""
        def play(d):
            if not uid and d.get("now") and not d["playing"]:
                d["playing"] = True        # carry on with what was playing
                d["paused"] = False
                d["silent"] = None
                deck_resume(d)
                return True
            song = next((s for s in d["set"] + d["played"] if s["uid"] == uid), None) if uid else None
            if song is not None:
                d["played"] = [s for s in d["played"] if s["uid"] != uid]
            return deck_start(d, song)
        deck = deck_read()
        if not uid and deck.get("now") and not deck["playing"]:
            deck_soft_resume(deck, play)
        else:
            deck_soft(deck, play)
    elif action == "pause":
        deck_soft(deck_read(), deck_pause, rise=False)
    elif action == "next":
        deck = deck_read()
        if deck.get("now") and deck["playing"]:
            at = (deck_status(deck) or {}).get("time") or 0
            if 3 < at < DECK_SKIP_SECONDS:      # skipped straight away: Auto-DJ hears "not that"
                gone = {k: deck["now"].get(k, "") for k in ("title", "artist")}
                deck_update(lambda d: d.update(skipped=((d.get("skipped") or []) + [gone])[-20:]))
        deck_soft_next(deck)
    elif action == "warm":
        # The Apple Music window, open and ready in the background.
        reply = am_bridge({"action": "now"}, timeout=4)
        if not reply or reply.get("error") == "no Apple Music tab":
            am_open_quietly()
    elif action == "soft-skip" and len(args) == 2 and args[1] in {"on", "off"}:
        deck_update(lambda d: d.update(softSkip=args[1] == "on"))
    elif action == "previous":
        deck_soft(deck_read(), deck_previous)
    elif action == "where" and len(args) == 2:
        if args[1].startswith("bt:"):
            bt_use(args[1][3:], settings)
        else:
            if args[1] == "laptop":
                audio_off_bluetooth()
            deck_where(args[1], settings)
    elif action == "accounts":
        print(json.dumps(accounts_check(sign_in="--check" in args) or {}))
    elif action == "signin" and len(args) == 2 and args[1] in ACCOUNT_APPS:
        account_show(args[1])
    elif action == "reset":
        deck_reset()
    elif action == "heal":
        deck_heal()
    elif action == "out" and len(args) == 2:
        audio_use(args[1])
    elif action == "mixes" and len(args) == 5 and args[1] == "point":
        deck_mix_points_set(args[2], args[3], args[4])
    elif action == "prepare" and len(args) == 2:
        print(json.dumps(deck_mix_editor(args[1])))
    elif action == "cue" and len(args) == 3 and re.fullmatch(r"\d{1,4}(\.\d+)?", args[2]):
        cue_play(args[1], args[2])
    elif action == "cue" and args[1:] == ["stop"]:
        cue_stop()
    elif action == "cue" and len(args) == 3 and args[1] == "out":
        deck_update(lambda d: d.update(cueOut=args[2]))
    elif action == "rate-mix" and len(args) == 3:
        deck_rate_mix(args[1], args[2])
    elif action == "tracklist":
        print(deck_tracklist(deck_read(), copy_it="--copy" in args))
    elif action == "bt" and args[1:] == ["scan"]:
        print(json.dumps(bt_scan()))
    elif action == "bt" and len(args) == 3 and args[1] in {"pair", "forget"} and BT_MAC.fullmatch(args[2]):
        (bt_pair if args[1] == "pair" else bt_forget)(args[2], settings)
    elif action == "rooms":
        print(json.dumps(deck_rooms()))
    elif action == "mine" and len(args) == 2 and args[1] in DECK_SERVICES:
        print(json.dumps(deck_mine(args[1])))
    elif action == "search" and len(args) >= 3 and args[1] in DECK_SERVICES:
        print(json.dumps(deck_search(args[1], " ".join(args[2:]))))
    elif action == "grab":
        # The song you're hearing goes in the set (next with --next).
        song, inside = deck_playing_song(settings)
        if inside:
            toast("It's already on the Deck", song["title"], glyph="󰐒")
        elif not song:
            toast("Couldn't find what's playing", "Nothing playing, or it isn't on your music service", glyph="󰀦")
        else:
            deck_put_one(song, "--next" in args)
    elif action == "find-add" and len(args) >= 2:
        # A song by name, the best match on your music service, into the set.
        words = " ".join(a for a in args[1:] if a != "--next").strip()[:200]
        service = (settings.get("music") or {}).get("service", "ytmusic")
        song = deck_find_song(service, words)
        if not song:
            toast("Couldn't find that song", words, glyph="󰀦")
            return
        deck_put_one(song, "--next" in args)
    elif action == "build-from-playing":
        # A set grown from the song you're hearing.
        minutes = int(args[1]) if len(args) > 1 and args[1].isdigit() else 60
        song, in_deck = deck_playing_song(settings)
        if not song:
            toast("Couldn't find what's playing", "Play a song first, then ask again", glyph="󰀦")
            return
        if in_deck:
            # The Deck's own song, playing now: the set grows from it, without it again.
            words = f"{song['title']} by {song['artist']}".replace("»", "")[:120]
            settings = {**settings, "music": {**(settings.get("music") or {}), "service": song["service"]}}
            deck_build(settings, minutes, f"music that carries on from «{words}», playing now (don't list it): "
                                          "its sound, era, tempo and key", replace=not deck_read()["set"])
            return
        seed = {k: v for k, v in song.items() if k not in {"from", "why", "chapter"}}
        seed["uid"] = os.urandom(4).hex()
        settings = {**settings, "music": {**(settings.get("music") or {}), "service": seed["service"]}}
        deck_build(settings, minutes, "", seed=seed, replace=not deck_read()["set"])
    elif action == "sonos-sync":
        deck_sonos_sync()
    elif action == "stream" and len(args) == 1:
        deck_stream_serve()
    elif action == "room-switch" and len(args) == 4 and args[1] in {"live", "queue", "unmute"} \
            and re.fullmatch(r"\d+(\.\d+)?", args[3]):
        deck_room_switch(args[1], args[2], float(args[3]))
    elif action == "agents" and len(args) == 1:
        print(json.dumps(agents_state()))
    elif action == "agents" and len(args) == 4 and args[1] == "use":
        agents_set(args[2], args[3])
    elif action == "agents" and len(args) >= 4 and args[1] == "ask" and args[2] in AGENT_TIERS:
        # A question straight to a tier's agent (deck agents ask <tier> <words>): for trying them out.
        print(json.dumps(agent_ask(" ".join(args[3:]), tier=args[2], job="ask")))
    elif action == "room-stream" and len(args) == 2 and args[1] in {"on", "off"}:
        # Off: a Sonos room plays every song from Apple Music (as before the stream).
        deck_update(lambda d: d.update(roomStream=args[1] == "on"))
    elif action == "next-up":
        deck_whats_next()
    elif action == "songs" and len(args) == 3 and args[1] in DECK_SERVICES:
        # An album's or playlist's songs, as search results: to look inside it
        # in the crate and pick some, instead of adding the lot.
        try:
            item = json.loads(args[2])
        except ValueError:
            sys.exit("Bad album or playlist.")
        if not isinstance(item, dict) or item.get("kind") not in {"album", "playlist"}:
            sys.exit("Only an album or playlist has songs to show.")
        print(json.dumps([deck_as_result(s) for s in deck_expand(args[1], item)]))
    elif action == "join" and len(args) == 2:
        deck_join(args[1])
    elif action == "leave" and len(args) == 2:
        deck_leave(args[1])
    elif action == "everywhere":
        deck_everywhere()
    elif action == "volume" and len(args) == 3:
        deck_room_volume(args[1], args[2])
    elif action in {"fill", "build", "autodj"} and "--service" in args:
        at = args.index("--service")
        service = args[at + 1] if at + 1 < len(args) else ""
        if service not in DECK_SERVICES:
            sys.exit("Unknown service.")
        deck_command({**settings, "music": {**(settings.get("music") or {}), "service": service}}, args[:at] + args[at + 2:])
    elif action == "fill" and "--to" in args:
        at = args.index("--to")
        target = args[at + 1] if at + 1 < len(args) else ""
        if not target.isdigit():
            sys.exit("Fill to how many minutes?")
        deck_fill_to(settings, int(target))
    elif action == "fill":
        deck_fill(settings, auto="--auto" in args)
    elif action == "build" and len(args) >= 2 and args[1].isdigit():
        value = lambda flag: args[args.index(flag) + 1] if flag in args and args.index(flag) + 1 < len(args) else ""
        seed = None
        if value("--seed"):
            seed = deck_seed((settings.get("music") or {}).get("service", "ytmusic"), value("--seed"))
        words = [a for i, a in enumerate(args[2:], 2)
                 if a not in {"--start", "--replace", "--after", "--seed", "--deep", "--songs"}
                 and args[i - 1] not in {"--start", "--seed"}]
        if not words and not seed:
            sys.exit("Say what the set is for, or give it a song to start from (--seed).")
        # From Beatport a set is always built the thorough way: it's going to be
        # beat-mixed, and only the judge, shown every candidate's real tempo and
        # key, puts it in an order that mixes (the quick way left most joins
        # clashing in key; this way none).
        beatport = (settings.get("music") or {}).get("service") == "beatport"
        build = deck_prep if "--deep" in args or beatport else deck_build
        # The number is minutes, or with --songs, how many songs.
        by_songs = "--songs" in args
        build(settings, 0 if by_songs else int(args[1]), " ".join(words), value("--start"), replace="--replace" in args,
              seed=seed, songs=int(args[1]) if by_songs else 0, after="--after" in args)
    elif action == "run":
        deck_run()
    else:
        sys.exit("Usage: afterlight deck [state|add <ytmusic|applemusic> <item json> [--next|--play|--at <n>|--scatter]|move <uid> <index>|"
                 "remove <uid>…|place <now|next|end> <uid>…|chapter <uid> [name]|move-chapter <uid> <index>|undo|"
                 "save <name> [--played|--all]|sets|load <name> [--replace]|grab [--next]|find-add <words> [--next]|build-from-playing [minutes]|next-up|songs <service> <album or playlist json>|forget <name>|shape <tempo|smooth|energy|arc|harmonic|bumps>|autodj <on|off>|autodj from <service> <item json>|export <service> <name> [--played|--all|--saved|--tonight]|crossfade <on|off>|soft-skip <on|off>|sleep <minutes|song|off>|guests <on|off|forget>|request <take|drop> <id> [--next|--mix]|requests <clear|auto on|auto off|lastcall <minutes|off>>|lock <on|off>|details|"
                 "pin <uid>|shuffle|clear|play [uid]|pause|next|previous|where <laptop|room id>|rooms|join <room id>|"
                 "leave <room id>|everywhere|volume <room id> <0-100>|search <service> <words>|mine <service>|fill [--service <s>]|"
                 "build <minutes, or songs with --songs> [what it's for] [--start <song>|--seed <item json>] [--replace|--after] [--deep] [--songs] [--service <s>]|"
                 "fill [--to <minutes>]|run]")


def deck_as_result(song):
    """A Deck song back as a search result the crate can show and add again."""
    out = {"kind": "song", "title": song["title"], "subtitle": " • ".join(x for x in (song["artist"], song.get("album", "")) if x),
           "thumb": song.get("thumb", "")}
    for key in ("id", "video", "slug", "from"):
        if song.get(key):
            out[key] = song[key]
    return out


def deck_best_hit(hits, words):
    """Of a search's songs, the one a few words mean: by an artist they name
    (not a cover act the service ranks first), and not a live, karaoke or
    instrumental take unless asked for. The service's order otherwise."""
    odd = lambda i: any(w in str(i.get("title", "")).lower() and w not in words.lower() for w in ODD_VERSIONS)
    return min(enumerate(hits), key=lambda p: (not deck_hit_named(p[1], words), odd(p[1]), p[0]))[1]


def deck_hit_named(item, words):
    """Do the words, once the title's taken out, name this item's artist?"""
    said = song_key(words)
    artist = song_key(str(item.get("artist") or str(item.get("subtitle", "")).split(" • ")[0])).split()
    rest = set(said.replace(song_key(str(item.get("title", ""))), " ").split())
    return bool(artist) and any(w in rest for w in artist if len(w) > 2 or len(artist) == 1)


def deck_find_song(service, words):
    """A song by a few words (title and artist) on a service, or None. When
    the service lists only covers as songs but has the named artist's single
    or album, the song comes from there."""
    found = deck_search(service, words) if words else []
    songs = [i for i in found if i.get("kind") == "song"]
    best = deck_best_hit(songs, words) if songs else None
    if best and deck_hit_named(best, words):
        return deck_item(service, best)
    said = song_key(words)
    for album in [i for i in found if i.get("kind") == "album" and deck_hit_named(i, words)][:2]:
        try:
            tracks = deck_expand_songs(service, album)
        except (OSError, ValueError, SystemExit):
            continue
        track = next((t for t in tracks if song_key(t["title"]) and song_key(t["title"]) in said
                      and not any(w in t["title"].lower() and w not in words.lower() for w in ODD_VERSIONS)), None)
        if track:
            return track
    return deck_item(service, best) if best else None


def deck_put_one(song, next_up=False):
    """One song into the set, at the end or next. Already queued: it isn't
    added twice (next moves it up); playing now: it's left be."""
    key = lambda s: (s["service"], s.get("id"), s.get("video"))
    def put(d):
        if d.get("now") and key(d["now"]) == key(song):
            return "playing"
        queued = next((s for s in d["set"] if key(s) == key(song)), None)
        if queued and not next_up:
            return "queued"
        d["set"] = [s for s in d["set"] if s is not queued]
        d["set"].insert(0, queued or song) if next_up else d["set"].append(song)
        return "moved" if queued else "added"
    done = deck_edit(put)
    deck_after_edit()
    title = f"{song['title']} · {song['artist']}"
    if done == "added":
        toast("Added to the Deck" + (", next" if next_up else ""), title, glyph="󰐒")
    else:
        toast({"playing": "That's playing now", "queued": "Already in the set", "moved": "Already in the set: up next now"}[done],
              title, glyph="󰐒")


def deck_playing_song(settings):
    """The song you're hearing, as a Deck song: the Deck's own, or what an app
    plays (MPRIS), found on your music service. (song, already in the Deck)."""
    deck = deck_read()
    if deck.get("playing") and deck.get("now"):
        return deck["now"], True
    track = playing_track()
    if not track or not track.get("title"):
        return None, False
    service = (settings.get("music") or {}).get("service", "ytmusic")
    [(idea, match)] = find_songs(service, [{"t": track["title"], "a": track.get("artist", ""), "w": ""}])
    if not match:
        return None, False
    song = deck_item(service, match)
    song["from"] = "Playing"
    return song, False


def deck_whats_next():
    """What's next on the Deck, in the music popup."""
    deck = deck_with_details(deck_read())
    if not deck["set"]:
        toast("Nothing next on the Deck", "Add songs, or say “fill the deck”", glyph="󰐒")
        return
    song = deck["set"][0]
    left = len(deck["set"]) - 1
    toast(f"Next: {song['title']}", song["artist"] + (f" · then {left} more" if left else " · the last one"), glyph="󰒭")


def deck_seed(service, text):
    """A song you picked to grow a set from, as a Deck song."""
    try:
        item = json.loads(text)
    except ValueError:
        sys.exit("Bad song.")
    if not isinstance(item, dict) or item.get("kind", "song") != "song":
        sys.exit("Pick a song to start from.")
    return deck_item(service, item)


def deck_fill_to(settings, minutes):
    """Fill until what's up next lasts about `minutes`: a few songs at a
    time (at most five rounds), then any overshoot trimmed from the end."""
    minutes = max(5, min(480, minutes))
    def ahead():
        d = deck_read()
        lengths = deck_note_lengths(d["set"])
        return d, lengths, deck_seconds(d["set"], lengths)
    d, lengths, (seconds, usual) = ahead()
    had = {s["uid"] for s in d["set"]}
    if seconds >= minutes * 60 - usual / 2:
        toast(f"Up next already lasts {deck_clock(seconds)}", f"That's at least {deck_clock(minutes * 60)}", glyph="✦")
        return
    for _ in range(5):
        need = -(-(minutes * 60 - seconds) // usual)
        before = len(d["set"])
        deck_fill_now(settings, count=max(2, min(10, int(need))), quiet=True)
        d, lengths, (seconds, usual) = ahead()
        if len(d["set"]) == before or seconds >= minutes * 60 - usual / 2:
            break
    # Over by more than half a song: the last few added come off again.
    added = [s for s in d["set"] if s["uid"] not in had]
    extra = []
    while added and seconds - (lengths.get(added[-1]["uid"]) or usual) >= minutes * 60 - usual / 2:
        seconds -= lengths.get(added[-1]["uid"]) or usual
        extra.append(added.pop()["uid"])
    if extra:
        deck_update(lambda x: x.update(set=[s for s in x["set"] if s["uid"] not in extra]))
        deck_after_edit()
    toast(f"Up next now lasts {deck_clock(seconds)}", f"{len(deck_read()['set'])} songs", glyph="✦")


def deck_fill(settings, count=5, auto=False, seed=None):
    """Auto-DJ at work shows on the Deck (what it's doing) until it's done."""
    if not (auto or seed):
        return deck_fill_now(settings, count, auto, seed)
    toward = (deck_read().get("toward") or {}).get("brief", "")
    deck_update(lambda d: d.update(autodjBusy={"at": time.time(), "toward": toward, "seed": (seed or {}).get("title", "")}))
    try:
        return deck_fill_now(settings, count, auto, seed)
    finally:
        deck_update(lambda d: d.update(autodjBusy=None))


def deck_fill_now(settings, count=5, auto=False, seed=None, quiet=False):
    """Grok's fast model picks songs that fit the set; each is found on your
    music service and added to the end. Auto-DJ (auto) looks at the whole
    night so far: what's been played, what's playing and what's left. With a
    seed (a song you picked) it goes in next and the songs that follow grow
    from it."""
    deck = deck_read()
    recent = ([deck["now"]] if deck.get("now") else []) + deck["set"]
    if seed:
        # Your pick goes next, labelled yours. Already queued: it moves up, the
        # same song (so Auto-DJ follows it, not the set's last). Playing now:
        # it stays where it is, and the picks follow it.
        same = lambda x: (x["service"], x.get("id"), x.get("video")) == (seed["service"], seed.get("id"), seed.get("video"))
        def put(d):
            if d.get("now") and same(d["now"]):
                return d["now"]["uid"]
            queued = next((x for x in d["set"] if same(x)), None)
            if queued:
                d["set"] = [queued] + [x for x in d["set"] if x is not queued]
                return queued["uid"]
            d["set"].insert(0, {**seed, "from": "✦ Your pick"})
            return seed["uid"]
        seed = {**seed, "uid": deck_edit(put)}
        deck = deck_read()
        recent = ([deck["now"]] if deck.get("now") else []) + deck["set"]
    if not recent:
        toast("Add a few songs first", "Fill adds songs that fit what's in the Deck", glyph="󰀦")
        return
    if not agent_for("fast"):
        sys.exit("Filling the Deck needs an agent: Grok, Claude or Codex (omarchy agent account add).")
    who = AGENT_NAMES[agent_for("fast")]
    gen = deck.get("setGen", 0)       # the set these are for (see place)
    was_playing = bool(deck.get("playing"))
    anchor = None
    if seed or auto:
        if seed:
            toast("Auto-DJ is listening to your pick…", seed["title"], glyph="∞")
        ask, anchor = deck_autodj_ask(deck, seed)
        ideas = grok_ideas("", ask=ask, count=count + 3, timeout=150, mix=True, job="autodj")
        if not ideas["songs"]:          # the agent stalled: once more, asking less
            ask, anchor = deck_autodj_ask(deck, seed, compact=True)
            ideas = grok_ideas("", ask=ask, count=count + 3, timeout=120, mix=True, job="autodj")
    else:
        toast(f"{who} is picking songs…", "That fit " + ", ".join(s["title"] for s in recent[-3:]), glyph="✦")
        listing = "; ".join(f"{s['title']} by {s['artist']}" for s in recent[-8:])
        ideas = grok_ideas("", ask="Suggest songs to follow this DJ set, in the same mood and flow, none already in it: "
                               + listing.replace("»", "")[:900] + ".", count=count + 4, job="fill")
    service = (settings.get("music") or {}).get("service", "ytmusic")
    have = {song_key(s["title"]) for s in recent + deck["played"]}
    recent_artists = (deck_artists(seed) if seed else
                      set().union(*(deck_artists(s) for s in recent[-3:])) if auto and recent else set())
    found, picks = [], []
    for idea, match in find_songs(service, [i for i in ideas["songs"] if song_key(i["t"]) not in have]):
        if match and len(found) < (count + 3 if anchor else count) and song_key(match["title"]) not in have:
            song = deck_item(service, match)
            if (auto or seed) and deck_artists(song) & recent_artists:
                continue                    # not the same artists again straight away
            found.append({**song, "from": "✦ Auto-DJ" if auto or seed else "✦ Fill"})
            picks.append((found[-1], idea))
            have.add(song_key(match["title"]))
            if idea.get("e"):
                deck_details_note(song, energy=idea["e"])
    toward = deck.get("toward") or {}
    if anchor and toward.get("brief") and toward.get("done", 0) < toward.get("steps", 6):
        # On the way somewhere new: Grok's order is the journey, a step at a time.
        found = found[:count]
    elif anchor:
        # Near the song they follow in tempo, in an order that mixes, the way the shape points.
        found = deck_mix_pick(picks, anchor, count, deck.get("direction") or "")
    landed = {"ok": True}
    def place(d):
        # Auto-DJ's search takes a minute or two. If it was turned off
        # meanwhile, or the set was replaced (built, cleared, a saved one
        # loaded over it), they no longer fit: they don't go in.
        if (auto and not seed and not d.get("autodj")) or ((auto or seed) and d.get("setGen", 0) != gen):
            landed["ok"] = False
            return
        heading = (d.get("toward") or {}).get("brief") and d["toward"].get("done", 0) < d["toward"].get("steps", 6)
        if (auto or seed) and found and not heading:
            # Tidied once their real tempos are in (Grok's guesses can be off).
            d["autodjSettle"] = {"uids": [s["uid"] for s in found], "at": time.time()}
        if auto and found and (d.get("toward") or {}).get("brief"):
            d["toward"]["done"] = d["toward"].get("done", 0) + len(found)
        # The set ran out while Auto-DJ looked (the music stopped by itself,
        # not paused): play on with its picks.
        landed["resume"] = bool(auto and not seed and found and was_playing and not d["set"]
                                and not d.get("playing") and not d.get("paused"))
        if seed:                            # straight after the pick
            at = next((i + 1 for i, x in enumerate(d["set"]) if x["uid"] == seed["uid"] or
                       (x["service"], x.get("id"), x.get("video")) == (seed["service"], seed.get("id"), seed.get("video"))), 0)
            d["set"][at:at] = found
        else:
            d["set"].extend(found)
    (deck_update if auto and not seed else deck_edit)(place)     # Auto-DJ's own additions: not on your undo list
    if not landed["ok"]:
        return
    if landed.get("resume"):
        deck_update(lambda d: deck_start(d) if d["set"] and not d.get("playing") and not d.get("paused") else None)
    deck_after_edit()
    if quiet:
        return
    toast((f"Auto-DJ added {len(found)} songs" if auto or seed else f"{who} added {len(found)} songs") if found
          else f"{who} couldn't find songs that fit",
          ", ".join(s["title"] for s in found[:3]) + ("…" if len(found) > 3 else ""), glyph="✦")


# A shape picked while Auto-DJ runs is the way it takes the night.
DIRECTIONS = {
    "arc": ("the night's arc", "Follow the shape of a good night: ease in, build, peak about two thirds of the way through, "
                               "then wind down. It's {clock} and the music started {hours} ago: judge where we are on that curve."),
    "energy": ("building energy", "Build the energy: each song a little more lift than the one before, towards a peak."),
    "tempo": ("rising tempo", "Nudge the tempo up with each song, a few BPM at a time."),
    "harmonic": ("in key", "Mix in key: each song a step from the one before on the Camelot wheel (or the same key), "
                           "and close in tempo."),
    "smooth": ("steady tempo", "Hold the tempo steady: each song within a few BPM of the one before."),
}
DECK_SKIP_SECONDS = 45          # skipped sooner than this: a "not that"


def deck_night(deck):
    """Tonight's played songs (the last few hours), oldest first."""
    return [x for x in deck["played"] if x.get("playedAt", 0) >= time.time() - 4 * 3600][-24:]


def deck_mix_words(song, picked=False):
    """A song for Auto-DJ: title and artist, what's known of its tempo, key
    and energy, and whether a guest asked for it or Auto-DJ picked it."""
    # Title and artist only: exact tempo and key figures make Grok deliberate
    # for minutes; it knows the songs, and the tempo is checked afterwards.
    words = f"{song['title']} by {song['artist']}".replace("»", "")[:120]
    if song.get("rid"):
        words += " [guest request]"
    elif not picked and str(song.get("from", "")).startswith("✦ Auto-DJ"):
        words += " [Auto-DJ's pick]"
    return words


def deck_autodj_ask(deck, seed=None, compact=False):
    """What Auto-DJ asks Grok: where the night is now (the newest songs
    weighted most, with their tempo, key and energy), what follows them, the
    room's taste (requests, votes, skips), and the direction, if a shape set one."""
    upcoming = ([deck["now"]] if deck.get("now") else []) + deck["set"]
    night = deck_night(deck) + upcoming
    if seed:
        at = next((i for i, x in enumerate(night) if x.get("uid") == seed.get("uid")), len(night) - 1)
        night = night[:at + 1]
    anchor = night[-1]
    window, earlier = night[-6:], night[:-6][-12:]
    if compact:                     # the retry: just where the night is now
        window, earlier = night[-4:], []
    ask = "You're the DJ. "
    if earlier:
        ask += "Earlier tonight: " + "; ".join(f"{x['title']} by {x['artist']}" + (" [guest request]" if x.get("rid") else "")
                                               for x in earlier).replace("»", "")[:1400] + ". "
    if len(window) > 1:
        ask += ("Where the night is now, oldest to newest (these matter most, the newest most of all): "
                + "; ".join(deck_mix_words(x, picked=bool(seed) and x is anchor) for x in window)[:1400] + ". ")
    toward = deck.get("toward") or {}
    heading = bool(toward.get("brief")) and toward.get("done", 0) < toward.get("steps", 6)
    ask += (f"The next song follows «{deck_mix_words(anchor, picked=bool(seed))}»"
            + (", which the listener just picked" if seed or len(night) == 1 else "")
            + (": close to it in tempo and in a key that mixes with it. " if heading
               else ": close to it in tempo, in a key that mixes with it, and carrying on its sound, genre and era. "))
    if heading:
        left = toward.get("steps", 6) - toward.get("done", 0)
        ask += (f"Then take the night somewhere new: towards «{toward['brief']}». "
                + (f"We're {toward['done']} songs into getting there; " if toward.get("done") else "")
                + f"over the next {left} songs make it a smooth transition, each song one step closer, the first still "
                  "near where we are now, the last fully there. Bridge with songs that share something with both. ")
    elif toward.get("brief"):
        ask += f"The night has arrived at «{toward['brief']}»: stay there, keeping it fresh. "
    if any(x.get("rid") for x in night):
        ask += "Songs marked [guest request] are what the room asked for: lean towards their style. "
    crowd = deck_crowd(deck) if not compact else {"up": [], "down": []}
    if crowd["up"]:
        ask += "The guests loved: " + "; ".join(crowd["up"])[:500] + ". "
    if crowd["down"]:
        ask += "They didn't like: " + "; ".join(crowd["down"])[:400] + ": less like those. "
    skipped = [f"{x['title']} by {x['artist']}" for x in (deck.get("skipped") or [])[-6:]] if not compact else []
    if skipped:
        ask += "The DJ skipped these quickly: " + "; ".join(skipped)[:500] + ": steer away from them. "
    direction = DIRECTIONS.get(deck.get("direction") or "")
    if direction:
        night_start = min((x.get("playedAt") or time.time()) for x in night) if night else time.time()
        hours = (time.time() - night_start) / 3600
        ask += direction[1].format(clock=time.strftime("%H:%M"),
                                   hours=f"{hours:.1f} hours" if hours >= 1 else f"{int(hours * 60)} minutes") + " "
    ask += ("Vary the artists (none of the last few again), and nothing already played. "
            "List them in play order, each flowing into the next.")
    return ask, anchor


def deck_mix_pick(found, anchor, count, direction=""):
    """Of Auto-DJ's finds [(song, idea)], keep the ones that sit near the
    song they follow in tempo (by Grok's estimates), and put them in an order
    that mixes: each the nearest in key, tempo and energy to the one before,
    leaning the way the direction goes."""
    info = deck_details_read().get(deck_song_key(anchor), {})
    here = {"bpm": info.get("bpm") or 0, "key": info.get("key") or "", "energy": info.get("energy") or 0}
    est = lambda idea: {"bpm": idea.get("b") or 0, "key": idea.get("k") or "", "energy": idea.get("e") or 0}
    def gap(a, b):
        return min(abs(a * f - b) for f in (1, 2, 0.5)) if a and b else 0
    if here["bpm"]:
        near = [x for x in found if not x[1].get("b") or tempos_fit(here["bpm"], x[1]["b"], 0.12)]
        if len(near) < min(count, len(found)) // 2 + 1:      # too few: the nearest ones, then
            near = sorted(found, key=lambda x: gap(here["bpm"], x[1].get("b") or here["bpm"]))[:count]
        found = near
    ordered, left = [], list(found)
    while left and len(ordered) < count:
        def cost(x):
            e = est(x[1])
            c = (0 if keys_fit(here["key"], e["key"]) else 40) + gap(here["bpm"], e["bpm"]) / 2 \
                + abs((e["energy"] or 5) - (here["energy"] or 5)) * 2
            if direction == "energy" and e["energy"] and here["energy"] and e["energy"] < here["energy"]:
                c += 15
            if direction == "tempo" and e["bpm"] and here["bpm"] and gap(here["bpm"], e["bpm"]) > 1 \
                    and min((e["bpm"] * f for f in (1, 2, 0.5)), key=lambda v: abs(v - here["bpm"])) < here["bpm"]:
                c += 15
            if direction == "smooth":
                c = gap(here["bpm"], e["bpm"])
            return c
        best = min(left, key=cost)
        ordered.append(best)
        left.remove(best)
        e = est(best[1])
        here = {k: e[k] or here[k] for k in here}
    return [song for song, _ in ordered]


DECK_TOWARD_STEPS = 6          # songs to get from here to somewhere new


def deck_toward(settings, brief, steps=DECK_TOWARD_STEPS):
    """Auto-DJ heads somewhere new ("90s house", "wind down"): its own queued
    picks after the next song make way, and a transition of a few songs takes
    the night there, each a step closer; then it stays there. "off" forgets it.
    Songs you picked and guests' requests stay where they are."""
    brief = clean_text(brief.replace("»", ""), 120)
    if not brief or brief.lower() == "off":
        deck_update(lambda d: d.update(toward=None))
        return
    def head(d):
        d.update(autodj=True, autodjAt=time.time(), toward={"brief": brief, "steps": steps, "done": 0, "at": int(time.time())})
        pinned = set(d.get("pinned") or [])
        d["set"] = d["set"][:1] + [x for x in d["set"][1:]
                                   if x["uid"] in pinned or not str(x.get("from", "")).startswith("✦ Auto-DJ")]
    deck_edit(head)
    deck_after_edit()
    toast("Auto-DJ is heading somewhere new…", brief, glyph="∞")
    service = (deck_read().get("now") or {}).get("service") or (settings.get("music") or {}).get("service", "applemusic")
    deck_fill({**settings, "music": {**(settings.get("music") or {}), "service": service}}, count=steps, auto=True)
    deck_watch()


def deck_seed_words(song):
    """A seed song for Grok: title, artist, and what's known of its tempo,
    key and energy."""
    info = deck_details_read().get(deck_song_key(song)) or {}
    extra = [f"{round(info['bpm'])} BPM" if isinstance(info.get("bpm"), (int, float)) and info["bpm"] > 0 else "",
             f"key {info['key']}" if camelot_ok(info.get("key")) else "",
             f"energy {info['energy']}/10" if isinstance(info.get("energy"), int) and info["energy"] else ""]
    extra = ", ".join(x for x in extra if x)
    return (f"{song['title']} by {song['artist']}" + (f" ({extra})" if extra else "")).replace("»", "")[:200]


# A set's length: built to a length (fitted to the songs' real lengths) or
# to a number of songs; Fill adds a few songs, or up to a length.
SONG_SECONDS = 240              # a song's length when it isn't known yet


def deck_note_lengths(songs, matches=None):
    """Each song's length in seconds ({uid: seconds}, 0 if unknown), noted in
    the details: what the search said (Beatport, YouTube Music's "4:05"),
    else Apple's catalogue (one lookup) or YouTube Music's player."""
    from concurrent.futures import ThreadPoolExecutor
    details = deck_details_read()
    out = {}
    for n, song in enumerate(songs):
        known = details.get(deck_song_key(song), {}).get("length")
        if not known and matches:
            match = matches[n] or {}
            if isinstance(match.get("length"), (int, float)) and match["length"] > 0:
                known = int(match["length"])
            else:
                clock = re.search(r"(?:^|•\s*)(\d{1,2}):(\d{2})\s*$", str(match.get("subtitle", "")))
                known = int(clock[1]) * 60 + int(clock[2]) if clock else 0
            if known:
                deck_details_note(song, length=known)
        out[song["uid"]] = known or 0
    apple = [s for s in songs if not out[s["uid"]] and s["service"] == "applemusic"][:150]
    if apple:
        try:
            got = {str(t["trackId"]): round(t.get("trackTimeMillis", 0) / 1000)
                   for t in am_lookup({"id": ",".join(s["id"] for s in apple)}) if t.get("trackId")}
        except (OSError, ValueError):
            got = {}
        for song in apple:
            if got.get(song["id"]):
                out[song["uid"]] = got[song["id"]]
                deck_details_note(song, length=got[song["id"]])
    def yt(song):
        try:
            return song, int((ytm_call("player", {"videoId": song["video"]}).get("videoDetails") or {}).get("lengthSeconds") or 0)
        except (OSError, ValueError, TypeError, AttributeError):
            return song, 0
    with ThreadPoolExecutor(max_workers=4) as pool:
        for song, length in pool.map(yt, [s for s in songs if not out[s["uid"]] and s["service"] == "ytmusic"][:40]):
            if length:
                out[song["uid"]] = length
                deck_details_note(song, length=length)
    return out


def deck_seconds(songs, lengths):
    known = [lengths[s["uid"]] for s in songs if lengths.get(s["uid"])]
    usual = sum(known) / len(known) if known else SONG_SECONDS
    return sum(lengths.get(s["uid"]) or usual for s in songs), usual


def deck_fit_length(songs, lengths, seconds, keep_first=0):
    """A set in play order trimmed to about `seconds` (within half a song):
    songs go from its middle (the build and the peak), spread evenly, so
    the opening and the wind-down stay as the curation had them."""
    songs = list(songs)
    total, usual = deck_seconds(songs, lengths)
    if total <= seconds + usual / 2:
        return songs
    lo = max(keep_first, 2 if len(songs) > 6 else 1)
    for drop in range(1, len(songs)):
        middle = list(range(lo, len(songs) - 2))
        if len(middle) < drop:
            break
        gone = {middle[int((i + 0.5) * len(middle) / drop)] for i in range(drop)}
        kept = [s for i, s in enumerate(songs) if i not in gone]
        if deck_seconds(kept, lengths)[0] <= seconds + usual / 2:
            return kept
    return songs[:max(keep_first, 3)]


def deck_build_target(minutes=0, songs=0):
    """How many songs to look for, and how many ideas to ask for."""
    if songs:
        return songs, songs + 3
    return max(5, round(minutes * 60 / SONG_SECONDS)), max(6, round(minutes * 60 / 210)) + 3


def deck_build(settings, minutes, brief, start="", replace=False, seed=None, songs=0, after=False):
    """Build a set from a brief: what it's for, how long (or how many songs),
    maybe a first song.
    A seed is a song you picked: it opens the set as it is, and the rest grows
    from its sound, tempo and key.
    Grok's fast model curates it in play order (a build, a peak, a wind-down);
    each song is found on your music service and the set lands in the Deck."""
    if not agent_for("fast"):
        sys.exit("Building a set needs an agent: Grok, Claude or Codex (omarchy agent account add).")
    songs = max(3, min(60, songs)) if songs else 0
    minutes = max(10, min(240, minutes)) if not songs else round(songs * SONG_SECONDS / 60)
    count, ask_for = deck_build_target(minutes, songs)
    size = f"{songs} songs" if songs else f"about {minutes} minutes"
    brief = brief.replace("»", "").strip()[:600]
    start = start.replace("»", "").strip()[:120]
    if seed:
        start = ""
        brief = brief or f"music that grows from {seed['title']} by {seed['artist']}"
    toast(f"{AGENT_NAMES[agent_for('fast')]} is building your set…", f"{size.capitalize()}: {brief[:60]}", glyph="✦")
    ask = (f"Curate a DJ set of {size} ({count} songs), in play order, for: «{brief}». "
           + (f"Start with «{start}». " if start else "")
           + (f"It opens with «{deck_seed_words(seed)}», already chosen: don't list it; carry on from its sound, era, "
              "tempo and key, and let the set grow out of it. " if seed else "")
           + "Shape it like a good DJ: ease in, build the energy, peak around two thirds of the way, then wind down. "
             "Keep neighbouring songs compatible in tempo and mood; no song twice; well-known enough to be on streaming "
             "services. In each 'w', say its job in the set in a few words (opener, builds, peak, cool-down…).")
    service = (settings.get("music") or {}).get("service", "ytmusic")
    if service == "beatport":
        # Twice the candidates: their real keys and tempos are only known once
        # they're found, and a path that mixes needs songs to choose between.
        ask_for = min(60, max(ask_for, count * 2 + 2))
        # From Beatport the set is beat-mixed, song into song: built for that.
        ask += (" This set will be DJ-mixed on two decks, each song beat-matched into the next: choose dance tracks "
                "sold on Beatport (club releases with an extended or original mix, not pop radio songs), keep each "
                "song within about 6% of the tempo of the one before, and move between keys that mix (the same key, "
                "its relative, or a step round the Camelot wheel).")
    ideas = grok_ideas("", ask=ask, count=ask_for, timeout=150, shape=True, job="build")
    found, matches = [], []
    # Not what's playing, nor (unless it's replaced) a song already in the set.
    deck = deck_read()
    seen = {song_key(s["title"]) for s in ([deck["now"]] if deck.get("now") else []) + ([] if replace else deck["set"])}
    if seed:
        seen.discard(song_key(seed["title"]))
        found.append({**seed, "from": "✦ " + brief[:50], "why": "your pick"})
        seen.add(song_key(seed["title"]))
    # By length: all that's found, fitted after. From Beatport, all that's found too: the path picks.
    room = (songs + (1 if seed else 0)) if songs and service != "beatport" else ask_for + 1
    for idea, match in find_songs(service, ideas["songs"]):
        if match and song_key(match["title"]) not in seen and len(found) < room:
            seen.add(song_key(match["title"]))
            song = deck_item(service, match)
            matches.append(match)
            song["why"] = idea["w"]
            song["from"] = "✦ " + brief[:50]
            if idea["c"]:
                song["chapter"] = idea["c"]
            if idea["e"]:
                deck_details_note(song, energy=idea["e"])
            found.append(song)
    if len(found) <= (1 if seed else 0):
        toast(f"{AGENT_NAMES[agent_for('fast')]} couldn't build that set", "Try saying more about the mood or the music", glyph="󰀦")
        return
    if service == "beatport":
        # In an order that mixes: each song in a key and at a tempo that fits the
        # one before, as near the agent's own order (its build, peak and
        # wind-down) as that allows. The ones that fit nowhere end up last,
        # where the fitting to length drops them first.
        theirs = {song["uid"]: match for song, match in zip(found[1:] if seed else found, matches)}
        found = mix_path(found, deck_details_read())
        if songs:
            found = found[:songs + (1 if seed else 0)]          # a number of songs was asked for: the best-fitting ones
        matches = [theirs[song["uid"]] for song in (found[1:] if seed else found) if song["uid"] in theirs]
    found = deck_build_fit(found, matches, minutes, songs, seed)
    if not songs:
        found = deck_build_top_up(found, minutes, service, brief, seen)
    deck_build_land(found, replace, after)
    if service == "beatport":
        # Ready to mix: where two of the new songs don't flow (a tempo jump, keys
        # that clash), just those are moved; the set's shape, the song it
        # follows, yours and pinned ones stay. (Their tempos and keys came with them.)
        built = {s["uid"] for s in found}
        deck_update(lambda d: deck_tidy(d, built))
        deck_after_edit()


def mix_drop_outliers(songs, details, within=0.08):
    """A set to be beat-mixed, without the songs that can't be: one whose
    tempo is too far from the song kept before it is left out (a judge now
    and then lets a favourite through at 106 among 122s; better without it
    than a mix that can't be made). The first stays; a song whose tempo
    isn't known stays."""
    kept = []
    for song in songs:
        a = details.get(deck_song_key(kept[-1]), {}).get("bpm") if kept else None
        b = details.get(deck_song_key(song), {}).get("bpm")
        if kept and a and b and not tempos_fit(a, b, within):
            continue
        kept.append(song)
    return kept


def night_chapters(songs):
    """A long set's chapters by where each song falls in the whole night (its
    legs each came with their own warm-up and wind-down): the first fifth
    warms up, then it builds, peaks from about three fifths in, and the last
    seventh winds down."""
    n = max(1, len(songs))
    for i, song in enumerate(songs):
        at = i / n
        song["chapter"] = CHAPTERS[0] if at < 0.18 else CHAPTERS[1] if at < 0.6 else CHAPTERS[2] if at < 0.86 else CHAPTERS[3]
    return songs


MIX_PATH_TEMPO = 0.06          # beat-matched comfortably: within 6% of the song before


def mix_path(songs, details):
    """Songs put in an order that mixes, the first one staying first: each
    next song is the one that best follows the last (a tempo within 6% counts
    most, then a key that mixes, then being near where it stood, so the set
    keeps its shape). Songs whose key or tempo aren't known go by their
    place alone."""
    if len(songs) < 3:
        return list(songs)
    known = lambda s: details.get(deck_song_key(s), {})
    place = {s["uid"]: i for i, s in enumerate(songs)}
    out, rest = [songs[0]], list(songs[1:])
    while rest:
        last, at = known(out[-1]), len(out)
        def cost(s):
            d = known(s)
            jump = 0 if not (last.get("bpm") and d.get("bpm")) or tempos_fit(last["bpm"], d["bpm"], MIX_PATH_TEMPO) else 1
            clash = 0 if not (last.get("key") and d.get("key")) or keys_fit(last["key"], d["key"]) else 1
            return jump * 3 + clash + abs(place[s["uid"]] - at) / len(songs) * 1.5
        best = min(rest, key=cost)
        out.append(best)
        rest.remove(best)
    return out


def deck_build_fit(found, matches, minutes, songs, seed):
    """By number of songs: as found. By length: fitted to the real lengths."""
    if songs:
        return found
    lengths = deck_note_lengths(found[1:] if seed else found, matches)
    if seed:
        lengths.update(deck_note_lengths([found[0]]))
    return deck_fit_length(found, lengths, minutes * 60, keep_first=1 if seed else 0)


def deck_wind_down_at(songs):
    """Where the wind-down starts (its first song), else the last two songs."""
    at = next((i for i, s in enumerate(songs) if s.get("chapter") == "Wind down"), None)
    return at if at is not None else max(0, len(songs) - 2)


def deck_build_top_up(found, minutes, service, brief, seen, spare=None):
    """Short of the length by more than half a song: more songs go in before
    the wind-down, so the set still ends the way it was curated. From
    `spare` (ideas already found, best first) if given, else one more ask."""
    lengths = deck_note_lengths(found)
    total, usual = deck_seconds(found, lengths)
    short = minutes * 60 - total
    if short <= usual / 2:
        return found
    need = max(1, round(short / usual))
    extra = []
    if spare is not None:
        extra = [song for song in spare if song_key(song["title"]) not in seen][:need + 1]
    else:
        listing = "; ".join(f"{s['title']} by {s['artist']}" for s in found)[:1500].replace("»", "")
        ideas = grok_ideas("", ask=f"This DJ set for «{brief[:200]}» needs {need} more songs for its peak, in the same "
                                    f"spirit, none already in it: {listing}.", count=need + 3, shape=True, job="build")
        for idea, match in find_songs(service, ideas["songs"]):
            if match and song_key(match["title"]) not in seen and len(extra) <= need:
                seen.add(song_key(match["title"]))
                extra.append({**deck_item(service, match), "why": idea["w"], "from": "✦ " + brief[:50], "chapter": "Peak"})
                if idea["e"]:
                    deck_details_note(extra[-1], energy=idea["e"])
    if not extra:
        return found
    lengths.update(deck_note_lengths(extra))
    at = deck_wind_down_at(found)
    added = []
    for song in extra:
        if deck_seconds(found[:at] + added + found[at:], lengths)[0] >= minutes * 60 - usual / 2:
            break
        added.append({**song, "chapter": song.get("chapter") or (found[at - 1].get("chapter", "") if at else "")})
    return found[:at] + added + found[at:]


def deck_end_wind_down(found):
    """A built set that has chapters ends on a wind-down: asked for a number
    of songs, the agent now and then stops at the peak. Its last song (the
    last two of a set of twelve or more) is the wind-down."""
    named = [s for s in found if s.get("chapter")]
    if len(found) >= 5 and len(named) >= len(found) // 2 and found[-1].get("chapter") != CHAPTERS[3]:
        for song in found[-(2 if len(found) >= 12 else 1):]:
            song["chapter"] = CHAPTERS[3]
    return found


def deck_build_land(found, replace, after=False):
    """A built set goes into the Deck: in place of the set, before it (up
    next), or after it."""
    deck_end_wind_down(found)
    lengths = deck_note_lengths(found)
    seconds = deck_seconds(found, lengths)[0]
    if deck_read().get("mixes", True):
        # As it will play: each join between two Beatport songs is mixed, and shorter for it.
        seconds -= MIX_JOIN_SECONDS * sum(1 for a, b in zip(found, found[1:])
                                          if a.get("service") == "beatport" == b.get("service"))
    def place(d):
        d["set"] = found if replace else d["set"] + found if after else found + d["set"]
        d["setGen"] = d.get("setGen", 0) + 1         # a new set: Auto-DJ's searches from before don't land
        if replace:
            d["pinned"] = []
            if not d.get("playing") and d.get("now"):
                # Nothing's playing: the song left paused from before goes too, or
                # Play would start the new set with it (whatever it was).
                d.update(now=None, paused=False, mixNow=None)
    deck_edit(place)
    deck_after_edit()
    draft = deck_save_draft(found)
    toast(f"Your set is ready: {len(found)} songs, {deck_clock(seconds)}",
          f"{found[0]['title']} → {found[-1]['title']}" + (f" · kept as “{draft}”" if draft else ""), glyph="✦")


DECK_DRAFTS = 5                # built sets kept as drafts, newest first


def deck_save_draft(found):
    """A set that was just built, kept among your sets as a draft (so it's
    there to come back to whatever happens to the Deck): named for what it
    was built from, replacing a draft of the same name, the oldest going
    once there are more than five. Saving it under a name of your own
    makes it a set like any other. Returns its name."""
    if not found:
        return ""
    what = str(found[0].get("from") or "").lstrip("✦ ").strip() or found[0].get("title", "")
    what = re.sub(r"^music that (grows|carries on) from\s+", "", what, flags=re.I).strip("«» ")
    what = re.sub(r"\s*[(\[][^)\]]*$", "", what)          # cut short part-way through a bracket: without it
    name = clean_text(f"Draft · {what}", 60)
    saved = [x for x in deck_sets() if x["name"].lower() != name.lower()]
    for old in [x for x in saved if x.get("draft")][DECK_DRAFTS - 1:]:
        saved.remove(old)
    saved.insert(0, {"name": name, "saved": time.time(), "draft": True, "songs": [deck_set_song(x) for x in found][:300]})
    write_atomic(DECK_SETS, json.dumps(saved[:50]))
    return name


def deck_clock(seconds):
    """1 h 05 min, or 48 min."""
    minutes = round(seconds / 60)
    return f"{minutes // 60} h {minutes % 60:02d} min" if minutes >= 60 else f"{minutes} min"


# Prep: a set dug for properly. Scouts look from different angles at once
# (on the scouts' agent, or each on a different one), their ideas are pooled
# (a song more than one names gets their votes), every idea is looked up on
# the music service (only real, playable songs go on), and the judge picks
# and orders the set from what's left. Agreement is a hint, not proof: the
# catalogue decides what's real. How each scout did is kept for tryouts.
DECK_PREP = STATE.parent / "deck-prep.json"
SCOUT_ANGLES = {
    "digger": "You're a crate digger: find the deeper cuts, remixes and lesser-known gems a real fan would love, "
              "still on streaming services. Avoid the obvious hits.",
    "connector": "You're a mixing DJ: find songs that blend well into each other, with neighbouring tempos and "
                 "compatible keys, so the set flows without bumps.",
    "crowd": "You read the crowd: find the songs that get this room singing and moving, the ones people know and "
             "are glad to hear.",
}


def deck_prep_ask(angle, base, count):
    song = '{"t":"title","a":"artist","w":"why, max 30 chars","e":7,"b":118,"k":"8A"}'
    return (f"Answer from your own knowledge; use no tools. {SCOUT_ANGLES[angle]} {base} "
            f"Suggest {count} real songs (not in play order). Reply with ONLY compact JSON, no prose: "
            '{"songs":[' + song + ']} where "e" is energy from 1 (calm) to 10 (peak), "b" tempo in BPM and '
            '"k" the key on the Camelot wheel (1A to 12B); rough is fine.')


def deck_prep_ideas(value):
    """A scout's answer, cleaned like grok_ideas'."""
    out = []
    for x in (value or {}).get("songs", []) if isinstance(value, dict) else []:
        if isinstance(x, dict) and x.get("t") and x.get("a"):
            out.append({"t": clean_text(str(x["t"]), 100), "a": clean_text(str(x["a"]), 100),
                        "w": clean_text(str(x.get("w", "")), 40),
                        "e": x["e"] if isinstance(x.get("e"), int) and 1 <= x["e"] <= 10 else 0,
                        "b": x["b"] if isinstance(x.get("b"), (int, float)) and 50 <= x["b"] <= 220 else 0,
                        "k": x["k"] if camelot_ok(x.get("k")) else "", "c": ""})
    return out[:40]


def deck_prep_pool(answers):
    """Every scout's ideas in one list, each song once, with who named it."""
    pool = {}
    for angle, ideas in answers:
        for idea in ideas:
            key = song_key(idea["t"]) + "|" + song_key(idea["a"]).split(" ")[0]
            if key in pool:
                if angle not in pool[key]["by"]:
                    pool[key]["by"].append(angle)
            else:
                pool[key] = {**idea, "by": [angle]}
    return sorted(pool.values(), key=lambda i: -len(i["by"]))


def deck_prep_judge_ask(base, count, songs, seconds=None, minutes=0, mixed=False):
    """The judge's question: the candidates that are really there, each with
    what's known of it. A catalogue's own tempo and key (Beatport gives
    them) are shown as they are; a scout's guess is marked as one. With
    `mixed`, the set will be beat-mixed on two decks, and the judge orders it
    for that."""
    lines = []
    for n, (idea, song) in enumerate(songs, 1):
        notes = [f"named by {', '.join(idea['by'])}"]
        if seconds and seconds[n - 1]:
            notes.append(f"{seconds[n - 1] // 60}:{seconds[n - 1] % 60:02d}")
        real_bpm = song.get("bpm") if isinstance(song.get("bpm"), (int, float)) and song.get("bpm") > 0 else None
        real_key = song.get("key") if camelot_ok(song.get("key")) else None
        notes += [f"{round(real_bpm)} BPM"] if real_bpm else [f"~{round(idea['b'])} BPM (a guess)"] if idea["b"] else []
        notes += [f"key {real_key}"] if real_key else [f"key {idea['k']} (a guess)"] if idea["k"] else []
        notes += [f"energy {idea['e']}"] if idea["e"] else []
        lines.append(f"{n}. {song['title']} — {str(song.get('subtitle', '')).split(' • ')[0] or idea['a']} "
                     f"({'; '.join(notes)})")
    return ("Answer from your own knowledge; use no tools. You're the head DJ judging your scouts' finds. "
            f"{base} Pick "
            + (f"songs that together last about {minutes} minutes (lengths given)" if minutes else f"{count} of these songs")
            + " and put them in play order: ease in, build, peak around two thirds "
            "of the way, then wind down; neighbouring songs compatible in tempo and key; no artist twice in a row. "
            + ("This set will be beat-mixed on two decks, each song blended into the next, so its order has to mix: "
               "the tempos and keys given are the real ones (Camelot wheel). Each song should be within about 6% of "
               "the tempo of the one before, and in a key that mixes with it: the same key, one step round the wheel "
               "(8A with 7A or 9A), or its relative (8A with 8B). Choose and order the songs to keep to that all the "
               "way through, moving round the wheel a step at a time; leave out a good song rather than break it. "
               if mixed else "")
            + "Songs several scouts named are promising but not automatically in: judge the fit. Candidates:\n"
            + "\n".join(lines)
            + '\nReply with ONLY compact JSON: {"set":[{"n":3,"c":"Warm up","w":"its job, max 30 chars"}],'
              '"note":"one sentence on the set"} where "c" is one of "Warm up", "Build", "Peak", "Wind down".')


PREP_GRACE = 45                  # seconds the last scout gets once the others have answered


def agent_stop(agent):
    """Stop this process's own running question to an agent (a scout left
    behind): its program, found among our children, gets SIGTERM."""
    import signal
    for proc in Path("/proc").iterdir():
        if not proc.name.isdigit():
            continue
        try:
            fields = (proc / "stat").read_text().rsplit(")", 1)[1].split()
            argv = (proc / "cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        if int(fields[1]) == os.getpid() and argv and Path(argv[0].decode(errors="replace")).name == agent:
            try:
                os.kill(int(proc.name), signal.SIGTERM)
            except OSError:
                pass


SONG_MIXED_SECONDS = 265       # what a song in a mixed set plays for, about (350 s long, less a join)
MIX_JOIN_SECONDS = 85          # a mixed join plays about this much less than the two songs' lengths (one leaves
                               # early, the other comes in under it): measured over a three-hour set, 30 joins
PREP_LEG_MINUTES = 60          # a long set from Beatport is built an hour at a time
PREP_LEG_FROM = 80             # ...when it's longer than this


def deck_prep_long(settings, minutes, brief, start="", replace=False, seed=None, after=False):
    """A long set to be beat-mixed, built in legs: the judge keeps an order
    that mixes by having more candidates than it needs, and there are only
    so many for one question. So each leg is about an hour, grown from the
    last song of the one before (which opens it, already chosen), told
    where in the night it falls, and never repeating a song; the legs land
    together, as one set."""
    legs = max(2, round(minutes / PREP_LEG_MINUTES))
    # The minutes asked for are minutes of music playing, and a mixed set plays
    # shorter than its songs laid end to end (a "three-hour" set of 31 songs
    # played in 2 h 12): each leg is asked for that much more.
    stretch = lambda mins: round(mins * (1 + MIX_JOIN_SECONDS / SONG_MIXED_SECONDS))
    each = round(minutes / legs)
    whole, opener = [], seed
    def so_far():
        known = deck_details_read()
        laid = sum((known.get(deck_song_key(x), {}).get("length") or x.get("length") or SONG_SECONDS) for x in whole)
        return (laid - MIX_JOIN_SECONDS * max(0, len(whole) - 1)) / 60
    for leg in range(legs):
        # The last leg makes up whatever the others fell short by (songs left out), within reason.
        this = stretch(each if leg < legs - 1 else max(20, min(each + 30, round(minutes - so_far()))))
        phase = ("This is the first part of a longer night: ease in and build, and end still rising, not winding down. "
                 if leg == 0 else
                 "This is the last part of a longer night: carry on from where it is, peak, then wind down to the end. "
                 if leg == legs - 1 else
                 "This is a middle part of a longer night: carry on from where it is and keep the floor moving; don't "
                 "ease in or wind down. ")
        found = deck_prep(settings, this, brief, start if leg == 0 else "", replace, opener, land=False,
                          avoid={song_key(x["title"]) for x in whole}, phase=phase)
        if not found:
            break
        # Each later leg comes back opening with the song it grew from: that one's
        # already in. And no song twice, whatever version: by its name, and by
        # the track itself.
        have = {song_key(x["title"]) for x in whole} | {deck_song_key(x) for x in whole}
        for song in (found if not whole or not opener else found[1:]):
            if song_key(song["title"]) not in have and deck_song_key(song) not in have:
                whole.append(song)
                have |= {song_key(song["title"]), deck_song_key(song)}
        opener = {k: v for k, v in whole[-1].items() if k not in {"from", "why", "chapter"}}
    if not whole:
        return
    whole = night_chapters(mix_drop_outliers(whole, deck_details_read()))
    deck_build_land(whole, replace, after)
    built = {x["uid"] for x in whole}
    deck_update(lambda d: deck_tidy(d, built))
    deck_after_edit()


def deck_prep(settings, minutes, brief, start="", replace=False, seed=None, songs=0, after=False, land=True, avoid=(),
              phase=""):
    """Build a set the thorough way (deck build … --deep): scouts, the
    catalogue, then the judge. With land False the set is handed back, not
    put in the Deck (deck_prep_long builds a long one in legs); `avoid` is
    songs not to use again, and `phase` says where in a longer night this
    part falls."""
    if land and not songs and minutes >= PREP_LEG_FROM and (settings.get("music") or {}).get("service") == "beatport":
        return deck_prep_long(settings, minutes, brief, start, replace, seed, after)
    if land and not songs and (settings.get("music") or {}).get("service") == "beatport":
        # Minutes of music playing: mixed, a set plays shorter than its songs end to end.
        minutes = round(minutes * (1 + MIX_JOIN_SECONDS / SONG_MIXED_SECONDS))
    from concurrent.futures import ThreadPoolExecutor
    if not agent_for("scout") or not agent_for("judge"):
        sys.exit("Prep needs an agent: Grok, Claude or Codex (omarchy agent account add).")
    songs = max(3, min(60, songs)) if songs else 0
    minutes = max(10, min(240, minutes)) if not songs else round(songs * SONG_SECONDS / 60)
    count, _ = deck_build_target(minutes, songs)
    size = f"{songs} songs" if songs else f"about {minutes} minutes"
    brief = brief.replace("»", "").strip()[:600]
    start = start.replace("»", "").strip()[:120]
    if seed:
        start = ""
        brief = brief or f"music that grows from {seed['title']} by {seed['artist']}"
    base = (f"The set is {size}, for: «{brief}». "
            + (f"It starts with «{start}». " if start else "")
            + (f"It opens with «{deck_seed_words(seed)}», already chosen: don't list it; stay near its sound, era, "
               "tempo and key. " if seed else "")
            + phase)
    angles = list(SCOUT_ANGLES)
    agents = scout_agents(len(angles))
    names = sorted({AGENT_NAMES[a] for a in agents})
    toast(f"{len(angles)} scouts are digging…", f"{' + '.join(names)} · {size}: {brief[:50]}", glyph="✦")
    report = {"at": int(time.time()), "brief": brief[:120], "minutes": minutes, "songs": songs, "scouts": [], "judge": {}}

    def dig(job):
        angle, agent = job
        started = time.time()
        value = agent_ask(deck_prep_ask(angle, base, count + 4), tier="scout", job="scouting", timeout=240, agent=agent)
        ideas = deck_prep_ideas(value)
        report["scouts"].append({"angle": angle, "agent": agent, "model": AGENT_MODELS[agent]["scout"][0],
                                 "seconds": round(time.time() - started, 1), "ideas": len(ideas)})
        return angle, ideas
    # All at once; when all but one have answered, the last gets PREP_GRACE
    # seconds more, then the dig goes on without it (and its question stops).
    pool = ThreadPoolExecutor(max_workers=len(angles))
    futures = [pool.submit(dig, job) for job in zip(angles, agents)]
    last_since = None
    while not all(f.done() for f in futures):
        if sum(f.done() for f in futures) >= len(futures) - 1 and len(futures) > 1:
            last_since = last_since or time.time()
            if time.time() - last_since > PREP_GRACE:
                break
        time.sleep(0.25)
    answers = [f.result() for f in futures if f.done() and not f.exception()]    # a scout that failed is left out
    for (angle, agent), future in zip(zip(angles, agents), futures):
        if not future.done():
            agent_stop(agent)
            report["scouts"].append({"angle": angle, "agent": agent, "model": AGENT_MODELS[agent]["scout"][0],
                                     "seconds": round(time.time() - report["at"], 1), "ideas": 0, "late": True})
    pool.shutdown(wait=False)
    ideas = deck_prep_pool(answers)
    if not ideas:
        toast("The scouts came back empty", "Try saying more about the mood or the music", glyph="󰀦")
        return
    service = (settings.get("music") or {}).get("service", "ytmusic")
    deck = deck_read()               # not what's playing, nor (unless it's replaced) what's in the set
    seen = {song_key(s["title"]) for s in ([deck["now"]] if deck.get("now") else []) + ([] if replace else deck["set"])} | set(avoid)
    if seed:
        seen.add(song_key(seed["title"]))
    real = []
    for idea, match in find_songs(service, ideas[:60]):
        if match and song_key(match["title"]) not in seen:
            seen.add(song_key(match["title"]))
            real.append((idea, match))
    # Each candidate's length, for the judge to fill the time.
    items = [deck_item(service, match) for _, match in real]
    lengths = deck_note_lengths(items, [match for _, match in real])
    for scout in report["scouts"]:
        scout["real"] = sum(1 for idea, _ in real if scout["angle"] in idea["by"])
    agreed = sum(1 for idea, _ in real if len(idea["by"]) > 1)
    toast(f"Comparing notes: {len(real)} of {len(ideas)} ideas are on {DECK_SERVICE_NAMES.get(service, service)}",
          f"{agreed} named by more than one scout. {AGENT_NAMES[agent_for('judge')]} is judging…", glyph="✦")
    if not real:
        toast("None of the scouts' songs could be found", "Try another service or say more", glyph="󰀦")
        return
    judge = agent_for("judge")
    started = time.time()
    secs = [lengths.get(item["uid"], 0) for item in items]
    verdict = agent_ask(deck_prep_judge_ask(base, count, real, secs, 0 if songs else minutes, mixed=service == "beatport"), tier="judge",
                        job="judging", timeout=240)
    if not (isinstance(verdict, dict) and verdict.get("set")) and agent_for("fast"):
        # The judge didn't answer in time: the quick model judges instead.
        judge = agent_for("fast")
        verdict = agent_ask(deck_prep_judge_ask(base, count, real, secs, 0 if songs else minutes, mixed=service == "beatport"), tier="fast",
                            job="judging", timeout=120)
        report["judge"]["stoodIn"] = True
    picks = []
    for pick in (verdict or {}).get("set", []) if isinstance(verdict, dict) else []:
        n = pick.get("n") if isinstance(pick, dict) else None
        if isinstance(n, int) and 1 <= n <= len(real) and n - 1 not in [p[0] for p in picks]:
            picks.append((n - 1, pick.get("c") if pick.get("c") in CHAPTERS else "", clean_text(str(pick.get("w", "")), 40)))
    stood_in = report["judge"].get("stoodIn", False)
    report["judge"] = {"agent": judge, "model": AGENT_MODELS[judge]["fast" if stood_in else "judge"][0],
                       "seconds": round(time.time() - started, 1), "ok": bool(picks), "stoodIn": stood_in, "note": clean_text(str((verdict or {}).get("note", "")), 200) if isinstance(verdict, dict) else ""}
    if not picks:
        # No verdict: the songs most scouts agreed on, in the order found.
        picks = [(n, "", "") for n in range(min(count + (0 if songs else 4), len(real)))]
    if songs:
        picks = picks[:songs]
    found = [{**seed, "from": "✦ " + brief[:50], "why": "your pick"}] if seed else []
    for n, chapter, why in picks:
        idea, match = real[n]
        song = items[n]
        song["why"] = why or idea["w"]
        song["from"] = "✦ " + brief[:50]
        if chapter:
            song["chapter"] = chapter
        if idea["e"]:
            deck_details_note(song, energy=idea["e"])
        found.append(song)
    if service == "beatport":
        found = mix_drop_outliers(found, deck_details_read())      # one that can't be beat-matched from the song before it: left out
    if not songs:
        if seed:
            lengths.update(deck_note_lengths([found[0]]))
        found = deck_fit_length(found, lengths, minutes * 60, keep_first=1 if seed else 0)
        # Short of the time: the scouts' other finds, most votes first.
        picked = {n for n, _, _ in picks}
        spare = [{**items[n], "why": real[n][0]["w"], "from": "✦ " + brief[:50]}
                 for n in range(len(real)) if n not in picked]
        found = deck_build_top_up(found, minutes, service, brief, {song_key(s["title"]) for s in found} | set(avoid),
                                  spare=[x for x in spare if song_key(x["title"]) not in avoid])
    kept = {s["uid"] for s in found}
    for scout in report["scouts"]:
        scout["kept"] = sum(1 for n, _, _ in picks if items[n]["uid"] in kept and scout["angle"] in real[n][0]["by"])
    report["agreed"] = agreed
    report["pool"] = len(ideas)
    write_atomic(DECK_PREP, json.dumps(report) + "\n")
    if not land:
        return found
    deck_build_land(found, replace, after)
    if service == "beatport":
        # Ready to mix: a tempo jump the judge let through among the new songs is put right (only those move).
        built = {x["uid"] for x in found}
        deck_update(lambda d: deck_tidy(d, built))
        deck_after_edit()


def deck_room_has(deck, room):
    """Is the room on its queue, at the Deck's song?"""
    uri = (sonos_call(room["ip"], "AVTransport", "GetMediaInfo", {"InstanceID": 0}) or {}).get("CurrentURI", "")
    track = int((sonos_call(room["ip"], "AVTransport", "GetPositionInfo", {"InstanceID": 0}) or {}).get("Track") or 0)
    pushed, at = deck.get("pushed") or [], track - (deck.get("pushedFrom") or 1)
    return uri.startswith("x-rincon-queue:") and 0 <= at < len(pushed) and pushed[at] == (deck.get("now") or {}).get("uid")


def deck_resume_in_place(deck, song):
    """Carry on a Beatport song on the deck it's paused on: the one a mix left
    it on, or the first, when that still holds this song (by its length)
    paused part way. Where the song had got to isn't known any other way
    once a mix was under way: both decks were playing, and the place noted
    may be the other one's, a few seconds into the next song."""
    live = deck.get("mixDeck") or "a"
    look = mix_op(live, {"type": "look"}, timeout=4)
    if not look.get("duration"):
        return False
    if not deck.get("mixDeck"):
        length = (deck_details_read().get(deck_song_key(song)) or {}).get("length") or song.get("length") or 0
        if not look.get("paused") or not length or abs(look["duration"] - length) > MIX_LENGTH_SLACK \
                or (look.get("time") or 0) < 1:
            return False
    return bool(mix_op(live, {"type": "play"}).get("ok"))


def deck_resume(deck):
    """Carry on with the Deck's song where it was paused. On the laptop the
    app may have moved on to something else meanwhile (the Deck played in a
    room, or you played something): then the Deck's song starts again from
    where it was, rather than whatever the app had."""
    room = deck_queue_room(deck)
    song = deck["now"]
    if room and not deck_room_has(deck, room):
        # The room's queue isn't the Deck's (it was picked while paused, or
        # played something else meanwhile): start the song there afresh.
        mark = read_json(DECK_NOW, {})
        deck_start(deck, song, start_at=mark.get("time", 0) if mark.get("uid") == song["uid"] else 0)
        return
    if room:
        sonos_call(room["ip"], "AVTransport", "Play", {"InstanceID": 0, "Speed": 1})
    elif song.get("service") == "applemusic" and \
            str(((am_now() or {}).get("item") or {}).get("id", "")) == str(song.get("id")):
        am_bridge({"action": "play"}, timeout=4)
    elif song.get("service") == "ytmusic" and song_key((laptop_track() or {}).get("title", "")) == song_key(song["title"]):
        media_command("play")
    elif song.get("service") == "beatport" and deck_resume_in_place(deck, song):
        pass                                             # the song is still on its deck, where it stopped
    else:
        mark = read_json(DECK_NOW, {})
        deck_play_laptop(song, start_at=mark.get("time", 0) if mark.get("uid") == song["uid"] else 0)
    streamed = deck_where_room(deck)
    if streamed and not room:
        # Streaming to a room: it listens again, and comes off mute once the
        # song has reached it (it's a few seconds behind).
        info = deck_stream_ensure()
        if info:
            deck_stream_route(DECK_STREAM_SINK)
            if not deck_room_on_live(streamed, info):
                deck_room_live(streamed, info)
            else:
                deck_room_switch_soon(deck, "unmute", deck_stream_lag(info))
    deck["expect"] = {"uid": deck["now"]["uid"], "since": time.time()}
    deck_watch()


def deck_after_edit():
    """The set changed: a Sonos room playing it gets the new order after the
    song it's on."""
    deck = deck_read()
    if deck["playing"] and (deck.get("where") or {}).get("kind") == "sonos":
        deck_sonos_soon()


def deck_where(target, settings=None):
    """Move the Deck between the laptop and a Sonos room, from the same second.
    With settings, Baseline's Sonos room (the Player tab, the volume keys)
    follows; sonos_use calls it without, having set that itself."""
    def move(d):
        rooms = sonos_rooms()
        room = None if target == "laptop" else sonos_find_room(rooms, target)
        if room is None and target != "laptop":
            # A room inside another group: on its own first, then the Deck moves there.
            speaker = next((s for s in sonos_speakers(rooms) if s["id"] == target), None)
            if speaker and sonos_call(speaker["ip"], "AVTransport", "BecomeCoordinatorOfStandaloneGroup",
                                      {"InstanceID": 0}, timeout=5) is not None:
                time.sleep(1)
                room = sonos_find_room(sonos_rooms(), target)
        if target != "laptop" and room is None:
            sys.exit("That Sonos room isn't there.")
        before = deck_where_room(d)
        if (room and before and room["id"] == before["id"]) or (room is None and before is None):
            return room["id"] if room else ""
        status = deck_status(d) if d.get("now") and d["playing"] else {"time": 0}
        if before:
            sonos_call(before["ip"], "AVTransport", "Pause", {"InstanceID": 0})
            sonos_call(before["ip"], "GroupRenderingControl", "SetGroupMute", {"InstanceID": 0, "DesiredMute": 0}, timeout=3)
        d["where"] = {"kind": "sonos", "room": room["id"]} if room else {"kind": "laptop"}
        if d.get("now") and d["playing"]:
            deck_start(d, d["now"], start_at=status.get("time", 0))
            if room is None:
                where_toast()
        return room["id"] if room else ""
    room_id = deck_update(move)
    if settings is not None:
        sonos_remember(settings, room_id)
    return room_id


def sonos_remember(settings, room_id):
    """Baseline's Sonos room, quietly: a room id, or "" for the laptop."""
    sonos = settings.setdefault("sonos", {})
    if room_id and (sonos.get("room") != room_id or not sonos.get("on")):
        sonos["room"] = room_id
        sonos_set_target(settings, True)
    elif not room_id and sonos.get("on"):
        sonos_set_target(settings, False)


def deck_follow(room_id):
    """The Player tab picked a room ("" for the laptop's own speakers): the
    Deck goes there too, taking its music if it's playing."""
    where = deck_read().get("where") or {}
    now = where.get("room", "") if where.get("kind") == "sonos" else ""
    if now != room_id:
        try:
            deck_where(room_id or "laptop")
        except SystemExit:
            pass


# ---- rooms together: Sonos groups
# Any room can join the room the Deck plays in; they play in step. A room that
# joins is never louder than the loudest one already playing; a room that
# leaves goes quiet (and if it led the group, the next room takes over with the
# queue, so the music carries on).

def sonos_speakers(rooms=None):
    """Every room on its own: [{id, name, ip, group (its group's id), lead}]."""
    out = []
    for room in rooms if rooms is not None else sonos_rooms():
        for speaker in room.get("speakers") or []:
            out.append({**speaker, "group": room["id"], "lead": speaker["id"] == room["id"]})
    return out


def sonos_speaker_volume(speaker):
    reply = sonos_call(speaker["ip"], "RenderingControl", "GetVolume", {"InstanceID": 0, "Channel": "Master"}) or {}
    try:
        return max(0, min(100, int(reply.get("CurrentVolume", ""))))
    except ValueError:
        return None


def deck_rooms():
    """For the Deck window: the laptop's rooms list, each Sonos room with its
    group and volume, and which group the Deck plays in."""
    from concurrent.futures import ThreadPoolExecutor
    speakers = sonos_speakers()
    with ThreadPoolExecutor(max_workers=8) as pool:
        volumes = list(pool.map(sonos_speaker_volume, speakers))
    where = deck_read().get("where") or {}
    group = where.get("room") if where.get("kind") == "sonos" else ""
    leads = {s["group"]: s for s in speakers if s["lead"]}
    with ThreadPoolExecutor(max_workers=8) as pool:
        states = dict(zip(leads, pool.map(lambda s: (sonos_call(s["ip"], "AVTransport", "GetTransportInfo", {"InstanceID": 0})
                                                     or {}).get("CurrentTransportState", ""), leads.values())))
    return {"group": group, "rooms": [{"id": s["id"], "name": s["name"], "group": s["group"], "lead": s["lead"],
                                       "volume": v, "here": s["group"] == group,
                                       "busy": s["group"] != group and states.get(s["group"]) in {"PLAYING", "TRANSITIONING"}}
                                      for s, v in zip(speakers, volumes)],
            "bluetooth": bt_rooms()}


# ---- Bluetooth speakers: an Echo, a party speaker, headphones. Paired ones sit
# beside the laptop and the Sonos rooms in the Deck's "Play in"; picking one
# connects it and sends the laptop's sound there (the Deck plays on the
# laptop, as with its own speakers). The Deck's Bluetooth card looks for new
# ones nearby for a few seconds; Add pairs one in pairing mode (no code:
# speakers have none). Ones you didn't add are never kept.

BT_MAC = re.compile(r"[0-9A-F]{2}(:[0-9A-F]{2}){5}")
BT_SCAN_SECONDS = 10


def bt_ctl(*args, timeout=8):
    try:
        done = subprocess.run(["bluetoothctl", *args], capture_output=True, text=True, timeout=timeout,
                              stdin=subprocess.DEVNULL)
        return done.stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def bt_info(mac):
    """One device as bluetoothctl knows it: {mac, name, paired, connected, audio}."""
    text = bt_ctl("info", mac, timeout=4)
    field = lambda key: (re.search(rf"^\s*{key}: (.*)$", text, re.M) or [None, ""])[1].strip()
    klass = field("Class")
    try:
        audio_class = (int(klass, 16) >> 8) & 0x1F == 4
    except ValueError:
        audio_class = False
    audio = field("Icon").startswith("audio") or audio_class or "Audio Sink" in text
    return {"mac": mac, "name": clean_text(field("Alias") or field("Name"), 60), "paired": field("Paired") == "yes",
            "connected": field("Connected") == "yes", "audio": audio, "named": bool(field("Name"))}


def bt_known(which=None):
    """Devices bluetoothctl knows ("Paired", or every one seen lately), each as bt_info."""
    text = bt_ctl("devices", *([which] if which else []))
    macs = [m.group(0) for m in (BT_MAC.search(line) for line in text.splitlines() if line.startswith("Device ")) if m]
    return [bt_info(mac) for mac in dict.fromkeys(macs)]


def bt_sink(mac):
    """The sound output a connected Bluetooth device made, or None."""
    tag = mac.replace(":", "_")
    return next((o for o in audio_outputs()["outputs"] if o["kind"] == "bluetooth" and tag in o["name"]), None)


def bt_rooms():
    """Paired speakers for the Deck's "Play in": each with whether the Deck
    plays through it now and its volume."""
    if not shutil.which("bluetoothctl"):
        return []
    where = deck_read().get("where") or {}
    on_laptop = where.get("kind") != "sonos"
    out = []
    for dev in bt_known("Paired"):
        if not dev["audio"]:
            continue
        sink = bt_sink(dev["mac"]) if dev["connected"] else None
        here = bool(on_laptop and sink and sink["default"])
        out.append({"id": "bt:" + dev["mac"], "name": dev["name"] or dev["mac"], "connected": dev["connected"],
                    "here": here, "volume": sink["volume"] if sink else None})
    return out


def bt_scan():
    """Speakers nearby that aren't paired yet (they show while in pairing mode)."""
    if not shutil.which("bluetoothctl"):
        return {"found": [], "error": "Bluetooth isn't set up on this laptop"}
    bt_ctl("power", "on")
    bt_ctl("--timeout", str(BT_SCAN_SECONDS), "scan", "on", timeout=BT_SCAN_SECONDS + 5)
    found = [d for d in bt_known() if not d["paired"] and d["audio"] and d["named"]]
    return {"found": [{"id": "bt:" + d["mac"], "name": d["name"]} for d in found]}


def bt_pair(mac, settings=None):
    """Add a speaker: pair and trust it (so it reconnects by itself). Playing
    through it is a separate choice (bt_use)."""
    info = bt_info(mac)
    name = info["name"] or "the speaker"
    if not info["paired"]:
        # Pairing only works while the device is still in sight of a scan.
        bt_ctl("--timeout", "4", "scan", "on", timeout=8)
        reply = bt_ctl("--agent", "NoInputNoOutput", "--timeout", "25", "pair", mac, timeout=30)
        if "Pairing successful" not in reply and not bt_info(mac)["paired"]:
            toast(f"Couldn't pair with {name}", "Put it in pairing mode (an Echo: \"Alexa, pair Bluetooth\") and try again",
                  glyph="󰂲")
            sys.exit(f"Couldn't pair with {name}.")
    bt_ctl("trust", mac)
    toast(f"Added {name}", "Choose Play here in the Deck's Bluetooth card to play through it", glyph="󰂱")


def bt_use(mac, settings=None):
    """The laptop's sound goes to this speaker, and the Deck plays on the laptop."""
    info = bt_info(mac)
    name = info["name"] or "the speaker"
    if not info["connected"]:
        bt_ctl("--timeout", "15", "connect", mac, timeout=20)
    sink = None
    for _ in range(20):
        sink = bt_sink(mac)
        if sink:
            break
        time.sleep(0.5)
    if not sink:
        toast(f"Couldn't reach {name}", "Is it switched on and nearby? An Echo may be playing to another phone", glyph="󰂲")
        sys.exit(f"Couldn't connect to {name}.")
    where = deck_read().get("where") or {}
    if where.get("kind") == "sonos":
        deck_where("laptop", settings)
    audio_use(sink["name"])


def audio_off_bluetooth():
    """Back to the laptop's own speakers (or wired headphones) from a Bluetooth one."""
    outputs = audio_outputs()["outputs"]
    current = next((o for o in outputs if o["default"]), None)
    if not current or current["kind"] != "bluetooth":
        return
    own = next((o for o in outputs if o["kind"] != "bluetooth" and o["connected"]), None)
    if own:
        audio_use(own["name"])


def bt_forget(mac, settings=None):
    sink = bt_sink(mac)
    if sink and sink["default"]:
        audio_off_bluetooth()
    bt_ctl("remove", mac)


def deck_join(speaker_id, quiet=False):
    """Add a room to the group the Deck plays in."""
    deck = deck_read()
    lead = deck_where_room(deck)
    if lead is None:
        sys.exit("Play the Deck in a Sonos room first, then add rooms to it.")
    speakers = sonos_speakers()
    speaker = next((s for s in speakers if s["id"] == speaker_id), None)
    if speaker is None:
        sys.exit("That Sonos room isn't there.")
    if speaker["group"] == lead["id"]:
        return False
    party = [s for s in speakers if s["group"] == lead["id"]]
    loudest = max((v for v in map(sonos_speaker_volume, party) if v is not None), default=None)
    volume = sonos_speaker_volume(speaker)
    if loudest is not None and volume is not None and volume > loudest:
        sonos_call(speaker["ip"], "RenderingControl", "SetVolume",
                   {"InstanceID": 0, "Channel": "Master", "DesiredVolume": loudest})
    done = sonos_call(speaker["ip"], "AVTransport", "SetAVTransportURI",
                      {"InstanceID": 0, "CurrentURI": f"x-rincon:{lead['id']}", "CurrentURIMetaData": ""}, timeout=5)
    if done is None:
        sys.exit(f"{speaker['name']} didn't join.")
    if not quiet:
        names = [s["name"] for s in party] + [speaker["name"]]
        title = (deck.get("now") or {}).get("title", "")
        toast(f"{speaker['name']} joined", f"Playing in {' + '.join(names)}" + (f" · {title}" if title else ""),
              art=(deck.get("now") or {}).get("thumb", ""), glyph="󰓃")
    return True


def deck_leave(speaker_id):
    """Take a room out of its group. If it led the group the Deck plays in,
    the next room takes over (queue and all) and the Deck follows."""
    speakers = sonos_speakers()
    speaker = next((s for s in speakers if s["id"] == speaker_id), None)
    if speaker is None:
        sys.exit("That Sonos room isn't there.")
    others = [s for s in speakers if s["group"] == speaker["group"] and s["id"] != speaker["id"]]
    if not others:
        return False
    if speaker["lead"]:
        heir = others[0]
        done = sonos_call(speaker["ip"], "AVTransport", "DelegateGroupCoordinationTo",
                          {"InstanceID": 0, "NewCoordinator": heir["id"], "RejoinGroup": 0}, timeout=6)
        if done is None:
            sys.exit(f"{speaker['name']} couldn't hand the music on.")
        def follow(d):
            where = d.get("where") or {}
            if where.get("kind") == "sonos" and where.get("room") == speaker["id"]:
                d["where"] = {"kind": "sonos", "room": heir["id"]}
        deck_update(follow)
        settings = load()
        if (settings.get("sonos") or {}).get("room") == speaker["id"]:
            settings["sonos"]["room"] = heir["id"]
            sonos_set_target(settings, bool(settings["sonos"].get("on")))
    else:
        if sonos_call(speaker["ip"], "AVTransport", "BecomeCoordinatorOfStandaloneGroup", {"InstanceID": 0}, timeout=5) is None:
            sys.exit(f"{speaker['name']} didn't leave.")
    toast(f"{speaker['name']} left", "Playing in " + " + ".join(s["name"] for s in others), glyph="󰓄")
    return True


def deck_everywhere():
    """Every free room into the Deck's group: one already playing something
    else (a TV, its own music) is left alone."""
    deck = deck_read()
    lead = deck_where_room(deck)
    if lead is None:
        sys.exit("Play the Deck in a Sonos room first.")
    rooms = sonos_rooms()
    # A room busy with something else (the TV, someone's own music) is left alone.
    busy = {r["id"] for r in rooms if r["id"] != lead["id"] and (sonos_call(r["ip"], "AVTransport", "GetTransportInfo",
            {"InstanceID": 0}) or {}).get("CurrentTransportState") in {"PLAYING", "TRANSITIONING"}}
    speakers = sonos_speakers(rooms)
    left = [s["name"] for s in speakers if s["group"] in busy]
    joined = [s for s in speakers if s["group"] != lead["id"] and s["group"] not in busy and deck_join(s["id"], quiet=True)]
    names = [s["name"] for s in sonos_speakers() if s["group"] == lead["id"]]
    toast("Playing everywhere" if joined else "Already everywhere",
          f"{len(names)} rooms" + (f" · left {', '.join(left)} alone: busy playing" if left else ""),
          art=(deck.get("now") or {}).get("thumb", ""), glyph="󰓃")


def deck_laptop_out():
    """What the laptop plays through, for the Deck: {kind, label, volume,
    muted, choices: the wired outputs to pick between}. The one you picked
    is kept: if the system moved the sound (headphones plugged in), it's put back."""
    try:
        outputs = audio_outputs()["outputs"]
    except Exception:
        return None
    pinned = AUDIO_PIN.read_text().strip() if AUDIO_PIN.is_file() else ""
    current = next((o for o in outputs if o["default"]), None)
    if not pinned and current:
        write_atomic(AUDIO_PIN, current["name"] + "\n")      # where it plays now is where it stays
        pinned = current["name"]
    keep = next((o for o in outputs if o["name"] == pinned and o.get("connected", True)), None)
    if keep and current and current["name"] != keep["name"]:
        audio_use(keep["name"], pin=False)
        outputs = audio_outputs()["outputs"]
        current = next((o for o in outputs if o["default"]), None)
    if not current:
        return None
    wired = [o for o in outputs if o.get("connected", True) and o["kind"] != "bluetooth"]
    return {**{k: current[k] for k in ("kind", "label", "volume", "muted")},
            "choices": [{"name": o["name"], "label": o["label"], "kind": o["kind"], "on": o["default"]} for o in wired]
                       if len(wired) > 1 else []}


def deck_laptop_volume(value):
    """Set the laptop's own output (speaker or headphones): 0-100, or +n/-n."""
    value = str(value)
    if not re.fullmatch(r"[+-]?\d{1,3}", value):
        sys.exit("Usage: afterlight deck volume <0-100|+n|-n>")
    level = f"{abs(int(value))}%{value[0]}" if value[0] in "+-" else f"{max(0, min(100, int(value)))}%"
    quiet_out("wpctl", "set-volume", "-l", "1.0", "@DEFAULT_AUDIO_SINK@", level)
    if value[0] != "-" and int(value.lstrip("+")) > 0:
        quiet_out("wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "0")


def deck_room_volume(speaker_id, value):
    if speaker_id == "laptop" or speaker_id.startswith("bt:"):
        deck_laptop_volume(value)        # a Bluetooth speaker the Deck plays through is the laptop's output
        return
    speaker = next((s for s in sonos_speakers() if s["id"] == speaker_id), None)
    if speaker is None or not str(value).isdigit():
        sys.exit("Usage: afterlight deck volume <room id> <0-100>")
    sonos_call(speaker["ip"], "RenderingControl", "SetVolume",
               {"InstanceID": 0, "Channel": "Master", "DesiredVolume": max(0, min(100, int(value)))})


# ---------------------------------------------------------------- plugin copies
# Built-in Omarchy plugins copied into ~/.config with `omarchy plugin clone`
# and changed (popups at the top, the notification filter, workspace names).
# An Omarchy update brings new versions of the originals, so each copy's
# changes are kept as a patch in this repo: `plugins restore` (run by the
# post-update hook) re-applies them on top of the new version.

PLUGINS_DIR = HOME / ".config/omarchy/plugins"
OMARCHY_PLUGINS = Path("/usr/share/omarchy/shell/plugins")
PATCHES = REPO / "system/plugin-patches"


def plugin_copies():
    """{copy id: (copy dir, source id)} for copies of built-in plugins."""
    copies = {}
    for manifest in sorted(PLUGINS_DIR.glob("*/manifest.json")):
        source = (read_json(manifest, {}).get("omarchy") or {}).get("clonedFrom")
        if source:
            copies[manifest.parent.name] = (manifest.parent, source)
    return copies


def plugin_source_dir(source_id):
    """Where Omarchy keeps the original: the folder of its manifest."""
    for manifest in OMARCHY_PLUGINS.rglob("*.json"):
        if manifest.name.endswith("manifest.json") and read_json(manifest, {}).get("id") == source_id:
            return manifest.parent
    return None


def plugin_files(copy_dir):
    return sorted(str(f.relative_to(copy_dir)) for f in copy_dir.rglob("*")
                  if f.is_file() and f.name != "manifest.json" and "__pycache__" not in f.parts)


def file_hash(path):
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else ""


def plugins_save(force=False):
    """Record each copy's changes against the Omarchy version it came from."""
    PATCHES.mkdir(parents=True, exist_ok=True)
    for copy_id, (copy_dir, source_id) in plugin_copies().items():
        src = plugin_source_dir(source_id)
        if not src:
            print(f"{copy_id}: can't find {source_id} in Omarchy; skipped")
            continue
        files = plugin_files(copy_dir)
        old = read_json(PATCHES / f"{copy_id}.json", {})
        if old.get("base") and not force and \
                {rel: file_hash(src / rel) for rel in old.get("files", [])} != old["base"]:
            print(f"{copy_id}: Omarchy's original changed since the last save; run `afterlight plugins restore` first")
            continue
        diff = ""
        for rel in files:
            result = subprocess.run(["diff", "-u", "--label", f"a/{rel}", "--label", f"b/{rel}",
                                     str(src / rel) if (src / rel).is_file() else "/dev/null", str(copy_dir / rel)],
                                    capture_output=True, text=True)
            diff += result.stdout
        (PATCHES / f"{copy_id}.patch").write_text(diff)
        shutil.copy(copy_dir / "manifest.json", PATCHES / f"{copy_id}.manifest")
        base = {"source": source_id, "files": files, "base": {rel: file_hash(src / rel) for rel in files},
                "saved": datetime.date.today().isoformat()}
        (PATCHES / f"{copy_id}.json").write_text(json.dumps(base, indent=2) + "\n")
        print(f"{copy_id}: {diff.count(chr(10) + '@@') + diff.startswith('@@')} change(s) against {source_id}")


def plugin_in_use(copy_id, source_id):
    """Make the shell use the copy, not the original (an update can switch it back)."""
    data = read_json(SHELL_JSON, {})
    if not data:
        return False
    changed = False

    def widgets(node):
        if isinstance(node, dict):
            if "id" in node:
                yield node
            for value in node.values():
                yield from widgets(value)
        elif isinstance(node, list):
            for value in node:
                yield from widgets(value)

    for entry in widgets(data.get("bar", {})):
        if entry.get("id") == source_id:
            entry["id"] = copy_id
            changed = True
    in_bar = any(entry.get("id") == copy_id for entry in widgets(data.get("bar", {})))
    if not in_bar:
        plugins = data.setdefault("plugins", [])
        if not any(isinstance(p, dict) and p.get("id") == copy_id for p in plugins):
            plugins.append({"id": copy_id})
            changed = True
        disabled = data.setdefault("disabledPlugins", [])
        if source_id not in disabled:
            disabled.append(source_id)
            changed = True
    if changed:
        shutil.copy(SHELL_JSON, SHELL_JSON.with_name(f"shell.json.bak-plugins-{int(time.time())}"))
        write_atomic(SHELL_JSON, json.dumps(data, indent=2) + "\n")
    return changed


def plugins_missing():
    """Copies the patches describe that this machine doesn't have yet."""
    return [r.stem for r in sorted(PATCHES.glob("*.json")) if not (PLUGINS_DIR / r.stem / "manifest.json").is_file()]


def plugins_install():
    """Make each missing copy afresh (a new machine): Omarchy's original, our
    patch on top, the manifest renamed, and the shell switched over to it."""
    for copy_id in plugins_missing():
        info = read_json(PATCHES / f"{copy_id}.json", {})
        source_id = info.get("source", "")
        src = plugin_source_dir(source_id)
        if not src:
            raise RuntimeError(f"Omarchy has no {source_id} to copy")
        dest = PLUGINS_DIR / copy_id
        source_manifest = next(m for m in src.glob("*manifest.json") if read_json(m, {}).get("id") == source_id)
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / copy_id
            # Only the files the copy carries: one folder can hold several widgets.
            for rel in info.get("files", []):
                (work / rel).parent.mkdir(parents=True, exist_ok=True)
                if (src / rel).is_file():
                    shutil.copy(src / rel, work / rel)
            shutil.copy(source_manifest, work / "manifest.json")
            result = subprocess.run(["patch", "-p1", "--forward", "--batch", "--no-backup-if-mismatch", "-r", "-",
                                     "-d", str(work), "-i", str(PATCHES / f"{copy_id}.patch")],
                                    capture_output=True, text=True)
            if result.returncode:
                raise RuntimeError(f"{copy_id}: Omarchy's {source_id} changed too much for the saved changes")
            manifest = read_json(PATCHES / f"{copy_id}.manifest", {}) or read_json(work / "manifest.json", {})
            manifest["id"] = copy_id
            if not (PATCHES / f"{copy_id}.manifest").is_file():
                manifest["name"] = "My " + manifest.get("name", source_id)
            manifest.setdefault("omarchy", {})["clonedFrom"] = source_id
            (work / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(work, dest)
        info["base"] = {rel: file_hash(src / rel) for rel in info.get("files", [])}
        (PATCHES / f"{copy_id}.json").write_text(json.dumps(info, indent=2) + "\n")
        plugin_in_use(copy_id, source_id)


def plugins_restore(quiet=False):
    """After an Omarchy update: put each copy's changes on the new version."""
    report, problems = [], []
    copies = plugin_copies()
    for record in sorted(PATCHES.glob("*.json")):
        copy_id = record.stem
        info = read_json(record, {})
        patch = PATCHES / f"{copy_id}.patch"
        source_id = info.get("source", "")
        src = plugin_source_dir(source_id)
        if not src or not patch.is_file():
            problems.append(f"{copy_id}: Omarchy no longer has {source_id}")
            continue
        copy_dir = copies.get(copy_id, (PLUGINS_DIR / copy_id, source_id))[0]
        if not copy_dir.is_dir():
            problems.append(f"{copy_id}: your copy is missing (restore it from the dotfiles backup)")
            continue
        files = info.get("files", [])
        now = {rel: file_hash(src / rel) for rel in files}
        if now == info.get("base"):
            if plugin_in_use(copy_id, source_id):
                report.append(f"{copy_id}: switched back to your copy")
            continue
        # Omarchy changed the original: start from its new version, add ours.
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            for rel in files:
                (work / rel).parent.mkdir(parents=True, exist_ok=True)
                if (src / rel).is_file():
                    shutil.copy(src / rel, work / rel)
            result = subprocess.run(["patch", "-p1", "--forward", "--batch", "--no-backup-if-mismatch", "-r", "-",
                                     "-d", str(work), "-i", str(patch)], capture_output=True, text=True)
            if result.returncode:
                problems.append(f"{copy_id}: Omarchy changed {source_id} too much to re-apply your changes; "
                                f"your old copy is still in use")
                continue
            backup = PLUGINS_DIR.parent / f"plugin-backups/{copy_id}-{int(time.time())}"
            shutil.copytree(copy_dir, backup)
            for rel in files:
                (copy_dir / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(work / rel, copy_dir / rel)
            # Pick up any new files the original gained.
            for extra in src.rglob("*"):
                rel = str(extra.relative_to(src))
                if extra.is_file() and not extra.name.endswith("manifest.json") and rel not in files \
                        and src.joinpath("manifest.json").is_file():
                    (copy_dir / rel).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy(extra, copy_dir / rel)
        info["base"] = now
        info["restored"] = datetime.date.today().isoformat()
        record.write_text(json.dumps(info, indent=2) + "\n")
        plugin_in_use(copy_id, source_id)
        report.append(f"{copy_id}: your changes re-applied to Omarchy's new {source_id}")
    for line in report + problems:
        print(line)
    if (report or problems) and not quiet:
        run("omarchy-notification-send", "--app-name", "Baseline", "-u", "critical" if problems else "low",
            "Your Omarchy plugin copies", "\n".join(report + problems))
    return not problems


def plugins_status(as_json=False):
    rows = []
    for record in sorted(PATCHES.glob("*.json")):
        info = read_json(record, {})
        src = plugin_source_dir(info.get("source", ""))
        same = bool(src) and {rel: file_hash(src / rel) for rel in info.get("files", [])} == info.get("base")
        rows.append({"id": record.stem, "name": record.stem.split(".", 1)[-1], "source": info.get("source"),
                     "current": same, "restored": info.get("restored") or info.get("saved")})
    if as_json:
        print(json.dumps({"copies": rows, "behind": sum(not r["current"] for r in rows)}))
        return
    for r in rows:
        print(f"{r['id']}: from {r['source']}, "
              + ("Omarchy's original unchanged" if r["current"] else "Omarchy's original has changed: run afterlight plugins restore"))


# ---------------------------------------------------------------- your coding and chat apps

APPS_LUA = CONFIG / "hypr/baseline_apps.lua"
# Built-in choices for workspace 3 (code) and 4 (chat): a window class to pin
# there, and how to start it at login. "custom" ones come from settings.
APP_CHOICES = {
    "coding": {
        "t3code": {"name": "T3 Code", "class": "^com[.]t3tools[.]T3Code$",
                   "launch": str(HOME / ".local/share/t3code/T3-Code.AppImage")},
        "none": {"name": "None"},
    },
    "chat": {
        "grok": {"name": "Grok Bot", "class": "^grok-bot$", "launch": "grok-bot"},
        "none": {"name": "None"},
    },
}
APP_WORKSPACE = {"coding": "3", "chat": "4"}


def app_choices(settings, role):
    choices = dict(APP_CHOICES[role])
    custom = (settings.get("apps", {}).get("custom") or {}).get(role)
    if custom and custom.get("class"):
        choices["custom"] = {"name": custom.get("name") or "Custom", "class": custom["class"],
                             "launch": custom.get("launch", "")}
    return choices


def app_chosen(settings, role):
    choices = app_choices(settings, role)
    key = settings.get("apps", {}).get(role, "")
    return key if key in choices else next(iter(choices))


def apps_lua_text(settings):
    lines = ["-- Written by `afterlight apps` (Baseline > Setup > Apps): the apps that own",
             "-- the code and chat workspaces, and start there at login.", ""]
    for role in ("coding", "chat"):
        app = app_choices(settings, role)[app_chosen(settings, role)]
        if not app.get("class"):
            lines.append(f"-- {role}: none")
            continue
        lines.append(f"-- {role}: {app['name']}")
        lines.append(f"o.window({{ class = {json.dumps(app['class'])} }}, {{ workspace = \"{APP_WORKSPACE[role]}\" }})")
        if app.get("launch"):
            lines.append(f"o.launch_on_start({json.dumps(app['launch'])})")
    # The Deck's second deck, for mixing Beatport songs: a window of the
    # Baseline add-on's own, out of sight on a workspace of its own (Chrome
    # still plays it), big enough for Beatport's full page.
    lines.append("-- the Deck's second deck (mixing): out of sight, without taking focus")
    lines.append(f"o.window({{ class = \"^chrome-{chrome_extension_id()}-Default$\" }}, "
                 f"{{ workspace = \"special:{MIX_WORKSPACE} silent\", float = true, size = {{ 1280, 900 }} }})")
    return "\n".join(lines) + "\n"


def write_apps(settings):
    text = apps_lua_text(settings)
    if APPS_LUA.is_file() and APPS_LUA.read_text() == text:
        return False
    write_atomic(APPS_LUA, text)
    return True


def apps_state(settings):
    return {role: {"chosen": app_chosen(settings, role),
                   "choices": [{"id": k, "name": v["name"]} for k, v in app_choices(settings, role).items()]}
            for role in ("coding", "chat")}


# ---------------------------------------------------------------- built-in looks' pictures

def look_pictures(look_id=None):
    """Download the built-in looks' pictures from their original sites (the
    repo holds only their links, in pictures.json). Skips any already here."""
    got = missing = 0
    for i in [look_id] if look_id else look_ids():
        info = look_info(i)
        if not info["builtin"]:
            continue
        for entry in fetchable_pictures(info):
            target = info["dir"] / "backgrounds" / entry["file"]
            if target.is_file():
                continue
            if fetch_picture(entry["image"], target):
                got += 1
            else:
                missing += 1
    return got, missing


def fetchable_pictures(info):
    """A built-in look's pictures.json entries that can be downloaded: a safe
    file name and a source that allows it (stock sites are left out)."""
    return [e for e in read_list(info["dir"] / "pictures.json")
            if re.fullmatch(r"[a-z0-9][a-z0-9.-]{0,60}\.(jpe?g|png|webp)", str(e.get("file", "")))
            and ".." not in e["file"] and shareable(e)[0]]


def look_pictures_missing():
    return [f"{i}/{e['file']}" for i in look_ids() if look_info(i)["builtin"]
            for e in fetchable_pictures(look_info(i))
            if not (look_info(i)["dir"] / "backgrounds" / e["file"]).is_file()]


# ---------------------------------------------------------------- health: check & repair

# Everything Baseline puts into the system, so one command can tell whether an
# Omarchy update (or a refresh) has knocked any of it out, and put it back.
BAR_REF = REPO / "system/shell/baseline.json"
HOOKS = CONFIG / "omarchy/hooks"
SYSTEMD_USER = CONFIG / "systemd/user"
HEALTH = STATE.parent / "health.json"
UDEV_RULE = Path("/etc/udev/rules.d/99-afterlight-charge-limit.rules")
# Lets Beatport (and the other music sites) play in the Deck's second deck,
# which opens without a click, so the mixes can start on their own.
AUTOPLAY_POLICY = Path("/etc/opt/chrome/policies/managed/baseline-autoplay.json")
CHROME_POLICY = Path("/etc/opt/chrome/policies/managed/color.json")
# Hook names from before the rename, removed when their replacement goes in.
OLD_HOOKS = (HOOKS / "post-boot.d/afterlight-boot", HOOKS / "post-update.d/restore-plugin-copies",
             HOOKS / "theme-set.d/afterlight-t3-neon")


def append_text(path, text):
    with path.open("a") as handle:
        handle.write(text)


def repo_links():
    """Every link from the system into the repo: (where, what it points at, label)."""
    links = [
        (LOCAL_BIN / "afterlight", REPO / "bin/afterlight", "afterlight command"),
        (LOCAL_BIN / "afterlight-mode", REPO / "system/bin/afterlight-mode", "Mode helper"),
        (LOCAL_BIN / "afterlight-wallpaper", REPO / "system/bin/afterlight-wallpaper", "Wallpaper helper"),
        (LOCAL_BIN / "baseline-volume", REPO / "system/bin/baseline-volume", "Volume keys helper"),
        (LOCAL_BIN / "baseline-media", REPO / "system/bin/baseline-media", "Media keys helper"),
        (PLUGINS_DIR / "mortalfish.baseline", REPO / "plugin/mortalfish.baseline", "Baseline plugin"),
        (CONFIG / "hypr/home.lua", REPO / "system/hypr/home.lua", "Workspaces and window rules"),
        (HOOKS / "post-boot.d/baseline-boot", REPO / "system/hooks/baseline-boot", "Boot hook"),
        (HOOKS / "post-update.d/baseline-repair", REPO / "system/hooks/baseline-repair", "Update hook"),
        (HOOKS / "theme-set.d/baseline-theme", REPO / "system/hooks/baseline-theme", "Theme hook"),
        (CONFIG / "wireplumber/wireplumber.conf.d/afterlight-honour-chosen-sink.conf",
         REPO / "system/wireplumber/conf.d/afterlight-honour-chosen-sink.conf", "Audio output rule"),
        (HOME / ".local/share/wireplumber/scripts/afterlight",
         REPO / "system/wireplumber/scripts/afterlight", "Audio output script"),
        (CONFIG / "omarchy/branding/screensaver.txt", REPO / "system/branding/screensaver.txt", "Screensaver text"),
    ]
    for unit in ("afterlight-morning.service", "afterlight-morning.timer", "afterlight-mouse.service",
                 "afterlight-mode.service"):
        links.append((SYSTEMD_USER / unit, REPO / "system/systemd" / unit, unit))
    return links


def linked(link, target):
    """Does this path lead to the repo's file, directly or through a linked folder?"""
    return link.absolute() != target.absolute() and link.exists() and link.resolve() == target.resolve()


def relink(link, target):
    # A path whose folder is itself a link into the repo must never be
    # replaced: that would overwrite the repo's own file with a link to itself.
    if link.parent.resolve().is_relative_to(REPO.resolve()):
        raise RuntimeError(f"{link.parent} already leads into the repo; not touching it")
    link.parent.mkdir(parents=True, exist_ok=True)
    if link.exists() and not link.is_symlink():
        link.rename(link.with_name(f"{link.name}.bak-{int(time.time())}"))
    link.unlink(missing_ok=True)
    link.symlink_to(target)


CHROME_HOST = CONFIG / "google-chrome/NativeMessagingHosts/com.mortalfish.baseline_beatport.json"


def chrome_extension_id(folder=None):
    """The ID Chrome gives an unpacked extension: from its folder's path."""
    digest = hashlib.sha256(str(folder or REPO / "chrome/beatport-baseline").encode()).hexdigest()[:32]
    return "".join(chr(ord("a") + int(c, 16)) for c in digest)


def chrome_host_wanted():
    return {"name": "com.mortalfish.baseline_beatport", "description": "Baseline for Beatport bridge",
            "path": str(REPO / "chrome/native/beatport-host.py"), "type": "stdio",
            "allowed_origins": [f"chrome-extension://{chrome_extension_id()}/"]}


def chrome_host_write():
    CHROME_HOST.parent.mkdir(parents=True, exist_ok=True)
    write_atomic(CHROME_HOST, json.dumps(chrome_host_wanted(), indent=2) + "\n")


def bar_reference():
    return read_json(BAR_REF, {})


def bar_now():
    data = read_json(SHELL_JSON, {})
    bar = data.get("bar", {})
    return {"bar": {"layout": bar.get("layout"), "position": bar.get("position")},
            "plugins": data.get("plugins"), "disabledPlugins": data.get("disabledPlugins")}


def bar_restore():
    ref, data = bar_reference(), read_json(SHELL_JSON, {})
    if not ref or not data:
        return
    shutil.copy(SHELL_JSON, SHELL_JSON.with_name(f"shell.json.bak-baseline-{int(time.time())}"))
    data.setdefault("bar", {}).update(ref["bar"])
    data["plugins"], data["disabledPlugins"] = ref["plugins"], ref["disabledPlugins"]
    write_atomic(SHELL_JSON, json.dumps(data, indent=2) + "\n")


def bar_keep():
    """The bar as it is now becomes the one repair puts back."""
    write_atomic(BAR_REF, json.dumps(bar_now(), indent=2) + "\n")


def unit_state(unit):
    return out("systemctl", "--user", "is-enabled", unit), out("systemctl", "--user", "is-active", unit)


def health_checks(settings):
    """(id, group, label, ok, detail, fix) for each part. fix is a function, "sudo"
    for what needs the password (done in a terminal), or None to just report."""
    checks = []

    def add(cid, group, label, ok, detail="", fix=None):
        checks.append((cid, group, label, bool(ok), detail, fix))

    # Links into the repo.
    for link, target, label in repo_links():
        add(f"link:{link.name}", "links", label, linked(link, target),
            "" if linked(link, target) else f"{link} should link to {target}",
            lambda link=link, target=target: (relink(link, target),
                                              link.suffix == ".lua" and "hypr" in link.parts and run("hyprctl", "reload")))
    stale = [h for h in OLD_HOOKS if h.exists() or h.is_symlink()]
    add("hooks:old", "links", "Old hook names cleared", not stale, ", ".join(h.name for h in stale),
        lambda: [h.unlink(missing_ok=True) for h in stale])
    themes_ok = all(linked(THEMES / slug, (look_info(i)["dir"] / MODE_FOLDERS[m]) if MODE_FOLDERS[m] else look_info(i)["dir"])
                    for i in look_ids() for m, slug in look_info(i)["slugs"].items())
    add("looks", "links", f"{len(look_ids())} looks in Omarchy's themes", themes_ok,
        "" if themes_ok else "a look's theme folders are missing", install_looks)

    # The desktop.
    hypr = CONFIG / "hypr/hyprland.lua"
    required = hypr.is_file() and re.search(r'^\s*require\("hypr\.home"\)', hypr.read_text(), flags=re.M)
    add("hypr:home", "desktop", "Hyprland loads the workspace rules", required,
        "" if required else "hyprland.lua no longer requires hypr.home",
        lambda: (append_text(hypr, '\n-- Baseline: home workspaces, window rules, mouse buttons\nrequire("hypr.home")\n'),
                 run("hyprctl", "reload")))
    add("hypr:apps", "desktop", "Coding and chat app workspaces", APPS_LUA.is_file() and APPS_LUA.read_text() == apps_lua_text(settings),
        "", lambda: (write_apps(settings), run("hyprctl", "reload")))
    add("hypr:mouse", "desktop", "Mouse button bindings", MOUSE_LUA.is_file(), "" if MOUSE_LUA.is_file() else "mouse.lua missing",
        lambda: (write_mouse(settings), run("hyprctl", "reload")))
    errors = out("hyprctl", "configerrors")
    errors = "" if not errors or errors.strip().lower() in {"", "no errors"} else errors.strip().splitlines()[0]
    add("hypr:errors", "desktop", "Hyprland config has no errors", not errors, errors)

    # The bar.
    ref = bar_reference()
    add("bar", "bar", "Bar layout", not ref or bar_now() == ref,
        "" if not ref or bar_now() == ref else "differs from the saved layout (repair puts it back, or keep the new one)",
        bar_restore)
    rows = []
    for record in sorted(PATCHES.glob("*.json")):
        info = read_json(record, {})
        src = plugin_source_dir(info.get("source", ""))
        same = bool(src) and {rel: file_hash(src / rel) for rel in info.get("files", [])} == info.get("base")
        rows.append((record.stem, same))
    missing = plugins_missing()
    add("copies:made", "bar", "Plugin copies present", not missing,
        ("missing: " + ", ".join(missing)) if missing else "", plugins_install)
    behind = [r[0].split(".", 1)[-1] for r in rows if not r[1] and r[0] not in missing]
    add("copies", "bar", "Plugin copies on Omarchy's current versions", not behind,
        ("Omarchy changed: " + ", ".join(behind)) if behind else ", ".join(r[0].split(".", 1)[-1] for r in rows),
        lambda: plugins_restore(quiet=True))

    # Services.
    wanted = [("afterlight-mouse.service", True), ("afterlight-morning.timer", True)]
    if settings["schedule"]["auto"]:
        wanted.append(("afterlight-mode.timer", True))
    for unit, active in wanted:
        enabled, running = unit_state(unit)
        ok = enabled == "enabled" and (running == "active" or not active)
        add(f"unit:{unit}", "services", unit.rsplit(".", 1)[0].replace("afterlight-", "").title()
            + (" daemon" if unit.endswith("service") else " timer"), ok, "" if ok else f"{enabled or 'missing'}, {running}",
            lambda unit=unit: (run("systemctl", "--user", "daemon-reload"),
                               run("systemctl", "--user", "enable", "--now", unit)))

    # The look reaching other apps.
    theme = current_slug()
    ours = theme.startswith("afterlight")
    colours = read_colors(STATE_HOME / "omarchy/current/theme/colors.toml") if ours else {}
    starship = CONFIG / "starship.toml"
    prompt_ok = not ours or (starship.is_file() and f'accent = "{colours.get("accent")}"' in starship.read_text()
                             and re.search(r'^palette\s*=\s*"baseline"', starship.read_text(), flags=re.M))
    add("prompt", "look", "Terminal prompt in the look's colours", prompt_ok, "", prompt_palette)
    t3 = HOME / ".t3/userdata/themes/omarchy.json"
    t3_ok = not ours or not t3.is_file() or T3_MARK_START in t3.read_text()
    add("t3", "look", "T3 Code neon layer", t3_ok, "", lambda: t3_neon(theme))
    policy = read_json(CHROME_POLICY, {}) if CHROME_POLICY.is_file() else {}
    chrome_ok = not ours or policy.get("BrowserThemeColor", "").lower() == colours.get("accent", "").lower()
    add("chrome", "look", "Chrome's colour", chrome_ok,
        "" if chrome_ok else f"Chrome has {policy.get('BrowserThemeColor', 'none')}", lambda: run("omarchy-theme-set-browser"))

    # OmaRelay (voice control), installed from its own checkout.
    relay = omarelay_dir()
    if relay:
        checked = run("python3", str(relay / "install.py"), "--check")
        add("omarelay", "services", "OmaRelay voice control", checked and checked.returncode == 0,
            "" if checked and checked.returncode == 0 else "installed copy differs from its checkout",
            lambda: run("python3", str(relay / "install.py")))
    # The built-in looks' pictures, downloaded from their links.
    absent = look_pictures_missing()
    add("pictures", "look", "Pictures for the built-in looks", not absent,
        f"{len(absent)} not downloaded yet" if absent else "", lambda: look_pictures())
    # Looks added from the catalog (fetched again on a new machine).
    gone = [i for i in settings.get("catalog", {}).get("installed", {}) if f"c-{i}" not in look_ids()]
    add("catalog", "look", "Looks from the catalog", not gone, ("missing: " + ", ".join(gone)) if gone else "",
        lambda: [catalog_add(load(), i, settings["catalog"]["installed"][i].get("pictures", True)) for i in gone])

    # The bridge Chrome's "Baseline for Beatport" add-on talks to (the add-on
    # itself is loaded by hand: chrome://extensions, Load unpacked).
    host_ok = read_json(CHROME_HOST, {}) == chrome_host_wanted()
    add("chrome:host", "look", "Chrome add-on bridge registered", host_ok,
        "" if host_ok else "points at the wrong place or extension", chrome_host_write)
    # The add-on running in Chrome is the repo's version (it reloads itself
    # when asked, from 1.12.2; older ones need ↻ in chrome://extensions once).
    have, want = addon_version(), addon_wanted()
    add("chrome:addon", "look", "Chrome add-on up to date", have in (None, want),
        "" if have in (None, want) else f"running {have}, the repo has {want}", addon_reload)

    # Needs the password: done in a terminal.
    rule = REPO / "system/udev/99-afterlight-charge-limit.rules"
    udev_ok = UDEV_RULE.is_file() and UDEV_RULE.read_text() == rule.read_text()
    add("udev", "system", "Charge limit permission", udev_ok, "" if udev_ok else "udev rule missing or changed", "sudo")
    policy = REPO / "system/chrome/baseline-autoplay.json"
    policy_ok = AUTOPLAY_POLICY.is_file() and AUTOPLAY_POLICY.read_text() == policy.read_text()
    add("chrome:autoplay", "system", "Chrome may start the Deck's mixes", policy_ok,
        "" if policy_ok else "autoplay policy missing or changed", "sudo")
    add("openrgb", "system", "OpenRGB for the mouse lights", shutil.which("openrgb"),
        "" if shutil.which("openrgb") else "openrgb isn't installed", "sudo")
    return checks


def health_run(settings, fix=False, quiet=False):
    checks = health_checks(settings)
    fixed, failed = [], []
    if fix:
        for cid, group, label, ok, detail, how in checks:
            if ok or not callable(how):
                continue
            if quiet and cid == "chrome":
                continue    # its policy write can ask for a password; leave it for the button
            try:
                how()
                fixed.append(label)
            except Exception as error:   # one broken part shouldn't stop the rest
                failed.append(f"{label}: {error}")
        if fixed:
            checks = health_checks(settings)
    rows = [{"id": c[0], "group": c[1], "label": c[2], "ok": c[3], "detail": c[4],
             "fix": "sudo" if c[5] == "sudo" else ("auto" if callable(c[5]) else None)} for c in checks]
    result = {"checked": datetime.datetime.now().isoformat(timespec="minutes"), "checks": rows,
              "failing": sum(not r["ok"] for r in rows), "fixed": fixed, "errors": failed,
              "sudo": any(not r["ok"] and r["fix"] == "sudo" for r in rows)}
    HEALTH.parent.mkdir(parents=True, exist_ok=True)
    write_atomic(HEALTH, json.dumps(result, indent=2) + "\n")
    if quiet and (fixed or result["failing"]):
        lines = ([f"Put back: {', '.join(fixed)}"] if fixed else []) \
            + [f"Needs you: {r['label']}" for r in rows if not r["ok"]]
        run("omarchy-notification-send", "--app-name", "Baseline", "-u", "critical" if result["failing"] else "low",
            "Baseline check", "\n".join(lines))
    return result


def health_system():
    """The parts that need the password, run in a terminal so sudo can ask."""
    rule = REPO / "system/udev/99-afterlight-charge-limit.rules"
    script = (f"echo 'Baseline: repairing the system parts (asks for your password)'; "
              f"sudo install -m 0644 {shlex.quote(str(rule))} {UDEV_RULE} && "
              "sudo udevadm control --reload && sudo udevadm trigger --subsystem-match=power_supply; "
              f"sudo install -D -m 0644 {shlex.quote(str(REPO / 'system/chrome/baseline-autoplay.json'))} {AUTOPLAY_POLICY}; "
              "command -v openrgb >/dev/null || sudo pacman -S --needed openrgb; "
              f"{shlex.quote(str(LOCAL_BIN / 'afterlight'))} repair >/dev/null; echo; read -rp 'Done. Press Enter to close.'")
    subprocess.Popen(["xdg-terminal-exec", "--title=Baseline repair", "bash", "-c", script],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


def health_print(result):
    for group in ("links", "desktop", "bar", "services", "look", "system"):
        for r in [r for r in result["checks"] if r["group"] == group]:
            print(f"{'ok ' if r['ok'] else 'XX '} {group:9} {r['label']}" + (f"  ({r['detail']})" if r["detail"] and not r["ok"] else ""))
    for label in result["fixed"]:
        print(f"put back: {label}")
    for error in result["errors"]:
        print(f"failed: {error}")


# ---------------------------------------------------------------- the mouse

MOUSE_LUA = CONFIG / "hypr/mouse.lua"
MOUSE_GLOB = "usb-Razer_Razer_Basilisk_V3*"
LOCAL_BIN = HOME / ".local/bin"
# What a button can do: (press, release) shell commands, release None for a tap.
MOUSE_ACTIONS = {
    "default": (None, None),
    "dictate": ("superwhisper start", "superwhisper stop"),
    "dictateToggle": ("superwhisper record", None),
    "voice": (f"{LOCAL_BIN}/omarchy-voice-nav start", f"{LOCAL_BIN}/omarchy-voice-nav stop"),
    "compose": (f"{LOCAL_BIN}/omarchy-voice-nav compose", None),
    "playPause": (f"{LOCAL_BIN}/afterlight media toggle", None),
    "next": (f"{LOCAL_BIN}/afterlight media next", None),
    "previous": (f"{LOCAL_BIN}/afterlight media previous", None),
    "workspacePrev": ("hyprctl dispatch 'hl.dsp.focus({ workspace = \"m-1\" })'", None),
    "workspaceNext": ("hyprctl dispatch 'hl.dsp.focus({ workspace = \"m+1\" })'", None),
    "screenshot": ("omarchy capture screenshot", None),
}
# The side buttons, which Hyprland binds. The slow-down button and the wheel
# tilt are read from the mouse itself by `afterlight mouse daemon`: the first
# sends no click, and a Hyprland tilt binding would also catch the touchpad's
# sideways scrolling.
MOUSE_KEYS = {"rear": "mouse:275", "front": "mouse:276"}
MOUSE_BUTTONS = ("sniper", "front", "rear", "tiltLeft", "tiltRight")
# A tilt is a scroll, with no release: only tap actions fit it.
TILTS = {"tiltLeft", "tiltRight"}
# The lights, in the order OpenRGB lists the zones, and what each can show.
MOUSE_ZONES = ("logo", "wheel", "strip")
MOUSE_COLOURS = {"orange": "accent", "blue": "cyan", "red": "red", "white": None, "off": None}


def mouse_hidraw(interface="if01"):
    name = f"{MOUSE_GLOB}-{interface}-hidraw" if interface else f"{MOUSE_GLOB}-hidraw"
    found = sorted(Path("/dev/input/by-id").glob(name))
    return found[0] if found else None


def write_mouse(settings):
    """Hyprland bindings for the side buttons, from settings."""
    lines = ["-- Written by `afterlight mouse` from settings.json; change it in Baseline > System > Mouse."]
    for button, key in MOUSE_KEYS.items():
        action = settings["mouse"].get(button, "default")
        press, release = MOUSE_ACTIONS.get(action, (None, None))
        if not press:
            continue
        label = f"Mouse {button}: {action}"
        if release:
            lines.append(f"o.bind_hold({json.dumps(key)}, {json.dumps(label)}, {json.dumps(press)}, "
                         f"{json.dumps(label + ' (release)')}, {json.dumps(release)})")
        else:
            lines.append(f"o.bind({json.dumps(key)}, {json.dumps(label)}, {json.dumps(press)})")
    text = "\n".join(lines) + "\n"
    try:
        if MOUSE_LUA.read_text() == text:
            return False
    except OSError:
        pass
    write_atomic(MOUSE_LUA, text)
    return True


def mouse_colours(settings, mode):
    """Each light's colour as hex: the Day theme's colour, pushed towards full
    colour by `strength` (LEDs wash pale tints out), dimmed for the mode."""
    m = settings["mouse"]
    theme = palette("day")
    brightness = m.get("brightness" + mode.capitalize(), 100) / 100 if mode in SLUGS else 1
    result = {}
    for zone in MOUSE_ZONES:
        name = m.get(zone, "off")
        if name == "off":
            rgb = (0, 0, 0)
        elif name == "white":
            rgb = (1, 1, 1)
        else:
            hexa = theme.get(MOUSE_COLOURS[name]) or {"accent": "#f29a4a", "cyan": "#6db5b9", "red": "#e5675d"}[MOUSE_COLOURS[name]]
            r, g, b = (int(hexa[i:i + 2], 16) / 255 for i in (1, 3, 5))
            h, sat, _ = colorsys.rgb_to_hsv(r, g, b)
            sat = sat + (1 - sat) * float(m.get("strength", 0.8))
            rgb = colorsys.hsv_to_rgb(h, sat, 1.0)
        result[zone] = "".join(f"{round(c * brightness * 255):02x}" for c in rgb)
    return result


def mouse_light(settings, mode=None):
    """The mouse lit in the theme's colours for the mode."""
    if not mouse_hidraw("if03") or not shutil.which("openrgb"):
        return False
    mode = mode or current_mode()
    if not settings["mouse"]["lighting"]:
        args = ["-m", "Off"]
    else:
        colours = mouse_colours(settings, mode)
        args = ["-m", "Direct", "-c", ",".join(colours[z] for z in MOUSE_ZONES)]
    result = run("openrgb", "--noautoconnect", "-d", "Basilisk", *args)
    return bool(result and result.returncode == 0)


def mouse_status(settings):
    m = settings["mouse"]
    mode = current_mode()
    return {"connected": mouse_hidraw() is not None, "buttons": {b: m.get(b, "default") for b in MOUSE_BUTTONS},
            "lighting": m["lighting"], "actions": list(MOUSE_ACTIONS), "tapOnly": sorted(TILTS),
            "holds": [a for a, (_, release) in MOUSE_ACTIONS.items() if release],
            "zones": {z: m.get(z, "off") for z in MOUSE_ZONES}, "colourNames": list(MOUSE_COLOURS),
            "strength": m.get("strength", 0.8),
            "brightness": {k: m.get("brightness" + k.capitalize(), 100) for k in ("day", "night", "saver")},
            "mode": mode, "now": {z: "#" + c for z, c in mouse_colours(settings, mode).items()}}


def mouse_daemon():
    """Run the slow-down button's and the wheel tilt's actions, and light the
    mouse whenever it's plugged in.

    The slow-down button sends no click: holding it drops the mouse to its
    sniper speed, which it reports on its second interface (05 02 <dpi x>
    <dpi y>), and letting go puts the speed back. The tilt is the third byte
    (sideways scroll, signed) of the mouse's own reports; reading them here
    leaves the touchpad's sideways scrolling alone."""
    def spawn(command):
        if command:
            subprocess.Popen(command, shell=True, start_new_session=True,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def action(button):
        return MOUSE_ACTIONS.get(load()["mouse"].get(button, "default"), (None, None))

    while True:
        side, main = mouse_hidraw("if01"), mouse_hidraw("")
        if not side or not main:
            time.sleep(3)
            continue
        time.sleep(1)   # let the other interfaces settle before lighting it
        mouse_light(load())
        try:
            fds = {os.open(side, os.O_RDONLY): "side", os.open(main, os.O_RDONLY): "main"}
        except OSError:
            time.sleep(3)
            continue
        held_release, normal = None, None
        last_tilt, last_fire = 0.0, 0.0
        try:
            while True:
                ready, _, _ = select.select(list(fds), [], [])
                for fd in ready:
                    data = os.read(fd, 64)
                    if not data:
                        raise OSError("unplugged")
                    if fds[fd] == "main":
                        if len(data) < 3 or data[2] == 0:
                            continue
                        # A held tilt repeats: act once, then again only every
                        # half second while it stays held.
                        now = time.monotonic()
                        fresh = now - last_tilt > 0.25
                        last_tilt = now
                        if fresh or now - last_fire > 0.5:
                            last_fire = now
                            spawn(action("tiltLeft" if data[2] >= 0x80 else "tiltRight")[0])
                        continue
                    if len(data) < 6 or data[0] != 0x05 or data[1] != 0x02:
                        continue
                    dpi = data[2] << 8 | data[3]
                    if dpi == normal and held_release is None:
                        continue
                    # Lower than the speed it was at is the button going down
                    # (or, until a first report, the default sniper speed).
                    if held_release is None and (dpi < normal if normal is not None else dpi <= 400):
                        press, release = action("sniper")
                        spawn(press)
                        held_release = release or ""
                        continue
                    if held_release is not None:
                        spawn(held_release)
                        held_release = None
                    normal = dpi
        except OSError:
            pass
        finally:
            for fd in fds:
                os.close(fd)
            if held_release:
                spawn(held_release)

# ---------------------------------------------------------------- bar rescue

SHELL_JSON = HOME / ".config/omarchy/shell.json"
RESCUE_WIDGETS = {"center": [{"id": "omarchy.clock"}], "right": [{"id": "omarchy.power"}]}


def bar_rescue(on):
    """Put Omarchy's own clock and battery back (for when Baseline won't load),
    or take them away again."""
    data = json.loads(SHELL_JSON.read_text())
    layout = data["bar"]["layout"]
    shutil.copy(SHELL_JSON, SHELL_JSON.with_name(f"shell.json.bak.{int(time.time())}"))
    for section, widgets in RESCUE_WIDGETS.items():
        current = [w for w in layout.get(section, []) if w.get("id") not in {x["id"] for x in widgets}]
        layout[section] = current + widgets if on else current
    write_atomic(SHELL_JSON, json.dumps(data, indent=2) + "\n")


# ---------------------------------------------------------------- focus scene

def pause_media():
    names = [line.split()[0] for line in quiet_out("busctl", "--user", "list", "--no-legend").splitlines()
             if line.startswith("org.mpris.MediaPlayer2.")]
    for name in names:
        quiet_out("busctl", "--user", "call", name, "/org/mpris/MediaPlayer2",
                  "org.mpris.MediaPlayer2.Player", "Pause")


def focus(settings, want):
    """Focus: do not disturb, plain black, Night, music paused. Off puts the
    first three back as they were (music stays paused)."""
    state = load_state()
    saved = state.get("focus")
    on = (saved is None) if want == "toggle" else want == "on"
    if on and saved is None:
        state["focus"] = {"dnd": quiet_out("omarchy-shell", "notifications", "isDnd").strip() == "on",
                          "black": bool(settings["wallpapers"].get("black")), "mode": current_mode()}
        save_state(state)
        quiet_out("omarchy-shell", "notifications", "setDnd", "on")
        pause_media()
        if current_mode() not in {"night", "other"}:
            set_mode(settings, "night")
        wallpaper_black(settings, "on")
        run("omarchy-osd", "-i", "󰽥", "-m", "Focus on")
    elif not on and saved is not None:
        state.pop("focus", None)
        save_state(state)
        quiet_out("omarchy-shell", "notifications", "setDnd", "on" if saved.get("dnd") else "off")
        if not saved.get("black"):
            settings["wallpapers"]["black"] = False
            save(settings)
        if saved.get("mode") in {"day", "saver"} and current_mode() != saved["mode"]:
            set_mode(settings, saved["mode"])
        elif not saved.get("black"):
            wallpaper_next(settings, shuffle=True)
        run("omarchy-osd", "-i", "󰖨", "-m", "Focus off")


# ---------------------------------------------------------------- morning check

def morning(settings):
    """One notification each morning: update, GitHub, agent limits, reminders."""
    lines = []
    today = datetime.date.today().isoformat()
    for reminder in settings.get("reminders", []):
        if reminder.get("from", "") <= today <= reminder.get("until", "9999"):
            lines.append("󰀦  " + reminder.get("text", ""))
    try:
        if subprocess.run(["omarchy-update-available"], capture_output=True, timeout=60).returncode == 0:
            lines.append("󰚰  An Omarchy update is ready")
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        gh = json.loads(quiet_out("python3", "-I", "-B", str(REPO / "plugin/mortalfish.baseline/github.py"), timeout=40))
        if gh.get("ok"):
            reviews, notes = len(gh.get("reviews", [])), gh.get("notifications", 0)
            if reviews or notes:
                parts = ([f"{reviews} review{'s' if reviews != 1 else ''}"] if reviews else []) + \
                        ([f"{notes} notification{'s' if notes != 1 else ''}"] if notes else [])
                lines.append("󰊤  GitHub: " + ", ".join(parts))
    except ValueError:
        pass
    try:
        usage = []
        quiet_out("omarchy-agent-usage-update", "--limits-only", "claude", "codex", "grok", timeout=60)
        for provider in json.loads(quiet_out("omarchy", "agent", "account", "list", "--json", timeout=30)):
            account = next((a for a in provider.get("accounts", []) if a.get("active")), None)
            if account and account.get("signedIn"):
                peak = max((l.get("percent", 0) for l in account.get("limits", [])), default=0)
                usage.append(f"{provider['name']} {round(peak * 100)}%")
            elif account:
                usage.append(f"{provider['name']} signed out")
        if usage:
            lines.append("󰚩  " + " · ".join(usage))
    except (ValueError, KeyError, TypeError):
        pass
    # Beatport open but the add-on silent: Chrome has dropped it before.
    if beatport_windows() and beatport_bridge({"type": "tabs"}, timeout=5) is None:
        lines.append("󰎈  Beatport add-on isn't running: Load unpacked in chrome://extensions, "
                     "folder ~/Projects/baseline/chrome/beatport-baseline")
    waiting = [i for i in liked_list() if not i.get("added")]
    if waiting:
        lines.append(f"󰋑  {len(waiting)} liked track{'s' if len(waiting) != 1 else ''} not in <3 yet (Baseline › Player)")
    worth = [l for l in lines if not l.startswith("󰚩")]
    headline = "Good morning" if not worth else f"Good morning · {len(worth)} to look at"
    run("omarchy-notification-send", "--app-name", "Baseline", "-u", "low", headline,
        "\n".join(lines) or "All clear")


BATTERY = Path("/sys/class/power_supply/qcom-battmgr-bat")


def read_sys(name):
    try:
        return (BATTERY / name).read_text().strip()
    except OSError:
        return ""


def battery_status(settings):
    full, design = read_sys("energy_full"), read_sys("energy_full_design")
    health = round(100 * int(full) / int(design)) if full.isdigit() and design.isdigit() and int(design) else None
    end = read_sys("charge_control_end_threshold")
    writable = os.access(BATTERY / "charge_control_end_threshold", os.W_OK)
    return {"health": health, "limit": settings["battery"]["limit"], "limitPercent": settings["battery"]["limitPercent"],
            "end": int(end) if end.isdigit() else None, "canLimit": writable}


def battery_apply(settings):
    """Write the chosen charge limit to the firmware (100 = no limit)."""
    target = settings["battery"]["limitPercent"] if settings["battery"]["limit"] else 100
    try:
        (BATTERY / "charge_control_end_threshold").write_text(f"{target}\n")
    except OSError as error:
        sys.exit(f"Couldn't set the charge limit: {error.strerror}")


# ---------------------------------------------------------------- main

# ---------------------------------------------------------------- before and after: snapshot and uninstall

# The installer takes a snapshot of everything Baseline is about to change,
# before it changes anything; `afterlight uninstall` puts it all back.
BEFORE = HOME / ".local/share/baseline-before"
BASELINE_PACKAGES = ("python", "imagemagick", "rsync", "patch", "diffutils", "starship", "openrgb", "cava")
# The apps the installer adds when missing: how to tell, and how to take one off.
BASELINE_APPS = {
    "T3 Code": (lambda: (HOME / ".local/share/t3code/T3-Code.AppImage").exists(), "omarchy remove ai t3 code"),
    "Grok Bot": (lambda: bool(shutil.which("grok-bot")), "omarchy remove ai grok bot"),
    "Superwhisper": (lambda: bool(shutil.which("superwhisper")), "omarchy remove dictation superwhisper"),
    "Google Chrome": (lambda: bool(shutil.which("google-chrome-stable")), "omarchy remove browser chrome"),
}
THEME_NAME = STATE_HOME / "omarchy/current/theme.name"
SERVICES = ("afterlight-mouse.service", "afterlight-mode.timer", "afterlight-mode.service",
            "afterlight-morning.timer", "afterlight-morning.service")


def dotfile_paths():
    """Settings the installer may restore from a dotfiles backup."""
    return [CONFIG / f"hypr/{name}" for name in ("bindings.lua", "input.lua", "looknfeel.lua", "autostart.lua",
                                                 "hyprsunset.conf")] + [
        CONFIG / "omarchy/extensions", CONFIG / "foot", CONFIG / "mimeapps.list", CONFIG / "chrome-flags.conf",
        PLUGINS_DIR / "mortalfish.calendar",
        PLUGINS_DIR / "mortalfish.focus"]


def baseline_data():
    """Baseline's own settings, state, your looks and caches: none of it exists before."""
    return [SETTINGS.parent, STATE.parent, HOME / ".local/share/baseline", HOME / ".cache/afterlight",
            HOME / ".cache/baseline"]


def managed_paths():
    """Every path Baseline links, writes or replaces (no path inside another)."""
    paths = [link for link, _, _ in repo_links()]
    paths += [CONFIG / "hypr/hyprland.lua", APPS_LUA, MOUSE_LUA, SHELL_JSON, CONFIG / "starship.toml", TIMER,
              CHROME_HOST]
    paths += [PLUGINS_DIR / name for name in ("mortalfish.notifications", "mortalfish.osd", "mortalfish.workspaces")]
    paths += dotfile_paths() + baseline_data()
    unique = list(dict.fromkeys(Path(os.path.abspath(p)) for p in paths))
    return [p for p in unique if not any(other != p and p.is_relative_to(other) for other in unique)]


def kept_copy(path):
    return BEFORE / "files" / str(path).lstrip("/")


def snapshot(added=()):
    """Record how things are before Baseline goes in. Only the first snapshot
    counts, and none is taken once Baseline is already installed."""
    if (BEFORE / "manifest.json").is_file():
        return "kept"
    if any(link.is_symlink() and linked(link, target) for link, target, _ in repo_links()):
        return "installed"
    entries = []
    for path in managed_paths():
        entry = {"path": str(path)}
        if path.is_symlink():
            entry.update(kind="link", target=os.readlink(path))
        elif path.is_dir():
            shutil.copytree(path, kept_copy(path), symlinks=True)
            entry["kind"] = "dir"
        elif path.is_file():
            kept_copy(path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, kept_copy(path))
            entry["kind"] = "file"
        else:
            entry["kind"] = "absent"
        entries.append(entry)
    present = lambda p: (r := run("pacman", "-Q", p)) is not None and r.returncode == 0
    manifest = {
        "taken": int(time.time()),
        "omarchy": out("omarchy", "version"),
        "theme": THEME_NAME.read_text().strip() if THEME_NAME.is_file() else "",
        "themes": sorted(p.name for p in THEMES.iterdir()) if THEMES.is_dir() else [],
        "backgrounds": sorted(p.name for p in USER_BG.iterdir()) if USER_BG.is_dir() else [],
        "packages": {p: present(p) and p not in added for p in BASELINE_PACKAGES},
        "apps": {name: check() for name, (check, _) in BASELINE_APPS.items()},
        "udev": UDEV_RULE.exists(),
        "autoplay": AUTOPLAY_POLICY.exists(),
        "entries": entries,
    }
    write_atomic(BEFORE / "manifest.json", json.dumps(manifest, indent=2) + "\n")
    return "taken"


def strip_line(path, pattern):
    if path.is_file() and not path.is_symlink():
        text = path.read_text()
        kept = "".join(line for line in text.splitlines(True) if not re.search(pattern, line))
        if kept != text:
            write_atomic(path, kept)
            return True
    return False


def uninstall_plan():
    """What uninstall would do, without doing it: (path, action) pairs."""
    manifest = read_json(BEFORE / "manifest.json", {})
    before = {e["path"]: e for e in manifest.get("entries", [])}
    plan = []
    for path in managed_paths():
        entry = before.get(str(path))
        here = path.exists() or path.is_symlink()
        if path == CONFIG / "hypr/hyprland.lua":
            plan.append((path, "remove Baseline's line"))
        elif entry and entry["kind"] != "absent":
            plan.append((path, f"put back as it was ({entry['kind']})"))
        elif here and not entry and path in dotfile_paths():
            continue    # no snapshot: your own settings stay as they are
        elif here and not entry and path == CONFIG / "starship.toml":
            plan.append((path, "Omarchy's default"))
        elif here and not entry and path == SHELL_JSON:
            plan.append((path, "Omarchy's default bar"))
        elif here and not entry and path == CONFIG / "omarchy/branding/screensaver.txt":
            plan.append((path, "Omarchy's default screensaver"))
        elif here:
            plan.append((path, "remove"))
    return manifest, plan


def uninstall(dry=False, remove_packages=False):
    """Take Baseline off and put back what was there before. Everything
    removed or replaced is moved to a folder, never deleted."""
    manifest, plan = uninstall_plan()
    archive = HOME / f".local/share/baseline-removed-{datetime.datetime.now():%Y%m%d-%H%M%S}"
    stash = lambda p: (archive / str(p).lstrip("/"))
    themes = [p for p in THEMES.iterdir() if p.is_symlink() and p.name not in manifest.get("themes", [])
              and (p.resolve().is_relative_to(REPO.resolve())
                   or p.resolve().is_relative_to((HOME / ".local/share/baseline").resolve()))] \
        if THEMES.is_dir() else []
    slugs = {s for i in look_ids() for s in look_info(i)["slugs"].values()}
    backgrounds = [p for p in USER_BG.iterdir() if p.name in slugs and p.name not in manifest.get("backgrounds", [])] \
        if USER_BG.is_dir() else []
    theme = manifest.get("theme") or ""
    if not theme or theme in slugs or not (THEMES / theme).exists() and not out("omarchy", "theme", "dir", theme):
        theme = "tokyo-night"
    added = [p for p, had in manifest.get("packages", {}).items() if not had]
    apps = [(name, command) for name, (check, command) in BASELINE_APPS.items()
            if manifest and not manifest.get("apps", {}).get(name, True) and check()]
    udev = UDEV_RULE.exists() and not manifest.get("udev", False)
    autoplay = AUTOPLAY_POLICY.exists() and not manifest.get("autoplay", False)

    print("Baseline uninstall" + (" (dry run: nothing changes)" if dry else ""))
    print("  snapshot from " + (datetime.datetime.fromtimestamp(manifest["taken"]).strftime("%Y-%m-%d %H:%M")
                                if manifest else "none: falling back to Omarchy's defaults"))
    for path, action in plan:
        print(f"  {action:32} {str(path).replace(str(HOME), '~')}")
    print(f"  {'remove':32} {len(themes)} look themes, {len(backgrounds)} wallpaper folders")
    print(f"  {'switch theme to':32} {theme}")
    print(f"  {'stop':32} " + ", ".join(SERVICES))
    if udev:
        print(f"  {'remove (password)':32} {UDEV_RULE}")
    if autoplay:
        print(f"  {'remove (password)':32} {AUTOPLAY_POLICY}")
    if dry:
        return plan

    run("systemctl", "--user", "disable", "--now", *SERVICES)
    for path, action in plan:
        here = path.exists() or path.is_symlink()
        if action == "remove Baseline's line":
            strip_line(path, r'require\("hypr\.home"\)')
            continue
        if here:
            if path.is_symlink() and linked(path, path.resolve()) and path.resolve().is_relative_to(REPO.resolve()):
                path.unlink()      # a link into the repo: nothing to keep
            else:
                stash(path).parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(path), stash(path))
        entry = next((e for e in manifest.get("entries", []) if e["path"] == str(path)), None)
        if entry and entry["kind"] == "link":
            path.parent.mkdir(parents=True, exist_ok=True)
            path.symlink_to(entry["target"])
        elif entry and entry["kind"] == "file":
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(kept_copy(path), path)
        elif entry and entry["kind"] == "dir":
            shutil.copytree(kept_copy(path), path, symlinks=True)
        elif action == "Omarchy's default":
            run("omarchy", "refresh", "config", "starship.toml")
        elif action == "Omarchy's default bar":
            run("omarchy", "refresh", "config", "omarchy/shell.json")
        elif action == "Omarchy's default screensaver":
            omarchy = Path(os.environ.get("OMARCHY_PATH") or "/usr/share/omarchy")
            if (omarchy / "logo.txt").is_file():
                shutil.copy2(omarchy / "logo.txt", path)
    # Copies repair made (<name>.bak-<time>) since the snapshot go too.
    for path in managed_paths():
        for copy in path.parent.glob(path.name + ".bak-*") if path.parent.is_dir() else []:
            stamp = copy.name.rsplit("-", 1)[-1]
            if stamp.isdigit() and int(stamp) >= manifest.get("taken", 0):
                stash(copy).parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(copy), stash(copy))
    # Back to the theme you had, now Baseline's theme hook is gone; then
    # take the looks out of Omarchy's theme list.
    run("omarchy", "theme", "set", theme)
    for link in themes:
        link.unlink()
    for folder in backgrounds:
        stash(folder).parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(folder), stash(folder))
    t3 = HOME / ".t3/userdata/themes/omarchy.json"
    data = read_json(t3, {})
    if T3_MARK_START in data.get("css", ""):
        data["css"] = re.sub(re.escape(T3_MARK_START) + r".*?" + re.escape(T3_MARK_END) + r"\n?", "", data["css"],
                             flags=re.S)
        write_atomic(t3, json.dumps(data, indent=2) + "\n")
    if udev:
        if sys.stdin.isatty():
            subprocess.run(["sudo", "rm", "-f", str(UDEV_RULE)])
            subprocess.run(["sudo", "udevadm", "control", "--reload"])
        else:
            print(f"Remove the charge-limit rule yourself: sudo rm {UDEV_RULE}")
    if autoplay:
        if sys.stdin.isatty():
            subprocess.run(["sudo", "rm", "-f", str(AUTOPLAY_POLICY)])
        else:
            print(f"Remove Chrome's autoplay policy yourself: sudo rm {AUTOPLAY_POLICY}")
    if remove_packages and added:
        run("omarchy", "pkg", "drop", *added, quiet=False)
    # The snapshot goes with the rest, so a later install takes a fresh one.
    if BEFORE.exists():
        stash(BEFORE).parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(BEFORE), stash(BEFORE))
    run("hyprctl", "reload")
    run("omarchy", "restart", "shell")

    print("\nBaseline is off.")
    if archive.exists():
        print(f"  Everything it removed or replaced is in {str(archive).replace(str(HOME), '~')}")
    if added and not remove_packages:
        print("  Packages it added (kept): " + ", ".join(added) + "  -> afterlight uninstall --packages, or omarchy pkg drop")
    for name, command in apps:
        print(f"  {name} was installed with Baseline; to remove it (and its data): {command}")
    print(f"  The checkout is still at {str(REPO).replace(str(HOME), '~')}: delete it when you like.")
    print("  If you loaded the Chrome add-on, remove it in chrome://extensions.")
    print("  OmaRelay has its own: python3 install.py --uninstall in its checkout.")
    print("  Log out and back in to finish.")
    return plan


def main(argv):
    # These run before settings are read, so they leave no trace of their own.
    if argv[:1] == ["snapshot"]:
        added = next((a.split("=", 1)[1].split(",") for a in argv[1:] if a.startswith("--added=")), [])
        print({"taken": "Snapshot taken: afterlight uninstall can put everything back.",
               "kept": "Keeping the first snapshot.",
               "installed": "Baseline is already installed here, so there's no before to record."}[snapshot(added)])
        return
    if argv[:1] == ["uninstall"]:
        dry = "--dry-run" in argv
        if not dry and "--yes" not in argv:
            uninstall(dry=True)
            if not sys.stdin.isatty() or input("\nTake Baseline off? [y/N] ").strip().lower() != "y":
                return
        uninstall(dry=dry, remove_packages="--packages" in argv)
        return
    settings = load()
    use_look(settings["look"])
    command = argv[0] if argv else "state"
    args = argv[1:]

    lock_path = STATE.parent / "lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a") as lock:
        # Read-only and network-bound commands don't hold the lock (a slow
        # GitHub shouldn't freeze the panel); `share` saves only the author.
        if command not in {"state", "agents", "audio", "quick", "wifi", "bt", "media", "updates", "share", "check", "sonos",
                           "deck", "music", "applemusic", "toast"} \
                and not (command == "mouse" and args[:1] in (["daemon"], ["status"])) \
                and not (command == "catalog" and args[:1] in ([], ["list"])):
            fcntl.flock(lock, fcntl.LOCK_EX)

        if command == "state":
            print(json.dumps(panel_state(settings)))
        elif command == "mode":
            want = args[0] if args else "toggle"
            mode = current_mode()
            if want == "status":
                print(mode)
            elif want == "auto":
                auto_mode(settings)
            elif want == "toggle":
                # Out of Saver goes to whatever the clock says; otherwise flip.
                if mode == "saver":
                    set_mode(settings, period_now(settings))
                else:
                    set_mode(settings, "day" if mode == "night" else "night")
            elif want in SLUGS:
                set_mode(settings, want)
            else:
                sys.exit("Usage: afterlight mode [day|night|saver|toggle|auto|status]")
        elif command == "wallpaper":
            action = args[0] if args else "next"
            if action == "next":
                wallpaper_next(settings)
            elif action == "shuffle":
                wallpaper_next(settings, shuffle=True)
            elif action == "set" and len(args) == 2:
                wallpaper_set(settings, args[1])
            elif action == "black" and len(args) <= 2 and (args[1:] or ["toggle"])[0] in {"on", "off", "toggle"}:
                wallpaper_black(settings, (args[1:] or ["toggle"])[0])
            elif action == "toggle" and len(args) == 3:
                toggle_wallpaper(settings, args[1], args[2])
            elif action in {"add", "paste"}:
                # --looks a,b: which looks the new pictures join (for Day).
                looks, rest = None, []
                it = iter(args[1:])
                for arg in it:
                    if arg == "--looks":
                        looks = [l for l in next(it, "").split(",") if l in look_ids()] or None
                    else:
                        rest.append(arg)
                if action == "paste":
                    paste_wallpaper(settings, looks)
                elif rest:
                    for source in rest:
                        add_wallpaper(settings, source, looks)
                else:
                    sys.exit("Usage: afterlight wallpaper add <file|url>... [--looks a,b]")
            elif action == "remove" and len(args) == 2:
                remove_wallpaper(settings, args[1])
            else:
                sys.exit("Usage: afterlight wallpaper [next|shuffle|set <id>|black [on|off|toggle]|toggle <id> day|night|add <file|url>...|paste|remove <id>]")
        elif command == "set" and len(args) == 2:
            try:
                value = json.loads(args[1])
            except ValueError:
                value = args[1]
            keys = set_path(settings, args[0], value)
            save(settings)
            apply_change(settings, keys)
        elif command == "bar" and len(args) == 1 and args[0] in {"glassy", "opaque", "none"}:
            run("omarchy-bar", "background", args[0])
            # Leaving Saver puts back this choice rather than the one before it.
            state = load_state()
            if state.get("saverRestore"):
                state["saverRestore"]["bar"] = args[0]
                save_state(state)
        elif command == "agents":
            action = args[0] if args else "report"
            if action == "report":
                print(json.dumps(agents_report(settings)))
            elif action == "open" and len(args) == 2:
                open_thread(args[1])
            else:
                sys.exit("Usage: afterlight agents [report|open <thread id>]")
        elif command == "audio":
            action = args[0] if args else "list"
            if action == "list":
                print(json.dumps({**audio_outputs(), **sound_extras()}))
            elif action == "use" and len(args) == 2:
                audio_use(args[1])
            elif action == "swap":
                audio_swap()
            else:
                sys.exit("Usage: afterlight audio [list|use <sink name>|swap]")
        elif command == "sonos":
            action = args[0] if args else "state"
            if action == "state":
                print(json.dumps(sonos_state(settings)))
            elif action == "rooms":
                print(json.dumps(sonos_rooms(refresh="--find" in args)))
            elif action == "use" and len(args) == 2:
                sonos_use(settings, args[1])
            elif action == "off":
                sonos_set_target(settings, False)
                deck_follow("")
                if "--quiet" not in args:
                    where_toast()
            elif action == "volume" and len(args) >= 2:
                sonos_volume(settings, args[1], osd="--osd" in args)
            elif action in {"play", "pause", "toggle", "next", "previous"}:
                sonos_transport(settings, action)
            elif action == "send" and len(args) <= 2:
                sonos_send(settings, args[1] if len(args) == 2 else "")
            else:
                sys.exit("Usage: afterlight sonos [state|rooms|use <room id>|off|volume <n|+n|-n|raise|lower|mute-toggle>"
                         " [--osd]|play|pause|toggle|next|previous|send [room id]]")
        elif command == "wifi":
            wifi_command(args)
        elif command == "bt":
            bt_command(args)
        elif command == "beatport":
            action = args[0] if args else ""
            if action in {"open", "play"} and len(args) == 2:
                beatport_open(args[1], play=action == "play")
            elif action == "press" and len(args) == 2 and BEATPORT_URL.match(args[1]):
                # The Deck's Beatport song: press its page's own Play. Chrome only
                # lets a page start sound after a real click in it since it loaded.
                if not beatport_press_play(args[1], wait=10, first="/track/" in args[1]):
                    toast("Beatport needs a click", "Press Play in the Beatport window once; Chrome won't let it start on its own until you do",
                          glyph="󰀦")
            elif action == "resume":
                if not beatport_resume():
                    run("omarchy-osd", "-i", "󰀦", "-m", "Nothing to play yet: pick a chart or playlist")
                    sys.exit("Nothing to play.")
                print("Playing")
            elif action == "say" and len(args) >= 2:
                beatport_say(settings, " ".join(args[1:]))
            elif action == "pin":
                beatport_pin_clipboard(settings)
            elif action == "check" and len(args) >= 2:
                # Do these links exist? Fetched by the extension, not shown.
                print(json.dumps(beatport_bridge({"type": "check", "urls": args[1:]}, timeout=60), indent=2))
            elif action == "page" and len(args) == 2:
                # Debugging: send one bridge.js op (JSON) to the open Beatport page.
                print(json.dumps(beatport_bridge({"type": "page", "op": json.loads(args[1])}, timeout=15), indent=2))
            elif action == "unpin" and len(args) == 2:
                settings["beatport"]["pins"] = [p for p in settings["beatport"]["pins"] if p["url"] != args[1]]
                save(settings)
            else:
                sys.exit("Usage: afterlight beatport [open <url>|play <url>|pin|unpin <url>|say <words>|resume|check <url>...|page <json>]")
        elif command == "media":
            action = args[0] if args else ""
            if action not in {"play", "pause", "toggle", "next", "previous"}:
                sys.exit("Usage: afterlight media [play|pause|toggle|next|previous]")
            how = media_command(action)
            if not how:
                sys.exit(1)
            if how == "restarted":
                print("Restarted")   # the last chart, playlist or result, with its own OSD
                return
            print({"play": "Playing", "pause": "Paused", "toggle": "Done", "next": "Next track",
                   "previous": "Previous track"}[action])
        elif command == "plugins":
            action = args[0] if args else "status"
            if action == "save":
                plugins_save(force="--force" in args)
            elif action == "restore":
                if not plugins_restore(quiet="--quiet" in args):
                    sys.exit(1)
            elif action == "status":
                plugins_status(as_json="--json" in args)
            else:
                sys.exit("Usage: afterlight plugins [status [--json]|save [--force]|restore [--quiet]]")
        elif command == "ytmusic":
            action = args[0] if args else ""
            if action == "search" and len(args) >= 2:
                print(json.dumps(ytm_search(" ".join(args[1:]))))
            elif action == "play" and len(args) == 2:
                ytm_play(json.loads(args[1]))
            elif action == "say" and len(args) >= 2:
                ytm_say(" ".join(args[1:]))
            elif action == "playlists":
                print(json.dumps(ytm_playlists(refresh=len(args) > 1 and args[1] == "refresh")))
            else:
                sys.exit("Usage: afterlight ytmusic [search <words>|play <item json>|say <words>|playlists [refresh]]")
        elif command == "toast" and 1 <= len(args) <= 3:
            # A music message in the bar's popup: afterlight toast <title> [detail] [glyph]
            toast(args[0], args[1] if len(args) > 1 else "", glyph=args[2] if len(args) > 2 else "󰜟")
        elif command == "deck":
            deck_command(settings, args)
        elif command == "music":
            action = args[0] if args else ""
            if action == "suggest" and len(args) >= 3 and args[1] in {"ytmusic", "applemusic"}:
                # Suggestions for a search typed in the Player tab (no playing).
                query = " ".join(args[2:])
                items = am_search(query) if args[1] == "applemusic" else ytm_search(query)
                suggest(args[1], query, items, open_tab=False)
            elif action == "grok" and len(args) >= 3 and args[1] in {"ytmusic", "applemusic"}:
                grok_suggest(args[1], " ".join(args[2:]))
            elif action == "clear":
                SUGGEST.unlink(missing_ok=True)
            else:
                sys.exit("Usage: afterlight music [suggest|grok] ytmusic|applemusic <words> | clear")
        elif command == "applemusic":
            action = args[0] if args else ""
            if action == "search" and len(args) >= 2:
                print(json.dumps(am_search(" ".join(args[1:]))))
            elif action == "play" and len(args) == 2:
                am_play(json.loads(args[1]))
            elif action == "say" and len(args) >= 2:
                am_say(" ".join(args[1:]))
            elif action == "now":
                print(json.dumps(am_now()))
            else:
                sys.exit("Usage: afterlight applemusic [search <words>|play <item json>|say <words>|now]")
        elif command == "like":
            action = args[0] if args else "now"
            if action == "now":
                like_current()
            elif action == "list":
                print(json.dumps({"items": liked_list(), "current": playing_track()}))
            elif action == "add" and len(args) == 2:
                like_add(args[1])
            elif action in {"added", "unadded", "remove"} and len(args) == 2:
                like_update(args[1], action)
            else:
                sys.exit("Usage: afterlight like [now|list|added <id>|unadded <id>|remove <id>]")
        elif command == "bar" and args[:1] in (["rescue"], ["restore"]):
            bar_rescue(args[0] == "rescue")
        elif command == "morning":
            morning(settings)
        elif command == "focus":
            action = args[0] if args else "toggle"
            if action == "status":
                print(json.dumps({"on": "focus" in load_state()}))
            elif action in {"on", "off", "toggle"}:
                focus(settings, action)
            else:
                sys.exit("Usage: afterlight focus [on|off|toggle|status]")
        elif command == "battery":
            action = args[0] if args else "status"
            if action == "status":
                print(json.dumps(battery_status(settings)))
            elif action == "limit" and len(args) == 2 and args[1] in {"on", "off"}:
                settings["battery"]["limit"] = args[1] == "on"
                save(settings)
                battery_apply(settings)
            elif action == "apply":
                battery_apply(settings)
            else:
                sys.exit("Usage: afterlight battery [status|limit on|off|apply]")
        elif command == "t3-neon":
            t3_neon(args[0] if args else current_slug())
            prompt_palette()
        elif command == "prompt":
            prompt_palette()
        elif command == "looks" and args[:1] == ["backup"]:
            print("backed up" if looks_backup(args[1] if len(args) > 1 else "Looks: backup") else "nothing to back up")
        elif command == "catalog":
            action = args[0] if args else "list"
            if action == "list":
                print(json.dumps(catalog_list(settings, force="--refresh" in args)))
            elif action in {"add", "update"} and len(args) >= 2:
                keep = catalog_installed(settings).get(args[1], {}).get("pictures", True)
                catalog_add(settings, args[1], with_pictures=keep if action == "update" else "--no-pictures" not in args)
            elif action == "remove" and len(args) == 2:
                catalog_remove(settings, args[1])
            else:
                sys.exit("Usage: afterlight catalog [list [--refresh]|add <id> [--no-pictures]|update <id>|remove <id>]")
        elif command == "share" and args:
            author = next((a.split("=", 1)[1] for a in args if a.startswith("--author=")), "")
            if "--preview" in args:
                print(json.dumps(share_preview(settings, args[0], author)))
            else:
                include = next((a.split("=", 1)[1] for a in args if a.startswith("--include=")), "")
                share_look(settings, args[0], author, [i for i in include.split(",") if i])
        elif command == "apps":
            if args[:1] == ["set"] and len(args) == 3 and args[1] in APP_CHOICES:
                if args[2] not in app_choices(settings, args[1]):
                    sys.exit(f"Choose one of: {', '.join(app_choices(settings, args[1]))}")
                settings["apps"][args[1]] = args[2]
                save(settings)
                if write_apps(settings):
                    run("hyprctl", "reload")
            elif args[:1] == ["custom"] and len(args) == 5 and args[1] in APP_CHOICES:
                settings["apps"].setdefault("custom", {})[args[1]] = {"name": args[2][:40], "class": args[3], "launch": args[4]}
                settings["apps"][args[1]] = "custom"
                save(settings)
                if write_apps(settings):
                    run("hyprctl", "reload")
            elif not args:
                print(json.dumps(apps_state(settings)))
            else:
                sys.exit("Usage: afterlight apps [set coding|chat <id> | custom coding|chat <name> <class regex> <command>]")
        elif command == "pictures":
            got, missing = look_pictures(args[0] if args else None)
            print(f"downloaded {got}" + (f", {missing} couldn't be fetched" if missing else ""))
        elif command == "updates":
            print(json.dumps(updates_state(fetch="--fetch" in args)))
        elif command == "update":
            update_all(settings)
            if addon_version() not in (None, addon_wanted()):
                addon_reload()
        elif command == "voice" and args[:1] in (["install"], ["status"]) and args[1:] in ([], ["robot"]):
            if args[0] == "install":
                print("ready" if voice_install(args[1] if args[1:] else "kokoro") else "couldn't install the voice")
            else:
                print(json.dumps({"voices": [v[0] for v in voices_ready()], "using": deck_voice_name(deck_read())}))
        elif command == "addon" and args[:1] in (["version"], ["reload"]):
            if args[0] == "reload":
                print("reloaded" if addon_reload(force=True) else "couldn't: press ↻ on the add-on in chrome://extensions")
            else:
                print(json.dumps({"running": addon_version(), "repo": addon_wanted()}))
        elif command == "check":
            result = health_run(settings)
            print(json.dumps(result)) if "--json" in args else health_print(result)
        elif command == "repair":
            if args and args[0] == "--system":
                health_system()
            elif args and args[0] == "--keep-bar":
                bar_keep()
                health_run(settings)
            else:
                result = health_run(settings, fix=True, quiet="--quiet" in args)
                print(json.dumps(result)) if "--json" in args else health_print(result)
        elif command == "library":
            print(json.dumps(library_state(settings)))
        elif command == "assign" and len(args) == 4 and args[3] in {"on", "off"}:
            assign(settings, args[0], args[1], args[2], args[3] == "on")
        elif command == "look":
            action = args[0] if args else "list"
            if action == "list":
                print(json.dumps({"look": settings["look"], "looks": looks_state()}))
            elif action in {"next", "previous"}:
                ids = look_ids()
                at = ids.index(settings["look"]) if settings["look"] in ids else 0
                set_look(settings, ids[(at + (1 if action == "next" else -1)) % len(ids)])
            elif action == "set" and len(args) == 2:
                set_look(settings, args[1])
            elif action == "install":
                install_looks()
            elif action == "show" and len(args) == 2:
                print(json.dumps(look_detail(args[1])))
            elif action == "save" and len(args) == 2:
                save_look(settings, json.loads(args[1]))
            elif action == "derive" and len(args) == 2:
                print(json.dumps(derive_palette(json.loads(args[1]))))
            elif action == "inspire" and len(args) == 2:
                source = by_id().get(args[1], {}).get("path") or args[1]
                if source.startswith("file://"):
                    from urllib.parse import unquote, urlparse
                    source = unquote(urlparse(source).path)
                if not Path(source).expanduser().is_file():
                    sys.exit("No such picture.")
                found = image_palette(Path(source).expanduser())
                found["palette"] = derive_palette(found)
                print(json.dumps(found))
            elif action == "delete" and len(args) == 2:
                delete_look(settings, args[1])
            elif action == "build" and len(args) == 2:
                build_look(args[1])
                install_looks()
            else:
                sys.exit("Usage: afterlight look [list|set <id>|next|previous|show <id>|save <json>|derive <json>|inspire <picture>|delete <id>|install|build <id>]")
        elif command == "mouse":
            action = args[0] if args else "status"
            if action == "status":
                print(json.dumps(mouse_status(settings)))
            elif action == "light":
                if not mouse_light(settings):
                    sys.exit("No Razer mouse (or OpenRGB) found")
            elif action == "bind":
                write_mouse(settings)
                run("hyprctl", "reload")
            elif action == "daemon":
                lock.close()
                mouse_daemon()
            else:
                sys.exit("Usage: afterlight mouse [status|light|bind|daemon]")
        elif command == "quick":
            print(json.dumps(quick_state()))
        elif command == "sync":
            save(settings)
            write_tweaks(settings)
            write_timer(settings)
            write_mouse(settings)
            sync_wallpapers(settings)
            reload_hyprland()
        else:
            print(__doc__.strip())
            sys.exit(1)


if __name__ == "__main__":
    main(sys.argv[1:])
