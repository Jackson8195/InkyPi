"""A remote settings update that reassigns the current mount takes effect on the same wake."""
from types import SimpleNamespace
from unittest.mock import MagicMock

import startup_manager as sm_mod
from startup_manager import StartupManager

BITS = "011"  # the mount the Inky is sitting in


class FakeConfig:
    def __init__(self, mapping):
        self.config = {"mount_startup_playlists": {"enabled": True, "state_to_playlist": mapping}}
        self.playlists = {n: SimpleNamespace(name=n, plugins=[object()], wittypi_enabled=False)
                          for n in ("BirdCam", "Weather", "Empty")}
        self.playlists["Empty"].plugins = []

    def get_config(self, key, default=None):
        return self.config.get(key, default)

    def get_playlist_manager(self):
        return SimpleNamespace(get_playlist=self.playlists.get)


def run(monkeypatch, new_mapping):
    cfg = FakeConfig({BITS: "BirdCam", "010": "Weather"})
    sm = StartupManager(cfg, refresh_task=None, logger=MagicMock())
    sm.timer = MagicMock()
    sm.should_skip_startup = lambda: False
    sm.wait_for_network = lambda: True
    sm._detect_via_mount = lambda c: ({"playlist_name": c["state_to_playlist"][BITS], "wait_seconds": 5,
                                       "shutdown_after_refresh": True, "mount_bits": BITS}
                                      if c["state_to_playlist"].get(BITS) else None)
    sm.setup_wittypi_schedule = MagicMock()
    sm.run_playlist = MagicMock()
    sm.shutdown_system = MagicMock()
    removed = MagicMock()
    monkeypatch.setattr(sm_mod.WittyPiScheduleGenerator, "remove_schedule", removed)

    def fake_apply(device_config):
        if new_mapping is not None:
            m = device_config.config["mount_startup_playlists"]["state_to_playlist"]
            m.clear()
            m.update(new_mapping)
        return set()

    monkeypatch.setattr(sm_mod.remote_settings, "check_and_apply", fake_apply)
    sm.execute()
    return sm, removed


def test_no_mount_change_runs_original(monkeypatch):
    sm, _ = run(monkeypatch, None)
    assert sm.run_playlist.call_args[0][0].name == "BirdCam"
    sm.shutdown_system.assert_called_once()


def test_reassigned_mount_runs_new_playlist_same_wake(monkeypatch):
    sm, _ = run(monkeypatch, {BITS: "Weather"})
    assert sm.run_playlist.call_args[0][0].name == "Weather"
    assert sm.setup_wittypi_schedule.call_args[0][0].name == "Weather"
    sm.shutdown_system.assert_called_once()


def test_unassigned_mount_stays_on(monkeypatch):
    sm, removed = run(monkeypatch, {"010": "Weather"})
    sm.run_playlist.assert_not_called()
    sm.shutdown_system.assert_not_called()
    removed.assert_called()


def test_new_playlist_without_plugins_stays_on(monkeypatch):
    sm, _ = run(monkeypatch, {BITS: "Empty"})
    sm.run_playlist.assert_not_called()
    sm.shutdown_system.assert_not_called()
