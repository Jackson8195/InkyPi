"""Battery-mode wake: the mount decides what is drawn and how the Witty Pi is scheduled."""
import copy
from datetime import datetime
from unittest.mock import MagicMock

import pytest
import pytz

import startup_manager as sm_mod
from model import Playlist
from startup_manager import StartupManager
from utils import mount_library
from utils.wittypi_schedule import WittyPiScheduleGenerator

WAKE = {"enabled": True, "start": "06:00", "end": "22:00", "cycle_minutes": 30, "timezone": "America/New_York"}


def base_config():
    return {
        "mount_startup_playlists": {"enabled": True, "wait_seconds": 5},
        "library": [{"name": "Weather", "plugin_id": "weather_scenes", "settings": {"units": "imperial"}},
                    {"name": "Bird Cam", "plugin_id": "bird_cam", "settings": {}}],
        "mounts": {"011": {"name": "Office", "shows": "Weather", "wake": dict(WAKE)},
                   "010": {"name": "Kitchen", "shows": "Weather", "wake": dict(WAKE)},
                   "001": {"name": "Feeder", "shows": "Bird Cam", "wake": dict(WAKE, cycle_minutes=60)},
                   "100": {"name": "Asleep", "shows": "Bird Cam", "wake": dict(WAKE, enabled=False)},
                   "110": {"name": "Broken", "shows": "Deleted item", "wake": dict(WAKE)}},
    }


class FakeConfig:
    def __init__(self, config):
        self.config = config

    def get_config(self, key=None, default=None):
        return self.config if key is None else self.config.get(key, default)


class Wake:
    """Runs StartupManager.execute() for a mount with the Witty Pi and drawing mocked."""

    def __init__(self, monkeypatch, tmp_path, config=None):
        self.cfg = FakeConfig(config or base_config())
        self.generate, self.remove = MagicMock(), MagicMock()
        monkeypatch.setattr(sm_mod.WittyPiScheduleGenerator, "generate_for_playlist", self.generate)
        monkeypatch.setattr(sm_mod.WittyPiScheduleGenerator, "remove_schedule", self.remove)
        self.remote = None
        monkeypatch.setattr(sm_mod.remote_settings, "check_and_apply",
                            lambda dc: self.remote(dc.config) if self.remote else set())
        self.meta = tmp_path / "schedule_meta"

    def run(self, bits):
        sm = StartupManager(self.cfg, refresh_task=None, logger=MagicMock())
        sm.schedule_metadata_file = str(self.meta)
        sm.bypass_file = str(self.meta) + ".skip"
        sm.timer = MagicMock()
        sm.wait_for_network = lambda: True
        sm.detect_startup = lambda: ({"mount_bits": bits, "wait_seconds": 5, "shutdown_after_refresh": True}
                                     if bits else None)
        sm.draw_item = MagicMock()
        sm.shutdown_system = MagicMock()
        sm.execute()
        self.sm = sm
        return sm

    @property
    def drawn(self):
        return self.sm.draw_item.call_args[0][0]["name"] if self.sm.draw_item.called else None


@pytest.fixture
def wake(monkeypatch, tmp_path):
    return Wake(monkeypatch, tmp_path)


def test_first_wake_programs_witty_pi_draws_and_powers_off(wake):
    wake.run("011")
    wake.generate.assert_called_once_with(wittypi_enabled=True, wittypi_start_time="06:00", wittypi_end_time="22:00",
                                          wittypi_cycle_minutes=30, wittypi_timezone="America/New_York")
    assert wake.meta.read_text() == mount_library.wake_signature(WAKE)
    assert wake.drawn == "Weather"
    wake.sm.shutdown_system.assert_called_once()
    wake.remove.assert_not_called()


def test_same_schedule_is_not_rewritten(wake):
    wake.run("011")
    wake.run("011")
    wake.run("010")  # a different mount with the same wake settings
    assert wake.generate.call_count == 1
    assert wake.drawn == "Weather"


def test_mount_with_other_schedule_rewrites_it(wake):
    wake.run("011")
    wake.run("001")
    assert wake.generate.call_count == 2
    assert wake.generate.call_args.kwargs["wittypi_cycle_minutes"] == 60
    assert wake.drawn == "Bird Cam"


def test_wake_off_removes_schedule_but_still_draws(wake):
    wake.run("011")
    wake.run("100")
    wake.remove.assert_called_once()
    assert not wake.meta.exists()
    assert wake.drawn == "Bird Cam"
    wake.sm.shutdown_system.assert_called_once()
    wake.run("100")  # nothing scheduled any more: nothing to remove
    wake.remove.assert_called_once()


@pytest.mark.parametrize("bits", [None, "101", "110"])  # out of a mount, unassigned, item deleted
def test_nothing_to_show_stays_on_without_a_schedule(wake, bits):
    wake.meta.write_text("wake:old")
    wake.run(bits)
    wake.remove.assert_called_once()
    assert not wake.meta.exists()
    wake.sm.draw_item.assert_not_called()
    wake.sm.shutdown_system.assert_not_called()


def test_first_wake_after_upgrade_rewrites_schedule_once(wake):
    wake.meta.write_text("Weather")  # what the playlist-based code stored
    wake.run("011")
    wake.run("011")
    assert wake.generate.call_count == 1


def test_bypass_file_removes_schedule_and_does_nothing_else(wake, tmp_path):
    (tmp_path / "schedule_meta.skip").write_text("")
    wake.meta.write_text("wake:old")
    wake.run("011")
    wake.remove.assert_called_once()
    wake.sm.draw_item.assert_not_called()


def test_remote_update_switches_item_on_same_wake(wake):
    wake.remote = lambda c: c["mounts"]["011"].update(shows="Bird Cam")
    wake.run("011")
    assert wake.drawn == "Bird Cam"
    assert wake.generate.call_count == 1  # wake settings unchanged


def test_remote_update_of_wake_times_rewrites_schedule_on_same_wake(wake):
    wake.remote = lambda c: c["mounts"]["011"]["wake"].update(cycle_minutes=45)
    wake.run("011")
    assert [c.kwargs["wittypi_cycle_minutes"] for c in wake.generate.call_args_list] == [30, 45]
    assert wake.drawn == "Weather"


def test_remote_update_turning_wake_off(wake):
    wake.remote = lambda c: c["mounts"]["011"]["wake"].update(enabled=False)
    wake.run("011")
    wake.remove.assert_called_once()
    assert wake.drawn == "Weather"


def test_remote_update_removing_this_mount_stays_on(wake):
    wake.remote = lambda c: c["mounts"].pop("011")
    wake.run("011")
    wake.sm.draw_item.assert_not_called()
    wake.sm.shutdown_system.assert_not_called()
    wake.remove.assert_called()


# ── Migration from mount -> playlist ────────────────────────────────────────

def legacy_config():
    return {
        "mount_startup_playlists": {"enabled": True, "wait_seconds": 120,
                                    "state_to_playlist": {"011": "Weather", "010": "Weather", "001": "BirdCam",
                                                          "100": "Gone", "111": "Weather"}},
        "playlist_config": {"playlists": [
            {"name": "Weather", "start_time": "00:00", "end_time": "24:00", "wittypi_enabled": True,
             "wittypi_start_time": "06:00", "wittypi_end_time": "21:00", "wittypi_cycle_minutes": 30,
             "wittypi_timezone": "America/New_York",
             "plugins": [{"plugin_id": "weather_scenes", "name": "WeatherAutoRun", "refresh": {},
                          "plugin_settings": {"latitude": "38.9", "units": "imperial"}}]},
            {"name": "BirdCam", "start_time": "07:00", "end_time": "19:00", "wittypi_enabled": True,
             "plugins": [{"plugin_id": "bird_cam", "name": "birdcam", "refresh": {}, "plugin_settings": {}}]},
        ]},
    }


def test_migration_moves_mounts_to_library():
    config = legacy_config()
    changes = mount_library.migrate(config)
    assert len(changes) == 5
    assert "state_to_playlist" not in config["mount_startup_playlists"]
    assert config["mount_startup_playlists"]["wait_seconds"] == 120  # hardware settings kept
    assert [i["name"] for i in config["library"]] == ["birdcam", "WeatherAutoRun"]
    assert config["library"][1]["settings"] == {"latitude": "38.9", "units": "imperial"}
    m = config["mounts"]
    assert set(m) == {"001", "010", "011"}
    assert m["011"] == m["010"] == {"name": "Weather", "shows": "WeatherAutoRun", "wake": {
        "enabled": True, "start": "06:00", "end": "21:00", "cycle_minutes": 30, "timezone": "America/New_York"}}
    # Unset Witty Pi times fall back to the playlist window, as model.Playlist does.
    assert m["001"]["wake"] == {"enabled": True, "start": "07:00", "end": "19:00", "cycle_minutes": 60, "timezone": "UTC"}
    assert len(config["playlist_config"]["playlists"]) == 2  # playlists untouched
    assert mount_library.migrate(config) == []  # only once


@pytest.mark.parametrize("name", ["Weather", "BirdCam"])
def test_migrated_wake_writes_exactly_the_same_schedule(name, monkeypatch, tmp_path):
    """The schedule.wpi the new code writes must be byte-for-byte the old code's."""
    config = legacy_config()
    raw = next(p for p in config["playlist_config"]["playlists"] if p["name"] == name)
    old = Playlist.from_dict(copy.deepcopy(raw))
    mount_library.migrate(config)

    written = []
    now = pytz.timezone("America/New_York").localize(datetime(2026, 12, 7, 14, 23))
    monkeypatch.setattr(WittyPiScheduleGenerator, "write_schedule_file",
                        lambda self, current_dt=None, file_path=None: written.append(self.generate_schedule_content(now)) or True)
    # Old: what StartupManager passed from the playlist.
    WittyPiScheduleGenerator.generate_for_playlist(True, old.wittypi_start_time, old.wittypi_end_time,
                                                   old.wittypi_cycle_minutes, old.wittypi_timezone)
    # New: a real StartupManager.setup_wake for the migrated mount.
    sm = StartupManager(FakeConfig(config), None, MagicMock())
    sm.schedule_metadata_file = str(tmp_path / "meta")
    sm.setup_wake(next(m for m in config["mounts"].values() if m["name"] == name))
    assert len(written) == 2 and written[0] and written[0] == written[1]
