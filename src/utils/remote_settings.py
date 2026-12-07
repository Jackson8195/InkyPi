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
  "playlists": [{"name": "Bird Feeder", "wittypi_cycle_minutes": 30}],
  "plugins":   [{"playlist": "Bird Feeder", "instance": "Bird Cam",
                 "settings": {"ai_model": "gpt-image-2", "ai_prompt_suffix": null}}],
  "mounts":    {"010": "Bird Feeder", "101": null}
}
"device" dicts are merged key by key. In "plugins" settings, null removes the key.
"mounts" keys are the reed bits in A0A1A2 order, 0 = magnet present (as the playlist page
saves them); null unassigns. Like the playlist page, a playlist sits on one mount at most.
Mount changes take effect from the next wake, since this wake already read its mount.
"""
import copy
import hashlib
import json
import logging
import os
from datetime import datetime, timezone

import requests

logger = logging.getLogger(__name__)

DEFAULT_URL = ("https://api.github.com/repos/Jackson8195/InkyPi/contents/"
               "remote/pending_settings.json?ref=my-edits")
STATE_FILE = os.path.join(os.path.dirname(__file__), "..", "config", "remote_settings_state.json")

# Managed by the app itself; changing them from a file would corrupt state.
_PROTECTED_DEVICE_KEYS = {"playlist_config", "refresh_info"}
PLAYLIST_FIELDS = {"start_time", "end_time", "wittypi_enabled", "wittypi_start_time",
                   "wittypi_end_time", "wittypi_cycle_minutes", "wittypi_timezone"}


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
    """Apply a parsed settings file. Returns (changes, problems, changed_playlist_names)."""
    changes, problems, changed_playlists = [], [], set()
    if not isinstance(data, dict):
        return changes, ["file is not a JSON object"], changed_playlists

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
                changed_playlists.add(playlist.name)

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

    mounts = data.get("mounts") or {}
    if mounts:
        from utils.mount_detection import is_valid_mount_assignment  # local: the CLI runs without src/ on the path
        cfg = device_config.config.setdefault("mount_startup_playlists", {"enabled": True})
        mapping = cfg.setdefault("state_to_playlist", {})
        for bits, name in mounts.items():
            if not is_valid_mount_assignment(bits):
                problems.append(f"mount {bits!r} is not a valid magnet pattern")
                continue
            if name is None:
                if bits in mapping:
                    changes.append(f"mount[{bits}]: {mapping[bits]!r} -> unassigned")
                    del mapping[bits]
                continue
            if not manager.get_playlist(name):
                problems.append(f"mount {bits}: playlist {name!r} not found")
                continue
            for other, val in list(mapping.items()):
                if val == name and other != bits:
                    changes.append(f"mount[{other}]: {name!r} -> unassigned (moved to {bits})")
                    del mapping[other]
            if mapping.get(bits) != name:
                changes.append(f"mount[{bits}]: {mapping.get(bits)!r} -> {name!r}")
                mapping[bits] = name

    if changes:
        device_config.write_config()
    return changes, problems, changed_playlists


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


def snapshot(config):
    """Public-safe summary of a device.json dict for the Inky Remote page."""
    playlists, plugins = [], []
    for pl in (config.get("playlist_config") or {}).get("playlists", []):
        playlists.append({k: pl.get(k) for k in ["name", *sorted(PLAYLIST_FIELDS)]})
        for inst in pl.get("plugins", []):
            keys = SNAPSHOT_PLUGIN_KEYS.get(inst.get("plugin_id"), ())
            settings = inst.get("plugin_settings") or {}
            plugins.append({
                "playlist": pl.get("name"), "plugin_id": inst.get("plugin_id"),
                "instance": inst.get("name"),
                "settings": {k: settings.get(k) for k in keys},
            })
    mounts = (config.get("mount_startup_playlists") or {}).get("state_to_playlist") or {}
    return {
        "taken_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "device": {k: config.get(k) for k in SNAPSHOT_DEVICE_KEYS},
        "mounted_playlists": sorted({v.get("playlist_name") if isinstance(v, dict) else v
                                     for v in mounts.values()} - {None}),
        "mounts": {bits: (v.get("playlist_name") if isinstance(v, dict) else v)
                   for bits, v in sorted(mounts.items())},
        "playlist_plugin_counts": {pl.get("name"): len(pl.get("plugins", []))
                                   for pl in (config.get("playlist_config") or {}).get("playlists", [])},
        "playlists": playlists,
        "plugins": plugins,
    }


def check_and_apply(device_config, url=None, state_file=STATE_FILE):
    """Fetch the queued file and apply it if it differs from the last one applied.

    Never raises: a failure here must not stop the playlist or the shutdown.
    Returns the set of playlist names whose fields changed (for Witty Pi rescheduling).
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
        changes, problems, changed_playlists = apply(device_config, data)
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
    return changed_playlists


if __name__ == "__main__":
    # On the Pi: sudo python3 src/utils/remote_settings.py snapshot > remote/inky_snapshot.json
    import sys
    if not sys.argv[1:] or sys.argv[1] != "snapshot" or len(sys.argv) > 3:
        sys.exit("usage: remote_settings.py snapshot [path/to/device.json]")
    path = sys.argv[2] if len(sys.argv) == 3 else os.path.join(os.path.dirname(__file__), "..", "config", "device.json")
    with open(path, encoding="utf-8") as f:
        print(json.dumps(snapshot(json.load(f)), indent=2))
