"""Battery mode web pages: the Library of saved plugin settings and the mounts.

Playlists (unmounted, upstream InkyPi) live in playlist.py. Nothing here touches the
Witty Pi: startup_manager programs it from the mount's wake settings on a mounted boot.
"""
import logging

from flask import Blueprint, current_app, jsonify, render_template, request

from plugins.plugin_registry import get_plugin_instance
from refresh_task import LibraryRefresh
from utils import mount_library
from utils.app_utils import handle_request_files, parse_form

logger = logging.getLogger(__name__)
mounts_bp = Blueprint("mounts", __name__)

TIMEZONES = ["UTC", "US/Eastern", "US/Central", "US/Mountain", "US/Pacific",
             "Europe/London", "Europe/Paris", "Asia/Tokyo", "Australia/Sydney"]


def _config():
    return current_app.config["DEVICE_CONFIG"]


def _result(err, message):
    if err:
        return jsonify({"error": err}), 400
    _config().write_config()
    return jsonify({"success": True, "message": message})


@mounts_bp.route("/mounts")
def mounts_page():
    cfg = _config().get_config()
    plugins = {p["id"]: p for p in _config().get_plugins()}
    items = [{**i, "used_by": [cfg["mounts"][b].get("name") or b
                               for b in mount_library.mounts_showing(cfg, i["name"])],
              "plugin_name": plugins.get(i.get("plugin_id"), {}).get("display_name", i.get("plugin_id"))}
             for i in mount_library.library(cfg)]
    mounts = [{"bits": b, **m} for b, m in sorted(mount_library.mounts(cfg).items())]
    timezones = list(TIMEZONES)
    for m in mounts:
        tz = (m.get("wake") or {}).get("timezone")
        if tz and tz not in timezones:
            timezones.append(tz)
    return render_template("mounts.html", items=items, mounts=mounts, timezones=timezones,
                           wake_defaults=mount_library.WAKE_DEFAULTS,
                           refresh_info=_config().get_refresh_info().to_dict())


@mounts_bp.route("/library/save", methods=["POST"])
def save_library_item():
    """Plugin page form: settings plus library_name (and library_original when editing)."""
    form = parse_form(request.form)
    name = form.pop("library_name", "")
    original = form.pop("library_original", "") or None
    plugin_id = form.pop("plugin_id", None)
    if not _config().get_plugin(plugin_id):
        return jsonify({"error": f"Unknown plugin '{plugin_id}'."}), 400
    form.update(handle_request_files(request.files, request.form))
    err = mount_library.save_item(_config().get_config(), name, plugin_id, form, original)
    return _result(err, f"Saved '{name.strip()}' to the Library.")


@mounts_bp.route("/library/delete", methods=["POST"])
def delete_library_item():
    name = (request.json or {}).get("name")
    return _result(mount_library.delete_item(_config().get_config(), name), f"Deleted '{name}'.")


@mounts_bp.route("/library/display", methods=["POST"])
def display_library_item():
    name = (request.json or {}).get("name")
    item = mount_library.find_item(_config().get_config(), name)
    if not item:
        return jsonify({"error": f"Library item '{name}' doesn't exist."}), 400
    try:
        refresh_task = current_app.config["REFRESH_TASK"]
        if refresh_task.running:
            refresh_task.manual_update(LibraryRefresh(item))
        else:  # dev mode without the background thread: draw directly, as plugin.update_now does
            plugin_config = _config().get_plugin(item.get("plugin_id"))
            plugin = get_plugin_instance(plugin_config)
            image = LibraryRefresh(item).execute(plugin, _config(), None)
            current_app.config["DISPLAY_MANAGER"].display_image(
                image, image_settings=plugin_config.get("image_settings", []))
    except Exception as e:
        logger.exception("Displaying library item failed")
        return jsonify({"error": f"An error occurred: {e}"}), 500
    return jsonify({"success": True, "message": f"Showing '{name}'."})


@mounts_bp.route("/mounts/save", methods=["POST"])
def save_mount():
    data = request.json or {}
    err = mount_library.save_mount(_config().get_config(), data.get("bits"), data.get("name"),
                                   data.get("shows"), data.get("wake") or {}, data.get("original_bits") or None)
    return _result(err, "Mount saved. Its wake schedule takes effect the next time the Inky starts in it.")


@mounts_bp.route("/mounts/delete", methods=["POST"])
def delete_mount():
    bits = (request.json or {}).get("bits")
    return _result(mount_library.delete_mount(_config().get_config(), bits), "Mount removed.")
