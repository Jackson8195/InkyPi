"""
StartupManager runs the battery-mode wake: read which mount the Inky is in, draw the
Library item that mount shows, keep the Witty Pi schedule in step with the mount's
wake settings, and power off. (Unmounted, the normal playlist refresh loop runs.)
"""

import os
import logging
import socket
import subprocess
import time
from refresh_task import LibraryRefresh, PlaylistRefresh
from utils.mount_detection import MountSelector, MCP23017NotAvailable
from utils.uptime_tracker import append_runtime, get_total_runtime
from utils.wittypi_schedule import WittyPiScheduleGenerator
from utils.cycle_timing import CycleTimer
from utils import mount_library, remote_settings


class StartupManager:
    """Manages the mounted (battery) wake and related system initialization."""
    
    def __init__(self, device_config, refresh_task, logger=None):
        """
        Initialize the StartupManager.
        
        Args:
            device_config: Configuration object containing device settings
            refresh_task: RefreshTask instance for drawing
            logger: Logger instance (defaults to module logger)
        """
        self.device_config = device_config
        self.refresh_task = refresh_task
        self.logger = logger or logging.getLogger(__name__)
        self.bypass_file = os.path.expanduser("~/.inkypi_skip_startup")
        # Holds the wake signature the current Witty Pi schedule was generated from
        # (before the Library it held a playlist name; the first new wake rewrites it).
        self.schedule_metadata_file = os.path.expanduser("~/.inkypi_schedule_playlist")
        self.timer = CycleTimer()
    
    def should_skip_startup(self):
        """Check if startup should be skipped via bypass file."""
        if os.path.exists(self.bypass_file):
            self.logger.info("Bypass file '%s' found — skipping startup playlist.", self.bypass_file)
            WittyPiScheduleGenerator.remove_schedule()
            self._clear_schedule_metadata()
            return True
        return False
    
    def detect_startup(self):
        """
        Work out what this wake should do.

        With the mount selector enabled, returns {"mount_bits", "wait_seconds",
        "shutdown_after_refresh"} for the mount the Inky is in, or None when it is out
        of a mount. Otherwise returns the static "startup_playlist" config (used to test
        wake cycles out of a mount), which may name "mount_bits" to act as that mount.
        """
        cfg = self.device_config.get_config("mount_startup_playlists", default=None)
        if cfg and cfg.get("enabled"):
            return self._detect_via_mount(cfg)
        return self.device_config.get_config("startup_playlist", default=None)

    def _config(self):
        return self.device_config.get_config()

    def _get_last_schedule(self):
        """Read the wake signature the current schedule was generated for."""
        try:
            if os.path.exists(self.schedule_metadata_file):
                with open(self.schedule_metadata_file, 'r') as f:
                    return f.read().strip()
        except Exception as e:
            self.logger.debug(f"Failed to read schedule metadata: {e}")
        return None
    
    def _save_schedule(self, signature):
        try:
            with open(self.schedule_metadata_file, 'w') as f:
                f.write(signature)
        except Exception as e:
            self.logger.warning(f"Failed to save schedule metadata: {e}")
    
    def _clear_schedule_metadata(self):
        try:
            if os.path.exists(self.schedule_metadata_file):
                os.remove(self.schedule_metadata_file)
        except Exception as e:
            self.logger.debug(f"Failed to clear schedule metadata: {e}")

    def _remove_schedule(self, reason):
        self.logger.info("%s; removing Witty Pi schedule", reason)
        WittyPiScheduleGenerator.remove_schedule()
        self._clear_schedule_metadata()

    def setup_wake(self, mount):
        """
        Keep the Witty Pi schedule in step with the mount's wake settings.

        Rewrites schedule.wpi only when the settings differ from the ones it was last
        generated from, so moving between mounts with the same schedule changes nothing.
        """
        wake = mount.get("wake") or {}
        last = self._get_last_schedule()
        if not wake.get("enabled"):
            if last:
                self._remove_schedule(f"Waking is off for mount '{mount.get('name')}'")
            return
        signature = mount_library.wake_signature(wake)
        if last == signature:
            self.logger.info("Witty Pi schedule still valid for mount '%s'", mount.get("name"))
            return
        self.logger.info("Witty Pi schedule needs update for mount '%s'", mount.get("name"))
        WittyPiScheduleGenerator.generate_for_playlist(
            wittypi_enabled=True,
            wittypi_start_time=wake.get("start"),
            wittypi_end_time=wake.get("end"),
            wittypi_cycle_minutes=wake.get("cycle_minutes", 60),
            wittypi_timezone=wake.get("timezone", "UTC"),
        )
        self._save_schedule(signature)

    def _detect_via_mount(self, cfg):
        """Read the reed switches. Returns the wake description, or None out of a mount."""
        try:
            names = {bits: m.get("name") for bits, m in mount_library.mounts(self._config()).items()}
            detection = MountSelector.from_config(cfg, logger=self.logger, names=names).detect()
            if detection.all_open:
                return None
            return {
                "mount_bits": detection.state_bits,
                "wait_seconds": int(cfg.get("wait_seconds", 120)),
                "shutdown_after_refresh": True,
            }
        except MCP23017NotAvailable as exc:
            self.logger.warning("Mount selector disabled: %s", exc)
        except Exception:
            self.logger.exception("Mount selector failed; nothing will be drawn")
        return None

    def _with_retry(self, action, label, timeout):
        attempts = 0
        while True:
            try:
                self.refresh_task.manual_update(action, timeout=timeout)
                return
            except TimeoutError:
                attempts += 1
                if attempts == 1:
                    self.logger.warning("Manual update timed out for '%s'; retrying once", label)
                    continue
                self.logger.error("Manual update timed out for '%s' after retry; continuing startup sequence", label)
                return
            except Exception:
                self.logger.exception("Manual update failed for '%s'; continuing startup sequence", label)
                return

    def draw_item(self, item, timeout):
        """Draw one Library item."""
        self.logger.info("Drawing '%s' (%s)", item.get("name"), item.get("plugin_id"))
        self._with_retry(LibraryRefresh(item), item.get("name"), timeout)

    def run_playlist(self, playlist, per_plugin_timeout):
        """Execute all plugins in a playlist (only for a static startup_playlist test config)."""
        self.logger.info("Running startup playlist: %s", playlist.name)
        for entry in playlist.plugins:
            self._with_retry(PlaylistRefresh(playlist, entry, force=True), entry.name, per_plugin_timeout)
    
    def wait_for_network(self, timeout=90, host="api.openweathermap.org", port=443):
        """Wait until DNS works and a TCP connection to `host` succeeds, up to `timeout` s.
        Returns True if the network came up; on timeout, logs and returns False so the
        playlist still runs (plugins report their own errors) and the Pi still shuts down."""
        start = time.monotonic()
        while time.monotonic() - start < timeout:
            try:
                with socket.create_connection((host, port), timeout=3):
                    waited = time.monotonic() - start
                    if waited > 0.5:
                        self.logger.info("Network ready after %.1f s", waited)
                    return True
            except OSError:
                time.sleep(0.5)
        self.logger.warning("Network not ready after %d s; running startup playlist anyway", timeout)
        return False

    def shutdown_system(self):
        """Gracefully shutdown the system, recording uptime first."""
        self.logger.info("Startup playlist finished; preparing to shut down.")
        
        # Record uptime before shutdown
        self.logger.info("Recording uptime before shutdown")
        try:
            total_seconds = append_runtime()
            self.logger.info(f"Uptime recorded: {get_total_runtime()} ({total_seconds}s)")
        except Exception as e:
            self.logger.warning(f"Failed to record uptime: {e}")
        
        self.timer.mark("shutdown_cmd")
        self.timer.save()

        self.logger.info("Executing shutdown command")
        try:
            subprocess.run(["sudo", "shutdown", "-h", "now"], check=True)
        except subprocess.CalledProcessError as e:
            self.logger.error(f"Shutdown command failed: {e}")
        except Exception as e:
            self.logger.error(f"Unexpected error during shutdown: {e}")
    
    def _finish(self, shutdown_after):
        if shutdown_after:
            self.shutdown_system()
        else:
            self.timer.save()

    def execute(self):
        """
        Execute the wake: find the mount, draw what it shows, keep the Witty Pi
        schedule right, and power off. Handles all error cases gracefully.

        A mount that shows nothing (unassigned, or its Library item is missing) is
        treated like being out of a mount: the schedule is removed and the Inky stays
        on with its web page.
        """
        if self.should_skip_startup():
            return

        self.timer.mark("startup_begin")
        startup = self.detect_startup()
        self.timer.mark("mount_detected")

        if not startup:
            self.logger.info("No mount detected")
            self._remove_schedule("Out of a mount")
            return

        try:
            timeout = int(startup.get("wait_seconds", 120))
            shutdown_after = bool(startup.get("shutdown_after_refresh", False))
            bits = startup.get("mount_bits")
            if not bits:
                self._run_static_playlist(startup, timeout, shutdown_after)
                return

            mount, item = mount_library.item_for_mount(self._config(), bits)
            if not item:
                self._remove_schedule(f"Mount {bits} has nothing to show")
                return
            self.setup_wake(mount)

            # The service no longer waits for network-online.target (so imports and
            # display setup overlap with Wi-Fi coming up); wait here instead, since
            # plugins fetch data.
            if self.wait_for_network():
                # Settings queued on GitHub (the web UI never runs while mounted).
                remote_settings.check_and_apply(self.device_config)
                new_mount, new_item = mount_library.item_for_mount(self._config(), bits)
                if not new_item:
                    self._remove_schedule(f"Remote settings left mount {bits} with nothing to show")
                    return
                if new_item.get("name") != item.get("name"):
                    self.logger.info("Remote settings switched this mount from '%s' to '%s'",
                                     item.get("name"), new_item.get("name"))
                mount, item = new_mount, new_item
                # Rewrites the schedule only if the update changed this mount's wake settings.
                self.setup_wake(mount)
            self.timer.mark("network_ready")

            self.timer.playlist = item.get("name")
            try:
                self.draw_item(item, timeout)
            except Exception:
                self.logger.exception("Drawing failed")
            self.timer.mark("playlist_done")

            # Always reached even if drawing fails
            self._finish(shutdown_after)

        except Exception:
            self.logger.exception("Startup manager execution failed")

    def _run_static_playlist(self, startup, timeout, shutdown_after):
        """Static startup_playlist naming a playlist (test configs): run it once.
        Doesn't touch the Witty Pi, which only mounts program."""
        name = startup.get("playlist_name")
        playlist = self.device_config.get_playlist_manager().get_playlist(name)
        if not playlist or not getattr(playlist, "plugins", None):
            self.logger.error("Startup playlist '%s' is missing or has no plugins", name)
            return
        if self.wait_for_network():
            remote_settings.check_and_apply(self.device_config)
        self.timer.mark("network_ready")
        self.timer.playlist = name
        try:
            self.run_playlist(playlist, timeout)
        except Exception:
            self.logger.exception("Startup playlist execution failed")
        self.timer.mark("playlist_done")
        self._finish(shutdown_after)
