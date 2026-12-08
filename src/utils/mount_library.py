"""Battery mode: the Library of saved plugin settings and what each mount shows.

Unmounted, the Inky runs upstream InkyPi playlists. In a mount it uses these
instead (top-level keys in device.json):

  "library": [{"name": "Weather", "plugin_id": "weather_scenes", "settings": {...}}]
  "mounts":  {"011": {"name": "Office", "shows": "Weather",
                      "wake": {"enabled": true, "start": "06:00", "end": "22:00",
                               "cycle_minutes": 30, "timezone": "America/New_York"}}}

Mount keys are the reed bits in A0A1A2 order, "0" = magnet present ("111" means out
of the mount and can't be assigned). A mount shows one Library item; several mounts
may show the same item. The wake block feeds WittyPiScheduleGenerator unchanged.

Stdlib only: remote_settings.py imports this when run as a CLI without src/ on the path.
"""
import copy
import json

WAKE_FIELDS = ("start", "end", "cycle_minutes", "timezone")


def is_valid_bits(bits):
    return isinstance(bits, str) and len(bits) == 3 and set(bits) <= {"0", "1"} and bits != "111"


def library(config):
    return config.get("library") or []


def find_item(config, name):
    return next((i for i in library(config) if i.get("name") == name), None) if name else None


def mounts(config):
    return config.get("mounts") or {}


def mount_for(config, bits):
    return mounts(config).get(bits)


def item_for_mount(config, bits):
    """(mount, library item) for a magnet pattern; either may be None."""
    mount = mount_for(config, bits)
    return mount, find_item(config, mount.get("shows")) if mount else None


def mounts_showing(config, item_name):
    return sorted(bits for bits, m in mounts(config).items() if m.get("shows") == item_name)


def wake_signature(wake):
    """Identifies a Witty Pi schedule: equal signatures produce the same schedule.wpi."""
    return "wake:" + json.dumps({k: (wake or {}).get(k) for k in WAKE_FIELDS}, sort_keys=True)


def wake_from_playlist(pl):
    """A playlist dict's Witty Pi fields as a mount wake block, using the same
    fallbacks as model.Playlist (start/end default to the playlist's window)."""
    return {
        "enabled": bool(pl.get("wittypi_enabled", False)),
        "start": pl.get("wittypi_start_time") or pl.get("start_time"),
        "end": pl.get("wittypi_end_time") or pl.get("end_time"),
        "cycle_minutes": pl.get("wittypi_cycle_minutes", 60),
        "timezone": pl.get("wittypi_timezone", "UTC"),
    }


def _playlists(config):
    return {p.get("name"): p for p in (config.get("playlist_config") or {}).get("playlists", [])}


def add_from_playlist(config, playlist_name):
    """Copy a playlist's plugin instances into the Library (once) and return the
    name of the one a mounted wake would have left on screen (the last), or None."""
    pl = _playlists(config).get(playlist_name)
    if not pl:
        return None
    lib = config.setdefault("library", [])
    shows = None
    for inst in pl.get("plugins") or []:
        existing = next((i for i in lib if i.get("from_playlist") == playlist_name
                         and i.get("from_instance") == inst.get("name")), None)
        if existing:
            shows = existing["name"]
            continue
        name = inst.get("name") or inst.get("plugin_id")
        if find_item(config, name):
            name = f"{name} ({playlist_name})"
        lib.append({"name": name, "plugin_id": inst.get("plugin_id"),
                    "settings": copy.deepcopy(inst.get("plugin_settings") or {}),
                    "from_playlist": playlist_name, "from_instance": inst.get("name")})
        shows = name
    return shows


def migrate(config):
    """One-time move from mount_startup_playlists.state_to_playlist (mount -> playlist)
    to "library" + "mounts". Playlists are left as they are. Returns change messages;
    empty when there was nothing to migrate."""
    selector = config.get("mount_startup_playlists") or {}
    legacy = selector.get("state_to_playlist")
    if not legacy:
        return []
    config.setdefault("library", [])
    new_mounts = config.setdefault("mounts", {})
    playlists = _playlists(config)
    changes = []
    for bits, pl_name in sorted(legacy.items()):
        if bits in new_mounts:
            changes.append(f"mount {bits}: already set up, kept")
            continue
        if not is_valid_bits(bits) or pl_name not in playlists:
            changes.append(f"mount {bits}: dropped (playlist {pl_name!r} not found or bad pattern)")
            continue
        shows = add_from_playlist(config, pl_name)
        new_mounts[bits] = {"name": pl_name, "shows": shows, "wake": wake_from_playlist(playlists[pl_name])}
        changes.append(f"mount {bits}: shows {shows!r}, wake from playlist {pl_name!r}")
    del selector["state_to_playlist"]
    return changes


# --- Editing (Pi web page) -------------------------------------------------
# Each returns an error message for the user, or None when the change was made.

WAKE_DEFAULTS = {"enabled": False, "start": "06:00", "end": "22:00", "cycle_minutes": 60, "timezone": "UTC"}
MIN_CYCLE, MAX_CYCLE = 15, 1440  # the Witty Pi stays on 10 minutes per cycle


def clean_name(name):
    name = (name or "").strip()
    if not name:
        return None, "A name is required."
    if len(name) > 60 or any(ord(c) < 32 for c in name):
        return None, "Names can be at most 60 characters."
    return name, None


def save_item(config, name, plugin_id, settings, original=None):
    """Add a Library item, or update `original` (renaming it, and the mounts showing it, if needed)."""
    name, err = clean_name(name)
    if err:
        return err
    lib = config.setdefault("library", [])
    clash = find_item(config, name)
    if original:
        item = find_item(config, original)
        if not item:
            return f"Library item '{original}' no longer exists."
        if clash and clash is not item:
            return f"There's already a Library item called '{name}'."
        if item.get("plugin_id") != plugin_id:
            return f"'{original}' belongs to another plugin."
        item["name"], item["settings"] = name, settings
        if name != original:
            for m in mounts(config).values():
                if m.get("shows") == original:
                    m["shows"] = name
        return None
    if clash:
        return f"There's already a Library item called '{name}'."
    lib.append({"name": name, "plugin_id": plugin_id, "settings": settings})
    return None


def delete_item(config, name):
    if not find_item(config, name):
        return f"Library item '{name}' doesn't exist."
    used = mounts_showing(config, name)
    if used:
        names = ", ".join(mounts(config)[b].get("name") or b for b in used)
        return f"'{name}' is shown by {names}. Pick something else for that mount first."
    config["library"] = [i for i in library(config) if i.get("name") != name]
    return None


def _valid_time(t, allow_24=False):
    if not isinstance(t, str) or len(t) != 5 or t[2] != ":":
        return False
    if allow_24 and t == "24:00":
        return True
    try:
        h, m = int(t[:2]), int(t[3:])
    except ValueError:
        return False
    return 0 <= h < 24 and 0 <= m < 60


def clean_wake(wake, base=None):
    """Merge `wake` over `base` (or the defaults) and check it. Returns (wake, error)."""
    out = dict(WAKE_DEFAULTS)
    out.update(base or {})
    unknown = set(wake or {}) - set(WAKE_DEFAULTS)
    if unknown:
        return None, f"Unknown wake settings: {', '.join(sorted(unknown))}."
    out.update(wake or {})
    out["enabled"] = bool(out["enabled"])
    try:
        out["cycle_minutes"] = int(out["cycle_minutes"])
    except (TypeError, ValueError):
        return None, "The wake interval must be a number of minutes."
    if not MIN_CYCLE <= out["cycle_minutes"] <= MAX_CYCLE:
        return None, f"The wake interval must be {MIN_CYCLE} to {MAX_CYCLE} minutes."
    if not _valid_time(out["start"]) or not _valid_time(out["end"], allow_24=True):
        return None, "Wake times must look like 06:00."
    if not isinstance(out["timezone"], str) or not out["timezone"]:
        return None, "A timezone is required."
    return out, None


def save_mount(config, bits, name, shows, wake, original_bits=None):
    """Add or update a mount. `original_bits` is the pattern being edited (its magnets may change)."""
    if not is_valid_bits(bits):
        return "Tick at least one magnet position."
    name, err = clean_name(name)
    if err:
        return err
    if not find_item(config, shows):
        return "Pick a Library item for this mount to show."
    all_mounts = config.setdefault("mounts", {})
    if original_bits and original_bits not in all_mounts:
        return "That mount no longer exists."
    if bits != original_bits and bits in all_mounts:
        return f"Another mount ({all_mounts[bits].get('name') or bits}) already uses those magnets."
    base = all_mounts.get(original_bits or bits, {}).get("wake")
    wake, err = clean_wake(wake, base)
    if err:
        return err
    if original_bits and original_bits != bits:
        del all_mounts[original_bits]
    all_mounts[bits] = {"name": name, "shows": shows, "wake": wake}
    # Mount detection runs at boot only when enabled (as the old playlist page did on assigning).
    selector = config.get("mount_startup_playlists")
    if not isinstance(selector, dict):
        selector = config["mount_startup_playlists"] = {}
    selector["enabled"] = True
    return None


def delete_mount(config, bits):
    if bits not in mounts(config):
        return "That mount doesn't exist."
    del config["mounts"][bits]
    return None
