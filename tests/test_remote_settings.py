"""Settings queued on GitHub are applied once, only when the file changes."""
import json
from unittest import mock

from src.model import PlaylistManager
from src.utils import remote_settings


class FakeConfig:
    def __init__(self):
        self.config = {"plugin_cycle_interval_seconds": 3600,
                       "image_settings": {"contrast": 1.0, "saturation": 1.0}}
        self.playlist_manager = PlaylistManager.from_dict({"playlists": [{
            "name": "Bird Feeder", "start_time": "00:00", "end_time": "24:00",
            "wittypi_cycle_minutes": 60,
            "plugins": [{"plugin_id": "bird_cam", "name": "Bird Cam", "refresh": {},
                         "plugin_settings": {"ai_model": "flux-2-pro", "ai_prompt_suffix": "x"}}],
        }]})
        self.writes = 0

    def get_config(self, key=None, default=None):
        return self.config.get(key, default)

    def get_playlist_manager(self):
        return self.playlist_manager

    def write_config(self):
        self.writes += 1


FILE = {
    "device": {"plugin_cycle_interval_seconds": 1800, "image_settings": {"contrast": 1.2},
               "refresh_info": {}},
    "playlists": [{"name": "Bird Feeder", "wittypi_cycle_minutes": 30}],
    "plugins": [{"playlist": "Bird Feeder", "instance": "Bird Cam",
                 "settings": {"ai_model": "gpt-image-2", "ai_prompt_suffix": None}},
                {"playlist": "Nope", "instance": "Bird Cam", "settings": {}}],
}


def _run(cfg, text, state):
    with mock.patch.object(remote_settings, "fetch", return_value=text):
        return remote_settings.check_and_apply(cfg, url="u", state_file=str(state))


def test_applies_once_then_skips_until_file_changes(tmp_path):
    cfg, state = FakeConfig(), tmp_path / "state.json"
    assert _run(cfg, json.dumps(FILE), state) == {"Bird Feeder"}

    assert cfg.config["plugin_cycle_interval_seconds"] == 1800
    assert cfg.config["image_settings"] == {"contrast": 1.2, "saturation": 1.0}
    assert "refresh_info" not in cfg.config  # protected key ignored
    pl = cfg.playlist_manager.get_playlist("Bird Feeder")
    assert pl.wittypi_cycle_minutes == 30
    assert pl.plugins[0].settings == {"ai_model": "gpt-image-2"}
    assert cfg.writes == 1
    saved = json.loads(state.read_text())
    assert any("Nope" in p for p in saved["problems"])

    # Same file again: nothing applied, even if a setting was changed locally since.
    cfg.config["plugin_cycle_interval_seconds"] = 999
    assert _run(cfg, json.dumps(FILE), state) == set()
    assert cfg.config["plugin_cycle_interval_seconds"] == 999 and cfg.writes == 1

    # Edited file: applied again.
    _run(cfg, json.dumps({**FILE, "note": "v2"}), state)
    assert cfg.config["plugin_cycle_interval_seconds"] == 1800 and cfg.writes == 2


def test_no_write_when_values_already_match(tmp_path):
    cfg = FakeConfig()
    _run(cfg, json.dumps({"device": {"plugin_cycle_interval_seconds": 3600}}), tmp_path / "s.json")
    assert cfg.writes == 0


def test_fetch_failure_bad_json_and_missing_file_change_nothing(tmp_path):
    cfg, state = FakeConfig(), tmp_path / "s.json"
    with mock.patch.object(remote_settings, "fetch", side_effect=OSError("offline")):
        assert remote_settings.check_and_apply(cfg, url="u", state_file=str(state)) == set()
    assert _run(cfg, "{not json", state) == set()
    assert _run(cfg, None, state) == set()
    assert cfg.writes == 0 and not state.exists()


def test_snapshot_keeps_only_whitelisted_values():
    config = {
        "orientation": "horizontal", "timezone": "America/New_York", "latitude": 40.1,
        "image_settings": {"contrast": 1.0},
        "mount_startup_playlists": {"state_to_playlist": {"011": "Bird Feeder"}},
        "playlist_config": {"playlists": [{
            "name": "Bird Feeder", "wittypi_cycle_minutes": 60, "secret_field": "x",
            "plugins": [
                {"plugin_id": "bird_cam", "name": "Bird Cam",
                 "plugin_settings": {"ai_model": "flux-2-pro", "host": "192.168.1.5"}},
                {"plugin_id": "calendar", "name": "Cal",
                 "plugin_settings": {"calendarURLs[]": ["https://private.ics"]}},
            ]}]},
    }
    snap = remote_settings.snapshot(config)
    text = json.dumps(snap)
    assert "private.ics" not in text and "192.168" not in text and "latitude" not in text
    assert "secret_field" not in text
    assert snap["mounted_playlists"] == ["Bird Feeder"]
    assert snap["plugins"][0]["settings"]["ai_model"] == "flux-2-pro"
    assert snap["plugins"][1]["settings"] == {}


def test_mounts_assign_share_and_unassign(tmp_path):
    cfg = FakeConfig()
    cfg.playlist_manager = PlaylistManager.from_dict({"playlists": [
        {"name": n, "start_time": "00:00", "end_time": "24:00", "plugins": []} for n in ("BirdCam", "Weather", "Calendar")]})
    cfg.config["mount_startup_playlists"] = {"enabled": True, "state_to_playlist": {"011": "BirdCam", "101": "Weather"}}
    _run(cfg, json.dumps({"mounts": {
        "110": "BirdCam",      # BirdCam is now on two mounts
        "101": None,           # unassigns Weather
        "001": "Calendar",
        "111": "Calendar",     # reserved for "out of the mount"
        "010": "Nope",
    }}), tmp_path / "s.json")
    assert cfg.config["mount_startup_playlists"]["state_to_playlist"] == {"011": "BirdCam", "110": "BirdCam", "001": "Calendar"}
    problems = json.loads((tmp_path / "s.json").read_text())["problems"]
    assert any("'111'" in p for p in problems) and any("Nope" in p for p in problems)


def test_snapshot_lists_mount_bits():
    snap = remote_settings.snapshot({"mount_startup_playlists": {"state_to_playlist": {"011": "BirdCam"}},
                                     "playlist_config": {"playlists": [{"name": "BirdCam", "plugins": [{}]}]}})
    assert snap["mounts"] == {"011": "BirdCam"} and snap["playlist_plugin_counts"] == {"BirdCam": 1}
