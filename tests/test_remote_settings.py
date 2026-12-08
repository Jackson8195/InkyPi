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
    "playlists": [{"name": "Bird Feeder", "start_time": "07:00", "wittypi_cycle_minutes": 30}],
    "plugins": [{"playlist": "Bird Feeder", "instance": "Bird Cam",
                 "settings": {"ai_model": "gpt-image-2", "ai_prompt_suffix": None}},
                {"playlist": "Nope", "instance": "Bird Cam", "settings": {}}],
}


def _run(cfg, text, state):
    with mock.patch.object(remote_settings, "fetch", return_value=text):
        return remote_settings.check_and_apply(cfg, url="u", state_file=str(state))


def test_applies_once_then_skips_until_file_changes(tmp_path):
    cfg, state = FakeConfig(), tmp_path / "state.json"
    assert _run(cfg, json.dumps(FILE), state) == set()  # no mount changed

    assert cfg.config["plugin_cycle_interval_seconds"] == 1800
    assert cfg.config["image_settings"] == {"contrast": 1.2, "saturation": 1.0}
    assert "refresh_info" not in cfg.config  # protected key ignored
    pl = cfg.playlist_manager.get_playlist("Bird Feeder")
    assert pl.start_time == "07:00"
    assert pl.wittypi_cycle_minutes == 60  # wake times belong to mounts now
    assert pl.plugins[0].settings == {"ai_model": "gpt-image-2"}
    assert cfg.writes == 1
    saved = json.loads(state.read_text())
    assert any("Nope" in p for p in saved["problems"])
    assert any("wittypi_cycle_minutes" in p for p in saved["problems"])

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
    # Not yet migrated: the old mount -> playlist mapping is shown as a mount + Library item.
    assert snap["mounts"]["011"]["shows"] == "Cal" and "state_to_playlist" not in text
    assert [i["name"] for i in snap["library"]] == ["Bird Cam", "Cal"]
    assert snap["library"][0]["settings"] == {k: ("flux-2-pro" if k == "ai_model" else None)
                                              for k in remote_settings.SNAPSHOT_PLUGIN_KEYS["bird_cam"]}
    assert snap["plugins"][0]["settings"]["ai_model"] == "flux-2-pro"
    assert snap["plugins"][1]["settings"] == {}


def mount_config():
    cfg = FakeConfig()
    cfg.playlist_manager = PlaylistManager.from_dict({"playlists": [
        {"name": "BirdCam", "start_time": "00:00", "end_time": "24:00", "wittypi_enabled": True,
         "wittypi_cycle_minutes": 30, "wittypi_timezone": "America/New_York",
         "plugins": [{"plugin_id": "bird_cam", "name": "birdcam", "refresh": {}, "plugin_settings": {"theme": "x"}}]},
        {"name": "Empty", "start_time": "00:00", "end_time": "24:00", "plugins": []}]})
    cfg.config["playlist_config"] = cfg.playlist_manager.to_dict()
    cfg.config["library"] = [{"name": "Weather", "plugin_id": "weather_scenes", "settings": {"units": "imperial"}}]
    cfg.config["mounts"] = {"011": {"name": "Office", "shows": "Weather",
                                    "wake": {"enabled": True, "start": "06:00", "end": "22:00",
                                             "cycle_minutes": 30, "timezone": "UTC"}}}
    return cfg


def test_mounts_share_an_item_and_merge_wake(tmp_path):
    cfg = mount_config()
    changed = _run(cfg, json.dumps({"mounts": {
        "010": {"name": "Kitchen", "shows": "Weather"},   # second mount showing the same item
        "011": {"wake": {"cycle_minutes": 60}},           # only the cycle changes
        "101": {"name": "No item"},                       # new mount needs "shows"
        "110": {"shows": "Nope"},
        "111": {"shows": "Weather"},                      # reserved for "out of the mount"
        "001": {"shows": "Weather", "wake": {"colour": 1}},
    }}), tmp_path / "s.json")
    m = cfg.config["mounts"]
    assert changed == {"010", "011"}
    assert m["010"]["shows"] == m["011"]["shows"] == "Weather" and m["010"]["name"] == "Kitchen"
    assert m["010"]["wake"]["enabled"] is False  # new mounts don't wake until told to
    assert m["011"]["wake"] == {"enabled": True, "start": "06:00", "end": "22:00", "cycle_minutes": 60, "timezone": "UTC"}
    assert set(m) == {"010", "011"}
    problems = json.loads((tmp_path / "s.json").read_text())["problems"]
    assert len(problems) == 4


def test_bad_wake_values_are_refused_whole(tmp_path):
    cfg = mount_config()
    before = json.loads(json.dumps(cfg.config["mounts"]))
    _run(cfg, json.dumps({"mounts": {"011": {"name": "Den", "wake": {"cycle_minutes": 5}},
                                     "010": {"shows": "Weather", "wake": {"start": "6am"}}}}), tmp_path / "s.json")
    assert cfg.config["mounts"] == before  # nothing from either mount, not even the name
    problems = json.loads((tmp_path / "s.json").read_text())["problems"]
    assert any("15 to 1440" in p for p in problems) and any("06:00" in p for p in problems)


def test_mount_removed_and_library_settings_merged(tmp_path):
    cfg = mount_config()
    _run(cfg, json.dumps({
        "library": [{"name": "Weather", "settings": {"sceneTheme": "chesapeake", "units": None}},
                    {"name": "Clock", "plugin_id": "clock", "settings": {"face": "a"}},
                    {"name": "Ghost", "settings": {}}],
        "mounts": {"011": None}}), tmp_path / "s.json")
    assert cfg.config["mounts"] == {}
    assert cfg.config["library"][0]["settings"] == {"sceneTheme": "chesapeake"}
    assert cfg.config["library"][1] == {"name": "Clock", "plugin_id": "clock", "settings": {"face": "a"}}
    assert any("Ghost" in p for p in json.loads((tmp_path / "s.json").read_text())["problems"])


def test_old_style_mount_naming_a_playlist(tmp_path):
    cfg = mount_config()
    _run(cfg, json.dumps({"mounts": {"010": "BirdCam", "011": "BirdCam", "101": "Empty"}}), tmp_path / "s.json")
    m = cfg.config["mounts"]
    assert [i["name"] for i in cfg.config["library"]] == ["Weather", "birdcam"]  # copied once
    assert m["010"] == {"name": "BirdCam", "shows": "birdcam",
                        "wake": {"enabled": True, "start": "00:00", "end": "24:00",
                                 "cycle_minutes": 30, "timezone": "America/New_York"}}
    assert m["011"]["shows"] == "birdcam" and m["011"]["name"] == "Office"  # existing mount keeps name/wake
    assert m["011"]["wake"]["cycle_minutes"] == 30 and m["011"]["wake"]["start"] == "06:00"
    assert "101" not in m


def test_library_and_mounts_cant_be_overwritten_through_device(tmp_path):
    cfg = mount_config()
    _run(cfg, json.dumps({"device": {"mounts": {}, "library": []}}), tmp_path / "s.json")
    assert cfg.config["mounts"] and cfg.config["library"]


def test_snapshot_lists_library_and_mounts():
    cfg = mount_config()
    snap = remote_settings.snapshot(cfg.config)
    assert snap["mounts"] == {"011": {"name": "Office", "shows": "Weather", "wake": cfg.config["mounts"]["011"]["wake"]}}
    assert snap["library"][0]["name"] == "Weather" and snap["library"][0]["settings"]["units"] == "imperial"
