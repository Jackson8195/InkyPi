"""The Pi's Mounts & Library page and Save to Library on plugin pages."""
import copy
import os

from flask import Flask

from blueprints.mounts import mounts_bp
from blueprints.plugin import plugin_bp
from model import PlaylistManager, RefreshInfo
from utils import mount_library as ml

SRC = os.path.join(os.path.dirname(__file__), "..", "src")
WAKE = {"enabled": True, "start": "06:00", "end": "22:00", "cycle_minutes": 30, "timezone": "US/Eastern"}


def base_config():
    return {
        "mount_startup_playlists": {"enabled": True},
        "library": [{"name": "Weather", "plugin_id": "weather_scenes", "settings": {"sceneTheme": "meadow"}},
                    {"name": "Clock", "plugin_id": "clock", "settings": {}}],
        "mounts": {"011": {"name": "Office", "shows": "Weather", "wake": dict(WAKE)}},
    }


class FakeConfig:
    def __init__(self, config=None):
        self.config = config or base_config()
        self.writes = 0
        self.playlist_manager = PlaylistManager.from_dict({"playlists": []})

    def get_config(self, key=None, default=None):
        return self.config if key is None else self.config.get(key, default)

    def get_plugins(self):
        return [{"id": "weather_scenes", "display_name": "Weather Scenes"}, {"id": "clock", "display_name": "Clock"}]

    def get_plugin(self, plugin_id):
        return next((p for p in self.get_plugins() if p["id"] == plugin_id), None)

    def get_refresh_info(self):
        return RefreshInfo("Mount", "weather_scenes", "2026-12-07T10:00:00+00:00", "x", plugin_instance="Weather")

    def get_playlist_manager(self):
        return self.playlist_manager

    def write_config(self):
        self.writes += 1


class FakeRefreshTask:
    running = True

    def __init__(self):
        self.actions = []

    def manual_update(self, action, timeout=None):
        self.actions.append(action)


def make_client(cfg):
    app = Flask(__name__, template_folder=os.path.join(SRC, "templates"), static_folder=os.path.join(SRC, "static"))
    app.config.update(DEVICE_CONFIG=cfg, REFRESH_TASK=FakeRefreshTask())
    app.register_blueprint(plugin_bp)
    app.register_blueprint(mounts_bp)
    return app, app.test_client()


# --- editing rules ----------------------------------------------------------

def test_save_item_adds_and_refuses_duplicate_names():
    cfg = base_config()
    assert ml.save_item(cfg, " Beach ", "weather_scenes", {"sceneTheme": "chesapeake"}) is None
    assert ml.find_item(cfg, "Beach")["settings"] == {"sceneTheme": "chesapeake"}
    assert "already" in ml.save_item(cfg, "Beach", "clock", {})
    assert ml.save_item(cfg, "  ", "clock", {}) == "A name is required."


def test_renaming_an_item_follows_it_onto_its_mounts():
    cfg = base_config()
    cfg["mounts"]["101"] = {"name": "Kitchen", "shows": "Weather", "wake": dict(WAKE)}
    assert ml.save_item(cfg, "Home weather", "weather_scenes", {"sceneTheme": "x"}, original="Weather") is None
    assert {m["shows"] for m in cfg["mounts"].values()} == {"Home weather"}
    assert ml.find_item(cfg, "Weather") is None
    assert "already" in ml.save_item(cfg, "Clock", "weather_scenes", {}, original="Home weather")


def test_item_in_use_cannot_be_deleted():
    cfg = base_config()
    assert "Office" in ml.delete_item(cfg, "Weather")
    assert ml.delete_item(cfg, "Clock") is None
    assert [i["name"] for i in cfg["library"]] == ["Weather"]


def test_new_mount_gets_default_wake_and_turns_detection_on():
    cfg = base_config()
    cfg["mount_startup_playlists"] = {"enabled": False}
    assert ml.save_mount(cfg, "101", "Kitchen", "Clock", {}) is None
    assert cfg["mounts"]["101"] == {"name": "Kitchen", "shows": "Clock", "wake": ml.WAKE_DEFAULTS}
    assert cfg["mount_startup_playlists"]["enabled"] is True


def test_mount_magnets_can_change_but_not_onto_another_mount():
    cfg = base_config()
    cfg["mounts"]["101"] = {"name": "Kitchen", "shows": "Clock", "wake": dict(WAKE)}
    assert "Kitchen" in ml.save_mount(cfg, "101", "Office", "Weather", {}, original_bits="011")
    assert ml.save_mount(cfg, "001", "Office", "Weather", {"cycle_minutes": 45}, original_bits="011") is None
    assert "011" not in cfg["mounts"]
    assert cfg["mounts"]["001"]["wake"] == {**WAKE, "cycle_minutes": 45}  # the rest of the wake is kept


def test_mount_checks():
    cfg = base_config()
    before = copy.deepcopy(cfg)
    assert "magnet" in ml.save_mount(cfg, "111", "X", "Clock", {})
    assert "Library item" in ml.save_mount(cfg, "101", "X", "Nope", {})
    assert "15 to 1440" in ml.save_mount(cfg, "101", "X", "Clock", {"cycle_minutes": 5})
    assert "06:00" in ml.save_mount(cfg, "101", "X", "Clock", {"start": "6am"})
    assert "Unknown" in ml.save_mount(cfg, "101", "X", "Clock", {"bogus": 1})
    assert cfg == before
    assert ml.save_mount(cfg, "101", "X", "Clock", {"end": "24:00"}) is None


def test_wake_saved_from_the_page_gives_the_same_schedule_signature():
    """The page stores exactly what startup_manager turns into schedule.wpi."""
    cfg = base_config()
    ml.save_mount(cfg, "011", "Office", "Weather", dict(WAKE), original_bits="011")
    assert ml.wake_signature(cfg["mounts"]["011"]["wake"]) == ml.wake_signature(WAKE)


# --- routes -----------------------------------------------------------------

def test_page_renders_items_mounts_and_usage():
    app, c = make_client(FakeConfig())
    html = c.get("/mounts").get_data(as_text=True)
    assert "Office" in html and "Wakes every 30 min, 06:00–22:00 (US/Eastern)" in html
    assert "on Office" in html                    # Weather is in use
    assert "Displayed Now" in html
    assert "/plugin/clock?library=Clock" in html


def test_save_route_writes_config():
    cfg = FakeConfig()
    _, c = make_client(cfg)
    r = c.post("/mounts/save", json={"bits": "101", "name": "Kitchen", "shows": "Clock", "wake": {"enabled": True}})
    assert r.status_code == 200 and cfg.writes == 1
    assert cfg.config["mounts"]["101"]["wake"]["enabled"] is True
    r = c.post("/mounts/save", json={"bits": "101", "name": "Again", "shows": "Clock"})
    assert r.status_code == 400 and cfg.writes == 1


def test_library_save_from_plugin_form():
    cfg = FakeConfig()
    _, c = make_client(cfg)
    r = c.post("/library/save", data={"plugin_id": "weather_scenes", "library_name": "Beach",
                                      "library_original": "", "sceneTheme": "chesapeake"})
    assert r.status_code == 200
    assert ml.find_item(cfg.config, "Beach") == {"name": "Beach", "plugin_id": "weather_scenes",
                                                 "settings": {"sceneTheme": "chesapeake"}}
    r = c.post("/library/save", data={"plugin_id": "weather_scenes", "library_name": "Weather",
                                      "library_original": "Weather", "sceneTheme": "chesapeake"})
    assert r.status_code == 200 and ml.find_item(cfg.config, "Weather")["settings"]["sceneTheme"] == "chesapeake"
    assert c.post("/library/save", data={"plugin_id": "nope", "library_name": "X"}).status_code == 400


def test_delete_and_display_routes():
    cfg = FakeConfig()
    app, c = make_client(cfg)
    assert c.post("/library/delete", json={"name": "Weather"}).status_code == 400
    assert c.post("/library/display", json={"name": "Weather"}).status_code == 200
    action = app.config["REFRESH_TASK"].actions[0]
    assert action.get_refresh_info()["plugin_instance"] == "Weather"
    assert c.post("/mounts/delete", json={"bits": "011"}).status_code == 200
    assert c.post("/library/delete", json={"name": "Weather"}).status_code == 200
