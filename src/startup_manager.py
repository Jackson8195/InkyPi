"""
StartupManager handles startup playlist execution, mount detection, and Witty Pi scheduling.
Encapsulates complex initialization logic for better testability and maintainability.
"""

import os
import logging
import socket
import subprocess
import time
from refresh_task import PlaylistRefresh
from utils.mount_detection import MountSelector, MCP23017NotAvailable
from utils.uptime_tracker import append_runtime, get_total_runtime
from utils.wittypi_schedule import WittyPiScheduleGenerator
from utils.cycle_timing import CycleTimer
from utils import remote_settings


class StartupManager:
    """Manages startup playlist execution and related system initialization."""
    
    def __init__(self, device_config, refresh_task, logger=None):
        """
        Initialize the StartupManager.
        
        Args:
            device_config: Configuration object containing device settings
            refresh_task: RefreshTask instance for executing playlists
            logger: Logger instance (defaults to module logger)
        """
        self.device_config = device_config
        self.refresh_task = refresh_task
        self.logger = logger or logging.getLogger(__name__)
        self.bypass_file = os.path.expanduser("~/.inkypi_skip_startup")
        self.schedule_metadata_file = os.path.expanduser("~/.inkypi_schedule_playlist")
        self.timer = CycleTimer()
    
    def should_skip_startup(self):
        """Check if startup should be skipped via bypass file."""
        if os.path.exists(self.bypass_file):
            self.logger.info("Bypass file '%s' found — skipping startup playlist.", self.bypass_file)
            WittyPiScheduleGenerator.remove_schedule()
            self._clear_scheduled_playlist_metadata()
            return True
        return False
    
    def detect_startup_playlist(self):
        """
        Detect which startup playlist to run.
        
        First tries mount detection if enabled, then falls back to static config.
        Returns dict with playlist_name, wait_seconds, and shutdown_after_refresh,
        or None if no playlist should run.
        """
        mount_selector_config = self.device_config.get_config("mount_startup_playlists", default=None)
        
        if mount_selector_config and mount_selector_config.get("enabled"):
            return self._detect_via_mount(mount_selector_config)
        else:
            return self.device_config.get_config("startup_playlist", default=None)
    
    def _get_last_scheduled_playlist(self):
        """Read which playlist the current schedule was generated for."""
        try:
            if os.path.exists(self.schedule_metadata_file):
                with open(self.schedule_metadata_file, 'r') as f:
                    return f.read().strip()
        except Exception as e:
            self.logger.debug(f"Failed to read schedule metadata: {e}")
        return None
    
    def _save_scheduled_playlist(self, playlist_name):
        """Record which playlist the schedule was generated for."""
        try:
            with open(self.schedule_metadata_file, 'w') as f:
                f.write(playlist_name)
        except Exception as e:
            self.logger.warning(f"Failed to save schedule metadata: {e}")
    
    def _clear_scheduled_playlist_metadata(self):
        """Clear the schedule metadata when removing the schedule."""
        try:
            if os.path.exists(self.schedule_metadata_file):
                os.remove(self.schedule_metadata_file)
        except Exception as e:
            self.logger.debug(f"Failed to clear schedule metadata: {e}")
    
    def _check_and_update_wittypi_schedule(self, current_playlist):
        """
        Check if Witty Pi schedule needs to be regenerated or removed.
        
        Args:
            current_playlist: The playlist that is currently active (or None if no mount)
        """
        last_scheduled = self._get_last_scheduled_playlist()
        current_playlist_name = current_playlist.name if current_playlist else None
        
        # If no current playlist, remove schedule and metadata
        if not current_playlist:
            if last_scheduled:
                self.logger.info("No playlist mounted; removing Witty Pi schedule")
                WittyPiScheduleGenerator.remove_schedule()
                self._clear_scheduled_playlist_metadata()
            return
        
        # If Witty Pi is disabled, remove schedule if it exists
        if not current_playlist.wittypi_enabled:
            if last_scheduled:
                self.logger.info("Witty Pi disabled for current playlist; removing schedule")
                WittyPiScheduleGenerator.remove_schedule()
                self._clear_scheduled_playlist_metadata()
            return
        
        # Witty Pi is enabled for current playlist
        # Regenerate if: mount changed OR schedule doesn't exist
        if last_scheduled != current_playlist_name:
            self.logger.info(
                f"Witty Pi schedule needs update (was: {last_scheduled}, now: {current_playlist_name})"
            )
            WittyPiScheduleGenerator.generate_for_playlist(
                wittypi_enabled=True,
                wittypi_start_time=current_playlist.wittypi_start_time,
                wittypi_end_time=current_playlist.wittypi_end_time,
                wittypi_cycle_minutes=current_playlist.wittypi_cycle_minutes,
                wittypi_timezone=current_playlist.wittypi_timezone
            )
            self._save_scheduled_playlist(current_playlist_name)
        else:
            self.logger.info(f"Witty Pi schedule still valid for {current_playlist_name}")
    

    def _mount_mapping(self):
        cfg = self.device_config.get_config("mount_startup_playlists", default=None) or {}
        return dict(cfg.get("state_to_playlist") or {})

    def _detect_via_mount(self, mount_selector_config):
        """Detect startup playlist via reed switch mount selector."""
        try:
            selector = MountSelector.from_config(mount_selector_config, logger=self.logger)
            detection = selector.detect()
            
            if detection.all_open:
                return None
            elif detection.playlist_name:
                return {
                    "playlist_name": detection.playlist_name,
                    "mount_bits": detection.state_bits,
                    "wait_seconds": int(mount_selector_config.get("wait_seconds", 120)),
                    "shutdown_after_refresh": True,
                }
        except MCP23017NotAvailable as exc:
            self.logger.warning("Mount selector disabled: %s", exc)
        except Exception:
            self.logger.exception("Mount selector failed; no startup playlist will run")
        
        return None
    
    def setup_wittypi_schedule(self, playlist):
        """
        Check and update Witty Pi schedule if needed based on current mount.
        
        Only regenerates if the mount changed or settings differ from last boot.
        """
        self._check_and_update_wittypi_schedule(playlist)
    
    def run_playlist(self, playlist, per_plugin_timeout):
        """Execute all plugins in a playlist."""
        self.logger.info("Running startup playlist: %s", playlist.name)
        
        for entry in playlist.plugins:
            pr = PlaylistRefresh(playlist, entry, force=True)

            attempts = 0
            while True:
                try:
                    self.refresh_task.manual_update(pr, timeout=per_plugin_timeout)
                    break
                except TimeoutError:
                    attempts += 1
                    if attempts == 1:
                        self.logger.warning(
                            "Manual update timed out for '%s'; retrying once",
                            entry.name,
                        )
                        continue
                    self.logger.error(
                        "Manual update timed out for '%s' after retry; continuing startup sequence",
                        entry.name,
                    )
                    break
                except Exception:
                    self.logger.exception(
                        "Manual update failed for '%s'; continuing startup sequence",
                        entry.name,
                    )
                    break
    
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
    
    def execute(self):
        """
        Execute startup logic: detect playlist, run it, optionally shutdown.
        
        This is the main entry point. Handles all error cases gracefully.
        """
        if self.should_skip_startup():
            return

        self.timer.mark("startup_begin")
        startup_config = self.detect_startup_playlist()
        self.timer.mark("mount_detected")

        if not startup_config:
            self.logger.info("No startup playlist configured")
            WittyPiScheduleGenerator.remove_schedule()
            self._clear_scheduled_playlist_metadata()
            return
        
        try:
            playlist_name = startup_config.get("playlist_name")
            per_plugin_timeout = int(startup_config.get("wait_seconds", 120))
            shutdown_after = bool(startup_config.get("shutdown_after_refresh", False))
            
            playlist_manager = self.device_config.get_playlist_manager()
            playlist = playlist_manager.get_playlist(playlist_name)
            
            if not playlist:
                self.logger.error("Startup playlist '%s' not found", playlist_name)
                return
            
            if not getattr(playlist, "plugins", None):
                self.logger.error("Startup playlist '%s' has no plugins", playlist_name)
                return
            
            # Setup Witty Pi if enabled
            self.setup_wittypi_schedule(playlist)
            
            # The service no longer waits for network-online.target (so imports and
            # display setup overlap with Wi-Fi coming up); wait here instead, since
            # plugins fetch data.
            if self.wait_for_network():
                # Settings queued on GitHub (the web UI never runs while mounted).
                changed_playlists = remote_settings.check_and_apply(self.device_config)
                bits = startup_config.get("mount_bits")
                if bits:
                    # The update may have reassigned this mount: run what is on it now.
                    new_name = self._mount_mapping().get(bits)
                    if new_name != playlist_name:
                        self.logger.info("Remote settings moved this mount from '%s' to '%s'",
                                         playlist_name, new_name)
                        if not new_name:
                            # Same as booting on an unassigned mount: stay on with the web UI.
                            WittyPiScheduleGenerator.remove_schedule()
                            self._clear_scheduled_playlist_metadata()
                            return
                        playlist_name = new_name
                        playlist = playlist_manager.get_playlist(playlist_name)
                        if not playlist or not getattr(playlist, "plugins", None):
                            self.logger.error("Startup playlist '%s' is missing or has no plugins", playlist_name)
                            return
                        self.setup_wittypi_schedule(playlist)
                if playlist.name in changed_playlists:
                    # Its Witty Pi times may have changed; force the schedule to be rebuilt.
                    self._clear_scheduled_playlist_metadata()
                    self.setup_wittypi_schedule(playlist)
            self.timer.mark("network_ready")

            # Run the playlist
            self.timer.playlist = playlist_name
            try:
                self.run_playlist(playlist, per_plugin_timeout)
            except Exception:
                self.logger.exception("Startup playlist execution failed")
            self.timer.mark("playlist_done")

            # Shutdown if configured — always reached even if run_playlist fails
            if shutdown_after:
                self.shutdown_system()
            else:
                self.timer.save()
        
        except Exception:
            self.logger.exception("Startup manager execution failed")
