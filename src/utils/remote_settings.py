"""Settings changes queued on GitHub, picked up on a mounted wake.

While the Inky is in a mount the web UI never starts, so settings are changed by
editing remote/pending_settings.json in the repo and pushing it. On each mounted wake,
once Wi-Fi is up, the Pi fetches that file. If its contents differ from the last
file it applied, it merges the values into device.json before the playlist runs.

The repo is public: never put API keys or other secrets in the file.

File format (every section is optional):
{
  "note": "free text, ignored",
  "device":    {"plugin_cycle_interval_seconds": 1800, "image_settings": {"contrast": 1.2}},
  "library":   [{"name": "Weather", "settings": {"sceneTheme": "chesapeake", "customTitle": null}}],
  "mounts":    {"011": {"name": "Office", "shows": "Weather", "wake": {"cycle_minutes": 30}},
                "101": null},
  "playlists": [{"name": "Default", "start_time": "07:00"}],
  "plugins":   [{"playlist": "Default", "instance": "Clock", "settings": {...}}]
}
"device" dicts are merged key by key. In "library" and "plugins" settings, null removes
the key; a "library" entry with a "plugin_id" that isn't in the Library yet is added.
"mounts" keys are the reed bits in A0A1A2 order, 0 = magnet present; null removes the
mount, and "wake" is merged key by key (enabled, start, end, cycle_minutes, timezone).
Several mounts may show the same Library item. An old-style value naming a playlist
({"011": "Weather"}) copies that playlist's plugin into the Library and shows it.
"playlists" and "plugins" edit the upstream (unmounted) playlists.
If an update changes the mount the Inky is in, it takes effect on that same wake.
"""
import copy
import hashlib
import json
import logging
import os
from datetime import datetime, timezone

import requests

try:
    from . import mount_library
except ImportError:  # run as a script (the snapshot CLI): src/utils is on the path
    import mount_library

logger = logging.getLogger(__name__)

DEFAULT_URL = ("https://api.github.com/repos/Jackson8195/InkyPi/contents/"
               "remote/pending_settings.json?ref=my-edits")
STATE_FILE = os.path.join(os.path.dirname(__file__), "..", "config", "remote_settings_state.json")

# Managed by the app itself; changing them from a file would corrupt state.
_PROTECTED_DEVICE_KEYS = {"playlist_config", "refresh_info", "library", "mounts"}
# Upstream playlists only; battery-mode wake times live on the mounts.
PLAYLIST_FIELDS = {"start_time", "end_time"}


def fetch(url, timeout=5):
    """Return the file's text, or None if it is missing or unreachable."""
    resp = requests.get(url, timeout=timeout, headers={
        "Accept": "application/vnd.github.raw",  # API returns the file itself, not base64 JSON
        "User-Agent": "InkyPi",
    })
    if resp.status_code == 404:
        return None
    resp.raise_for_status()
    return resp.text


def _load_state(state_file):
    try:
        with open(state_file, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _save_state(state_file, state):
    tmp = state_file + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)
    os.replace(tmp, state_file)


def _merge(target, updates, path, changes):
    for key, value in updates.items():
        if isinstance(value, dict) and isinstance(target.get(key), dict):
            _merge(target[key], value, f"{path}.{key}", changes)
        elif target.get(key) != value or key not in target:
            changes.append(f"{path}.{key}: {target.get(key)!r} -> {value!r}")
            target[key] = copy.deepcopy(value)


def apply(device_config, data):
    """Apply a parsed settings file. Returns (changes, problems, changed_mount_bits)."""
    changes, problems, changed_mounts = [], [], set()
    if not isinstance(data, dict):
        return changes, ["file is not a JSON object"], changed_mounts

    device = data.get("device") or {}
    for key, value in device.items():
        if key in _PROTECTED_DEVICE_KEYS:
            problems.append(f"device.{key} can't be set remotely")
            continue
        current = device_config.config
        if isinstance(value, dict) and isinstance(current.get(key), dict):
            _merge(current[key], value, f"device.{key}", changes)
        elif current.get(key) != value or key not in current:
            changes.append(f"device.{key}: {current.get(key)!r} -> {value!r}")
            current[key] = copy.deepcopy(value)

    manager = device_config.get_playlist_manager()

    for entry in data.get("playlists") or []:
        playlist = manager.get_playlist(entry.get("name"))
        if not playlist:
            problems.append(f"playlist {entry.get('name')!r} not found")
            continue
        for field, value in entry.items():
            if field == "name":
                continue
            if field not in PLAYLIST_FIELDS:
                problems.append(f"playlist field {field!r} can't be set remotely")
            elif getattr(playlist, field) != value:
                changes.append(f"playlist[{playlist.name}].{field}: {getattr(playlist, field)!r} -> {value!r}")
                setattr(playlist, field, value)

    for entry in data.get("plugins") or []:
        playlist = manager.get_playlist(entry.get("playlist"))
        if not playlist:
            problems.append(f"playlist {entry.get('playlist')!r} not found")
            continue
        instance = next((p for p in playlist.plugins if p.name == entry.get("instance")
                         and entry.get("plugin_id") in (None, p.plugin_id)), None)
        if not instance:
            problems.append(f"plugin instance {entry.get('instance')!r} not found in {playlist.name!r}")
            continue
        for key, value in (entry.get("settings") or {}).items():
            label = f"plugin[{playlist.name}/{instance.name}].{key}"
            if value is None:
                if key in instance.settings:
                    changes.append(f"{label}: removed")
                    del instance.settings[key]
            elif instance.settings.get(key) != value or key not in instance.settings:
                changes.append(f"{label}: {instance.settings.get(key)!r} -> {value!r}")
                instance.settings[key] = copy.deepcopy(value)

    _apply_library(device_config.config, data.get("library") or [], changes, problems)
    _apply_mounts(device_config, data.get("mounts") or {}, changes, problems, changed_mounts)

    if changes:
        device_config.write_config()
    return changes, problems, changed_mounts


def _merge_settings(settings, updates, label, changes):
    for key, value in updates.items():
        if value is None:
            if key in settings:
                changes.append(f"{label}.{key}: removed")
                del settings[key]
        elif settings.get(key) != value or key not in settings:
            changes.append(f"{label}.{key}: {settings.get(key)!r} -> {value!r}")
            settings[key] = copy.deepcopy(value)


def _apply_library(config, entries, changes, problems):
    for entry in entries:
        name = entry.get("name") if isinstance(entry, dict) else None
        if not name:
            problems.append("library entry without a name")
            continue
        item = mount_library.find_item(config, name)
        if not item:
            if not entry.get("plugin_id"):
                problems.append(f"library item {name!r} not found")
                continue
            item = {"name": name, "plugin_id": entry["plugin_id"], "settings": {}}
            config.setdefault("library", []).append(item)
            changes.append(f"library[{name}]: added ({entry['plugin_id']})")
        elif entry.get("plugin_id") not in (None, item.get("plugin_id")):
            problems.append(f"library item {name!r} is a {item.get('plugin_id')}, not {entry['plugin_id']}")
            continue
        _merge_settings(item.setdefault("settings", {}), entry.get("settings") or {}, f"library[{name}]", changes)


def _apply_mounts(device_config, updates, changes, problems, changed_mounts):
    config = device_config.config
    mounts = config.setdefault("mounts", {})
    manager = device_config.get_playlist_manager()
    for bits, value in updates.items():
        before = len(changes)
        if not mount_library.is_valid_bits(bits):
            problems.append(f"mount {bits!r} is not a valid magnet pattern")
            continue
        if value is None:
            if bits in mounts:
                changes.append(f"mount[{bits}]: removed (was showing {mounts[bits].get('shows')!r})")
                del mounts[bits]
                changed_mounts.add(bits)
            continue
        if isinstance(value, str):
            # Old-style: a playlist name. Show that playlist's plugin from the Library.
            playlist = manager.get_playlist(value)
            if not playlist:
                problems.append(f"mount {bits}: playlist {value!r} not found")
                continue
            shows = mount_library.add_from_playlist(config, value)
            if not shows:
                problems.append(f"mount {bits}: playlist {value!r} has no plugins")
                continue
            value = {"shows": shows}
            if bits not in mounts:
                value["name"] = playlist.name
                value["wake"] = mount_library.wake_from_playlist(playlist.to_dict())
        if not isinstance(value, dict):
            problems.append(f"mount {bits}: expected an object, a playlist name or null")
            continue
        shows = value.get("shows")
        if shows is not None and not mount_library.find_item(config, shows):
            problems.append(f"mount {bits}: library item {shows!r} not found")
            continue
        wake = value.get("wake") or {}
        bad = set(wake) - {"enabled", *mount_library.WAKE_FIELDS}
        if bad:
            problems.append(f"mount {bits}: unknown wake fields {sorted(bad)}")
            continue
        mount = mounts.get(bits)
        if mount is None:
            if not shows:
                problems.append(f"mount {bits}: a new mount needs \"shows\"")
                continue
            mount = mounts[bits] = {"name": value.get("name") or bits, "shows": shows,
                                    "wake": {"enabled": False, "start": "06:00", "end": "22:00",
                                             "cycle_minutes": 60, "timezone": "UTC"}}
            changes.append(f"mount[{bits}]: added, showing {shows!r}")
        label = f"mount[{bits}]"
        for key in ("name", "shows"):
            if value.get(key) is not None and mount.get(key) != value[key]:
                changes.append(f"{label}.{key}: {mount.get(key)!r} -> {value[key]!r}")
                mount[key] = value[key]
        _merge_settings(mount.setdefault("wake", {}), {k: v for k, v in wake.items() if v is not None},
                        f"{label}.wake", changes)
        if len(changes) != before:
            changed_mounts.add(bits)


# Only these values are copied into the public snapshot that the Inky Remote page shows.
# Anything else (calendar URLs, locations, hosts) stays off GitHub.
SNAPSHOT_DEVICE_KEYS = ("orientation", "timezone", "image_settings")
SNAPSHOT_PLUGIN_KEYS = {
    "bird_cam": ("theme", "visitor_mode", "ai_enhance", "ai_style", "ai_model", "ai_quality",
                 "ai_prompt_suffix", "filterMode", "bird_filter[]", "bird_exclude[]",
                 "specific_filename"),
    # Not latitude/longitude, and not customTitle (often a place name).
    "weather_scenes": ("units", "weatherProvider", "titleSelection", "weatherTimeZone", "sceneTheme"),
    "weather": ("units", "weatherProvider", "titleSelection", "weatherTimeZone"),
}


def _public_settings(plugin_id, settings):
    keys = SNAPSHOT_PLUGIN_KEYS.get(plugin_id, ())
    return {k: (settings or {}).get(k) for k in keys}


def snapshot(config):
    """Public-safe summary of a device.json dict for the Inky Remote page."""
    config = copy.deepcopy(config)
    mount_library.migrate(config)  # a device.json the new code hasn't loaded yet
    playlists, plugins = [], []
    for pl in (config.get("playlist_config") or {}).get("playlists", []):
        playlists.append({k: pl.get(k) for k in ["name", *sorted(PLAYLIST_FIELDS)]})
        for inst in pl.get("plugins", []):
            plugins.append({
                "playlist": pl.get("name"), "plugin_id": inst.get("plugin_id"),
                "instance": inst.get("name"),
                "settings": _public_settings(inst.get("plugin_id"), inst.get("plugin_settings")),
            })
    return {
        "taken_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "device": {k: config.get(k) for k in SNAPSHOT_DEVICE_KEYS},
        "library": [{"name": i.get("name"), "plugin_id": i.get("plugin_id"),
                     "settings": _public_settings(i.get("plugin_id"), i.get("settings"))}
                    for i in mount_library.library(config)],
        "mounts": {bits: {"name": m.get("name"), "shows": m.get("shows"), "wake": m.get("wake")}
                   for bits, m in sorted(mount_library.mounts(config).items())},
        "playlists": playlists,
        "plugins": plugins,
    }


def check_and_apply(device_config, url=None, state_file=STATE_FILE):
    """Fetch the queued file and apply it if it differs from the last one applied.

    Never raises: a failure here must not stop the playlist or the shutdown.
    Returns the set of mount bit patterns the update changed.
    """
    url = url or device_config.get_config("remote_settings_url") or DEFAULT_URL
    try:
        text = fetch(url)
    except Exception as e:
        logger.warning("Remote settings: could not fetch %s: %s", url, e)
        return set()
    if not text or not text.strip():
        logger.info("Remote settings: no file queued")
        return set()

    digest = hashlib.sha256(text.encode()).hexdigest()
    state = _load_state(state_file)
    if state.get("applied_sha256") == digest:
        logger.info("Remote settings: file unchanged since last applied; nothing to do")
        return set()

    try:
        data = json.loads(text)
    except ValueError as e:
        logger.error("Remote settings: file is not valid JSON (%s); ignoring it", e)
        return set()

    try:
        changes, problems, changed_mounts = apply(device_config, data)
    except Exception:
        logger.exception("Remote settings: applying the file failed")
        return set()

    for line in changes:
        logger.info("Remote settings: %s", line)
    for line in problems:
        logger.warning("Remote settings: skipped %s", line)
    if not changes:
        logger.info("Remote settings: new file, but every value already matched")

    try:
        _save_state(state_file, {
            "applied_sha256": digest,
            "applied_at": datetime.now(timezone.utc).isoformat(),
            "note": data.get("note") if isinstance(data, dict) else None,
            "changes": changes,
            "problems": problems,
        })
    except OSError as e:
        logger.warning("Remote settings: could not save state: %s", e)
    return changed_mounts


if __name__ == "__main__":
    # On the Pi: sudo python3 src/utils/remote_settings.py snapshot > remote/inky_snapshot.json
    import sys
    if not sys.argv[1:] or sys.argv[1] != "snapshot" or len(sys.argv) > 3:
        sys.exit("usage: remote_settings.py snapshot [path/to/device.json]")
    path = sys.argv[2] if len(sys.argv) == 3 else os.path.join(os.path.dirname(__file__), "..", "config", "device.json")
    with open(path, encoding="utf-8") as f:
        print(json.dumps(snapshot(json.load(f)), indent=2))
