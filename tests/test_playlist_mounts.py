"""The playlist page can put one playlist on several mounts."""
from flask import Flask

from blueprints import playlist as playlist_bp_mod
from model import PlaylistManager


class FakeConfig:
    def __init__(self, mapping):
        self.config = {"mount_startup_playlists": {"enabled": True, "state_to_playlist": dict(mapping)}}
        self.playlist_manager = PlaylistManager.from_dict({"playlists": [
            {"name": n, "start_time": "00:00", "end_time": "24:00", "plugins": []} for n in ("Weather", "BirdCam")]})

    def get_config(self, key=None, default=None):
        return self.config.get(key, default)

    def update_value(self, key, value, write=False):
        self.config[key] = value

    def get_playlist_manager(self):
        return self.playlist_manager

    def write_config(self):
        pass


def client(cfg, monkeypatch):
    monkeypatch.setattr(playlist_bp_mod.WittyPiScheduleGenerator, "generate_for_playlist", lambda *a, **k: None)
    app = Flask(__name__)
    app.config["DEVICE_CONFIG"] = cfg
    app.register_blueprint(playlist_bp_mod.playlist_bp)
    return app.test_client()


def update(c, name, **extra):
    return c.put(f"/update_playlist/{name}", json={"new_name": name, "start_time": "00:00", "end_time": "24:00", **extra})


def mapping(cfg):
    return cfg.config["mount_startup_playlists"]["state_to_playlist"]


def test_requested_mounts_drops_invalid_and_duplicates():
    assert playlist_bp_mod.requested_mounts({"mount_bits_list": ["010", "111", "010", "abc", "011"]}) == ["010", "011"]
    assert playlist_bp_mod.requested_mounts({"mount_bits": "101"}) == ["101"]
    assert playlist_bp_mod.requested_mounts({"mount_bits": "111"}) == []


def test_update_puts_playlist_on_two_mounts(monkeypatch):
    cfg = FakeConfig({"010": "Weather", "011": "BirdCam"})
    assert update(client(cfg, monkeypatch), "Weather", mount_bits_list=["010", "011"]).status_code == 200
    assert mapping(cfg) == {"010": "Weather", "011": "Weather"}


def test_update_removes_mounts_left_out(monkeypatch):
    cfg = FakeConfig({"010": "Weather", "011": "Weather", "101": "BirdCam"})
    update(client(cfg, monkeypatch), "Weather", mount_bits_list=["011"])
    assert mapping(cfg) == {"011": "Weather", "101": "BirdCam"}


def test_update_with_old_single_field_still_works(monkeypatch):
    cfg = FakeConfig({"010": "Weather"})
    update(client(cfg, monkeypatch), "Weather", mount_bits="001")
    assert mapping(cfg) == {"001": "Weather"}
